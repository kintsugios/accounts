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

_ = gettext.translation("kintsugi-accounts", "/usr/share/locale", fallback=True).gettext

NAME = "org.kintsugios.Accounts"
PATH = "/org/kintsugios/Accounts"
INTERFACE = "org.kintsugios.Accounts1"
APPLE_ACCOUNT_URL = "https://account.apple.com/account/manage"

ERRORS = {
    "WrongPassword": _("iCloud did not accept the Apple Account or the password. "
                       "Check both, or create a new app-specific password."),
    "Unreachable": _("iCloud cannot be reached. Check the internet connection and try again."),
    "InvalidInput": _("Enter the email address of your Apple Account and an app-specific password "
                      "like abcd-efgh-ijkl-mnop. The password of your Apple Account does not work here."),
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
    comment = _("Use your iCloud calendars and contacts")
    category = "prefs"

    def __init__(self, content_box):
        keywords = _("icloud, apple, account, calendar, contacts, mail")
        self.sidePage = SidePage(_("iCloud"), "cs-kintsugi-icloud", keywords, content_box, module=self)
        self.bus = None
        self.polls = 0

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
        self.bus.call(NAME, PATH, INTERFACE, method, args, None, Gio.DBusCallFlags.NONE, 60000, None, finish)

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

        section = page.add_section(_("Mail"))
        button = Gtk.Button(label=_("Open Mail App"))
        app = Gio.AppInfo.get_default_for_uri_scheme("mailto")
        button.set_sensitive(app is not None)
        button.connect("clicked", lambda *_a: app.launch([], None))
        section.add_row(row(_("Add the account in your mail app"),
                            _("Use your iCloud email address and an app-specific password. "
                              "Thunderbird finds the servers by itself."), button))
        self.holder.show_all()

    def on_switch(self, switch, state, service):
        def done(_value, error):
            switch.set_sensitive(True)
            if not error:
                switch.set_state(state)
            self.polls = 5 if state else 0
            self.refresh()   # show what is really set
        switch.set_sensitive(False)
        self.call("SetICloudService", GLib.Variant("(sb)", (service, state)), done)
        return True

    def on_sign_out(self, button):
        dialog = Gtk.MessageDialog(transient_for=button.get_toplevel(), modal=True,
                                   message_type=Gtk.MessageType.QUESTION, text=_("Sign out of iCloud?"),
                                   secondary_text=_("Calendars and contacts disappear from this computer. "
                                                    "They stay in iCloud."))
        dialog.add_buttons(_("Cancel"), Gtk.ResponseType.CANCEL, _("Sign Out"), Gtk.ResponseType.OK)
        answer = dialog.run()
        dialog.destroy()
        if answer == Gtk.ResponseType.OK:
            button.set_sensitive(False)
            self.call("SignOutICloud", None, lambda *_a: self.refresh())
