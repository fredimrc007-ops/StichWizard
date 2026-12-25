"""Stickdateien skalieren mit Neuverteilung der Stiche (ohne Oberfläche lauffähig).

  .venv/bin/python tools/tests/restitch_test.py

Prüft: Beim Vergrößern bekommen Satin und Füllung mehr Reihen (Dichte in mm bleibt), Füllstiche
behalten ihre Länge, beim Verkleinern wird es nicht dichter. Sprünge/Fadenschnitte und Anfang/Ende
bleiben, Größe 100 % bleibt stichgleich, »aus« streckt nur, Speichern/Laden behält die Einstellung.
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from shapely.geometry import LineString, MultiLineString, Point, Polygon  # noqa: E402

from stichwizard import jumps  # noqa: E402
from stichwizard.engine import STITCH  # noqa: E402
from stichwizard.model import EmbObject  # noqa: E402
from stichwizard.restitch import rescale_stitches  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def stitch_file():
    """Kreis mit Tatami-Füllung und Satinrand, in feste Stiche umgewandelt (wie eine PES)."""
    o = EmbObject("shape")
    o.set_geometry(Point(0, 0).buffer(20, quad_segs=32))
    o.fill.update(type="tatami", color="#1E88E5", angle=30.0)
    o.border.update(type="satin", color="#E53935", width=3.0)
    jumps.to_stitches(o)
    return o


def n_stitches(blocks):
    return sum(1 for _, sts in blocks for s in sts if s[2] == STITCH)


def lengths(sts):
    return [math.dist(a[:2], b[:2]) for a, b in zip(sts, sts[1:]) if a[2] == STITCH and b[2] == STITCH]


def max_gap(o, scale):
    """Größter Abstand benachbarter Stiche auf Prüflinien quer zu den Reihen (innerhalb der
    Form, mit 1 mm Abstand zum Rand)."""
    segs = [((a[0], a[1]), (b[0], b[1])) for _, sts in o.stitch_blocks() for a, b in zip(sts, sts[1:])
            if a[2] == STITCH and b[2] == STITCH and math.dist(a[:2], b[:2]) > 1e-6]
    lines = MultiLineString(segs)
    inner = lines.buffer(1.0 * scale).buffer(-2.0 * scale)
    worst = 0.0
    d = (math.cos(math.radians(45)), math.sin(math.radians(45)))   # quer zu Reihen unter 135°
    for k in range(-12, 13):
        c = (k * 4.0 * scale, 0.0)
        probe = LineString([(c[0] - d[0] * 200, c[1] - d[1] * 200), (c[0] + d[0] * 200, c[1] + d[1] * 200)])
        hits = probe.intersection(lines)
        pts = sorted(((p.x - c[0]) * d[0] + (p.y - c[1]) * d[1]) for p in getattr(hits, "geoms", [hits])
                     if p.geom_type == "Point")
        for a, b in zip(pts, pts[1:]):
            mid = Point(c[0] + d[0] * (a + b) / 2, c[1] + d[1] * (a + b) / 2)
            if inner.contains(mid):
                worst = max(worst, b - a)
    return worst


def main():
    o = stitch_file()
    base = o.stitch_blocks()
    n0 = n_stitches(base)
    fill0, sat0 = (sum(1 for s in sts if s[2] == STITCH) for _, sts in base)
    print(f"Ausgangsdatei: {n0} Stiche (Füllung {fill0}, Satin {sat0})")

    o.sx = o.sy = 1.0
    check([list(map(tuple, b)) for _, b in o.stitch_blocks()] == [list(map(tuple, b)) for _, b in base],
          "100 %: Stiche unverändert")

    o.sx = o.sy = 2.0
    big = o.stitch_blocks()
    fill2, sat2 = (sum(1 for s in sts if s[2] == STITCH) for _, sts in big)
    check(3.0 < fill2 / fill0 < 5.0, f"200 %: Füllung etwa 4× so viele Stiche ({fill2 / fill0:.2f}×)")
    check(1.6 < sat2 / sat0 < 2.5, f"200 %: Satin etwa 2× so viele Stiche ({sat2 / sat0:.2f}×)")
    l0 = sorted(lengths(base[0][1]))
    l2 = sorted(lengths(big[0][1]))
    p95 = lambda v: v[int(len(v) * 0.95)]
    check(p95(l2) < p95(l0) * 1.3, f"200 %: Füllstiche bleiben kurz ({p95(l0):.1f} → {p95(l2):.1f} mm)")
    for (_, a), (_, b) in zip(base, big):
        fa = [s for s in a if s[2] != STITCH]
        fb = [s for s in b if s[2] != STITCH]
        check([f for *_, f in fa] == [f for *_, f in fb], "200 %: Sprünge/Fadenschnitte bleiben")
        sa = [s for s in a if s[2] == STITCH]
        sb = [s for s in b if s[2] == STITCH]
        check(math.dist((sa[0][0] * 2, sa[0][1] * 2), sb[0][:2]) < 1e-6 and
              math.dist((sa[-1][0] * 2, sa[-1][1] * 2), sb[-1][:2]) < 1e-6,
              "200 %: Anfang und Ende an derselben Stelle")

    o.sx = o.sy = 0.6
    small = o.stitch_blocks()
    fills, sats = (sum(1 for s in sts if s[2] == STITCH) for _, sts in small)
    check(fills < fill0 * 0.65, f"60 %: Füllung wird nicht dichter ({fills / fill0:.2f}×)")
    check(sats < sat0 * 0.8, f"60 %: Satin wird nicht dichter ({sats / sat0:.2f}×)")

    o.sx, o.sy = 2.0, 1.0                    # nur breiter: Satin rundum unterschiedlich gestreckt
    wide = o.stitch_blocks()
    check(n0 < n_stitches(wide) < n_stitches(big), "nur breiter: mehr Stiche, aber weniger als 200 %")

    o.sx = o.sy = 2.0
    o.restitch = False
    plain = o.stitch_blocks()
    check(n_stitches(plain) == n0, "»Neu verteilen« aus: nur gestreckt")
    o.restitch = True

    d = o.to_dict()
    check(EmbObject.from_dict(d).restitch is True, "Speichern/Laden: Einstellung bleibt")
    d.pop("restitch")
    check(EmbObject.from_dict(d).restitch is True, "alte Projekte: neu verteilen ist an")

    c = o.clone()
    before = [[tuple(s) for s in b] for _, b in c.stitch_blocks()]
    c.bake_scale()
    check(c.sx == c.sy == 1.0 and [[tuple(s) for s in b] for _, b in c.stitch_blocks()] == before,
          "Größe fest übernehmen (für Sprung-Editor): Stiche identisch")

    # Füllung aus mehreren Teilflächen (Hut mit Krempe): an den Nähten darf keine Lücke klaffen
    h = EmbObject("shape")
    h.set_geometry(Polygon([(0, 0), (60, 0), (60, 8), (45, 10), (44, 30), (30, 36), (14, 30),
                            (16, 10), (0, 8)]).union(Polygon([(20, 20), (26, 40), (32, 20)])))
    h.fill.update(type="tatami", color="#00838F", angle=135.0)
    h.border["type"] = "none"
    jumps.to_stitches(h)
    for scale in (1.0, 2.0):
        h.sx = h.sy = scale
        gap = max_gap(h, scale)
        check(gap < 0.75, f"Hut {scale * 100:.0f} %: größte Lücke quer zu den Reihen {gap:.2f} mm")
    h.restitch = False
    check(max_gap(h, 2.0) > 0.75, "Gegenprobe: nur gestreckt hat Lücken")

    # reine Hilfsfunktion: leere und kurze Listen
    check(rescale_stitches([], 2, 2) == [], "leere Stichliste")
    check(len(rescale_stitches([(0, 0, 1), (1, 1, STITCH)], 2, 2)) == 2, "einzelner Stich")

    print("\nFEHLER: " + ", ".join(FAILS) if FAILS else "\nAlles in Ordnung.")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
