"""The iCloud account: calendars and contacts through Evolution Data Server.

EDS does the work. It speaks CalDAV and CardDAV, finds the calendars and
address books of the account and keeps the password in the login keyring.
GNOME Calendar and GNOME Contacts read from it. This module only creates,
changes and removes the one account ("collection source") EDS needs for that.
Clockenstein keeps its own accounts, see clockenstein.py, and so do the mail
apps, see mail.py.

Only app-specific passwords are accepted. The password of the Apple Account
itself does not work with these services and must never end up here.
"""
import base64
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urljoin

import gi
gi.require_version("EDataServer", "1.2")
from gi.repository import EDataServer  # noqa: E402

from . import clockenstein, files, mail  # noqa: E402
from .errors import AccountError  # noqa: E402

UID = "kintsugi-icloud"
# The variables exist for the tests, which bring their own server.
CALDAV_URL = os.environ.get("KINTSUGI_ICLOUD_CALDAV_URL", "https://caldav.icloud.com/")
CARDDAV_URL = os.environ.get("KINTSUGI_ICLOUD_CARDDAV_URL", "https://contacts.icloud.com/")
SERVICES = ("calendars", "contacts")
TIMEOUT = 20

PROPFIND = ('<?xml version="1.0" encoding="utf-8"?>'
            '<propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><prop><%s/></prop></propfind>')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never carry the password on to another address."""

    def redirect_request(self, *args):
        return None


def normalize_password(password):
    """An app-specific password as Apple writes it, or None if it isn't one."""
    letters = re.sub(r"[\s-]", "", password)
    if not re.fullmatch(r"[a-z]{16}", letters):
        return None
    return "-".join(letters[i:i + 4] for i in range(0, 16, 4))


