"""An Maschine senden: Design im Format der eingestellten Stickmaschine direkt auf einen
USB-Stick oder eine Speicherkarte im Kartenleser (z. B. CompactFlash für ältere Brother-Maschinen;
beides wird automatisch erkannt) oder in einen gemerkten Ordner (z. B. Netzlaufwerk der Maschine)
speichern – auf Wunsch mit Arbeitsblatt, weiteren Stickdateien und anschließendem Auswerfen."""
import os
import re
import shutil
import subprocess
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout)

from . import brothercard, brotherimage, fileio, icons

BOX = "brother-kartenbox:"        # Ziel »alte Brother-Kartenbox« statt eines Ordners


# --------------------------------------------------------------- Laufwerke
def _free(path):
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def is_removable(dev, sys_root="/sys"):
    """Ist die Gerätedatei (z. B. /dev/sdb1) ein Wechseldatenträger? Linux: laut /sys –
    »removable« gesetzt, am USB angeschlossen oder SD-Karte (mmcblk). Interne Platten nie."""
    name = os.path.basename(dev or "")
    if not name:
        return False
    part = os.path.join(sys_root, "class", "block", name)
    disk = name
    if os.path.exists(os.path.join(part, "partition")):
        disk = os.path.basename(os.path.dirname(os.path.realpath(part)))
    base = os.path.join(sys_root, "block", disk)
    try:
        with open(os.path.join(base, "removable"), encoding="ascii") as f:
            if f.read().strip() == "1":
                return True
    except OSError:
        return False
    real = os.path.realpath(base)
    return "/usb" in real or disk.startswith("mmcblk")


# Kartenleser melden sich mit Namen wie »CF Card Reader«, »Compact Flash«, »SD/MMC«, »Multi-Card«;
# Leser mit Genesys-Chip heißen »Generic MassStorageClass«
_CARD_WORDS = re.compile(r"card|reader|compact|\bcf\b|sd/?mmc|\bmmc\b|multi|\bxd\b|\bms\b|"
                         r"MassStorageClass", re.I)


def _disk_name(dev, sys_root="/sys"):
    """sdb1 → sdb (Partition auf ihre Platte zurückführen), sonst der Name selbst."""
    name = os.path.basename(dev or "")
    part = os.path.join(sys_root, "class", "block", name)
    if name and os.path.exists(os.path.join(part, "partition")):
        return os.path.basename(os.path.dirname(os.path.realpath(part)))
    return name


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def disk_model(dev, sys_root="/sys"):
    """Hersteller und Modell der Platte zu einer Gerätedatei, z. B. »Generic CF Card Reader«."""
    base = os.path.join(sys_root, "block", _disk_name(dev, sys_root), "device")
    return " ".join(x for x in (_read(os.path.join(base, "vendor")),
                                _read(os.path.join(base, "model"))) if x)


def is_card_reader(dev, sys_root="/sys"):
    """Steckt die Gerätedatei in einem Kartenleser (CF, SD …) statt in einem USB-Stick?"""
    disk = _disk_name(dev, sys_root)
    return disk.startswith("mmcblk") or bool(_CARD_WORDS.search(disk_model(disk, sys_root)))


def card_reader_slots(sys_root="/sys"):
    """[(platte, modell, karte_eingelegt)] aller Kartenleser-Schächte (Linux). Ein leerer
    Schacht hat die Größe 0 – so lässt sich »Leser da, aber keine Karte drin« erkennen."""
    out = []
    try:
        disks = sorted(os.listdir(os.path.join(sys_root, "block")))
    except OSError:
        return out
    for disk in disks:
        if disk.startswith(("loop", "ram", "zram", "dm-", "md", "sr", "nbd")):
            continue
        if not is_removable(disk, sys_root) or not is_card_reader(disk, sys_root):
            continue
        size = _read(os.path.join(sys_root, "block", disk, "size"))
        out.append((disk, disk_model(disk, sys_root) or disk, size.isdigit() and int(size) > 0))
    return out


