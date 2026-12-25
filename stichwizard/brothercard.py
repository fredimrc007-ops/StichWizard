"""Alte Brother-Kartenbox (PE-Design/PED-Basic, »USB-WRITER«, USB 04f9:2100) lesen und schreiben.

Die Box ist kein Laufwerk, sondern wird direkt über USB angesprochen: unter Linux über usbfs (ohne
Zusatzpakete), unter Windows über libusb (Pakete pyusb und libusb-package). Gelöscht (0x02) und geschrieben (0x09) wird nur in program(); alle anderen Wege
lassen diese Befehle nicht durch. Vor dem Schreiben sichert write_card() die Karte.
Protokoll nach der Beschreibung von github.com/DarkPitoune/BrotherCardWriter (CARD_FORMAT.md).

Aufruf:  python3 brothercard.py sicherung.bin       (nur auslesen)
"""
import errno
import glob
import os
import struct
import sys

VENDOR = "04f9"
PRODUCTS = ("2100", "2101", "2102", "2103")
EP_IN, EP_OUT = 0x82, 0x01
CHUNK = 8192                    # ab ungeraden Adressen liefert die Box falsche Daten
MAX_SIZE = 1024 * 1024          # größte Karte, die gelesen wird

STATUS, VERSION, HASH, IDENT, CHALLENGE, STATE = 0x01, 0x03, 0x05, 0x06, 0x07, 0x0E
READ, INIT = 0x08, 0x0A
ERASE, WRITE = 0x02, 0x09       # nur in program()
WRITE_CHUNK = 12954             # Blockgröße von PE-DESIGN
# Nur diese Befehle gehen über ask() und tell(). 0x02 LÖSCHT die ganze Karte, obwohl er wie eine
# Abfrage aussieht.
SAFE_IN = frozenset((STATUS, VERSION, HASH, IDENT, CHALLENGE, STATE))
SAFE_OUT = frozenset((READ, INIT))


class CardError(Exception):
    pass


class AccessError(CardError):
    """Die Box ist da, aber dieser Computer gibt sie noch nicht frei (einmalige Einrichtung)."""


def find_device(sys_root="/sys", dev_root="/dev"):
    """Kartenbox: Gerätedatei (Linux, /dev/bus/usb/BBB/DDD) bzw. Beschreibung, sonst None."""
    if not sys.platform.startswith("linux"):
        try:
            dev = LibUsb.find()
        except (ImportError, OSError, ValueError):
            return None
        return f"USB {dev.bus}/{dev.address}" if dev else None

    def attr(d, name):
        try:
            with open(os.path.join(d, name), encoding="ascii") as f:
                return f.read().strip()
        except OSError:
            return ""
    for d in sorted(glob.glob(os.path.join(sys_root, "bus", "usb", "devices", "*"))):
        if attr(d, "idVendor") == VENDOR and attr(d, "idProduct") in PRODUCTS:
            return os.path.join(dev_root, "bus", "usb", f"{int(attr(d, 'busnum')):03d}",
                                f"{int(attr(d, 'devnum')):03d}")
    return None


class UsbFs:
    """Kleinster nötiger USB-Zugriff über die Linux-Schnittstelle usbfs."""

    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR)
        try:
            self._ioctl(self._code(2, 15, 4), struct.pack("I", 0))      # CLAIMINTERFACE
        except OSError:
            os.close(self.fd)
            raise

    @staticmethod
    def _code(direction, nr, size):
        return direction << 30 | size << 16 | ord("U") << 8 | nr

    def _ioctl(self, code, arg):
        import fcntl
        # veränderlicher Puffer: nur dann kommt die Zahl der übertragenen Bytes zurück
        try:
            return fcntl.ioctl(self.fd, code, bytearray(arg), True)
        except OSError as e:
            step = {0: f"Befehl 0x{arg[1]:02x}", 2: "Daten holen"}.get(code & 0xFF, "USB-Zugriff")
            raise OSError(e.errno, f"{step}: {e.strerror}") from None

    def control(self, kind, request, value, index, data, timeout):
        import ctypes
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        arg = struct.pack("@BBHHHIP", kind, request, value, index, len(data), timeout,
                          ctypes.addressof(buf))
        n = self._ioctl(self._code(3, 0, len(arg)), arg)    # erst holen, dann den Puffer lesen
        return buf.raw[:n]

    def bulk_in(self, length, timeout):
        """Gelesene Bytes; leer, wenn die Box nichts (mehr) schickt."""
        import ctypes
        buf = ctypes.create_string_buffer(length)
        arg = struct.pack("@IIIP", EP_IN, length, timeout, ctypes.addressof(buf))
        try:
            n = self._ioctl(self._code(3, 2, len(arg)), arg)
        except OSError as e:
            if e.errno == errno.ETIMEDOUT:
                return b""
            raise
        return buf.raw[:n]

    def bulk_out(self, data, timeout):
        import ctypes
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        arg = struct.pack("@IIIP", EP_OUT, len(data), timeout, ctypes.addressof(buf))
        return self._ioctl(self._code(3, 2, len(arg)), arg)

    def clear_in(self):
        self._ioctl(self._code(2, 21, 4), struct.pack("I", EP_IN))      # CLEAR_HALT

    def clear_out(self):
        self._ioctl(self._code(2, 21, 4), struct.pack("I", EP_OUT))

    def close(self):
        try:
            self._ioctl(self._code(2, 16, 4), struct.pack("I", 0))      # RELEASEINTERFACE
        except OSError:
            pass
        os.close(self.fd)


