"""Fenster »Brother-Karte«: Stickkarte in der alten Brother-Kartenbox auslesen, die Muster mit
Vorschaubild ansehen und übernehmen, Karte neu beschreiben oder eine Sicherung zurückspielen."""
import os
import re
import sys

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                               QVBoxLayout)

from . import brothercard, brotherimage, fileio, icons, machinesend
from .browser import EXTS, THUMB, load_design, render_thumbnail

APP = "StichWizard"
NO_BOX = ("Keine Brother-Kartenbox gefunden. Bitte die Box am PC anstecken und die Karte "
          "einlegen.")


# Einmalige Freigabe der Kartenbox unter Linux; gilt für alle vier Modelle
UDEV_COMMAND = (
    """echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="04f9", ATTR{idProduct}=="210[0-3]", """
    """TAG+="uaccess"' | sudo tee /etc/udev/rules.d/70-brother-kartenbox.rules && """
    """sudo udevadm control --reload""")
ZADIG = "https://zadig.akeo.ie/"


def setup_text(platform=sys.platform):
    """(Anleitung, Knopf, Text zum Kopieren, Adresse) für die einmalige Einrichtung der Box."""
    if platform.startswith("linux"):
        return ("Linux gibt die Kartenbox erst nach einer einmaligen Freigabe frei:\n\n"
                "1. Unten auf »Befehl kopieren« klicken.\n"
                "2. Ein Terminal öffnen, den Befehl einfügen und mit dem Kennwort bestätigen.\n"
                "3. Die Kartenbox ab- und wieder anstecken.", "Befehl kopieren", UDEV_COMMAND, None)
    if platform == "win32":
        return ("Windows braucht einmalig einen USB-Treiber für die Kartenbox (WinUSB). Das "
                "kostenlose Programm Zadig richtet ihn ein:\n\n"
                "1. Zadig öffnen und im Menü »Options« den Punkt »List All Devices« einschalten.\n"
                "2. In der Liste die Kartenbox wählen. Darunter muss »USB ID 04F9 2100« stehen "
                "(auch 2101 bis 2103 ist richtig).\n"
                "3. Als Treiber »WinUSB« einstellen und auf »Install Driver« oder »Replace "
                "Driver« klicken.\n\n"
                "Unbedingt nur die Kartenbox wählen, kein anderes Gerät. PE-DESIGN kann die Box "
                "mit diesem Treiber nicht mehr benutzen.", "Zadig-Seite öffnen", None, ZADIG)
    return ("Bitte andere Programme schließen, die die Kartenbox benutzen, und die Box ab- und "
            "wieder anstecken.", None, None, None)


def show_setup(parent, error):
    """Hinweis, wie die Kartenbox auf diesem Computer einmalig freigegeben wird."""
    text, label, command, link = setup_text()
    box = QMessageBox(QMessageBox.Information, APP, str(error), parent=parent)
    box.setInformativeText(text)
    act = box.addButton(label, QMessageBox.ActionRole) if label else None
    box.addButton("Schließen", QMessageBox.RejectRole)
    box.exec()
    if act is not None and box.clickedButton() is act:
        if command:
            QApplication.clipboard().setText(command)
        else:
            QDesktopServices.openUrl(QUrl(link))


def confirm(parent, question, doc=None, note=""):
    """Rückfrage vor dem Löschen der Karte, mit Vorschaubild des Musters, das darauf soll."""
    box = QMessageBox(QMessageBox.Warning, APP, question, parent=parent)
    text = ("Der alte Inhalt wird vorher auf diesem Computer gesichert. "
            "Box und Karte bitte erst abziehen, wenn alles fertig ist.")
    if doc is not None:
        img, info = render_thumbnail(doc)
        box.setIconPixmap(QPixmap.fromImage(img))
        text = f"{info}\n\n{text}"
    box.setInformativeText(f"{text}\n\n{note}" if note else text)
    yes = box.addButton("Karte löschen und beschreiben", QMessageBox.AcceptRole)
    box.setDefaultButton(box.addButton("Abbrechen", QMessageBox.RejectRole))
    box.exec()
    return box.clickedButton() is yes


def write(parent, doc, optimize, progress, ask=True):
    """Design auf die Karte schreiben. Liefert den Pfad der Sicherung oder None."""
    if ask and not confirm(parent, "Die ganze Karte löschen und mit diesem Design neu "
                                   "beschreiben?", doc):
        return None
    return _run(parent, progress, lambda step: machinesend.send_to_box(doc, optimize, step))


def _run(parent, progress, job):
    try:
        with progress("Karte wird gesichert …", parent) as step:
            return job(lambda text, f: step(f, text))
    except brothercard.AccessError as e:
        show_setup(parent, e)
        return None
    except Exception as e:
        QMessageBox.critical(parent, APP, f"Die Karte wurde nicht richtig beschrieben:\n{e}")
        return None