def _ask(url, prop, apple_id, password):
    """Ask the CalDAV server for the addresses in a property. Fails if it refuses the password."""
    token = base64.b64encode(f"{apple_id}:{password}".encode()).decode()
    request = urllib.request.Request(url, data=(PROPFIND % prop).encode(), method="PROPFIND", headers={
        "Authorization": f"Basic {token}", "Depth": "0", "Content-Type": "application/xml; charset=utf-8"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        status = error.code
    except OSError as error:   # URLError and timeouts are OSErrors
        raise AccountError("Unreachable", f"iCloud cannot be reached: {error}") from error
    if status in (401, 403):
        raise AccountError("WrongPassword", "iCloud rejected the Apple Account or the password")
    if status != 207:
        raise AccountError("Unreachable", f"Unexpected answer from iCloud: HTTP {status}")
    try:
        found = ET.fromstring(body).iter("{%s}%s" % (
            "urn:ietf:params:xml:ns:caldav" if prop.startswith("C:") else "DAV:", prop.rpartition(":")[2]))
        return [href.text.strip() for element in found for href in element.iter("{DAV:}href") if href.text]
    except ET.ParseError as error:
        raise AccountError("Unreachable", "Unexpected answer from iCloud") from error


def check_password(apple_id, password):
    _ask(CALDAV_URL, "current-user-principal", apple_id, password)


def _addresses(apple_id, password):
    """The email addresses of the account."""
    principal = _ask(CALDAV_URL, "current-user-principal", apple_id, password)
    url = urljoin(CALDAV_URL, principal[0]) if principal else CALDAV_URL
    if urljoin(url, "/") != urljoin(CALDAV_URL, "/"):   # the password stays with this server
        raise AccountError("Unreachable", "Unexpected answer from iCloud")
    return [a[7:] for a in _ask(url, "C:calendar-user-address-set", apple_id, password)
            if a.lower().startswith("mailto:")]


def _registry():
    return EDataServer.SourceRegistry.new_sync(None)


def _account(registry):
    source = registry.ref_source(UID)
    if source is None:
        raise AccountError("NotSignedIn", "No iCloud account is set up")
    return source


def _collection(source):
    return source.get_extension(EDataServer.SOURCE_EXTENSION_COLLECTION)


def _clockenstein(call, *args):
    """Clockenstein must not get in the way of the account. Returns None if it fails."""
    try:
        return call(CALDAV_URL, *args)
    except Exception as error:  # noqa: BLE001 - its code can fail in any way
        print(f"Clockenstein: {call.__name__} failed: {type(error).__name__}", file=sys.stderr)
        return None


def status():
    registry = _registry()
    source = registry.ref_source(UID)
    if source is None:
        return {"signed-in": False}
    collection = _collection(source)
    children = [s for s in registry.list_sources(None) if s.get_parent() == UID]

    def names(extension):
        return sorted(s.get_display_name() for s in children if s.has_extension(extension))

    # Calendars are on, but Clockenstein does not have them
    missing = (collection.get_calendar_enabled() and clockenstein.is_installed()
               and not _clockenstein(clockenstein.is_connected, collection.get_identity()))
    return {
        "signed-in": True,
        "apple-id": collection.get_identity(),
        "clockenstein-missing": missing,
        "calendars": collection.get_calendar_enabled(),
        "contacts": collection.get_contacts_enabled(),
        "calendar-names": names(EDataServer.SOURCE_EXTENSION_CALENDAR),
        "address-book-names": names(EDataServer.SOURCE_EXTENSION_ADDRESS_BOOK),
        **mail.status(),
        **files.status(),
    }


def sign_in(apple_id, password):
    apple_id = apple_id.strip()
    if not re.fullmatch(r"[^\s:@]+@[^\s:@]+", apple_id):
        raise AccountError("InvalidInput", "The Apple Account is an email address")
    password = normalize_password(password)
    if password is None:
        raise AccountError("InvalidInput", "This is not an app-specific password")
    registry = _registry()
    if registry.ref_source(UID) is not None:
        raise AccountError("AlreadySignedIn", "An iCloud account is already set up")
    check_password(apple_id, password)

    source = EDataServer.Source.new_with_uid(UID, None)
    source.set_display_name("iCloud")
    collection = _collection(source)
    collection.set_backend_name("webdav")
    collection.set_identity(apple_id)
    collection.set_calendar_url(CALDAV_URL)
    collection.set_contacts_url(CARDDAV_URL)
    collection.set_calendar_enabled(True)
    collection.set_contacts_enabled(True)
    collection.set_mail_enabled(False)
    source.get_extension(EDataServer.SOURCE_EXTENSION_AUTHENTICATION).set_user(apple_id)

    # The password first: EDS looks for calendars as soon as the account exists.
    source.store_password_sync(password, True, None)
    try:
        registry.commit_source_sync(source, None)
    except Exception:
        source.delete_password_sync(None)
        raise
    if clockenstein.is_installed():
        _clockenstein(clockenstein.connect, apple_id, password)


def set_service(service, enabled):
    if service in files.SERVICES:
        _account(_registry())
        (files.turn_on if enabled else files.turn_off)(service)
        return
    if service not in SERVICES:
        raise AccountError("InvalidInput", f"Unknown service: {service}")
    source = _account(_registry())
    collection = _collection(source)
    if service == "calendars":
        collection.set_calendar_enabled(enabled)
        if clockenstein.is_installed():
            apple_id = collection.get_identity()
            if not enabled:
                _clockenstein(clockenstein.disconnect, apple_id)
            else:
                password = source.lookup_password_sync(None)[1]
                if password:
                    _clockenstein(clockenstein.connect, apple_id, password)
    else:
        collection.set_contacts_enabled(enabled)
    source.write_sync(None)


def set_mail_app(app):
    """Set up the mailbox in this mail app, or remove it if app is empty."""
    source = _account(_registry())
    if not app:
        mail.disconnect()
        return
    password = source.lookup_password_sync(None)[1]
    if not password:
        raise AccountError("WrongPassword", "The keyring does not have the password")
    apple_id = _collection(source).get_identity()
    mail.connect(app, _addresses(apple_id, password), apple_id, password)


def start_files_login(password):
    """Sign in for iCloud Drive and Photos. This is the password of the Apple Account itself."""
    return files.start_login(_collection(_account(_registry())).get_identity(), password)


def sign_out():
    """Remove the account and its password. Nothing is deleted in iCloud."""
    source = _account(_registry())
    files.disconnect()   # these two can refuse, so they come first
    mail.disconnect()
    if clockenstein.is_installed():
        _clockenstein(clockenstein.disconnect, _collection(source).get_identity())
    source.delete_password_sync(None)
    source.remove_sync(None)