class LibUsb:
    """Derselbe Zugriff über libusb, für Windows."""

    @staticmethod
    def find():
        import libusb_package
        import usb.core
        return usb.core.find(
            backend=libusb_package.get_libusb1_backend(),
            custom_match=lambda d: d.idVendor == int(VENDOR, 16) and
            f"{d.idProduct:04x}" in PRODUCTS)

    def __init__(self):
        import usb.core
        import usb.util
        self.dev = self.find()
        if self.dev is None:
            raise CardError("Keine Brother-Kartenbox gefunden.")
        try:
            usb.util.claim_interface(self.dev, 0)
        except NotImplementedError:             # Windows: noch kein passender Treiber
            raise AccessError("Für die Kartenbox fehlt der USB-Treiber.") from None
        except usb.core.USBError as e:
            # Windows meldet ohne WinUSB-Treiber je nach Zustand auch »nicht gefunden«
            if e.errno in (errno.EACCES, errno.ENOENT):
                raise AccessError("Kein Zugriff auf die Kartenbox.") from None
            if e.errno == errno.EBUSY:
                raise CardError("Ein anderes Programm benutzt gerade die Kartenbox.") from None
            raise

    def control(self, kind, request, value, index, data, timeout):
        if kind & 0x80:
            return bytes(self.dev.ctrl_transfer(kind, request, value, index, len(data), timeout))
        n = self.dev.ctrl_transfer(kind, request, value, index, bytes(data), timeout)
        return bytes(data)[:n]

    def bulk_in(self, length, timeout):
        import usb.core
        try:
            return bytes(self.dev.read(EP_IN, length, timeout))
        except usb.core.USBTimeoutError:
            return b""

    def bulk_out(self, data, timeout):
        return self.dev.write(EP_OUT, bytes(data), timeout)

    def clear_in(self):
        self.dev.clear_halt(EP_IN)

    def clear_out(self):
        self.dev.clear_halt(EP_OUT)

    def close(self):
        import usb.util
        usb.util.dispose_resources(self.dev)


# Freigabe: Jede Box hat 4 eigene Schlüsselbytes. Auf IDENT (wValue, wIndex) addiert die Box sie,
# bei wValue = wIndex = 0 antwortet sie also mit den Schlüsselbytes selbst. Auf eine falsche
# Antwort bei CHALLENGE hin schaltet sie ab, bis sie neu angesteckt wird.
def ident_reply(key, value, index):
    """Was die Box auf IDENT antworten muss."""
    return bytes((a + k) & 0xFF for a, k in
                 zip((value >> 8, index >> 8, index & 0xFF, value & 0xFF), key))


def challenge(h, key):
    """Antwort (wValue, wIndex) auf die 4 Zufallsbytes der Box."""
    return (((h[3] + key[1]) & 0xFF) << 8 | (h[1] + key[0]) & 0xFF,
            ((h[0] + key[3]) & 0xFF) << 8 | (h[2] + key[2]) & 0xFF)


