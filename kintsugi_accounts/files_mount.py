"""Mounts iCloud Drive or iCloud Photos: the program of kintsugi-icloud@.service.

It runs rclone and reads its log. When the session has ended, rclone 1.76 only
reports errors (rclone issue 10510), other versions may try to sign in on every
access. So it is stopped at the first sign of that. If the saved
session does not work in a new rclone either, the user is asked to sign in again.
"""
import gettext
import glob
import os
import re
import signal
import subprocess
import sys
import threading
import time

from gi.repository import Gio, GLib

from . import files

_ = gettext.translation("kintsugios-accounts", "/usr/share/locale", fallback=True).gettext
SESSION = re.compile(r"HTTP error 4(?:01|21|23)\b|Invalid global session|authStart|authFederate|authSRP|sign in failed|trust token|PCS")


def notify():
    try:
        Gio.bus_get_sync(Gio.BusType.SESSION, None).call_sync(
            "org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications",
            "Notify", GLib.Variant("(susssasa{sv}i)", (
                "iCloud", 0, "cs-kintsugi-icloud", _("Sign in to iCloud Drive again"),
                _("Apple has ended the session. Open System Settings > iCloud."), [], {}, 0)),
            None, Gio.DBusCallFlags.NONE, 5000, None)
    except GLib.Error as error:
        print(f"No notification: {error.message}", file=sys.stderr)


def wait_for_key():
    """The keyring opens during the login, maybe a moment after this service starts."""
    for _try in range(60):
        try:
            key = files.key()
            if key:
                return key
        except GLib.Error:
            pass
        time.sleep(1)
    sys.exit("The key is not in the keyring, or the keyring is locked")


def session_works(env, cache):
    """True, False, or None when offline."""
    time.sleep(5)
    # rclone keeps Apple's server addresses and then does not check the session
    for path in glob.glob(os.path.join(cache, "*", "icloud", "webservices.json")):
        os.remove(path)
    result = subprocess.run(["rclone", "lsf", "icloud:", "--cache-dir", cache, "--retries", "1",
                             "--low-level-retries", "1"], env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=90)
    return True if not result.returncode else None if files.NETWORK.search(result.stderr) else False


def show_when_mounted(service, process):
    while process.poll() is None:
        if os.path.ismount(files.mount_path(service)):
            try:
                files.show_folder(service)
            except (OSError, files.AccountError) as error:
                print(f"No link to the folder: {error}", file=sys.stderr)
            return
        time.sleep(0.1)


def main(service):
    if os.path.exists(files.expired_path()):
        return 0
    target = files.mount_path(service)
    files.hide_folder(service)
    os.makedirs(target, exist_ok=True)
    control = files.socket_path(service)
    if os.path.exists(control):
        os.remove(control)
    # GLib takes a mount of the device "none" for a part of the system and makes no trash folder
    # in it. What is deleted goes to the trash of iCloud instead.
    args = ["rclone", "mount", "icloud:", target, "--devname", "none", "--cache-dir", files.cache_dir(service),
            "--vfs-cache-mode", "full", "--vfs-cache-max-size", "5G", "--vfs-cache-max-age", "168h",
            "--dir-cache-time", "1m" if service == "drive" else "1h", "--rc", "--rc-addr", f"unix://{control}",
            "--rc-no-auth", "--log-level", "NOTICE"]
    if service == "photos":
        args.append("--read-only")
    env = files.environment(files.config_path(service), wait_for_key())
    process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                               errors="replace")
    threading.Thread(target=show_when_mounted, args=(service, process), daemon=True).start()
    stopping = []

    def stop(*_args):
        stopping.append(True)
        process.terminate()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    signed_out = False
    for line in process.stderr:
        print(line, end="", file=sys.stderr, flush=True)
        if not signed_out and SESSION.search(line):
            signed_out = True
            process.terminate()
    code = process.wait()
    files.hide_folder(service)
    if os.path.ismount(target):   # still in use: let go of it anyway
        subprocess.run(["fusermount3", "-uz", target], check=False)
    if stopping:
        return 0
    if signed_out and session_works(env, files.cache_dir(service)) is False:
        with open(files.expired_path(), "w", encoding="utf-8"):
            pass
        notify()
        return 0
    return code or 1   # systemd starts it again with the saved session


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
