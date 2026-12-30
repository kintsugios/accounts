"""iCloud Drive and iCloud Photos as folders, through rclone.

Apple does not accept app-specific passwords here. The user signs in with the
password of the Apple Account and a two-factor code. rclone needs both only to
get a session, so neither is kept: what stays is the session, in config files
encrypted with a key from the login keyring. Each folder is mounted by its own
systemd user service, see files_mount.py.
"""
import configparser
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse

import gi
gi.require_version("Secret", "1")
from gi.repository import GLib, Secret  # noqa: E402

from .errors import AccountError  # noqa: E402

SERVICES = ("drive", "photos")
MINIMUM = (1, 76)   # older versions sign in differently or cannot read photos
LOGIN_SECONDS = 600
SCHEMA = Secret.Schema.new("org.kintsugios.Accounts", Secret.SchemaFlags.NONE,
                           {"key": Secret.SchemaAttributeType.STRING})
ATTRIBUTES = {"key": "icloud-files"}
NETWORK = re.compile(r"dial tcp|no such host|lookup |timeout|timed out|connection re|unreachable|EOF|TLS handshake", re.I)

_login = None   # the sign-in in progress: {"state": ..., "since": ...}


def config_dir():
    return os.path.join(GLib.get_user_config_dir(), "kintsugios-accounts")


def config_path(service):
    return os.path.join(config_dir(), f"icloud-{service}.conf")


def cache_dir(service):
    return os.path.join(GLib.get_user_cache_dir(), "kintsugios-accounts", service)


def expired_path():
    return os.path.join(config_dir(), "icloud-files-expired")


def socket_path(service):
    return os.path.join(GLib.get_user_runtime_dir(), f"kintsugi-icloud-{service}.sock")


def mount_path(service):
    """Where the files are. GVfs takes every mount in the home folder for a drive: it would be on
    the desktop, in the panel and in the file manager, and could be ejected there."""
    return os.path.join(GLib.get_user_runtime_dir(), "kintsugi-icloud", os.path.basename(folder(service)))


def folder(service):
    """What the user sees: a link to mount_path(), there only while the files are."""
    if service == "drive":
        return os.path.join(GLib.get_home_dir(), "iCloud Drive")
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) or GLib.get_home_dir()
    return os.path.join(pictures, "iCloud Photos")


def key():
    return Secret.password_lookup_sync(SCHEMA, ATTRIBUTES, None)


def environment(config, secret):
    env = {k: v for k, v in os.environ.items() if not k.startswith("RCLONE_")}
    return {**env, "RCLONE_CONFIG": config, "KINTSUGI_KEY": secret,
            "RCLONE_PASSWORD_COMMAND": "printenv KINTSUGI_KEY", "RCLONE_ASK_PASSWORD": "false"}


