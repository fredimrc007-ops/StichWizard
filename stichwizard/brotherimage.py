"""Kartenabbild für die alten Brother-Stickkarten (PE-DESIGN LE, z. B. Innov-is 1500D).

Erzeugt aus einer PES- oder PEC-Datei den Inhalt einer ganzen Karte mit genau einem Muster. Alles,
was nicht vom Muster abhängt, kommt aus einer Vorlage: der Sicherung einer Karte, die mit PE-DESIGN
beschrieben wurde. Aufbau (Zeiger sind 3 Bytes: niedrig, mittel, 0x40 + Seite zu 64 KB):

  0x0000  Kopf: Copyright, »brother_sewing«, Programm, Datum, Zeiger
  0x1000  kleine Tabelle, u. a. Zahl der Farben - 1
  0x4000  Tabellen der Maschine, dazu je Farbe ein Byte und die Farbliste (PEC-Farbnummern)
          Zeiger auf Vorschaubilder und Stiche, Vorschaubilder (gesamt, dann je Farbe; 48 × 38)
          Stichblock wie in PEC: Größe, Startpunkt ab links oben, Stiche, 0xFF
          Farbschilder (48 × 24), Farben als RGB, Garnnummern
"""
import struct
import time

BASE = 0x4000
THUMB = 228                     # 48 × 38 Punkte, 6 Bytes je Zeile
LABEL = 144                     # 48 × 24 Punkte
MAGIC = (0xC0, b"brother_sewing")
END_MARK = bytes((0x80, 0, 1, 2, 3, 4, 5, 6, 0xFE))
MAX_COLORS = 100

_DIGITS = {                     # 5 × 9 Punkte, je Zeile ein Byte, linker Punkt = niedrigstes Bit
    "0": "0e1111111111 11110e", "1": "080e08080808 080808", "2": "0e1110080402 01011f",
    "3": "0e1110100c10 11110e", "4": "080c0a09091f 080808", "5": "1f01010f1010 10110e",
    "6": "0e1101010f11 11110e", "7": "1f1110080808 040404", "8": "0e1111110e11 11110e",
    "9": "0e111111111e 10110e"}


class ImageError(Exception):
    pass


def ptr(d, o):
    """Adresse, auf die der Zeiger bei o zeigt."""
    return d[o] | d[o + 1] << 8 | (d[o + 2] - 0x40) << 16


def pack(a):
    return bytes((a & 0xFF, a >> 8 & 0xFF, 0x40 + (a >> 16)))


# ----------------------------------------------------------------- Muster lesen
def walk(d, i=0):
    """Stichstrom ablaufen: liefert (art, x, y, position danach).
    art: stich, sprung, schnitt (Faden schneiden, dann springen), farbe, ende."""
    x = y = 0
    while True:
        if i + 1 >= len(d) and (i >= len(d) or d[i] != 0xFF):
            raise ImageError("Das Muster hat kein Ende.")
        if d[i] == 0xFF:
            yield "ende", x, y, i + 1
            return
        if d[i] == 0xFE and d[i + 1] == 0xB0:
            i += 3
            yield "farbe", x, y, i
            continue
        v, flags = [], 0
        for _ in range(2):
            if i + 1 >= len(d):
                raise ImageError("Das Muster hat kein Ende.")
            if d[i] & 0x80:
                flags |= d[i] & 0x30
                n = (d[i] & 0x0F) << 8 | d[i + 1]
                v.append(n - 4096 if n > 2047 else n)
                i += 2
            else:
                v.append(d[i] - 128 if d[i] > 63 else d[i])
                i += 1
        x, y = x + v[0], y + v[1]
        yield "sprung" if flags & 0x10 else "schnitt" if flags else "stich", x, y, i


class Design:
    """Ein Muster in den Teilen, die auf die Karte kommen."""

    def __init__(self, width, height, stitches, indexes, rgb, codes, thumbs):
        self.width, self.height = width, height     # 0,1 mm
        self.stitches = stitches                    # Startpunkt (2 lange Werte), Stiche, 0xFF
        self.indexes, self.rgb, self.codes = indexes, rgb, codes
        self.thumbs = thumbs                        # gesamt, dann je Farbe


