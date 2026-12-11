"""Where the desktop app finds the Wemo Ops Server (GitHub issue 22)."""
import os

import pytest

from conftest import load_desktop_functions

SERVER_PORT = 5050
LOCAL = f"http://localhost:{SERVER_PORT}"


@pytest.fixture
def fns():
    ns = load_desktop_functions(["normalize_server_url", "resolve_server_url"], os=os,
                                SERVER_PORT=SERVER_PORT, LOCAL_SERVER_URL=LOCAL)
    return ns["normalize_server_url"], ns["resolve_server_url"]


@pytest.mark.parametrize("given,expected", [
    ("", ""), (None, ""), ("   ", ""),
    ("homelab.local", "http://homelab.local:5050"),
    ("192.168.1.10", "http://192.168.1.10:5050"),
    ("192.168.1.10:8080", "http://192.168.1.10:8080"),
    ("http://nas/", "http://nas:5050"),
    ("http://nas:5050/", "http://nas:5050"),
    ("https://wemo.example.lan", "https://wemo.example.lan"),       # reverse proxy: no port added
    ("http://[fd00::10]", "http://[fd00::10]:5050"),
    ("http://[fd00::10]:6000", "http://[fd00::10]:6000"),
    (" homelab.local/ ", "http://homelab.local:5050"),
])
def test_normalize(fns, given, expected):
    assert fns[0](given) == expected


def test_resolve(fns, monkeypatch):
    _, resolve = fns
    monkeypatch.delenv("WEMO_OPS_SERVER_URL", raising=False)
    assert resolve({}) == (LOCAL, False)
    assert resolve({"server_url": "nas"}) == (LOCAL, False)  # local service still on
    assert resolve({"server_url": "nas", "use_local_service": False}) == ("http://nas:5050", True)
    assert resolve({"server_url": "", "use_local_service": False}) == (LOCAL, False)
    monkeypatch.setenv("WEMO_OPS_SERVER_URL", "10.0.0.5")
    assert resolve({"server_url": "nas", "use_local_service": False}) == ("http://10.0.0.5:5050", True)
