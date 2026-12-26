"""Sets up the iCloud mailbox in Thunderbird.

Thunderbird has no interface for this, so the account is written to prefs.js
of its default profile, only while Thunderbird is closed. The file as it was
before is kept as prefs.js.before-kintsugi. The password goes into
Thunderbird's password store. Where that fails, for example because of a
primary password, Thunderbird asks for it.
"""
import configparser
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid

from .errors import AccountError

NAME = "Thunderbird"
DESKTOP_IDS = ("thunderbird.desktop", "org.mozilla.Thunderbird.desktop", "mozilla-thunderbird.desktop")
PREF = re.compile(r'^user_pref\("((?:[^"\\]|\\.)+)", (.*)\);$')


def is_installed():
    return bool(shutil.which("thunderbird"))


def _root():
    return os.path.join(os.path.expanduser("~"), ".thunderbird")


def _profile():
    """The profile Thunderbird starts with, or None if it was never started."""
    def read(name):
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        parser.read(os.path.join(_root(), name), encoding="utf-8")
        return parser
    path = next((s["Default"] for s in read("installs.ini").values() if s.get("Default")), None)
    if not path:
        profiles = [s for s in read("profiles.ini").values() if s.get("Path")]
        path = next((s["Path"] for s in profiles if s.get("Default") == "1"), None)
    path = path and os.path.join(_root(), path)   # an absolute path stays as it is
    return path if path and os.path.isfile(os.path.join(path, "prefs.js")) else None


