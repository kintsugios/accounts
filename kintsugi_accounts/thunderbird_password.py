"""Encrypts text for Thunderbird's password store, with Thunderbird's own NSS library.

Runs as a process of its own: python3 -m kintsugi_accounts.thunderbird_password
<library directory> <profile>, a JSON list of texts on stdin, the encrypted
ones on stdout. It fails if the profile has a primary password.
"""
import base64
import ctypes
import json
import os
import sys


class Item(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint), ("data", ctypes.c_void_p), ("len", ctypes.c_uint)]


def main(library, profile):
    texts = json.load(sys.stdin)
    nss = ctypes.CDLL(os.path.join(library, "libnss3.so"))
    nss.PK11_GetInternalKeySlot.restype = ctypes.c_void_p
    for function in (nss.PK11_NeedUserInit, nss.PK11_FreeSlot):
        function.argtypes = [ctypes.c_void_p]
    nss.PK11_InitPin.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
    nss.PK11_CheckUserPassword.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    nss.PK11SDR_Encrypt.argtypes = [ctypes.POINTER(Item), ctypes.POINTER(Item), ctypes.POINTER(Item), ctypes.c_void_p]
    if nss.NSS_InitReadWrite(f"sql:{profile}".encode()):
        sys.exit("The password store cannot be opened")
    slot = nss.PK11_GetInternalKeySlot()
    try:
        if nss.PK11_NeedUserInit(slot) and nss.PK11_InitPin(slot, None, b""):
            sys.exit("The password store cannot be set up")
        if nss.PK11_CheckUserPassword(slot, b""):
            sys.exit("The password store has a primary password")
        result = []
        for text in texts:
            data = text.encode()
            buffer = ctypes.create_string_buffer(data, len(data))
            encrypted = Item()
            if nss.PK11SDR_Encrypt(Item(), Item(0, ctypes.addressof(buffer), len(data)), encrypted, None):
                sys.exit("Encrypting failed")
            result.append(base64.b64encode(ctypes.string_at(encrypted.data, encrypted.len)).decode())
    finally:
        nss.PK11_FreeSlot(slot)
        nss.NSS_Shutdown()
    print(json.dumps(result))


if __name__ == "__main__":
    main(*sys.argv[1:])
