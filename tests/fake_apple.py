"""Stands in for Apple's sign-in and iCloud Drive, so that the real rclone can be tested.

Only for the container of run-files.sh: there Apple's host names lead to this
server and its certificate is trusted. POST /_test sets or reads its state.
"""
import base64
import hashlib
import json
import secrets
import ssl
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USER, PASSWORD, CODE = "test@example.com", "Correct Horse 9", "123456"
N = int("AC6BDB41324A9A9BF166DE5E1389582FAF72B6651987EE07FC3192943DB56050A37329CBB4A099ED8193E0757767A13DD52312AB4B0331"
        "0DCD7F48A9DA04FD50E8083969EDB767B0CF6095179A163AB3661A05FBD5FAAAE82918A9962F0B93B855F97993EC975EEAA80D740ADBF4"
        "FF747359D041D5C33EA71D281E446B14773BCA97B43A23FB801676BD207A436C6481F1D2B9078717461A5B9D32E688F87748544523B524"
        "B0D57D5EA77A2775D2ECFA032CFBDBF52FB3786160279004E57AE6AF874E7303CE53299CCC041C7BC308D82A5698F3A8D0C38271AE35F8"
        "E9DBFBB694B5C803D89F7AE435DE236D525F54759B65E372FCD68EF20FA7111F9E4AFF73", 16)
SALT, ITERATIONS = b"0123456789abcdef", 1000
STATE = {"expired": False, "accounts": [], "wrong": 0, "phones": 1, "trusted_devices": True, "sms": []}
FILES = {"doc1": {"name": "Notiz.txt", "data": b"Hallo aus iCloud\n", "etag": 1}}
TRASH, UPLOADS, SRP = [], {}, {}
WEB = "https://www.icloud.com"
SERVICES = {"drivews": {"url": WEB + "/d", "status": "active"}, "docws": {"url": WEB + "/w", "status": "active"},
            "ckdatabasews": {"url": WEB + "/c", "status": "active"}}


def digest(*parts):
    return hashlib.sha256(b"".join(parts)).digest()


def number(data):
    return int.from_bytes(data, "big")


def pad(value):
    return value.to_bytes(256, "big")


