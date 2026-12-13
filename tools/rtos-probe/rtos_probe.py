"""Wemo RTOS schedule probe (GitHub issue 43): looks for a local way to read or
set the schedules stored on Wemo plugs with RTOS firmware (4.00.x, e.g. WSP080).

Python 3.8+ standard library only. A Windows build (rtos_probe.exe) is attached
to the diagnostic pre-release on GitHub.

    rtos_probe                          find Wemo devices on the network, probe each (read-only)
    rtos_probe 192.168.1.50 [...]       probe these addresses (read-only)
    rtos_probe 192.168.1.50 --write-tests
                                        ALSO try uploads; only on a plug with no schedules to keep
    add --verbose to print every request and reply in full on screen

Read-only mode changes nothing on the plug. It
  1. saves setup.xml and every service description, to compare firmware builds;
  2. calls the advertised read actions (GetRulesDBPath, GetSimulatedRuleData, ...);
  3. asks the rules and basicevent services about read-style actions that are
     NOT advertised (FetchRules, GetWeeklyCalendar, ...). "Invalid Action" (401)
     means the plug doesn't have it; any other answer means a hidden handler;
  4. tries HTTP paths where a rules file could be served.

--write-tests sends StoreRules variants, one at a time, waiting for the plug to
answer again before each one. They may replace or clear schedules on the plug,
so use them only on a factory-reset plug.

Every request and reply (SSDP and HTTP) is shown on screen and written in full to
network.log. Serial number, MAC, HomeKit code and setup payload (X-HM://), UDN and
cloud tokens are masked.
Results go to a folder rtos-probe-<time> next to the program, and a .zip of it
that can be attached to the GitHub issue.
"""
import argparse, base64, datetime, io, os, re, shutil, socket, sqlite3, sys, tempfile, time, zipfile
import urllib.request, urllib.error
from xml.sax.saxutils import escape

TOOL_VERSION = "3"
PORTS = (49153, 49152, 49154, 49155)
TIMEOUT = 8
WRITE_TIMEOUT = 30   # StoreRules may take a while to answer
READY_WAIT = 180     # seconds to wait for the plug to answer again after an upload
PAUSE = 3            # seconds between uploads
VERBOSE = False
OUT_DIR = ""
REPORT = []      # report.txt: one line per finding
NETLOG = None    # network.log: full requests and replies
SEQ = 0


# ---------- output ----------

def say(msg=""):
    print(msg)
    REPORT.append(msg)