def rebase(stream):
    """Stichstrom so umschreiben, dass der Startpunkt ab der linken oberen Ecke zählt.
    Liefert (strom, breite, höhe, farben)."""
    steps = list(walk(stream))
    points = [(x, y) for art, x, y, _ in steps if art == "stich"]
    if not points:
        raise ImageError("Das Muster enthält keine Stiche.")
    left, top = min(p[0] for p in points), min(p[1] for p in points)
    width, height = max(p[0] for p in points) - left, max(p[1] for p in points) - top
    cut = 0                                         # Sprünge vor dem ersten Stich = Startpunkt
    x = y = 0
    for art, sx, sy, after in steps:
        if art not in ("sprung", "schnitt"):
            break
        x, y, cut = sx, sy, after
    x, y = x - left, y - top
    start = b""                                     # ein Sprung reicht höchstens 204,7 mm
    while True:
        dx, dy = min(x, 2047), min(y, 2047)
        start += struct.pack(">HH", 0x9000 | dx & 0x0FFF, 0x9000 | dy & 0x0FFF)
        x, y = x - dx, y - dy
        if not (x or y):
            break
    end = steps[-1][3]
    colors = 1 + sum(1 for s in steps if s[0] == "farbe")
    return start + bytes(stream[cut:end]), width, height, colors


def read_design(data, threads=None):
    """PES- oder PEC-Datei (Bytes) zerlegen. threads: [(rgb, nummer)] je Farbe; fehlt etwas,
    gilt die Brother-Farbe aus der PEC-Farbliste."""
    if data[:4] == b"#PES":
        pec = struct.unpack_from("<I", data, 8)[0]
    elif data[:4] == b"#PEC":
        pec = 8
    else:
        raise ImageError("Das ist keine PES- oder PEC-Datei.")
    if len(data) < pec + 0x210:
        raise ImageError("Die Stickdatei ist unvollständig.")
    count = data[pec + 48] + 1
    indexes = bytes(data[pec + 49:pec + 49 + count])
    length = int.from_bytes(data[pec + 0x202:pec + 0x205], "little")
    stream, width, height, colors = rebase(data[pec + 0x210:pec + 0x200 + length])
    if colors != count:
        raise ImageError(f"Die Stickdatei nennt {count} Farben, enthält aber {colors}.")
    if count > MAX_COLORS:
        raise ImageError(f"Zu viele Farben ({count}).")
    at = pec + 0x200 + length
    thumbs = [bytes(data[at + i * THUMB:at + (i + 1) * THUMB]) for i in range(count + 1)]
    if len(thumbs[-1]) != THUMB:
        raise ImageError("In der Stickdatei fehlen die Vorschaubilder.")
    from pyembroidery.EmbThreadPec import get_thread_set
    palette = get_thread_set()
    rgb, codes = [], []
    for i, index in enumerate(indexes):
        base = palette[index] if index < len(palette) and palette[index] else palette[20]
        color, code = threads[i] if threads and i < len(threads) else (None, None)
        rgb.append(base.color & 0xFFFFFF if color is None else color)
        number = str(base.catalog_number or "") if code is None else str(code)
        codes.append(int(number) if number.isdigit() and int(number) < 1000 else 0)
    return Design(width, height, stream, indexes, rgb, codes, thumbs)


# ---------------------------------------------------------------- Karte lesen
def check_template(card):
    """Fehler, wenn die Karte nicht im Aufbau von PE-DESIGN LE mit einem Muster vorliegt."""
    try:
        ok = (len(card) in (131072, 262144, 524288, 1048576)
              and card[MAGIC[0]:MAGIC[0] + len(MAGIC[1])] == MAGIC[1]
              and card[ptr(card, 0x157)] == 1
              and card[ptr(card, 0xA1):ptr(card, 0xA1) + len(END_MARK)] == END_MARK
              and ptr(card, 0x1000) == ptr(card, 0xA1) + len(END_MARK) + 3 * (_count(card) + 1)
              and card[ptr(card, ptr(card, 0x1000)):][3:5] == b"\x00\xf0")
    except IndexError:
        ok = False
    if not ok:
        raise ImageError("Diese Karte hat einen anderen Aufbau als eine von PE-DESIGN LE.")


def _count(card):
    return card[ptr(card, 0x1045)] + 1


