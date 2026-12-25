"""Stickdateien beim Vergrößern/Verkleinern neu verteilen (Dichte bleibt erhalten).

Eine Stickdatei (PES, DST …) enthält nur Einstichpunkte. Wird sie einfach gestreckt, liegen die
Satin- und Füllreihen beim Vergrößern weiter auseinander (Stoff scheint durch) und die Stiche
werden zu lang; beim Verkleinern wird es zu dicht und hart. Wie die Profi-Programme erkennt
dieses Modul deshalb die Stichzüge wieder:

* Satin- und Füllflächen: hin und her laufende Reihen (Zickzack bzw. Tatami-Reihen). Zwischen
  den vorhandenen Reihen werden neue eingefügt bzw. überzählige weggelassen, sodass der
  Reihenabstand in Millimetern gleich bleibt. Füllreihen bekommen wieder die ursprüngliche
  Stichlänge mit versetzten Einstichen.
* Steppstiche, Verbindungen, Kanten: zu lange Stiche werden geteilt, beim Verkleinern zu kurz
  gewordene in geraden Strecken zusammengefasst.

Anfang und Ende jedes Stichzugs bleiben, wo sie waren – Sprünge, Fadenschnitte und Stopps
bleiben unverändert.
"""
import math

STITCH = 0

SAME_DIR = math.cos(math.radians(20))      # Stiche gehören zur selben Reihe
OPPOSITE = -math.cos(math.radians(35))     # Nachbarreihen laufen entgegengesetzt
MIN_GROUP = 4                              # so viele Reihen machen eine Fläche
MIN_GAP, MAX_GAP = 0.08, 5.0               # mm – Reihenabstand (senkrecht)
SATIN_SPLIT = 9.0                          # mm – längere Satinstiche werden geteilt
TATAMI_OFFSETS = (0.0, 0.25, 0.5, 0.75)    # Versatz der Einstiche je Reihe (wie Tatami »Standard«)


def needs_restitch(sx, sy, tol=0.02):
    return abs(abs(sx) - 1.0) > tol or abs(abs(sy) - 1.0) > tol


def rescale_stitches(pts, sx, sy):
    """Stichliste [(x, y, flag), …] mit (sx, sy) skalieren und dabei neu verteilen."""
    if not needs_restitch(sx, sy):
        return [(x * sx, y * sy, f) for x, y, f in pts]
    out, run = [], []
    for p in pts:
        if p[2] == STITCH:
            run.append((p[0], p[1]))
            continue
        if run:
            out.extend((x, y, STITCH) for x, y in _rescale_run(run, sx, sy))
            run = []
        out.append((p[0] * sx, p[1] * sy, p[2]))
    if run:
        out.extend((x, y, STITCH) for x, y in _rescale_run(run, sx, sy))
    return out


# ----------------------------------------------------------------------------- Hilfen
def _sub(a, b):
    return a[0] - b[0], a[1] - b[1]


def _len(v):
    return math.hypot(v[0], v[1])


def _unit(v):
    n = _len(v)
    return (v[0] / n, v[1] / n) if n > 1e-9 else (0.0, 0.0)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _polylen(pts):
    return sum(_len(_sub(pts[i + 1], pts[i])) for i in range(len(pts) - 1))


def _resample(pts, n):
    """Polylinie gleichmäßig (nach Bogenlänge) auf n Punkte bringen."""
    if len(pts) == n and n == 2:
        return list(pts)
    cum = [0.0]
    for i in range(len(pts) - 1):
        cum.append(cum[-1] + _len(_sub(pts[i + 1], pts[i])))
    total = cum[-1]
    if total < 1e-9:
        return [pts[0]] * n
    out, j = [], 0
    for k in range(n):
        s = total * k / (n - 1)
        while j < len(pts) - 2 and cum[j + 1] < s:
            j += 1
        seg = cum[j + 1] - cum[j]
        a = (s - cum[j]) / seg if seg > 1e-12 else 0.0
        a = min(1.0, max(0.0, a))
        out.append((pts[j][0] + (pts[j + 1][0] - pts[j][0]) * a,
                    pts[j][1] + (pts[j + 1][1] - pts[j][1]) * a))
    return out


