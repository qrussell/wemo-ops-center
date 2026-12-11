"""The Wemo Ops Server's HTTP API (wemo_server.py), with simulated devices.

Flask's test client calls the routes directly: no port is opened, nothing
is scanned and no real device is touched.
"""
import json
import threading

import pytest

import wemo_server as ws


class FakeSwitch:
    def __init__(self, name, mac, host="192.168.1.20", state=0):
        self.name, self.mac, self.host, self.port = name, mac, host, 49153
        self.serial_number, self.udn = f"SN{mac[-4:]}", f"uuid:Socket-1_0-{mac}"
        self.state, self.calls = state, []
        self.timesync = None

    def on(self): self.calls.append("on"); self.state = 1
    def off(self): self.calls.append("off"); self.state = 0
    def toggle(self): self.calls.append("toggle"); self.state = 1 - self.state
    def get_state(self, force_update=False): return self.state


# pywemo's device classes can't be built without a real device, so the server's
# Dimmer/Insight checks are pointed at these fakes in the fixture below.
class FakeDimmer(FakeSwitch):
    def set_brightness(self, level): self.calls.append(("brightness", level)); self.state = level


class FakeInsight(FakeSwitch):
    current_power_watts = 12.345
    today_kwh = 0.12345


class FakeTimeSync:
    def __init__(self, fail=False): self.actions, self.fail, self.calls = {"TimeSync": None}, fail, []
    def TimeSync(self, **kw):
        if self.fail: raise RuntimeError("no answer")
        self.calls.append(kw)


