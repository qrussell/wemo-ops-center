"""Schedules stored on the plug (device_rules.py), against a simulated plug.

These pin the rule layout that real plugs run (confirmed on a Wemo Mini,
firmware 2.00.11565, 11 Dec 2026) and every guard that stops the app from
wiping or corrupting a plug's rules. Whether a plug actually fires a rule
can only be checked on hardware.
"""
import os
import sqlite3
import tempfile
import zipfile

import pytest

import device_rules as dr
from fake_plug import FakePlug
from pywemo.exceptions import HTTPNotOkException


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(dr.time, "sleep", lambda s: None)


@pytest.fixture
def plug():
    return FakePlug()


@pytest.fixture
def backups(tmp_path):
    return str(tmp_path / "rules-backups")


def query(db_bytes, sql, args=()):
    fd, path = tempfile.mkstemp(suffix=".db"); os.close(fd)
    try:
        with open(path, "wb") as f: f.write(db_bytes)
        con = sqlite3.connect(path)
        try: return con.execute(sql, args).fetchall()
        finally: con.close()
    finally:
        os.remove(path)


def other_app_db(*rules):
    """A rules DB as another app (e.g. the Wemo app) would leave it.
    rules: (rule_id, name, start_secs, action, day_ids)"""
    con, path = dr._open_db(None)
    for rid, name, secs, act, day_ids in rules:
        con.execute("INSERT INTO RULES (RuleID,Name,Type,RuleOrder,StartDate,EndDate,State,Sync) "
                    "VALUES (?,?,'Simple Switch',2,'12201983','12201983','1','NOSYNC')", (rid, name))
        for d in day_ids:
            con.execute("INSERT INTO RULEDEVICES (RuleID,DeviceID,GroupID,DayID,StartTime,RuleDuration,StartAction,"
                        "EndAction,SensorDuration,Type,Value,Level,ZBCapabilityStart,ZBCapabilityEnd,OnModeOffset,"
                        "OffModeOffset,CountdownTime,EndTime) VALUES (?,?,0,?,?,0,?,?,2,-1,-1,-1,'','',0,0,-1,-1)",
                        (rid, "uuid:Socket-1_0-TEST0001", d, secs, act, act))
    return dr._close_db(con, path)


def names_on(plug):
    return sorted(r["name"] for r in dr.rules_from_db(plug.db_bytes())) if plug.zip_bytes else []


# --- Day and time helpers ---------------------------------------------------

def test_day_ids_match_firmware():
    # App: 0 = Monday ... 6 = Sunday. Firmware: 1 = Sunday ... 7 = Saturday.
    assert [dr.day_index_to_dayid(i) for i in range(7)] == [2, 3, 4, 5, 6, 7, 1]
    assert [dr.dayid_to_day_index(d) for d in range(1, 8)] == [6, 0, 1, 2, 3, 4, 5]


@pytest.mark.parametrize("text,secs", [("00:00", 0), ("07:05", 25500), ("23:59", 86340), (" 18:30 ", 66600), ("", None), (None, None)])
def test_parse_hhmm(text, secs):
    assert dr.parse_hhmm(text) == secs


@pytest.mark.parametrize("bad", ["24:00", "12:60", "noon", "12", "-1:30"])
def test_parse_hhmm_rejects(bad):
    with pytest.raises(ValueError):
        dr.parse_hhmm(bad)


def test_secs_to_hhmm():
    assert dr.secs_to_hhmm(66600) == "18:30"
    assert dr.secs_to_hhmm(-2) is None and dr.secs_to_hhmm(86400) is None and dr.secs_to_hhmm(None) is None


# --- The rule layout plugs actually run ------------------------------------------

