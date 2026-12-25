"""Test (1.31): Simulationsvideo (MP4 über ffmpeg, Einzelbilder ohne ffmpeg, Abbrechen) und
An Maschine senden (Format aus dem Maschinenprofil, Zielordner, Arbeitsblatt, Dateinamen,
USB-Erkennung)."""
import os
import subprocess
import sys
sys.path.insert(0, __file__.rsplit("/tools/", 1)[0])
OUT = sys.argv[1]
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
app = QApplication(sys.argv); app.setStyle('Fusion'); app.setApplicationName("StickStudio")
QMessageBox.information = staticmethod(lambda *a, **k: None)
import pyembroidery as pe
from stichwizard import machinesend, templates, video
from stichwizard.mainwindow import MainWindow
from stichwizard.model import Document
ok = []
def check(n, c): ok.append(bool(c)); print("✓" if c else "✗", n)
w = MainWindow(); w.resize(1440, 900); w.show(); QTest.qWait(100)
w.doc.objects = templates.build("emblem"); w.sync_items(); w.commit()

# ---- Video
opts = {"seconds": 3.0, "size": "640x360", "fps": 25, "hoop": True, "info": True}
mp4 = os.path.join(OUT, "sim.mp4")
if video.ffmpeg():
    p = w.export_sim_video(mp4, opts)
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                            "-show_entries", "stream=width,height,nb_read_frames", "-of", "csv=p=0",
                            mp4], capture_output=True, text=True).stdout.strip()
    check(f"MP4 geschrieben: 640×360, 3 s + 2 s Standbild = 125 Bilder ({probe})",
          p == mp4 and probe == "640,360,125")
else:
    print("(ffmpeg fehlt – MP4-Test übersprungen)")
d = Document(); d.objects = w.doc.objects
first = video._Frames(d, (640, 360))
first.advance(1)
img0 = first.frame()
last = video.final_image(d, (640, 360))
diff = sum(1 for x in range(0, 640, 8) for y in range(0, 300, 8)
           if img0.pixelColor(x, y) != last.pixelColor(x, y))
check(f"Design entsteht im Video (Anfang ≠ Ende, {diff} Punkte verschieden)", diff > 100)
fr = video._Frames(d, (640, 360))
fr.advance(fr.total)
check("Am Ende alle Stiche gezeichnet", fr.stitched == fr.stitches and fr.done == fr.total)
calls = []
def cancel(f):
    calls.append(f)
    return len(calls) < 5
try:
    video.export_video(d, os.path.join(OUT, "abbruch.mp4"), 3, (320, 180), 25, progress=cancel)
    aborted = False
except InterruptedError:
    aborted = True
check("Abbrechen löscht die halbe Datei", not video.ffmpeg() or
      (aborted and not os.path.exists(os.path.join(OUT, "abbruch.mp4"))))
orig = video.ffmpeg
video.ffmpeg = lambda: None
frames = os.path.join(OUT, "bilder")
p = w.export_sim_video(frames, dict(opts, seconds=1.0))
video.ffmpeg = orig
pngs = sorted(f for f in os.listdir(frames) if f.endswith(".png"))
check(f"Ohne ffmpeg: Einzelbilder ({len(pngs)})", p == frames and len(pngs) == 10)

# ---- Senden
check("Dateinamen ohne Umlaute/Leerzeichen", machinesend.safe_name("Mein Ärmel-Design!") ==
      "Mein_Aermel-Design" and machinesend.safe_name("Mein Ärmel", True) == "MEIN_AER")
drives = machinesend.removable_drives()
check(f"USB-Erkennung läuft ({len(drives)} gefunden)", isinstance(drives, list))
# nachgebautes /sys: sdb = USB-Stick, sda = interne Platte
fake = os.path.join(OUT, "sys")
for disk, rem, bus in (("sdb", "1", "usb1/1-2"), ("sda", "0", "ata2/host1")):
    real = os.path.join(fake, "devices", bus, disk)
    os.makedirs(os.path.join(real, disk + "1"))
    open(os.path.join(real, "removable"), "w").write(rem + "\n")
    open(os.path.join(real, disk + "1", "partition"), "w").write("1\n")
    os.makedirs(os.path.join(fake, "block"), exist_ok=True)
    os.makedirs(os.path.join(fake, "class", "block"), exist_ok=True)
    os.symlink(real, os.path.join(fake, "block", disk))
    os.symlink(os.path.join(real, disk + "1"), os.path.join(fake, "class", "block", disk + "1"))
check("USB-Stick wird als Wechseldatenträger erkannt", machinesend.is_removable("/dev/sdb1", fake))
check("Interne Platte nie (kein Auswerfen, nicht in der Liste)",
      not machinesend.is_removable("/dev/sda1", fake))
usb = os.path.join(OUT, "usb")
os.makedirs(usb)
def choose(dlg):
    dlg.add_path(usb)
    dlg.name.setText("Emblem")
    dlg.sheet.setChecked(True)
    return True