def _median(vals):
    v = sorted(vals)
    if not v:
        return 0.0
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


# ----------------------------------------------------------------------------- Reihen finden
def _passes(run):
    """Stichzug in Reihen zerlegen: [(i0, i1)] Punktindizes, jede Reihe läuft in eine Richtung."""
    out, i0, d0 = [], 0, None
    for i in range(len(run) - 1):
        v = _sub(run[i + 1], run[i])
        if _len(v) < 1e-6:
            continue
        u = _unit(v)
        if d0 is None:
            d0 = u
        elif _dot(u, d0) < SAME_DIR:
            out.append((i0, i))
            i0, d0 = i, u
    out.append((i0, len(run) - 1))
    return [p for p in out if p[1] > p[0]]


def _pass_info(run, p):
    a, b = run[p[0]], run[p[1]]
    v = _sub(b, a)
    return {"i0": p[0], "i1": p[1], "len": _len(v), "dir": _unit(v),
            "mid": ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), "a": a, "b": b}


def _neighbours(p, q):
    """Liegt Reihe q als nächste Reihe einer Fläche direkt neben Reihe p?"""
    if p["len"] < 0.3 or q["len"] < 0.3:
        return False
    if _dot(p["dir"], q["dir"]) > OPPOSITE:
        return False
    r = q["len"] / p["len"]
    if not 0.5 < r < 2.0 and abs(q["len"] - p["len"]) > 2.0:
        return False
    n = (-p["dir"][1], p["dir"][0])
    gap = abs(_dot(_sub(q["mid"], p["mid"]), n))
    if not MIN_GAP <= gap <= MAX_GAP:
        return False
    # nächste Reihe beginnt dort, wo die vorige endet (Satin) bzw. einen Reihenabstand daneben
    if _len(_sub(q["a"], p["b"])) > min(max(1.2, 2.0 * gap), 0.5 * min(p["len"], q["len"])):
        return False
    # die Reihen müssen sich in Reihenrichtung überlappen
    t = [_dot(_sub(x, p["a"]), p["dir"]) for x in (q["a"], q["b"])]
    lo, hi = max(0.0, min(t)), min(p["len"], max(t))
    return hi - lo > 0.4 * min(p["len"], q["len"])


def _gap(p, q):
    n = (-p["dir"][1], p["dir"][0])
    return abs(_dot(_sub(q["mid"], p["mid"]), n))


def _even(o, p, q):
    """Gleichmäßiger Reihenabstand? (trennt Füllreihen von Verbindungs- und Unterlagestichen)"""
    a, b = _gap(o, p), _gap(p, q)
    return 0.5 * a - 0.1 <= b <= 2.0 * a + 0.1


def _groups(run):
    """Flächen (Satin/Füllung) im Stichzug: Liste von Reihenlisten."""
    infos = [_pass_info(run, p) for p in _passes(run)]
    groups, k = [], 0
    while k < len(infos):
        cur = [infos[k]]
        j = k + 1
        while j < len(infos):
            last = cur[-1]
            nxt = None
            for skip in range(3):          # bis zu zwei kurze Verbindungsstiche überspringen
                if j + skip >= len(infos):
                    break
                cand = infos[j + skip]
                between = infos[j:j + skip]
                if any(c["len"] > min(2.0, 0.5 * last["len"]) for c in between):
                    break
                if _neighbours(last, cand) and (len(cur) < 2 or _even(cur[-2], last, cand)):
                    nxt = j + skip
                    break
            if nxt is None:
                break
            cur.append(infos[nxt])
            j = nxt + 1
        if len(cur) >= MIN_GROUP:
            groups.append(cur)
            k = j
        else:
            k += 1
    return groups


