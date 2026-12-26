"""The main window. All data work lives in catalog.py."""
import datetime
import math
import os
import sys
import traceback

from PySide6.QtCore import (QAbstractTableModel, QCollator, QEasingCurve, QFileSystemWatcher, QItemSelectionModel,
                            QLocale, QLockFile, QModelIndex, QPoint, QPropertyAnimation, QRect, QRectF, QSize,
                            QT_TR_NOOP, QThread, QTimer, QUrl, Qt, Signal)
from PySide6.QtGui import (QActionGroup, QColor, QDesktopServices, QFont, QFontMetrics, QIcon, QKeySequence, QPainter,
                           QPainterPath, QPixmap, QPixmapCache, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QComboBox, QDialog, QFileDialog,
                               QGridLayout, QHBoxLayout, QHeaderView, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSplitter, QStackedWidget, QStyle, QStyleOptionViewItem,
                               QStyledItemDelegate, QTableView, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import catalog
from catalog import tr
from dialogs import ask_where, Detail, file_to_open, open_name, Settings, show_in_folder
from reader import Reader
from theme import apply_theme, colors, DARK, HERE, icon, icon_button, load_fonts, SERIF
from widgets import (animations_enabled, cover_pixmap, draw_progress, EDGE, explain, folded, label, message, run,
                     scaled_cover, set_language, show_painted, size_text, stars, STATUS_NAMES, status_text)

BADGES = {"epub": ("#dcfce7", "#166534"), "pdf": ("#fee2e2", "#991b1b"), "mobi": ("#dbeafe", "#1e40af"),
          "docx": ("#ede9fe", "#5b21b6")}
KINDLE_BADGE = ("#fef3c7", "#92400e")
SETTLE_MS = 3000  # wait for copying to finish before looking at a changed folder
# Texts up here are only marked for translation, tr() is called where they are shown.
# key: (name, ascending, descending, start with descending)
SORTS = {"title": (QT_TR_NOOP("Název"), QT_TR_NOOP("A–Z"), QT_TR_NOOP("Z–A"), False),
         "author": (QT_TR_NOOP("Autor"), QT_TR_NOOP("A–Z"), QT_TR_NOOP("Z–A"), False),
         "year": (QT_TR_NOOP("Rok"), QT_TR_NOOP("od nejstarších"), QT_TR_NOOP("od nejnovějších"), True),
         "rating": (QT_TR_NOOP("Hodnocení"), QT_TR_NOOP("od nejnižšího"), QT_TR_NOOP("od nejvyššího"), True),
         "size": (QT_TR_NOOP("Velikost"), QT_TR_NOOP("od nejmenších"), QT_TR_NOOP("od největších"), True),
         "added": (QT_TR_NOOP("Přidáno"), QT_TR_NOOP("od nejstarších"), QT_TR_NOOP("od nejnovějších"), True)}
COLUMNS = [(QT_TR_NOOP("Název"), "title"), (QT_TR_NOOP("Autor"), "author"), (QT_TR_NOOP("Rok"), "year"),
           (QT_TR_NOOP("Formáty"), None), (QT_TR_NOOP("Stav"), None), (QT_TR_NOOP("Kategorie"), None),
           (QT_TR_NOOP("Velikost"), "size"), (QT_TR_NOOP("Hodnocení"), "rating")]

NUMERIC = ("year", "size")
SHORTCUTS = QT_TR_NOOP("""Knihovna
Ctrl+F\tHledat
F5\tNačíst knihovnu
Ctrl+,\tNastavení
Enter\tPodrobnosti knihy
Ctrl+Enter\tČíst knihu
Ctrl nebo Shift + klik\tVybrat více knih
Ctrl+A\tVybrat všechny knihy
Pravé tlačítko\tNabídka pro vybrané knihy
Ve čtečce
Ctrl+F\tHledat v knize
F3, Shift+F3\tDalší a předchozí výskyt
← a →\tPředchozí a další část
Alt+←\tZpět z odkazu, obsahu nebo hledání
Ctrl++, Ctrl+−, Ctrl+0\tVelikost písma""")


# ── Book list ─────────────────────────────────────────────────────────────

class Books(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows = []

    def show(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return tr(COLUMNS[section][0])
        if role == Qt.ItemDataRole.TextAlignmentRole and orientation == Qt.Orientation.Horizontal:
            side = Qt.AlignmentFlag.AlignRight if COLUMNS[section][1] in NUMERIC else Qt.AlignmentFlag.AlignLeft
            return side | Qt.AlignmentFlag.AlignVCenter

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        book = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return [book["title"] + (" " + tr("(chybí)") if book["missing"] else ""), book["author"] or "", str(book["year"] or ""),
                    ", ".join(book["formats"]).upper(), tr(STATUS_NAMES[book["status"]]) if book["status"] != "unread" else "",
                    book["category"].replace(os.sep, " / "),
                    size_text(book["size"]), stars(book["rating"])][index.column()]
        if role == Qt.ItemDataRole.TextAlignmentRole and COLUMNS[index.column()][1] in NUMERIC:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        if role == Qt.ItemDataRole.ForegroundRole and COLUMNS[index.column()][1] == "rating":
            return QColor(colors["star" if book["rating"] else "muted"])
        if role == Qt.ItemDataRole.AccessibleTextRole and index.column() == 0:  # stands for the whole card
            return ", ".join([book["title"], book["author"] or tr("neznámý autor"), *book["formats"],
                              tr("soubor chybí") if book["missing"] else status_text(book),
                              tr("hodnocení {} z 5").format(book["rating"]) if book["rating"] else tr("bez hodnocení")])


def card_cover(book, size, ratio):
    """The whole cover in front of its own blurred enlargement, which fills what the cover leaves free."""
    key, result = f"{book['cover_key']}-card-{ratio}", QPixmap()
    if not book["cover"] or QPixmapCache.find(key, result):
        return result if book["cover"] else None
    if not (cover := scaled_cover(book, size, ratio)):
        return None
    smooth = Qt.TransformationMode.SmoothTransformation
    back = QPixmap(cover)
    back.setDevicePixelRatio(1)  # it is blurred anyway
    back = back.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, smooth)
    back = back.copy(QRect(QPoint((back.width() - size.width()) // 2, (back.height() - size.height()) // 2), size))
    for part in (4, 16, 8, 4, 2, 1):  # shrinking and enlarging in steps is a cheap blur
        back = back.scaled(size / part, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
    result = QPixmap(math.ceil(size.width() * ratio), math.ceil(size.height() * ratio))
    result.setDevicePixelRatio(ratio)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    top = QPainterPath()  # rounded like the card, but only at the top
    top.addRoundedRect(QRectF(0, 0, size.width(), size.height() + 20), 9, 9)
    painter.setClipPath(top)
    painter.drawPixmap(QRect(QPoint(0, 0), size), back)
    painter.fillRect(QRect(QPoint(0, 0), size), QColor(0, 0, 0, 50))  # keeps the edge of the cover visible
    shown = cover.deviceIndependentSize().toSize()
    painter.drawPixmap((size.width() - shown.width()) // 2, (size.height() - shown.height()) // 2, cover)
    painter.end()
    QPixmapCache.insert(key, result)
    return result


class CardDelegate(QStyledItemDelegate):
    CARD = QSize(174, 346)
    GAP = 16
    text_color = None

    def sizeHint(self, option, index):
        return self.CARD + QSize(self.GAP, self.GAP)

    def paint(self, painter, option, index):
        book = index.model().rows[index.row()]
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRect(QPoint(0, 0), self.CARD)
        card.moveCenter(option.rect.center() + QPoint(self.GAP // 2 - 2, 0))  # the free space is on the left, as wide as a gap
        selected = option.state & QStyle.StateFlag.State_Selected
        focused = option.state & QStyle.StateFlag.State_HasFocus
        hover = option.state & QStyle.StateFlag.State_MouseOver
        painter.setPen(QColor(colors["accent" if focused or hover or selected else "border"]))
        painter.setBrush(QColor(colors["selected" if selected else "card"]))
        painter.drawRoundedRect(card, 10, 10)

        area = QRect(card.left() + 1, card.top() + 1, card.width() - 2, 226)
        if book["missing"]:
            painter.setOpacity(0.4)
        if pixmap := card_cover(book, area.size(), painter.device().devicePixelRatioF()):
            painter.drawPixmap(area.topLeft(), pixmap)
        else:
            painter.fillRect(area.adjusted(0, 8, 0, 0), QColor(colors["blank"]))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors["blank"]))
            painter.drawRoundedRect(area, 9, 9)
            painter.setPen(QColor("white"))
            letter = QFont(SERIF[0])
            letter.setPixelSize(48)
            letter.setWeight(QFont.Weight.Bold)
            painter.setFont(letter)
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, book["title"][:1].upper())
        painter.setOpacity(1)

        if book["missing"]:
            self.badge(painter, area.right() - 5, area.bottom() - 24, tr("Soubor chybí"), "#991b1b", "#ffffff")
        elif book["status"] != "unread":
            self.badge(painter, area.right() - 5, area.bottom() - 24, tr(STATUS_NAMES[book["status"]]), colors["primary"], "#ffffff")
        if book["progress"] and not book["missing"]:
            draw_progress(painter, QRect(area.left(), area.bottom() - 3, area.width(), 4), book, QColor(0, 0, 0, 170), DARK["accent"])

        text = QRect(card.left() + 10, area.bottom() + 8, card.width() - 20, 36)
        color = QColor(self.text_color or colors["text"])
        title_font, small_font = QFont("Segoe UI"), QFont("Segoe UI")
        title_font.setPixelSize(13)
        title_font.setWeight(QFont.Weight.DemiBold)
        small_font.setPixelSize(12)
        self.two_lines(painter, text, title_font, color, book["title"])
        faded = QColor(color)
        faded.setAlpha(190)
        painter.setFont(small_font)
        painter.setPen(faded)
        metrics = QFontMetrics(small_font)
        line = QRect(text.left(), text.bottom() + 4, text.width(), 17)
        painter.drawText(line, Qt.AlignmentFlag.AlignLeft,
                         metrics.elidedText(book["author"] or tr("Neznámý autor"), Qt.TextElideMode.ElideRight, line.width()))
        line.translate(0, 19)
        painter.drawText(line, Qt.AlignmentFlag.AlignLeft, str(book["year"] or ""))
        if book["rating"]:
            painter.setPen(QColor(colors["star"]))
        painter.drawText(line, Qt.AlignmentFlag.AlignRight, stars(book["rating"]))
        x = text.left()
        for fmt in book["formats"]:
            width = self.badge_width(fmt.upper())
            self.badge(painter, x + width, line.bottom() + 5, fmt.upper(), *BADGES.get(fmt, KINDLE_BADGE))
            x += width + 4
        painter.restore()

    @staticmethod
    def two_lines(painter, rect, font, color, text):
        metrics = QFontMetrics(font)
        first, words = "", text.split()
        while words and metrics.horizontalAdvance(f"{first} {words[0]}".strip()) <= rect.width():
            first = f"{first} {words.pop(0)}".strip()
        if not first:
            first, words = metrics.elidedText(text, Qt.TextElideMode.ElideRight, rect.width()), []
        rest = metrics.elidedText(" ".join(words), Qt.TextElideMode.ElideRight, rect.width())
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignLeft, f"{first}\n{rest}")

    @staticmethod
    def badge_font():
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        font.setBold(True)
        return font

    def badge_width(self, text):
        return QFontMetrics(self.badge_font()).horizontalAdvance(text) + 12

    def badge(self, painter, right, top, text, background, foreground):
        width = self.badge_width(text)
        rect = QRect(right - width, top, width, 18)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(background))
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(QColor(foreground))
        painter.setFont(self.badge_font())
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


class RowDelegate(QStyledItemDelegate):
    """The list: a small cover next to the title, a progress bar under the status."""
    COVER = QSize(36, 48)

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.column() == 0:
            book = index.model().rows[index.row()]
            pixmap = cover_pixmap(book, self.COVER, option.widget.devicePixelRatioF())
            if not pixmap:
                pixmap = QPixmap(self.COVER)
                pixmap.fill(QColor(colors["blank"]))
            option.font.setWeight(QFont.Weight.DemiBold)
            option.features |= QStyleOptionViewItem.ViewItemFeature.HasDecoration
            option.icon = QIcon(pixmap)
            option.decorationSize = self.COVER + QSize(10, 0)  # some room before the title

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        book = index.model().rows[index.row()]
        if COLUMNS[index.column()][0] == "Stav" and book["progress"]:
            area = option.rect
            draw_progress(painter, QRect(area.left() + 13, area.center().y() + 13, area.width() - 30, 4), book,
                          QColor(colors["border"]), colors["accent"])


class CountDelegate(QStyledItemDelegate):
    """Turns "Name  (12)" into a name and a right-aligned number; a long name is shortened, never the number."""

    def paint(self, painter, option, index):
        self.initStyleOption(option, index)
        name, _, count = option.text.rpartition("  (")
        count, metrics, style = count.rstrip(")"), option.fontMetrics, option.widget.style()
        room = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, option.widget).adjusted(0, 0, -6, 0)
        room.setRight(option.rect.right() - 8)
        option.text = metrics.elidedText(name, Qt.TextElideMode.ElideRight, room.width() - metrics.horizontalAdvance(count) - 10)
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        painter.setFont(option.font)
        painter.setPen(QColor(colors["accent" if option.state & QStyle.StateFlag.State_Selected else "muted"]))
        painter.drawText(room, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, count)


class Table(QTableView):
    ROW = 60

    def resizeEvent(self, event):
        # The title needs the room more than what the toolbar and the category tree show as well.
        for name, width in (("Velikost", 1110), ("Kategorie", 1025)):
            self.setColumnHidden([c[0] for c in COLUMNS].index(name), self.viewport().width() < width)
        super().resizeEvent(event)


class RightMenu(QMenu):
    """A menu of a button at the right edge. It opens to the left, so that it stays inside the window."""
    def showEvent(self, event):
        super().showEvent(event)
        button = self.parentWidget()
        left = button.mapToGlobal(QPoint(button.width() - self.width(), 0)).x()
        self.move(max(left, button.screen().availableGeometry().left()), self.y())


class Grid(QListView):
    LINE = 40  # pixels; Windows scrolls three lines per notch

    def __init__(self):
        super().__init__(objectName="grid")
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.cards = CardDelegate(self)
        self.setItemDelegate(self.cards)
        self.picture = QPixmap()
        self.scaled = QPixmap()
        self.glide = QPropertyAnimation(self.verticalScrollBar(), b"value", self, duration=180)
        self.glide.setEasingCurve(QEasingCurve.Type.OutCubic)

    def updateGeometries(self):
        super().updateGeometries()
        self.verticalScrollBar().setSingleStep(self.LINE)  # Qt would use the height of a whole card

    def wheelEvent(self, event):
        """A third of a card per notch, and gliding there, so that the eye can follow."""
        turn, bar = event.angleDelta().y(), self.verticalScrollBar()
        if not turn or not animations_enabled():
            super().wheelEvent(event)
            return
        gliding = self.glide.state() == QPropertyAnimation.State.Running
        notch = min(QApplication.wheelScrollLines() * self.LINE, bar.pageStep())
        target = (self.glide.endValue() if gliding else bar.value()) - round(turn / 120 * notch)
        self.glide.stop()
        self.glide.setStartValue(bar.value())
        self.glide.setEndValue(max(bar.minimum(), min(bar.maximum(), target)))
        self.glide.start()
        event.accept()

    def customize(self, picture, background, text):
        self.picture = QPixmap(picture) if picture else QPixmap()
        self.scaled = QPixmap()
        self.cards.text_color = text
        color = QColor(background or "")
        self.setStyleSheet(f"QListView#grid {{ background: {color.name()}; }}" if color.isValid() else "")
        self.viewport().update()

    def paintEvent(self, event):
        if not self.picture.isNull():
            ratio = self.devicePixelRatioF()
            size = self.viewport().size() * ratio
            if self.scaled.isNull() or self.scaled.size() != size or self.scaled.devicePixelRatio() != ratio:
                big = self.picture.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                          Qt.TransformationMode.SmoothTransformation)
                self.scaled = big.copy(QRect(QPoint((big.width() - size.width()) // 2,
                                                    (big.height() - size.height()) // 2), size))
                self.scaled.setDevicePixelRatio(ratio)
            painter = QPainter(self.viewport())
            painter.drawPixmap(0, 0, self.scaled)
            painter.end()
        super().paintEvent(event)

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if not self.picture.isNull():
            self.viewport().update()  # the picture stays still while the cards move


# ── Main window ───────────────────────────────────────────────────────────

class Scan(QThread):
    progress = Signal(int, int)
    done = Signal(object, object)  # result, error

    def __init__(self, folder, force):
        super().__init__()
        self.folder, self.force = folder, force

    def run(self):
        try:
            data = catalog.Catalog(self.folder)
            try:
                result = data.scan(self.progress.emit, self.isInterruptionRequested, self.force)
            finally:
                data.close()
            self.done.emit(result, None)
        except Exception as error:
            self.done.emit(None, error)


class Window(QMainWindow):
    def __init__(self, folder, warning=None):
        super().__init__()
        self.folder = folder
        self.catalog = catalog.Catalog(folder)
        set_language(self.catalog.get("language", "system"))
        self.setWindowTitle("Book Catalog")
        self.setWindowIcon(QIcon(str(HERE / "assets" / "icon.png")))
        self.resize(1400, 900)
        self.setMinimumSize(900, 600)
        self.books, self.thread_, self.again, self.retries, self.readers = [], None, False, 0, set()
        self.forced = set()  # files to read again although they have not changed
        self.replaced = set()  # files that have changed and may still be open in a reader
        self.collator = QCollator(QLocale())
        self.collator.setNumericMode(True)
        self.collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.changing_theme, self.folder_items, self.closed = False, {}, False
        self.model = Books()
        load_fonts()
        self.build()
        self.watcher = QFileSystemWatcher(self)
        self.to_watch = []
        self.settle = QTimer(self, singleShot=True)
        self.watcher.directoryChanged.connect(lambda _: self.settle.start(SETTLE_MS))
        self.settle.timeout.connect(self.scan)
        self.late = QTimer(self, singleShot=True, interval=SETTLE_MS)  # changes that wait for a dialog to close
        self.late.timeout.connect(self.show_changes)
        self.customize()
        self.restore_view()
        QApplication.styleHints().colorSchemeChanged.connect(self.system_theme_changed)
        self.reload()
        if warning:
            QTimer.singleShot(0, lambda: message(self, tr("Katalog"), warning, icon=QMessageBox.Icon.Warning))
        if self.catalog.get("library"):
            self.settle.start(0)

    def build(self):
        self.search = QLineEdit(placeholderText=tr("Hledat název, autora, sérii…"), clearButtonEnabled=True)
        self.search.setAccessibleName(tr("Hledat"))
        self.search.setToolTip(tr("Hledat (Ctrl+F)"))
        self.search.textChanged.connect(self.filter)
        QShortcut(QKeySequence.StandardKey.Find, self, self.search.setFocus)
        self.status = QComboBox(accessibleName=tr("Stav"))
        self.status.addItem(tr("Všechny stavy"), None)
        for key, name in STATUS_NAMES.items():
            self.status.addItem(tr(name), key)
        self.status.currentIndexChanged.connect(self.filter)
        self.sort = QPushButton(objectName="menu", toolTip=tr("Řazení knih"))
        self.sort_menu = QMenu(self.sort)
        self.sort_menu.aboutToShow.connect(self.fill_sort_menu)
        self.sort.setMenu(self.sort_menu)
        self.sort_key, self.descending = "title", False
        self.as_grid = icon_button("grid", tr("Zobrazit obálky"), "left", checkable=True)
        self.as_list = icon_button("list", tr("Zobrazit seznam"), "right", checkable=True)
        self.as_grid.setChecked(True)
        views = QButtonGroup(self)
        switch = QHBoxLayout()
        switch.setSpacing(0)
        for button in (self.as_grid, self.as_list):
            views.addButton(button)
            switch.addWidget(button)
        self.as_list.toggled.connect(lambda: self.filter())
        self.more = more = icon_button("menu", tr("Nabídka"))
        menu = RightMenu(more)
        self.rescan = menu.addAction(tr("Načíst knihovnu"))
        self.rescan.setShortcut(QKeySequence("F5"))
        self.rescan.triggered.connect(lambda: self.scan())
        self.addAction(self.rescan)  # the shortcut must work with the menu closed
        menu.addSeparator()
        menu.addAction(tr("Export do CSV (Excel)…")).triggered.connect(lambda: self.export("csv"))
        menu.addAction(tr("Export do JSON…")).triggered.connect(lambda: self.export("json"))
        menu.addSeparator()
        menu.addAction(tr("Klávesové zkratky")).triggered.connect(self.show_shortcuts)
        settings = menu.addAction(tr("Nastavení…"))
        settings.setShortcut(QKeySequence("Ctrl+,"))
        settings.triggered.connect(self.settings)
        self.addAction(settings)
        more.setMenu(menu)
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 10, 12, 10)
        bar.setSpacing(8)
        self.search.setMaximumWidth(560)
        # Left: which books. Right: how they are shown, then the application itself.
        bar.addWidget(self.search, 100)
        bar.addWidget(self.status)
        bar.addStretch(1)
        bar.addWidget(self.sort)
        bar.addLayout(switch)
        bar.addSpacing(12)
        bar.addWidget(more)
        self.setTabOrder(self.as_list, more)

        self.folders, self.formats = QTreeWidget(accessibleName=tr("Kategorie")), QListWidget(accessibleName=tr("Formáty"))
        self.folders.setHeaderHidden(True)
        self.folders.setIndentation(14)
        side = QWidget()
        column = QVBoxLayout(side)
        column.setContentsMargins(8, 4, 8, 8)
        for title, box, stretch in ((tr("Kategorie"), self.folders, 1), (tr("Formáty"), self.formats, 0)):
            heading = label(title)
            heading.setObjectName("section")
            column.addWidget(heading)
            column.addWidget(box, stretch)
            box.setItemDelegate(CountDelegate(box))
            box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            box.currentItemChanged.connect(self.filter)

        self.grid = Grid()
        self.grid.setModel(self.model)
        self.grid.clicked.connect(self.clicked)
        self.table = Table()
        self.table.setItemDelegate(RowDelegate(self.table))
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(Table.ROW)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.verticalScrollBar().setSingleStep(Table.ROW // 3)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSortIndicatorShown(True)
        self.table.horizontalHeader().sectionClicked.connect(self.sort_by_column)
        for column_index, width in ((1, 180), (2, 60), (3, 130), (4, 120), (5, 170), (6, 85), (7, 105)):
            self.table.setColumnWidth(column_index, width)
        self.table.clicked.connect(self.clicked)
        for view in (self.grid, self.table):
            view.setAccessibleName(tr("Knihy"))
            view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            view.customContextMenuRequested.connect(lambda at, v=view: self.show_menu(v, at))
            view.selectionModel().selectionChanged.connect(self.show_count)
            QShortcut(QKeySequence("Ctrl+Return"), view, lambda v=view: self.read(v.currentIndex()),
                      context=Qt.ShortcutContext.WidgetShortcut)
            for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                QShortcut(QKeySequence(key), view, lambda v=view: self.detail(v.currentIndex()),
                          context=Qt.ShortcutContext.WidgetShortcut)

        self.empty = label("", muted=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.choose = QPushButton(tr("Vybrat složku s knihami…"), objectName="primary")
        self.choose.clicked.connect(self.choose_library)
        self.clear = QPushButton(tr("Zrušit filtry"), objectName="primary")
        self.clear.clicked.connect(self.clear_filters)
        blank = QWidget()
        middle = QVBoxLayout(blank)
        middle.addStretch()
        middle.addWidget(self.empty)
        middle.addWidget(self.choose, 0, Qt.AlignmentFlag.AlignCenter)
        middle.addWidget(self.clear, 0, Qt.AlignmentFlag.AlignCenter)
        middle.addStretch()
        self.pages = QStackedWidget()
        for page in (blank, self.grid, self.table):
            self.pages.addWidget(page)

        self.splitter = splitter = QSplitter()
        splitter.addWidget(side)
        splitter.addWidget(self.pages)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([220, 1180])
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(bar)
        layout.addWidget(splitter, 1)
        self.setCentralWidget(body)
        self.count = label()
        self.count.setWordWrap(False)
        self.problems = QPushButton()
        self.problems.clicked.connect(self.show_problems)
        self.bar = QProgressBar(maximumWidth=260)
        self.bar.hide()
        for widget in (self.bar, self.problems, self.count):
            self.statusBar().addPermanentWidget(widget)

    # ── Showing ──
    def failed(self, what, error):
        message(self, tr("Chyba"), f"{what}.\n\n{explain(error)}", icon=QMessageBox.Icon.Warning)

    def restore_view(self):
        view = self.catalog.get("view", {})
        self.as_list.setChecked(view.get("list", False))
        self.set_sort(view.get("sort") if view.get("sort") in SORTS else "title", view.get("descending", False))
        if "geometry" in view:
            self.restoreGeometry(bytes.fromhex(view["geometry"]))  # Qt moves it back when the screen is gone
            self.splitter.setSizes(view["splitter"])

    def customize(self, theme=None):
        """theme: one that is only being tried out in the settings."""
        self.theme = theme or self.catalog.get("theme", "system")
        apply_theme(self.theme, self.folder)
        for reader in self.readers:
            reader.recolor()
        for button, name in ((self.as_grid, "grid"), (self.as_list, "list"), (self.more, "menu")):
            button.setIcon(icon(name))
        self.grid.customize(self.catalog.get("picture"), self.catalog.get("background"), self.catalog.get("text"))

    def system_theme_changed(self):
        if self.theme == "system" and not self.changing_theme:
            self.changing_theme = True  # applying the theme sends the same signal again
            self.customize(self.theme)
            self.changing_theme = False

    def reload(self):
        views = [(view, view.currentIndex().row(), {i.row() for i in view.selectedIndexes()}, view.verticalScrollBar().value())
                 for view in (self.grid, self.table)]
        old = self.model.rows
        self.books = self.catalog.books()
        for book in self.books:
            book["search"] = folded(" ".join(filter(None, (book["title"], book["author"], book["series"]))))
            book["title_key"] = self.collator.sortKey(book["title"])
            book["author_key"] = self.collator.sortKey(catalog.author_sort(book["author"]))
        self.show_folders()
        self.show_formats()
        errors = sum(bool(f["error"]) and not f["missing"] for b in self.books for f in b["files"])
        self.problems.setText(tr("Nečitelné soubory: {}").format(errors))
        self.problems.setVisible(errors > 0)
        self.filter()
        rows, ids = {b["id"]: i for i, b in enumerate(self.model.rows)}, {b["id"] for b in self.books}
        for view, row, selected, scroll in views:
            chosen = {rows[old[i]["id"]] for i in selected if old[i]["id"] in rows}
            # A deleted book leaves the selection on its neighbour.
            if row >= 0:
                row = rows.get(old[row]["id"], -1 if old[row]["id"] in ids else min(row, len(rows) - 1))
                view.setCurrentIndex(self.model.index(row, 0))
            for i in chosen:
                view.selectionModel().select(self.model.index(i, 0), QItemSelectionModel.SelectionFlag.Select
                                             | QItemSelectionModel.SelectionFlag.Rows)
            view.verticalScrollBar().setValue(scroll)

    @staticmethod
    def count_categories(books):
        """Number of books in every category, subfolders included. None stands for all books."""
        counts = {None: len(books)}
        for book in books:
            path = book["category"]
            counts[path] = counts.get(path, 0) + 1
            while path := os.path.dirname(path):
                counts[path] = counts.get(path, 0) + 1
        return counts

    def show_folders(self):
        """Tree of categories. Each item holds its folder path; None stands for all books."""
        tree, role = self.folders, Qt.ItemDataRole.UserRole
        chosen = tree.currentItem().data(0, role) if tree.currentItem() else None
        items = {}
        opened = {path for path, item in self.folder_items.items() if item.isExpanded()}
        paths = {path for path, _ in self.count_categories(self.books).items() if path}
        loose = any(not b["category"] for b in self.books)
        tree.blockSignals(True)
        self.folder_items = {}  # before clear(), which deletes the items
        tree.clear()
        order = lambda path: [self.collator.sortKey(part) for part in path.split(os.sep)]
        for path in [None, *sorted(paths, key=order), *([""] if loose else [])]:
            name = {None: tr("Všechny knihy"), "": tr("Bez kategorie")}.get(path) or os.path.basename(path)
            item = items[path] = QTreeWidgetItem([name])
            item.setData(0, role, path)
            item.setData(0, role + 1, name)
            parent = items.get(os.path.dirname(path)) if path and os.path.dirname(path) else None
            parent.addChild(item) if parent else tree.addTopLevelItem(item)
        for path in opened & items.keys():
            items[path].setExpanded(True)
        tree.setCurrentItem(items.get(chosen, items[None]))
        self.folder_items = items
        tree.blockSignals(False)

    def show_formats(self):
        box, role = self.formats, Qt.ItemDataRole.UserRole
        chosen = box.currentItem().data(role) if box.currentItem() else None
        formats = [f for b in self.books for f in b["formats"]]
        box.blockSignals(True)
        box.clear()
        for value in [None, *(f for f in catalog.ORDER if f in formats)]:
            item = QListWidgetItem(value.upper() if value else tr("Všechny formáty"))
            item.setData(role, value)
            box.addItem(item)
            if value is None or value == chosen:
                box.setCurrentItem(item)
        box.setFixedHeight(box.sizeHintForRow(0) * box.count() + 2 * box.frameWidth())  # the categories get the rest
        box.blockSignals(False)

    def filter(self, *_):
        words = folded(self.search.text()).split()
        folder = self.folders.currentItem().data(0, Qt.ItemDataRole.UserRole) if self.folders.currentItem() else None
        fmt = self.formats.currentItem().data(Qt.ItemDataRole.UserRole) if self.formats.currentItem() else None
        status, sort = self.status.currentData(), self.sort_key
        found = [b for b in self.books if (status is None or b["status"] == status) and all(w in b["search"] for w in words)]
        in_folder = [b for b in found if folder is None or b["category"] == folder
                     or folder and b["category"].startswith(folder + os.sep)]
        in_format = [b for b in found if fmt is None or fmt in b["formats"]]
        rows = [b for b in in_folder if fmt is None or fmt in b["formats"]]
        # Each list counts what choosing its item would show, so it leaves its own choice out.
        counts = self.count_categories(in_format)
        for path, item in self.folder_items.items():
            item.setText(0, f"{item.data(0, Qt.ItemDataRole.UserRole + 1)}  ({counts.get(path, 0)})")
        for item in map(self.formats.item, range(self.formats.count())):
            value = item.data(Qt.ItemDataRole.UserRole)
            number = len(in_folder) if value is None else sum(value in b["formats"] for b in in_folder)
            item.setText((value.upper() if value else tr("Všechny formáty")) + f"  ({number})")
        rows.sort(key=lambda b: b["title_key"])
        if sort != "title":
            key = {"author": "author_key"}.get(sort, sort)
            # Books without the value always go last.
            known = [b for b in rows if b[sort]]
            known.sort(key=lambda b: b[key], reverse=self.descending)
            rows = known + [b for b in rows if not b[sort]]
        elif self.descending:
            rows.reverse()
        self.model.show(rows)
        self.show_count()
        library = self.catalog.get("library")
        nothing = {"reading": tr("Teď nemáte nic rozečteného."), "unread": tr("Nezbývá žádná nepřečtená kniha."),
                   "read": tr("Zatím tu není žádná přečtená kniha.")}.get(status)
        if any(b["status"] == status for b in self.books):
            nothing = None  # another filter hides them
        self.empty.setText((nothing or tr("Žádná kniha neodpovídá filtru.")) if self.books else
                           tr("V této složce zatím nejsou žádné knihy.") if library else tr("Vyberte složku, ve které máte knihy."))
        self.choose.setVisible(not self.books)
        self.clear.setVisible(bool(self.books))
        self.pages.setCurrentIndex(0 if not rows else 2 if self.as_list.isChecked() else 1)

    def show_count(self, *_):
        shown, chosen = len(self.model.rows), len(self.selected(self.view()))
        self.count.setText((tr("Knih: {}").format(shown) if shown == len(self.books) else
                            tr("Knih: {} z {}").format(shown, len(self.books)))
                           + (" · " + tr("Vybráno: {}").format(chosen) if chosen > 1 else ""))

    def clear_filters(self):
        self.search.clear()
        self.status.setCurrentIndex(0)
        self.folders.setCurrentItem(self.folder_items[None])
        self.formats.setCurrentRow(0)
        self.search.setFocus()

    def view(self):
        return self.table if self.as_list.isChecked() else self.grid

    def selected(self, view):
        return [self.model.rows[row] for row in sorted({i.row() for i in view.selectedIndexes()})]

    def sort_by_column(self, column):
        key = COLUMNS[column][1]
        if key is None:
            return
        self.set_sort(key, not self.descending if key == self.sort_key else None)

    def set_sort(self, key, descending=None):
        """Without a direction, use the one people usually want: newest, best or biggest first."""
        self.sort_key, self.descending = key, SORTS[key][3] if descending is None else descending
        text = f"{tr(SORTS[key][0])}: {tr(SORTS[key][1 + self.descending])}"
        self.sort.setText(text)
        self.sort.setAccessibleName(tr("Řazení, {}").format(text))
        column = next((i for i, c in enumerate(COLUMNS) if c[1] == key), -1)
        self.table.horizontalHeader().setSortIndicator(
            column, Qt.SortOrder.DescendingOrder if self.descending else Qt.SortOrder.AscendingOrder)
        self.filter()

    def fill_sort_menu(self):
        self.sort_menu.clear()
        choices = [[(tr(name), key == self.sort_key, key, None) for key, (name, *_) in SORTS.items()],
                   [(text[:1].upper() + text[1:], down == self.descending, self.sort_key, down)
                    for down in (False, True) for text in [tr(SORTS[self.sort_key][1 + down])]]]
        for section in choices:
            group = QActionGroup(self.sort_menu)
            for name, chosen, key, down in section:
                action = self.sort_menu.addAction(name)
                action.setCheckable(True)
                action.setChecked(chosen)
                group.addAction(action)
                action.triggered.connect(lambda _=False, k=key, d=down: self.set_sort(k, d))
            self.sort_menu.addSeparator()

    # ── Actions ──
    def clicked(self, index):
        # Ctrl and Shift only select.
        if not QApplication.keyboardModifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self.detail(index)

    def read(self, index):
        if index.isValid():
            book = self.model.rows[index.row()]
            self.open_file(book, file_to_open(book, self.catalog.places(book["id"])), self)
            self.reload()

    def show_menu(self, view, at):
        books = self.selected(view)
        if not books:
            return
        menu, ids = QMenu(self), [b["id"] for b in books]
        if len(books) == 1:
            book = books[0]  # not its row: a scan may refresh the list while the menu is open
            places = self.catalog.places(book["id"])
            for file in book["files"]:
                if not file["missing"]:
                    menu.addAction(open_name(file, file["id"] in places)).triggered.connect(
                        lambda _=False, f=file: (self.open_file(book, f, self), self.reload()))
            menu.addAction(tr("Podrobnosti")).triggered.connect(lambda: self.show_detail(book))
            if not book["missing"]:
                menu.addAction(tr("Ukázat ve složce")).triggered.connect(lambda: show_in_folder(book["files"][0]["path"]))
            menu.addSeparator()
        states = menu.addMenu(tr("Stav") if len(books) == 1 else tr("Stav pro {} knih").format(len(books)))
        for key, name in STATUS_NAMES.items():
            states.addAction(tr(name)).triggered.connect(lambda _=False, k=key: self.change(ids, status=k))
        ratings = menu.addMenu(tr("Hodnocení") if len(books) == 1 else tr("Hodnocení pro {} knih").format(len(books)))
        for number in range(5, -1, -1):
            ratings.addAction(stars(number) + "  " + tr("{} z 5").format(number) if number else tr("Bez hodnocení")).triggered.connect(
                lambda _=False, n=number: self.change(ids, rating=n))
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(view.viewport().mapToGlobal(at))

    def change(self, ids, **values):
        try:
            self.catalog.update(*ids, **values)
        except Exception as error:
            self.failed(tr("Změnu se nepodařilo uložit"), error)
        else:
            self.statusBar().showMessage(tr("Změněno knih: {}").format(len(ids)), 5000)
        self.reload()

    def show_shortcuts(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Klávesové zkratky"))
        grid = QGridLayout(dialog)
        grid.setSpacing(0)
        grid.setContentsMargins(EDGE, 4, EDGE, EDGE)
        for row, line in enumerate(tr(SHORTCUTS).splitlines()):
            keys, _, what = line.partition("\t")
            for column, text in enumerate((keys, what) if what else (keys,)):
                cell = label(text)
                cell.setObjectName("cell" if what else "head")
                cell.setWordWrap(False)
                grid.addWidget(cell, row, column, 1, 1 if what else 2)
        run(dialog)

    def choose_library(self):
        if folder := QFileDialog.getExistingDirectory(self, tr("Složka s knihami"), self.catalog.get("library") or ""):
            self.catalog.set("library", os.path.normpath(folder))
            self.reload()
            self.scan()

    def detail(self, index):
        if index.isValid():
            self.show_detail(self.model.rows[index.row()])

    def show_detail(self, book):
        run(Detail(self, book))
        self.reload()

    def open_file(self, book, file, parent, replaced=False):
        path = file["path"]
        opened = next((reader for reader in self.readers if reader.file_id == file["id"]), None)
        if opened and not replaced:  # two windows would overwrite each other's place
            if opened.end:
                opened.close()  # it shows the closing page; read the book again
            else:
                if isinstance(parent, QDialog):
                    parent.accept()
                opened.setWindowState(opened.windowState() & ~Qt.WindowState.WindowMinimized)
                opened.raise_()
                opened.activateWindow()
                return
        if not os.path.isfile(path):
            message(parent, tr("Soubor chybí"), path, icon=QMessageBox.Icon.Warning)
            return
        if file["format"] in catalog.IN_APP:
            reader = None
            try:
                content = catalog.open_book(path, file["format"])
                where = "here" if replaced else self.where_to_open(book, file, content, parent)
                if where == "here":
                    reader = Reader(None, book["title"], content, self.catalog,
                                    file["id"], self.catalog.places(book["id"]).get(file["id"]), book)
                else:
                    content.close()
                    if not where:
                        return
            except catalog.Protected:
                message(parent, tr("Chráněná kniha"), tr("Kniha je chráněná proti kopírování (DRM). Otevřete ji v aplikaci, kde jste ji koupili."))
                return
            except Exception as error:
                yes = QMessageBox.StandardButton.Yes
                if message(parent, tr("Knihu nelze zobrazit"), explain(error) + "\n\n" + tr("Otevřít ji ve výchozím programu?"),
                           yes | QMessageBox.StandardButton.No, QMessageBox.Icon.Warning) != yes:
                    return
            if reader:
                if book["status"] == "unread":
                    self.catalog.update(book["id"], status="reading")
                self.readers.add(reader)
                reader.finished.connect(lambda: self.reader_closed(reader))
                if isinstance(parent, QDialog):
                    parent.accept()  # a modal detail would block the reader
                show_painted(reader)
                return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            message(parent, tr("Nelze otevřít"), tr("Windows nemá program pro soubory {}.").format(file["format"].upper()),
                    icon=QMessageBox.Icon.Warning)

    def where_to_open(self, book, file, content, parent):
        """Ask about a book the reader cannot show properly, until the user chooses to read it here."""
        known, this = self.catalog.get("read_here", []), [file["id"], file["size"]]  # a replaced file is asked about again
        try:
            found = content.unsupported() if this not in known else []
        except Exception:  # odd details in the file must not keep a readable book closed
            found = []
        where = ask_where(parent, book["title"], found) if found else "here"
        if found and where == "here":
            self.catalog.set("read_here", [*known, this])
        return where

    def show_changes(self):
        if QApplication.activeModalWidget():
            self.late.start()  # do not replace the list under an open dialog
        else:
            self.reload()
            self.refresh_readers()

    def refresh_readers(self):
        """Open the new version of a book whose file was replaced while it was being read, in the same place."""
        for old in [r for r in self.readers if r.file_id in self.replaced and not r.end]:
            book, file = next(((b, f) for b in self.books for f in b["files"] if f["id"] == old.file_id), (None, None))
            if not file:
                continue
            try:
                catalog.open_book(file["path"], file["format"]).close()
            except Exception:  # half copied or broken; what is on screen is still better
                continue
            old.remember()
            others = set(self.readers)
            self.open_file(book, file, self, replaced=True)
            for new in self.readers - others:
                new.restoreGeometry(old.saveGeometry())
                old.close()
        self.replaced.clear()

    def reader_closed(self, reader):
        self.readers.discard(reader)
        reader.deleteLater()
        if not QApplication.activeModalWidget():  # closing a dialog reloads the list anyway
            self.reload()

    def settings(self):
        library = lambda: [self.catalog.get(key) or None for key in ("library", "excluded", "levels")]
        before = library()
        # The look is already on screen, the preview has put it there.
        if run(Settings(self)) and library() != before:
            self.reload()
            self.scan()

    def export(self, kind):
        name, _ = QFileDialog.getSaveFileName(self, tr("Export"), f"book-catalog.{kind}", f"{kind.upper()} (*.{kind})")
        if name:
            try:
                (self.catalog.export_csv if kind == "csv" else self.catalog.export_json)(name)
                self.statusBar().showMessage(tr("Uloženo: {}").format(name), 5000)
            except OSError as error:
                self.failed(tr("Export se nepodařil"), error)

    def show_problems(self):
        lines = [f"{f['path']}\n{explain(f['error'])}\n" for b in self.books for f in b["files"] if f["error"] and not f["missing"]]
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Nečitelné soubory"))
        dialog.resize(760, 420)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(EDGE, EDGE, EDGE, EDGE)
        layout.addWidget(QPlainTextEdit("\n".join(lines), readOnly=True))
        run(dialog)

    # ── Scanning ──
    def scan(self, force=()):
        self.forced |= set(force)
        if self.thread_:
            self.again = True
            return
        if not self.catalog.get("library"):
            self.choose_library()
            return
        self.rescan.setEnabled(False)
        self.thread_ = Scan(self.folder, self.forced)
        self.forced = set()
        self.thread_.progress.connect(self.show_progress)
        self.thread_.done.connect(self.scanned)
        self.thread_.start(QThread.Priority.LowPriority)

    def show_progress(self, done, total):
        self.bar.show()
        self.bar.setMaximum(total)
        self.bar.setValue(done)

    def scanned(self, result, error):
        if self.closed:  # the result was already on its way
            return
        self.thread_.wait()
        self.thread_ = None
        self.bar.hide()
        self.rescan.setEnabled(True)
        if self.again:  # asked for meanwhile; also after an error, another library may have been chosen
            self.again = False
            self.settle.start(SETTLE_MS)
        if isinstance(error, catalog.LibraryUnavailable):
            self.statusBar().showMessage(tr("Složka s knihami není dostupná: {}. Katalog zůstává beze změny.").format(error))
            return
        if error:
            self.failed(tr("Načtení knihovny se nepodařilo"), error)
            return
        watched, folders = set(self.watcher.directories()), set(result["folders"])
        if gone := watched - folders:
            self.watcher.removePaths(list(gone))
        self.to_watch = list(folders - watched)
        self.watch_more()
        parts = [f"{name}: {result[key]}" for key, name in (("added", tr("nové")), ("updated", tr("změněné")), ("missing", tr("chybějící")))
                 if result[key]]
        if result["busy"]:
            parts.append(tr("zatím nedostupné: {}").format(len(result["busy"])))
        if result["unreadable"]:
            parts.append(tr("nepřístupné složky: {}").format(len(result["unreadable"])))
        self.statusBar().showMessage(tr("Načteno.") + " " + ", ".join(parts), 8000)
        if result["added"] or result["updated"] or result["missing"] or self.moved_since_load():
            self.replaced |= result["changed"]
            self.show_changes()
        self.retries = self.retries + 1 if result["busy"] else 0
        if 0 < self.retries <= 5:
            self.settle.start(SETTLE_MS)

    def watch_more(self):
        """A few folders at a time: on a network disk all of them at once would freeze the window for a second."""
        if self.to_watch:
            self.watcher.addPaths(self.to_watch[:10])
            del self.to_watch[:10]
            QTimer.singleShot(5, self, self.watch_more)

    def moved_since_load(self):
        state = lambda books: ({f["path"]: f["missing"] for b in books for f in b["files"]},
                               {b["id"]: b["cover_key"] for b in books})
        return state(self.books) != state(self.catalog.books())

    def closeEvent(self, event):
        if self.closed:  # a second click on the cross while the first one was waiting for the scan
            return
        self.closed = True
        for reader in list(self.readers):
            reader.close()
        self.catalog.set("view", {"list": self.as_list.isChecked(), "sort": self.sort_key,
                                  "descending": self.descending, "splitter": self.splitter.sizes(),
                                  "geometry": bytes(self.saveGeometry().data()).hex()})
        self.to_watch.clear()
        self.watcher.directoryChanged.disconnect()
        QApplication.styleHints().colorSchemeChanged.disconnect(self.system_theme_changed)
        self.settle.stop()
        self.late.stop()
        if self.thread_:
            self.thread_.done.disconnect()  # nobody is left to show the result
            self.thread_.requestInterruption()
            self.thread_.wait()
        self.catalog.close()
        event.accept()


def report_errors(folder):
    """The application runs without a console, so an unexpected error would leave no trace."""
    seen = set()

    def report(*error):
        text = "".join(traceback.format_exception(*error))
        if text in seen:  # painting can fail many times a second
            return
        seen.add(text)
        try:
            with open(folder / "errors.log", "a", encoding="utf-8") as log:
                log.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n{text}\n")
        except OSError:
            pass
        QTimer.singleShot(0, lambda: message(None, "Book Catalog", tr("Neočekávaná chyba. Podrobnosti jsou v souboru {}.").format(
            folder / "errors.log") + f"\n\n{error[0].__name__}: {error[1]}", icon=QMessageBox.Icon.Warning))
    sys.excepthook = report


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    apply_theme("system")
    set_language("system")  # until the catalog with the setting is open
    QPixmapCache.setCacheLimit(200 * 1024)  # about 1,200 covers, a quarter of that at 200 %
    folder = catalog.data_folder()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        report_errors(folder)
        lock = QLockFile(str(folder / "app.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(100):
            message(None, "Book Catalog", tr("Aplikace už běží."))
            return 0
        window = Window(folder, catalog.prepare(folder))
    except Exception as error:
        message(None, "Book Catalog", tr("Aplikaci se nepodařilo spustit.") + f"\n\n{error}", icon=QMessageBox.Icon.Critical)
        return 1
    show_painted(window)
    return app.exec()
