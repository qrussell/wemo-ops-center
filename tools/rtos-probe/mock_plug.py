"""Simulated RTOS Wemo plug for testing rtos_probe.py in CI (no hardware needed).

Serves a WSP080-like setup.xml and service descriptions on 127.0.0.1:<port>
and answers SOAP calls the way 4.00.x firmware is reported to: GetRulesDBPath
returns the placeholder path, StoreRules answers "Store rules fail!", and any
action it doesn't know gets UPnP error 401 Invalid Action.

    python mock_plug.py [port]          (default 49153; Ctrl+C to stop)

The serial number, MAC and HomeKit code below are fake; check_output() checks
that none of them appear in the probe's results.
"""
import http.server, os, re, sys, time, zipfile

SERIAL, MAC, HKCODE = "221999K0123456", "C4411E000ABC", "123-45-678"
HKPAYLOAD = "X-HM://0023ISYWY7QXZ"   # HomeKit setup payload: encodes the setup code
BUSY = {"until": 0.0, "done": False}  # first StoreRules hangs the web server briefly, like a real plug
UDN = f"uuid:Socket-1_0-{SERIAL}"

SERVICES = [
    ("WiFiSetup", "setupservice.xml", ["GetApList", "GetNetworkList", "ConnectHomeNetwork", "GetNetworkStatus"]),
    ("smartsetup", "smartsetup.xml", ["PairAndRegister", "GetRegistrationData", "GetRegistrationStatus"]),
    ("metainfo", "metainfoservice.xml", ["GetMetaInfo", "GetExtMetaInfo"]),
    ("timesync", "timesyncservice.xml", ["TimeSync"]),
    ("basicevent", "eventservice.xml", ["SetBinaryState", "GetBinaryState", "SimulateOverTemp", "GetFriendlyName",
                                        "ChangeFriendlyName", "GetIconVersion", "ReSetup", "setHKSetupState",
                                        "getHKSetupState", "GetHKSetupInfo", "removeHomekitData",
                                        "SetAwayRuleTask", "NotifyManualToggle", "GetSimulatedRuleData"]),
    ("rules", "rulesservice.xml", ["GetRulesDBPath", "StoreRules"]),
    ("deviceinfo", "deviceinfoservice.xml", ["GetInformation", "GetDeviceInformation"]),
    ("firmwareupdate", "firmwareupdate.xml", ["UpdateFirmware", "GetFirmwareVersion"]),
    ("manufacture", "manufacture.xml", ["GetManufactureData"]),
]

SETUP = ('<?xml version="1.0"?><root xmlns="urn:Belkin:device-1-0"><device><rtos>1</rtos>'
         '<deviceType>urn:Belkin:device:controllee:1</deviceType><friendlyName>Test Plug</friendlyName>'
         f'<serialNumber>{SERIAL}</serialNumber><modelName>Socket</modelName>'
         '<modelDescription>Belkin Plugin Socket 1.0</modelDescription>'
         f'<UDN>{UDN}</UDN><hwVersion>v4</hwVersion><macAddress>{MAC}</macAddress>'
         '<firmwareVersion>WEMO_WW_4.00.20101902.PVT-RTOS-SNSV4</firmwareVersion>'
         f'<hkSetupCode>{HKCODE}</hkSetupCode><binaryState>0</binaryState><new_algo>1</new_algo><serviceList>'
         + "".join(f'<service><serviceType>urn:Belkin:service:{n}:1</serviceType>'
                   f'<serviceId>urn:Belkin:serviceId:{n}1</serviceId><controlURL>/upnp/control/{n}1</controlURL>'
                   f'<eventSubURL>/upnp/event/{n}1</eventSubURL><SCPDURL>/{f}</SCPDURL></service>'
                   for n, f, _ in SERVICES)
         + '</serviceList></device></root>')


def scpd(actions):
    return ('<?xml version="1.0"?><scpd xmlns="urn:Belkin:service-1-0"><actionList>'
            + "".join(f"<action><name>{a}</name></action>" for a in actions) + "</actionList></scpd>")


