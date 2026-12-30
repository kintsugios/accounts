#!/usr/bin/python3
"""System Settings > iCloud. Talks to org.kintsugios.Accounts only."""
import gettext

from gi.repository import Gio, GLib, Gtk, Pango
from xapp.SettingsWidgets import SettingsPage, SettingsWidget

# An import error here keeps all of System Settings from starting.
try:
    from SettingsWidgets import SidePage   # Cinnamon of Mint 22
except ModuleNotFoundError:
    from bin.SettingsWidgets import SidePage   # Cinnamon of Mint 27

_ = gettext.translation("kintsugios-accounts", "/usr/share/locale", fallback=True).gettext

NAME = "org.kintsugios.Accounts"
PATH = "/org/kintsugios/Accounts"
INTERFACE = "org.kintsugios.Accounts1"
APPS = {"mailcraft": "MailCraft", "thunderbird": "Thunderbird"}
APPLE_ACCOUNT_URL = "https://account.apple.com/account/manage"

ERRORS = {
    "WrongPassword": _("iCloud did not accept the Apple Account or the password. "
                       "Check both, or create a new app-specific password."),
    "Unreachable": _("iCloud cannot be reached. Check the internet connection and try again."),
    "InvalidInput": _("Enter the email address of your Apple Account and an app-specific password "
                      "like abcd-efgh-ijkl-mnop. The password of your Apple Account does not work here."),
}
MAIL_ERRORS = {
    "MailAppRunning": _("Quit the mail app first, then try again."),
    "MailAppNotStarted": _("Open the mail app once and quit it, then try again."),
    "MailAlreadyThere": _("The mail app already has an account with this address."),
    "NoMailbox": _("This Apple Account has no iCloud mailbox. You can create one at icloud.com."),
    "UnsentMail": _("There is unsent mail in the Outbox. Send or delete it first, then quit the mail app."),
    "Unreachable": ERRORS["Unreachable"],
}

FILES_ERRORS = {
    "WrongPassword": _("Apple did not accept the password. This needs the normal password of your Apple Account, "
                       "not an app-specific one."),
    "WrongCode": _("Apple did not accept the code. Try again or get a new one."),
    "LoginExpired": _("The sign-in is no longer valid. Sign in again."),
    "FolderInUse": _("The folder for it already exists and is not empty. Rename it, then try again."),
    "UnsentFiles": _("Changed files are still on their way to iCloud. Try again in a moment."),
    "InvalidInput": _("Fill in the field first."),
    "Unreachable": ERRORS["Unreachable"],
}


def label(text, dim=False):
    widget = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=60)
    if dim:
        widget.get_style_context().add_class("dim-label")
    return widget


def row(title, subtitle, control):
    widget = SettingsWidget()
    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    texts.pack_start(label(title), False, False, 0)
    if subtitle:
        texts.pack_start(label(subtitle, dim=True), False, False, 0)
    widget.pack_start(texts, True, True, 0)
    if control:
        control.set_valign(Gtk.Align.CENTER)
        widget.pack_end(control, False, False, 0)
    return widget