# ----------------------------------------------------------------------------- neu verteilen
def _rescale_run(run, sx, sy):
    S = lambda p: (p[0] * sx, p[1] * sy)
    groups = _groups(run)
    out = [S(run[0])]
    pos = 0                                       # Index in run, bis zu dem ausgegeben ist
    for g in groups:
        start = g[0]["i0"]
        if start > pos:
            out.extend(_rescale_line(run[pos:start + 1], sx, sy)[1:])
        out.extend(_rescale_area(run, g, sx, sy)[1:])
        pos = g[-1]["i1"]
    if pos < len(run) - 1:
        out.extend(_rescale_line(run[pos:], sx, sy)[1:])
    return out


def _rescale_area(run, g, sx, sy):
    """Hin-und-her-Reihen einer Fläche mit gleichem Reihenabstand (in mm) neu legen."""
    rows = []
    for k, p in enumerate(g):
        pts = run[p["i0"]:p["i1"] + 1]
        rows.append(pts if k % 2 == 0 else pts[::-1])          # alle in dieselbe Richtung
    n = len(rows)
    weights, cum, (w0, w1), m = _intervals(
        [_unit(_sub(rows[k][-1], rows[k][0])) for k in range(n - 1)], sx, sy, n - 1)
    # Stichlänge der Füllreihen (ohne die angeschnittenen Rand-Stiche)
    seglens, counts = [], []
    for p in g:
        pts = run[p["i0"]:p["i1"] + 1]
        counts.append(len(pts) - 1)
        ls = [_len(_sub(pts[i + 1], pts[i])) for i in range(len(pts) - 1)]
        seglens.extend(ls[1:-1] if len(ls) > 2 else ls)
    satin = _median(counts) <= 1
    length = _median(seglens) if seglens else 3.0
    shared = _median([_len(_sub(g[k + 1]["a"], g[k]["b"])) for k in range(len(g) - 1)]) < 0.05
    if satin and shared:                 # Zickzack: jeder Einstich gehört zu zwei Stichen
        return _rescale_satin(g, sx, sy)
    ux = _unit(_sub(rows[0][-1], rows[0][0]))
    U = _unit((ux[0] * sx, ux[1] * sy))           # Reihenrichtung nach dem Skalieren
    out = []
    for j in range(m + 1):
        w = w0 + (w1 - w0) * j / m
        k = 0
        while k < n - 2 and cum[k + 1] < w:
            k += 1
        a = (w - cum[k]) / weights[k] if weights[k] > 1e-12 else 0.0
        a = min(2.0, max(-1.0, a))                 # an den Rändern leicht über die Reihen hinaus
        A, B = rows[k], rows[k + 1]
        cnt = max(len(A), len(B), 2)
        if cnt > 2:
            cnt = min(60, cnt + 1)
        A, B = _resample(A, cnt), _resample(B, cnt)
        row = [((pa[0] + (pb[0] - pa[0]) * a) * sx, (pa[1] + (pb[1] - pa[1]) * a) * sy)
               for pa, pb in zip(A, B)]
        if j % 2:
            row.reverse()
        if satin:
            pts = _split_satin(row[0], row[-1], j)
        else:
            pts = _split_row(row, length, j, U)
        if out and _len(_sub(out[-1], pts[0])) < 1e-6:
            pts = pts[1:]
        out.extend(pts)
    # Anfang/Ende genau wie vorher (Anschluss an Sprünge und Nachbarzüge)
    start = (run[g[0]["i0"]][0] * sx, run[g[0]["i0"]][1] * sy)
    end = (run[g[-1]["i1"]][0] * sx, run[g[-1]["i1"]][1] * sy)
    if _len(_sub(out[0], start)) > 1e-6:
        out.insert(0, start)
    if _len(_sub(out[-1], end)) > 1e-6:
        out.append(end)
    # Übergänge zu kürzer werdenden Reihen laufen entlang der Reihe – wie Reihenstiche teilen
    return _split_long(out, SATIN_SPLIT if satin else max(1.0, length * 1.35))