def removable_drives():
    """[(pfad, name)] eingesteckter Wechseldatenträger (USB-Sticks, SD-Karten)."""
    out = []
    if sys.platform == "win32":
        import ctypes
        import string
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i, letter in enumerate(string.ascii_uppercase):
            if mask & (1 << i):
                root = f"{letter}:\\"
                if ctypes.windll.kernel32.GetDriveTypeW(root) == 2:      # DRIVE_REMOVABLE
                    buf = ctypes.create_unicode_buffer(261)
                    ctypes.windll.kernel32.GetVolumeInformationW(root, buf, 261, None, None,
                                                                 None, None, 0)
                    out.append((root, f"{buf.value or 'USB-Stick'} ({letter}:)"))
        return out
    if sys.platform == "darwin":
        for name in sorted(os.listdir("/Volumes")) if os.path.isdir("/Volumes") else []:
            p = os.path.join("/Volumes", name)
            if os.path.ismount(p) and os.path.realpath(p) != "/":
                out.append((p, name))
        return out
    # Linux: per udisks eingehängte Datenträger unter /run/media/<nutzer> bzw. /media
    seen = set()
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            mounts = [line.split() for line in f]
    except OSError:
        mounts = []
    for dev, mnt, fs, *_ in mounts:
        mnt = mnt.encode().decode("unicode_escape")
        if (mnt.startswith("/run/media/") or mnt.startswith("/media/")) and \
                fs in ("vfat", "exfat", "ntfs", "ntfs3", "fuseblk", "ext4", "msdos") and \
                is_removable(dev):
            if mnt not in seen:
                seen.add(mnt)
                out.append((mnt, os.path.basename(mnt) or mnt))
    return out


def device_of(path):
    """Gerätedatei (z. B. /dev/sdb1) zu einem Einhängepunkt (Linux) oder None."""
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            for line in f:
                dev, mnt = line.split()[:2]
                if mnt.encode().decode("unicode_escape") == os.path.realpath(path):
                    return dev
    except OSError:
        pass
    return None


def eject(path):
    """Datenträger aushängen und ausschalten (Linux, udisksctl). (ok, meldung)
    Kartenleser werden nur ausgehängt, nicht ausgeschaltet: Sonst ginge der Leser aus und
    die nächste Karte würde erst nach Ab- und Anstecken erkannt."""
    dev = device_of(path)
    exe = shutil.which("udisksctl")
    card = bool(dev) and is_card_reader(dev)
    what = "die Karte" if card else "den Stick"
    if not dev or not exe or not is_removable(dev):     # interne Platten nie aushängen
        return False, f"Bitte {what} über die Dateiverwaltung auswerfen."
    try:
        r = subprocess.run([exe, "unmount", "-b", dev], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return False, (r.stderr or r.stdout).strip() or "Aushängen fehlgeschlagen."
        if card:
            return True, "Die Karte kann jetzt entnommen werden."
        disk = re.sub(r"p?\d+$", "", dev)
        subprocess.run([exe, "power-off", "-b", disk], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return True, "Der Stick kann jetzt abgezogen werden."


def safe_name(name, short=False):
    """Dateiname ohne Zeichen, die Stickmaschinen nicht mögen (Umlaute, Leerzeichen …)."""
    tr = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue",
                        "ß": "ss", " ": "_"})
    s = re.sub(r"[^A-Za-z0-9_\-]", "", (name or "Design").translate(tr)) or "Design"
    return s[:8].upper() if short else s[:40]


def extra_targets(files, short=False, taken=()):
    """Zielnamen mitkopierter Stickdateien: maschinenfreundlich, Endung bleibt. Gleiche Namen
    (auch wie in taken) bekommen eine Nummer, damit keine Datei eine andere überschreibt –
    ohne Groß/Klein zu unterscheiden, wie auf FAT-Karten."""
    used, out = {t.lower() for t in taken}, []
    for src in files:
        stem, ext = os.path.splitext(os.path.basename(src))
        base, ext = safe_name(stem, short), ext.lower()
        name, n = base + ext, 2
        while name.lower() in used:
            tail = f"_{n}"
            name, n = base[:(8 if short else 40) - len(tail)] + tail + ext, n + 1
        used.add(name.lower())
        out.append(name)
    return out


def send(doc, folder, name, fmt, optimize=False, worksheet=None, extra_files=(), short=False):
    """Design als <name>.<fmt> nach folder schreiben (vorhandene Datei wird ersetzt).
    worksheet: Funktion(pfad), die zusätzlich das Arbeitsblatt (PDF) schreibt.
    extra_files: weitere fertige Stickdateien, die unverändert mitkopiert werden (gleichnamige
    werden ersetzt). Liefert den Pfad."""
    path = os.path.join(folder, f"{name}.{fmt}")
    fileio.export_file(doc, path, optimize)
    if worksheet:
        worksheet(os.path.join(folder, f"{name}.pdf"))
    names = extra_targets(extra_files, short, (f"{name}.{fmt}", f"{name}.pdf"))
    for src, target in zip(extra_files, names):
        dst = os.path.join(folder, target)
        if os.path.abspath(src) != os.path.abspath(dst):
            shutil.copyfile(src, dst)
    if hasattr(os, "sync"):
        os.sync()                    # alles auf den Stick schreiben, bevor er abgezogen wird
    return path


