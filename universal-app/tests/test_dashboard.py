"""Dashboard switches in the desktop app keep following their devices after a
scan. Uses the app's own methods with stand-in widgets, so no display is needed.
"""
import ast

import pytest

from conftest import DESKTOP_APP

METHODS = ("render_devices", "build_device_card", "_state_poller", "_update_switch_safe",
           "_update_power_safe", "_power_text")


class Widget:
    """Stands in for any customtkinter widget."""

    def __init__(self, parent=None, command=None, text="", **kwargs):
        self.children, self.command, self.text, self.on = [], command, text, False
        if isinstance(parent, Widget): parent.children.append(self)

    def pack(self, **kwargs): pass
    def configure(self, text=None, **kwargs): self.text = text
    def select(self): self.on = True
    def deselect(self): self.on = False
    def set(self, value): pass
    def destroy(self): pass
    def winfo_children(self): return list(self.children)
    def winfo_ismapped(self): return True


class FakeCtk:
    def __getattr__(self, name): return Widget


class Plug:
    """A device object with pywemo's caching: toggle() uses the last state read."""
    host, mac, serial_number = "192.0.2.10", "00:00:5E:00:53:01", "TEST1"

    def __init__(self, relay):
        self.relay, self.cached = relay, None  # relay is shared by every object for one real plug

    def get_state(self, force_update=False):
        if force_update or self.cached is None: self.cached = self.relay["on"]
        return self.cached

    def toggle(self):
        self.cached = self.relay["on"] = int(not self.get_state())


class Dimmer(Plug): pass


class Insight(Plug):
    today_kwh = 0.5

    @property
    def current_power_watts(self): return 60.0 if self.cached else 0.0


class InlineThread:
    def __init__(self, target, args=(), daemon=None): self.run = lambda: target(*args)
    def start(self): self.run()


@pytest.fixture
def app():
    with open(DESKTOP_APP, encoding="utf-8") as f: tree = ast.parse(f.read())
    methods = [n for c in tree.body if isinstance(c, ast.ClassDef) for n in c.body
               if isinstance(n, ast.FunctionDef) and n.name in METHODS]
    assert sorted(m.name for m in methods) == sorted(METHODS)

    class Clock:  # one pass of the poller, then stop
        @staticmethod
        def sleep(seconds): dash.monitoring = False

    class Threading:
        Thread = InlineThread

    ns = {"ctk": FakeCtk(), "threading": Threading, "time": Clock, "Dimmer": Dimmer, "Insight": Insight}
    for node in ast.walk(tree):  # COLOR_... and FONT_... constants
        if isinstance(node, ast.Name) and node.id.startswith(("COLOR_", "FONT_")): ns[node.id] = None
    exec(compile(ast.Module(body=methods, type_ignores=[]), DESKTOP_APP, "exec"), ns)

    Dash = type("Dash", (), {name: ns[name] for name in METHODS})
    dash = Dash()
    dash.dev_list, dash.frames = Widget(), {"dash": Widget()}
    dash.known_devices_map, dash.last_rendered_device_names = {}, []
    dash.device_switches, dash.device_power_labels = {}, {}
    dash.after = lambda ms, fn: fn()

    def publish(devices):
        dash.known_devices_map = devices
        dash.render_devices()

    def poll():
        dash.monitoring = True
        dash._state_poller()

    dash.publish, dash.poll = publish, poll
    return dash


def test_switch_follows_device_after_second_publish(app):
    relay = {"on": 0}
    plug = Insight(relay)
    app.publish({"Lamp": plug})
    app.publish({"Lamp": plug})  # every scan publishes at least twice
    relay["on"] = 1  # turned on somewhere else
    app.poll()
    assert app.device_switches["Lamp"].on
    assert app.device_power_labels["Lamp"].text.startswith("Power: 60.0 W")


def test_switch_click_after_rescan_uses_current_state(app):
    relay = {"on": 0}
    app.publish({"Lamp": Plug(relay)})
    app.publish({"Lamp": Plug(relay)})  # a rescan makes new device objects
    relay["on"] = 1
    app.poll()
    app.device_switches["Lamp"].command()
    assert relay["on"] == 0


def test_switches_are_rebuilt_when_devices_change(app):
    app.publish({"Lamp": Plug({"on": 0})})
    old = app.device_switches["Lamp"]
    app.publish({"Lamp": Plug({"on": 0}), "Fan": Plug({"on": 1})})
    assert set(app.device_switches) == {"Lamp", "Fan"}
    assert app.device_switches["Lamp"] is not old
    assert app.device_switches["Fan"].on