def is_available():
    if not (shutil.which("rclone") and shutil.which("fusermount3")):
        return False
    try:
        text = subprocess.run(["rclone", "version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                              timeout=10, env=environment("/dev/null", "-")).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    match = re.match(r"rclone v(\d+)\.(\d+)", text)
    return bool(match and (int(match[1]), int(match[2])) >= MINIMUM)


# --- rclone's remote control, over a socket only this user can reach ---

class _Connection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def control(path, method, params, timeout=60):
    """Returns (HTTP status, answer)."""
    connection = _Connection(path, timeout)
    try:
        connection.request("POST", f"/{method}", json.dumps(params), {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


# --- signing in ---

def _login_dir():
    return os.path.join(GLib.get_user_runtime_dir(), "kintsugi-icloud-login")


def abort_login():
    global _login
    _login = None
    shutil.rmtree(_login_dir(), ignore_errors=True)


def login_in_progress():
    if _login and time.monotonic() - _login["since"] > LOGIN_SECONDS:
        abort_login()
    return _login is not None


def _write_encrypted(path, sections, secret):
    """Write an rclone config. It is only ever in the clear in memory (the runtime directory)."""
    parser = configparser.RawConfigParser()
    parser.read_dict(sections)
    with open(path, "w", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as file:
        parser.write(file)
    subprocess.run(["rclone", "config", "encryption", "set"], env=environment(path, secret), check=True,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    with open(path, encoding="utf-8") as file:
        if "RCLONE_ENCRYPT_V0" not in file.read():
            raise AccountError("Failed", "rclone did not encrypt its configuration")


def _step(method, params):
    """Run one step of rclone's sign-in. The password goes through the socket, never a command line."""
    directory = _login_dir()
    path = os.path.join(directory, "control.sock")
    process = subprocess.Popen(
        ["rclone", "rcd", "--rc-addr", f"unix://{path}", "--rc-no-auth", "--cache-dir", directory],
        env=environment(os.path.join(directory, "login.conf"), _login["key"]),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if os.path.exists(path):
                break
            if process.poll() is not None:
                raise AccountError("Failed", "rclone did not start")
            time.sleep(0.1)
        code, answer = control(path, method, params)
    except OSError as error:
        raise AccountError("Unreachable", f"No answer: {type(error).__name__}") from error
    finally:
        process.terminate()
        process.wait(10)
        if os.path.exists(path):
            os.remove(path)
    error = answer.get("error") or answer.get("Error") if code != 200 else answer.get("Error")
    if error:
        if NETWORK.search(error):
            raise AccountError("Unreachable", "iCloud cannot be reached")
        wrong = "WrongCode" if _login["state"] else "WrongPassword"
        if "incorrect username or password" in error:
            wrong = "WrongPassword"
        # Never the text itself: it may repeat what was sent.
        raise AccountError(wrong, "iCloud did not accept the sign-in")
    return answer


def _next(answer):
    state = answer.get("State", "")
    if not state:
        _finish()
        return "", []
    _login["state"] = state
    option = answer.get("Option") or {}
    if state == "2fa_sms_select":
        return "phone", [(e["Value"], e["Help"]) for e in option.get("Examples") or []]
    return "code", []


def start_login(apple_id, password):
    """Returns the next step: "code", "phone" (with choices) or "" when signed in."""
    global _login
    if not is_available():
        raise AccountError("FilesUnavailable", "rclone is missing or too old")
    if not password:
        raise AccountError("InvalidInput", "The password is empty")
    abort_login()
    os.mkdir(_login_dir(), 0o700)
    _login = {"state": "", "since": time.monotonic(), "key": secrets.token_urlsafe(32)}
    try:
        _write_encrypted(os.path.join(_login_dir(), "login.conf"), {}, _login["key"])
        return _next(_step("config/create", {
            "name": "icloud", "type": "iclouddrive",
            "parameters": {"service": "drive", "apple_id": apple_id, "password": password},
            "opt": {"nonInteractive": True, "obscure": True}}))
    except BaseException:
        abort_login()
        raise


def continue_login(answer):
    """answer is the code, "sms" to get one as a text message, or the phone chosen."""
    if not login_in_progress():
        raise AccountError("LoginExpired", "The sign-in took too long")
    answer = answer.strip()
    if not answer:
        raise AccountError("InvalidInput", "The code is empty")
    return _next(_step("config/update", {
        "name": "icloud", "parameters": {},
        "opt": {"nonInteractive": True, "continue": True, "state": _login["state"], "result": answer}}))


def _finish():
    """Keep the session, without the Apple Account and the password.

    Without both rclone cannot sign in by itself when the session ends. With an
    account but no password it would send Apple a wrong password on every access,
    and Apple locks accounts for that.
    """
    login_conf, secret = os.path.join(_login_dir(), "login.conf"), _login["key"]
    dump = json.loads(subprocess.run(["rclone", "config", "dump"], env=environment(login_conf, secret), check=True,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     timeout=30).stdout)["icloud"]
    if not (dump.get("trust_token") and dump.get("cookies")):
        raise AccountError("Failed", "rclone did not get a session")
    session = {k: v for k, v in dump.items() if v and k not in ("apple_id", "password", "service", "_auth_session")}
    was_on = [s for s in SERVICES if _is_enabled(s)]
    for service in was_on:
        _systemctl("stop", service)
    if not Secret.password_store_sync(SCHEMA, ATTRIBUTES, Secret.COLLECTION_DEFAULT, "iCloud Drive (KintsugiOS)",
                                      secret, None):
        raise AccountError("Failed", "The keyring did not keep the key")
    os.makedirs(config_dir(), mode=0o700, exist_ok=True)
    for service in SERVICES:
        path = os.path.join(_login_dir(), f"{service}.conf")
        _write_encrypted(path, {"icloud": {**session, "service": service}}, secret)
        shutil.copyfile(path, config_path(service) + ".new")
        os.chmod(config_path(service) + ".new", 0o600)
        os.replace(config_path(service) + ".new", config_path(service))
    if os.path.exists(expired_path()):
        os.remove(expired_path())
    abort_login()
    for service in was_on:
        _systemctl("start", service)


# --- the folders ---

def show_folder(service):
    path = folder(service)
    if os.path.isdir(path) and not os.path.islink(path) and not os.path.ismount(path) and not os.listdir(path):
        os.rmdir(path)
    hide_folder(service)
    if os.path.lexists(path):
        raise AccountError("FolderInUse", f"{path} already exists")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    os.symlink(mount_path(service), path)


def hide_folder(service):
    path = folder(service)
    if os.path.islink(path) and os.readlink(path) == mount_path(service):
        os.remove(path)


def _systemctl(action, service):
    result = subprocess.run(["systemctl", "--user", *action.split(), f"kintsugi-icloud@{service}.service"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=90)
    return result.returncode, result.stdout.strip()


def _is_enabled(service):
    return _systemctl("is-enabled", service)[1] == "enabled"


def is_connected():
    return os.path.exists(config_path("drive"))


def status():
    connected = is_connected()
    return {"files-available": is_available(), "files": connected,
            "files-expired": connected and os.path.exists(expired_path()),
            **{s: connected and _is_enabled(s) for s in SERVICES}}


def _bookmarks(service, add):
    """The folder in the sidebar of the file manager."""
    path = os.path.join(GLib.get_user_config_dir(), "gtk-3.0", "bookmarks")
    uri = "file://" + urllib.parse.quote(folder(service))
    try:
        with open(path, encoding="utf-8") as file:
            lines = file.read().splitlines()
    except FileNotFoundError:
        lines = []
    kept = [line for line in lines if line.split(" ")[0] != uri]
    if add:
        kept.append(f"{uri} {os.path.basename(folder(service))}")
    if kept != lines:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".kintsugi-new", "w", encoding="utf-8") as file:
            file.write("".join(line + "\n" for line in kept))
        os.replace(path + ".kintsugi-new", path)


def _waiting_uploads(service):
    """How many changed files are not in iCloud yet, or None if the folder is not mounted."""
    try:
        code, answer = control(socket_path(service), "vfs/stats", {}, timeout=10)
    except OSError:
        return None
    cache = answer.get("diskCache") or {}
    return cache.get("uploadsInProgress", 0) + cache.get("uploadsQueued", 0) if code == 200 else None


def turn_on(service):
    if not is_connected():
        raise AccountError("NotSignedIn", "iCloud Drive is not set up")
    if os.path.exists(expired_path()):
        raise AccountError("LoginExpired", "The session has ended")
    show_folder(service)   # fails if there is something else
    hide_folder(service)
    _systemctl("reset-failed", service)
    if _systemctl("enable --now", service)[0]:
        _systemctl("disable --now", service)
        raise AccountError("LoginExpired" if os.path.exists(expired_path()) else "Failed", "The folder did not open")
    for _ in range(50):
        if os.path.islink(folder(service)):
            break
        time.sleep(0.1)
    _bookmarks(service, True)


def turn_off(service):
    if service == "drive" and _is_enabled(service) and _has_unsent_files(service):
        raise AccountError("UnsentFiles", "Changed files are not in iCloud yet")
    _systemctl("disable --now", service)
    _bookmarks(service, False)
    hide_folder(service)


def _has_unsent_files(service):
    waiting = _waiting_uploads(service)
    if waiting is not None:
        return waiting > 0
    # Not mounted, for example after the session ended: rclone notes what it still has to send.
    for directory, _dirs, names in os.walk(os.path.join(cache_dir(service), "vfsMeta")):
        for name in names:
            try:
                with open(os.path.join(directory, name), encoding="utf-8") as file:
                    if json.load(file).get("Dirty"):
                        return True
            except (OSError, ValueError):
                return True
    return False


def disconnect():
    """Close the folders and forget the session. Nothing is deleted in iCloud."""
    abort_login()
    if not is_connected():
        return
    if _has_unsent_files("drive"):
        raise AccountError("UnsentFiles", "Changed files are not in iCloud yet")
    for service in SERVICES:
        turn_off(service)
    for service in SERVICES:
        if os.path.ismount(mount_path(service)):
            raise AccountError("Failed", "The folder is still open")
        shutil.rmtree(cache_dir(service), ignore_errors=True)
        os.remove(config_path(service))
    if os.path.exists(expired_path()):
        os.remove(expired_path())
    Secret.password_clear_sync(SCHEMA, ATTRIBUTES, None)


if __name__ == "__main__":
    print(json.dumps(status()), file=sys.stdout)
