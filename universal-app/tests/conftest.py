"""Shared setup for the automated tests (run with: python -m pytest universal-app/tests).

The tests use simulated Wemo devices only: no network, no real plugs. What
they can't tell you (does a plug actually fire a rule, which clock offset the
firmware wants) still needs real hardware; see CONTRIBUTING.md.
"""
import ast
import os
import sys
import tempfile

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESKTOP_APP = os.path.join(APP_DIR, "wemo_ops_universal.py")

# wemo_server picks its data folder from HOME/APPDATA when it is imported.
# Point it at a throwaway folder so tests never touch the user's real data.
_DATA_HOME = tempfile.mkdtemp(prefix="wemo-tests-")
os.environ["HOME"] = _DATA_HOME
os.environ["APPDATA"] = _DATA_HOME

if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def load_desktop_functions(names, **extra_globals):
    """Load top-level functions from the desktop app without importing it.

    Importing wemo_ops_universal.py needs a display, Tk and the GUI packages, so
    the named functions are compiled from its source into a small namespace.
    Pass the module globals they use (os, time, SERVER_PORT...) as keywords."""
    with open(DESKTOP_APP, encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=DESKTOP_APP)
    wanted = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    missing = set(names) - {n.name for n in wanted}
    assert not missing, f"not found in wemo_ops_universal.py: {sorted(missing)}"
    namespace = dict(extra_globals)
    exec(compile(ast.Module(body=wanted, type_ignores=[]), DESKTOP_APP, "exec"), namespace)
    return namespace