check("Ohne Maschine: Senden mit dem letzten Exportformat", w.machine() is None and
      w.send_to_machine(lambda dlg: (dlg.add_path(usb), True)[1]).endswith(".pes"))
w.set_machine("texi_iris10")
path = w.send_to_machine(choose)
fmt = w.machine()["format"]
check(f"Gesendet im Format der Maschine (TEXI IRIS 10: .{fmt})",
      fmt == "dst" and path == os.path.join(usb, f"Emblem.{fmt}") and os.path.getsize(path) > 500)
pat = pe.read(path)
check("Datei lesbar, Stiche vollständig", sum(1 for s in pat.stitches if s[2] == pe.STITCH) >=
      w.doc.stats()["stitches"] * 0.95)
check("Arbeitsblatt mitkopiert", os.path.exists(os.path.join(usb, "Emblem.pdf")))
check("Zielordner wird gemerkt", usb in (w.settings.value("sendFolders", []) or []))
def choose2(dlg):
    i = next(i for i in range(dlg.list.count()) if dlg.list.item(i).data(0x0100)[0] == usb)
    dlg.list.setCurrentRow(i)
    dlg.fmt.setCurrentIndex(dlg.fmt.findData("jef"))
    dlg.short.setChecked(True)
    return True
path2 = w.send_to_machine(choose2)
check(f"Gemerkter Ordner, anderes Format, kurzer Name ({os.path.basename(path2)})",
      os.path.basename(path2) == "DESIGN.jef" and os.path.exists(path2))
# Kartenleser: sdc = CF-Schacht mit Karte, sdd = leerer SD-Schacht desselben Lesers
for disk, size in (("sdc", "3915776"), ("sdd", "0")):
    real = os.path.join(fake, "devices", "usb1/1-3", disk)
    os.makedirs(os.path.join(real, disk + "1"))
    os.makedirs(os.path.join(real, "device"))
    open(os.path.join(real, "removable"), "w").write("1\n")
    open(os.path.join(real, "size"), "w").write(size + "\n")
    open(os.path.join(real, "device", "vendor"), "w").write("Generic \n")
    open(os.path.join(real, "device", "model"), "w").write("CF Card Reader  \n")
    open(os.path.join(real, disk + "1", "partition"), "w").write("1\n")
    os.symlink(real, os.path.join(fake, "block", disk))
    os.symlink(os.path.join(real, disk + "1"), os.path.join(fake, "class", "block", disk + "1"))
os.makedirs(os.path.join(fake, "devices", "usb1/1-2", "sdb", "device"))
open(os.path.join(fake, "devices", "usb1/1-2", "sdb", "device", "model"), "w").write("DataTraveler\n")
check("CF-Kartenleser erkannt (Partition und Platte)",
      machinesend.is_card_reader("/dev/sdc1", fake) and machinesend.is_card_reader("sdc", fake)
      and machinesend.disk_model("/dev/sdc1", fake) == "Generic CF Card Reader")
check("USB-Stick und interne Platte sind keine Kartenleser",
      not machinesend.is_card_reader("/dev/sdb1", fake) and
      not machinesend.is_card_reader("/dev/sda1", fake))
slots = machinesend.card_reader_slots(fake)
check("Leser mit Genesys-Chip erkannt",
      bool(machinesend._CARD_WORDS.search("Generic MassStorageClass")))
check(f"Schächte mit/ohne Karte ({slots})", slots == [("sdc", "Generic CF Card Reader", True),
                                                       ("sdd", "Generic CF Card Reader", False)])
# Weitere Stickdateien mitkopieren (Name maschinenfreundlich, Endung bleibt)
samml = os.path.join(OUT, "sammlung")
os.makedirs(samml)
src = os.path.join(samml, "Blume groß.PES")
import shutil as _sh
_sh.copyfile(path, src)
def choose3(dlg):
    i = next(i for i in range(dlg.list.count()) if dlg.list.item(i).data(0x0100)[0] == usb)
    dlg.list.setCurrentRow(i)
    dlg.set_files([src, os.path.join(samml, "fehlt.pes")])
    dlg.short.setChecked(True)
    return dlg.more_lbl.text() == "BLUME_GR.pes"
check("Weitere Stickdateien werden mitkopiert",
      w.send_to_machine(choose3) is not None and
      open(os.path.join(usb, "BLUME_GR.pes"), "rb").read() == open(src, "rb").read())
check("Gleiche Kurznamen überschreiben sich nicht", machinesend.extra_targets(
      ["a/Blume groß.pes", "b/Blume grün.pes", "c/Design.pes"], True, ("design.pes",)) ==
      ["BLUME_GR.pes", "BLUME__2.pes", "DESIGN_2.pes"])