class Module:
    name = "icloud"
    comment = _("Use your iCloud calendars, contacts, mail, files and photos")
    category = "prefs"

    def __init__(self, content_box):
        keywords = _("icloud, apple, account, calendar, contacts, mail, drive, files, photos")
        self.sidePage = SidePage(_("iCloud"), "cs-kintsugi-icloud", keywords, content_box, module=self)
        self.bus = None
        self.polls = 0
        self.mail_error = None
        self.files_error = None
        self.files_step = None   # of the sign-in: "password", "code" or "phone"
        self.phones = []

    def on_module_selected(self):
        if self.loaded:
            return
        self.holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.sidePage.add_widget(self.holder)
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.refresh()

    # --- service ---

    def call(self, method, args, done):
        def finish(bus, result):
            try:
                value, error = bus.call_finish(result), None
            except GLib.Error as e:
                remote = Gio.DBusError.get_remote_error(e) or ""
                value, error = None, remote.rpartition(".")[2] or "Failed"
            done(value, error)
        self.bus.call(NAME, PATH, INTERFACE, method, args, None, Gio.DBusCallFlags.NONE, 120000, None, finish)

    def refresh(self):
        self.call("GetICloud", None, self.on_status)

    def on_status(self, value, error):
        if error:
            self.show_message(_("The account service does not answer."))
            return
        status = value.unpack()[0]
        if status["signed-in"]:
            self.show_account(status)
            # Right after signing in EDS is still looking for calendars and address books.
            if self.polls and not (status["calendar-names"] and status["address-book-names"]):
                self.polls -= 1
                GLib.timeout_add_seconds(2, lambda: self.refresh() or GLib.SOURCE_REMOVE)
            else:
                self.polls = 0
        else:
            self.show_sign_in()

    # --- pages ---

    def new_page(self):
        for child in self.holder.get_children():
            child.destroy()
        page = SettingsPage()
        self.holder.pack_start(page, True, True, 0)
        return page

    def show_message(self, text):
        self.new_page().add_section().add_row(row(text, None, None))
        self.holder.show_all()

    def show_sign_in(self):
        page = self.new_page()
        section = page.add_section(_("Sign in to iCloud"))
        self.apple_id = Gtk.Entry(width_chars=28, input_purpose=Gtk.InputPurpose.EMAIL,
                                  placeholder_text=_("name@icloud.com"))
        self.password = Gtk.Entry(width_chars=28, visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD,
                                  placeholder_text="xxxx-xxxx-xxxx-xxxx", activates_default=False)
        section.add_row(row(_("Apple Account"), None, self.apple_id))
        section.add_row(row(_("App-specific password"), None, self.password))
        self.button = Gtk.Button(label=_("Sign In"))
        self.button.get_style_context().add_class("suggested-action")
        self.message = label("")
        self.message.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.spinner = Gtk.Spinner()
        last = SettingsWidget()
        last.pack_start(self.message, True, True, 0)
        last.pack_end(self.button, False, False, 0)
        last.pack_end(self.spinner, False, False, 6)
        section.add_row(last)

        section = page.add_section(_("How to get an app-specific password"))
        link = Gtk.LinkButton(uri=APPLE_ACCOUNT_URL, label=_("Open Apple Account…"))
        section.add_row(row(_("Create it at account.apple.com under Sign-In and Security"),
                            _("Your normal password stays with Apple. You can revoke the "
                              "app-specific password there at any time."), link))

        self.button.connect("clicked", self.on_sign_in)
        self.password.connect("activate", self.on_sign_in)
        self.apple_id.connect("activate", lambda *_a: self.password.grab_focus())
        self.holder.show_all()

    def on_sign_in(self, _widget):
        if not self.button.get_sensitive():
            return
        self.button.set_sensitive(False)
        self.spinner.start()
        self.message.set_text("")
        args = GLib.Variant("(ss)", (self.apple_id.get_text(), self.password.get_text()))
        self.call("SignInICloud", args, self.on_signed_in)

    def on_signed_in(self, _value, error):
        if error and error != "AlreadySignedIn":
            self.button.set_sensitive(True)
            self.spinner.stop()
            self.message.set_text(ERRORS.get(error, _("Signing in failed.")))
            return
        self.polls = 10
        self.refresh()

    def show_account(self, status):
        page = self.new_page()
        section = page.add_section(_("iCloud"))
        sign_out = Gtk.Button(label=_("Sign Out…"))
        sign_out.connect("clicked", self.on_sign_out)
        section.add_row(row(status["apple-id"], _("Signed in"), sign_out))

        section = page.add_section(_("Use on this computer"))
        for service, title, names in (("calendars", _("Calendars"), status["calendar-names"]),
                                      ("contacts", _("Contacts"), status["address-book-names"])):
            switch = Gtk.Switch(active=status[service])
            switch.connect("state-set", self.on_switch, service)
            subtitle = ", ".join(names)
            if service == "calendars" and status["clockenstein-missing"]:
                subtitle = _("Not in the Calendar app yet. Turn this off and on again to add them.")
            section.add_row(row(title, subtitle, switch))

        self.add_mail(page.add_section(_("Mail")), status)
        if status["files-available"]:
            self.add_files(page.add_section(_("iCloud Drive and Photos")), status)
        self.holder.show_all()

    def add_mail(self, section, status):
        apps = status["mail-apps"]
        if not apps:
            section.add_row(row(_("Install a mail app first"), _("This works with Thunderbird and MailCraft."), None))
            return
        combo = None
        if status["mail"]:
            subtitle = _("{address} in {app}").format(address=status["mail-address"], app=APPS[status["mail-app"]])
        else:
            subtitle = _("Adds your iCloud mailbox to {app}.").format(app=APPS[apps[0]])
            if len(apps) > 1:
                subtitle = _("Adds your iCloud mailbox to this app.")
                combo = Gtk.ComboBoxText(valign=Gtk.Align.CENTER)
                for app in apps:
                    combo.append(app, APPS[app])
                combo.set_active(0)
        switch = Gtk.Switch(active=status["mail"])
        switch.connect("state-set", self.on_mail_switch, combo, apps[0])
        widget = row(_("Mail"), subtitle, switch)
        if combo:
            widget.pack_end(combo, False, False, 6)
        section.add_row(widget)
        if self.mail_error:
            section.add_row(row(self.mail_error, None, None))
            self.mail_error = None

    def on_mail_switch(self, switch, state, combo, app):
        def done(_value, error):
            self.mail_error = MAIL_ERRORS.get(error, _("The mailbox could not be changed.")) if error else None
            self.refresh()   # show what is really set
        switch.set_sensitive(False)
        if combo:
            app = combo.get_active_id()
            combo.set_sensitive(False)
        self.call("SetICloudMailApp", GLib.Variant("(s)", (app if state else "",)), done)
        return True

    # --- iCloud Drive and Photos ---

    def add_files(self, section, status):
        if self.files_step:
            self.add_files_sign_in(section)
        elif status["files"] and not status["files-expired"]:
            for service, title, subtitle in (
                    ("drive", _("iCloud Drive"), _("The folder iCloud Drive in your home folder")),
                    ("photos", _("Photos"), _("The folder iCloud Photos in your pictures, to view and copy"))):
                switch = Gtk.Switch(active=status[service])
                switch.connect("state-set", self.on_switch, service)
                section.add_row(row(title, subtitle, switch))
        else:
            again = status["files-expired"]
            button = Gtk.Button(label=_("Sign In…") if again else _("Set Up…"))
            button.connect("clicked", lambda *_a: self.show_files_step("password"))
            section.add_row(row(
                _("Apple has ended the session") if again else _("Your files and photos as folders"),
                _("This needs the normal password of your Apple Account and a code from your iPhone or Mac. "
                  "The password is not stored. Apple asks for a new sign-in about once a month."), button))
        if self.files_error:
            section.add_row(row(self.files_error, None, None))
            self.files_error = None

    def show_files_step(self, step):
        self.files_step = step
        self.polls = 0
        self.refresh()

    def add_files_sign_in(self, section):
        buttons = Gtk.Box(spacing=6)
        confirm = Gtk.Button(label=_("Continue"))
        confirm.get_style_context().add_class("suggested-action")
        cancel = Gtk.Button(label=_("Cancel"))
        if self.files_step == "phone":
            field = Gtk.ComboBoxText()
            for value, number in self.phones:
                field.append(value, number)
            field.set_active(0)
            value = field.get_active_id
            section.add_row(row(_("Send the code to"), None, field))
        elif self.files_step == "code":
            field = Gtk.Entry(width_chars=12, max_length=8, input_purpose=Gtk.InputPurpose.DIGITS)
            value = field.get_text
            section.add_row(row(_("Code"), _("It appears on your iPhone, iPad or Mac."), field))
            sms = Gtk.Button(label=_("Send Text Message"))
            sms.connect("clicked", lambda *_a: send("sms"))
            buttons.add(sms)
        else:
            field = Gtk.Entry(width_chars=28, visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD)
            value = field.get_text
            section.add_row(row(_("Password of your Apple Account"), _("Not an app-specific password"), field))

        def send(answer):
            method = "SignInICloudFiles" if self.files_step == "password" else "ContinueICloudFiles"
            for widget in (field, buttons):
                widget.set_sensitive(False)
            spinner.start()
            self.call(method, GLib.Variant("(s)", (answer,)), self.on_files_step)
        confirm.connect("clicked", lambda *_a: send(value()))
        cancel.connect("clicked", self.on_files_cancel)
        if isinstance(field, Gtk.Entry):
            field.connect("activate", lambda *_a: send(value()))
            GLib.idle_add(field.grab_focus)
        spinner = Gtk.Spinner()
        buttons.add(cancel)
        buttons.add(confirm)
        last = SettingsWidget()
        last.pack_end(buttons, False, False, 0)
        last.pack_end(spinner, False, False, 6)
        section.add_row(last)

    def on_files_step(self, value, error):
        if error:
            self.files_error = FILES_ERRORS.get(error, _("Signing in failed."))
            if error == "LoginExpired":
                self.files_step = None
            self.refresh()
            return
        step, self.phones = value.unpack()
        self.files_step = step or None
        if step:
            self.refresh()
        else:
            self.call("SetICloudService", GLib.Variant("(sb)", ("drive", True)), self.on_files_switched)

    def on_files_switched(self, _value, error):
        if error:
            self.files_error = FILES_ERRORS.get(error, _("The folder could not be changed."))
        self.refresh()

    def on_files_cancel(self, _widget):
        self.files_step = None
        self.call("CancelICloudFiles", None, lambda *_a: self.refresh())

    def on_switch(self, switch, state, service):
        def done(_value, error):
            if service in ("drive", "photos"):
                self.on_files_switched(None, error)
                return
            switch.set_sensitive(True)
            if not error:
                switch.set_state(state)
            self.polls = 5 if state else 0
            self.refresh()   # show what is really set
        switch.set_sensitive(False)
        self.call("SetICloudService", GLib.Variant("(sb)", (service, state)), done)
        return True

    def on_sign_out(self, button):
        def done(_value, error):
            if error == "UnsentFiles":
                self.files_error = FILES_ERRORS[error]
            elif error:
                self.mail_error = MAIL_ERRORS.get(error, _("Signing out failed."))
            self.refresh()
        dialog = Gtk.MessageDialog(transient_for=button.get_toplevel(), modal=True,
                                   message_type=Gtk.MessageType.QUESTION, text=_("Sign out of iCloud?"),
                                   secondary_text=_("Calendars, contacts, mail and files disappear from this computer. "
                                                    "They stay in iCloud."))
        dialog.add_buttons(_("Cancel"), Gtk.ResponseType.CANCEL, _("Sign Out"), Gtk.ResponseType.OK)
        answer = dialog.run()
        dialog.destroy()
        if answer == Gtk.ResponseType.OK:
            button.set_sensitive(False)
            self.call("SignOutICloud", None, done)