class CardBox:
    def __init__(self, usb):
        self.usb = usb
        self.key = b""

    def ask(self, request, length, value=0, index=0):
        if request not in SAFE_IN:
            raise CardError(f"Befehl 0x{request:02x} ist gesperrt (nur Lesen erlaubt).")
        return self.usb.control(0xC0, request, value, index, bytes(length), 5000)

    def tell(self, request, a, b):
        if request not in SAFE_OUT:
            raise CardError(f"Befehl 0x{request:02x} ist gesperrt (nur Lesen erlaubt).")
        self.usb.control(0x40, request, 0, 0, struct.pack("<II", a, b), 5000)

    def open_card(self):
        """Box bereit machen; Fehler, wenn keine Karte steckt. Liefert die Versionsbytes."""
        status = self.ask(STATUS, 1)
        if status != b"\x01":
            raise CardError(f"Die Kartenbox ist nicht bereit (Status {status.hex() or 'leer'}).")
        version = self.ask(VERSION, 2)
        if not version or version[0] == 0xFF:
            raise CardError("In der Kartenbox steckt keine Karte.")
        self.usb.clear_in()
        self.tell(INIT, 0, 0x80)
        try:                                # Kennung: 4 Pakete, manche Boxen schicken weniger
            for _ in range(4):              # und lehnen das nächste ab (EPIPE)
                if not self.usb.bulk_in(64, 600):
                    break
        except OSError as e:
            if e.errno != errno.EPIPE:
                raise
        return version

    def fetch_key(self):
        """Schlüsselbytes der Box holen und mit einer zweiten Abfrage prüfen."""
        key = self.ask(IDENT, 4)
        test = (0x1234, 0xABCD)
        if len(key) != 4 or self.ask(IDENT, 4, *test) != ident_reply(key, *test):
            raise CardError("Diese Kartenbox verwendet eine unbekannte Freigabe.")
        return key

    def read(self, offset, length):
        if not self.key:
            self.key = self.fetch_key()
        self.ask(STATE, 1)
        self.ask(VERSION, 2)
        self._unlock()
        self.usb.clear_in()
        self.tell(READ, offset, length)
        out, empty = b"", 0
        while len(out) < length:
            part = self.usb.bulk_in(min(64, length - len(out)), 5000)
            empty = 0 if part else empty + 1
            if empty == 2:
                raise CardError(f"Lesen bei 0x{offset:05x} abgebrochen "
                                f"({len(out)} von {length} Bytes).")
            out += part
        return out

    def _unlock(self):
        """Den nächsten Lese- oder Schreibbefehl freigeben."""
        h = self.ask(HASH, 4)
        if len(h) != 4:
            raise CardError("Die Kartenbox antwortet unvollständig.")
        self.ask(CHALLENGE, 1, *challenge(h, self.key))

    def _write(self, offset, data):
        if self.ask(STATUS, 1) != b"\x01":
            raise CardError("Die Kartenbox ist nicht bereit.")
        self.ask(STATE, 1)
        self._unlock()
        self.usb.clear_out()
        self.usb.control(0x40, WRITE, 0, 0, struct.pack("<II", offset, len(data)), 5000)
        for i in range(0, len(data), 16):
            part = data[i:i + 16]
            if self.usb.bulk_out(part, 5000) != len(part):
                raise CardError(f"Schreiben bei 0x{offset + i:05x} abgebrochen.")

    def program(self, image, activate, progress=None):
        """GANZE KARTE LÖSCHEN und image schreiben. Das Byte bei activate (erster Buchstabe von
        »brother_sewing«) kommt zuletzt: Bricht das Schreiben ab, erkennt die Maschine die Karte
        nicht, statt ein halbes Muster zu sticken. Braucht vorher open_card() und read()."""
        if not self.key:
            raise CardError("Die Karte wurde vor dem Schreiben nicht gelesen.")
        done = self.usb.control(0xC0, ERASE, 0, 0, bytes(1), 60000)
        if done != b"\xff":
            raise CardError(f"Löschen fehlgeschlagen (Antwort {done.hex() or 'leer'}).")
        body = bytearray(image)
        body[activate] = 0xFF
        used = len(bytes(body).rstrip(b"\xff"))
        for offset in range(0, used, WRITE_CHUNK):
            part = bytes(body[offset:min(offset + WRITE_CHUNK, used)])
            if part.count(0xFF) != len(part):       # leere Blöcke sind nach dem Löschen schon 0xFF
                self._write(offset, part)
            if progress:
                progress(min(offset + WRITE_CHUNK, used) / used)
        self._write(activate, image[activate:activate + 1])

    def read_all(self, progress=None):
        """Ganze Karte. Hinter dem Kartenende wiederholt sich der Inhalt oder die Box bricht ab."""
        data = b""
        while len(data) < MAX_SIZE:
            try:
                data += self.read(len(data), CHUNK)
            except (CardError, OSError):
                if len(data) < 128 * 1024:
                    raise
                break
            if progress:
                progress(len(data))
        return data[:card_size(data)]


