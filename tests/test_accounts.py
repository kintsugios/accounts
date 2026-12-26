import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path[:0] = [os.path.dirname(__file__), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]
import fake_icloud  # noqa: E402

SERVER, URL = fake_icloud.start()
MAIL, os.environ["KINTSUGI_ICLOUD_IMAP"] = fake_icloud.start_mail()
os.environ["KINTSUGI_ICLOUD_SMTP"] = "127.0.0.1:1587"
os.environ["KINTSUGI_ICLOUD_CALDAV_URL"] = os.environ["KINTSUGI_ICLOUD_CARDDAV_URL"] = URL

import gi  # noqa: E402
gi.require_version("Secret", "1")
from gi.repository import Gio, GLib, Secret  # noqa: E402
from kintsugi_accounts import clockenstein, files, icloud, mail, mailcraft, service, thunderbird  # noqa: E402
from kintsugi_accounts.errors import AccountError  # noqa: E402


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


class MailAddresses(unittest.TestCase):
    def test_choice(self):
        self.assertEqual(mail.choose(["Ada@gmail.com", "ada@mac.com", "ada@me.com", "b@icloud.com", "c@icloud.com",
                                      "x@icloud.com.example.org"], "c@icloud.com"),
                         ["c@icloud.com", "b@icloud.com", "ada@me.com", "ada@mac.com"])


class MailCraftOutbox(unittest.TestCase):
    def test_unsent_mail_keeps_the_account(self):
        folders = {"accounts": [{"id": 10, "folders": [{"kind": "outbox", "messages": 1}]}]}
        with mock.patch.object(mailcraft, "_find", return_value={"id": 10}), \
                mock.patch.object(mailcraft, "_run", return_value=[folders]) as run:
            with self.assertRaises(AccountError) as caught:
                mailcraft.disconnect("ada@icloud.com", mail.IMAP, mail.SMTP)
        self.assertEqual(caught.exception.code, "UnsentMail")
        run.assert_called_once()