def test_on_off_schedule_uses_simple_switch_layout(plug, backups):
    dr.add_schedule(plug, "Porch", "18:30", "23:00", [0, 2, 4], backups)

    rules = query(plug.db_bytes(), "SELECT RuleID, Name, Type, RuleOrder, StartDate, EndDate, State, Sync FROM RULES ORDER BY RuleID")
    assert rules == [
        (1, "WOC: Porch (ON)", "Simple Switch", 2, "12201983", "12201983", "1", "NOSYNC"),
        (2, "WOC: Porch (OFF)", "Simple Switch", 2, "12201983", "12201983", "1", "NOSYNC"),
    ]
    rows = query(plug.db_bytes(), "SELECT RuleID, DeviceID, GroupID, DayID, StartTime, RuleDuration, StartAction, "
                 "EndAction, SensorDuration, Type, Value, Level, OnModeOffset, OffModeOffset, CountdownTime, EndTime "
                 "FROM RULEDEVICES ORDER BY RuleID, DayID")
    udn = plug.udn
    # One row per day (Mon=2, Wed=4, Fri=6), StartAction = EndAction, no end time.
    assert rows == [(1, udn, 0, d, 66600, 0, 1.0, 1.0, 2, -1, -1, -1, 0, 0, -1, -1) for d in (2, 4, 6)] + \
                   [(2, udn, 0, d, 82800, 0, 0.0, 0.0, 2, -1, -1, -1, 0, 0, -1, -1) for d in (2, 4, 6)]


def test_single_time_schedule_is_one_rule(plug, backups):
    dr.add_schedule(plug, "Night", "", "23:15", range(7), backups)
    assert names_on(plug) == ["WOC: Night"]
    rows = query(plug.db_bytes(), "SELECT DayID, StartTime, StartAction, EndAction, EndTime FROM RULEDEVICES ORDER BY DayID")
    assert rows == [(d, 83700, 0.0, 0.0, -1) for d in range(1, 8)]


def test_store_call_and_read_back(plug, backups):
    plug.load_db(other_app_db((7, "Kitchen", 3600, 1.0, [1])), version=4, inner="rules.db")
    dr.add_schedule(plug, "Porch", "18:30", "", [6], backups)
    assert plug.store_calls == [{"version": 5, "processDb": 1}]
    assert plug.version == 5
    with zipfile.ZipFile(__import__("io").BytesIO(plug.zip_bytes)) as z:
        assert z.namelist() == ["rules.db"]  # keeps the file name the plug used
    # New rule ids continue after the existing ones
    assert [r["id"] for r in dr.rules_from_db(plug.db_bytes())] == [7, 8]


def test_read_rules_round_trip(plug, backups):
    dr.add_schedule(plug, "Porch", "18:30", "23:00", [5, 6], backups)
    _, rules = dr.list_rules(plug)
    assert [(r["name"], r["on"], r["off"], r["days"], r["ours"], r["enabled"]) for r in rules] == [
        ("WOC: Porch (ON)", "18:30", None, [5, 6], True, True),
        ("WOC: Porch (OFF)", None, "23:00", [5, 6], True, True),
    ]
    assert dr.describe_rule(rules[0]) == "[SaSu] on 18:30  Porch (ON)  (made by Wemo Ops)"


def test_reads_v560_time_interval_rules():
    # Plugs may still hold the single Time Interval rule v5.6.0 wrote; it must still list.
    con, path = dr._open_db(None)
    con.execute("INSERT INTO RULES VALUES (1,'WOC: Old','Time Interval',2,'12201983','12201983','1','NOSYNC')")
    con.execute("INSERT INTO RULEDEVICES (RuleID,DeviceID,DayID,StartTime,EndTime,StartAction,EndAction,OnModeOffset,OffModeOffset) "
                "VALUES (1,'u',2,3600,7200,1,0,0,0)")
    (rule,) = dr.rules_from_db(dr._close_db(con, path))
    assert (rule["on"], rule["off"], rule["days"]) == ("01:00", "02:00", [0])


def test_add_schedule_syncs_clock_first(plug, backups):
    dr.add_schedule(plug, "Porch", "18:30", "", [0], backups, timesync_args=lambda: {"UTC": 1, "TimeZone": "-5", "dst": 0, "DstSupported": 1})
    assert plug.time_syncs == [{"UTC": 1, "TimeZone": "-5", "dst": 0, "DstSupported": 1}]


@pytest.mark.parametrize("on,off,days,msg", [
    ("", "", [0], "Enter an ON time"),
    ("08:00", "", [], "at least one day"),
    ("08:00", "08:00", [0], "can't be the same"),
])
def test_add_schedule_input_checks(plug, backups, on, off, days, msg):
    with pytest.raises(dr.RulesError, match=msg):
        dr.add_schedule(plug, "X", on, off, days, backups)
    assert plug.store_calls == []


