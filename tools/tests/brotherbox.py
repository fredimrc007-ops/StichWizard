"""Nachgebaute Brother-Kartenbox und Karte für brothercard_test.py und karte_gui.py."""
import random
import struct

from stichwizard import brothercard as bc
from stichwizard import brotherimage as bi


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
