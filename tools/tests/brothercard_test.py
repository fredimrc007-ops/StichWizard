"""Brother-Kartenbox lesen und schreiben: nachgebaute Box, ohne Gerät und ohne Fenster.

Mit dem Pfad einer echten Kartensicherung als Argument wird zusätzlich geprüft, dass das Abbild
dieser Karte Byte für Byte neu entsteht."""
import os
import random
import struct
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "stichwizard"))
import brothercard as bc
import brotherimage as bi
import pyembroidery as pe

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
        self.at = self.left = 0             # laufender Schreibbefehl
        self.break_after = None             # Bytes, nach denen das Schreiben abreißt
        self.erased = 0

    def control(self, kind, req, value, index, data, timeout):
        self.log.append((kind, req))
        assert self.left == 0, "Befehl mitten im Schreiben"
        if (kind, req) == (0xC0, bc.ERASE):
            self.card, self.erased = b"\xff" * len(self.card), self.erased + 1
            return b"\xff"
        if (kind, req) == (0x40, bc.WRITE):
            assert self.allowed, "Schreiben ohne Freigabe"
            self.allowed = False
            self.at, self.left = struct.unpack("<II", data)
            return data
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

    def bulk_out(self, part, timeout):
        assert len(part) <= 16 and len(part) <= self.left
        if self.break_after is not None:
            self.break_after -= len(part)
            if self.break_after < 0:
                self.left = 0
                raise OSError(19, "No such device")
        old = self.card[self.at:self.at + len(part)]
        # Flash: ein Bit geht beim Schreiben nur von 1 nach 0
        self.card = (self.card[:self.at] + bytes(a & b for a, b in zip(old, part)) +
                     self.card[self.at + len(part):])
        self.at, self.left = self.at + len(part), self.left - len(part)
        return len(part)

    def clear_in(self):
        pass

    def clear_out(self):
        pass

    def close(self):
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


# ---- Kartenabbild
def template(size=524288):
    """Nachgebaute Karte im Aufbau von PE-DESIGN LE: gleiche Zeiger, erfundene Tabellen, leeres
    Muster mit zwei Farben."""
    n, d = 2, bytearray(b"\xff" * size)

    def put(o, *parts):
        for x in parts:
            x = bi.pack(x) if isinstance(x, int) else x
            d[o:o + len(x)] = x
            o += len(x)
        return o
    put(0, b"Copyright by brother industries ltd.")
    put(0xC0, b"brother_sewing")
    put(0xF0, b"2000/01/01 date")
    a = 0x4100                              # Zeiger, neun freie Bytes, sechs Zeiger
    q = a + 12 + 18 + 6                     # ab hier je Farbe ein Byte
    zeros = q + 3
    s = zeros + n
    lists = s + 9                           # drei Zeiger auf je zwei Bytes
    info = lists + 9 + 4                    # Zahl der Muster, Zeiger auf die Farbliste
    colors = info + 1 + 12 + 9 + 2
    end = colors + n
    table = end + len(bi.END_MARK)
    pics = table + 3 * (n + 2)
    block = pics + bi.THUMB * (n + 1)
    put(bi.BASE, a)
    put(0x4018, s + 6)
    put(a, info, b"\xff" * 9, q, zeros, s, s + 3, q, s, b"\xff" * 6)
    put(q, table + 3, bytes(n), b"\x06\x26\x00", table, b"\x00\x06\x26")
    put(lists, s, info, zeros, bytes(4))
    put(info, b"\x01", bytes(12), b"\xff" * 3, colors - 2, colors, bytes(2), b"\x05\x06",
        bi.END_MARK)
    put(table, *[pics + bi.THUMB * i for i in range(n + 1)], block)
    put(pics, bytes(bi.THUMB * (n + 1)))
    stitches = bytes.fromhex("9000 9000 0a0a feb002 7676 ff")
    tail = put(block, bytes(4), b"\xf0", struct.pack("<HHHH", 10, 10, 0x1E0, 0x1B0), stitches)
    labels, rgb = tail + 21, tail + 21 + bi.LABEL * n
    codes = rgb + 3 + 3 * n
    put(tail, tail + 18, labels, rgb, rgb + 3, bytes((0x30, 0, 0x18, 0, 0, 0)), labels,
        bytes(72) + b"\x5a" * 72, bytes(72) + b"\x5a" * 72, rgb + 3, bytes(3 * n), codes + 3,
        b"\x0d\x84\x03" * n)
    for o, x in ((0xA1, end), (0x157, info), (0x165, info + 13), (0x187, info), (0x18B, info),
                 (0x192, tail), (0x196, codes), (0x1000, table + 3 * (n + 1)),
                 (0x1045, 0x1077), (0x1048, 0x1073)):
        put(o, x)
    d[0x1077], d[0x1073] = n - 1, 6
    return bytes(d)