def test_duplicate_name_refused(plug, backups):
    dr.add_schedule(plug, "Porch", "18:30", "", [0], backups)
    for on, off in (("19:00", ""), ("19:00", "20:00")):
        with pytest.raises(dr.RulesError, match="already has a schedule called 'Porch'"):
            dr.add_schedule(plug, "Porch", on, off, [0], backups)
    assert len(plug.store_calls) == 1


# --- Guards: never wipe or overwrite rules by mistake ------------------------------

def test_existing_rules_are_kept(plug, backups):
    plug.load_db(other_app_db((1, "Kitchen", 3600, 1.0, [1, 2])), version=3)
    dr.add_schedule(plug, "Porch", "18:30", "", [0], backups)
    assert names_on(plug) == ["Kitchen", "WOC: Porch"]


@pytest.mark.parametrize("problem", [
    {"download_error": HTTPNotOkException("500 Server Error")},
    {"download_error": ConnectionError("reset")},
    {"download_body": b""},                 # 200 with an empty body
    {"path_override": ""},                  # version above 0 but no path
    {"download_body": b"not a zip"},
])
def test_unreadable_rules_are_never_overwritten(plug, backups, problem):
    plug.load_db(other_app_db((1, "Kitchen", 3600, 1.0, [1])), version=3)
    before = plug.zip_bytes
    for k, v in problem.items(): setattr(plug, k, v)
    with pytest.raises(dr.RulesError, match="Nothing was changed"):
        dr.add_schedule(plug, "Porch", "18:30", "", [0], backups)
    for call in (lambda: dr.clear_all(plug, backups), lambda: dr.delete_schedule(plug, 1, backups),
                 lambda: dr.set_enabled(plug, 1, False, backups)):
        with pytest.raises(dr.RulesError):
            call()
    assert plug.store_calls == [] and plug.zip_bytes == before


def test_plug_with_no_rules_reads_as_empty(plug):
    # Version 0 and a 404 for the file is how a plug with no rules answers.
    state, rules = dr.list_rules(plug)
    assert (state["version"], state["db"], rules) == (0, None, [])
    plug.path_override = "rules.db"  # some firmware still reports a path
    assert dr.fetch(plug)["db"] is None


def test_fetch_rules_failure(plug):
    plug.fetch_error = RuntimeError("timeout")
    with pytest.raises(dr.RulesError, match="didn't answer"):
        dr.fetch(plug)


def test_relative_and_absolute_rules_paths(plug):
    plug.load_db(other_app_db(), version=1)
    dr.fetch(plug)
    plug.path_override = "http://192.168.1.50:49153/rules.db"
    dr.fetch(plug)
    assert plug.downloads == ["http://192.168.1.50:49153/rules.db"] * 2


def test_rules_changed_since_read(plug, backups):
    plug.load_db(other_app_db((1, "Kitchen", 3600, 1.0, [1])), version=3)

    def other_app_writes(p):
        if p.fetch_count == 2:  # between our read and our write
            p.load_db(other_app_db((1, "Kitchen", 3600, 1.0, [1]), (2, "Hall", 7200, 0.0, [1])), version=4)
    plug.on_fetch = other_app_writes
    with pytest.raises(dr.RulesError, match="changed since they were read"):
        dr.add_schedule(plug, "Porch", "18:30", "", [0], backups)
    assert plug.store_calls == [] and names_on(plug) == ["Hall", "Kitchen"]


def test_plug_refuses_store(plug, backups):
    plug.refuse_store = "Store rules fail!"  # what RTOS firmware 4.00.x answers
    with pytest.raises(dr.RulesError, match="store rules fail"):
        dr.add_schedule(plug, "Porch", "18:30", "", [0], backups)


def test_read_back_mismatch_reported(plug, backups):
    plug.ignore_store = True
    with pytest.raises(dr.RulesError, match="reading its rules back didn't show the change"):
        dr.add_schedule(plug, "Porch", "18:30", "", [0], backups)


# --- Backups, delete, enable/disable, clear, restore ---------------------------

def test_backup_before_every_write(plug, backups):
    plug.load_db(other_app_db((1, "Kitchen", 3600, 1.0, [1])), version=3)
    original = plug.zip_bytes
    path = dr.add_schedule(plug, "Porch", "18:30", "", [0], backups)
    assert os.path.basename(path).startswith("Lamp_v3_") and open(path, "rb").read() == original