def mask(text):
    """Hide identifiers so the logs can be shared publicly."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    for tag in ("MetaInfo", "ExtMetaInfo", "deviceToken", "Authorization", "X-Wemo-ALT-Token",
                "smartDeviceUniqueId", "uniqueId", "deviceId", "groupId", "HKSetupKey", "HKSetupCode",
                "serialNumber", "macAddress", "hkSetupCode", "ssid", "SSID", "PairingData",
                "RegistrationData"):
        text = re.sub(rf"<{tag}>[^<]*</{tag}>", f"<{tag}>(masked)</{tag}>", text)
    # HomeKit setup payload (GetDeviceInformation): it encodes the setup code
    text = re.sub(r"(?i)X-HM://[0-9A-Z]+", "X-HM://(masked)", text)
    text = re.sub(r"(?i)\b([0-9A-F]{2}[:-]?){5}[0-9A-F]{2}\b", "<MAC>", text)
    text = re.sub(r"\b[0-9]{3}-[0-9]{2}-[0-9]{3}\b", "<HKCODE>", text)
    text = re.sub(r"(uuid:[A-Za-z]+-[0-9_]+-)[0-9A-Za-z]{6,}", r"\1<SERIAL>", text)
    text = re.sub(r"\b[0-9A-Z]{14}\b", "<SERIAL?>", text)
    return text


def netlog(direction, summary, headers="", body=b""):
    """direction: '>>' sent to the plug, '<<' received from it."""
    global SEQ
    SEQ += 1
    stamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    line = f"[{SEQ:04d} {stamp}] {direction} {mask(summary)}"
    print("    " + line)
    text = mask(body) if body else ""
    if VERBOSE and (headers or text):
        print("      " + mask(headers).replace("\n", "\n      "))
        print("      " + text[:4000].replace("\n", "\n      "))
    if NETLOG:
        NETLOG.write(line + "\n")
        if headers:
            NETLOG.write(mask(headers).rstrip() + "\n")
        if text:
            NETLOG.write("\n" + text.rstrip() + "\n")
        NETLOG.write("-" * 78 + "\n")
        NETLOG.flush()


def fmt_headers(h):
    return "\n".join(f"{k}: {v}" for k, v in h.items())


# ---------- network ----------

def http(method, url, data=None, headers=None, timeout=None):
    headers = headers or {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    netlog(">>", f"{method} {url} ({len(data or b'')} bytes)",
           fmt_headers(dict(req.header_items())), data or b"")
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout or TIMEOUT) as r:
            code, rh, body = r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        code, rh, body = e.code, dict(e.headers or {}), e.read()
    except Exception as e:  # noqa: BLE001
        ms = int((time.monotonic() - t0) * 1000)
        netlog("<<", f"no reply after {ms} ms: {type(e).__name__}: {e}")
        return None, repr(e).encode()
    ms = int((time.monotonic() - t0) * 1000)
    netlog("<<", f"HTTP {code} ({len(body)} bytes, {ms} ms)", f"HTTP {code}\n" + fmt_headers(rh), body)
    return code, body


def soap(base, control, service, action, args=None, timeout=None):
    body_args = "".join(f"<{k}>{v}</{k}>" for k, v in (args or {}).items())
    envelope = ('<?xml version="1.0" encoding="utf-8"?>'
                '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                f'<u:{action} xmlns:u="{service}">{body_args}</u:{action}>'
                '</s:Body></s:Envelope>').encode()
    code, body = http("POST", base + control, envelope, {
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPACTION": f'"{service}#{action}"'}, timeout)
    return code, body.decode("utf-8", errors="replace")


def ssdp_discover(wait=4):
    """Find Wemo devices with an SSDP search; returns setup.xml URLs."""
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
           "MX: 2\r\nST: urn:Belkin:service:basicevent:1\r\n\r\n").encode()
    found = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    s.settimeout(0.5)
    for _ in range(2):
        netlog(">>", "SSDP M-SEARCH to 239.255.255.250:1900 (ST urn:Belkin:service:basicevent:1)",
               body=msg)
        try:
            s.sendto(msg, ("239.255.255.250", 1900))
        except OSError as e:  # no multicast route (e.g. VPN, no network): fall back to IP addresses
            netlog("<<", f"SSDP search could not be sent: {e}")
            s.close()
            return []
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            data, addr = s.recvfrom(4096)
        except socket.timeout:
            continue
        m = re.search(rb"(?im)^location:\s*(\S+)", data)
        if m:
            url = m.group(1).decode()
            if url not in found:
                netlog("<<", f"SSDP reply from {addr[0]}: {url}", body=data)
            found[url] = addr[0]
    s.close()
    return list(found)


# ---------- probing ----------

def services(setup_xml):
    out = {}
    for blk in re.findall(r"<service>(.*?)</service>", setup_xml, re.S):
        def get(t):
            m = re.search(rf"<{t}>([^<]*)</{t}>", blk)
            return m.group(1) if m else ""
        out[get("serviceId").split(":")[-1]] = (get("serviceType"), get("controlURL"), get("SCPDURL"))
    return out


def reply_summary(code, xml):
    if code is None:
        return "no reply"
    err = re.search(r"<errorDescription>([^<]*)", xml)
    if err:
        c = re.search(r"<errorCode>([^<]*)", xml)
        return f"HTTP {code} error {c.group(1) if c else '?'} {err.group(1)}"
    m = re.search(r"<s:Body>(.*)</s:Body>", xml, re.S)
    return f"HTTP {code} " + mask((m.group(1) if m else xml).strip())[:600]


def tiny_sqlite():
    """Minimal Wemo-app-style rules DB (the layout OWRT 2.00.x firmware accepts), no rules."""
    path = os.path.join(tempfile.mkdtemp(), "r.db")
    con = sqlite3.connect(path)
    con.executescript("""
    PRAGMA user_version=9;
    CREATE TABLE RULES(RuleID PRIMARY KEY, Name TEXT NOT NULL, Type TEXT NOT NULL, RuleOrder INTEGER,
      StartDate TEXT, EndDate TEXT, State TEXT, Sync INTEGER);
    CREATE TABLE RULEDEVICES(RuleDevicePK INTEGER PRIMARY KEY AUTOINCREMENT, RuleID INTEGER, DeviceID TEXT,
      GroupID INTEGER, DayID INTEGER, StartTime INTEGER, RuleDuration INTEGER, StartAction REAL,
      EndAction REAL, SensorDuration INTEGER, Type INTEGER, Value INTEGER, Level INTEGER,
      ZBCapabilityStart TEXT, ZBCapabilityEnd TEXT, OnModeOffset INTEGER, OffModeOffset INTEGER,
      CountdownTime INTEGER, EndTime INTEGER);
    CREATE TABLE TARGETDEVICES(TargetDevicesPK INTEGER PRIMARY KEY AUTOINCREMENT, RuleID INTEGER,
      DeviceID TEXT, DeviceIndex INTEGER);
    """)
    con.commit()
    con.close()
    with open(path, "rb") as fh:
        return fh.read()


def zip_b64(sqlite_bytes):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("temppluginRules.db", sqlite_bytes)
    return base64.b64encode(buf.getvalue()).decode()


def probe(base, write_tests):
    ip = base.split("//")[1].split(":")[0]
    code, data = http("GET", base + "/setup.xml")
    setup = data.decode("utf-8", errors="replace")
    def tag(t):
        m = re.search(rf"<{t}>([^<]*)", setup)
        return m.group(1) if m else "?"
    fw, udn = tag("firmwareVersion"), tag("UDN")
    say(f"\n######## {ip} | {tag('modelName')} {tag('modelDescription')} | fw {fw} | rtos={tag('rtos')}")
    say("== setup.xml (masked)\n" + mask(setup))
    svcs = services(setup)

    say("\n== Services and their advertised actions")
    for sid, (stype, ctrl, scpd) in svcs.items():
        c, d = http("GET", base + scpd)
        d = d.decode("utf-8", errors="replace")
        actions = re.findall(r"<action>\s*<name>([^<]+)</name>", d)
        say(f"{sid} ({stype}, {ctrl}): HTTP {c} actions={actions}")
        if sid in ("rules1", "basicevent1"):
            say(d)

    def call(sid, action, args=None, timeout=None):
        if sid not in svcs:
            say(f"  {sid}.{action}: service not on this device")
            return None, ""
        stype, ctrl, _ = svcs[sid]
        c, xml = soap(base, ctrl, stype, action, args, timeout)
        shown = mask(", ".join(f"{k}={str(v)[:40]}" for k, v in (args or {}).items()))
        say(f"  {sid}.{action}({shown}) -> {reply_summary(c, xml)}")
        return c, xml

    say("\n== Advertised read actions")
    call("rules1", "GetRulesDBPath")
    call("basicevent1", "GetSimulatedRuleData", {"UDN": udn})
    call("basicevent1", "GetSimulatedRuleData", {"UDN": ""})
    call("basicevent1", "getHKSetupState")
    call("basicevent1", "GetBinaryState")
    call("metainfo1", "GetMetaInfo")
    call("metainfo1", "GetExtMetaInfo")
    call("deviceinfo1", "GetInformation")
    call("deviceinfo1", "GetDeviceInformation")
    call("firmwareupdate1", "GetFirmwareVersion")
    call("smartsetup1", "GetRegistrationStatus")

    say("\n== Read-style actions that are not advertised (error 401 Invalid Action = not there)")
    call("rules1", "ThisActionDoesNotExist")   # control: what a missing action looks like
    for name in ("FetchRules", "GetRulesDBVersion", "GetRulesDB", "GetRules", "GetRuleList", "GetRulesInfo",
                 "GetWeeklyCalendar", "GetWeeklyCalendarData", "GetCalendar", "GetSchedule", "GetSchedules",
                 "GetScheduleList", "GetTemplates", "GetRuleOverrideStatus", "GetRuleID", "GetTimer",
                 "GetTimers", "GetDeviceRules", "GetJsonRules", "GetRulesJson", "GetAwayRuleTask",
                 "GetRulesStatus"):
        call("rules1", name)
    for name in ("GetRuleOverrideStatus", "GetWeeklyCalendar", "GetSchedule", "GetRulesDBVersion",
                 "GetServerEnvironment", "GetDeviceTime", "GetLogFileURL", "GetWatchdogFile",
                 "GetMacAddr", "GetSignalStrength", "GetCountdownTimer"):
        call("basicevent1", name)

    say("\n== HTTP paths where a rules file could be")
    for port in sorted({int(base.rsplit(":", 1)[1])} | set(PORTS)):
        c, _ = http("GET", f"http://{ip}:{port}/setup.xml")
        if c is None:  # nothing listening: skip this port's paths (Windows waits ~2 s per refused try)
            say(f"  :{port} -> no answer, port skipped")
            continue
        for path in ("/rules.db", "/rules.zip", "/rules.json", "/rules", "/rule.db", "/temppluginRules.db",
                     "/schedule", "/schedules", "/pluginpres.html", "/status", "/info"):
            c, d = http("GET", f"http://{ip}:{port}{path}")
            say(f"  :{port}{path} -> " + (f"HTTP {c}, {len(d)} bytes" if c is not None else "no answer"))

    if write_tests:
        write_tests_run(base, call)


def wait_ready(base, why):
    """Wait until the plug's web server answers again. An upload can leave it hung
    for over a minute (seen with empty StoreRules bodies on 4.00.20111600), and
    anything sent meanwhile never arrives. Returns seconds waited, or None."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < READY_WAIT:
        try:
            with urllib.request.urlopen(base + "/setup.xml", timeout=5) as r:
                if b"<root" in r.read():
                    waited = int(time.monotonic() - t0)
                    if waited:
                        netlog("<<", f"plug answers again after {waited} s ({why})")
                    return waited
        except Exception:  # noqa: BLE001
            pass
        time.sleep(2)
    netlog("<<", f"plug still not answering after {READY_WAIT} s ({why})")
    return None