def pes(n, big=300, start=(50, 20)):
    p = pe.EmbPattern()
    for k in range(n):
        p.add_thread({"rgb": rnd.randrange(1 << 24)})
        if k:
            p.color_change()
        p.add_stitch_absolute(pe.JUMP, *start)
        for _ in range(200):
            p.add_stitch_absolute(pe.STITCH, rnd.randrange(-150, 150), rnd.randrange(-big, big))
    p.end()
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "t.pes")
        pe.write(p, path, {"version": "6"})
        with open(path, "rb") as f:
            return f.read()


def same(a, b):
    return all(getattr(a, k) == getattr(b, k) for k in
               ("width", "height", "stitches", "indexes", "rgb", "codes", "thumbs"))


tpl = template()
bi.check_template(tpl)
first = bi.card_design(tpl)
for n in (1, 2, 7, 40):
    design = bi.read_design(pes(n))
    img = bi.build(tpl, design, "2026/01/02")
    bi.check_template(img)
    check(f"{n} Farbe(n): Muster vollständig auf der Karte, Tabellen wieder zurückführbar",
          same(design, bi.card_design(img)) and
          bi.resize_tables(img, first.indexes)[0] == bi.resize_tables(tpl, first.indexes)[0])
xy = [(x, y) for art, x, y, _ in bi.walk(bi.rebase(bytes.fromhex("9032 9014 0a0a 7676 ff"))[0])
      if art == "stich"]
check("Startpunkt zählt ab links oben", xy == [(10, 10), (0, 0)])
far = bi.rebase(bytes.fromhex("9000 97ff 0000 a000 a7ff 0000 a000 a7ff 0000 a800 a800 a800 a800"
                              "a800 a800 0000 ff"))[0]
check("Start weiter als 204 mm vom Rand", min(y for a, x, y, _ in bi.walk(far) if a == "stich") == 0)
try:
    bi.check_template(b"\xff" * 524288)
    check("Leere Karte ist keine Vorlage", False)
except bi.ImageError:
    check("Leere Karte ist keine Vorlage", True)

# ---- Schreiben
design = bi.read_design(pes(3))
make = lambda old: bi.build(tpl, design, "2026/01/02")
with tempfile.TemporaryDirectory() as tmp:
    fake = FakeBox(tpl)
    path = os.path.join(tmp, "a.bin")
    img = bc.write_card(make, path, bi.MAGIC[0], usb=fake)
    check("Karte beschrieben, alter Inhalt gesichert",
          fake.card == img and open(path, "rb").read() == tpl and fake.erased == 1)
    fake = FakeBox(tpl)

    def bad(old):
        raise bi.ImageError("zu groß")
    for name, call in (("Muster passt nicht", lambda: bc.write_card(bad, path + "1", 0xC0, usb=fake)),
                       ("Sicherung geht nicht", lambda: bc.write_card(make, path, 0xC0, usb=fake)),
                       ("Karte vorher nicht gelesen", lambda: bc.CardBox(fake).program(img, 0xC0))):
        try:
            call()
            check(f"{name}: Karte bleibt unberührt", False)
        except (bi.ImageError, OSError, bc.CardError):
            check(f"{name}: Karte bleibt unberührt", fake.card == tpl and fake.erased == 0)
    fake.break_after = 20000
    try:
        bc.write_card(make, path + "2", 0xC0, usb=fake)
        check("Abbruch beim Schreiben", False)
    except bc.CardError as e:
        check("Abbruch: Karte ungültig statt halb, Sicherung genannt und vollständig",
              fake.card[0xC0] == 0xFF and path + "2" in str(e) and
              open(path + "2", "rb").read() == tpl)
    fake = FakeBox(b"\xff" * 524288)
    img = bc.write_card(make, path + "3", 0xC0, usb=fake)
    check("Leere Karte beschreiben", fake.card == img)

if len(sys.argv) > 1:
    real = open(sys.argv[1], "rb").read()
    again = bi.build(real, bi.card_design(real), real[0xF0:0xFA].decode(), real[0x18E:0x191])
    check("Echte Karte entsteht Byte für Byte neu", again == real)
print(f"\n{sum(ok)}/{len(ok)} bestanden")
sys.exit(0 if all(ok) else 1)