def backup_label(path):
    """»24.12.2026, 14:40 Uhr« aus karte-20261224-144000.bin, sonst der Dateiname."""
    m = re.fullmatch(r"karte-(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)\d\d\.bin", os.path.basename(path))
    return "{2}.{1}.{0}, {3}:{4} Uhr".format(*m.groups()) if m else os.path.basename(path)


class CardDialog(QDialog):
    """Nach exec(): action (»open« oder »insert«) und chosen (Dokumente der gewählten Muster)."""

    def __init__(self, parent, doc, optimize, progress, folder):
        super().__init__(parent)
        self.doc, self.optimize, self.progress, self.folder = doc, optimize, progress, folder
        self.action, self.chosen = None, []
        self.data, self.docs = None, []             # gezeigte Karte und ihre Muster
        self.setWindowTitle("Brother-Karte")
        self.setWindowIcon(icons.icon("card"))
        self.resize(820, 640)
        v = QVBoxLayout(self)

        top = QHBoxLayout()
        self.read_btn = self._button(top, "Karte auslesen", self.read, primary=True)
        top.addSpacing(16)
        top.addWidget(QLabel("Gesicherte Karten"))
        self.backups = QComboBox()
        self.backups.setMinimumWidth(230)
        self.backups.activated.connect(self._pick_backup)
        top.addWidget(self.backups)
        self._button(top, "Andere Datei …", self.open_file)
        top.addStretch(1)
        v.addLayout(top)

        self.title = QLabel()
        self.title.setWordWrap(True)
        v.addWidget(self.title)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(THUMB, THUMB))
        self.list.setGridSize(QSize(THUMB + 60, THUMB + 74))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMovement(QListWidget.Static)
        self.list.setWordWrap(True)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.itemSelectionChanged.connect(self._update)
        self.list.itemDoubleClicked.connect(lambda _: self.finish("open"))
        v.addWidget(self.list, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel("Gewähltes Muster:"))
        self.open_btn = self._button(row, "Öffnen", lambda: self.finish("open"))
        self.insert_btn = self._button(row, "Ins Design einfügen", lambda: self.finish("insert"))
        self.save_btn = self._button(row, "Als PES speichern …", self.save)
        row.addStretch(1)
        v.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("Karte neu beschreiben mit:"))
        self.write_btn = self._button(row, "Aktuelles Design", self.write_current)
        self.write_btn.setEnabled(bool(doc.objects))
        self._button(row, "Stickdatei …", self.write_file)
        self.restore_btn = self._button(row, "Gezeigte Sicherung", self.restore)
        row.addStretch(1)
        self._button(row, "Schließen", self.reject)
        v.addLayout(row)
        hint = QLabel("StichWizard schreibt ein Muster je Karte. Beim Beschreiben wird die ganze "
                      "Karte gelöscht, der alte Inhalt wird vorher gesichert.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        v.addWidget(hint)

        self._fill_backups()
        self.title.setText("Karte in die Kartenbox stecken und »Karte auslesen« klicken."
                           if brothercard.find_device() else NO_BOX)
        self._update()

    @staticmethod
    def _button(row, text, call, primary=False):
        b = QPushButton(text)
        b.setAutoDefault(False)
        if primary:
            b.setObjectName("primary")
        b.clicked.connect(lambda: call())
        row.addWidget(b)
        return b

    def _fill_backups(self, current=None):
        self.backups.clear()
        self.backups.addItem("Auswählen …", None)
        for path in machinesend.card_backups():
            self.backups.addItem(backup_label(path), path)
        self.backups.setCurrentIndex(max(0, self.backups.findData(current)))
        self.backups.setEnabled(self.backups.count() > 1)

    def _update(self):
        some = bool(self.list.selectedItems())
        for b in (self.open_btn, self.insert_btn, self.save_btn):
            b.setEnabled(some)
        self.restore_btn.setEnabled(self.data is not None and
                                    brotherimage.magic_at(self.data) >= 0)

    # --------------------------------------------------------------- Anzeigen
    def show_card(self, data, title):
        """Muster einer Karte mit Vorschaubildern zeigen."""
        self.data, self.docs = data, []
        self.list.clear()
        if data.count(0xFF) == len(data):
            self.data = None
            self.title.setText(f"{title}: Die Karte ist leer.")
            self._update()
            return
        try:
            designs = brotherimage.card_designs(data)
        except brotherimage.ImageError as e:
            self.title.setText(f"{title}: {e}")
            self._update()
            return
        for i, design in enumerate(designs, 1):
            doc = machinesend.card_document(design, f"Kartenmuster {i}")
            img, info = render_thumbnail(doc)
            it = QListWidgetItem(QIcon(QPixmap.fromImage(img)),
                                 f"Muster {i}\n" + info.replace(" · ", "\n", 1))
            it.setData(Qt.UserRole, len(self.docs))
            self.docs.append(doc)
            self.list.addItem(it)
        self.title.setText(f"{title}: " + ("1 Muster" if len(designs) == 1
                                           else f"{len(designs)} Muster"))
        self.list.setCurrentRow(0)
        self._update()

    def read(self):
        if not brothercard.find_device():
            QMessageBox.information(self, APP, NO_BOX)
            return
        try:
            with self.progress("Karte wird ausgelesen …", self) as step:
                data, path = machinesend.read_box(lambda text, f: step(f, text))
        except brothercard.AccessError as e:
            show_setup(self, e)
            return
        except Exception as e:
            QMessageBox.critical(self, APP, f"Die Karte ließ sich nicht auslesen:\n{e}")
            return
        self._fill_backups(path)
        self.show_card(data, "Karte in der Box")

    def _pick_backup(self, i):
        path = self.backups.itemData(i)
        if path:
            self._load(path, f"Sicherung vom {backup_label(path)}")

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Kartensicherung öffnen", self.folder,
                                              "Kartensicherung (*.bin);;Alle Dateien (*)")
        if path:
            self.backups.setCurrentIndex(0)
            self._load(path, os.path.basename(path))

    def _load(self, path, title):
        try:
            if os.path.getsize(path) > brothercard.MAX_SIZE:
                raise ValueError("Die Datei ist zu groß für eine Stickkarte.")
            with open(path, "rb") as f:
                data = f.read()
        except (OSError, ValueError) as e:
            QMessageBox.critical(self, APP, f"Datei konnte nicht gelesen werden:\n{e}")
            return
        self.show_card(data, title)

    # ------------------------------------------------------------- Übernehmen
    def selected(self):
        rows = sorted(it.data(Qt.UserRole) for it in self.list.selectedItems())
        return [self.docs[r] for r in rows]

    def finish(self, action):
        self.chosen = self.selected()
        if self.chosen:
            self.action = action
            self.accept()

    def save(self):
        """Gewählte Muster als PES: eins mit Dateidialog, mehrere in einen Ordner."""
        docs = self.selected()
        if len(docs) == 1:
            path, _ = QFileDialog.getSaveFileName(
                self, "Muster speichern",
                os.path.join(self.folder, f"{docs[0].objects[0].name}.pes"), "PES (*.pes)")
            if not path:
                return
            paths = [path if path.lower().endswith(".pes") else path + ".pes"]
        else:
            folder = QFileDialog.getExistingDirectory(self, "Ordner für die Muster", self.folder)
            if not folder:
                return
            paths = [os.path.join(folder, f"{d.objects[0].name}.pes") for d in docs]
            old = [os.path.basename(p) for p in paths if os.path.exists(p)]
            if old and QMessageBox.question(self, APP, "Diese Dateien gibt es schon. Ersetzen?\n" +
                                            "\n".join(old)) != QMessageBox.Yes:
                return
        try:
            for doc, path in zip(docs, paths):
                fileio.export_file(doc, path)
        except Exception as e:
            QMessageBox.critical(self, APP, f"Speichern fehlgeschlagen:\n{e}")
            return
        self.title.setText("Gespeichert: " + ", ".join(paths))

    # -------------------------------------------------------------- Schreiben
    def _box_ready(self):
        if brothercard.find_device():
            return True
        QMessageBox.information(self, APP, NO_BOX)
        return False

    def _written(self, backup, doc_or_data):
        if not backup:
            return
        self._fill_backups()
        if isinstance(doc_or_data, bytes):
            self.show_card(doc_or_data, "Karte beschrieben und geprüft")
        else:
            self._show_doc(doc_or_data, "Karte beschrieben und geprüft")

    def _show_doc(self, doc, title):
        """Nach dem Schreiben: das Muster zeigen, das jetzt auf der Karte ist."""
        self.data, self.docs = None, [doc]
        self.list.clear()
        img, info = render_thumbnail(doc)
        it = QListWidgetItem(QIcon(QPixmap.fromImage(img)), "Muster 1\n" +
                             info.replace(" · ", "\n", 1))
        it.setData(Qt.UserRole, 0)
        self.list.addItem(it)
        self.title.setText(f"{title}: 1 Muster. Die Karte kann jetzt entnommen werden.")
        self._update()

    def write_current(self):
        if self._box_ready():
            self._written(write(self, self.doc, self.optimize, self.progress), self.doc)

    def write_file(self):
        if not self._box_ready():
            return
        exts = " ".join(f"*.{e} *.{e.upper()}" for e in sorted(EXTS))
        path, _ = QFileDialog.getOpenFileName(self, "Stickdatei für die Karte", self.folder,
                                              f"Stickdateien und Projekte ({exts})")
        if not path:
            return
        try:
            doc = load_design(path)
        except Exception as e:
            QMessageBox.critical(self, APP, f"Datei konnte nicht gelesen werden:\n{e}")
            return
        self._written(write(self, doc, False, self.progress), doc)

    def restore(self):
        data = self.data
        if data is None or not self._box_ready():
            return
        doc = self.docs[0] if self.docs else None
        note = f"Die Sicherung enthält {len(self.docs)} Muster." if len(self.docs) > 1 else ""
        if not confirm(self, "Die ganze Karte löschen und diese Sicherung zurückschreiben?", doc,
                       note):
            return
        self._written(_run(self, self.progress,
                           lambda step: machinesend.restore_box(data, step)), data)