def card_size(data):
    """Größe der Karte: kleinste Zweierpotenz ab 128 KB, nach der sich alles wiederholt."""
    size = 128 * 1024
    while size < len(data):
        if all(data[i:i + size] == data[:len(data[i:i + size])]
               for i in range(size, len(data), size)):
            return size
        size *= 2
    return len(data)


def connect():
    """Verbindung zur Kartenbox. Der Aufrufer schließt sie mit close()."""
    if not sys.platform.startswith("linux"):
        return LibUsb()
    dev = find_device()
    if not dev:
        raise CardError("Keine Brother-Kartenbox gefunden.")
    try:
        return UsbFs(dev)
    except PermissionError:
        raise AccessError(f"Kein Zugriff auf {dev} – die Freigabe (udev-Regel) fehlt.") from None


def read_twice(box, progress=None):
    """Karte zweimal lesen und vergleichen."""
    box.open_card()
    first = box.read_all(progress)
    if box.read_all(progress) != first:
        raise CardError("Zweimal gelesen, zwei Ergebnisse – Karte neu einstecken.")
    return first


def save_new(path, data):
    """Als neue Datei sicher auf die Platte schreiben, nie etwas überschreiben."""
    with open(path, "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def backup(path, progress=None):
    """Karte zweimal lesen, vergleichen und als neue Datei sichern. Liefert die Daten."""
    if os.path.exists(path):
        raise CardError(f"{path} gibt es schon.")
    usb = connect()
    try:
        data = read_twice(CardBox(usb), progress)
    finally:
        usb.close()
    save_new(path, data)
    return data


def write_card(make_image, backup_path, activate, progress=None, usb=None):
    """Karte sichern, löschen, neu beschreiben und zurücklesen. make_image(alte_daten) liefert das
    neue Abbild; wirft es einen Fehler, bleibt die Karte unberührt. progress(text, anteil)."""
    def step(text, a, b):
        return (lambda f: progress(text, a + (b - a) * f)) if progress else None

    usb = usb or connect()
    try:
        box = CardBox(usb)
        reading = step("Karte wird gesichert …", 0, 0.4)
        old = read_twice(box, reading and (lambda n: reading(min(1, n / MAX_SIZE))))
        image = make_image(old)
        blank = old.count(0xFF) == len(old)         # leere Karte: Größe nicht erkennbar
        if len(image) != len(old) and not blank:
            raise CardError("Das neue Abbild passt nicht zur Kartengröße.")
        save_new(backup_path, old)
        if progress:
            progress("Karte wird gelöscht …", 0.4)
        try:
            box.program(image, activate, step("Karte wird beschrieben …", 0.42, 0.75))
            box.open_card()
            checking = step("Karte wird geprüft …", 0.75, 1)
            new = box.read_all(checking and (lambda n: checking(min(1, n / MAX_SIZE))))
        except (CardError, OSError) as e:
            raise CardError(f"Schreiben abgebrochen: {e}\nDie Karte ist jetzt leer oder "
                            f"unvollständig. Der alte Inhalt ist gesichert:\n{backup_path}") from e
        if new != image[:len(new)] or image[len(new):].strip(b"\xff"):
            bad = next((i for i, (a, b) in enumerate(zip(new, image)) if a != b), len(new))
            raise CardError(f"Die Prüfung ist fehlgeschlagen (ab 0x{bad:05x}). Bitte so nicht "
                            f"sticken. Der alte Inhalt ist gesichert:\n{backup_path}")
    finally:
        usb.close()
    return image


if __name__ == "__main__":
    import hashlib
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        card = backup(sys.argv[1])
    except (CardError, OSError) as err:
        sys.exit(f"Fehler: {err}")
    print(f"Gesichert: {sys.argv[1]}  {len(card)} Bytes  "
          f"{len(card) - card.count(0xFF)} belegt  sha256 {hashlib.sha256(card).hexdigest()}")