def file_item(key):
    name, _, extension = FILES[key]["name"].rpartition(".")
    return {"drivewsid": f"FILE::com.apple.CloudDocs::{key}", "docwsid": key, "item_id": key, "name": name,
            "extension": extension, "type": "FILE", "etag": str(FILES[key]["etag"]), "size": len(FILES[key]["data"]),
            "zone": "com.apple.CloudDocs", "parentId": "FOLDER::com.apple.CloudDocs::root", "status": "OK",
            "dateCreated": "2026-01-02T03:04:05Z", "dateModified": "2026-01-02T03:04:05Z"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def answer(self, status, body=None, **headers):
        data = body if isinstance(body, bytes) else json.dumps({} if body is None else body).encode()
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key.replace("_", "-"), value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_all(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path = self.path.split("?")[0]
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = {}
        if path == "/_test":
            STATE.update(body)
            return self.answer(200, {**STATE, "files": {f["name"]: f["data"].decode() for f in FILES.values()},
                                     "trash": TRASH})
        if path.startswith("/appleauth/auth"):
            return self.sign_in(path.removeprefix("/appleauth/auth"), body)
        if path == "/setup/ws/1/accountLogin":
            if body.get("trustToken") != "trust":
                return self.answer(421, {"error": "no"})
            STATE["expired"] = False
            return self.answer(200, {"dsInfo": {"hsaVersion": 2}, "webservices": SERVICES},
                               Set_Cookie='X-APPLE-WEBAUTH-TOKEN="v=2:t=a=b#c";Path=/;Domain=.icloud.com;Secure')
        if STATE["expired"] or "X-APPLE-WEBAUTH-TOKEN" not in self.headers.get("Cookie", ""):
            return self.answer(421, {"error": "Invalid global session"})
        if path == "/setup/ws/1/validate":
            return self.answer(200, {"dsInfo": {"hsaVersion": 2}, "webservices": SERVICES})
        return self.drive(path, body, raw)

    def sign_in(self, path, body):
        if path == "/authorize/signin":
            return self.answer(200, scnt="s", X_Apple_ID_Session_Id="i")
        if path == "/federate":
            STATE["accounts"].append(body["accountName"])
            return self.answer(200 if body["accountName"] else 400)
        if path == "/signin/init":
            key = hashlib.pbkdf2_hmac("sha256", digest(PASSWORD.encode()), SALT, ITERATIONS, 32)
            v = pow(2, number(digest(SALT, digest(b":", key))), N)
            b = secrets.randbits(256)
            a_bytes = base64.b64decode(body["a"])
            b_bytes = pad((number(digest(pad(N), pad(2))) * v + pow(2, b, N)) % N)
            shared = digest(pad(pow(number(a_bytes) * pow(v, number(digest(a_bytes, b_bytes)), N), b, N)))
            both = bytes(x ^ y for x, y in zip(digest(pad(2)), digest(pad(N))))
            SRP["m1"] = digest(both, digest(USER.encode()), SALT, a_bytes, b_bytes, shared)
            return self.answer(200, {"salt": base64.b64encode(SALT).decode(), "b": base64.b64encode(b_bytes).decode(),
                                     "c": "c", "iteration": ITERATIONS, "protocol": "s2k"})
        if path == "/signin/complete":
            if body["accountName"] != USER or base64.b64decode(body["m1"]) != SRP["m1"]:
                STATE["wrong"] += 1
                return self.answer(403)
            return self.answer(409, X_Apple_Session_Token="session")
        if path == "":
            phones = [{"id": i + 1, "numberWithDialCode": f"+49 ••• {i}{i}", "pushMode": "sms"}
                      for i in range(STATE["phones"])]
            return self.answer(200, {"trustedPhoneNumbers": phones, "noTrustedDevices": not STATE["trusted_devices"],
                                     "authenticationType": "hsa2"})
        if path == "/verify/phone":
            STATE["sms"].append(body["phoneNumber"]["id"])
            return self.answer(200)
        if path.endswith("/securitycode"):
            if self.command == "PUT":
                return self.answer(202)
            if body["securityCode"]["code"] != CODE:
                return self.answer(400, {"error": "wrong code"})
            return self.answer(204, b"", X_Apple_Session_Token="session")
        if path == "/2sv/trust":
            return self.answer(204, b"", X_Apple_TwoSV_Trust_Token="trust", X_Apple_Session_Token="session")
        return self.answer(404)

    def drive(self, path, body, raw):
        root = {"drivewsid": "FOLDER::com.apple.CloudDocs::root", "docwsid": "root", "item_id": "root", "name": "",
                "type": "FOLDER", "etag": "1", "zone": "com.apple.CloudDocs", "status": "OK",
                "dateCreated": "2026-01-02T03:04:05Z", "dateModified": "2026-01-02T03:04:05Z"}
        if path.startswith("/d/retrieveItemDetails"):
            return self.answer(200, [{**root, "items": [file_item(k) for k in FILES], "numberOfItems": len(FILES)}])
        if path.startswith("/w/v1/enumerate/"):
            return self.answer(200, {"drive_item": [{"item_id": k, "item_info": {
                "name": f["name"], "size": str(len(f["data"])), "type": "FILE", "version": str(f["etag"]),
                "modified_at": "1767323045000", "created_at": "1767323045000",
                "urls": {"url_download": f"{WEB}/w/data/{k}"}}} for k, f in FILES.items()]})
        if path.endswith("/download/by_id"):
            key = self.path.split("document_id=")[1].split("&")[0]
            return self.answer(200, {"document_id": key, "data_token": {"url": f"{WEB}/w/data/{key}"}})
        if path.startswith("/w/data/"):
            return self.answer(200, FILES[path.rpartition("/")[2]]["data"])
        if path.endswith("/lookup_by_id"):
            key = self.path.split("document_id=")[1].split("&")[0]
            return self.answer(200, {"document_id": key, "item_id": key, "type": "FILE" if key in FILES else "FOLDER",
                                     "zone": "com.apple.CloudDocs", "etag": "1", "status": {"status_code": 0}})
        if path.endswith("/upload/web"):
            key = f"doc{len(FILES) + len(TRASH) + len(UPLOADS) + 1}"
            UPLOADS[key] = None
            return self.answer(200, [{"url": f"{WEB}/w/put/{key}", "document_id": key}])
        if path.startswith("/w/put/"):
            data = raw
            if raw.startswith(b"--"):   # multipart, the first line is the boundary
                boundary = raw.split(b"\r\n", 1)[0]
                data = raw.split(boundary)[1].split(b"\r\n\r\n", 1)[1][:-2]
            UPLOADS[path.rpartition("/")[2]] = data
            return self.answer(200, {"singleFile": {"referenceChecksum": "r", "size": len(data), "fileChecksum": "f",
                                                    "wrappingKey": "w", "receipt": "x"}})
        if path.endswith("/update/documents"):
            key, name = body["document_id"], body["path"]["path"]
            FILES[key] = {"name": name, "data": UPLOADS.pop(key), "etag": 1}
            return self.answer(200, {"status": {"status_code": 0}, "results": [{"status": {"status_code": 0}, "document": {
                "document_id": key, "item_id": key, "etag": "1", "parent_id": "root", "name": name, "type": "FILE",
                "size": len(FILES[key]["data"]), "mtime": int(time.time()), "zone": "com.apple.CloudDocs"}}]})
        if path == "/d/moveItemsToTrash":
            key = body["items"][0]["drivewsid"].split("::")[-1]
            item = file_item(key)
            TRASH.append(FILES.pop(key)["name"])
            return self.answer(200, {"items": [item]})
        if path == "/d/renameItems":
            key = body["items"][0]["drivewsid"].split("::")[-1]
            FILES[key]["name"] = body["items"][0]["name"]
            return self.answer(200, {"items": [file_item(key)]})
        print("not answered:", self.command, self.path, raw[:200], file=sys.stderr, flush=True)
        return self.answer(404)

    do_GET = do_POST = do_PUT = handle_all

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 443), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(sys.argv[1])
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