def _intervals(dirs, sx, sy, parity):
    """Gewichte je Abstand (wie stark wächst er senkrecht zur Reihe?), ihre Summen, die neue
    Zahl der Abstände – mit gleicher Parität, damit der Zug auf derselben Seite endet – und wie
    weit die Fläche an Anfang/Ende über die äußeren Reihen hinaus wachsen muss.

    Warum wachsen: Füllflächen bestehen oft aus mehreren Teilflächen, die Kante an Kante liegen
    (Abstand der Randreihen = ein Reihenabstand). Blieben die Randreihen, wo sie sind, würde
    diese Naht mitgestreckt und klaffte als Lücke. Jede Seite rückt deshalb um die halbe
    Streckung des Reihenabstands nach außen (beim Verkleinern nach innen)."""
    det = abs(sx * sy)
    weights = []
    for u in dirs:
        su = _len((u[0] * sx, u[1] * sy))
        weights.append(det / su if su > 1e-9 else 1.0)
    cum = [0.0]
    for w in weights:
        cum.append(cum[-1] + w)
    e0 = max(-0.45, min(1.5, (weights[0] - 1.0) / 2.0))
    e1 = max(-0.45, min(1.5, (weights[-1] - 1.0) / 2.0))
    span = cum[-1] + e0 + e1
    if span < 0.5:
        e0 = e1 = 0.0
        span = cum[-1]
    m = max(1, round(span))
    if (m - parity) % 2:
        m += 1 if span >= m else -1
    m = max(1 if parity % 2 else 2, m)
    return weights, cum, (-e0, cum[-1] + e1), m


def _rescale_satin(g, sx, sy):
    """Satin: die Einstiche liegen abwechselnd auf zwei Kanten. Jede Kante wird für sich
    entlang der Säule neu verteilt, dann wird wieder hin und her gestickt."""
    zig = [g[0]["a"]] + [p["b"] for p in g]         # Einstich k liegt nach Reihe k-1
    n = len(zig) - 1
    _, cum, (w0, w1), m = _intervals([p["dir"] for p in g], sx, sy, n)

    def at(t, side):
        first = side                                  # erster/letzter Einstich dieser Kante
        lastk = n - ((n - side) % 2)
        if lastk - first < 2:
            return zig[min(max(int(round(t)), first), lastk)] if first <= n else zig[n]
        e = int(math.floor(t)) - ((int(math.floor(t)) - side) % 2)
        e = max(first, min(e, lastk - 2))
        a = (t - e) / 2.0                             # über die Enden hinaus: verlängern
        a = max(-1.0, min(2.0, a))
        f = e + 2
        return (zig[e][0] + (zig[f][0] - zig[e][0]) * a, zig[e][1] + (zig[f][1] - zig[e][1]) * a)

    def param(w):
        if w <= 0:
            return w / (cum[1] - cum[0]) if cum[1] > cum[0] else 0.0
        if w >= cum[-1]:
            d = cum[-1] - cum[-2]
            return n + ((w - cum[-1]) / d if d > 1e-12 else 0.0)
        k = 0
        while k < n - 1 and cum[k + 1] < w:
            k += 1
        seg = cum[k + 1] - cum[k]
        return k + ((w - cum[k]) / seg if seg > 1e-12 else 0.0)

    pts = []
    for i in range(m + 1):
        p = at(param(w0 + (w1 - w0) * i / m), i % 2)
        pts.append((p[0] * sx, p[1] * sy))
    start, end = (zig[0][0] * sx, zig[0][1] * sy), (zig[n][0] * sx, zig[n][1] * sy)
    if _len(_sub(pts[0], start)) > 1e-6:
        pts.insert(0, start)
    if _len(_sub(pts[-1], end)) > 1e-6:
        pts.append(end)
    out = [pts[0]]
    for j in range(1, len(pts)):
        out.extend(_split_satin(pts[j - 1], pts[j], j)[1:])
    return out