# ------------------------------------------------- Alte Brother-Kartenbox (USB-WRITER)
def card_folder():
    """Ordner für die Sicherungen der Stickkarten; die neueste brauchbare dient als Vorlage."""
    from PySide6.QtCore import QStandardPaths
    base = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or \
        os.path.expanduser("~/.stichwizard")
    d = os.path.join(base, "brother-karten")
    os.makedirs(d, exist_ok=True)
    return d


def _new_backup():
    """Freier Dateiname für eine Sicherung, nach Datum und Uhrzeit."""
    import time
    t = time.time()
    while True:
        path = os.path.join(card_folder(),
                            time.strftime("karte-%Y%m%d-%H%M%S.bin", time.localtime(t)))
        if not os.path.exists(path):
            return path
        t += 1


def _template(old):
    """Vorlage für das Kartenabbild: die eingelegte Karte oder die neueste brauchbare Sicherung."""
    d = card_folder()
    for name in [None] + sorted((n for n in os.listdir(d) if n.endswith(".bin")), reverse=True):
        try:
            if name is None:
                data = old
            else:
                with open(os.path.join(d, name), "rb") as f:
                    data = f.read()
            brotherimage.check_template(data)
            return data
        except (brotherimage.ImageError, OSError):
            continue
    raise brotherimage.ImageError(
        "Für diese Karte fehlt eine Vorlage. Bitte einmal eine Karte einlegen, die mit PE-DESIGN "
        "beschrieben wurde und genau ein Muster enthält.")


def card_design(doc, optimize=False):
    """Das Design so, wie es auf die Karte kommt (über eine PES-Datei)."""
    import tempfile

    import pyembroidery as pe

    from . import threads
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "karte.pes")
        fileio.export_file(doc, path, optimize)
        with open(path, "rb") as f:
            data = f.read()
        colors = []
        for t in pe.read(path).threadlist:
            rgb = t.color & 0xFFFFFF
            m = threads.chart_match(f"#{rgb:06X}", "Brother Embroidery")
            colors.append((rgb, m[1] if m else None))
    return brotherimage.read_design(data, colors)


def send_to_box(doc, optimize=False, progress=None, usb=None):
    """GANZE KARTE in der Brother-Kartenbox löschen und mit diesem Design beschreiben. Der alte
    Inhalt wird vorher gesichert. Liefert den Pfad der Sicherung."""
    design = card_design(doc, optimize)
    backup = _new_backup()

    def image(old):
        blank = old.count(0xFF) == len(old)
        return brotherimage.build(_template(old), design, size=None if blank else len(old))
    brothercard.write_card(image, backup, brotherimage.MAGIC[0], progress, usb)
    return backup


def read_box(progress=None, usb=None):
    """Karte in der Kartenbox auslesen (nur lesend) und sichern. Liefert (daten, pfad der
    Sicherung); gibt es dieselbe Sicherung schon, wird keine zweite angelegt."""
    usb = usb or brothercard.connect()
    try:
        # zweimal gelesen, der Balken soll dabei nur einmal durchlaufen
        done = [0, 0]

        def step(n):
            if n < done[1]:
                done[0] = 0.5
            done[1] = n
            progress("Karte wird ausgelesen …", min(1, done[0] + n / brothercard.MAX_SIZE / 2))
        data = brothercard.read_twice(brothercard.CardBox(usb), progress and step)
    finally:
        usb.close()
    if data.count(0xFF) == len(data):
        return data, None
    for path in card_backups():
        with open(path, "rb") as f:
            if f.read() == data:
                return data, path
    path = _new_backup()
    brothercard.save_new(path, data)
    return data, path


def restore_box(data, progress=None, usb=None):
    """GANZE KARTE löschen und eine Sicherung zurückschreiben. Der jetzige Inhalt wird vorher
    gesichert. Liefert den Pfad dieser Sicherung."""
    at = brotherimage.magic_at(data)
    if at < 0:
        raise brotherimage.ImageError("Das ist keine Sicherung einer Brother-Stickkarte.")
    backup = _new_backup()
    brothercard.write_card(lambda old: data, backup, at, progress, usb)
    return backup


def card_backups():
    """Gesicherte Karten, neueste zuerst."""
    d = card_folder()
    files = [os.path.join(d, n) for n in os.listdir(d) if n.endswith(".bin")]
    return sorted(files, key=os.path.basename, reverse=True)


