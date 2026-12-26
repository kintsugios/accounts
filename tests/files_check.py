"""iCloud Drive with the real rclone. Run by run-files.sh in its container."""
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.request

sys.path[:0] = [os.path.dirname(__file__), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]
from gi.repository import Gio, GLib  # noqa: E402
from fake_apple import CODE, PASSWORD, USER  # noqa: E402
from kintsugi_accounts import files  # noqa: E402
from kintsugi_accounts.errors import AccountError  # noqa: E402


def apple(**state):
    request = urllib.request.Request("https://www.icloud.com/_test", json.dumps(state).encode(), method="POST")
    with urllib.request.urlopen(request, timeout=10) as answer:
        return json.load(answer)


def wait(condition, seconds=40):
    for _ in range(seconds * 2):
        if condition():
            return True
        time.sleep(0.5)
    return False


class Files(unittest.TestCase):
    def assertFails(self, code, function, *args):
        with self.assertRaises(AccountError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code)

    def tearDown(self):
        subprocess.run(["fusermount3", "-uz", files.mount_path("drive")], stderr=subprocess.DEVNULL)

    def test_1_sign_in(self):
        self.assertTrue(files.is_available())
        self.assertFails("NotSignedIn", files.turn_on, "drive")
        self.assertFails("WrongPassword", files.start_login, USER, "falsch")
        self.assertFalse(os.path.exists(files._login_dir()))
        self.assertFails("LoginExpired", files.continue_login, CODE)

        # A text message to one of two phones, a wrong code first
        apple(phones=2)
        self.assertEqual(files.start_login(USER, PASSWORD), ("code", []))
        self.assertFails("WrongCode", files.continue_login, "000000")
        step, choices = files.continue_login("sms")
        self.assertEqual((step, len(choices)), ("phone", 2))
        self.assertEqual(files.continue_login(choices[1][0]), ("code", []))
        self.assertEqual(apple()["sms"], [2])
        with open(os.path.join(files._login_dir(), "login.conf"), encoding="utf-8") as file:
            self.assertIn("RCLONE_ENCRYPT_V0", file.read())
        self.assertEqual(files.continue_login(CODE), ("", []))
        self.assertFalse(os.path.exists(files._login_dir()))

        # What stays is encrypted, and holds neither account nor password
        for service in files.SERVICES:
            with open(files.config_path(service), encoding="utf-8") as file:
                self.assertIn("RCLONE_ENCRYPT_V0", file.read())
            self.assertEqual(os.stat(files.config_path(service)).st_mode & 0o777, 0o600)
            dump = json.loads(subprocess.run(["rclone", "config", "dump"], stdout=subprocess.PIPE, check=True,
                                             env=files.environment(files.config_path(service), files.key())).stdout)
            self.assertEqual({k for k, v in dump["icloud"].items() if v} - {"region", "client_id"},
                             {"type", "service", "trust_token", "cookies"})

    def test_2_folder(self):
        folder = files.folder("drive")
        os.makedirs(folder)
        with open(os.path.join(folder, "eigene.txt"), "w", encoding="utf-8"):
            pass
        self.assertFails("FolderInUse", files.turn_on, "drive")
        os.remove(os.path.join(folder, "eigene.txt"))

        files.turn_on("drive")
        self.assertTrue(files.status()["drive"])
        self.assertEqual(os.listdir(folder), ["Notiz.txt"])
        # Not a drive that could be ejected, and no trash folder in iCloud
        mount = next(m for m in Gio.unix_mounts_get()[0] if Gio.unix_mount_get_mount_path(m) == files.mount_path("drive"))
        self.assertFalse(Gio.unix_mount_guess_should_display(mount))
        self.assertFalse(files.mount_path("drive").startswith(os.path.expanduser("~") + "/"))   # the rule of GVfs
        with self.assertRaises(GLib.Error):
            Gio.File.new_for_path(os.path.join(folder, "Notiz.txt")).trash(None)
        self.assertEqual(os.listdir(folder), ["Notiz.txt"])
        with open(os.path.join(folder, "Notiz.txt"), encoding="utf-8") as file:
            self.assertEqual(file.read(), "Hallo aus iCloud\n")
        with open(os.path.join(folder, "Neu.txt"), "w", encoding="utf-8") as file:
            file.write("vom PC")
        self.assertFails("UnsentFiles", files.turn_off, "drive")
        self.assertTrue(wait(lambda: apple()["files"].get("Neu.txt") == "vom PC"))
        os.remove(os.path.join(folder, "Neu.txt"))
        self.assertTrue(wait(lambda: apple()["trash"] == ["Neu.txt"]))
        with open(os.path.expanduser("~/.config/gtk-3.0/bookmarks"), encoding="utf-8") as file:
            self.assertEqual(file.read(), f"file://{folder.replace(' ', '%20')} iCloud Drive\n")

        files.turn_off("drive")
        self.assertFalse(files.status()["drive"])
        self.assertFalse(os.path.lexists(folder))

    def test_3_session_ends(self):
        files.turn_on("drive")
        folder = files.folder("drive")
        before = apple(expired=True)
        subprocess.run(["rclone", "rc", "--unix-socket", files.socket_path("drive"), "vfs/forget"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            try:
                os.listdir(folder)
            except OSError:
                pass
            if files.status()["files-expired"]:
                break
            time.sleep(1)
        self.assertTrue(files.status()["files-expired"])
        self.assertFalse(os.path.islink(folder))
        after = apple()
        # Apple never saw a sign-in for the account, let alone a wrong password.
        self.assertEqual(after["wrong"], before["wrong"])
        self.assertLessEqual({a for a in after["accounts"][len(before["accounts"]):]}, {""})
        self.assertLessEqual(len(after["accounts"]) - len(before["accounts"]), 12)
        time.sleep(5)
        self.assertEqual(len(apple()["accounts"]), len(after["accounts"]))

        # Signing in again opens the folder again
        files.start_login(USER, PASSWORD)
        self.assertEqual(files.continue_login(CODE), ("", []))
        self.assertTrue(wait(lambda: os.path.islink(folder)))
        self.assertEqual(os.listdir(folder), ["Notiz.txt"])

    def test_4_short_trouble(self):
        """Apple refuses for a moment: no new sign-in, the folder comes back."""
        self.assertTrue(files.status()["drive"])
        files._systemctl("start", "drive")
        apple(expired=True)
        subprocess.run(["rclone", "rc", "--unix-socket", files.socket_path("drive"), "vfs/forget"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertRaises(OSError, os.listdir, files.folder("drive"))
        apple(expired=False)
        self.assertTrue(wait(lambda: not os.path.islink(files.folder("drive"))))
        time.sleep(8)
        self.assertFalse(files.status()["files-expired"])
        files._systemctl("stop", "drive")
        files._systemctl("start", "drive")   # systemd does this by itself
        self.assertEqual(os.listdir(files.folder("drive")), ["Notiz.txt"])

    def test_5_disconnect(self):
        files.disconnect()
        self.assertEqual({k: v for k, v in files.status().items() if k != "files-available"},
                         {"files": False, "files-expired": False, "drive": False, "photos": False})
        self.assertIsNone(files.key())
        self.assertFalse(os.path.lexists(files.folder("drive")))


if __name__ == "__main__":
    unittest.main(verbosity=2, failfast=True)
