"""The dialogs: detail of a book, settings and the question where to open a book."""
import ctypes
import html
import math
import os
import subprocess

from PySide6.QtCore import QFile, QSize, QT_TR_NOOP, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QSpinBox, QStyle, QToolButton, QVBoxLayout, QWidget)

import catalog
from catalog import tr
from theme import colors, icon_button, theme_files
from widgets import (cover_pixmap, EDGE, explain, Heading, label, languages, message, run, show_stars, size_text,
                     star_buttons, STATUS_NAMES)

UNSUPPORTED = {  # what catalog.open_book().unsupported() found
    "fixed": QT_TR_NOOP("Kniha má pevné rozvržení stránek. Čtečka ukáže jen text a obrázky pod sebou."),
    "math": QT_TR_NOOP("V knize jsou vzorce, které čtečka neumí nakreslit. Místo nich ukáže jen text, třeba 12 místo zlomku ½."),
    "right": QT_TR_NOOP("Kniha se čte zprava doleva. Stránky a šipky tu ale jdou zleva doprava.")}


def ask_where(parent, title, found):
    """Where to open a book the reader cannot show properly: "here", "elsewhere", or None for not at all."""
    dialog, sign, chosen = QDialog(parent), QLabel(), []
    dialog.setWindowTitle(title)
    dialog.setFixedWidth(480)
    sign.setPixmap(dialog.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning).pixmap(32))
    heading = label(tr("Čtečka knihu neukáže správně"))
    heading.setObjectName("group")
    dialog.setAccessibleDescription("\n".join([heading.text(), *(tr(UNSUPPORTED[name]) for name in found)]))
    text = QVBoxLayout()
    text.setSpacing(10)
    for widget in (heading, *(label(tr(UNSUPPORTED[name])) for name in found)):
        text.addWidget(widget)
    buttons = QHBoxLayout()
    buttons.setSpacing(8)
    for name, answer in ((tr("Otevřít v jiném programu"), "elsewhere"), (tr("Číst tady"), "here"), (tr("Zrušit"), None)):
        button = QPushButton(name, objectName="primary" if answer == "elsewhere" else "", default=answer == "elsewhere")
        button.clicked.connect(lambda _=False, answer=answer: (chosen.append(answer), dialog.accept()))
        buttons.addWidget(button)
    buttons.addStretch()
    text.addSpacing(24 - text.spacing())  # as above the buttons of the settings
    text.addLayout(buttons)
    layout = QHBoxLayout(dialog)
    layout.setContentsMargins(EDGE, EDGE, EDGE, EDGE)
    layout.setSpacing(16)
    layout.addWidget(sign, 0, Qt.AlignmentFlag.AlignTop)
    layout.addLayout(text, 1)
    run(dialog)
    return chosen[0] if chosen else None


# ── Book detail ───────────────────────────────────────────────────────────