def write_tests_run(base, call):
    """StoreRules variants that probe 2 never got to the plug (issue 43, 2026-12-13).
    Probe 2 sent empty bodies, which hung the plug's web server, and sent the next
    uploads into it. This round sends no empty bodies, waits for the plug to answer
    before each upload, and skips the 9 variants the plug already refused
    ("Store rules fail!": processDb=1 with plain zip, plain SQLite or JSON, for
    versions 1, 10 and a timestamp)."""
    say("\n== WRITE TESTS (StoreRules variants not reached in probe 2)")
    db = tiny_sqlite()
    zb = zip_b64(db)
    bodies = {
        "zip-b64-in-cdata": escape(f"<![CDATA[{zb}]]>"),
        "zip-b64-plain": zb,
        "sqlite-b64-plain": base64.b64encode(db).decode(),
        "json": escape('{"rules":[]}'),
    }
    already_refused = {"zip-b64-plain", "sqlite-b64-plain", "json"}
    tests = []
    for ver in (1, 2, 10, int(time.time())):
        for pdb in (0, 1):
            for label in bodies:
                if pdb == 1 and ver != 2 and label in already_refused:
                    continue
                tests.append((ver, pdb, label))
    say(f"  {len(tests)} uploads, waiting up to {READY_WAIT} s for the plug before each one."
        f" This can take a while.")
    results = []
    for n, (ver, pdb, label) in enumerate(tests, 1):
        waited = wait_ready(base, "before upload")
        if waited is None:
            say(f"  The plug stopped answering. Stopping write tests after {n - 1} of {len(tests)}."
                " Unplug it for 10 seconds, plug it back in, then run the read-only probe.")
            results.append((ver, pdb, label, "not sent: plug not answering"))
            break
        say(f"  [{n}/{len(tests)} ruleDbVersion={ver} processDb={pdb} body={label}]"
            + (f" (plug was busy for {waited} s)" if waited else ""))
        c, xml = call("rules1", "StoreRules",
                      {"ruleDbVersion": ver, "processDb": pdb, "ruleDbBody": bodies[label]}, WRITE_TIMEOUT)
        info = re.search(r"<errorInfo>([^<]*)", xml or "")
        results.append((ver, pdb, label, info.group(1) if c == 200 and info else reply_summary(c, xml)[:100]))
        time.sleep(PAUSE)
    wait_ready(base, "after the last upload")
    say("\n== Write test summary")
    for ver, pdb, label, res in results:
        say(f"  v={str(ver):<10} processDb={pdb} {label:<17} -> {res}")
    leads = [r for r in results if "Store rules fail!" not in r[3] and not r[3].startswith("not sent")]
    say(f"  {len(leads)} of {len(results)} uploads got an answer other than 'Store rules fail!'.")
    say("  Done. Please run the read-only probe again, and say whether the plug switched"
        " on or off by itself afterwards.")


