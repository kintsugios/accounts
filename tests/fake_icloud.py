"""A tiny CalDAV/CardDAV server that answers like iCloud, for the tests."""
import base64
import datetime
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USER, PASSWORD = "test@example.com", "abcd-efgh-ijkl-mnop"
NS = ('xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:A="urn:ietf:params:xml:ns:carddav"')
CAL = '<resourcetype><collection/><C:calendar/></resourcetype>'
BOOK = '<resourcetype><collection/><A:addressbook/></resourcetype>'
COMP = '<C:supported-calendar-component-set><C:comp name="VEVENT"/></C:supported-calendar-component-set>'
PRIV = ('<current-user-privilege-set><privilege><read/></privilege><privilege><write/></privilege>'
        '</current-user-privilege-set>')
ME = '<current-user-principal><href>/1/principal/</href></current-user-principal>'
HOMES = ('<C:calendar-home-set><href>/1/calendars/</href></C:calendar-home-set>'
         '<A:addressbook-home-set><href>/1/carddavhome/</href></A:addressbook-home-set>')
TREE = {
    "/": ME,
    "/1/principal/": '<resourcetype><principal/></resourcetype>' + ME + HOMES,
    "/1/calendars/": '<resourcetype><collection/></resourcetype>' + ME,
    "/1/calendars/home/": CAL + COMP + PRIV + '<displayname>Privat</displayname>',
    "/1/calendars/work/": CAL + COMP + PRIV + '<displayname>Arbeit</displayname>',
    "/1/carddavhome/": '<resourcetype><collection/></resourcetype>' + ME,
    "/1/carddavhome/card/": BOOK + PRIV + '<displayname>Kontakte</displayname>',
}

CARD = "/1/carddavhome/card/ada.vcf"
VCARD = ("BEGIN:VCARD\r\nVERSION:3.0\r\nUID:ada\r\nFN:Ada Lovelace\r\nN:Lovelace;Ada;;;\r\n"
         "EMAIL;TYPE=HOME:ada@example.com\r\nTEL;TYPE=CELL:+49 30 123456\r\nEND:VCARD\r\n")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def answer(self, status, body="", headers=()):
        data = body.encode()
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, value)
        self.send_header("Content-Type", "application/xml; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_dav(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        expected = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        given = self.headers.get("Authorization")
        self.server.requests.append((self.command, self.path, given == expected))
        if given != expected:
            return self.answer(401, headers=[("WWW-Authenticate", 'Basic realm="iCloud"')])
        if self.command == "OPTIONS":
            return self.answer(200, headers=[("DAV", "1, 3, calendar-access, addressbook"),
                                             ("Allow", "OPTIONS, PROPFIND, REPORT")])
        if self.command == "GET" and self.path == CARD:
            return self.answer(200, VCARD, [("ETag", '"1"')])
        if self.path not in TREE:
            return self.answer(404)
        paths = [self.path]
        if self.command == "PROPFIND" and self.headers.get("Depth") == "1":
            paths += [p for p in TREE if re.fullmatch(re.escape(self.path) + "[^/]+/", p)]
        if self.command == "REPORT":
            paths = []
        extra = ""
        if self.command == "REPORT" and self.path == "/1/calendars/home/":
            day = datetime.date.today().strftime("%Y%m%d")
            extra = (f'<response><href>{self.path}a.ics</href><propstat><prop><getetag>"1"</getetag><C:calendar-data>'
                     "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:test\r\nBEGIN:VEVENT\r\nUID:a\r\n"
                     f"DTSTAMP:{day}T080000Z\r\nDTSTART:{day}T100000Z\r\nDTEND:{day}T110000Z\r\nSUMMARY:Zahnarzt\r\n"
                     "END:VEVENT\r\nEND:VCALENDAR\r\n</C:calendar-data></prop>"
                     "<status>HTTP/1.1 200 OK</status></propstat></response>")
        if self.path == "/1/carddavhome/card/" and (self.command == "REPORT" or len(paths) and
                                                    self.headers.get("Depth") == "1"):
            data = f"<A:address-data>{VCARD}</A:address-data>" if self.command == "REPORT" else "<resourcetype/>"
            extra = (f'<response><href>{CARD}</href><propstat><prop><getetag>"1"</getetag>'
                     f"<getcontenttype>text/vcard</getcontenttype>{data}</prop>"
                     "<status>HTTP/1.1 200 OK</status></propstat></response>")
        body = "".join(f"<response><href>{p}</href><propstat><prop>{TREE[p]}</prop>"
                       f"<status>HTTP/1.1 200 OK</status></propstat></response>" for p in paths)
        return self.answer(207, f'<?xml version="1.0" encoding="utf-8"?><multistatus {NS}>{body}{extra}</multistatus>')

    do_PROPFIND = do_REPORT = do_OPTIONS = do_GET = handle_dav

    def log_message(self, *args):
        pass


def start():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/"
