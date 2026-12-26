"""org.kintsugios.Accounts: the accounts of this user, on the session bus.

The settings page talks to this service only, so what is behind an account can
change without touching the page. D-Bus starts it on demand; it quits when
nobody has called it for a while.
"""
import sys
import threading
import traceback

from gi.repository import Gio, GLib

from . import files, icloud
from .errors import AccountError

NAME = "org.kintsugios.Accounts"
PATH = "/org/kintsugios/Accounts"
INTERFACE = "org.kintsugios.Accounts1"
IDLE_SECONDS = 120

XML = f"""
<node>
  <interface name="{INTERFACE}">
    <method name="GetICloud"><arg type="a{{sv}}" direction="out" name="status"/></method>
    <method name="SignInICloud">
      <arg type="s" direction="in" name="apple_id"/>
      <arg type="s" direction="in" name="app_password"/>
    </method>
    <method name="SetICloudService">
      <arg type="s" direction="in" name="service"/>
      <arg type="b" direction="in" name="enabled"/>
    </method>
    <method name="SetICloudMailApp">
      <arg type="s" direction="in" name="app"/>
    </method>
    <method name="SignInICloudFiles">
      <arg type="s" direction="in" name="apple_password"/>
      <arg type="s" direction="out" name="next"/>
      <arg type="a(ss)" direction="out" name="choices"/>
    </method>
    <method name="ContinueICloudFiles">
      <arg type="s" direction="in" name="answer"/>
      <arg type="s" direction="out" name="next"/>
      <arg type="a(ss)" direction="out" name="choices"/>
    </method>
    <method name="CancelICloudFiles"/>
    <method name="SignOutICloud"/>
    <signal name="ICloudChanged"/>
  </interface>
</node>
"""


def _pack(status):
    types = {bool: "b", str: "s", list: "as"}
    return GLib.Variant("(a{sv})", ({k: GLib.Variant(types[type(v)], v) for k, v in status.items()},))


class Service:
    def __init__(self, loop):
        self.loop = loop
        self.busy = 0
        self.idle = 0
        self.lock = threading.Lock()   # one change at a time
        self.methods = {
            "GetICloud": lambda: _pack(icloud.status()),
            "SignInICloud": icloud.sign_in,
            "SetICloudService": icloud.set_service,
            "SetICloudMailApp": icloud.set_mail_app,
            "SignInICloudFiles": lambda password: GLib.Variant("(sa(ss))", icloud.start_files_login(password)),
            "ContinueICloudFiles": lambda answer: GLib.Variant("(sa(ss))", files.continue_login(answer)),
            "CancelICloudFiles": files.abort_login,
            "SignOutICloud": icloud.sign_out,
        }
        self._restart_idle()

    def _restart_idle(self):
        if self.idle:
            GLib.source_remove(self.idle)
        self.idle = GLib.timeout_add_seconds(IDLE_SECONDS, self._on_idle)

    def _on_idle(self):
        if self.busy or files.login_in_progress():
            return GLib.SOURCE_CONTINUE
        self.idle = 0
        self.loop.quit()
        return GLib.SOURCE_REMOVE

    def on_call(self, connection, _sender, _path, _interface, method, parameters, invocation):
        self.busy += 1
        self._restart_idle()
        # EDS and the network block, so not on the main loop.
        threading.Thread(target=self._run, args=(connection, method, parameters.unpack(), invocation),
                         daemon=True).start()

    def _run(self, connection, method, args, invocation):
        result = error = None
        try:
            with self.lock:
                result = self.methods[method](*args)
        except AccountError as e:
            error = (e.code, str(e))
        except Exception as e:  # noqa: BLE001 - the caller must get an answer
            # Frames only: no arguments, which would include the password.
            traceback.print_tb(e.__traceback__)
            print(f"{method} failed: {type(e).__name__}", file=sys.stderr)
            error = ("Failed", getattr(e, "message", None) or type(e).__name__)
        GLib.idle_add(self._finish, connection, method, invocation, result, error)

    def _finish(self, connection, method, invocation, result, error):
        self.busy -= 1
        if error:
            invocation.return_dbus_error(f"{NAME}.Error.{error[0]}", error[1])
        else:
            invocation.return_value(result)
            if method != "GetICloud":
                connection.emit_signal(None, PATH, INTERFACE, "ICloudChanged", None)
        return GLib.SOURCE_REMOVE


def main():
    loop = GLib.MainLoop()
    service = Service(loop)
    interface = Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0]
    Gio.bus_own_name(
        Gio.BusType.SESSION, NAME, Gio.BusNameOwnerFlags.NONE,
        lambda connection, _name: connection.register_object(PATH, interface, service.on_call, None, None),
        None, lambda *_: loop.quit())
    loop.run()
    files.abort_login()


if __name__ == "__main__":
    main()