class ThunderbirdProfile(unittest.TestCase):
    PREFS = '''// Mozilla User Preferences
user_pref("mail.account.account1.server", "server1");
user_pref("mail.account.account3.identities", "id4");
user_pref("mail.account.account3.server", "server5");
user_pref("mail.account.lastKey", 7);
user_pref("mail.accountmanager.accounts", "account3,account1");
user_pref("mail.accountmanager.defaultaccount", "account3");
user_pref("mail.identity.id4.smtpServer", "smtp2");
user_pref("mail.server.server1.type", "none");
user_pref("mail.server.server5.hostname", "imap.example.com");
user_pref("mail.server.server5.type", "imap");
user_pref("mail.server.server5.userName", "ada@example.com");
user_pref("mail.smtpserver.smtp2.hostname", "smtp.example.com");
user_pref("mail.smtpservers", "smtp2");
user_pref("some.quote", "a \\"b\\" \\\\ ü");
'''

    def test_other_accounts_stay_as_they_are(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, HOME=home), \
                mock.patch.object(thunderbird, "_remember_password", side_effect=ValueError):
            profile = os.path.join(home, ".thunderbird", "x.default")
            os.makedirs(profile)
            path = os.path.join(profile, "prefs.js")
            for name, text in ((path, self.PREFS), (os.path.join(home, ".thunderbird", "profiles.ini"),
                                                    "[Profile0]\nPath=x.default\nDefault=1\n"),
                               (os.path.join(profile, "logins.json"),
                                json.dumps({"logins": [{"hostname": "imap://imap.example.com"},
                                                       {"hostname": f"imap://{mail.IMAP['host']}"}]}))):
                with open(name, "w", encoding="utf-8") as file:
                    file.write(text)
            thunderbird.connect("ada@icloud.com", ["ada@me.com"], "Ada", "secret", mail.IMAP, mail.SMTP)
            prefs = thunderbird._read(profile)[1]
            self.assertEqual(prefs["mail.accountmanager.accounts"], "account3,account1,account8")
            self.assertEqual(prefs["mail.accountmanager.defaultaccount"], "account3")
            self.assertEqual(prefs["mail.account.account8.identities"], "id5,id6")
            self.assertEqual(prefs["mail.smtpservers"], "smtp2,smtp3")
            with open(path + ".before-kintsugi", encoding="utf-8") as file:
                self.assertEqual(file.read(), self.PREFS)

            thunderbird.disconnect("ada@icloud.com", mail.IMAP, mail.SMTP)
            with open(path, encoding="utf-8") as file:
                after = file.read()
            self.assertEqual(sorted(after.replace('lastKey", 8', 'lastKey", 7').splitlines()),
                             sorted(self.PREFS.splitlines()))
            with open(os.path.join(profile, "logins.json"), encoding="utf-8") as file:
                self.assertEqual(json.load(file)["logins"], [{"hostname": "imap://imap.example.com"}])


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

    def check_mail(self):
        self.assertFails("InvalidInput", "SetICloudMailApp", "(s)", "pigeon")
        for app in mail.APPS:
            if app not in mail.installed_apps():
                self.assertFails("MailAppMissing", "SetICloudMailApp", "(s)", app)
                continue
            with self.subTest(app):
                MAIL.has_mailbox = False
                self.assertFails("NoMailbox", "SetICloudMailApp", "(s)", app)
                self.assertFalse(self.status()["mail"])
                MAIL.has_mailbox = True
                self.call("SetICloudMailApp", "(s)", app)
                status = self.status()
                self.assertEqual((status["mail"], status["mail-app"], status["mail-address"]),
                                 (True, app, "ada@icloud.com"))
                self.assertFails("MailAlreadyThere", "SetICloudMailApp", "(s)", app)
                if shutil.which("Xvfb"):
                    self.check_mail_app_signs_in(app)
                self.call("SetICloudMailApp", "(s)", "")
                self.assertFalse(self.status()["mail"])
                self.assertFalse(mail.APPS[app].has("ada@icloud.com", mail.IMAP))

    def check_mail_app_signs_in(self, app):
        """The real app signs in by itself, and nothing is changed while it is open."""
        MAIL.logins.clear()
        process = subprocess.Popen(["xvfb-run", "-a", app], start_new_session=True, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env={**os.environ, "LIBGL_ALWAYS_SOFTWARE": "1"})
        try:
            for _ in range(60):
                if MAIL.logins:
                    break
                time.sleep(0.5)
            self.assertIn(("ada@icloud.com", True), MAIL.logins)
            self.assertNotIn(False, [good for _user, good in MAIL.logins])
            self.assertFails("MailAppRunning", "SetICloudMailApp", "(s)", "")
            self.assertFails("MailAppRunning", "SignOutICloud")
            self.assertTrue(self.status()["mail"])
        finally:
            time.sleep(2)
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(20)
            time.sleep(2)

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
            "calendar-names": ["Arbeit", "Privat"], "address-book-names": ["Kontakte"],
            "mail": False, "mail-app": "", "mail-address": "", "mail-apps": mail.installed_apps(),
            "files-available": files.is_available(), "files": False, "files-expired": False, "drive": False,
            "photos": False})

        self.check_contacts()
        self.check_mail()
        if clockenstein.is_installed():
            self.check_clockenstein()

        self.call("SetICloudService", "(sb)", "contacts", False)
        self.assertEqual((self.status()["calendars"], self.status()["contacts"]), (True, False))
        self.call("SetICloudService", "(sb)", "contacts", True)
        self.assertTrue(self.status()["contacts"])
        self.assertFails("InvalidInput", "SetICloudService", "(sb)", "pigeons", True)
        self.assertFails("NotSignedIn", "SetICloudService", "(sb)", "drive", True)

        apps = mail.installed_apps()
        if apps:
            self.call("SetICloudMailApp", "(s)", apps[0])
        self.call("SignOutICloud")
        for app in apps:
            self.assertFalse(mail.APPS[app].has("ada@icloud.com", mail.IMAP))
        self.assertEqual(self.status(), {"signed-in": False})
        self.assertIsNone(stored_password())
        if clockenstein.is_installed():
            self.assertFalse(clockenstein.is_connected(URL, fake_icloud.USER))
            self.assertEqual(self.clockenstein_events(), [])


if __name__ == "__main__":
    unittest.main()
