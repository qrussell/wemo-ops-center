"""Clock sync arguments (GitHub issue 32) in several time zones.

TimeZone is the standard UTC offset in hours and dst says whether daylight
saving time is in effect. Whether the firmware wants that, or the current
offset including DST (pywemo PR 1021), can only be settled on a real plug.
"""
import os
import time

import pytest

import wemo_server as ws
from conftest import load_desktop_functions

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset (not on Windows)")

WINTER = 1797000000  # 12 Dec 2026
SUMMER = 1815000000  # 7 Jul 2027

# POSIX TZ strings, so no time zone database is needed in CI.
CASES = [
    ("UTC0", WINTER, {"TimeZone": "0", "dst": 0, "DstSupported": 0}),
    ("EST5EDT,M3.2.0,M11.1.0", WINTER, {"TimeZone": "-5", "dst": 0, "DstSupported": 1}),
    ("EST5EDT,M3.2.0,M11.1.0", SUMMER, {"TimeZone": "-5", "dst": 1, "DstSupported": 1}),
    ("IST-5:30", WINTER, {"TimeZone": "5.5", "dst": 0, "DstSupported": 0}),
    ("<+0545>-5:45", WINTER, {"TimeZone": "5.75", "dst": 0, "DstSupported": 0}),
    ("NST3:30NDT,M3.2.0,M11.1.0", SUMMER, {"TimeZone": "-3.5", "dst": 1, "DstSupported": 1}),
    # Southern hemisphere: daylight saving time in December
    ("AEST-10AEDT,M10.1.0,M4.1.0/3", WINTER, {"TimeZone": "10", "dst": 1, "DstSupported": 1}),
    ("AEST-10AEDT,M10.1.0,M4.1.0/3", SUMMER, {"TimeZone": "10", "dst": 0, "DstSupported": 1}),
]


@pytest.fixture
def tz():
    old = os.environ.get("TZ")
    def set_tz(value):
        os.environ["TZ"] = value; time.tzset()
    yield set_tz
    if old is None: os.environ.pop("TZ", None)
    else: os.environ["TZ"] = old
    time.tzset()


@pytest.mark.parametrize("zone,when,expected", CASES)
def test_server_timesync_args(tz, zone, when, expected):
    tz(zone)
    assert ws.timesync_args(when) == {"UTC": when, **expected}


@pytest.mark.parametrize("zone,when,expected", CASES)
def test_desktop_app_sends_the_same(tz, zone, when, expected):
    # The desktop app keeps its own copy; the two must never drift apart.
    desktop = load_desktop_functions(["timesync_args"], time=time)["timesync_args"]
    tz(zone)
    assert desktop(when) == ws.timesync_args(when)
