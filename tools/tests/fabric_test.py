"""Stoffarten und Stichwinkel je Teil (ohne Oberfläche lauffähig).

  .venv/bin/python tools/tests/fabric_test.py

Prüft: Stickschriften und Satinränder folgen der Stoffart (Dichte, Zugausgleich, Unterlage),
die Säulen-Unterlage der Stoffart ist nach Breite abgestuft, Standardstoff bleibt unverändert,
»Winkel je Teil automatisch« richtet jedes Teil entlang seiner Längsachse aus.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from shapely import affinity  # noqa: E402
from shapely.geometry import MultiPolygon, Point, box  # noqa: E402

from stichwizard import embfont, engine, satin  # noqa: E402
from stichwizard.engine import STITCH  # noqa: E402

FONT = "amitaclo"      # reine Satinschrift aus dem Lieferumfang


def count(blocks):
    return sum(1 for _, sts in blocks for s in sts if s[2] == STITCH)


def span(blocks):
    """Typische Breite der Satinstiche (90. Perzentil der Stichlängen)."""
    ls = sorted(engine.dist(a, b) for _, sts in blocks for a, b in zip(sts, sts[1:])
                if a[2] == STITCH and b[2] == STITCH)
    return ls[int(len(ls) * 0.9)]


def run():
    fails = []

    # 1. Stickschrift: Stoffart wirkt (vorher blieb Text auf jedem Stoff gleich)
    if embfont.exists(FONT):
        std, _ = embfont.render(FONT, "Anna", 12.0)
        std2, _ = embfont.render(FONT, "Anna", 12.0, fabric="standard")
        if std != std2:
            fails.append("Stickschrift: Standardstoff verändert die Stiche")
        for fab, more in (("jersey", True), ("towel", True), ("leather", False)):
            b, _ = embfont.render(FONT, "Anna", 12.0, fabric=fab)
            if (count(b) > count(std)) != more:
                fails.append(f"Stickschrift {fab}: {count(b)} Stiche, Standard {count(std)}")
        jer, _ = embfont.render(FONT, "Anna", 12.0, fabric="jersey")
        if not span(jer) > span(std) + 0.02:
            fails.append(f"Stickschrift Jersey: kein Zugausgleich ({span(jer):.2f} / {span(std):.2f})")
        off, _ = embfont.render(FONT, "Anna", 12.0, underlay=False, fabric="towel")
        offstd, _ = embfont.render(FONT, "Anna", 12.0, underlay=False)
        if count(off) > count(offstd) * 1.2:
            fails.append("Stickschrift: Unterlage aus, Frottee fügt trotzdem Unterlage hinzu")
    else:
        print(f"Hinweis: Schrift {FONT} fehlt, Schrift-Prüfungen übersprungen")

    # 2. Säulen-Unterlage nach Breite: schmale Säulen nie mit Kontur + Zickzack überladen
    for mode in ("stretch", "loft", "light"):
        cw, co, zz = satin.underlay_flags(mode, 1.2)
        if co or zz or not cw:
            fails.append(f"{mode}: 1,2 mm Säule bekommt {cw, co, zz}, erwartet nur Mittellinie")
    if satin.underlay_flags("stretch", 4.0) != (True, True, True):
        fails.append("stretch: 4 mm Säule ohne Kontur + Zickzack")
    if satin.underlay_flags("loft", 2.0) != (True, True, True):
        fails.append("loft: 2 mm Säule auf Frottee ohne volle Unterlage")
    if satin.underlay_flags("light", 6.0)[1]:
        fails.append("light (Leder): Kontur-Unterlage trotz »wenig Einstiche«")

    # 3. Satinrand: Zugausgleich der Stoffart verbreitert die Säule
    style = dict(type="satin", width=3.0, density=0.4, underlay=False)
    f, b = engine.fabric_adjust({}, style, "jersey")
    a = engine.line_stitches([(0, 0), (40, 0)], style)
    c = engine.line_stitches([(0, 0), (40, 0)], b)
    wa = max(p[1] for p in a) - min(p[1] for p in a)
    wc = max(p[1] for p in c) - min(p[1] for p in c)
    if not wc > wa + 0.1:
        fails.append(f"Satinrand Jersey: Breite {wc:.2f} statt mehr als {wa:.2f}")
    f, b = engine.fabric_adjust({}, style, "standard")
    if engine.line_stitches([(0, 0), (40, 0)], b) != a:
        fails.append("Satinrand: Standardstoff verändert die Stiche")
    f, _ = engine.fabric_adjust({"ul_layers": 2}, {}, "leather")
    if f["ul_layers"] != 1:
        fails.append("Leder: zwei Unterlagen-Lagen statt einer")

    # dichter Stoff: nie unter 0,3 mm (Randstiche gingen verloren), Dichteres bleibt
    for given, want_sp in ((0.4, 0.36), (0.3, 0.3), (0.25, 0.25)):
        got_sp = engine.fabric_adjust({"density": given}, {}, "towel")[0]["density"]
        if abs(got_sp - want_sp) > 1e-6:
            fails.append(f"Frottee: Abstand {given} wird {got_sp:.3f}, erwartet {want_sp}")

    # 4. Winkel je Teil
    pet = affinity.scale(Point(0, 0).buffer(1), 2.5, 7)
    parts = [affinity.rotate(affinity.translate(pet, 0, 10), 60 * k, origin=(0, 0)) for k in range(6)]
    got = [engine.part_angle(p) for p in parts]
    want = [90.0, 150.0, 30.0, 90.0, 150.0, 30.0]
    if any(abs(g - w) > 0.5 for g, w in zip(got, want)):
        fails.append(f"Längsachse der Blätter: {got}, erwartet {want}")
    if engine.part_angle(Point(0, 0).buffer(5), 45.0) != 45.0:
        fails.append("runde Fläche: Standardwinkel nicht beibehalten")
    if abs(engine.part_angle(box(0, 0, 10, 3).difference(box(1, 1, 2, 2))) - 0.0) > 0.5:
        fails.append("Rechteck mit Loch: Längsachse falsch")
    g = MultiPolygon(parts)
    fill = dict(angle=45.0, density=0.4, pull=0.15)
    plain = engine.fill_with_underlay(g, fill)
    auto = engine.fill_with_underlay(g, dict(fill, angle_auto=True))
    if plain == auto:
        fails.append("Winkel je Teil: keine Wirkung")
    if engine.fill_with_underlay(g, dict(fill, angle_auto=False)) != plain:
        fails.append("Winkel je Teil aus: Stiche verändert")
    for p in parts:      # jedes Blatt bleibt gefüllt
        n = sum(1 for s in auto if s[2] == STITCH and p.buffer(0.5).contains(Point(s[:2])))
        if n < 30:
            fails.append(f"Winkel je Teil: Blatt fast leer ({n} Stiche)")
            break

    if fails:
        print("FEHLER:\n  " + "\n  ".join(fails))
        sys.exit(1)
    print("OK")


if __name__ == "__main__":
    run()
