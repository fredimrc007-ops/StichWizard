"""Brother-Kartenbox auslesen: nachgebaute Box, ohne Gerät und ohne Fenster."""
import os
import random
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "stichwizard"))
import brothercard as bc

ok = []


def check(name, cond):
    ok.append(bool(cond))
    print("✓" if cond else "✗", name)


class FakeBox:
    """Spiegelt die Karte hinter ihrem Ende; antwortet nur nach richtiger Freigabe."""

    def __init__(self, card, empty=False, limit=None, stall=False):
        self.card, self.empty, self.limit, self.stall = card, empty, limit, stall
        self.key, self.known = random.randbytes(4), True      # jede Box hat eigene Schlüssel
        self.queue, self.allowed, self.log, self.h = b"", False, [], b""

    def control(self, kind, req, value, index, data, timeout):
        self.log.append((kind, req))
        if kind == 0xC0:
            if req == bc.HASH:
                self.h = random.randbytes(4)
                return self.h
            if req == bc.CHALLENGE:
                self.allowed = (value, index) == bc.challenge(self.h, self.key)
                if not self.allowed:
                    raise OSError(71, "Protocol error")
                return b"\xff"
            if req == bc.IDENT:
                return bc.ident_reply(self.key, value, index) if self.known else random.randbytes(4)
            return {bc.STATUS: b"\x01", bc.VERSION: b"\xff\xff" if self.empty else b"\x04\x23",
                    bc.STATE: b"\xff"}[req]
        a, n = struct.unpack("<II", data)
        if req == bc.INIT:
            self.queue = bytes(n)
        elif self.allowed and (self.limit is None or a < self.limit):
            self.queue = bytes(self.card[(a + i) % len(self.card)] for i in range(n))
            self.allowed = False
        return data

    def bulk_in(self, n, timeout):
        if self.stall and not self.queue:
            raise OSError(32, "Broken pipe")
        out, self.queue = self.queue[:n], self.queue[n:]
        return out

    def clear_in(self):
        pass


rnd = random.Random(1)
card = rnd.randbytes(100000) + b"\xff" * (131072 - 100000)
# Werte aus einem Mitschnitt von PE-Design (Box mit den Schlüsselbytes 3d 84 41 3b)
KEY = bytes.fromhex("3d84413b")
check("Freigabe wie im Mitschnitt von PE-Design",
      bc.ident_reply(KEY, 0xB7EF, 0x4880).hex() == "f4ccc12a" and
      bc.challenge(bytes.fromhex("9b5e2903"), KEY) == (0x879B, 0xD66A))
fake = FakeBox(b"x")
fake.known = False
try:
    bc.CardBox(fake).read(0, 64)
    check("Unbekannte Freigabe: keine falsche Antwort an die Box", False)
except bc.CardError:
    check("Unbekannte Freigabe: keine falsche Antwort an die Box",
          (0xC0, bc.CHALLENGE) not in fake.log)
fake = FakeBox(card)
box = bc.CardBox(fake)
box.open_card()
check("128-KB-Karte vollständig, Spiegelung erkannt", box.read_all() == card)
check("Nur Lesebefehle gesendet", {r for _, r in fake.log} <= bc.SAFE_IN | bc.SAFE_OUT)
big = rnd.randbytes(524288)
box = bc.CardBox(FakeBox(big))
box.open_card()
check("512-KB-Karte", box.read_all() == big)
box = bc.CardBox(FakeBox(card, limit=131072))
box.open_card()
check("Box bricht am Kartenende ab", box.read_all() == card)
box = bc.CardBox(FakeBox(card, limit=131072, stall=True))
box.open_card()
check("Box lehnt Lesen ohne Daten ab (EPIPE): Karte trotzdem vollständig, auch beim zweiten Mal",
      box.read_all() == card and box.read_all() == card)
for name, call in (("Löschen", lambda: box.ask(0x02, 1)), ("Schreiben", lambda: box.tell(0x09, 0, 1))):
    n = len(box.usb.log)
    try:
        call()
        check(f"{name} gesperrt", False)
    except bc.CardError:
        check(f"{name} gesperrt", len(box.usb.log) == n)
try:
    bc.CardBox(FakeBox(card, empty=True)).open_card()
    check("Ohne Karte: Meldung", False)
except bc.CardError as e:
    check("Ohne Karte: Meldung", "keine Karte" in str(e))
check("usbfs-Codes wie in linux/usbdevice_fs.h (64 Bit)",
      (bc.UsbFs._code(3, 0, 24), bc.UsbFs._code(3, 2, 24), bc.UsbFs._code(2, 15, 4),
       bc.UsbFs._code(2, 16, 4), bc.UsbFs._code(2, 21, 4)) ==
      (0xC0185500, 0xC0185502, 0x8004550F, 0x80045510, 0x80045515) and
      struct.calcsize("@BBHHHIP") == 24 and struct.calcsize("@IIIP") == 24)


class FakeKernel(bc.UsbFs):
    """Schreibt die Antwort wie der Kernel erst beim ioctl in den Puffer."""

    def __init__(self):
        pass

    def _ioctl(self, code, arg):
        import ctypes
        bulk = code & 0xFF == 2
        length, ptr = struct.unpack("@IIIP" if bulk else "@BBHHHIP", arg)[1 if bulk else 4::2]
        ctypes.memmove(ptr, b"\x04\x23", 2)
        return 2


usb = FakeKernel()
check("Antwort der Box kommt aus dem Puffer an (Abfrage und Daten)",
      usb.control(0xC0, bc.VERSION, 0, 0, bytes(2), 1) == b"\x04\x23" and
      usb.bulk_in(64, 1) == b"\x04\x23")
print(f"\n{sum(ok)}/{len(ok)} bestanden")
sys.exit(0 if all(ok) else 1)
