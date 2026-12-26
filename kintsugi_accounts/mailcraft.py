"""Sets up the iCloud mailbox in MailCraft.

mailcraft-cli, part of the same package, runs MailCraft's own commands on the
mailbox file. It refuses to write while MailCraft has the mailbox open. The
password goes where MailCraft itself remembers passwords: the login keyring,
under a name made of the address and the servers.
"""
import fcntl
import json
import os
import shutil
import subprocess

import gi
gi.require_version("Secret", "1")
from gi.repository import GLib, Secret  # noqa: E402

from .errors import AccountError  # noqa: E402

NAME = "MailCraft"
DESKTOP_IDS = ("io.github.billsecond.mailcraft.desktop",)
TIMEOUT = 60
SCHEMA = Secret.Schema.new("org.freedesktop.Secret.Generic", Secret.SchemaFlags.DONT_MATCH_NAME, {
    "service": Secret.SchemaAttributeType.STRING, "username": Secret.SchemaAttributeType.STRING})


def is_installed():
    return bool(shutil.which("mailcraft") and shutil.which("mailcraft-cli"))


def _mailbox():
    return os.path.join(GLib.get_user_config_dir(), "mailcraft", "mailbox.mailcraft")


def _refuse_if_running():
    try:
        with open(_mailbox() + ".lock", "rb") as file:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except FileNotFoundError:
        pass
    except BlockingIOError:
        raise AccountError("MailAppRunning", "MailCraft is open") from None


def _run(*commands, save=False):
    """Run MailCraft commands on the mailbox and return their results."""
    mailbox = _mailbox()
    args = ["mailcraft-cli", "run", "--print"]
    if os.path.exists(mailbox):
        args += ["--file", mailbox]
    for command, params in commands:
        args += ["--cmd", f"{command}={json.dumps(params)}"]
    if save:
        os.makedirs(os.path.dirname(mailbox), mode=0o700, exist_ok=True)
        args += ["--save", mailbox]
    result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, timeout=TIMEOUT)
    if result.returncode:
        raise AccountError("Failed", f"mailcraft-cli could not run {commands[0][0]}")
    decoder, text, results = json.JSONDecoder(), result.stdout.lstrip(), []
    while text.startswith("{"):
        value, end = decoder.raw_decode(text)
        results.append(value["result"])
        text = text[end:].lstrip()
    return results


def _find(address):
    if not os.path.exists(_mailbox()):
        return None
    accounts = _run(("account.list", {}))[0]["accounts"]
    return next((a for a in accounts if a["email"].lower() == address.lower()), None)


def _secret_name(address, imap, smtp):
    return f"password:{address.lower()}|imap={imap['host']}:{imap['port']}|smtp={smtp['host']}:{smtp['port']}"


def _store_password(name, password):
    # MailCraft keeps a secret in pieces: "#n" says how many there are.
    for entry, value in ((f"{name}#0", password), (f"{name}#n", "1")):
        if not Secret.password_store_sync(SCHEMA, {"service": "MailCraft", "username": entry},
                                          Secret.COLLECTION_DEFAULT, f"{entry} (MailCraft)", value, None):
            raise AccountError("Failed", "The keyring did not keep the password")


def _clear_password(name):
    for entry in (f"{name}#n", f"{name}#0"):
        Secret.password_clear_sync(SCHEMA, {"service": "MailCraft", "username": entry}, None)


def has(address, _imap):
    return _find(address) is not None


def connect(address, aliases, full_name, password, imap, smtp):
    _refuse_if_running()
    if _find(address):
        raise AccountError("MailAlreadyThere", f"MailCraft has an account for {address}")
    name = _secret_name(address, imap, smtp)
    _store_password(name, password)
    try:
        account = _run(("account.add", {"email": address, "name": "iCloud", "displayName": full_name,
                                        "incoming": imap, "outgoing": smtp}), save=True)[0]["id"]
    except Exception:
        _clear_password(name)
        raise
    if aliases:
        _run(("account.setSenderAddresses", {"id": account, "addresses": [{"email": a} for a in aliases]}), save=True)


def disconnect(address, imap, smtp):
    """Remove the account from this computer. MailCraft does not touch the mail on the server."""
    _refuse_if_running()
    account = _find(address)
    if account:
        folders = next(a for a in _run(("folder.list", {}))[0]["accounts"] if a["id"] == account["id"])["folders"]
        if any(f["kind"] == "outbox" and f["messages"] for f in folders):
            raise AccountError("UnsentMail", "There is mail in the Outbox that was not sent yet")
        _run(("account.remove", {"id": account["id"]}), save=True)
    _clear_password(_secret_name(address, imap, smtp))