def card_design(card):
    """Das Muster auf einer Karte (für Prüfung und Anzeige)."""
    n = _count(card)
    colors = ptr(card, ptr(card, 0x165) + 6)
    table = ptr(card, 0xA1) + len(END_MARK)
    thumbs = [card[ptr(card, table + 3 * i):][:THUMB] for i in range(n + 1)]
    block = ptr(card, ptr(card, 0x1000)) + 3
    width, height = struct.unpack_from("<HH", card, block + 2)
    end = list(walk(card, block + 10))[-1][3]
    tail = ptr(card, 0x192)
    rgb_at, codes_at = ptr(card, tail + 9), ptr(card, ptr(card, 0x196))
    rgb = [int.from_bytes(card[rgb_at + 3 * i:rgb_at + 3 * i + 3], "big") for i in range(n)]
    codes = [int.from_bytes(card[codes_at + 3 * i + 1:codes_at + 3 * i + 3], "little")
             for i in range(n)]
    return Design(width, height, card[block + 10:end], card[colors:colors + n], rgb, codes, thumbs)


def magic_at(card):
    """Stelle von »brother_sewing« (0xC0 oder 0x100, je nach Programm), -1 ohne Kennung."""
    word = MAGIC[1]
    return next((a for a in (MAGIC[0], 0x100) if card[a:a + len(word)] == word), -1)


def card_designs(card):
    """Alle Muster einer Karte, die mit PE-DESIGN, PED-Basic oder StichWizard beschrieben wurde
    (auch mehrere). Fertig gekaufte Musterkarten sind anders aufgebaut."""
    try:
        check_template(card)
        return [card_design(card)]
    except (ImageError, IndexError, struct.error):
        pass
    error = ImageError("Der Aufbau dieser Karte ist nicht bekannt, die Muster darauf lassen sich "
                       "nicht anzeigen.")
    if magic_at(card) < 0:
        raise error
    from pyembroidery.EmbThreadPec import get_thread_set
    palette = get_thread_set()
    out = []
    try:
        n, marks = card[ptr(card, 0x157)], ptr(card, 0xA1)
        counts = [c + 1 for c in card[ptr(card, 0x1045):][:n]]
        table, at = ptr(card, 0x1000), marks - sum(counts)      # Farblisten liegen vor der Endmarke
        if not 1 <= n <= 200 or len(counts) != n or card[marks:marks + 9] != END_MARK:
            raise error
        for i, count in enumerate(counts):
            block = ptr(card, table + 3 * i) + 3
            if card[block:block + 2] != b"\x00\xf0":
                raise error
            width, height = struct.unpack_from("<HH", card, block + 2)
            steps = list(walk(card, block + 10))
            if 1 + sum(1 for s in steps if s[0] == "farbe") != count:
                raise error
            indexes = card[at:at + count]
            at += count
            threads = [palette[k % len(palette)] or palette[20] for k in indexes]
            out.append(Design(width, height, card[block + 10:steps[-1][3]], indexes,
                              [t.color & 0xFFFFFF for t in threads], [0] * count, []))
    except (IndexError, struct.error):
        raise error from None
    return out


def blocks(design):
    """Muster als [(rgb, [(art, x, y)])] je Farbe, in 0,1 mm um die Mitte."""
    out = [(design.rgb[0], [])]
    for art, x, y, _ in walk(design.stitches):
        if art == "farbe":
            out.append((design.rgb[len(out)], []))
        elif art != "ende":
            out[-1][1].append((art, x - design.width / 2, y - design.height / 2))
    return out