class Text(QPlainTextEdit):
    """As tall as its text, but at most the given number of lines. Clipped text hides the rest instead of scrolling."""
    fitted = Signal()

    def __init__(self, text, lines, clipped=False, least=1, **options):
        super().__init__(text, tabChangesFocus=True, **options)
        self.lines, self.clipped, self.least, self.fits = lines, clipped, least, True
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().documentLayout().documentSizeChanged.connect(self.fit)

    def fit(self, *_):
        lines = max(1, math.ceil(self.document().size().height()))  # counted in lines, not in pixels
        self.fits = lines <= self.lines
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff if self.fits or self.clipped
                                        else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        around = self.height() - self.viewport().height() + 2 * math.ceil(self.document().documentMargin())
        self.setFixedHeight(min(max(lines, self.least), self.lines) * self.fontMetrics().lineSpacing() + around)
        self.fitted.emit()

    def wheelEvent(self, event):
        if self.fits or self.clipped:
            event.ignore()
        else:
            super().wheelEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class Detail(QDialog):
    SHORT, LONG = 5, 12  # lines of the description

    def __init__(self, window, book):
        super().__init__(window)
        self.window_, self.catalog, self.book = window, window.catalog, book
        self.setWindowTitle(book["title"])
        self.resize(860, 500)
        present = [f for f in book["files"] if not f["missing"]]

        cover = QLabel()
        cover.setFixedWidth(260)
        cover.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        if pixmap := cover_pixmap(book, QSize(260, 380), window.devicePixelRatioF()):
            cover.setPixmap(pixmap)
        else:
            cover.setText(tr("Bez obálky"))
            cover.setObjectName("blank")
            cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cover.setFixedHeight(360)
        left = QVBoxLayout()
        left.setSpacing(10)
        left.addWidget(cover)
        places = self.catalog.places(book["id"])
        if present:
            first = file_to_open(book, places)
            self.opener = QToolButton(objectName="primary")
            self.opener.setText(open_name(first, first["id"] in places))
            self.opener.setFixedWidth(260)
            self.opener.clicked.connect(lambda: self.open(first))
            if len(present) > 1:
                self.opener.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
                self.opener.setStyleSheet("QToolButton { padding-right: 26px; }")
                self.opener.setMenu(self.file_menu(present, lambda f: open_name(f, f["id"] in places), self.open))
            left.addWidget(self.opener)
        left.addStretch()

        self.heading, self.byline = Heading(book["title"]), label(book["author"] or tr("Neznámý autor"))
        self.byline.setObjectName("author")
        self.title, self.author = QLineEdit(book["title"]), QLineEdit(book["author"] or "")
        self.title.setPlaceholderText(tr("Prázdné = název ze souboru"))
        self.author.setPlaceholderText(tr("Prázdné = autor ze souboru"))
        self.status = QComboBox(accessibleName=tr("Stav"))
        for key, name in STATUS_NAMES.items():
            self.status.addItem(tr(name), key)
        self.status.setCurrentIndex(catalog.STATUSES.index(book["status"]))
        self.rating = book["rating"]
        self.stars = star_buttons(self.rate)
        row = QHBoxLayout()
        row.addWidget(self.status)
        row.addSpacing(12)
        row.setSpacing(0)
        for button in self.stars:
            row.addWidget(button)
        row.addStretch()
        show_stars(self.stars, self.rating)

        info = [book["series"] and book["series"] + (f" #{book['series_index']:g}" if book["series_index"] is not None else ""),
                book["publisher"], str(book["year"] or ""), book["language"], book["category"].replace(os.sep, " / ")]
        self.notes = Text(book["notes"], 6, least=2)
        self.notes.setPlaceholderText(tr("Poznámky"))
        self.notes.setAccessibleName(tr("Poznámky"))
        self.timer = QTimer(self, singleShot=True, interval=500)
        self.timer.timeout.connect(self.save)
        self.notes.textChanged.connect(self.timer.start)
        self.title.editingFinished.connect(self.save)
        self.author.editingFinished.connect(self.save)
        self.status.currentIndexChanged.connect(self.save)

        self.fields = QWidget()
        form = QFormLayout(self.fields)
        form.setContentsMargins(0, 0, 0, 6)
        form.addRow(tr("Název"), self.title)
        form.addRow(tr("Autor"), self.author)
        self.fields.hide()
        edit = icon_button("pencil", tr("Upravit název a autora"), checkable=True)
        edit.toggled.connect(self.edit_names)
        names = QVBoxLayout()
        names.setSpacing(0)  # title lines, author and the line below are all 14 pixels apart
        for widget in (self.heading, self.byline, self.fields):
            names.addWidget(widget)
        top_line = QHBoxLayout()
        top_line.setSpacing(12)
        top_line.addLayout(names, 1)
        top_line.addWidget(edit, 0, Qt.AlignmentFlag.AlignTop)
        # The book itself, then what the reader thinks of it, then the files.
        right = QVBoxLayout()
        right.setSpacing(0)
        right.addLayout(top_line)
        right.addSpacing(5)
        right.addWidget(label(" · ".join(filter(None, info)), muted=True))
        right.addSpacing(14)
        right.addLayout(row)
        right.addSpacing(16)
        if book["description"]:
            self.description = Text(book["description"], self.SHORT, clipped=True, objectName="prose", readOnly=True)
            self.description.setAccessibleName(tr("Popis"))
            self.description.document().setDocumentMargin(0)
            self.more = QPushButton(tr("Celý popis"), objectName="link", checkable=True, autoDefault=False)
            self.more.toggled.connect(self.show_description)
            self.description.fitted.connect(self.offer_more)
            right.addWidget(self.description)
            right.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)
            right.addSpacing(16)
        right.addWidget(self.notes)
        right.addSpacing(16)
        table = QGridLayout()
        table.setHorizontalSpacing(16)
        table.setVerticalSpacing(6)
        table.setColumnStretch(2, 1)
        for number, file in enumerate(book["files"]):
            note = " " + tr("(soubor chybí)") if file["missing"] else " " + tr("(nepodařilo se přečíst)") if file["error"] else ""
            cells = [label(file["format"].upper()), label(size_text(file["size"]), muted=True),
                     label(os.path.basename(file["path"]) + note, muted=True)]
            for column, cell in enumerate(cells):
                cell.setWordWrap(column == 2)
                table.addWidget(cell, number, column, Qt.AlignmentFlag.AlignTop if column == 2 else
                                Qt.AlignmentFlag.AlignTop | (Qt.AlignmentFlag.AlignRight if column else Qt.AlignmentFlag.AlignLeft))
            if file["error"]:
                cells[2].setToolTip(html.escape(explain(file["error"])))
        right.addLayout(table)
        right.addStretch()

        actions = QHBoxLayout()
        actions.setSpacing(8)
        if present:
            self.add_action(actions, tr("Ukázat ve složce"), lambda: show_in_folder(present[0]["path"]))
            self.add_action(actions, tr("Obnovit údaje ze souboru"), self.rescan)
        # Removing sits with the file actions, the whole row away from Close.
        if not present:
            self.add_action(actions, tr("Odebrat z katalogu"), self.forget)
        else:
            remove = icon_button("trash", tr("Smazat…"), "danger", "danger")
            if len(present) == 1:
                remove.clicked.connect(lambda: self.delete(present))
            else:
                menu = self.file_menu(present, lambda f: tr("Smazat jen {}…").format(f["format"].upper()), lambda f: self.delete([f]))
                menu.addSeparator()
                menu.addAction(tr("Smazat všechny formáty…")).triggered.connect(lambda: self.delete(present))
                remove.setMenu(menu)
            actions.addWidget(remove)
        actions.addStretch()
        self.add_action(actions, tr("Zavřít"), self.accept)

        top = QHBoxLayout()
        top.addLayout(left)
        top.setSpacing(24)
        top.addLayout(right, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(EDGE, EDGE, EDGE, EDGE)
        layout.setSpacing(EDGE)
        layout.addLayout(top, 1)
        layout.addLayout(actions)
        # Tab goes the way the eye does, not the way the widgets were created.
        order = [edit, self.title, self.author, self.status, *self.stars,
                 *([self.description, self.more] if book["description"] else []), self.notes]
        for before, after in zip(order, order[1:]):
            self.setTabOrder(before, after)
        self.finished.connect(self.save)

    def add_action(self, layout, text, action):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: action())
        layout.addWidget(button)

    def file_menu(self, files, name, action):
        menu = QMenu(self)
        for file in files:
            menu.addAction(name(file)).triggered.connect(lambda _=False, f=file: action(f))
        return menu

    def offer_more(self):
        self.more.setVisible(self.more.isChecked() or not self.description.fits)

    def show_description(self, on):
        self.more.setText(tr("Zkrátit popis") if on else tr("Celý popis"))
        if on:
            self.short_height = self.height()
        else:
            QTimer.singleShot(0, self, lambda: self.resize(self.width(), self.short_height))
        self.description.lines, self.description.clipped = (self.LONG, False) if on else (self.SHORT, True)
        self.description.verticalScrollBar().setValue(0)
        self.description.fit()

    def edit_names(self, on):
        # Hide before showing: both at once would make the dialog grow.
        for widget in (self.heading, self.byline) if on else (self.fields,):
            widget.hide()
        for widget in (self.fields,) if on else (self.heading, self.byline):
            widget.show()
        if on:
            self.title.setFocus()

    def rate(self, number):
        self.rating = 0 if number == self.rating else number
        show_stars(self.stars, self.rating)
        self.save()

    def save(self, *_):
        """Write only what changed; called on every edit and once more when the dialog closes."""
        self.timer.stop()
        now = {"title": self.title.text().strip(), "author": self.author.text().strip(), "rating": self.rating,
               "status": self.status.currentData(), "notes": self.notes.toPlainText()}
        changed = {k: v for k, v in now.items() if v != (self.book[k] or type(v)())}
        if not changed or self.book.get("gone"):
            return
        try:
            self.catalog.update(self.book["id"], **changed)
            self.book.update(changed)
            if changed.keys() & {"title", "author"}:  # an emptied field goes back to the name from the file
                fresh = next(b for b in self.catalog.books() if b["id"] == self.book["id"])
                self.book.update(title=fresh["title"], author=fresh["author"])
                self.title.setText(fresh["title"])
                self.author.setText(fresh["author"] or "")
                self.heading.setText(fresh["title"])
                self.byline.setText(fresh["author"] or tr("Neznámý autor"))
                self.setWindowTitle(fresh["title"])
        except Exception as error:
            self.window_.failed(tr("Změnu se nepodařilo uložit"), error)

    def open(self, file):
        self.save()
        # Another program can take seconds to appear, so say at once that the click has worked.
        text = self.opener.text()
        self.opener.setText(tr("Otevírám…"))
        self.opener.setEnabled(False)
        self.opener.repaint()
        self.window_.open_file(self.book, file, self)
        QTimer.singleShot(2500, self.opener, lambda: (self.opener.setText(text), self.opener.setEnabled(True)))

    def rescan(self):
        self.accept()
        self.window_.scan(force={f["id"] for f in self.book["files"]})

    def forget(self):
        yes = QMessageBox.StandardButton.Yes
        if message(self, tr("Odebrat z katalogu"), tr("Soubory knihy chybí. Odebrat ji i s hodnocením a poznámkou?"),
                   yes | QMessageBox.StandardButton.No, QMessageBox.Icon.Question) == yes:
            self.catalog.forget_files([f["id"] for f in self.book["files"]])
            self.book["gone"] = True
            self.accept()

    def delete(self, files):
        self.save()
        names = "\n".join(os.path.basename(f["path"]) for f in files)
        last = len(files) == len(self.book["files"])
        yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        forever = on_network(files[0]["path"])
        question = (tr("Knihovna je na síťovém disku a ten nemá Koš. Smazat soubory trvale? Nejde to vrátit.") if forever
                    else tr("Přesunout do Koše?"))
        if message(self, tr("Smazat trvale") if forever else tr("Přesunout do Koše"), f"{question}\n\n{names}"
                   + ("\n\n" + tr("Kniha zmizí z katalogu i s hodnocením a poznámkou.") if last else ""),
                   yes | no, QMessageBox.Icon.Warning if forever else QMessageBox.Icon.Question, no) != yes:
            return
        gone, problem = [], None
        for file in files:
            try:
                if not move_to_trash(file["path"]):
                    if not forever:
                        raise PermissionError(file["path"])
                    os.remove(file["path"])
                gone.append(file["id"])
            except OSError as error:
                problem = error
        self.catalog.forget_files(gone)
        if problem:
            message(self, tr("Soubor se nepodařilo smazat"), explain(problem), icon=QMessageBox.Icon.Warning)
        self.book["gone"] = last and len(gone) == len(files)
        self.accept()