def find_base(ip):
    for port in PORTS:
        try:
            with urllib.request.urlopen(f"http://{ip}:{port}/setup.xml", timeout=3) as r:
                if b"<root" in r.read():
                    return f"http://{ip}:{port}"
        except Exception:  # noqa: BLE001
            pass
    return None


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def main():
    global VERBOSE, OUT_DIR, NETLOG
    ap = argparse.ArgumentParser(description="Wemo RTOS schedule probe (GitHub issue 43)")
    ap.add_argument("ips", nargs="*", help="plug IP addresses (default: find them on the network)")
    ap.add_argument("--write-tests", action="store_true",
                    help="also try uploads; may change or clear the plug's schedules")
    ap.add_argument("--verbose", action="store_true", help="print every request and reply in full")
    a = ap.parse_args()
    VERBOSE = a.verbose
    interactive = not a.ips and getattr(sys, "frozen", False)

    for stream in (sys.stdout, sys.stderr):
        try:  # a Windows console can't print every character a plug may send
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    OUT_DIR = ""
    for parent in (app_dir(), os.path.expanduser("~")):
        for n in range(1, 100):
            path = os.path.join(parent, f"rtos-probe-{stamp}" + (f"-{n}" if n > 1 else ""))
            if os.path.exists(path):
                continue
            try:
                os.makedirs(path)
                OUT_DIR = path
            except OSError:
                pass
            break
        if OUT_DIR:
            break
    if not OUT_DIR:
        sys.exit("Can't create a results folder next to the program or in your home folder.")
    NETLOG = open(os.path.join(OUT_DIR, "network.log"), "w", encoding="utf-8")
    say(f"Wemo RTOS probe {TOOL_VERSION} | {datetime.datetime.now().astimezone().isoformat()} | "
        f"Python {sys.version.split()[0]} | {sys.platform}")
    say(f"Mode: {'READ-ONLY + WRITE TESTS' if a.write_tests else 'read-only'}")

    bases = []
    if a.ips:
        for ip in a.ips:
            b = find_base(ip)
            if b:
                bases.append(b)
            else:
                say(f"No Wemo device answered on {ip} (ports {PORTS})")
    else:
        say("\nLooking for Wemo devices (SSDP)...")
        for url in ssdp_discover():
            b = url.rsplit("/", 1)[0]
            if b not in bases:
                bases.append(b)
        say(f"Found {len(bases)}: {', '.join(bases) or 'none'}")
        if not bases:
            say("Nothing answered. Run it again with the plug addresses, e.g. rtos_probe 192.168.1.50")

    if a.write_tests:
        if not a.ips:
            say("--write-tests needs the plug address on the command line. Skipping write tests.")
        else:
            print("\nWRITE TESTS can replace or clear the schedules stored on: " + ", ".join(a.ips))
            print("Use them only on a factory-reset plug with no schedules you want to keep.")
            if input('Type YES to continue: ').strip() != "YES":
                say("Write tests cancelled; running read-only.")
                a.write_tests = False

    for b in bases:
        try:
            probe(b, a.write_tests and bool(a.ips))
        except Exception as e:  # noqa: BLE001
            say(f"Probe of {b} stopped: {type(e).__name__}: {e}")

    NETLOG.close()
    with open(os.path.join(OUT_DIR, "report.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(REPORT) + "\n")
    archive = shutil.make_archive(OUT_DIR, "zip", OUT_DIR)
    print(f"\nResults: {OUT_DIR}\nZip to attach to GitHub issue 43: {archive}")
    print("Identifiers are masked, but please look through it before posting.")
    if interactive:
        input("\nPress Enter to close.")


if __name__ == "__main__":
    main()
