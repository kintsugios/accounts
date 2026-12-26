"""Hands the iCloud calendars to Clockenstein, the calendar of Linux Mint 27.

Clockenstein does not read Evolution Data Server. It has accounts, a password
entry and a sync service of its own, and its D-Bus interface cannot add
accounts. So this uses Clockenstein's own code, the same calls as its
"Connect" dialog. That code is not a stable interface: it runs in a process of
its own, and when it fails the rest of the account keeps working.
"""
import json
import os
import subprocess
import sys

APP_DIR = "/usr/share/clockenstein/calendar"
TIMEOUT = 90


def is_installed():
    return os.path.exists(os.path.join(APP_DIR, "backends", "caldav.py"))


def _run(action, **data):
    """Run the code below in a new process. The password goes through stdin, never the command line."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    result = subprocess.run([sys.executable, "-m", "kintsugi_accounts.clockenstein", action], cwd=root,
                            input=json.dumps(data), stdout=subprocess.PIPE, text=True, timeout=TIMEOUT, check=True)
    return json.loads(result.stdout.splitlines()[-1])


def is_connected(url, apple_id):
    return _run("status", url=url, username=apple_id)


def connect(url, apple_id, password):
    _run("connect", url=url, username=apple_id, password=password)


def disconnect(url, apple_id):
    _run("disconnect", url=url, username=apple_id)


def _main(action, url, username, password=None):
    sys.path.insert(0, APP_DIR)
    from gi.repository import Gio, GLib
    from clockenstein import BUS_INTERFACE, BUS_NAME, BUS_PATH
    from store import CalendarManager, local_timezone

    def daemon(method, parameters=None):
        try:
            Gio.bus_get_sync(Gio.BusType.SESSION, None).call_sync(
                BUS_NAME, BUS_PATH, BUS_INTERFACE, method, parameters, None, Gio.DBusCallFlags.NONE, 10000, None)
        except GLib.Error as error:   # it looks again by itself, just later
            print(f"clockenstein-daemon: {error.message}", file=sys.stderr)

    caldav = CalendarManager(local_timezone()).caldav
    ours = [a["id"] for a in caldav.accounts
            if a["username"] == username and a["url"].rstrip("/") == url.rstrip("/")]
    if action == "connect":
        # Also for an account that exists: this replaces its password.
        daemon("RefreshAccount", GLib.Variant("(ss)", ("caldav", caldav.connect(url, username, password))))
    elif action == "disconnect":
        for account_id in ours:
            caldav.disconnect(account_id)
        daemon("NotifyChanged")
    return bool(ours)


if __name__ == "__main__":
    print(json.dumps(_main(sys.argv[1], **json.load(sys.stdin))))
