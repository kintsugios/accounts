import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path[:0] = [os.path.dirname(__file__), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]
import fake_icloud  # noqa: E402

SERVER, URL = fake_icloud.start()
os.environ["KINTSUGI_ICLOUD_CALDAV_URL"] = os.environ["KINTSUGI_ICLOUD_CARDDAV_URL"] = URL

import gi  # noqa: E402
gi.require_version("Secret", "1")
from gi.repository import Gio, GLib, Secret  # noqa: E402
from kintsugi_accounts import clockenstein, icloud, service  # noqa: E402


def stored_password():
    schema = Secret.Schema.new("org.gnome.Evolution.Data.Source", Secret.SchemaFlags.DONT_MATCH_NAME,
                               {"e-source-uid": Secret.SchemaAttributeType.STRING})
    return Secret.password_lookup_sync(schema, {"e-source-uid": icloud.UID}, None)


class Password(unittest.TestCase):
    def test_app_specific(self):
        self.assertEqual(icloud.normalize_password(" abcdefgh-ijkl mnop"), "abcd-efgh-ijkl-mnop")

    def test_account_password_is_refused(self):
        for password in ("", "Hunter2!Hunter2!", "abcd-efgh-ijkl", "ABCD-EFGH-IJKL-MNOP"):
            self.assertIsNone(icloud.normalize_password(password))


class SettingsPage(unittest.TestCase):
    def test_loads_in_both_layouts_of_cinnamon_settings(self):
        settings = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "settings")
        for name in ("SettingsWidgets.py", "bin/SettingsWidgets.py"):
            with self.subTest(name), tempfile.TemporaryDirectory() as root:
                for path, text in ((name, "class SidePage: pass"), ("xapp/__init__.py", ""),
                                   ("xapp/SettingsWidgets.py", "class SettingsPage: pass\nclass SettingsWidget: pass")):
                    os.makedirs(os.path.dirname(os.path.join(root, path)), exist_ok=True)
                    with open(os.path.join(root, path), "w") as file:
                        file.write(text)
                code = "import gi; gi.require_version('Gtk', '3.0'); import cs_icloud; cs_icloud.SidePage"
                subprocess.run([sys.executable, "-c", code], check=True, cwd=root,
                               env={**os.environ, "PYTHONPATH": f"{root}:{settings}"})


class Service(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cls.process = subprocess.Popen([sys.executable, "-m", "kintsugi_accounts.service"], cwd=root)
        cls.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        for _ in range(50):
            if cls.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                 "NameHasOwner", GLib.Variant("(s)", (service.NAME,)), None, 0, -1, None).unpack()[0]:
                return
            time.sleep(0.1)
        raise RuntimeError("service did not start")

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        cls.process.wait()

    def call(self, method, signature=None, *args):
        parameters = GLib.Variant(signature, args) if signature else None
        value = self.bus.call_sync(service.NAME, service.PATH, service.INTERFACE, method, parameters, None, 0,
                                   30000, None)
        return value.unpack()

    def status(self):
        return self.call("GetICloud")[0]

    def assertFails(self, code, *args):
        with self.assertRaises(GLib.Error) as caught:
            self.call(*args)
        self.assertEqual(Gio.DBusError.get_remote_error(caught.exception), f"{service.NAME}.Error.{code}")

    def clockenstein_events(self):
        now = int(time.time())
        return [e[2] for e in self.bus.call_sync(
            "org.x.clockenstein.Calendar.Service", "/org/x/clockenstein/Calendar/Service",
            "org.x.clockenstein.Calendar.Service", "GetEvents",
            GLib.Variant("(xx)", (now - 86400, now + 86400)), None, 0, 10000, None).unpack()[0]]

    def wait_for_events(self, expected):
        for _ in range(30):
            if self.clockenstein_events() == expected:
                return
            time.sleep(0.5)
        self.assertEqual(self.clockenstein_events(), expected)

    def check_contacts(self):
        try:
            gi.require_version("EBook", "1.2")
        except ValueError:
            return   # gir1.2-ebook-1.2 is not installed
        from gi.repository import EBook
        source = next(s for s in icloud._registry().list_sources("Address Book") if s.get_parent() == icloud.UID)
        client = EBook.BookClient.connect_sync(source, 10, None)
        for _ in range(20):
            contacts = client.get_contacts_sync("", None)[1]
            if contacts:
                break
            time.sleep(0.5)
        self.assertEqual([c.get_property("full-name") for c in contacts], ["Ada Lovelace"])

    def check_clockenstein(self):
        self.wait_for_events(["Zahnarzt"])
        self.call("SetICloudService", "(sb)", "calendars", False)
        self.wait_for_events([])
        self.assertFalse(clockenstein.is_connected(URL, fake_icloud.USER))
        # Signed in before Clockenstein was supported or installed
        self.call("SetICloudService", "(sb)", "calendars", True)
        clockenstein.disconnect(URL, fake_icloud.USER)
        self.assertTrue(self.status()["clockenstein-missing"])
        self.call("SetICloudService", "(sb)", "calendars", False)
        self.call("SetICloudService", "(sb)", "calendars", True)
        self.assertFalse(self.status()["clockenstein-missing"])
        self.wait_for_events(["Zahnarzt"])

    def test_account(self):
        self.assertEqual(self.status(), {"signed-in": False})
        self.assertFails("NotSignedIn", "SignOutICloud")

        # The password of the Apple Account never leaves the computer.
        before = len(SERVER.requests)
        self.assertFails("InvalidInput", "SignInICloud", "(ss)", fake_icloud.USER, "Hunter2!")
        self.assertEqual(len(SERVER.requests), before)

        self.assertFails("WrongPassword", "SignInICloud", "(ss)", fake_icloud.USER, "aaaa-aaaa-aaaa-aaaa")
        self.assertEqual(self.status(), {"signed-in": False})
        self.assertIsNone(stored_password())

        self.call("SignInICloud", "(ss)", fake_icloud.USER, fake_icloud.PASSWORD)
        self.assertEqual(stored_password(), fake_icloud.PASSWORD)
        self.assertFails("AlreadySignedIn", "SignInICloud", "(ss)", fake_icloud.USER, fake_icloud.PASSWORD)
        for _ in range(40):
            status = self.status()
            if status["calendar-names"] and status["address-book-names"]:
                break
            time.sleep(0.5)
        self.assertEqual(status, {
            "signed-in": True, "clockenstein-missing": False, "apple-id": fake_icloud.USER, "calendars": True, "contacts": True,
            "calendar-names": ["Arbeit", "Privat"], "address-book-names": ["Kontakte"]})

        self.check_contacts()
        if clockenstein.is_installed():
            self.check_clockenstein()

        self.call("SetICloudService", "(sb)", "contacts", False)
        self.assertEqual((self.status()["calendars"], self.status()["contacts"]), (True, False))
        self.call("SetICloudService", "(sb)", "contacts", True)
        self.assertTrue(self.status()["contacts"])
        self.assertFails("InvalidInput", "SetICloudService", "(sb)", "photos", True)

        self.call("SignOutICloud")
        self.assertEqual(self.status(), {"signed-in": False})
        self.assertIsNone(stored_password())
        if clockenstein.is_installed():
            self.assertFalse(clockenstein.is_connected(URL, fake_icloud.USER))
            self.assertEqual(self.clockenstein_events(), [])


if __name__ == "__main__":
    unittest.main()