def test_no_backup_when_plug_had_no_rules(plug, backups):
    assert dr.add_schedule(plug, "Porch", "18:30", "", [0], backups) is None


def test_backup_name_is_safe_for_any_device_name(plug, backups):
    plug.name = "../..\\evil:name*?"
    plug.load_db(other_app_db(), version=1)
    path = dr.backup(plug, dr.fetch(plug), backups)
    assert os.path.dirname(path) == backups and "/" not in os.path.basename(path)[:-4].replace("_", "")


def test_delete_only_our_rules(plug, backups):
    plug.load_db(other_app_db((1, "Kitchen", 3600, 1.0, [1])), version=3)
    dr.add_schedule(plug, "Porch", "18:30", "23:00", [0], backups)
    with pytest.raises(dr.RulesError, match="Only schedules made by Wemo Ops Center"):
        dr.delete_schedule(plug, 1, backups)
    dr.delete_schedule(plug, 2, backups)
    assert names_on(plug) == ["Kitchen", "WOC: Porch (OFF)"]
    assert query(plug.db_bytes(), "SELECT COUNT(*) FROM RULEDEVICES WHERE RuleID=2") == [(0,)]
    with pytest.raises(dr.RulesError, match="no longer on the plug"):
        dr.delete_schedule(plug, 2, backups)


def test_set_enabled(plug, backups):
    plug.load_db(other_app_db((1, "Kitchen", 3600, 1.0, [1])), version=3)
    dr.set_enabled(plug, 1, False, backups)
    assert dr.rules_from_db(plug.db_bytes())[0]["enabled"] is False
    dr.set_enabled(plug, 1, True, backups)
    assert dr.rules_from_db(plug.db_bytes())[0]["enabled"] is True


def test_clear_all_backs_up_first(plug, backups):
    assert dr.clear_all(plug, backups) is None  # nothing to clear
    plug.load_db(other_app_db((1, "Kitchen", 3600, 1.0, [1])), version=3)
    path = dr.clear_all(plug, backups)
    assert os.path.exists(path) and names_on(plug) == []


def test_restore(plug, backups):
    plug.load_db(other_app_db((1, "Kitchen", 3600, 1.0, [1])), version=3)
    saved = dr.clear_all(plug, backups)
    dr.restore(plug, saved, backups)
    assert names_on(plug) == ["Kitchen"]


def test_restore_rejects_non_backup(plug, backups, tmp_path):
    junk = tmp_path / "junk.zip"; junk.write_bytes(b"hello")
    with pytest.raises(dr.RulesError, match="isn't a Wemo rules backup"):
        dr.restore(plug, str(junk), backups)
    assert plug.store_calls == []


def test_supports_rules():
    assert dr.supports_rules(FakePlug())
    class NoRules: rules = None
    assert not dr.supports_rules(NoRules())


# --- Converting between plug rules and Wemo Ops schedules ------------------------

def test_rule_to_jobs_and_back():
    rule = {"type": "Simple Switch", "days": [0, 1], "on": "18:30", "off": "sunset-15"}
    jobs, problem = dr.rule_to_jobs(rule, "Lamp")
    assert problem is None
    assert [(j["action"], j["type"], j["value"], j["offset_dir"]) for j in jobs] == [
        ("Turn ON", "Time (Fixed)", "18:30", 1), ("Turn OFF", "Sunset", "15", -1)]
    assert jobs[0]["id"] != jobs[1]["id"]
    assert dr.job_to_rule_args(jobs[0]) == ("18:30", "", [0, 1], None)
    assert "sunrise or sunset" in dr.job_to_rule_args(jobs[1])[3]


def test_rule_to_jobs_refuses_other_types():
    assert dr.rule_to_jobs({"type": "Away Mode", "days": [0], "on": "1:00", "off": None}, "L")[0] == []
    assert dr.job_to_rule_args({"type": "Time (Fixed)", "action": "Toggle", "value": "10:00"})[3]
    assert dr.job_to_rule_args({"type": "Time (Fixed)", "action": "Turn ON", "value": "25:00"})[3]


def test_sun_rule_times_read_back():
    assert dr._when(dr.SUNSET, -900) == "sunset-15"
    assert dr._when(dr.SUNRISE, 1800) == "sunrise+30"
    assert dr._when(dr.SUNRISE, 0) == "sunrise"
