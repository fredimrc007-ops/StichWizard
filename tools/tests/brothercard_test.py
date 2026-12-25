"""Brother-Kartenbox lesen und schreiben: nachgebaute Box, ohne Gerät und ohne Fenster.

Mit dem Pfad einer echten Kartensicherung als Argument wird zusätzlich geprüft, dass das Abbild
dieser Karte Byte für Byte neu entsteht."""
import array
import os
import random
import struct
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import pyembroidery as pe
from brotherbox import FakeBox, template
from stichwizard import brothercard as bc
from stichwizard import brotherimage as bi

ok = []


def check(name, cond):
    ok.append(bool(cond))
    print("✓" if cond else "✗", name)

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


# ---- Windows: Zugriff über libusb, mit nachgebautem pyusb-Gerät
class FakeDev:
    idVendor, idProduct, bus, address = 0x04F9, 0x2100, 1, 7

    def __init__(self, box):
        self.box = box

    def ctrl_transfer(self, kind, req, value, index, data, timeout):
        if kind & 0x80:
            return array.array("B", self.box.control(kind, req, value, index, bytes(data), timeout))
        return len(self.box.control(kind, req, value, index, data, timeout))

    def read(self, ep, n, timeout):
        assert ep == bc.EP_IN
        part = self.box.bulk_in(n, timeout)
        if not part:
            raise usb.core.USBTimeoutError("Zeit abgelaufen", errno=110)
        return array.array("B", part)

    def write(self, ep, data, timeout):
        assert ep == bc.EP_OUT
        return self.box.bulk_out(data, timeout)

    def clear_halt(self, ep):
        pass


try:
    import usb.core
    import usb.util
except ImportError:
    print("(pyusb fehlt – Windows-Zugriff übersprungen)")
else:
    from unittest import mock
    tpl0 = template()
    box = FakeBox(tpl0)
    claim = mock.patch.object(usb.util, "claim_interface")
    with claim as claimed, mock.patch.object(bc.LibUsb, "find", staticmethod(lambda: FakeDev(box))), \
            mock.patch.object(usb.util, "dispose_resources"), \
            mock.patch.object(bc.sys, "platform", "win32"):
        check("Windows: Box gefunden", bc.find_device() == "USB 1/7")
        new = bytearray(tpl0)
        new[0x5000] ^= 0xFF
        with tempfile.TemporaryDirectory() as tmp:
            bc.write_card(lambda old: bytes(new), os.path.join(tmp, "w.bin"), 0xC0)
            check("Windows: Karte gelesen, gesichert, beschrieben und geprüft",
                  box.card == new and open(os.path.join(tmp, "w.bin"), "rb").read() == tpl0)
        for what, err, want in (
                ("ohne Treiber", NotImplementedError(), bc.AccessError),
                ("ohne Rechte", usb.core.USBError("x", errno=13), bc.AccessError),
                ("belegt", usb.core.USBError("x", errno=16), bc.CardError)):
            claimed.side_effect = err
            try:
                bc.connect()
                check(f"Windows {what}: Meldung", False)
            except bc.CardError as e:
                check(f"Windows {what}: Meldung", type(e) is want)


# ---- Kartenabbild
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

# ---- Karte lesen: Muster mit Farben, auch mehrere (Aufbau von PED-Basic)
def several(designs):
    """Kleinste Karte mit mehreren Mustern: nur die Zeiger, die zum Lesen nötig sind."""
    d = bytearray(b"\xff" * 131072)
    d[0x100:0x10E] = b"brother_sewing"
    lists = b"".join(bytes(x.indexes) for x in designs)
    d[0x4000] = len(designs)
    d[0x4010:0x4010 + len(lists)] = lists
    marks = 0x4010 + len(lists)
    d[marks:marks + 9] = bi.END_MARK
    d[0x1100:0x1100 + len(designs)] = bytes(len(x.indexes) - 1 for x in designs)
    for o, a in ((0x157, 0x4000), (0xA1, marks), (0x1045, 0x1100), (0x1000, 0x5000)):
        d[o:o + 3] = bi.pack(a)
    at = 0x5000 + 3 * len(designs)
    for i, x in enumerate(designs):
        d[0x5000 + 3 * i:0x5003 + 3 * i] = bi.pack(at)
        block = (b"\0\0\0\0\xf0" + struct.pack("<HHHH", x.width, x.height, 0x1E0, 0x1B0) +
                 x.stitches)
        d[at:at + len(block)] = block
        at += len(block)
    return bytes(d)


three = [bi.read_design(pes(n)) for n in (2, 1, 5)]
found = bi.card_designs(several(three))
check("Karte mit drei Mustern: Stiche und Farblisten richtig zugeordnet",
      [(x.width, x.height, x.stitches, bytes(x.indexes)) for x in found] ==
      [(x.width, x.height, x.stitches, bytes(x.indexes)) for x in three])
one = bi.build(tpl, three[2], "2026/01/02")
check("Karte mit einem Muster: genaue Farben", bi.card_designs(one)[0].rgb == three[2].rgb)
parts = bi.blocks(three[2])
pts = [(x, y) for _, steps in parts for art, x, y in steps if art == "stich"]
check("Muster mittig, je Farbe ein Teil", len(parts) == 5 and
      abs(min(p[0] for p in pts) + max(p[0] for p in pts)) < 1e-6 and
      abs(min(p[1] for p in pts) + max(p[1] for p in pts)) < 1e-6)
broken = bytearray(several(three))
broken[0x5000:0x5003] = b"\x00\x00\x7f"                 # Zeiger hinter das Kartenende
for name, bad in (("Unbekannte Karte", rnd.randbytes(131072)), ("Kaputte Karte", bytes(broken)),
                  ("Zu kurze Datei", b"brother")):
    try:
        bi.card_designs(bad)
        check(f"{name}: Meldung statt falscher Muster", False)
    except bi.ImageError:
        check(f"{name}: Meldung statt falscher Muster", True)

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