class SyncThread:
    """Runs a thread's target at start(), so background work is done when the request returns."""
    def __init__(self, target=None, args=(), kwargs=None, daemon=None): self.t, self.a, self.k = target, args, kwargs or {}
    def start(self): self.t(*self.a, **self.k)


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "SCHEDULE_FILE", str(tmp_path / "schedules.json"))
    monkeypatch.setattr(ws, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(ws, "DEVICES_FILE", str(tmp_path / "devices.json"))
    monkeypatch.setattr(ws, "device_registry", {})
    monkeypatch.setattr(ws, "settings", {})
    monkeypatch.setattr(ws, "scan_status", "Idle")
    monkeypatch.setattr(ws, "get_local_subnets", lambda: ["192.168.1.0/24"])
    monkeypatch.setattr(ws.threading, "Thread", SyncThread)
    monkeypatch.setattr(ws, "Dimmer", FakeDimmer)
    monkeypatch.setattr(ws, "Insight", FakeInsight)
    return ws.app.test_client()


def add(dev):
    ws.register_device(dev)
    return dev


def test_index_and_status(server):
    assert ws.VERSION.encode() in server.get("/").data
    add(FakeSwitch("Lamp", "AA:BB:CC:00:00:01"))
    assert server.get("/api/status").json == {"status": "online", "scan_status": "Idle", "device_count": 1, "version": ws.VERSION}


def test_devices_list_and_same_name_labels(server):
    add(FakeSwitch("Wemo Mini", "AA:BB:CC:00:12:34"))
    add(FakeSwitch("Wemo Mini", "AA:BB:CC:00:56:78", host="192.168.1.21"))
    add(FakeDimmer("Hall", "AA:BB:CC:00:00:03", host="192.168.1.22"))
    devs = {d["name"]: d for d in server.get("/api/devices").json}
    assert set(devs) == {"Wemo Mini (1234)", "Wemo Mini (5678)", "Hall"}
    assert devs["Hall"]["type"] == "dimmer" and devs["Wemo Mini (1234)"]["type"] == "switch"
    assert "power_w" not in devs["Hall"]


def test_insight_readings(server):
    add(FakeInsight("Fridge", "AA:BB:CC:00:00:09"))
    (dev,) = server.get("/api/devices").json
    assert (dev["power_w"], dev["today_kwh"]) == (12.3, 0.123)


def test_toggle(server):
    lamp = add(FakeSwitch("Lamp", "AA:BB:CC:00:00:01"))
    assert server.post("/api/toggle/Lamp").json == {"status": "ok"}
    assert lamp.calls == ["toggle"] and ws.find_device("Lamp")["state"] == 1
    assert server.post("/api/toggle/Nobody").status_code == 404


def test_toggle_offline_cached_device_is_not_found(server):
    ws.device_registry["cache:Old"] = {"obj": None, "name": "Old", "ip": "192.168.1.9"}
    assert server.post("/api/toggle/Old").status_code == 404


def test_brightness(server):
    hall = add(FakeDimmer("Hall", "AA:BB:CC:00:00:03"))
    assert server.post("/api/brightness/Hall", json={"level": 40}).json == {"status": "ok"}
    assert hall.calls == [("brightness", 40)]
    assert server.post("/api/brightness/Nobody", json={"level": 40}).status_code == 404


def test_bad_brightness_doesnt_leak_error_text(server):
    add(FakeDimmer("Hall", "AA:BB:CC:00:00:03"))
    r = server.post("/api/brightness/Hall", json={"level": "bright"})
    assert r.status_code == 400
    assert "Traceback" not in r.text and "invalid literal" not in r.text and "ValueError" not in r.text


def test_settings_post_merges_with_file(server):
    # The desktop app saved theme/scale since the server last read the file.
    with open(ws.SETTINGS_FILE, "w") as f: json.dump({"theme": "light", "scale": 1.5, "subnets": ["10.0.0.0/24"]}, f)
    r = server.post("/api/settings", json={"subnets": ["10.0.1.0/24"], "connected_subnets": ["x"]})
    assert r.json == {"status": "saved"}
    with open(ws.SETTINGS_FILE) as f: saved = json.load(f)
    assert saved == {"theme": "light", "scale": 1.5, "subnets": ["10.0.1.0/24"]}
    got = server.get("/api/settings").json
    assert got["theme"] == "light" and got["connected_subnets"] == ["192.168.1.0/24"]


def test_sync_clocks(server):
    good = add(FakeSwitch("Lamp", "AA:BB:CC:00:00:01")); good.timesync = FakeTimeSync()
    bad = add(FakeSwitch("Fan", "AA:BB:CC:00:00:02", host="192.168.1.21")); bad.timesync = FakeTimeSync(fail=True)
    add(FakeSwitch("Old", "AA:BB:CC:00:00:03", host="192.168.1.22"))  # no timesync service
    r = server.post("/api/sync_clocks").json
    assert r["synced"] == ["Lamp"] and sorted(r["failed"]) == ["Fan", "Old"]
    assert set(good.timesync.calls[0]) == {"UTC", "TimeZone", "dst", "DstSupported"}


def test_daily_clock_sync_runs_once_a_day(server):
    lamp = add(FakeSwitch("Lamp", "AA:BB:CC:00:00:01")); lamp.timesync = FakeTimeSync()
    ws.sync_clocks(); ws.sync_clocks()
    assert len(lamp.timesync.calls) == 1
    ws.sync_clocks(force=True)
    assert len(lamp.timesync.calls) == 2


def test_scan(server, monkeypatch):
    runs = []
    monkeypatch.setattr(ws, "run_scan_cycle", lambda full=False: runs.append(full))
    assert server.post("/api/scan").json == {"status": "started"} and runs == [True]
    monkeypatch.setattr(ws, "scan_status", "Scanning...")
    assert server.post("/api/scan").json == {"status": "busy"} and runs == [True]


def test_schedules_add_list_delete(server):
    assert server.get("/api/schedules").json == []
    job = {"device": "Lamp", "type": "Time (Fixed)", "action": "Turn ON", "value": "18:30", "days": [0, 1]}
    jid = server.post("/api/schedules", json=job).json["id"]
    (saved,) = server.get("/api/schedules").json
    assert saved == {**job, "id": jid, "offset_dir": 1, "last_run": ""}
    assert server.delete(f"/api/schedules?id={jid}").json == {"status": "deleted"}
    assert server.get("/api/schedules").json == []


def test_schedules_added_in_same_second_get_unique_ids(server, monkeypatch):
    # The web app replays its offline queue in one go; deleting one must not delete the others.
    monkeypatch.setattr(ws.time, "time", lambda: 1_800_000_000.0)
    ids = [server.post("/api/schedules", json={"device": "Lamp", "type": "Time (Fixed)", "action": "Turn ON",
                                               "value": f"0{i}:00"}).json["id"] for i in range(3)]
    assert len(set(ids)) == 3
    server.delete(f"/api/schedules?id={ids[1]}")
    assert [j["id"] for j in server.get("/api/schedules").json] == [ids[0], ids[2]]


def test_schedules_default_days_and_bad_delete(server):
    jid = server.post("/api/schedules", json={"device": "Lamp", "type": "Sunset", "action": "Turn ON", "value": "15", "offset_dir": -1}).json["id"]
    assert server.get("/api/schedules").json[0]["days"] == [0, 1, 2, 3, 4, 5, 6]
    for bad in ("", "?id=", "?id=abc"):
        assert server.delete(f"/api/schedules{bad}").status_code == 400
    assert [j["id"] for j in server.get("/api/schedules").json] == [jid]


def test_device_cache_round_trip(server):
    add(FakeSwitch("Lamp", "AA:BB:CC:00:00:01"))
    ws.save_device_cache()
    ws.device_registry.clear()
    ws.load_device_cache()
    (entry,) = ws.device_registry.values()
    assert entry["obj"] is None and entry["name"] == "Lamp" and entry["ip"] == "192.168.1.20"
    # When the device is found again, the cache placeholder is replaced, not duplicated.
    add(FakeSwitch("Lamp", "AA:BB:CC:00:00:01"))
    assert len(ws.device_registry) == 1 and next(iter(ws.device_registry.values()))["obj"] is not None


@pytest.mark.parametrize("nice,name,virtual", [
    ("Intel(R) Ethernet", "eth0", False), ("Wi-Fi", "wlan0", False),
    ("Tailscale Tunnel", "tailscale0", True), ("vEthernet (WSL)", "x", True), ("", "docker0", True), ("", "utun3", True),
])
def test_virtual_adapters_skipped(nice, name, virtual):
    class Adapter: pass
    a = Adapter(); a.nice_name, a.name = nice, name
    assert ws.is_virtual_adapter(a) is virtual