FILES = {"/setup.xml": SETUP, **{f"/{f}": scpd(a) for _, f, a in SERVICES}}
ANSWERS = {
    "GetRulesDBPath": "<RulesDBPath>http://123.456.789.0:49152/rules.db</RulesDBPath>",
    "StoreRules": "<errorInfo>Store rules fail!</errorInfo>",
    "GetBinaryState": "<BinaryState>0</BinaryState>",
    "GetMetaInfo": f"<MetaInfo>{MAC}|{SERIAL}|Plugin Device|WeMo_WW_4.00|WeMo.Switch|Socket</MetaInfo>",
    "GetFirmwareVersion": "<FirmwareVersion>FirmwareVersion:WEMO_WW_4.00.20101902.PVT-RTOS-SNSV4</FirmwareVersion>",
    "GetSimulatedRuleData": "<RuleData>-1|0|0|</RuleData>",
    "GetDeviceInformation": f"<DeviceInformation>{MAC}|{SERIAL}|1|0|v4|{HKPAYLOAD}|"
                            "WEMO_WW_4.00.20101902.PVT-RTOS-SNSV4</DeviceInformation>",
}


class Plug(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/xml")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def busy(self):
        if time.monotonic() < BUSY["until"]:
            self.close_connection = True   # drop the request, no reply
            return True
        return False

    def do_GET(self):
        if self.busy():
            return
        body = FILES.get(self.path)
        self.reply(200 if body else 404, body or "")

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.busy():
            return
        action = self.headers.get("SOAPACTION", "").strip('"').split("#")[-1]
        env = '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>{}</s:Body></s:Envelope>'
        if action == "StoreRules" and not BUSY["done"]:
            BUSY["done"] = True
            BUSY["until"] = time.monotonic() + 5
        if action in ANSWERS:
            self.reply(200, env.format(f'<u:{action}Response>{ANSWERS[action]}</u:{action}Response>'))
        else:
            self.reply(500, env.format('<s:Fault><faultstring>UPnPError</faultstring><detail><UPnPError>'
                                       '<errorCode>401</errorCode><errorDescription>Invalid Action'
                                       '</errorDescription></UPnPError></detail></s:Fault>'))


def check_output(folder):
    """Fail if the probe's results are missing pieces or leak the fake identifiers."""
    zips = [f for f in os.listdir(folder) if f.startswith("rtos-probe-") and f.endswith(".zip")]
    assert zips, f"no results zip in {folder}"
    writes = 0
    for z in zips:
        with zipfile.ZipFile(os.path.join(folder, z)) as zf:
            names = set(zf.namelist())
            assert {"report.txt", "network.log"} <= names, f"{z}: {names}"
            text = "".join(zf.read(n).decode("utf-8", "replace") for n in names)
        for secret in (SERIAL, MAC, HKCODE, HKPAYLOAD.split("//")[1]):
            assert secret not in text, f"{z}: {secret} not masked"
        if "Looking for Wemo devices" in text:  # discovery run: may find no plug, or real ones
            print(f"ok {z}: discovery run, {len(text)} chars")
            continue
        for expect in ("Invalid Action", "123.456.789.0", ">> POST", "<< HTTP 200"):
            assert expect in text, f"{z}: '{expect}' missing"
        wrote = "Store rules fail!" in text
        if wrote:
            assert "Write test summary" in text and "plug answers again" in text, f"{z}: no write pacing"
        writes += wrote
        print(f"ok {z}: {len(text)} chars, identifiers masked, " + ("write tests ran" if wrote else "read-only"))
    if "write" in sys.argv:
        assert writes, "no results zip has write tests"


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "check":
        check_output(sys.argv[2])
    else:
        port = int(sys.argv[1]) if len(sys.argv) > 1 else 49153
        print(f"Simulated RTOS plug on http://127.0.0.1:{port}/setup.xml")
        http.server.ThreadingHTTPServer(("127.0.0.1", port), Plug).serve_forever()
