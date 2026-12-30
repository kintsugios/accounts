"""The iCloud mailbox in the mail app of the user's choice.

What was set up is noted in mail.json, so that signing out only ever removes
an account that was added here.
"""
import imaplib
import json
import os
import re

from gi.repository import Gio, GLib

from . import mailcraft, thunderbird
from .errors import AccountError

APPS = {"mailcraft": mailcraft, "thunderbird": thunderbird}
DOMAINS = ("icloud.com", "me.com", "mac.com")
TIMEOUT = 20


def _server(variable, host, port, security):
    """The variables exist for the tests, which bring their own server."""
    if variable in os.environ:
        host, port = os.environ[variable].split(":")
        security = "none"
    return {"host": host, "port": int(port), "security": security}


IMAP = _server("KINTSUGI_ICLOUD_IMAP", "imap.mail.me.com", 993, "tls")
SMTP = _server("KINTSUGI_ICLOUD_SMTP", "smtp.mail.me.com", 587, "starttls")


def _state_path():
    return os.path.join(GLib.get_user_config_dir(), "kintsugios-accounts", "mail.json")


def _state():
    try:
        with open(_state_path(), encoding="utf-8") as file:
            state = json.load(file)
        return state if state["app"] in APPS and state["address"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def installed_apps():
    """The user's default mail app comes first."""
    default = Gio.AppInfo.get_default_for_type("x-scheme-handler/mailto", False)
    default = default.get_id() if default else None
    return sorted((a for a in APPS if APPS[a].is_installed()), key=lambda a: default not in APPS[a].DESKTOP_IDS)


def _is_there(state):
    module, address = APPS[state["app"]], state["address"]
    if not module.is_installed():
        return False
    try:
        return module.has(address, IMAP)
    except Exception:  # noqa: BLE001 - cannot tell, for example an encrypted mailbox
        return True


def status():
    state = _state()
    on = bool(state and _is_there(state))
    return {"mail": on, "mail-app": state["app"] if on else "", "mail-address": state["address"] if on else "",
            "mail-apps": installed_apps()}


def choose(addresses, apple_id):
    """The iCloud addresses among these, the one to send from first."""
    def rank(address):
        return DOMAINS.index(address.rpartition("@")[2]), address != apple_id.lower(), address
    return sorted({a.lower() for a in addresses if re.fullmatch(r"[^\s@]+@(icloud|me|mac)\.com", a.lower())}, key=rank)


def check_mailbox(address, password):
    kind = imaplib.IMAP4_SSL if IMAP["security"] == "tls" else imaplib.IMAP4
    try:
        with kind(IMAP["host"], IMAP["port"], timeout=TIMEOUT) as imap:
            imap.login(address, password)
    except imaplib.IMAP4.abort as error:   # the connection broke; a subclass of the next one
        raise AccountError("Unreachable", "The connection to iCloud Mail was lost") from error
    except imaplib.IMAP4.error as error:
        raise AccountError("NoMailbox", "iCloud Mail did not accept the sign-in") from error
    except OSError as error:
        raise AccountError("Unreachable", f"iCloud Mail cannot be reached: {error}") from error


def connect(app, addresses, apple_id, password):
    if app not in APPS:
        raise AccountError("InvalidInput", f"Unknown mail app: {app}")
    if not APPS[app].is_installed():
        raise AccountError("MailAppMissing", f"{APPS[app].NAME} is not installed")
    state = _state()
    if state:
        if _is_there(state):
            raise AccountError("MailAlreadyThere", "The mailbox is already set up")
        disconnect()   # removed in the mail app itself: forget it, and its password
    addresses = choose(addresses, apple_id)
    if not addresses:
        raise AccountError("NoMailbox", "The account has no iCloud mail address")
    check_mailbox(addresses[0], password)
    name = GLib.get_real_name()
    APPS[app].connect(addresses[0], addresses[1:], "" if name == "Unknown" else name, password, IMAP, SMTP)
    os.makedirs(os.path.dirname(_state_path()), mode=0o700, exist_ok=True)
    with open(_state_path(), "w", encoding="utf-8") as file:
        json.dump({"app": app, "address": addresses[0]}, file)


def disconnect():
    """Remove the account from the mail app. Nothing is deleted in iCloud."""
    state = _state()
    if state is None:
        return
    if APPS[state["app"]].is_installed():
        APPS[state["app"]].disconnect(state["address"], IMAP, SMTP)
    os.remove(_state_path())