# Hinweise im Fenster: Karte steckt, ist aber nicht eingehängt / Leser leer
dlg = machinesend.SendDialog(w, w.machine(), "Test", [])
dlg.cards = [("sdc", "Generic CF Card Reader", True)]; dlg._update()
check("Hinweis: Karte nicht eingehängt", "nicht eingehängt" in dlg.hint.text())
dlg.cards = [("sdd", "Generic CF Card Reader", False)]; dlg._update()
check("Hinweis: Kartenleser ohne Karte", "keine Karte eingelegt" in dlg.hint.text())
dlg.cards = []
dlg._add(usb, "Speicherkarte:  BROTHER", True, True)
dlg.list.setCurrentRow(dlg.list.count() - 1)
dlg.fmt.setCurrentIndex(dlg.fmt.findData("pes"))
dlg.set_files([src]); dlg.show(); QTest.qWait(100)
check("Karte + PES: Tipp zum kurzen Namen", "Brother" in dlg.hint.text())
dlg.grab().save(os.path.join(OUT, "karte.png"))
dlg.short.setChecked(True)
check("Tipp verschwindet mit kurzem Namen", "Brother" not in dlg.hint.text())
dlg.close()
# Alte Brother-Kartenbox: nur als Ziel da, wenn sie angesteckt ist
from stichwizard import brothercard, brotherimage
real_find, real_write, calls = brothercard.find_device, brothercard.write_card, []
dlg = machinesend.SendDialog(w, w.machine(), "Test", [usb])
boxes = [i for i in range(dlg.list.count()) if dlg.list.item(i).data(0x0100)[0] == machinesend.BOX]
check("Ohne Kartenbox kein Ziel dafür", not boxes); dlg.close()
brothercard.find_device = lambda *a: "/dev/bus/usb/003/013"
def choose_box(dlg):
    i = next(i for i in range(dlg.list.count())
             if dlg.list.item(i).data(0x0100)[0] == machinesend.BOX)
    dlg.list.setCurrentRow(i)
    dlg.show(); QTest.qWait(100); dlg.grab().save(os.path.join(OUT, "kartenbox.png")); dlg.hide()
    calls.append(("hinweis", "gelöscht" in dlg.hint.text() and not dlg.name.isEnabled()))
    return True
brothercard.write_card = lambda make, path, activate, progress, usb=None: (
    progress("Karte wird gelöscht …", 0.4), calls.append((path, activate)))
back = w.send_to_machine(choose_box)
check("Kartenbox: Hinweis aufs Löschen, Sicherung im eigenen Ordner",
      calls[0][1] and back == calls[1][0] and back.startswith(machinesend.card_folder()) and
      calls[1][1] == 0xC0)
cd = machinesend.card_design(w.doc)
st = w.doc.stats()
check(f"Design für die Karte ({len(cd.indexes)} Farben, {cd.width / 10} × {cd.height / 10} mm)",
      len(cd.indexes) == len(cd.codes) == len(cd.rgb) >= 1 and
      abs(cd.width / 10 - st["width"]) < 1.5 and abs(cd.height / 10 - st["height"]) < 1.5)
# Garnnamen mit Umlaut (»Weiß«) dürfen die folgenden Farben in der PES-Datei nicht verschieben
from stichwizard import fileio
pat = pe.EmbPattern()
for k, (name, col) in enumerate((("Weiß", 0xF0F0F0), ("Türkis", 0x26C6DA), ("Rot", 0xE53935))):
    pat.add_thread({"rgb": col, "description": name})
    if k:
        pat.color_change()
    pat.add_stitch_absolute(pe.STITCH, 10 * k, 0); pat.add_stitch_absolute(pe.STITCH, 10 * k, 30)
pat.end()
fileio._write(pat, os.path.join(OUT, "umlaut.pes"), "pes")
check("PES: Farben nach Garnnamen mit Umlaut richtig",
      [t.color & 0xFFFFFF for t in pe.read(os.path.join(OUT, "umlaut.pes")).threadlist] ==
      [0xF0F0F0, 0x26C6DA, 0xE53935] and pat.threadlist[0].description == "Weiß")
def broken(*a, **k):
    raise brothercard.CardError("Test")
brothercard.write_card = broken
_crit, seen = QMessageBox.critical, []
QMessageBox.critical = staticmethod(lambda *a, **k: seen.append(a[-1]))
check("Kartenbox: Fehler wird gemeldet", w.send_to_machine(choose_box) is None and "Test" in seen[0])
QMessageBox.critical = _crit
brothercard.find_device, brothercard.write_card = real_find, real_write
check("Abbrechen sendet nichts", w.send_to_machine(lambda dlg: False) is None)
QTest.qWait(50)      # Qt meldet nach dem ersten Bild im PDF einmal »LanguageChange«
dlg = machinesend.SendDialog(w, w.machine(), "Test", [])
dlg.show(); QTest.qWait(100)
check("Knopf heißt »Senden« und ist ohne Ziel gesperrt",
      dlg.ok_btn.text() == "Senden" and (dlg.list.count() > 0 or not dlg.ok_btn.isEnabled()))
dlg.grab().save(os.path.join(OUT, "senden.png")); dlg.close()
print(f"\n{sum(ok)}/{len(ok)} bestanden")
sys.exit(0 if all(ok) else 1)