# -------------------------------------------------------------- Karte erzeugen
def resize_tables(card, indexes):
    """Tabellen ab 0x4000 (bis zur Endmarke) für eine andere Farbliste umbauen: die beiden Listen
    mit einem Byte je Farbe anpassen und alle Zeiger dahinter verschieben."""
    old, new = _count(card), len(indexes)
    end = ptr(card, 0xA1) + len(END_MARK)
    first = ptr(card, BASE) + 12                    # sechs Zeiger, ab hier hängt alles an den Farben
    zeros, colors = ptr(card, first + 3), ptr(card, ptr(card, 0x165) + 6)

    def moved(a):
        return a + (new - old) * ((a >= zeros + old) + (a >= colors + old))

    out, i = bytearray(card[BASE:first - 12]), first - 12
    while i < end:
        if i == zeros:
            out += bytes(new)
            i += old
        elif i == colors:
            out += indexes
            i += old
        elif card[i + 2] == 0x40 and first <= ptr(card, i) < end + 3 * old + 6:
            out += pack(moved(ptr(card, i)))
            i += 3
        else:
            out.append(card[i])
            i += 1
    for o in range(0, 0x1B, 3):                     # Zeiger am Anfang, die in die Tabellen zeigen
        if out[o + 2] == 0x40 and first <= ptr(out, o) < end:
            out[o:o + 3] = pack(moved(ptr(out, o)))
    # Einfarbige Muster haben den ersten der beiden Zeiger auf die Farbliste einen Platz früher
    at = moved(ptr(card, 0x165)) - BASE
    a, b, c = (bytes(out[at + k:at + k + 3]) for k in (0, 3, 6))
    link = b if a == b"\xff\xff\xff" else a
    out[at:at + 9] = link + b"\xff\xff\xff" + c if new == 1 else b"\xff\xff\xff" + link + c
    return bytes(out), moved


def label(code, template):
    """Farbschild: Garnnummer groß, darunter die Garnsorte aus der Vorlage."""
    rows = [0] * 12
    for k, digit in enumerate(f"{code:03d}"):
        for y, bits in enumerate(bytes.fromhex(_DIGITS[digit])):
            rows[2 + y] |= bits << (1 + 7 * k)
    return b"".join(r.to_bytes(6, "little") for r in rows) + template[72:LABEL]


def build(template, design, date=None, seal=b"\xff\xff\xff", size=None):
    """Ganzes Kartenabbild mit einem Muster. size: Kartengröße, sonst wie die Vorlage. seal: drei Bytes bei 0x18E, deren Bedeutung unbekannt
    ist; PED-Basic lässt sie leer (0xFF)."""
    check_template(template)
    n = len(design.indexes)
    size = size or len(template)
    out = bytearray(b"\xff" * size)
    out[:0x1000] = template[:0x1000]
    out[0x1000:BASE] = template[0x1000:BASE]
    tables, moved = resize_tables(template, design.indexes)
    for o in (0xA1, 0x157, 0x165, 0x187, 0x18B):
        out[o:o + 3] = pack(moved(ptr(template, o)))
    out[ptr(template, 0x1045)] = n - 1
    out[ptr(template, 0x1048)] = 6 if n > 1 else 4

    body = bytearray(tables)
    pictures = BASE + len(body) + 3 * (n + 2)
    block = pictures + THUMB * (n + 1)
    out[0x1000:0x1003] = pack(BASE + len(body) + 3 * (n + 1))
    for i in range(n + 1):
        body += pack(pictures + THUMB * i)
    body += pack(block) + b"".join(design.thumbs)
    body += b"\x00\x00\x00\x00\xf0" + struct.pack("<HHHH", design.width, design.height, 0x1E0, 0x1B0)
    body += design.stitches

    old_tail = ptr(template, 0x192)
    sample = template[ptr(template, old_tail + 3):][:LABEL]
    tail = BASE + len(body)
    labels = tail + 18 + 3
    colors = labels + LABEL * n
    codes = colors + 3 + 3 * n
    body += pack(tail + 18) + pack(labels) + pack(colors) + pack(colors + 3)
    body += template[old_tail + 12:old_tail + 18] + pack(labels)
    body += b"".join(label(c, sample) for c in design.codes)
    body += pack(colors + 3) + b"".join(c.to_bytes(3, "big") for c in design.rgb)
    body += pack(codes + 3) + b"".join(b"\x0d" + struct.pack("<H", c) for c in design.codes)
    if BASE + len(body) > size:
        raise ImageError(f"Das Muster ist zu groß für die Karte ({size // 1024} KB).")
    out[BASE:BASE + len(body)] = body
    out[0x18E:0x191] = seal
    out[0x192:0x195], out[0x196:0x199] = pack(tail), pack(codes)
    out[0xF0:0xFA] = (date or time.strftime("%Y/%m/%d")).encode("ascii")
    return bytes(out)
