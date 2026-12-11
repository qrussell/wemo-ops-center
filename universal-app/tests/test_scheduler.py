"""When schedules run by Wemo Ops fire (wemo_server.run_due_schedules)."""
import datetime
import json

import pytest

import wemo_server as ws
from test_server_api import FakeSwitch

MON_1830 = datetime.datetime(2026, 12, 14, 18, 30, 10)  # a Monday
SOLAR = {"date": "2026-12-14", "sunrise": "07:15", "sunset": "16:35"}


@pytest.fixture
def lamp(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "SCHEDULE_FILE", str(tmp_path / "schedules.json"))
    monkeypatch.setattr(ws, "device_registry", {})
    dev = FakeSwitch("Lamp", "AA:BB:CC:00:00:01")
    ws.register_device(dev)
    return dev


def jobs(*items):
    out = [{"id": n, "device": "Lamp", "action": "Turn ON", "type": "Time (Fixed)", "value": "18:30",
            "offset_dir": 1, "days": [0, 1, 2, 3, 4, 5, 6], "last_run": "", **item} for n, item in enumerate(items)]
    with open(ws.SCHEDULE_FILE, "w") as f: json.dump(out, f)


def saved():
    with open(ws.SCHEDULE_FILE) as f: return json.load(f)


def test_fixed_time_fires_once(lamp):
    jobs({})
    assert ws.run_due_schedules(MON_1830, SOLAR) is True
    assert lamp.calls == ["on"] and saved()[0]["last_run"] == "2026-12-14"
    # Later in the same minute (the loop checks every 30 s): no second run
    assert ws.run_due_schedules(MON_1830 + datetime.timedelta(seconds=30), SOLAR) is False
    assert lamp.calls == ["on"]
    # Next day it runs again
    assert ws.run_due_schedules(MON_1830 + datetime.timedelta(days=1), SOLAR) is True


@pytest.mark.parametrize("change", [{"value": "18:31"}, {"days": [1, 2]}, {"days": []}, {"last_run": "2026-12-14"}])
def test_not_due(lamp, change):
    jobs(change)
    assert ws.run_due_schedules(MON_1830, SOLAR) is False and lamp.calls == []


@pytest.mark.parametrize("action,expected", [("Turn ON", ["on"]), ("Turn OFF", ["off"]), ("Toggle", ["toggle"])])
def test_actions(lamp, action, expected):
    jobs({"action": action})
    ws.run_due_schedules(MON_1830, SOLAR)
    assert lamp.calls == expected


@pytest.mark.parametrize("stype,value,odir,fires_at", [
    ("Sunset", "0", 1, "16:35"),
    ("Sunset", "30", 1, "17:05"),
    ("Sunset", "45", -1, "15:50"),
    ("Sunrise", "15", -1, "07:00"),
    ("Sunrise", "60", 1, "08:15"),
])
def test_sun_offsets(lamp, stype, value, odir, fires_at):
    job = {"type": stype, "value": value, "offset_dir": odir}
    assert ws.schedule_trigger_time(job, "2026-12-14", SOLAR) == fires_at
    jobs(job)
    h, m = map(int, fires_at.split(":"))
    ws.run_due_schedules(MON_1830.replace(hour=h, minute=m), SOLAR)
    assert lamp.calls == ["on"]


def test_sun_job_without_location_is_skipped(lamp):
    jobs({"type": "Sunset", "value": "0"})
    assert ws.run_due_schedules(MON_1830.replace(hour=16, minute=35), None) is False and lamp.calls == []


def test_bad_offset_is_skipped_not_fatal(lamp):
    jobs({"type": "Sunset", "value": "soon"}, {})
    ws.run_due_schedules(MON_1830, SOLAR)
    assert lamp.calls == ["on"]  # the good job still ran


def test_failing_device_doesnt_stop_other_jobs(lamp):
    fan = FakeSwitch("Fan", "AA:BB:CC:00:00:02", host="192.168.1.21")
    fan.on = lambda: (_ for _ in ()).throw(RuntimeError("unreachable"))
    ws.register_device(fan)
    jobs({"device": "Fan"}, {})
    ws.run_due_schedules(MON_1830, SOLAR)
    assert lamp.calls == ["on"] and all(j["last_run"] == "2026-12-14" for j in saved())


def test_old_schedule_with_shared_name_runs_on_every_match(lamp, monkeypatch):
    # Schedules from older versions stored the bare name; with two "Wemo Mini" plugs both must run.
    monkeypatch.setattr(ws, "device_registry", {})
    a, b = FakeSwitch("Wemo Mini", "AA:BB:CC:00:00:0A"), FakeSwitch("Wemo Mini", "AA:BB:CC:00:00:0B", host="192.168.1.30")
    ws.register_device(a); ws.register_device(b)
    jobs({"device": "Wemo Mini"})
    ws.run_due_schedules(MON_1830, SOLAR)
    assert a.calls == ["on"] and b.calls == ["on"]


def test_offline_device_is_skipped(lamp, monkeypatch):
    monkeypatch.setattr(ws, "device_registry", {"cache:Lamp": {"obj": None, "name": "Lamp"}})
    jobs({})
    assert ws.run_due_schedules(MON_1830, SOLAR) is True  # marked as run for today, nothing to switch
