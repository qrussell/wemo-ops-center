"""A simulated Wemo plug with a rules database, for device_rules tests.

It behaves like a Wemo Mini on firmware 2.00.11565 as far as we know it:
FetchRules gives a version and a path, the rules file is served as a zip
(404 while there are no rules), StoreRules takes the next version as a
base64 zip. Switches on the instance make it misbehave in the ways the
guards in device_rules.py are there for.
"""
import base64
import io
import re
import zipfile

from pywemo.exceptions import HTTPNotOkException


class _Response:
    def __init__(self, content):
        self.content = content


class FakeRulesService:
    actions = {"FetchRules": None, "StoreRules": None}

    def __init__(self, plug):
        self.plug = plug

    def FetchRules(self):
        p = self.plug
        p.fetch_count += 1
        if p.on_fetch: p.on_fetch(p)
        if p.fetch_error: raise p.fetch_error
        path = p.path_override if p.path_override is not None else ("rules.db" if p.version else "")
        return {"ruleDbVersion": str(p.version), "ruleDbPath": path}

    def StoreRules(self, ruleDbVersion, processDb, ruleDbBody):
        p = self.plug
        p.store_calls.append({"version": ruleDbVersion, "processDb": processDb})
        if p.refuse_store: return {"errorInfo": p.refuse_store}
        m = re.fullmatch(r"&lt;!\[CDATA\[(.*)\]\]&gt;", ruleDbBody, re.S)
        assert m, "StoreRules body must be wrapped in an escaped CDATA section"
        if p.ignore_store: return {"errorInfo": "Successfull"}
        p.zip_bytes = base64.b64decode(m.group(1))
        p.version = int(ruleDbVersion)
        return {"errorInfo": "Successfull"}


class FakeSession:
    def __init__(self, plug):
        self.plug = plug

    def get(self, url):
        p = self.plug
        p.downloads.append(url)
        if p.download_error: raise p.download_error
        if p.download_body is not None: return _Response(p.download_body)
        if not p.zip_bytes: raise HTTPNotOkException("404 Not Found")
        return _Response(p.zip_bytes)


class FakeTimeSync:
    actions = {"TimeSync": None}

    def __init__(self, plug):
        self.plug = plug

    def TimeSync(self, **kwargs):
        self.plug.time_syncs.append(kwargs)


class FakePlug:
    def __init__(self, name="Lamp", udn="uuid:Socket-1_0-TEST0001", host="192.168.1.50"):
        self.name, self.udn, self.host, self.port = name, udn, host, 49153
        self.version = 0
        self.zip_bytes = None
        # Misbehaviour switches
        self.fetch_error = None       # exception from FetchRules
        self.download_error = None    # exception when downloading the rules file
        self.download_body = None     # bytes served instead of the real file (e.g. b"")
        self.path_override = None     # ruleDbPath to report instead of the real one
        self.refuse_store = None      # errorInfo text StoreRules answers with
        self.ignore_store = False     # StoreRules says success but keeps the old rules
        self.on_fetch = None          # callback(plug) before every FetchRules
        # Records
        self.fetch_count = 0
        self.downloads, self.store_calls, self.time_syncs = [], [], []
        self.rules = FakeRulesService(self)
        self.session = FakeSession(self)
        self.timesync = FakeTimeSync(self)

    def load_db(self, db_bytes, version=1, inner="temppluginRules.db"):
        """Put a rules DB on the plug, as if another app had saved it."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z: z.writestr(inner, db_bytes)
        self.zip_bytes, self.version = buf.getvalue(), version

    def db_bytes(self):
        with zipfile.ZipFile(io.BytesIO(self.zip_bytes)) as z:
            return z.read(z.namelist()[0])
