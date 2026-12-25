"""Test: Fenster »Brother-Karte« mit nachgebauter Kartenbox – auslesen, Vorschaubilder,
übernehmen, als PES speichern, beschreiben, Sicherung zurückspielen."""
import os
import sys
sys.path.insert(0, __file__.rsplit("/tools/", 1)[0])
OUT = sys.argv[1]
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
app = QApplication(sys.argv); app.setStyle('Fusion'); app.setApplicationName("StickStudio")
import pyembroidery as pe
from brotherbox import FakeBox, template
from stichwizard import brothercard, brotherimage, carddialog, fileio, machinesend, templates
from stichwizard.mainwindow import MainWindow
from stichwizard.model import Document
ok = []
def check(n, c): ok.append(bool(c)); print("✓" if c else "✗", n)
said = []
QMessageBox.information = staticmethod(lambda *a, **k: said.append(a[-1]))
QMessageBox.critical = staticmethod(lambda *a, **k: said.append(a[-1]))
w = MainWindow(); w.resize(1440, 900); w.show(); QTest.qWait(100)
w.doc.objects = templates.build("emblem"); w.sync_items(); w.commit()

real_find = brothercard.find_device
def dialog():
    return carddialog.CardDialog(w, w.doc, False, w._progress, OUT)
brothercard.find_device = lambda *a: None
dlg = dialog(); dlg.read()
check("Ohne Box: Hinweis statt Absturz", "Kartenbox" in said[-1] and "Kartenbox" in dlg.title.text())
check("Ohne Karte ist nichts zum Übernehmen da", not dlg.open_btn.isEnabled() and
      not dlg.restore_btn.isEnabled() and dlg.write_btn.isEnabled())

design = machinesend.card_design(w.doc)
start = brotherimage.build(template(), design, "2026/01/02")
box = FakeBox(start)
brothercard.find_device = lambda *a: "/dev/bus/usb/003/013"
brothercard.connect = lambda: box
dlg = dialog(); dlg.show(); dlg.read(); QTest.qWait(50)
check("Karte ausgelesen, ein Muster mit Vorschaubild", dlg.list.count() == 1 and
      not dlg.list.item(0).icon().isNull() and "1 Muster" in dlg.title.text())
check("Beim Auslesen nichts verändert", box.erased == 0 and box.card == start)
check("Karte gesichert", len(machinesend.card_backups()) == 1 and
      open(machinesend.card_backups()[0], "rb").read() == start)
dlg.grab().save(os.path.join(OUT, "karte.png"))
dlg.read()
check("Dieselbe Karte nur einmal gesichert", len(machinesend.card_backups()) == 1)
got, want = dlg.docs[0].stats(), w.doc.stats()
check(f"Größe und Farben wie im Design ({got['width']:.1f} × {got['height']:.1f} mm)",
      abs(got["width"] - want["width"]) < 1.5 and abs(got["height"] - want["height"]) < 1.5 and
      [c for c, _ in dlg.docs[0].machine_blocks(False)] == [f"#{c:06X}" for c in design.rgb])

pes = os.path.join(OUT, "vonkarte.pes")
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (pes, ""))
dlg.save()
back = pe.read(pes)
check("Als PES gespeichert, gleiche Stichzahl",
      sum(1 for s in back.stitches if s[2] & pe.COMMAND_MASK == pe.STITCH) ==
      sum(1 for a, *_ in brotherimage.walk(design.stitches) if a == "stich"))

# Schreiben: erst nach der Rückfrage
real_confirm, asked = carddialog.confirm, []
answer = [False]
carddialog.confirm = lambda *a, **k: (asked.append(a), answer[0])[1]
dlg.write_current(); dlg.restore()
check("Abgelehnt: Karte bleibt unberührt", len(asked) == 2 and box.erased == 0)
answer[0] = True
star = Document(); star.objects = [fileio.import_file(pes)]
star.objects[0].blocks = star.objects[0].blocks[:1]
small = os.path.join(OUT, "klein.pes"); fileio.export_file(star, small)
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (small, ""))
dlg.write_file()
new = brotherimage.card_designs(box.card)
check("Stickdatei auf die Karte geschrieben und gezeigt", box.erased == 1 and
      len(new[0].indexes) == 1 and dlg.list.count() == 1 and "geprüft" in dlg.title.text())
oldest = machinesend.card_backups()[-1]
dlg._load(oldest, "Sicherung")
dlg.restore()
check("Sicherung zurückgeschrieben: Karte Byte für Byte wie am Anfang",
      box.erased == 2 and box.card == start)
box.break_after = 5000
dlg.write_current()
check("Fehler beim Schreiben wird gemeldet, mit Ort der Sicherung",
      "Schreiben abgebrochen" in said[-1] and machinesend.card_folder() in said[-1])
box.break_after = None
box.card = b"\xff" * len(start); dlg.read()
check("Leere Karte", "leer" in dlg.title.text() and dlg.list.count() == 0)
box.card = os.urandom(131072); dlg.read()
check("Unbekannte Karte: gesichert, aber keine falschen Muster",
      "nicht bekannt" in dlg.title.text() and dlg.list.count() == 0 and
      not dlg.restore_btn.isEnabled())

# Box noch nicht freigegeben: Anleitung für diesen Computer
def locked():
    raise brothercard.AccessError("Kein Zugriff auf die Kartenbox.")
real_connect, brothercard.connect = brothercard.connect, locked
from PySide6.QtCore import QTimer
def help_shown():
    m = app.activeModalWidget()
    m.grab().save(os.path.join(OUT, "karte-freigabe.png"))
    next(b for b in m.buttons() if "kopieren" in b.text()).click()
QTimer.singleShot(300, help_shown)
app.clipboard().clear()
dlg.read()
check("Ohne Freigabe: Anleitung, Befehl in der Zwischenablage",
      app.clipboard().text() == carddialog.UDEV_COMMAND)
brothercard.connect = real_connect
win = carddialog.setup_text("win32")
check("Anleitung für Windows nennt Treiber und Geräte-ID",
      "WinUSB" in win[0] and "04F9 2100" in win[0] and win[3] == carddialog.ZADIG)

# Rückfrage mit Vorschaubild
def look():
    m = app.activeModalWidget()
    m.grab().save(os.path.join(OUT, "karte-frage.png"))
    asked.append(not m.iconPixmap().isNull())
    m.reject()
QTimer.singleShot(200, look)
check("Rückfrage zeigt das Muster, Schließen schreibt nicht",
      real_confirm(dlg, "Die ganze Karte löschen?", w.doc) is False and asked[-1] is True)
carddialog.confirm = real_confirm

# Übernehmen ins Hauptfenster
class Pick(carddialog.CardDialog):
    how = "insert"
    def exec(self):
        self.show_card(start, "Karte"); self.finish(self.how); return self.result()
real_dialog, carddialog.CardDialog = carddialog.CardDialog, Pick
n = len(w.doc.objects)
w.open_card()
check("Muster ins Design eingefügt", len(w.doc.objects) == n + 1)
Pick.how = "open"; w.maybe_save = lambda: False
w.open_card()
check("Öffnen abgebrochen: Design bleibt", len(w.doc.objects) == n + 1)
w.maybe_save = lambda: True
w.open_card()
check("Muster als neues Design geöffnet", len(w.doc.objects) == 1 and
      w.doc.objects[0].kind == "stitches")
carddialog.CardDialog = real_dialog
brothercard.find_device = real_find
print(f"\n{sum(ok)}/{len(ok)} bestanden")
w.dirty = False
sys.exit(0 if all(ok) else 1)