def file_to_open(book, places):
    """The present file that was read last, or the best one; present files come first."""
    last = next(iter(places), None)
    return next((f for f in book["files"] if f["id"] == last and not f["missing"]), book["files"][0])


def open_name(file, started=False):
    if file["format"] in catalog.IN_APP:
        return (tr("Pokračovat v {}") if started else tr("Číst {}")).format(file["format"].upper())
    return tr("Otevřít {}").format(file["format"].upper())


def on_network(path):
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    return drive.startswith("\\\\") or ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4  # DRIVE_REMOTE


def move_to_trash(path):
    result = QFile.moveToTrash(path)
    return result[0] if isinstance(result, tuple) else bool(result)


def show_in_folder(path):
    # explorer.exe has its own quoting rules; Windows file names cannot contain a quote.
    subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')


# ── Settings ──────────────────────────────────────────────────────────────

class Settings(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle(tr("Nastavení"))
        self.resize(620, 0)
        self.catalog, self.window_ = window.catalog, window
        self.colors = {}
        self.form = form = QFormLayout()
        form.setHorizontalSpacing(20)
        form.setVerticalSpacing(10)

        self.group(tr("Knihovna"))
        self.library = QLineEdit(self.catalog.get("library") or "", readOnly=True, accessibleName=tr("Složka s knihami"))
        self.library.setPlaceholderText(tr("Zatím nevybraná"))
        form.addRow(tr("Složka s knihami"), self.row(self.library, self.button(tr("Vybrat…"), self.pick_library)))
        self.excluded = QPlainTextEdit("\n".join(self.catalog.get("excluded", [])), tabChangesFocus=True)
        self.excluded.setAccessibleName(tr("Vynechané složky"))
        self.excluded.setFixedHeight(68)
        form.addRow(tr("Vynechané složky"), self.explained(self.excluded, tr("Jeden název složky na řádek.")))
        self.levels = QSpinBox(minimum=0, maximum=9, specialValueText=tr("Automaticky"), value=self.catalog.get("levels", 0))
        self.levels.setFixedWidth(180)
        self.levels.setAccessibleName(tr("Úrovně kategorií"))
        form.addRow(tr("Úrovně kategorií"), self.explained(
            self.levels, tr("Automaticky: složka s jedinou knihou se neukáže jako kategorie.\n"
                         "Číslo: kolik úrovní složek pod knihovnou jsou kategorie.")))

        self.group(tr("Vzhled"))
        self.theme = QComboBox()
        self.theme.setFixedWidth(180)
        for value, name in (("system", tr("Podle Windows")), ("light", tr("Světlé")), ("dark", tr("Tmavé")),
                            *((f.name, f.stem) for f in theme_files(window.folder))):
            self.theme.addItem(name, value)
        self.theme.setCurrentIndex(max(0, self.theme.findData(self.catalog.get("theme", "system"))))
        self.theme.currentIndexChanged.connect(self.preview_theme)
        form.addRow(tr("Barvy aplikace"), self.theme)
        self.language = QComboBox(accessibleName=tr("Jazyk"))
        self.language.setFixedWidth(180)
        for value, name in (("system", tr("Podle Windows")), *languages().items()):
            self.language.addItem(name, value)
        self.language.setCurrentIndex(max(0, self.language.findData(self.catalog.get("language", "system"))))
        form.addRow(tr("Jazyk"), self.explained(self.language, tr("Změna se projeví po příštím spuštění.")))
        self.picture = QLineEdit(self.catalog.get("picture") or "", readOnly=True, accessibleName=tr("Obrázek za obálkami"))
        self.picture.setPlaceholderText(tr("Žádný"))
        pick, remove = self.button(tr("Vybrat…"), self.pick_picture), self.button(tr("Odebrat"), self.picture.clear)
        remove.setEnabled(bool(self.picture.text()))
        self.picture.textChanged.connect(lambda text: remove.setEnabled(bool(text)))
        self.picture.textChanged.connect(self.preview)
        form.addRow(tr("Obrázek za obálkami"), self.row(self.picture, pick, remove))
        for key, text, default in (("background", tr("Barva za obálkami"), colors["grid"]), ("text", tr("Barva textu karet"), colors["text"])):
            value = self.catalog.get(key)
            check, button = QCheckBox(tr("Vlastní")), QPushButton()
            check.setChecked(bool(value))
            check.setAccessibleName(tr("{}: vlastní").format(text))
            button.setAccessibleName(tr("{}: vybrat").format(text))
            button.setFixedWidth(104)
            self.colors[key] = [check, button, value, default]
            self.paint_button(key)
            button.clicked.connect(lambda _=False, k=key: self.pick_color(k))
            check.clicked.connect(lambda on, k=key: self.switch_color(k, on))
            line = self.row(check, button)
            line.addStretch()
            form.addRow(text, line)

        buttons = QDialogButtonBox()
        buttons.addButton(tr("Uložit"), QDialogButtonBox.ButtonRole.AcceptRole).setObjectName("primary")
        buttons.addButton(tr("Zrušit"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(EDGE, EDGE, EDGE, EDGE)
        layout.setSpacing(24)
        layout.addLayout(form)
        layout.addStretch()
        layout.addWidget(buttons)

    def group(self, name):
        heading = label(name)
        heading.setObjectName("group")
        heading.setContentsMargins(0, 18 if self.form.rowCount() else 0, 0, 2)
        self.form.addRow(heading)

    @staticmethod
    def explained(field, text):
        """The note belongs to its field, so it sits closer to it than the next field does."""
        layout = QVBoxLayout()
        layout.setSpacing(4)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.addWidget(field)
        layout.addWidget(label(text, muted=True))
        return layout

    @staticmethod
    def button(text, action):
        button = QPushButton(text)
        button.clicked.connect(lambda: action())
        return button

    @staticmethod
    def row(*widgets):
        layout = QHBoxLayout()
        layout.setSpacing(8)
        for widget in widgets:
            layout.addWidget(widget)
        return layout

    def pick_library(self):
        if folder := QFileDialog.getExistingDirectory(self, tr("Složka s knihami"), self.library.text()):
            self.library.setText(os.path.normpath(folder))

    def pick_picture(self):
        name, _ = QFileDialog.getOpenFileName(self, tr("Obrázek za obálkami"), self.picture.text(),
                                              tr("Obrázky") + " (*.jpg *.jpeg *.png *.webp *.bmp)")
        if name:
            self.picture.setText(os.path.normpath(name))

    def paint_button(self, key):
        _, button, _, default = self.colors[key]
        color = self.chosen(key) or default
        button.setText(color)
        swatch = QPixmap(16, 16)
        swatch.fill(QColor(color))
        button.setIcon(QIcon(swatch))

    def pick_color(self, key):
        check, _, own, default = self.colors[key]
        color = QColorDialog.getColor(QColor(own or default), self, tr("Barva"))
        if color.isValid():
            self.colors[key][2] = color.name()
            check.setChecked(True)
        elif not own:
            check.setChecked(False)
        self.paint_button(key)
        self.preview()

    def switch_color(self, key, on):
        if on and not self.colors[key][2]:
            self.pick_color(key)  # ticking alone would change nothing
        else:
            self.paint_button(key)
            self.preview()

    def chosen(self, key):
        check, _, own, _ = self.colors[key]
        return own if check.isChecked() else None

    def preview(self):
        self.window_.grid.customize(self.picture.text(), self.chosen("background"), self.chosen("text"))

    def preview_theme(self):
        self.window_.customize(self.theme.currentData())
        for key, name in (("background", "grid"), ("text", "text")):
            self.colors[key][3] = colors[name]
            self.paint_button(key)
        self.preview()

    def reject(self):
        self.window_.customize()  # take the preview back
        super().reject()

    def save(self):
        self.catalog.set("library", self.library.text() or None)
        self.catalog.set("excluded", [s.strip() for s in self.excluded.toPlainText().splitlines() if s.strip()])
        self.catalog.set("picture", self.picture.text() or None)
        self.catalog.set("levels", self.levels.value())
        self.catalog.set("theme", self.theme.currentData())
        self.catalog.set("language", self.language.currentData())
        for key in self.colors:
            self.catalog.set(key, self.chosen(key))
        self.accept()