def card_document(design, name):
    """Muster von der Karte als Dokument mit einem Stickobjekt."""
    from .engine import JUMP, STITCH, TRIM
    from .model import Document, EmbObject
    obj = EmbObject("stitches", name)
    obj.blocks = []
    for rgb, steps in brotherimage.blocks(design):
        pts = []
        for art, x, y in steps:
            if art == "schnitt" and pts:
                pts.append([pts[-1][0], pts[-1][1], TRIM])
            pts.append([x / 10, y / 10, STITCH if art == "stich" else JUMP])
        if any(p[2] == STITCH for p in pts):
            pts[0][2] = JUMP
            obj.blocks.append({"color": f"#{rgb:06X}", "stitches": pts})
    doc = Document()
    doc.objects = [obj]
    return doc


# ------------------------------------------------------------------ Fenster
class SendDialog(QDialog):
    def __init__(self, parent, machine, design_name, folders=(), stats=None):
        super().__init__(parent)
        self.setWindowTitle("An Maschine senden")
        self.setWindowIcon(icons.icon("usb"))
        self.setMinimumWidth(560)
        self.extra = [f for f in folders if os.path.isdir(f)]
        v = QVBoxLayout(self)
        intro = QLabel(f"Maschine: <b>{machine['name']}</b> · Format <b>{machine['format'].upper()}"
                       f"</b>" + (f"<br>{stats}" if stats else ""))
        intro.setWordWrap(True)
        v.addWidget(intro)
        v.addWidget(QLabel("Ziel (USB-Stick und Speicherkarte im Kartenleser werden automatisch "
                           "erkannt):"))
        self.list = QListWidget()
        self.list.setMinimumHeight(140)
        v.addWidget(self.list)
        row = QHBoxLayout()
        ref = QPushButton("Neu suchen")
        ref.clicked.connect(self.refresh)
        add = QPushButton("Anderer Ordner …")
        add.setToolTip("z. B. Netzwerkordner der Stickmaschine – wird gemerkt")
        add.clicked.connect(self.add_folder)
        row.addWidget(ref)
        row.addWidget(add)
        row.addStretch()
        v.addLayout(row)
        form = QFormLayout()
        self.name = QLineEdit(safe_name(design_name))
        self.short = QCheckBox("Kurzer Dateiname (8 Zeichen, für ältere Maschinen)")
        self.short.toggled.connect(lambda on: self.name.setText(safe_name(self.name.text(), on)))
        self.short.toggled.connect(self._show_files)
        self.fmt = QComboBox()
        for label, ext in fileio.EXPORT_FORMATS:
            if ext in ("pes", "dst", "jef", "exp", "vp3", "xxx", "u01", "pec", "tbf"):
                self.fmt.addItem(f"{label} (.{ext})", ext)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(machine["format"])))
        self.sheet = QCheckBox("Arbeitsblatt (PDF) mitkopieren")
        self.extra_files = []
        more = QHBoxLayout()
        self.more_btn = QPushButton("Weitere Stickdateien …")
        self.more_btn.setToolTip("Fertige Stickdateien (z. B. PES aus deiner Sammlung) "
                                 "zusätzlich auf den Stick oder die Karte kopieren")
        self.more_btn.clicked.connect(self.add_files)
        self.more_lbl = QLabel("keine")
        self.more_lbl.setObjectName("muted")
        self.more_lbl.setWordWrap(True)
        more.addWidget(self.more_btn)
        more.addWidget(self.more_lbl, 1)
        self.eject = QCheckBox("Danach Stick bzw. Karte auswerfen")
        self.eject.setChecked(sys.platform.startswith("linux") and bool(shutil.which("udisksctl")))
        self.eject.setEnabled(sys.platform.startswith("linux") and bool(shutil.which("udisksctl")))
        form.addRow("Dateiname", self.name)
        form.addRow("", self.short)
        form.addRow("Format", self.fmt)
        form.addRow("", self.sheet)
        form.addRow("Mitkopieren", more)
        form.addRow("", self.eject)
        v.addLayout(form)
        self.hint = QLabel()
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        v.addWidget(self.hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Senden")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        self.ok_btn = bb.button(QDialogButtonBox.Ok)
        v.addWidget(bb)
        self.list.currentRowChanged.connect(self._update)
        self.fmt.currentIndexChanged.connect(self._update)
        self.fmt.currentIndexChanged.connect(self._show_files)
        self.name.textChanged.connect(self._show_files)
        self.short.toggled.connect(self._update)
        self.refresh()

    def refresh(self):
        self.list.clear()
        self.cards = []                 # [(platte, modell, karte_eingelegt)] – für die Hinweise
        used = set()                    # Platten, von denen etwas eingehängt ist
        drives = []
        for path, label in removable_drives():
            dev = device_of(path)
            card = bool(dev) and is_card_reader(dev)
            used.add(_disk_name(dev))
            drives.append((not card, path, f"{'Speicherkarte' if card else 'USB-Stick'}:  {label}",
                           card))
        for _, path, label, card in sorted(drives):      # Karten zuerst
            self._add(path, label, True, card)
        if brothercard.find_device():
            it = QListWidgetItem("Brother-Kartenbox:  Karte neu beschreiben (ein Muster)")
            it.setData(Qt.UserRole, (BOX, False))
            self.list.addItem(it)
        for f in self.extra:
            self._add(f, f"Ordner:  {f}", False, False)
        if sys.platform.startswith("linux"):
            self.cards = [c for c in card_reader_slots() if c[0] not in used]
        if self.list.count():
            self.list.setCurrentRow(0)
        self._update()

    def _add(self, path, label, removable, card=False):
        free = _free(path)
        it = QListWidgetItem(label + (f"   –   {free / 1e9:.1f} GB frei" if free is not None else ""))
        it.setData(Qt.UserRole, (path, removable))
        it.setData(Qt.UserRole + 1, card)
        self.list.addItem(it)

    def add_files(self):
        exts = " ".join(f"*.{e}" for e in fileio.IMPORT_EXTS)
        files, _ = QFileDialog.getOpenFileNames(self, "Stickdateien mitkopieren", "",
                                                f"Stickdateien ({exts});;Alle Dateien (*)")
        self.set_files(self.extra_files + [f for f in files if f not in self.extra_files])

    def set_files(self, files):
        self.extra_files = [f for f in files if os.path.isfile(f)]
        self._show_files()

    def extra_names(self):
        """Dateinamen, unter denen die weiteren Stickdateien am Ziel landen."""
        name, fmt = self.name.text().strip() or "Design", self.fmt.currentData()
        return extra_targets(self.extra_files, self.short.isChecked(),
                             (f"{name}.{fmt}", f"{name}.pdf"))

    def _show_files(self, *_):
        names = self.extra_names()
        self.more_lbl.setText(", ".join(names) if names else "keine")

    def is_card(self):
        it = self.list.currentItem()
        return bool(it and it.data(Qt.UserRole + 1))

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Zielordner wählen")
        if d:
            self.add_path(d)

    def add_path(self, d):
        if d not in self.extra:
            self.extra.append(d)
        self.refresh()
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole)[0] == d:
                self.list.setCurrentRow(i)

    def target(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else (None, False)

    def _update(self):
        path, removable = self.target()
        self.ok_btn.setEnabled(bool(path))
        box = path == BOX                   # auf die Karte kommt nur das Muster, ohne Dateinamen
        for w in (self.name, self.short, self.fmt, self.sheet, self.more_btn):
            w.setEnabled(not box)
        self.eject.setVisible(bool(removable))
        tips = []
        waiting = [m for _, m, media in self.cards if media]
        if waiting:
            tips.append(f"Im Kartenleser »{waiting[0]}« steckt eine Karte, sie ist aber nicht "
                        "eingehängt – einmal in der Dateiverwaltung anklicken, dann »Neu suchen«.")
        else:
            empty = sorted({m for _, m, media in self.cards if not media})
            if empty and not any(self.list.item(i).data(Qt.UserRole + 1)
                                 for i in range(self.list.count())):
                tips.append(f"Kartenleser »{empty[0]}« gefunden, aber keine Karte eingelegt – "
                            "Karte einstecken und »Neu suchen« drücken.")
        if not self.list.count() and not tips:
            tips.append("Kein USB-Stick und keine Speicherkarte gefunden – einstecken und "
                        "»Neu suchen« drücken, oder einen anderen Ordner wählen.")
        if self.is_card() and self.fmt.currentData() == "pes" and not self.short.isChecked():
            tips.append("Tipp für ältere Brother-Maschinen mit Kartenschacht: Zeigt die Maschine "
                        "die Datei nicht an, »Kurzer Dateiname« anhaken.")
        if box:
            tips = ["Die ganze Karte wird gelöscht und mit diesem Design neu beschrieben. "
                    "Der alte Inhalt wird vorher gesichert."]
        self.hint.setText("<br>".join(tips))