def _split_long(pts, limit):
    out = pts[:1]
    for q in pts[1:]:
        p = out[-1]
        L = _len(_sub(q, p))
        if L > limit:
            n = math.ceil(L / limit)
            out.extend((p[0] + (q[0] - p[0]) * k / n, p[1] + (q[1] - p[1]) * k / n) for k in range(1, n))
        out.append(q)
    return out


def _split_satin(a, b, j):
    """Satinstich – zu breite Stiche versetzt teilen (sonst hängen sie durch)."""
    L = _len(_sub(b, a))
    if L <= SATIN_SPLIT:
        return [a, b]
    parts = math.ceil(L / (SATIN_SPLIT * 0.8))
    shift = (0.15 if j % 2 else -0.15) / parts
    ts = [k / parts + shift for k in range(1, parts)]
    return [a] + [(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t) for t in ts] + [b]


def _split_row(row, length, j, U):
    """Füllreihe mit der ursprünglichen Stichlänge, Einstiche von Reihe zu Reihe versetzt
    (am Gesamtbild ausgerichtet, damit kein Muster aus Löchern entsteht)."""
    total = _polylen(row)
    if total <= length * 1.35 or length < 0.5:
        return [row[0], row[-1]]
    off = TATAMI_OFFSETS[j % len(TATAMI_OFFSETS)] * length
    # Position entlang der Reihe, gemessen auf einer gemeinsamen Achse U
    base = _dot(row[0], U)
    sign = 1.0 if _dot(_sub(row[-1], row[0]), U) >= 0 else -1.0
    first = ((sign * base - off) % length)
    s = length - first if first > 1e-9 else length
    marks = []
    while s < total - 0.5:
        if s > 0.5:
            marks.append(s)
        s += length
    pts = [row[0]]
    cum, i = 0.0, 0
    for s in marks:
        while i < len(row) - 2 and cum + _len(_sub(row[i + 1], row[i])) < s:
            cum += _len(_sub(row[i + 1], row[i]))
            i += 1
        seg = _len(_sub(row[i + 1], row[i]))
        a = (s - cum) / seg if seg > 1e-12 else 0.0
        a = min(1.0, max(0.0, a))
        pts.append((row[i][0] + (row[i + 1][0] - row[i][0]) * a,
                    row[i][1] + (row[i + 1][1] - row[i][1]) * a))
    pts.append(row[-1])
    return pts


def _rescale_line(pts, sx, sy):
    """Steppstiche, Kanten, Verbindungen: Stichlänge wie im Original halten."""
    sc = [(x * sx, y * sy) for x, y in pts]
    out = [sc[0]]
    for i in range(len(pts) - 1):
        orig = _len(_sub(pts[i + 1], pts[i]))
        new = _len(_sub(sc[i + 1], sc[i]))
        if orig > 0.3 and new > orig * 1.3 and new > 1.0:
            n = math.ceil(new / orig - 0.15)
            a, b = sc[i], sc[i + 1]
            out.extend((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
                       for k in range(1, n))
        out.append(sc[i + 1])
    if abs(sx) < 0.98 or abs(sy) < 0.98:
        out = _merge_short(out, pts)
    return out


def _merge_short(sc, orig):
    """Beim Verkleinern: in geraden Strecken je zwei kurze Stiche zu einem zusammenfassen,
    solange der neue Stich nicht länger als die typische Originallänge wird."""
    lens = [_len(_sub(orig[i + 1], orig[i])) for i in range(len(orig) - 1)]
    target = _median([v for v in lens if v > 0.3]) or 0.0
    if target <= 0 or len(sc) < 3:
        return sc
    out = [sc[0]]
    for i in range(1, len(sc) - 1):
        p, q, r = out[-1], sc[i], sc[i + 1]
        u, v = _sub(q, p), _sub(r, q)
        lu, lv = _len(u), _len(v)
        straight = lu > 1e-9 and lv > 1e-9 and _dot(u, v) / (lu * lv) > math.cos(math.radians(8))
        if straight and _len(_sub(r, p)) <= target * 1.05 and lu < target * 0.75:
            continue                        # Punkt q weglassen
        out.append(q)
    out.append(sc[-1])
    return out