def _create_profile():
    """Let Thunderbird make its profile: start it once without a window."""
    process = subprocess.Popen(["thunderbird", "--headless"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        for _ in range(100):
            if _profile() or process.poll() is not None:
                break
            time.sleep(0.2)
        time.sleep(2)   # it is still writing its first files
    finally:
        for stop in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, stop)
                process.wait(10)
                break
            except ProcessLookupError:
                process.wait()
                break
            except subprocess.TimeoutExpired:
                pass


def _closed_profile(create=False):
    profile = _profile()
    if profile is None and create:
        _create_profile()
        profile = _profile()
    if profile is None:
        raise AccountError("MailAppNotStarted", "Thunderbird has no profile yet")
    try:
        with open(os.path.join(profile, ".parentlock"), "r+b") as file:
            fcntl.lockf(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except FileNotFoundError:
        pass
    except OSError:
        raise AccountError("MailAppRunning", "Thunderbird is open") from None
    return profile


def _read(profile):
    with open(os.path.join(profile, "prefs.js"), encoding="utf-8") as file:
        lines = file.read().splitlines()
    prefs = {}
    for line in lines:
        match = PREF.match(line)
        if match:
            try:
                prefs[match[1]] = json.loads(match[2])
            except ValueError:
                pass   # not one of ours, its line stays as it is
    return lines, prefs


def _replace(path, text):
    with open(path + ".kintsugi-new", "w", encoding="utf-8") as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.replace(path + ".kintsugi-new", path)


def _write(profile, lines, changes):
    """changes: name -> new value, or None to remove it. All other lines stay as they are."""
    path = os.path.join(profile, "prefs.js")
    shutil.copy2(path, path + ".before-kintsugi")
    kept = [line for line in lines if not ((match := PREF.match(line)) and match[1] in changes)]
    kept += [f'user_pref("{name}", {json.dumps(value, ensure_ascii=False)});'
             for name, value in changes.items() if value is not None]
    _replace(path, "\n".join(kept) + "\n")


def _items(prefs, name):
    return [item for item in str(prefs.get(name, "")).split(",") if item]


def _find(prefs, address, host):
    """The key of the account with this user name on this server."""
    for account in _items(prefs, "mail.accountmanager.accounts"):
        server = f"mail.server.{prefs.get(f'mail.account.{account}.server')}"
        if (prefs.get(f"{server}.hostname") == host
                and str(prefs.get(f"{server}.userName", "")).lower() == address.lower()):
            return account
    return None


def _new_key(prefs, group, prefix):
    used = [int(m[1]) for name in prefs if (m := re.match(rf"mail\.{group}\.{prefix}(\d+)\.", name))]
    return max([0, *used]) + 1


def has(address, imap):
    profile = _profile()
    return bool(profile and _find(_read(profile)[1], address, imap["host"]))


def connect(address, aliases, full_name, password, imap, smtp):
    profile = _closed_profile(create=True)
    lines, prefs = _read(profile)
    if _find(prefs, address, imap["host"]):
        raise AccountError("MailAlreadyThere", f"Thunderbird has an account for {address}")
    security = {"none": 0, "starttls": 2, "tls": 3}
    accounts = _items(prefs, "mail.accountmanager.accounts")
    number = max(_new_key(prefs, "account", "account"), prefs.get("mail.account.lastKey", 0) + 1)
    account, server = f"account{number}", f"server{_new_key(prefs, 'server', 'server')}"
    outgoing = f"smtp{_new_key(prefs, 'smtpserver', 'smtp')}"
    first = _new_key(prefs, "identity", "id")
    identities = {f"id{first + i}": mail for i, mail in enumerate([address, *aliases])}
    changes = {
        "mail.accountmanager.accounts": ",".join([*accounts, account]),
        "mail.account.lastKey": number,
        f"mail.account.{account}.server": server,
        f"mail.account.{account}.identities": ",".join(identities),
        f"mail.server.{server}.type": "imap",
        f"mail.server.{server}.hostname": imap["host"],
        f"mail.server.{server}.port": imap["port"],
        f"mail.server.{server}.socketType": security[imap["security"]],
        f"mail.server.{server}.authMethod": 3,   # password over the encrypted connection
        f"mail.server.{server}.userName": address,
        f"mail.server.{server}.name": "iCloud",
        f"mail.server.{server}.login_at_startup": True,
        f"mail.server.{server}.check_new_mail": True,
        "mail.smtpservers": ",".join([*_items(prefs, "mail.smtpservers"), outgoing]),
        f"mail.smtpserver.{outgoing}.hostname": smtp["host"],
        f"mail.smtpserver.{outgoing}.port": smtp["port"],
        f"mail.smtpserver.{outgoing}.try_ssl": security[smtp["security"]],
        f"mail.smtpserver.{outgoing}.authMethod": 3,
        f"mail.smtpserver.{outgoing}.username": address,
        f"mail.smtpserver.{outgoing}.description": "iCloud",
    }
    for identity, mail in identities.items():
        changes.update({f"mail.identity.{identity}.fullName": full_name, f"mail.identity.{identity}.useremail": mail,
                        f"mail.identity.{identity}.smtpServer": outgoing, f"mail.identity.{identity}.valid": True})
    if not prefs.get("mail.accountmanager.defaultaccount"):
        changes["mail.accountmanager.defaultaccount"] = account
    _write(profile, lines, changes)
    try:
        _remember_password(profile, address, password, [f"imap://{imap['host']}", f"smtp://{smtp['host']}"])
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Thunderbird will ask for the password: {type(error).__name__}", file=sys.stderr)


def disconnect(address, imap, smtp):
    """Remove the account. Thunderbird's local copies of the mail stay in the profile, as when
    an account is removed in Thunderbird itself."""
    if _profile() is None:
        return
    profile = _closed_profile()
    lines, prefs = _read(profile)
    account = _find(prefs, address, imap["host"])
    if account is None:
        return
    server = prefs[f"mail.account.{account}.server"]
    identities = _items(prefs, f"mail.account.{account}.identities")
    outgoing = {prefs.get(f"mail.identity.{i}.smtpServer") for i in identities}
    others = {value for name, value in prefs.items() if re.fullmatch(r"mail\.identity\.\w+\.smtpServer", name)
              and name.split(".")[2] not in identities}
    outgoing = {o for o in outgoing - others if prefs.get(f"mail.smtpserver.{o}.hostname") == smtp["host"]}
    groups = (f"mail.account.{account}.", f"mail.server.{server}.", *(f"mail.identity.{i}." for i in identities),
              *(f"mail.smtpserver.{o}." for o in outgoing))
    changes = {name: None for name in prefs if name.startswith(groups)}
    accounts = [a for a in _items(prefs, "mail.accountmanager.accounts") if a != account]
    changes["mail.accountmanager.accounts"] = ",".join(accounts) or None
    changes["mail.smtpservers"] = ",".join(s for s in _items(prefs, "mail.smtpservers") if s not in outgoing) or None
    if prefs.get("mail.accountmanager.defaultaccount") == account:
        changes["mail.accountmanager.defaultaccount"] = next((a for a in accounts if prefs.get(
            f"mail.server.{prefs.get(f'mail.account.{a}.server')}.type") != "none"), None)
    if prefs.get("mail.smtp.defaultserver") in outgoing:
        changes["mail.smtp.defaultserver"] = None
    _write(profile, lines, changes)
    rest = _read(profile)[1].values()
    _forget_passwords(profile, [url for url, host in ((f"imap://{imap['host']}", imap["host"]),
                                                      (f"smtp://{smtp['host']}", smtp["host"])) if host not in rest])


def _library():
    """The directory with Thunderbird's own NSS, next to its program."""
    program = os.path.dirname(os.path.realpath(shutil.which("thunderbird")))
    return next((d for d in (program, "/usr/lib/thunderbird", "/opt/thunderbird")
                 if os.path.exists(os.path.join(d, "libnss3.so"))), program)


def _remember_password(profile, address, password, urls):
    path = os.path.join(profile, "logins.json")
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        data = {"nextId": 1, "logins": [], "potentiallyVulnerablePasswords": [],
                "dismissedBreachAlertsByLoginGUID": {}, "version": 3}
    library = _library()
    result = subprocess.run([sys.executable, "-m", "kintsugi_accounts.thunderbird_password", library, profile],
                            input=json.dumps([address, password]), stdout=subprocess.PIPE, text=True, timeout=30,
                            check=True, env={**os.environ, "LD_LIBRARY_PATH": library},
                            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    user, secret = json.loads(result.stdout)
    now = int(time.time() * 1000)
    for url in urls:
        data["logins"].append({
            "id": data["nextId"], "hostname": url, "httpRealm": url, "formSubmitURL": None, "usernameField": "",
            "passwordField": "", "encryptedUsername": user, "encryptedPassword": secret,
            "guid": f"{{{uuid.uuid4()}}}", "encType": 1, "timeCreated": now, "timeLastUsed": now,
            "timePasswordChanged": now, "timesUsed": 1})
        data["nextId"] += 1
    _replace(path, json.dumps(data))


def _forget_passwords(profile, urls):
    path = os.path.join(profile, "logins.json")
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except (FileNotFoundError, ValueError):
        return
    kept = [login for login in data.get("logins", []) if login.get("hostname") not in urls]
    if len(kept) != len(data.get("logins", [])):
        data["logins"] = kept
        _replace(path, json.dumps(data))
