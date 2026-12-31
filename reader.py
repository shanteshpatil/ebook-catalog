"""The reader: the text of a book on the page and the window around it."""
import bisect
import collections
import contextlib
import functools
import html
import itertools
import math
import re
import time

from PySide6.QtCore import (QBuffer, QEasingCurve, QEvent, QIODevice, QLocale, QMargins, QMimeData, QPoint, QPointF, QRect,
                            QRectF, QSignalBlocker, QSize, QTimer, QUrl, QVariantAnimation, Qt, Signal)
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontInfo, QFontMetricsF, QIcon, QImage, QKeySequence,
                           QPainter, QPixmap, QPyTextObject, QShortcut, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextDocument, QTextDocumentWriter, QTextFormat, QTextFrameFormat, QTextLength, QTextListFormat,
                           QTextOption, QTextTable)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider, QSplitter,
                               QStackedLayout, QStyledItemDelegate, QTextBrowser, QTextEdit, QToolButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

import catalog
from catalog import tr
import formulas
from theme import ASSETS, colors, icon, icon_button, load_fonts, PAGES, SANS, SERIF, STYLE
from widgets import (animations_enabled, cover_pixmap, draw_progress, explain, folded, Heading, label, message,
                     show_stars, star_buttons)

PUBLISHER = "publisher"  # reader_font: whatever the book asks for


@contextlib.contextmanager
def waiting(length):
    """The hourglass while a section with this many characters is made ready; a short one takes no time."""
    if length > 100_000:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        yield
    finally:
        if length > 100_000:
            QApplication.restoreOverrideCursor()


def decimal(value):
    return f"{value:g}".replace(".", QLocale().decimalPoint())


def flat(text):
    """Folded, but letter for letter, so that a place in the result is the same place in the text."""
    signs = dict(zip("’‘‚“”„«»–—‑", "''\'\"\"\"\"\"---"))
    return text.translate({ord(c): signs.get(c) or (folded(c) if len(folded(c)) == 1 else c) for c in set(text)})


def finder(wanted):
    """A pattern for flat text. Between words is any space, inside them can be marks where they may be divided."""
    return re.compile(r"\s+".join("\xad?".join(map(re.escape, word)) for word in flat(wanted).split()))


# An SVG from the book as it goes on the page, in pixels. room is the size of the whole picture and top the empty space above
# the drawing: the picture has whole pixels of the screen, or Qt would resample it and lose thin lines. One set in the line,
# usually a formula, has the size of a font in letters: Qt puts it as deep under the line as that font goes. fixed says that
# the book gave the size. drop is how deep it should stand, or None.
Sketch = collections.namedtuple("Sketch", "drawing width height drop top room letters fixed")


def picture_size(image):
    """Width and height on the page; a drawing has more pixels for a sharp screen."""
    size = image.deviceIndependentSize() if isinstance(image, QImage) else QSize(0, 0)
    return size.width(), size.height()


INK = bytes(0 if light > 242 else min(255, (242 - light) * 5 // 4) for light in range(256))  # how much of the colour a shade of grey gets
KINDS = bytes(ord("b" if light < 48 else "g" if light <= 200 else " ") for light in range(256))  # black, grey and white
AREA = re.compile(rb"g{8,}|b{24,}")  # so much grey at once is no edge of a letter, so much black no line


def flattened(image):
    """The picture as it looks on white paper."""
    if not image.hasAlphaChannel():
        return image
    flat = QImage(image.size(), QImage.Format.Format_RGB32)
    flat.fill(QColor("white"))
    painter = QPainter(flat)
    painter.drawImage(flat.rect(), image)
    painter.end()
    return flat


def ink_of(image):
    """The shades of grey of a formula or a line drawing, black on white or on nothing. None for anything else: photos,
    engravings and charts with colours or filled areas must stay as they are. A sample of the lines decides."""
    if image.width() * image.height() > 16e6:
        return None
    flat = flattened(image)
    if not flat.isGrayscale():
        small = flat.scaled(flat.size().boundedTo(QSize(100, 100))).convertToFormat(QImage.Format.Format_RGB32)
        points = bytes(small.constBits())
        colored = sum(max(point) - min(point) > 40 for point in zip(points[::4], points[1::4], points[2::4]))
        if colored * 2000 > len(points) // 4:
            return None
    grey = flat.convertToFormat(QImage.Format.Format_Grayscale8)
    width, height, step, points = grey.width(), grey.height(), grey.bytesPerLine(), bytes(grey.constBits())
    most = 0.45 if min(width, height) <= 48 else 0.2  # a symbol cut out close to its edges is quite black
    points = points.translate(KINDS)
    rows = [points[y * step:y * step + width] for y in range(0, height, -(-height // 64))]
    columns = [points[x::step] for x in range(0, width, -(-width // 64))]
    for lines in (rows, columns):  # an edge is thin at least in one direction
        size = sum(map(len, lines))
        inked = size - sum(line.count(b" ") for line in lines)
        if not 0 < inked <= most * size:
            return None
        toned = sorted(sum(map(len, AREA.findall(line))) if b"g" * 8 in line or b"b" * 24 in line else 0 for line in lines)
        if sum(toned[:len(toned) * 9 // 10]) <= 0.003 * size:  # the rest can be soft edges of fraction bars
            return grey
    return None


def on_page(image, look):
    """A picture from the book ready for the colours of the page: black lines get the colour of the text and lose their
    white paper. One with a transparent background keeps white under it on a dark page, else its black parts would vanish."""
    if image.isNull():
        return image
    if grey := ink_of(image):
        step, width = grey.bytesPerLine(), grey.width()
        amounts = bytes(grey.constBits()).translate(INK)
        inked = QImage(image.size(), QImage.Format.Format_ARGB32_Premultiplied)
        inked.fill(QColor(look["text"]))
        painter = QPainter(inked)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        painter.drawImage(0, 0, QImage(amounts, width, grey.height(), step, QImage.Format.Format_Alpha8))
        painter.end()
        return inked
    if image.hasAlphaChannel() and is_dark(look):
        flat = flattened(image)
        small = flat.scaled(64, 64).convertToFormat(QImage.Format.Format_RGB32)  # it must outlive its bits
        points = bytes(small.constBits())
        if min(map(max, zip(points[::4], points[1::4], points[2::4]))) < 128:  # a light one can be seen without it
            return flat
    return image


def is_dark(look):
    return QColor(look["page"]).lightness() < 128


def is_svg(source):
    """Whether the address of a picture leads to a drawing or a formula."""
    return source.startswith((catalog.INLINE_SVG, catalog.INLINE_MATH)) or bool(re.search(r"(?i)\.svg(?:[?#]|$)", source))


@functools.lru_cache(4000)
def drawn_formula(markup):
    """The drawing of a formula with its width, height and depth in multiples of the size of its letters, or None."""
    try:
        data, *sizes = formulas.draw(markup, catalog.is_block(markup))
        found = catalog.safe_svg(data)
        return (found, *sizes) if QSvgRenderer(found.data).isValid() else None
    except Exception:  # damaged or made to freeze the reader
        return None


def blank(size, ratio=1):
    """What Qt gets for a picture until it is painted. The layout asks for its size only."""
    image = QImage(size, QImage.Format.Format_Mono)
    if not image.isNull():
        image.fill(1)
        image.setDevicePixelRatio(ratio)
    return image


def sketch_size(sketch, ratio, column):
    """Size of the picture in pixels, and how many of them make one of the page. ratio is the one of the screen."""
    width, height = sketch.room
    if not sketch.fixed:
        ratio *= max(1, column / width)  # the style of the book can enlarge it
    ratio = min(ratio, math.sqrt(16e6 / (width * height)))
    return QSize(max(1, round(width * ratio)), max(1, round(height * ratio))), ratio


def paint_sketch(sketch, look, ratio, column):
    """The drawing as a picture for the page."""
    size, ratio = sketch_size(sketch, ratio, column)
    image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    painted = sketch.drawing.plain is None  # not a drawing but a picture made of pixels
    image.fill(QColor("white") if is_dark(look) and not sketch.drawing.plain and not painted else Qt.GlobalColor.transparent)
    if painted:
        place = QRect(0, round(sketch.top * ratio), max(1, round(sketch.width * ratio)), max(1, round(sketch.height * ratio)))
        picture = on_page(catalog.read_picture(sketch.drawing.data), look)
        painter = QPainter(image)
        painter.drawImage(place.topLeft(), picture.scaled(place.size(), Qt.AspectRatioMode.IgnoreAspectRatio,
                                                          Qt.TransformationMode.SmoothTransformation))
        painter.end()
        image.setDevicePixelRatio(ratio)
        return image
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(ratio, ratio)
    QSvgRenderer(sketch.drawing.data).render(painter, QRectF(0, sketch.top, sketch.width, sketch.height))
    if sketch.drawing.plain:
        painter.resetTransform()
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(image.rect(), QColor(look["text"]))
    painter.end()
    image.setDevicePixelRatio(ratio)
    return image


class Pictures(QPyTextObject):
    """Draws the pictures of a text. Qt shrinks them by leaving out pixels, which breaks thin lines and letters.
    They are decoded only here: a chapter can have hundreds of formulas and a few are seen at once."""
    KEPT = 100e6  # bytes

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.layout, self.scaled = page.document().documentLayout(), {}
        self.usual = self.layout.handlerForObject(QTextFormat.ObjectTypes.ImageObject.value)
        self.layout.registerHandler(QTextFormat.ObjectTypes.ImageObject.value, self)

    def intrinsicSize(self, document, position, look):
        return self.usual.intrinsicSize(document, position, look)

    def drawObject(self, painter, place, document, position, look):
        name = look.toImageFormat().name()
        image = document.resource(QTextDocument.ResourceType.ImageResource.value, QUrl(name))
        screen = painter.deviceTransform()
        there = screen.mapRect(place)
        size = QSize(round(there.width()), round(there.height()))
        if not isinstance(image, QImage) or image.isNull() or size.isEmpty():
            self.usual.drawObject(painter, place, document, position, look)
            return
        key = name, size.width(), size.height()
        if key not in self.scaled:
            image = self.page.picture(QUrl(name))
            if image.isNull():
                self.scaled[key] = image  # do not decode a damaged picture on every repaint
                return
            shown = image if image.size() == size else image.scaled(
                size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            shown = QImage(shown)  # its own ratio
            shown.setDevicePixelRatio(screen.m11())
            self.scaled[key] = shown
            while len(self.scaled) > 1 and sum(kept.sizeInBytes() for kept in self.scaled.values()) > self.KEPT:
                del self.scaled[next(iter(self.scaled))]
        if self.scaled[key].isNull():
            return
        corner = screen.inverted()[0].map(QPointF(round(there.x()), round(there.y())))  # else Qt would resample it once more
        painter.drawImage(corner, self.scaled[key])


class Page(QTextBrowser):
    """Shows book text. Images come from the open book only, never from disk or the network."""
    zoomed = Signal(int)
    leafed = Signal(int)  # the user wants the next or the previous page
    moved = Signal()  # another page is shown
    paged = False  # whole pages instead of scrolling
    pages = None  # (top, bottom) of each in the document, once they are counted
    marks = ()  # where in the text each page begins
    index = mark = 0  # the shown page and the place in the text that must stay on it
    PAGE_MARGIN = 20  # pixels above and under a page
    book = None
    chapter = 0
    turned = 0  # touchpads send many small steps
    touched, swiped = 0, False  # when the last of them came, and whether they have turned a page
    LINE = 68  # letters; longer lines make the eye lose its place
    letters = LINE
    arrows = ()  # the buttons that lie over the left and the right margin
    BIG_PICTURE = 100  # pixels; smaller ones are symbols and initials that belong into the line
    HEADING = 1.3  # line spacing of big text
    AFTER_CAPTION = 28  # pixels, against 12 between paragraphs
    TAB = 4  # letters of code
    SPACING, SPACINGS = 1.5, (1.3, 1.5, 1.75, 2.0, 2.25, 2.5)
    size_, spacing = 18, SPACING  # height of the text in pixels and of its lines in multiples of it
    publisher = False  # every paragraph can have a font of its own
    captions = headings = ()  # cursors in the captions under pictures and in the big text of headings
    alignment = None  # of the usual text: "left", "justify", or as the book has it
    look = colors
    sketches = {}  # the drawings of the section by the names that they have in its text
    equations = ()  # cursors in the lines with a formula in the middle and its number at the right edge
    credits = ()  # (cursor, width of the picture, its limit) of the short lines at the left edge of a picture

    def __init__(self, **options):
        super().__init__(**options)
        self.painted = Pictures(self)
        self.later = QTimer(self, singleShot=True, interval=150)  # the window is still changing its size
        self.later.timeout.connect(self.settle)
        self.verticalScrollBar().rangeChanged.connect(lambda: self.pages and self.show_page(self.index, self.mark))
        self.verticalScrollBar().valueChanged.connect(self.keep_page)

    def settle(self):
        with waiting(self.document().characterCount()):
            self.pages or self.scroll_to(self.mark)

    def showEvent(self, event):
        place = self.verticalScrollBar().value()
        super().showEvent(event)
        self.verticalScrollBar().setValue(place)  # Qt goes to the cursor, which stands at the foot of a cover

    def place_numbers(self, width=None):
        """The middle and the end of the lines with equations. They move when the scroll bar comes or goes."""
        width = width or self.viewport().width() - 2 * self.document().documentMargin()
        stops = (QTextOption.Tab(width / 2, QTextOption.TabType.CenterTab), QTextOption.Tab(width - 1, QTextOption.TabType.RightTab))
        old = [cursor for cursor in self.equations if [stop.position for stop in cursor.blockFormat().tabPositions()] != [stop.position for stop in stops]]
        if old:
            look = QTextBlockFormat()
            look.setTabPositions(stops)
            self.document().documentLayout().documentSize()  # as in fit
            changes = QTextCursor(self.document())
            changes.beginEditBlock()
            for cursor in old:
                cursor.mergeBlockFormat(look)
            changes.endEditBlock()

    def resizeEvent(self, event):
        self.pages = None
        if self.paged and self.isVisible():
            self.later.start()
        self.fit()  # first, because Qt breaks the lines for the width it finds here
        super().resizeEvent(event)
        self.place_numbers()
        right = self.width() - self.verticalScrollBar().sizeHint().width()
        for button, x in zip(self.arrows, (2, right - 42)):
            button.setGeometry(x, (self.height() - 96) // 2, 40, 96)

    def column(self):
        """Width of the text in pixels, when the window has room for it."""
        sample = "Příliš žluťoučký kůň úpěl ďábelské ódy a nikdo z nás nevěděl proč."
        return QFontMetricsF(self.font()).horizontalAdvance(sample) / len(sample) * self.letters

    def fit(self):
        """Keep the text in a column in the middle, however wide the window is."""
        room = self.width() - self.verticalScrollBar().sizeHint().width()
        side = max(0, int((room - self.column()) / 2 - self.document().documentMargin()))
        edge = self.PAGE_MARGIN if self.paged else 0
        if self.viewportMargins() != QMargins(side, edge, side, edge):
            self.setViewportMargins(side, edge, side, edge)
        room -= 2 * (side + self.document().documentMargin())
        self.place_numbers()
        for cursor, width, limit in self.credits:
            edge = max(0, int((room - min(width, limit.value(room))) / 2))
            if cursor.blockFormat().leftMargin() != edge:
                # Qt lays out a long text bit by bit and a change before the end would leave the rest of it out for good.
                self.document().documentLayout().documentSize()
                look = QTextBlockFormat()
                look.setLeftMargin(edge)
                cursor.mergeBlockFormat(look)

    def fit_pictures(self):
        """A picture taller than a page gets as small as the page, with room for its caption."""
        document, layout = self.document(), self.document().documentLayout()
        room, most = self.viewport().width() - 2 * document.documentMargin(), {}
        if self.pictures is None:
            self.pictures, block = [], document.begin()
            while block.isValid():
                parts = block.begin() if "\ufffc" in block.text() else None
                while parts and not parts.atEnd():
                    look = parts.fragment().charFormat()
                    image = document.resource(QTextDocument.ResourceType.ImageResource.value, QUrl(look.toImageFormat().name())) \
                        if look.isImageFormat() else None
                    cursor = QTextCursor(document)
                    cursor.setPosition(parts.fragment().position())
                    width, height = picture_size(image)
                    if width and not cursor.currentTable():
                        cursor.setPosition(cursor.position() + 1, QTextCursor.MoveMode.KeepAnchor)
                        self.pictures.append((cursor, width, height, look.toImageFormat()))
                    parts += 1
                block = block.next()
        captions = {cursor.blockNumber() for cursor in self.captions}
        changes = QTextCursor(document)
        layout.documentSize()  # as in fit
        changes.beginEditBlock()
        for cursor, width, height, look in self.pictures:
            under = 5 * self.size_ if cursor.blockNumber() + 1 in captions else 0
            widest = (self.viewport().height() - under - self.size_) * width / height
            limit = look.maximumWidth()
            if min(look.width() or width, limit.value(room)) > widest:
                limit = QTextLength(QTextLength.Type.FixedLength, max(1, int(widest)))
            most[cursor.blockNumber()] = limit
            shown = cursor.charFormat().toImageFormat()
            if shown.maximumWidth() != limit:
                shown.setMaximumWidth(limit)
                cursor.setCharFormat(shown)
        changes.endEditBlock()
        self.credits = [(cursor, width, most.get(cursor.blockNumber() - 1, limit)) for cursor, width, limit in self.credits]
        self.fit()

    def paginate(self):
        """Cut the text into pages between lines. A heading stays with its text, a picture with its caption, a small box
        whole, and no page begins or ends with a single line of a paragraph."""
        self.fit_pictures()
        document, layout, height = self.document(), self.document().documentLayout(), self.viewport().height()
        layout.documentSize()  # Qt lays out a long text bit by bit
        captions = {cursor.blockNumber() for cursor in self.captions}
        joined = {cursor.blockNumber() for cursor in self.headings} | {number - 1 for number in captions}
        solid = set()  # tops of pictures
        found, block = [], document.begin()  # (top, bottom, whether the next one belongs to it, position in the text)
        while block.isValid():
            lines, count = block.layout(), block.layout().lineCount()
            if block.text().strip() or block.blockFormat().hasProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth.value):
                y = layout.blockBoundingRect(block).top() - lines.boundingRect().top()
                table = QTextCursor(block.next()).currentTable() if block.next().isValid() and len(block.text()) < 150 else None
                named = table and table.rows() * table.columns() > 1 and QTextCursor(block).currentTable() != table  # the name of a table
                keep = block.blockNumber() in joined or block.blockFormat().headingLevel() or named
                for i in range(count):
                    line = lines.lineAt(i)
                    if line.height() < 1:
                        continue  # a picture too thin to be seen
                    if "\ufffc" in block.text()[line.textStart():line.textStart() + line.textLength()]:
                        solid.add(y + line.y())
                    found.append((y + line.y(), y + line.y() + line.height(), bool(keep or count > 1 and i in (0, count - 2)),
                                  block.position() + line.textStart()))
            block = block.next()
        frames, whole, places = document.rootFrame().childFrames(), [], [line[3] for line in found]
        for frame in frames:
            frames.extend(frame.childFrames())
            inside = range(bisect.bisect_left(places, frame.firstPosition()), bisect.bisect_right(places, frame.lastPosition()))
            if not isinstance(frame, QTextTable) or not inside:  # pictures are frames too
                continue
            space = frame.cellAt(0, 0).format().toTableCellFormat()  # frameBoundingRect is wrong by it
            upper, lower = min(inside, key=lambda i: found[i][0]), max(inside, key=lambda i: found[i][1])
            found[upper] = found[upper][0] - space.topPadding() - space.topBorder(), *found[upper][1:]
            found[lower] = found[lower][0], found[lower][1] + space.bottomPadding() + space.bottomBorder(), *found[lower][2:]
            if found[lower][1] - found[upper][0] < height / 2:
                whole.append((found[upper][0], found[lower][1], False, frame.firstPosition()))
        rows = []  # what lies side by side is one row: [top, bottom, keep, its lines]
        for top, bottom, keep, position in sorted(found + whole):
            if rows and top < rows[-1][1] - min(bottom - top, rows[-1][1] - rows[-1][0]) / 2:  # lines close together overlap a little
                rows[-1] = [rows[-1][0], max(bottom, rows[-1][1]), keep, rows[-1][3]]
                rows[-1][3].append((top, bottom, position))
            else:
                rows.append([top, bottom, keep, [(top, bottom, position)]])

        def cut(i):
            """Between a row and the one above it."""
            return rows[i][0] if not i or rows[i][0] in solid or rows[i - 1][1] < rows[i][0] else (rows[i - 1][1] + rows[i][0]) / 2
        pages, first, self.marks = [], 0, []
        while first < len(rows):
            top, bottom, keep, lines = rows[first]
            start = cut(first)
            self.marks.append(next((position for y, _, position in lines if y >= top), lines[-1][2]))
            if bottom - start > height + 1:  # a long table; what did not fit whole comes again on the next page
                pages.append((start, start + height))
                rest = min((y for y, end, _ in lines if end > start + height and y > start + 1), default=start + height)
                rows[first] = [min(rest, start + height), bottom, keep, lines]
                if first:
                    rows[first - 1][1] = min(rows[first - 1][1], rows[first][0])
                continue
            after = first + 1
            while after < len(rows) and rows[after][1] - start <= height:
                after += 1
            turn = after
            while after < len(rows) and turn - 1 > first and rows[turn - 1][2]:
                turn -= 1
            if turn - 1 == first and rows[first][2]:
                turn = after  # all of it belongs together, so cut where the page ends
            pages.append((start, min(rows[turn - 1][1], cut(turn)) if turn < len(rows) else rows[turn - 1][1]))
            first = turn
        following = [top for top, _ in pages[1:]] + [math.inf]
        self.pages = [(int(top), int(after) if bottom <= after < bottom + 1 else math.ceil(bottom))  # not a pixel of the next one
                      for (top, bottom), after in zip(pages, following)] or [(0, height)]
        self.marks = self.marks or [0]

    def show_page(self, index, mark=None):
        self.index = min(max(index, 0), len(self.pages) - 1)
        self.mark = self.marks[self.index] if mark is None else mark
        bar, pages, self.pages = self.verticalScrollBar(), self.pages, None  # the bar must not call this again
        bar.setMaximum(pages[-1][0])  # the last page needs not be full
        bar.setValue(pages[self.index][0])
        self.pages = pages
        self.viewport().update()
        self.moved.emit()

    def show_place(self, y, mark=None):
        """The page with this height in the document."""
        index = max(0, bisect.bisect_right(self.pages, (y, math.inf)) - 1)
        self.show_page(index + (y >= self.pages[index][1]), mark)

    def keep_page(self, y):
        """Qt moved the text itself, after a link chosen by Tab or a selection pulled over the edge."""
        if self.pages and y != self.pages[self.index][0]:
            down = y > self.pages[self.index][0]
            self.show_place(y + self.viewport().height() - 1 if down else y)

    def show_anchor(self, name):
        if self.paged:
            self.paginate()
            pages, self.pages = self.pages, None
            self.verticalScrollBar().setMaximum(pages[-1][0])
        self.scrollToAnchor(name)
        if self.paged:
            self.pages = pages
            self.show_place(self.verticalScrollBar().value() + self.size_ // 2)

    def leaf(self, step):
        """Turn a page. False when there is none in this part of the book."""
        if not self.pages:
            self.scroll_to(self.mark)
        if not 0 <= self.index + step < len(self.pages):
            return False
        self.show_page(self.index + step)
        return True

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.pages:  # the beginning of the next page
            top, bottom = self.pages[self.index]
            QPainter(self.viewport()).fillRect(self.viewport().rect().adjusted(0, bottom - top, 0, 0), QColor(self.look["page"]))

    def keyPressEvent(self, event):
        key, back = event.key(), event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        if not self.paged or event.modifiers() & ~Qt.KeyboardModifier.ShiftModifier & ~Qt.KeyboardModifier.KeypadModifier:
            super().keyPressEvent(event)
        elif key in (Qt.Key.Key_PageDown, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_Up, Qt.Key.Key_Space):
            self.leafed.emit(-1 if key in (Qt.Key.Key_PageUp, Qt.Key.Key_Up) or key == Qt.Key.Key_Space and back else 1)
        elif key in (Qt.Key.Key_Home, Qt.Key.Key_End) and self.pages:
            self.show_page(0 if key == Qt.Key.Key_Home else len(self.pages) - 1)
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if not self.pages or event.position().y() < self.pages[self.index][1] - self.pages[self.index][0]:
            super().mousePressEvent(event)  # else on a link of the next page, which is not seen

    def top(self):
        """The position in the text where the shown part begins."""
        return self.marks[self.index] if self.pages else self.cursorForPosition(QPoint(0, 0)).position()

    def scroll_to(self, position, above=0):
        """Show the line with this position at the top, or so many pixels under it, or the page with it."""
        bar, cursor = self.verticalScrollBar(), QTextCursor(self.document())
        cursor.setPosition(min(position, self.document().characterCount() - 1))
        if self.paged:
            if not self.pages:
                self.paginate()
            self.show_place(bar.value() + self.cursorRect(cursor).center().y(), position)
            return
        block, layout = cursor.block(), self.document().documentLayout()
        y = layout.blockBoundingRect(block).top()  # first, because this makes Qt lay the block out
        line = block.layout().lineForTextPosition(cursor.positionInBlock())  # the cursor itself stands at the foot of a picture
        y = int(y + (line.y() if line.isValid() else 0)) - above
        if y > bar.maximum():  # Qt lays out a long text bit by bit and the bar still ends where it got
            bar.setMaximum(int(layout.documentSize().height()) - self.viewport().height())
        bar.setValue(y)

    def wheelEvent(self, event):
        zoom = event.modifiers() == Qt.KeyboardModifier.ControlModifier
        if not zoom and not self.paged:
            super().wheelEvent(event)
            return
        delta, now = event.angleDelta().y(), time.monotonic()
        if not zoom and abs(delta) < 120:  # a touchpad: one swipe turns one page, however long it runs on
            resting, self.touched = now - self.touched < 0.2, now
            if not resting:
                self.turned, self.swiped = 0, False
            elif self.swiped:
                return
        self.turned += delta
        if steps := int(self.turned / 120):
            self.turned -= steps * 120
            self.swiped = True
            self.zoomed.emit(steps) if zoom else self.leafed.emit(-1 if steps > 0 else 1)

    def loadResource(self, kind, url):
        if sketch := self.sketches.get(url.toString()):
            return blank(*sketch_size(sketch, self.devicePixelRatioF(), self.column()))
        if self.book and kind == QTextDocument.ResourceType.ImageResource.value:
            data = self.picture_data(url)
            return blank(catalog.picture_size(data)) if data else QImage()
        return b""

    def createMimeDataFromSelection(self):
        """Copied text takes its pictures along, so it needs the real ones."""
        chosen, usual, copied = self.textCursor(), super().createMimeDataFromSelection(), QTextDocument()
        names, block = set(), self.document().findBlock(chosen.selectionStart())
        while block.isValid() and block.position() < chosen.selectionEnd():
            parts = block.begin()
            while not parts.atEnd():
                look, at = parts.fragment().charFormat(), parts.fragment().position()
                if look.isImageFormat() and chosen.selectionStart() <= at < chosen.selectionEnd():
                    names.add(look.toImageFormat().name())
                parts += 1
            block = block.next()
        if not names:
            return usual
        for url in map(QUrl, names):
            copied.addResource(QTextDocument.ResourceType.ImageResource.value, url, self.picture(url))
        QTextCursor(copied).insertFragment(chosen.selection())
        data, written = QMimeData(), QBuffer()
        written.open(QIODevice.OpenModeFlag.WriteOnly)
        QTextDocumentWriter(written, b"odf").write(copied)
        data.setText(usual.text())
        data.setHtml(usual.html())
        data.setData("application/vnd.oasis.opendocument.text", written.data())
        return data

    def picture_data(self, url):
        try:
            return self.book.resource(self.chapter, url.toString(QUrl.ComponentFormattingOption.FullyEncoded))
        except Exception:
            return None

    def picture(self, url):
        """The picture itself, in the colours of the page."""
        if sketch := self.sketches.get(url.toString()):
            return paint_sketch(sketch, self.look, self.devicePixelRatioF(), self.column())
        data = self.picture_data(url)
        return on_page(catalog.read_picture(data), self.look) if data else QImage()

    def typeset(self, text, normalize, styled):
        self.captions, self.headings, self.credits, self.pages, self.pictures = [], [], [], None, None
        self.equations = []
        self.painted.scaled.clear()
        self.setHtml(text)
        changes = QTextCursor(self.document())
        changes.beginEditBlock()  # all at once, or Qt would lay out the whole text after each of them
        self.settle_sizes(styled)
        if "<img" in text.lower():
            self.place_pictures()
            self.number_equations()
            self.find_captions()
        self.find_headings(marked=not normalize)
        self.indent_lists()
        self.rule_tables()
        if self.alignment:
            self.align()
        self.wrap_code()
        self.space_lines()
        changes.endEditBlock()
        self.fit()  # the credits need to know the width

    def fit_sketch(self, drawing, width, height, drop, fixed):
        """A drawing with this size and depth under the line made ready for the page."""
        width, height, pad, letters, font = max(width, 1), max(height, 1), 0, 0, QFont(self.font())

        def descent(size):
            font.setPixelSize(size)
            return QFontMetricsF(font).descent()
        if drop is not None:
            wanted, letters = min(drop, height), 1
            while (deep := descent(letters)) < wanted:
                letters = max(letters + 1, int(letters * wanted / max(deep, 1)) - 1)
            pad = deep - wanted
        ratio = self.devicePixelRatioF()
        room = tuple(math.ceil(side * ratio - 0.01) / ratio for side in (width, height + pad))
        return Sketch(drawing, width, height, drop, max(room[1] - height - pad, 0), room, letters, fixed)

    def scaled_sketch(self, name, size):
        """The name of the same drawing for letters of another size, such as those of a heading."""
        sketch, scale, new = self.sketches[name], size / self.size_, f"{name}@{size}"
        if new not in self.sketches:
            scale = min(scale, self.column() / sketch.width)
            self.sketches[new] = self.fit_sketch(sketch.drawing, sketch.width * scale, sketch.height * scale, sketch.drop * scale, True)
        return new

    def settle_sizes(self, styled):
        """Qt lets its own size of a heading win over the one in pixels, unless it is taken away. In a text styled by
        the book pixels win everywhere, elsewhere <font> and <small> in a heading keep their size."""
        document, found = self.document(), []
        steps, pixels = QTextFormat.Property.FontSizeAdjustment.value, QTextFormat.Property.FontPixelSize.value
        block = document.begin()
        while block.isValid():
            parts = block.begin()
            while not parts.atEnd():
                look = parts.fragment().charFormat()
                if look.hasProperty(steps) and look.hasProperty(pixels) and (
                        styled or look.intProperty(steps) == 4 - (block.blockFormat().headingLevel() or 9)):
                    look.clearProperty(steps)
                    found.append((parts.fragment().position(), parts.fragment().length(), look))
                parts += 1
            block = block.next()
        for first, count, look in found:
            cursor = QTextCursor(document)
            cursor.setPosition(first)
            cursor.setPosition(first + count, QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(look)

    def indent_lists(self):
        """All as much as the widest number needs, so that none sticks out of the column."""
        letters, widest = QFontMetricsF(self.font()), catalog.QUOTE * self.size_
        block = self.document().begin()
        while block.isValid():
            if (items := block.textList()) and items.format().style().value <= QTextListFormat.Style.ListDecimal.value:
                widest = max(widest, letters.horizontalAdvance(items.itemText(block)) + 0.5 * self.size_)
            block = block.next()
        self.document().setIndentWidth(widest)

    def rule_tables(self):
        """A line under the head and thin ones between the rows. A box from catalog.styled is a table with one cell."""
        solid = QTextFrameFormat.BorderStyle.BorderStyle_Solid
        frames = self.document().rootFrame().childFrames()
        for table in frames:
            frames.extend(table.childFrames())
            if not isinstance(table, QTextTable):
                continue
            rows, columns, look = table.rows(), table.columns(), table.format()
            box = rows == columns == 1 and look.border() > 0
            empty = table.firstPosition() == table.lastPosition()
            beside = look.position() != QTextFrameFormat.Position.InFlow and rows == columns == 1  # text flows around it
            look.setCellSpacing(0)
            look.setBorder(0)
            if not box and not beside:
                look.setTopMargin(0.8 * self.size_)
                look.setBottomMargin(0.8 * self.size_)
            table.setFormat(look)
            cells = [cell for row in range(rows) for column in range(columns)
                     if (cell := table.cellAt(row, column)).row() == row and cell.column() == column]
            head = look.headerRowCount() or int(rows > 1 and all(
                cell.format().fontWeight() > 500 for cell in cells if not cell.row()))
            for cell in cells:
                space, last = cell.format().toTableCellFormat(), cell.row() + cell.rowSpan()
                space.setBorder(int(box and not empty))
                space.setBorderBrush(QColor(self.look["border"]))
                space.setBorderStyle(solid)
                space.setPadding(0 if empty or beside and not box else (catalog.BOX if box else 0.6) * self.size_)
                if not box and not beside:
                    space.setTopPadding(0.3 * self.size_)
                    space.setBottomPadding(0.3 * self.size_)
                    if last < rows:
                        space.setBottomBorder(1)
                        space.setBottomBorderBrush(QColor(self.look["muted" if last == head else "border"]))
                cell.setFormat(space)
                self.settle_cell(cell, box)
            if not box:
                self.share_columns(table, cells)

    def share_columns(self, table, cells):
        """Every column gets room for its longest word and the ones with more text more of the rest. Qt breaks words
        in one column while there is space in the next one."""
        look, least, most = table.format(), [0] * table.columns(), [0] * table.columns()
        given = QTextLength.Type.VariableLength
        if table.columns() < 2 or any(width.type() != given for width in look.columnWidthConstraints()):
            return
        for cell in cells:
            block, end = cell.firstCursorPosition().block(), cell.lastCursorPosition().position()
            while cell.columnSpan() == 1 and block.isValid() and block.position() <= end:
                if "\ufffc" in block.text():
                    return  # pictures or tables, Qt knows their size
                if words := block.text().split():
                    letters = QFontMetricsF(block.begin().fragment().charFormat().font())
                    column = cell.column()
                    longest = max(map(len, words))
                    least[column] = max(least[column], *(letters.horizontalAdvance(w) for w in words if len(w) >= longest - 1))
                    most[column] = max(most[column], letters.horizontalAdvance(block.text()))
                block = block.next()
        space, room = 1.3 * self.size_, self.column()  # the padding and a bit more for rounding
        least, most = [width + space for width in least], [min(width + space, room) for width in most]
        if sum(most) <= room:
            return  # everything fits on one line
        limit = room
        while sum(min(low, limit) for low in least) > room and limit > 1:  # one long word must not break all the others
            limit -= 4
        least = [min(low, limit) for low in least]
        rest = max(0, room - sum(least)) / max(1, sum(most) - sum(least))
        widths = [low + rest * (high - low) for low, high in zip(least, most)]
        percent = QTextLength.Type.PercentageLength
        look.setWidth(QTextLength(percent, 100))
        look.setColumnWidthConstraints([QTextLength(percent, 100 * width / sum(widths)) for width in widths])
        table.setFormat(look)

    def settle_cell(self, cell, box):
        """The cell has space of its own, and in a narrow column justified text would have holes."""
        block, last = cell.firstCursorPosition().block(), cell.lastCursorPosition().block()
        first, end = block.position(), last.position()
        while block.isValid() and block.position() <= end:
            look, plain = QTextBlockFormat(), block.blockFormat()
            if block.position() == first and plain.topMargin():
                look.setTopMargin(0)
            if block.position() == end and plain.bottomMargin():
                look.setBottomMargin(0)
            if not box and plain.alignment() & Qt.AlignmentFlag.AlignJustify:
                look.setAlignment(Qt.AlignmentFlag.AlignLeft)
            if look.propertyCount():
                QTextCursor(block).mergeBlockFormat(look)
            block = block.next()

    def align(self):
        """The usual text as the user wants it. What stands in the middle or on the right stays there."""
        side = Qt.AlignmentFlag.AlignJustify if self.alignment == "justify" else Qt.AlignmentFlag.AlignLeft
        look, others = QTextBlockFormat(), {cursor.blockNumber() for cursor in (*self.captions, *self.headings)}
        look.setAlignment(side)
        block = self.document().begin()
        while block.isValid():
            shape, cursor = block.blockFormat(), QTextCursor(block)
            if not (shape.alignment() & (side | Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignHCenter) or shape.headingLevel()
                    or shape.nonBreakableLines() or block.blockNumber() in others or cursor.currentTable()):
                cursor.mergeBlockFormat(look)
            block = block.next()

    def wrap_code(self):
        """A line of code wider than the column goes on under its beginning, a bit to the right, behind the number of the line.
        Qt would let it run out of the page."""
        block, column = self.document().begin(), self.column()
        while block.isValid():
            shape, parts = block.blockFormat(), block.begin()
            if shape.nonBreakableLines() and not parts.atEnd():
                letter = QFontMetricsF(parts.fragment().charFormat().font()).horizontalAdvance(" ")
                start = re.match(r"\s*+(?:\d{1,4}[.:|]?\s++)?", block.text())[0]
                hang = min(len(start.expandtabs(self.TAB)) + 2, max(2, int(0.4 * column / letter))) * letter
                look = QTextBlockFormat()
                look.setNonBreakableLines(False)
                look.setLeftMargin(shape.leftMargin() + hang)
                look.setTextIndent(shape.textIndent() - hang)
                if shape.alignment() & Qt.AlignmentFlag.AlignJustify:
                    look.setAlignment(Qt.AlignmentFlag.AlignLeft)
                if "\t" in block.text():
                    look.setTabPositions([QTextOption.Tab(at * self.TAB * letter, QTextOption.TabType.LeftTab) for at in range(1, 12)])
                QTextCursor(block).mergeBlockFormat(look)
            block = block.next()

    def space_lines(self):
        # A distance and not a proportion, which would also stretch the space around pictures.
        # Counted from the size of the text, because fonts differ in how much space they add themselves.
        def space(cursor, font, height=self.spacing * self.size_):
            spacing = QTextBlockFormat()
            spacing.setLineHeight(height - QFontMetricsF(font).height(),
                                  QTextBlockFormat.LineHeightTypes.LineDistanceHeight.value)
            cursor.mergeBlockFormat(spacing)

        self.pages = None
        document, base = self.document(), self.font()
        cursor = QTextCursor(document)
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        space(cursor, base)
        if self.publisher:  # every paragraph can have a font of its own
            block, runs = document.begin(), []  # neighbours with the same font go together, one by one would be slow
            while block.isValid():
                parts = block.begin()
                families = None if parts.atEnd() else parts.fragment().charFormat().fontFamilies()
                if not runs or runs[-1][0] != families:
                    runs.append([families, block.position(), 0])
                runs[-1][2] = block.position()
                block = block.next()
            for families, first, last in runs:
                if families:
                    font = QFont(base)
                    font.setFamilies(families)
                    run = QTextCursor(document)
                    run.setPosition(first)
                    run.setPosition(last, QTextCursor.MoveMode.KeepAnchor)
                    space(run, font)
        closer = self.SPACINGS[max(0, self.SPACINGS.index(self.spacing) - 1)]
        for caption in self.captions:  # small print, a step closer than the text
            font = caption.charFormat().font()
            space(caption, font, closer * QFontInfo(font).pixelSize())
        for heading in self.headings:
            font = heading.charFormat().font()
            space(heading, font, self.HEADING * QFontInfo(font).pixelSize())
        cursor.endEditBlock()

    def heading_margins(self, level):
        """Above and below, in pixels: a heading belongs to the text under it."""
        return (round(1.8 * self.size_), round(0.8 * self.size_)) if level < 3 else (round(1.4 * self.size_), round(0.6 * self.size_))

    def find_headings(self, marked):
        """Paragraphs with mostly big text; many books do not mark their headings in any other way. Or just the marked ones.
        Justified, they would have holes between the words."""
        document, sizes = self.document(), {}
        block, above = document.begin(), True  # above: whether a heading or nothing is over the block
        while block.isValid():
            level = block.blockFormat().headingLevel()
            if level and above and block.blockFormat().topMargin() == self.heading_margins(level)[0]:  # not from the book
                closer = QTextBlockFormat()
                closer.setTopMargin(0)
                QTextCursor(block).mergeBlockFormat(closer)
            above = bool(level)
            if marked and not level:
                block = block.next()
                continue
            parts, letters, big = block.begin(), 0, None  # big: letters and end of the longest piece
            while not parts.atEnd():
                part = parts.fragment()
                style, length = part.charFormat(), len(part.text().strip())
                key = (style.fontPointSize(), style.property(QTextFormat.Property.FontPixelSize.value),
                       style.property(QTextFormat.Property.FontSizeAdjustment.value))
                if key not in sizes:
                    sizes[key] = QFontInfo(style.font()).pixelSize()
                if sizes[key] >= 1.15 * self.size_ and not style.isImageFormat():
                    letters += length
                    if not big or length > big[0]:
                        big = length, part.position() + part.length()
                parts += 1
            if big and letters * 2 > len(block.text().strip()):  # a big initial does not make a heading
                cursor = QTextCursor(document)
                cursor.setPosition(big[1])  # behind the last letter, to have its font
                if block.blockFormat().alignment() & Qt.AlignmentFlag.AlignJustify:
                    left = QTextBlockFormat()
                    left.setAlignment(Qt.AlignmentFlag.AlignLeft)
                    cursor.mergeBlockFormat(left)
                self.headings.append(cursor)
            block = block.next()

    def place_pictures(self):
        """Centre pictures that stand alone, or they would move with the edge of the column when it gets wider.
        A big one inside a paragraph gets a line of its own; many books glue the caption to its side.
        A picture is enlarged only when the book gives it a width, see width_limit.
        Qt narrows a wide picture but keeps the height that the book gives it, so forget that height."""
        document, found = self.document(), []
        block = document.begin()
        while block.isValid():
            parts, alone = block.begin(), not block.text().replace("\ufffc", "").strip()
            while not parts.atEnd():
                part = parts.fragment()
                if part.charFormat().isImageFormat():
                    found.append((part.position(), part.position() + part.length(), part.charFormat().toImageFormat(), alone))
                parts += 1
            block = block.next()
        for first, last, picture, alone in reversed(found):  # from the end, so that the positions stay true
            sketch = self.sketches.get(picture.name())
            in_line = bool(sketch and sketch.letters)
            if in_line and sketch.fixed and abs((size := QFontInfo(picture.font()).pixelSize()) - self.size_) > 1:
                picture.setName(self.scaled_sketch(picture.name(), size))
                picture.setWidth(self.sketches[picture.name()].room[0])
            image = document.resource(QTextDocument.ResourceType.ImageResource.value, QUrl(picture.name()))
            width, height = picture_size(image)
            if in_line:
                if sketch.fixed:
                    picture.setMaximumWidth(QTextLength(QTextLength.Type.PercentageLength, 100))  # its size is counted already
                picture.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignBaseline)
                picture.setFontFamilies(self.font().families())
                picture.setProperty(QTextFormat.Property.FontPixelSize.value, sketch.letters)
                picture.clearProperty(QTextFormat.Property.FontSizeAdjustment.value)
            sizes = QTextFormat.Property.ImageWidth.value, QTextFormat.Property.ImageHeight.value
            shares = [size for size in sizes if picture.doubleProperty(size) < 0]  # Qt cannot read percents, load takes care of the width
            for size in shares:
                picture.clearProperty(size)
            given = picture.width() or (picture.height() * width / height if height else 0)
            exact = is_exact(picture.maximumWidth())
            if width and (given or exact):
                # Old MOBI files know only pixels and their page is some 500 to 600 wide, so that much is the whole column.
                wanted = 10000 if exact or given > width and given >= 500 else given  # Qt narrows it to the largest allowed width
                width, height = wanted, height * wanted / width
                picture.setWidth(wanted)
                picture.clearProperty(QTextFormat.Property.ImageHeight.value)
            elif not width and picture.width() and not picture.height():
                picture.setHeight(16)  # the file is missing and Qt would make the place for it endlessly high
            if given or exact or shares or in_line:
                cursor = QTextCursor(document)
                cursor.setPosition(first)
                cursor.setPosition(last, QTextCursor.MoveMode.KeepAnchor)
                cursor.setCharFormat(picture)
            if alone:
                middle = QTextBlockFormat()
                middle.setAlignment(Qt.AlignmentFlag.AlignHCenter)
                middle.setTextIndent(0)
                middle.setLeftMargin(0)  # else a picture as wide as the column would stick out of it
                middle.setRightMargin(0)
                block = document.findBlock(first)
                QTextCursor(block).mergeBlockFormat(middle)
                before, after = block.text()[:first - block.position()], block.text()[last - block.position():]
                # Hard spaces at the ends of its line would push it off the middle.
                for blank, start in ((re.match(r"[ \xa0]+(?=\u2028|$)", after), last), (re.search(r"(?<![^\u2028])[ \xa0]+$", before), block.position())):
                    if blank:
                        cursor = QTextCursor(document)
                        cursor.setPosition(start + blank.start())
                        cursor.setPosition(start + blank.end(), QTextCursor.MoveMode.KeepAnchor)
                        cursor.removeSelectedText()
            elif not in_line and min(width, height) * min(1, picture.maximumWidth().value(self.column()) / max(1, width)) >= self.BIG_PICTURE:
                self.own_line(first, last)

    def number_equations(self):
        """The number of an equation in a paragraph of its own, behind it or before it, goes to the end of its line."""
        def numbered(block):
            return block.isValid() and re.fullmatch(catalog.EQUATION_NUMBER, block.text().strip())

        block = self.document().begin()
        while block.isValid():
            formula, before, block = block, block.previous(), block.next()
            if formula.text().strip() != "\ufffc" or not (numbered(block) or numbered(before)):
                continue
            parts, name = formula.begin(), ""
            while not parts.atEnd():
                look = parts.fragment().charFormat()
                name = look.toImageFormat().name() if look.isImageFormat() else name
                parts += 1
            sketch, letters = self.sketches.get(name), QFontMetricsF(self.font())
            label = block if numbered(block) else before
            number = label.text().strip()
            if QTextCursor(formula).currentTable() or QTextCursor(label).currentTable() or not sketch:
                continue
            if sketch.width + 2 * letters.horizontalAdvance(number + "  ") > min(self.column(), self.width()):  # no room beside it
                right = QTextBlockFormat()
                right.setAlignment(Qt.AlignmentFlag.AlignRight)
                QTextCursor(label).mergeBlockFormat(right)
                continue
            line = QTextBlockFormat()
            line.setAlignment(Qt.AlignmentFlag.AlignLeft)
            line.setTextIndent(0)
            line.setTopMargin(max(formula.blockFormat().topMargin(), label.blockFormat().topMargin() if label == before else 0))
            line.setBottomMargin(max(formula.blockFormat().bottomMargin(), label.blockFormat().bottomMargin() if label == block else 0))
            cursor, look = QTextCursor(formula), QTextCursor(label)
            look.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            look = look.charFormat()
            cursor.mergeBlockFormat(line)
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            if label == block:
                cursor.deleteChar()
                cursor.insertText("\t", look)
                cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
                cursor.insertText("\t", look)
            else:
                cursor.insertText("\t" + number, look)
                cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
                cursor.insertText("\t", look)
                away = QTextCursor(label)
                away.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                away.removeSelectedText()
                away.setBlockFormat(cursor.blockFormat())
                away.deleteChar()
            self.equations.append(cursor)
            block = cursor.block().next()

    def find_captions(self):
        """One or two paragraphs of small print right under a picture. More of them are not a caption but small text.
        The first of two is short: the source of the picture, set at its left edge. The caption is in the middle."""
        def in_cell(block):
            table = QTextCursor(block).currentTable()
            return table and table.rows() * table.columns() > 1

        def small(block):
            if in_cell(block):
                return False
            parts, found = block.begin(), False
            while not parts.atEnd():
                part = parts.fragment()
                if part.text().strip(" \xa0\u2028\ufffc"):
                    found = True
                    if QFontInfo(part.charFormat().font()).pixelSize() >= self.size_:
                        return False
                parts += 1
            return found and "\ufffc" not in block.text()

        block = self.document().begin()
        while block.isValid():
            picture, block = block, block.next()
            if "\ufffc" not in picture.text() or picture.text().replace("\ufffc", "").strip() or in_cell(picture):
                continue
            lines = []
            while block.isValid() and len(lines) < 3 and small(block) and not (lines and in_cell(block.next())):  # a name of a table
                lines.append(block)
                block = block.next()
            if not 0 < len(lines) < 3:
                continue
            above = QTextBlockFormat()
            above.setTopMargin(20)
            above.setBottomMargin(6)
            above.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            QTextCursor(picture).mergeBlockFormat(above)
            for line in lines:
                credit = len(lines) == 2 and not QTextCursor(line).currentTable() and line == lines[0] and len(line.text()) < 60
                look = QTextBlockFormat()
                look.setTopMargin(0)
                look.setBottomMargin(self.AFTER_CAPTION if line == lines[-1] else 4)
                look.setTextIndent(0)
                look.setAlignment(Qt.AlignmentFlag.AlignLeft if credit or len(line.text()) > 150 else Qt.AlignmentFlag.AlignHCenter)
                cursor = QTextCursor(line)
                cursor.mergeBlockFormat(look)
                if not self.publisher:
                    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                    sans = QTextCharFormat()
                    sans.setFontFamilies([SANS[0]])
                    cursor.mergeCharFormat(sans)
                cursor.setPosition(line.position() + 1)  # behind the first letter, to have its font
                self.captions.append(cursor)
                if credit:
                    shape = picture.begin().fragment().charFormat().toImageFormat()
                    image = self.document().resource(QTextDocument.ResourceType.ImageResource.value, QUrl(shape.name()))
                    self.credits.append((cursor, shape.width() or picture_size(image)[0], shape.maximumWidth()))

    def own_line(self, first, last):
        """Split the paragraph around the picture between the two positions."""
        document = self.document()
        block = document.findBlock(first)
        before, after = block.text()[:first - block.position()], block.text()[last - block.position():]
        plain, left = block.blockFormat(), Qt.AlignmentFlag.AlignLeft
        cursor = QTextCursor(document)
        if after.strip():
            cursor.setPosition(last)
            for _ in range(len(after) - len(after.lstrip())):  # spaces and line breaks
                cursor.deleteChar()
            caption = QTextBlockFormat(plain)
            if len(after) < 300:  # a caption, not the text of the book
                caption.setTopMargin(0)
                caption.setBottomMargin(self.AFTER_CAPTION)
                caption.setTextIndent(0)
                if plain.alignment() & Qt.AlignmentFlag.AlignJustify:
                    caption.setAlignment(left)
            cursor.insertBlock(caption)
            self.set_caption(cursor.block(), plain)
        cursor.setPosition(first)
        if before.strip():
            for _ in range(len(before) - len(before.rstrip())):
                cursor.deletePreviousChar()
            cursor.insertBlock(plain)
        line = QTextBlockFormat(plain)
        line.setTextIndent(0)
        if after.strip():
            line.setBottomMargin(6)
        if plain.alignment() & Qt.AlignmentFlag.AlignJustify:
            line.setAlignment(left)
        cursor.setBlockFormat(line)

    def set_caption(self, block, plain):
        """Small print at the start of the block is a caption; what follows it in the usual size is not."""
        parts, end = block.begin(), 0
        while not parts.atEnd():
            part = parts.fragment()
            if part.text().strip():
                if QFontInfo(part.charFormat().font()).pixelSize() >= self.size_:
                    break
                end = part.position() + len(part.text().rstrip())
            parts += 1
        if not end:
            return
        cursor = QTextCursor(self.document())
        cursor.setPosition(end)
        rest = block.text()[end - block.position():]
        for _ in range(len(rest) - len(rest.lstrip())):
            cursor.deleteChar()
        if rest.strip():
            cursor.insertBlock(plain)
        for number, character in enumerate(block.text()):
            if character == "\u2028":  # line breaks come in the usual size and would push the lines apart
                cursor.setPosition(block.position() + number)
                style = cursor.charFormat()
                cursor.movePosition(QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor)
                cursor.setCharFormat(style)
        cursor.setPosition(block.position())
        look = QTextBlockFormat()
        look.setTopMargin(0)
        look.setBottomMargin(self.AFTER_CAPTION)
        look.setTextIndent(0)
        if plain.alignment() & Qt.AlignmentFlag.AlignJustify:
            look.setAlignment(Qt.AlignmentFlag.AlignLeft)
        cursor.mergeBlockFormat(look)
        cursor.setPosition(block.position() + 1)  # behind the first letter, to have its font
        self.captions.append(cursor)


def without_colors(text, fonts=True):
    """Drop colours, and fonts too, set by the book; black text would vanish in the dark theme."""
    declared = r"""(?i)(?<![\w-])(?:background-|border-(?:(?:top|right|bottom|left)-)?)?color\s*:[^;"'<>]*;?|(?<![\w-])background\s*:[^;"'<>]*;?|\b(?:bg)?color\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)"""
    # A renamed property is ignored, which is safer than cutting out font names with quotes in them.
    fonts = fonts and r"(?i)\bfont-family(?=\s*:)|(?<=\s)face(?=\s*=)"
    text = re.sub(r"<[^<>]+>", lambda tag: re.sub(declared, "", tag[0]), text)
    return re.sub(r"<[^<>]+>", lambda tag: re.sub(fonts, "x-font", tag[0]), text) if fonts else text


def known_selector(selector):
    """A selector from a book, or None. One that Qt does not know would make it drop the rest of the sheet."""
    selector = re.sub(r"(?i)(?<![\w.#-])(?:html|body)(?![\w-])", ".x-body", selector.strip())
    selector = re.sub(r"\.x-body[\s>]+(?=\.x-body)", "", selector)
    return selector if re.fullmatch(r"[\w\s.,#>*-]+", selector) else None


def width_limit(declarations, em, column, box=False):
    """(share of the column, css) for the width that a book sets, or None. em and column are in pixels.
    Qt knows only max-width in a style sheet, so a mark in the number says that the book gave a width, which also
    enlarges a small picture: a thousandth of a percent, or an odd number of pixels. A box never enlarges."""
    found, exact = [], 0
    for most, number, unit in re.findall(r"(?i)(?:^|[;\s])(max-)?width\s*:\s*(\d*\.?\d+)(%|px|r?em|pt)", declarations):
        exact = exact or int(not most)
        if unit == "%":
            found.append((float(number) / 100, float(number), "%"))
        else:
            pixels = float(number) * {"px": 1, "pt": 4 / 3}.get(unit.lower(), em)
            found.append((pixels / column, pixels, "px"))
    if re.search(r"(?i)(?:^|[;\s])width\s*:\s*auto", declarations):
        found.append((1, 100, "%"))  # takes back a width from a more general rule
    elif not exact and min(found, default=(1,))[0] >= 1:
        return None  # max-width: 100% holds for every picture
    if not found:
        return None
    share, number, unit = min(found)
    exact = 0 if box else exact
    return share, f"{number:.2f}{exact}%" if unit == "%" else f"{round(number / 2) * 2 + exact}px"


def is_exact(limit):
    """Whether width_limit marked this QTextLength as a width."""
    percent = limit.type() == QTextLength.Type.PercentageLength
    return round(limit.rawValue() * 1000) % 10 == 1 if percent else round(limit.rawValue()) % 2 == 1


class FontDelegate(QStyledItemDelegate):
    """Fonts shown in their own shape, but in the size of the other menus; Qt makes them half as big again."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.row():  # the first one is not a font
            option.font.setFamily(index.data())

    def sizeHint(self, option, index):
        # Separators too: with rows of two heights the last one is often cut, and the list hops to show it under the mouse.
        # The width does not matter, the list is as wide as its box. Qt would load every font to find it, for seconds.
        return QSize(0, 26)

    def paint(self, painter, option, index):
        if index.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "separator":
            middle = option.rect.center().y()
            painter.fillRect(option.rect.left() + 4, middle, option.rect.width() - 8, 1,
                             QColor(self.parent().window().look["border"]))
        else:
            super().paint(painter, option, index)


class Strip(QWidget):
    """The progress strip from the covers, filling up."""
    def __init__(self, start, palette):
        super().__init__()
        self.palette_ = palette
        self.setFixedHeight(4)
        self.part = 1.0
        if animations_enabled():
            self.part = start
            self.motion = QVariantAnimation(self, startValue=float(start), endValue=1.0, duration=900)
            self.motion.setEasingCurve(QEasingCurve.Type.OutQuart)
            self.motion.valueChanged.connect(self.move_to)
            QTimer.singleShot(250, self, self.motion.start)

    def move_to(self, part):
        self.part = part
        self.update()

    def paintEvent(self, event):
        draw_progress(QPainter(self), self.rect(), {"progress": self.part}, QColor(self.palette_["border"]), self.palette_["accent"])


class Title(QLabel):
    """One line that gets shorter with the window."""
    def paintEvent(self, event):
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        QPainter(self).drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, text)


class FontList(QComboBox):
    """Our fonts, and those of the system from the moment somebody wants to choose: to find them takes a second."""
    full = False

    def __init__(self, **options):
        super().__init__(**options)
        self.setItemDelegate(FontDelegate(self))
        self.addItem(tr("Písmo vydavatele"), PUBLISHER)
        self.insertSeparator(1)
        for family in (*SERIF, *SANS):
            self.addItem(family, family)
        self.insertSeparator(self.count())
        self.ours = self.count()

    def choose(self, family):
        with QSignalBlocker(self):
            if self.findData(family) < 0 and not self.full:
                self.addItem(family, family)
            self.setCurrentIndex(self.findData(family))

    def fill(self):
        if self.full:
            return
        self.full, chosen = True, self.currentData()
        with QSignalBlocker(self):
            while self.count() > self.ours:
                self.removeItem(self.ours)
            for family in QFontDatabase.families(QFontDatabase.WritingSystem.Latin):
                if family not in (*SERIF, *SANS) and not family.startswith("@") and QFontDatabase.isSmoothlyScalable(family):
                    self.addItem(family, family)
        self.choose(chosen)

    def showPopup(self):
        self.fill()
        super().showPopup()

    def focusInEvent(self, event):
        self.fill()  # the arrow keys change the font without opening the list
        super().focusInEvent(event)


class Reader(QDialog):
    SIZE, SMALLEST, LARGEST = 18, 12, 40  # text height in pixels
    WIDTHS = range(48, 101, 4)  # letters in a line
    MOST = 500  # found places in the list
    look = colors  # the colours of this window

    def __init__(self, parent, title, book, settings, file_id=None, place=None, entry=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle(title)
        self.resize(860, 900)
        load_fonts()
        self.book, self.settings, self.file_id = book, settings, file_id
        self.entry = dict(entry) if entry else None  # the book in the catalog
        self.end = None  # the closing page, once the book is finished
        self.reading = reading = QFrame(objectName="reading")  # its shortcuts sleep while the closing page is shown
        self.loaded = {}  # font file in the book: (number, family)
        self.place = place  # where to continue; cleared once the page is there
        self.trail, self.hunting = [], False  # (section, position) of the places left by a link; whether a search left one
        self.page = Page(accessibleName=title)
        self.page.book = book
        self.page.zoomed.connect(self.zoom)
        self.page.leafed.connect(self.step)
        self.page.moved.connect(self.show_position)
        self.page.setOpenLinks(False)
        self.page.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.page.document().setDocumentMargin(48)
        self.page.anchorClicked.connect(self.follow)
        self.back = icon_button("left", tr("Předchozí část"), "flat")
        self.forward = icon_button("right", tr("Další část"), "flat")
        for button, keys, step in ((self.back, "Ctrl+Left", -1), (self.forward, "Ctrl+Right", 1)):
            button.setParent(self.page)
            button.clicked.connect(lambda _=False, step=step: self.step(step))
            QShortcut(QKeySequence(keys), reading, lambda step=step: self.go(self.page.chapter + step))
        self.page.arrows = self.back, self.forward
        for keys, step in (("Left", -1), ("Right", 1)):  # only in the text: sliders and the contents need these keys
            QShortcut(QKeySequence(keys), self.page, lambda step=step: self.step(step),
                      context=Qt.ShortcutContext.WidgetShortcut)
        for keys, step in (("Ctrl+-", -1), ("Ctrl++", 1), ("Ctrl+=", 1)):
            QShortcut(QKeySequence(keys), reading, lambda step=step: self.zoom(step))
        QShortcut(QKeySequence("Alt+Left"), reading, self.go_back)
        QShortcut(QKeySequence("Ctrl+0"), reading, lambda: self.change_text(reader_size=self.SIZE))
        self.entries, self.sizes = book.contents(), book.sizes()
        self.build_contents()
        self.show_contents = icon_button("list", tr("Obsah"), "flat", checkable=True)
        self.show_contents.toggled.connect(self.open_contents)
        self.show_contents.setVisible(len(self.entries) > 1)
        self.build_finder()
        self.show_finder = icon_button("search", tr("Hledat v knize"), "flat", checkable=True)
        self.show_finder.toggled.connect(self.open_finder)
        QShortcut(QKeySequence("Ctrl+F"), reading, self.start_search)
        for keys, step in (("F3", 1), ("Shift+F3", -1)):
            QShortcut(QKeySequence(keys), reading, lambda step=step: self.next_hit(step))
        self.show_panel = QPushButton("Aa", objectName="flat", checkable=True, autoDefault=False,
                                      accessibleName=tr("Nastavení čtení"), toolTip=tr("Nastavení čtení"))
        self.show_panel.setStyleSheet("font-size: 15px; font-weight: 600; min-height: 20px;")
        self.show_panel.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.show_panel.toggled.connect(self.open_panel)
        name = Title(title)
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        left = QHBoxLayout()
        left.addWidget(self.show_contents)
        left.addWidget(self.show_panel)
        left.addWidget(self.show_finder)
        left.addStretch()
        self.top = top = QGridLayout()
        top.setContentsMargins(8, 8, 8, 8)
        top.addLayout(left, 0, 0)
        top.addWidget(name, 0, 1)
        top.setColumnStretch(1, 1)
        for column in (0, 2):  # as much on the right as on the left, so that the title is in the middle
            top.setColumnMinimumWidth(column, 132)
        self.position = label(muted=True)
        self.position.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.done_reading = QPushButton(tr("Dočteno"), objectName="primary", autoDefault=False)
        self.done_reading.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.done_reading.clicked.connect(self.finish)
        bottom = QGridLayout()
        bottom.setContentsMargins(16, 4, 16, 8)
        bottom.setRowMinimumHeight(0, 30)  # the same with and without the button
        bottom.addWidget(self.position, 0, 1)
        bottom.addWidget(self.done_reading, 0, 2, Qt.AlignmentFlag.AlignRight)
        self.undo = QPushButton(tr("Zpět"), objectName="flat", autoDefault=False, toolTip=tr("Zpět na místo, odkud jste sem přišli") + " (Alt+←)")
        self.undo.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.undo.clicked.connect(self.go_back)
        self.undo.hide()
        bottom.addWidget(self.undo, 0, 0, Qt.AlignmentFlag.AlignLeft)
        bottom.setColumnStretch(1, 1)
        side_width = max(self.undo.sizeHint().width(), self.done_reading.sizeHint().width())
        for column in (0, 2):  # keep the position centred without overlapping the buttons
            bottom.setColumnMinimumWidth(column, side_width)
        self.split = split = QSplitter()
        for part in (self.side, self.search, self.page):
            split.addWidget(part)
        split.setStretchFactor(2, 1)
        split.setSizes([280, 280, 580])
        layout = QVBoxLayout(reading)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(top)
        layout.addWidget(split, 1)
        layout.addLayout(bottom)
        self.build_panel()
        self.pages = QStackedLayout(self)
        self.pages.addWidget(reading)
        self.ahead = QTimer(self, interval=0)
        self.ahead.timeout.connect(lambda: next(self.coming, None) or self.ahead.stop())
        self.recolor(load=False)
        self.show_text()
        self.go(place[0] if place and place[0] < len(book.chapters) else 0)
        self.place = place
        self.saver = QTimer(self, singleShot=True, interval=2000)  # a power cut must not cost the reader the place
        self.saver.timeout.connect(self.remember)
        self.page.verticalScrollBar().valueChanged.connect(lambda: self.saver.start())
        self.finished.connect(self.leave)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self, self.continue_reading)  # the text has its final width only now

    def continue_reading(self):
        if self.place:
            self.page.scroll_to(min(self.place[1], self.page.document().characterCount() - 1))
            self.place = None
        elif self.page.paged:
            self.page.scroll_to(self.page.mark)

    def finish(self):
        if self.save(status="read"):
            self.show_panel.setChecked(False)
            self.show_end()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.show_panel.isChecked():
            self.show_panel.setChecked(False)  # Escape leaves the panel first, then the book
        elif event.key() == Qt.Key.Key_Escape and self.side.isAncestorOf(self.focusWidget()):
            self.show_contents.setChecked(False)
        elif event.key() == Qt.Key.Key_Escape and self.show_finder.isChecked():
            self.show_finder.setChecked(False)
        else:
            super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_panel()

    def save(self, **values):
        try:
            self.settings.update(self.entry["id"], **values)
        except Exception as error:
            message(self, tr("Změnu se nepodařilo uložit"), explain(error), icon=QMessageBox.Icon.Warning)
            return False
        return True

    def show_end(self):
        self.end = QFrame(objectName="end")
        cover, picture = QLabel(), cover_pixmap(self.entry, QSize(200, 300), self.devicePixelRatioF())
        strip = Strip(self.entry["progress"] or 0, self.look)  # from where this sitting began
        if picture:
            cover.setPixmap(picture)
            strip.setFixedWidth(picture.deviceIndependentSize().toSize().width())
        strip.setVisible(bool(picture))
        title, author = Heading(self.entry["title"]), label(self.entry["author"] or tr("Neznámý autor"), muted=True)
        note = label(tr("Označeno jako přečtené. Přečtených knih v katalogu: {}").format(self.settings.count_read()), muted=True)
        self.stars, stars = star_buttons(self.rate), QHBoxLayout()
        show_stars(self.stars, self.entry["rating"], self.look)
        stars.setSpacing(0)
        back, close = QPushButton(tr("Ještě nedočteno"), autoDefault=False), QPushButton(tr("Zavřít knihu"), objectName="primary")
        back.clicked.connect(self.reopen)
        close.clicked.connect(self.accept)
        close.setDefault(True)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        for row, widgets in ((stars, self.stars), (buttons, (back, close))):
            row.addStretch()
            for widget in widgets:
                row.addWidget(widget)
            row.addStretch()
        column = QVBoxLayout(self.end)
        column.setContentsMargins(24, 24, 24, 24)
        column.setSpacing(0)
        column.addStretch()
        for item, space in ((cover, 0), (strip, 24), (title, 2), (author, 20), (label(tr("Jak se vám líbila?")), 2),
                            (stars, 20), (note, 16), (buttons, 0)):
            if isinstance(item, QHBoxLayout):
                column.addLayout(item)
            elif item in (cover, strip):
                column.addWidget(item, 0, Qt.AlignmentFlag.AlignHCenter)
            else:
                item.setAlignment(Qt.AlignmentFlag.AlignCenter)
                column.addWidget(item)
            column.addSpacing(space)
        column.addStretch()
        self.pages.addWidget(self.end)
        self.pages.setCurrentWidget(self.end)
        close.setFocus()

    def rate(self, number):
        rating = 0 if number == self.entry["rating"] else number
        if self.save(rating=rating):
            self.entry["rating"] = rating
            show_stars(self.stars, rating, self.look)

    def reopen(self):
        if self.save(status="reading"):
            self.pages.removeWidget(self.end)
            self.end.deleteLater()
            self.end = None
            self.page.setFocus()

    def remember(self):
        if self.end:
            self.settings.set_place(self.file_id, 0, 0)  # a finished book starts from the beginning next time
        elif self.file_id and not self.place:
            position = self.page.top()
            self.settings.set_place(self.file_id, self.page.chapter, position, self.progress(position))

    def progress(self, position):
        """How much of the book is above the top line, by the size of its parts."""
        chapter, bar = self.page.chapter, self.page.verticalScrollBar()
        if chapter == len(self.sizes) - 1 and bar.value() == bar.maximum():
            return 1.0
        part = position / max(1, self.page.document().characterCount())
        return (sum(self.sizes[:chapter]) + self.sizes[chapter] * part) / max(1, sum(self.sizes))

    def leave(self):
        self.saver.stop()
        self.ahead.stop()
        self.seeker.stop()
        self.slow.stop()
        self.delay.stop()
        self.page.later.stop()
        QApplication.instance().removeEventFilter(self)
        try:
            self.remember()
        finally:
            self.book.close()
            # Books carry cut down fonts under common names; the next book must not get this one's.
            for number, _ in self.loaded.values():
                if number >= 0:
                    QFontDatabase.removeApplicationFont(number)

    def build_contents(self):
        """The book, a filter and the chapters, those of a part under it."""
        self.side = QFrame(objectName="contents")
        heading, self.close_contents = label(tr("Obsah")), icon_button("close", tr("Zavřít obsah"), "flat")
        heading.setObjectName("group")
        self.close_contents.clicked.connect(lambda: self.show_contents.setChecked(False))
        top = QHBoxLayout()
        top.addWidget(heading, 1)
        top.addWidget(self.close_contents)
        column = QVBoxLayout(self.side)
        column.setContentsMargins(12, 8, 8, 8)
        column.setSpacing(10)
        column.addLayout(top)
        if self.entry:
            row, names = QHBoxLayout(), QVBoxLayout()
            row.setSpacing(12)
            names.setSpacing(2)
            if picture := cover_pixmap(self.entry, QSize(44, 66), self.devicePixelRatioF()):
                cover = QLabel()
                cover.setPixmap(picture)
                row.addWidget(cover)
            title = label(self.entry["title"])
            title.setObjectName("strong")
            names.addStretch()
            names.addWidget(title)
            names.addWidget(label(self.entry["author"] or tr("Neznámý autor"), muted=True))
            names.addStretch()
            row.addLayout(names, 1)
            column.addLayout(row)
        self.wanted = QLineEdit(placeholderText=tr("Hledat v obsahu…"), accessibleName=tr("Hledat v obsahu"), clearButtonEnabled=True)
        self.wanted.textChanged.connect(self.filter_contents)
        column.addWidget(self.wanted)
        self.contents = QTreeWidget(objectName="contents", accessibleName=tr("Obsah"), headerHidden=True, indentation=16)
        self.contents.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items, above = [], []  # above: the open parts, each with its level
        for number, (name, _, _, level) in enumerate(self.entries):
            while above and above[-1][0] >= level:
                above.pop()
            item = QTreeWidgetItem(above[-1][1] if above else self.contents, [name])
            item.setToolTip(0, html.escape(name))  # long names are cut
            item.setData(0, Qt.ItemDataRole.UserRole, number)
            self.items.append(item)
            above.append((level, item))
        self.contents.setRootIsDecorated(any(item.childCount() for item in self.items))
        self.contents.expandAll()
        self.contents.itemActivated.connect(self.open_entry)
        self.contents.itemClicked.connect(self.open_entry)
        column.addWidget(self.contents, 1)
        self.side.hide()

    def open_contents(self, on):
        def show():
            self.side.setVisible(on)
            self.split.refresh()  # the text gets its new width now, not in the next event
        self.keep_line(show)
        if on:
            self.show_panel.setChecked(False)
            self.show_finder.setChecked(False)
            self.contents.setFocus()
            self.contents.scrollToItem(self.contents.currentItem())
        else:
            self.wanted.clear()
            self.page.setFocus()

    def filter_contents(self, text):
        """A part stays when something in it is found, and everything in a part that is found itself."""
        words = folded(text).split()

        def look(item, inside=False):
            found = inside or all(word in folded(item.text(0)) for word in words)
            below = [look(item.child(i), found) for i in range(item.childCount())]
            item.setHidden(not (found or any(below)))
            return found or any(below)
        for i in range(self.contents.topLevelItemCount()):
            look(self.contents.topLevelItem(i))
        if words:
            self.contents.expandAll()

    def open_entry(self, item):
        self.leave_trail()
        self.go(*self.entries[item.data(0, Qt.ItemDataRole.UserRole)][1:3])

    def build_finder(self):
        """A field and what was found in the text of the book, under the names of the chapters."""
        self.search, self.texts = QFrame(objectName="contents"), {}  # the plain text of the parts, kept for the next search
        self.hits, self.hit, self.pattern, self.simple = [], None, None, None
        heading, self.close_finder = label(tr("Hledat v knize")), icon_button("close", tr("Zavřít hledání"), "flat")
        heading.setObjectName("group")
        self.close_finder.clicked.connect(lambda: self.show_finder.setChecked(False))
        self.sought = QLineEdit(placeholderText=tr("Slovo nebo část věty…"), accessibleName=tr("Hledat v knize"), clearButtonEnabled=True)
        self.sought.returnPressed.connect(
            lambda: self.next_hit(-1 if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier else 1))
        self.count = label(muted=True)
        self.found = QTextBrowser(objectName="found", openLinks=False, accessibleName=tr("Nalezená místa"))
        self.found.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.found.document().setDocumentMargin(0)
        self.found.anchorClicked.connect(self.open_hit)
        self.delay = QTimer(self, singleShot=True, interval=300)  # the user is still writing
        self.delay.timeout.connect(self.seek)
        self.sought.textChanged.connect(lambda: self.delay.start())
        self.seeker = QTimer(self, interval=0)
        self.seeker.timeout.connect(self.seek_on)
        top, row, column = QHBoxLayout(), QHBoxLayout(), QVBoxLayout(self.search)
        top.addWidget(heading, 1)
        top.addWidget(self.close_finder)
        row.addWidget(self.count, 1)
        for name, text, step in (("up", tr("Předchozí výskyt"), -1), ("down", tr("Další výskyt"), 1)):
            button = icon_button(name, text, "flat")
            button.clicked.connect(lambda _=False, step=step: self.next_hit(step))
            row.addWidget(button)
        column.setContentsMargins(12, 8, 8, 8)
        column.setSpacing(10)
        column.addLayout(top)
        column.addWidget(self.sought)
        column.addLayout(row)
        column.addWidget(self.found, 1)
        self.search.hide()

    def start_search(self):
        self.show_finder.setChecked(True)
        self.sought.setFocus()
        self.sought.selectAll()

    def open_finder(self, on):
        def show():
            self.search.setVisible(on)
            self.split.refresh()
        self.keep_line(show)
        if on:
            self.show_panel.setChecked(False)
            self.show_contents.setChecked(False)
            self.sought.setFocus()
        else:
            self.page.setFocus()
        self.mark_hits()

    def seek(self):
        """Start a search. It goes on part by part between other events, so that the window never stops."""
        self.delay.stop()
        wanted = self.sought.text().strip()
        self.hits, self.hit, self.pattern, self.seen = [], None, finder(wanted) if len(wanted) > 1 else None, 0
        self.hunting = False
        self.start = self.reading_place()  # from here to the end of the book, then from its beginning
        self.shown = time.monotonic()
        self.seeker.start() if self.pattern else self.seeker.stop()
        self.list_hits()
        self.mark_hits()

    def seek_on(self):
        first_chapter, skipped = self.start
        chapter = (first_chapter + self.seen) % len(self.book.chapters)
        if chapter not in self.texts:
            try:
                text = catalog.plain_text(catalog.BLOCK.sub("\n", self.book.html(chapter, True))) or ""  # words of two blocks stay apart
            except Exception:  # a damaged part must not hide what is in the others
                text = ""
            self.texts[chapter] = text, flat(text)
        text, simple = self.texts[chapter]
        numbered = enumerate(self.pattern.finditer(simple))
        if self.seen == 0:
            numbered = itertools.islice(numbered, skipped, None)
        elif self.seen == len(self.book.chapters):  # the first section again, for what was above
            numbered = itertools.islice(numbered, skipped)
        found = []
        for number, match in itertools.islice(numbered, self.MOST - len(self.hits)):
            first, last = match.span()
            found.append((chapter, number, text[max(0, first - 60):first], text[first:last], text[last:last + 90]))
        at = bisect.bisect_left(self.hits, found[0]) if found else 0  # the list keeps the order of the book
        self.hits[at:at] = found
        if self.hit is not None and at <= self.hit:
            self.hit += len(found)
        self.seen += 1
        if self.seen > len(self.book.chapters) or len(self.hits) == self.MOST:
            self.seeker.stop()
        if not self.seeker.isActive() or time.monotonic() - self.shown > 0.3:
            self.list_hits()
            self.shown = time.monotonic()

    def list_hits(self):
        def cut(text, start):
            """Whole words from the end or the start of the text around a hit."""
            text = re.sub(r"\s+", " ", text)
            parts = text.partition(" ") if start else text.rpartition(" ")
            whole = parts[2] if start else parts[0]
            return html.escape(whole if len(text) > 50 and whole else text)
        lines, before = [], None
        for number, (chapter, match, left, words, right) in enumerate(self.hits):
            if chapter != before:
                before = chapter
                name = next((e[0] for e in self.entries if e[1] == chapter), None) or next(
                    (e[0] for e in reversed(self.entries) if e[1] < chapter), tr("Část {}").format(chapter + 1))
                lines.append(f'<p style="margin: 10px 0 4px 0; color: {self.look["muted"]}"><b>{html.escape(name)}</b></p>')
            paper = f'; background-color: {self.look["selected"]}' if number == self.hit else ""
            lines.append(f'<p style="margin: 0 0 8px 0{paper}"><a name="h{number}"></a><a href="{chapter}-{match}" style="color: {self.look["text"]}; '
                         f'text-decoration: none">{cut(left, True)}<b>{html.escape(words)}</b>{cut(right, False)}</a></p>')
        bar, count = self.found.verticalScrollBar(), len(self.hits)
        place = bar.value()
        self.found.setHtml("".join(lines))
        bar.setValue(place)
        self.count.setText(
            "" if not self.pattern else tr("Hledám…") if self.seeker.isActive() and not count
            else tr("{} z {}").format(self.hit + 1, count) if self.hit is not None
            else tr("Nejbližších {} výskytů").format(count) if count == self.MOST
            else tr("Výskytů: {}").format(count) if count else tr("Nic nenalezeno"))

    def next_hit(self, step):
        if self.delay.isActive():
            self.seek()
        elif not self.show_finder.isChecked():
            self.start_search()
        while self.seeker.isActive() and not self.hits:
            self.seek_on()
        if self.hits:
            here = self.hit
            if here is None:
                place = self.reading_place()
                here = next((i for i, hit in enumerate(self.hits) if hit[:2] >= place), 0) - (step > 0)
            self.show_hit((here + step) % len(self.hits))
            self.found.scrollToAnchor(f"h{self.hit}")

    def reading_place(self):
        """(section, number of the first match in it that is not above the shown text)"""
        top, (_, places, wide) = self.page.top(), self.matches()
        return self.page.chapter, bisect.bisect_left(places, top, key=lambda place: place[0] + bisect.bisect_left(wide, place[0]))

    def matches(self):
        """What was found in the shown section: (its flat text, [(start, end)], places of letters that take two in Qt)"""
        if self.simple is None:
            text = self.page.document().toRawText()
            self.simple = flat(text), [i for i, c in enumerate(text) if ord(c) > 0xFFFF]
        simple, wide = self.simple
        return simple, [match.span() for match in self.pattern.finditer(simple)] if self.pattern else [], wide

    def open_hit(self, url):
        """The link names the place in the book; its number in the list changes while the search goes on."""
        place = tuple(map(int, url.toString().split("-")))
        found = next((i for i, hit in enumerate(self.hits) if hit[:2] == place), None)
        if found is not None:
            self.show_hit(found)

    def show_hit(self, number):
        focus = self.focusWidget()
        if not self.hunting:  # back leads to where the search began, not through all that it found
            self.leave_trail()
            self.hunting = True
        self.hit = number
        chapter = self.hits[number][0]
        if chapter != self.page.chapter:
            self.go(chapter)
        self.list_hits()
        if (position := self.mark_hits()) is not None:
            self.page.scroll_to(position, self.page.height() // 3)
        if focus:
            focus.setFocus()

    def mark_hits(self):
        """Colour what was found in the shown part. Returns the position of the current hit."""
        marks, current = [], None
        if self.pattern and self.show_finder.isChecked():
            simple, places, wide = self.matches()
            chosen = None
            if places and self.hit is not None and self.hits[self.hit][0] == self.page.chapter:
                _, number, left, _, right = self.hits[self.hit]
                squeeze = lambda part: re.sub(r"[\s\ufffc\ufdd0\ufdd1]", "", flat(part))
                left, right = squeeze(left)[-20:], squeeze(right)[:20]
                # The page can lack hidden parts or have more; the words around tell which one it is.
                near = sorted(range(len(places)), key=lambda i: abs(i - number))[:200]
                chosen = min(near, key=lambda i: (
                    squeeze(simple[max(0, places[i][0] - 60):places[i][0]])[-20:] != left, squeeze(simple[places[i][1]:places[i][1] + 60])[:20] != right,
                    abs(i - number)))
            start = max(0, (self.reading_place()[1] if chosen is None else chosen) - 1000)  # more marks would be slow
            for i, (first, last) in enumerate(places[start:start + 2000], start):
                mark = QTextEdit.ExtraSelection()
                mark.cursor = QTextCursor(self.page.document())
                mark.cursor.setPosition(first + bisect.bisect_left(wide, first))
                mark.cursor.setPosition(last + bisect.bisect_left(wide, last), QTextCursor.MoveMode.KeepAnchor)
                mark.format.setBackground(QColor(self.look["accent" if i == chosen else "selected"]))
                if i == chosen:
                    mark.format.setForeground(QColor(self.look["page"]))
                    current = mark.cursor.selectionStart()
                marks.append(mark)
        self.page.setExtraSelections(marks)
        return current

    def zoom(self, steps):
        self.change_text(reader_size=min(max(self.page.size_ + 2 * steps, self.SMALLEST), self.LARGEST))

    def build_panel(self):
        """How the text looks. Lies over the page, so that opening it does not move the text."""
        self.page.ensurePolished()
        self.theme_font = self.page.font().family()
        sheet = QWidget(objectName="sheet")
        column = QVBoxLayout(sheet)
        column.setContentsMargins(16, 14, 16, 14)
        column.setSpacing(8)
        heading = label(tr("Nastavení čtení"))
        heading.setObjectName("group")
        column.addWidget(heading)

        column.addSpacing(8)
        column.addWidget(label(tr("Barva stránky"), muted=True))
        self.swatches, row = {}, QHBoxLayout()
        row.setSpacing(6)
        for key, (name, palette) in PAGES.items():
            button = self.swatches[key] = QToolButton(objectName="swatch", checkable=True, text=tr(name))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIcon(self.swatch(palette))
            button.setIconSize(QSize(26, 26))
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda _=False, key=key: self.change_text(reader_page=key))
            row.addWidget(button)
        column.addLayout(row)

        self.sliders, self.sliding = {}, {}
        self.slow = QTimer(self, singleShot=True, interval=150)  # a long section takes a while, so wait for the mouse to rest
        self.slow.timeout.connect(self.settle)
        self.smaller, self.larger = QPushButton("A"), QPushButton("A")
        for button, name, keys, size, step in ((self.smaller, tr("Zmenšit písmo"), "Ctrl+-", 12, -1),
                                               (self.larger, tr("Zvětšit písmo"), "Ctrl++", 18, 1)):
            button.setAccessibleName(name)
            button.setToolTip(f"{name} ({keys})")
            button.setStyleSheet(f"font-size: {size}px; padding: 0;")
            button.setFixedSize(34, 30)
            button.clicked.connect(lambda _=False, step=step: self.zoom(step))
        for key, name, values, before, after in (
                ("reader_size", tr("Velikost písma"), range(self.SMALLEST, self.LARGEST + 1, 2), self.smaller, self.larger),
                ("reader_spacing", tr("Řádkování"), Page.SPACINGS, None, None),
                ("reader_width", tr("Šířka textu"), self.WIDTHS, None, None)):
            slider = QSlider(Qt.Orientation.Horizontal, maximum=len(values) - 1, pageStep=1, accessibleName=name)
            slider.valueChanged.connect(lambda at, key=key: self.slide(key, at))
            slider.sliderReleased.connect(self.settle)
            shown = label()
            shown.setWordWrap(False)
            self.sliders[key] = slider, values, shown
            title, row = QHBoxLayout(), QHBoxLayout()
            title.addWidget(label(name, muted=True), 1)
            title.addWidget(shown)
            for widget in filter(None, (before, slider, after)):
                row.addWidget(widget, widget is slider)
            column.addSpacing(8)
            column.addLayout(title)
            column.addLayout(row)

        column.addSpacing(8)
        column.addWidget(label(tr("Písmo"), muted=True))
        self.kinds, row = [], QHBoxLayout()
        row.setSpacing(0)
        for name, (family, *_), style in ((tr("Patkové"), SERIF, "left"), (tr("Bezpatkové"), SANS, "right")):
            button = QPushButton(name, objectName=style, checkable=True, toolTip=family)
            button.setStyleSheet(f'QPushButton {{ font-family: "{family}"; font-size: 14px; min-height: 20px; }}')
            button.clicked.connect(lambda _=False, family=family: self.change_text(reader_font=family))
            self.kinds.append(button)
            row.addWidget(button, 1)
        column.addLayout(row)
        self.fonts = FontList(accessibleName=tr("Písmo"))
        self.fonts.setStyleSheet("QComboBox { combobox-popup: 0; }")  # a scrolling list, not all fonts at once
        self.fonts.setMaxVisibleItems(15)
        self.fonts.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.fonts.currentIndexChanged.connect(lambda: self.change_text(reader_font=self.fonts.currentData()))
        column.addWidget(self.fonts)

        column.addSpacing(8)
        column.addWidget(label(tr("Zarovnání"), muted=True))
        self.sides, row = {}, QHBoxLayout()
        row.setSpacing(0)
        for side, name, hint, style in ((None, tr("Podle knihy"), tr("Zarovnání, jaké má kniha"), "left"),
                                        ("left", tr("Vlevo"), tr("Na levý prapor"), "middle"),
                                        ("justify", tr("Do bloku"), tr("Oba okraje rovné"), "right")):
            button = self.sides[side] = QPushButton(name, objectName=style, checkable=True, toolTip=hint)
            button.clicked.connect(lambda _=False, side=side: self.change_text(reader_align=side))
            row.addWidget(button, 1)
        column.addLayout(row)

        column.addSpacing(8)
        column.addWidget(label(tr("Pohyb v knize"), muted=True))
        self.ways, row = {}, QHBoxLayout()
        row.setSpacing(0)
        for paged, name, style in ((False, tr("Posouvat"), "left"), (True, tr("Listovat stránky"), "right")):
            button = self.ways[paged] = QPushButton(name, objectName=style, checkable=True)
            button.clicked.connect(lambda _=False, paged=paged: self.change_text(reader_paged=paged))
            row.addWidget(button, 1)
        column.addLayout(row)

        column.addSpacing(8)
        self.normalize = QCheckBox(tr("Normalizovat"))
        self.normalize.clicked.connect(lambda on: self.change_text(reader_normalize=on))
        column.addWidget(self.normalize)
        note = label(tr("Stejný vzhled pro všechny knihy. Bez něj se čtečka řídí styly knihy."), muted=True)
        self.normalize.setAccessibleDescription(note.text())
        column.addWidget(note)

        column.addSpacing(12)
        reset, close = QPushButton(tr("Výchozí nastavení"), objectName="link"), QPushButton(tr("Hotovo"), objectName="primary")
        reset.clicked.connect(lambda: self.change_text(reader_page=None, reader_size=self.SIZE, reader_spacing=Page.SPACING,
                                                       reader_width=Page.LINE, reader_font=None, reader_align=None, reader_paged=False,
                                                       reader_normalize=True))
        close.clicked.connect(lambda: self.show_panel.setChecked(False))
        row = QHBoxLayout()
        row.addWidget(reset)
        row.addStretch()
        row.addWidget(close)
        column.addLayout(row)
        for button in sheet.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.panel = QScrollArea(self.reading, objectName="panel", widgetResizable=True)  # scrolls in a low window
        self.panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.panel.setWidget(sheet)
        self.panel.hide()

    @staticmethod
    def swatch(palette):
        """A bit of the page with its text."""
        picture = QPixmap(52, 52)
        picture.setDevicePixelRatio(2)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(palette["blank"]))
        painter.setBrush(QColor(palette["page"]))
        painter.drawRoundedRect(QRectF(0.5, 0.5, 25, 25), 5, 5)
        painter.setPen(QColor(palette["text"]))
        painter.setFont(QFont(SERIF[0], 10))
        painter.drawText(QRectF(0, 0, 26, 26), Qt.AlignmentFlag.AlignCenter, "a")
        painter.end()
        return QIcon(picture)

    def eventFilter(self, thing, event):
        """Only while the settings are open: a click anywhere else in the window closes them. They hold at once."""
        if (event.type() == QEvent.Type.MouseButtonPress and thing.isWidgetType() and thing.window() is self
                and self.show_panel.isChecked() and not any(  # the button closes them itself
                    part.rect().contains(part.mapFromGlobal(event.globalPosition().toPoint())) for part in (self.panel, self.show_panel))):
            self.show_panel.setChecked(False)
        return super().eventFilter(thing, event)

    def open_panel(self, on):
        self.panel.setVisible(on)
        if on:
            QApplication.instance().installEventFilter(self)
        else:
            QApplication.instance().removeEventFilter(self)
        if on:
            self.show_contents.setChecked(False)  # they would lie over each other
            self.show_finder.setChecked(False)
            self.place_panel()
            self.panel.raise_()
            next(b for b in self.swatches.values() if b.isChecked()).setFocus()
        else:
            self.page.setFocus()

    def place_panel(self):
        top = self.top.sizeHint().height()
        height = self.panel.widget().sizeHint().height() + 2 * self.panel.frameWidth() + 10
        self.panel.setGeometry(8, top, 330, min(height, self.reading.height() - top - 8))

    def recolor(self, load=True):
        """The colours of the application, unless the reader has its own."""
        own = PAGES.get(self.settings.get("reader_page"))
        self.look = dict(own[1] if own else colors)
        sheet = STYLE % {**self.look, "assets": ASSETS} if own else ""
        if sheet != self.styleSheet():
            self.setStyleSheet(sheet)
        for button, name in ((self.show_contents, "list"), (self.close_contents, "close"), (self.show_finder, "search"),
                             (self.close_finder, "close"), (self.back, "left"), (self.forward, "right"), (self.undo, "undo")):
            button.setIcon(icon(name, palette=self.look))
        for key, button in self.swatches.items():
            button.setChecked(PAGES[key][1] is own[1] if own else PAGES[key][1]["page"] == colors["page"])
        self.list_hits()
        if load:
            self.keep_line(self.load)  # links have their colour in the text

    def keep_line(self, action):
        """Do something that moves the text and come back to the same line."""
        bar = self.page.verticalScrollBar()
        top = self.page.mark if self.page.paged else self.page.cursorForPosition(QPoint(0, 0)).position() if bar.value() else 0
        action()
        if top or self.page.paged and self.isVisible():
            self.page.scroll_to(top)

    def slide(self, key, at):
        slider, values, shown = self.sliders[key]
        self.sliding = {key: values[at]}
        shown.setText(decimal(values[at]))
        self.slow.start() if slider.isSliderDown() else self.settle()

    def settle(self):
        self.slow.stop()
        values, self.sliding = self.sliding, {}
        if values:
            self.change_text(**values)

    def change_text(self, **values):
        def change():
            for key, value in values.items():
                self.settings.set(key, value)
            if "reader_page" in values:
                self.recolor(load=False)
            reload = values.keys() & {"reader_paged", "reader_font", "reader_page", "reader_align", "reader_normalize", "reader_size"} or (
                "reader_width" in values and not self.settings.get("reader_normalize", True))  # sizes and margins are in pixels
            if reload and self.page.pages:  # else Qt would lay out the old text once more; a scroll bar that goes and comes costs more
                self.page.typeset("", True, False)
            self.show_text()
            self.load() if reload else self.page.space_lines()
        with waiting(self.sizes[self.page.chapter]):
            self.keep_line(change)

    def show_text(self):
        self.page.size_ = size = self.settings.get("reader_size", self.SIZE)
        font = self.settings.get("reader_font")  # none: the one from the theme
        family = f'font-family: "{font}";' if font and font != PUBLISHER and not re.search(r"['\"\\{};]", font) else ""
        self.page.setStyleSheet(f"QTextBrowser {{ font-size: {size}px; {family} }}")
        self.page.letters = self.settings.get("reader_width", Page.LINE)
        self.page.paged = paged = self.settings.get("reader_paged", False)
        self.page.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff if paged else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        for on, button in self.ways.items():
            button.setChecked(on == paged)
        for button, name in ((self.back, tr("Předchozí stránka") if paged else tr("Předchozí část")),
                             (self.forward, tr("Další stránka") if paged else tr("Další část"))):
            button.setToolTip(name)
            button.setAccessibleName(name)
        self.show_position()
        self.page.fit()
        spacing = self.settings.get("reader_spacing", Page.SPACING)
        self.page.spacing = spacing if spacing in Page.SPACINGS else Page.SPACING
        self.page.publisher = font == PUBLISHER
        self.page.alignment = self.settings.get("reader_align")
        for side, button in self.sides.items():
            button.setChecked(side == self.page.alignment)
        for value, (slider, values, shown) in zip((size, self.page.spacing, self.page.letters), self.sliders.values()):
            text = decimal(value)
            shown.setText(text)
            slider.setAccessibleDescription(text)
            with QSignalBlocker(slider):
                slider.setValue(min(range(len(values)), key=lambda at: abs(values[at] - value)))
        for families, button in zip((SERIF, SANS), self.kinds):
            button.setChecked((font or self.theme_font) in families)
        self.fonts.choose(font or self.theme_font)
        self.normalize.setChecked(self.settings.get("reader_normalize", True))
        self.smaller.setEnabled(size > self.SMALLEST)
        self.larger.setEnabled(size < self.LARGEST)

    def load(self):
        own, chapter = self.settings.get("reader_font") != PUBLISHER, self.page.chapter
        normalize = self.settings.get("reader_normalize", True)
        self.page.sketches = {}
        rules = f"a {{ color: {self.look['accent']}; }}\nimg {{ max-width: 100%; }}\nfigcaption {{ font-size: small; }}\n"
        indent, found = round(catalog.QUOTE * self.page.size_), []
        rules += (f"blockquote {{ margin: 12px {indent}px; }}\nli {{ margin-bottom: {0.35 * self.page.size_:.0f}px; }}\n"
                  f"dt {{ font-weight: bold; }}\ndd {{ margin-left: {indent}px; }}\n")
        for level in range(1, 7):
            above, below = self.page.heading_margins(level)
            rules += (f"h{level} {{ font-size: {catalog.TAG_SIZES[f'h{level}'] * self.page.size_:.0f}px; font-weight: bold; "
                      f"margin-top: {above}px; margin-bottom: {below}px; }}\n")
        try:
            text, found = self.book.html(chapter, normalize), self.book.rules(chapter)
            text = self.sketch(catalog.placed(text, found))
            text = catalog.styled(text, found, self.page.size_, catalog.NORMAL if normalize else catalog.STYLES, self.page.column())
            if normalize or not found:  # else catalog.styled does it
                cells = ", ".join(["table", *(f"td h{level}" for level in range(1, 7))])
                rules += f"{cells} {{ font-size: {catalog.TAG_SIZES['table'] * self.page.size_:.0f}px; }}\n"
            if normalize:
                text = re.sub(r"""(?i)(<(?:p|div|blockquote|li|td)\b[^<>]*?)\salign\s*=\s*["']?justify\b["']?""", r"\1", text)
                text = catalog.epigraphs(text, self.page.size_)
                text = re.sub(r"(?i)<hr\b[^<>]*>", "<hr>", text)
            text = re.sub(r"(?i)<hr\b(?![^<>]*\swidth\s*=)", '<hr width="25%"', text)  # short, in the middle
            text = self.picture_sizes(text)
            for share in set(re.findall(r"""(?i)<img\b[^<>]*?\swidth\s*=\s*["']?(\d+\.?\d*%)""", text)):
                rules += f'img[width="{share}"] {{ max-width: {width_limit("width: " + share, self.page.size_, self.page.column())[1]}; }}\n'
            rules += self.picture_rules(found)
            for name in {n for names in re.findall(r"""(?i)\bclass\s*=\s*["']([^"'<>]*)""", text) for n in names.split()}:
                if catalog.CAPTION.search(name) and re.fullmatch(r"[\w-]+", name):
                    rules += f".{name} {{ font-size: small; }}\n"
            if not own:
                rules += self.publisher_rules(chapter)
        except Exception as error:
            text = "<p>" + html.escape(tr("Tuto část knihy nelze zobrazit: {}").format(explain(error))) + "</p>"
        self.page.look = self.look
        self.page.document().setDefaultStyleSheet(rules)
        self.page.typeset(without_colors(text, fonts=own), normalize, bool(found) and not normalize)
        self.simple = None
        self.mark_hits()

    def sketch(self, text, page=None):
        """Get the SVG pictures and the formulas in a text ready for the page, or the bubble with a note. One that cannot be drawn leaves its description.
        So are small pictures of other kinds, mostly formulas too, when the book says how high they are or how deep they stand."""
        page = page or self.page
        letters, column, size, known, names = QFontMetricsF(page.font()), page.column(), page.size_, {}, {}
        em = letters.xHeight() / formulas.X_HEIGHT  # size of a formula whose letters are as high as those around it
        units = {"": 1, "px": 1, "pt": 4 / 3, "pc": 16, "in": 96, "cm": 96 / 2.54, "mm": 9.6 / 2.54,
                 "em": size, "rem": size, "ex": letters.xHeight()}

        def pixels(value):
            match = re.fullmatch(r"([+-]?(?:\d+\.?\d*|\.\d+))([a-z]*)", value.strip().lower())
            return float(match[1]) * units[match[2]] if match and match[2] in units else None

        def drawing(source):
            """The drawing, and for a formula also its width, height and depth in multiples of the size of its letters."""
            try:
                data = self.book.resource(page.chapter, source)
                if not is_svg(source):
                    own = catalog.picture_size(data)
                    return None if own.isEmpty() else (catalog.Drawing(data, str(own.width()), str(own.height()), own.toTuple(), None),)
                if source.startswith(catalog.INLINE_MATH):
                    return drawn_formula(data)
                found = catalog.safe_svg(data)
                return (found,) if QSvgRenderer(found.data).isValid() else None
            except Exception:  # damaged, missing or made to freeze the reader
                return None

        def place(tag):
            source = html.unescape(catalog.attribute(tag[0], "src"))
            css = {name: value for part in ("style", "x-placed") for name, value, _ in catalog.declarations(html.unescape(catalog.attribute(tag[0], part)))}
            given = [css.get(side) or catalog.attribute(tag[0], side) for side in ("width", "height")]
            width, height = (None, None) if given[0].endswith("%") else map(pixels, given)
            aligned, painted = css.get("vertical-align") or catalog.attribute(tag[0], "align").strip().lower(), not is_svg(source)
            if painted and (given[0].endswith("%") or not pixels(css.get("height", "")) and pixels(aligned) is None
                            and aligned not in ("middle", "absmiddle", "text-bottom")):
                return tag[0]  # Qt can place it itself
            if source not in known:
                known[source] = drawing(source)
            if not known[source]:
                if painted:
                    return tag[0]
                if spare := catalog.attribute(tag[0], "altimg"):
                    return re.sub(r"(?i)<img\b[^<>]*>", place, f'<img src="{spare}" alt="{catalog.attribute(tag[0], "alt")}">')
                about = catalog.attribute(tag[0], "alt") or catalog.attribute(tag[0], "data-tex")
                return html.escape(html.unescape(about)) or ("" if source.startswith(catalog.INLINE_MATH) else tag[0])
            svg, *sizes = known[source]
            own = pixels(svg.width) or 0, pixels(svg.height) or 0
            box = svg.box or (own if all(own) else (300, 150))
            fixed, shape = bool(width or height or painted), box[0] / box[1]
            if painted and (height or (width / shape if width else own[1])) > max(page.BIG_PICTURE, 6 * size):
                return tag[0]
            if not (width or height):
                width, height = own
            width = width or (height * shape if height else column)
            height = height or width / shape
            drop = None
            if (raised := pixels(aligned)) is not None:
                drop = -raised
            elif aligned == "absmiddle" or aligned == "middle" and css.get("vertical-align"):
                drop = (height - letters.xHeight()) / 2
            elif aligned == "middle":  # the attribute means the middle of the picture on the line
                drop = height / 2
            elif aligned in ("bottom", "text-bottom"):
                drop = letters.descent()
            if sizes:
                fixed, (width, height, drop) = True, (part * em for part in sizes)
            if width > column:
                width, height, drop = column, height * column / width, drop and drop * column / width
            sketch = page.fit_sketch(svg, width, height, drop, fixed)
            name = names.setdefault((source, *sketch[1:]), f"sketch:{len(names)}")
            page.sketches[name] = sketch
            kept = re.sub(r"""(?i)(?<![\w:-])src\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+)""", "", tag[0][4:].rstrip("/>"))
            if fixed:
                kept = re.sub(r"""(?i)(?<![\w:-])(?:width|height)\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+)""", "", kept)
                kept = re.sub(r"(?i)(?<![\w-])(?=(?:width|height)\s*:)", "x-", kept) + f' width="{sketch.room[0]:.4f}"'
            return f'<img src="{name}"{re.sub(r"(?i)(?<![\w-])(?=vertical-align)", "x-", kept)}>'
        return re.sub(r"(?i)<img\b[^<>]*>", place, text)

    def picture_sizes(self, text):
        """Widths written right in the pictures."""
        def limit(tag):
            style = re.search(r"""(?i)\bstyle\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag[0])
            found = style and width_limit(style[1] or style[2] or "", self.page.size_, self.page.column())
            if "x-beside" in tag[0]:
                return tag[0]  # catalog.styled counted it
            return f"{tag[0][:style.end() - 1]}; max-width: {found[1]}{tag[0][style.end() - 1:]}" if found else tag[0]
        return re.sub(r"(?i)<img\b[^<>]*>", limit, text)

    def picture_rules(self, rules):
        """The widths that the book gives to pictures, or to the boxes around them, as a style sheet for Qt."""
        lines = []
        for selectors, declarations in rules:
            if re.search(r"(?i)font-weight\s*:\s*(?:bold|[6-9]00)", declarations):  # of captions
                lines += [(0, f"{selector} {{ font-weight: bold; }}") for selector in map(known_selector, selectors.split(","))
                          if selector and catalog.CAPTION.search(selector)]
            limit = width_limit(declarations, self.page.size_, self.page.column())
            for selector in map(known_selector, selectors.split(",")) if limit else ():
                last = re.split(r"[\s>]+", selector)[-1] if selector else ".x-body"
                if last.startswith(".x-body"):
                    continue
                tag = re.match(r"\w*", last)[0].lower()
                full = limit[0] >= 1
                if tag in ("", "img"):
                    lines.append((0 if full else 2, f"{selector} {{ max-width: {limit[1]}; }}"))
                if tag != "img" and not full:
                    most = width_limit(declarations, self.page.size_, self.page.column(), box=True)[1]
                    lines.append((1, f"{selector} img {{ max-width: {most}; }}"))
        # Of equal rules the last one wins: a small picture, then a small box, then a full width.
        return "\n".join(line for _, line in sorted(lines, key=lambda line: line[0])) + "\n"

    def publisher_rules(self, chapter):
        """The font rules of the book as a style sheet for Qt, with the fonts that come inside the book loaded."""
        faces, rules = self.book.font_rules(chapter)
        lines = []
        for selector, names in rules:
            family = next(filter(None, (self.book_font(name, faces) for name in names)), None)
            if family and (selector := known_selector(selector)):
                lines.append(f"{selector} {{ font-family: '{family}'; }}")
        return "\n".join(lines)

    def book_font(self, name, faces):
        for member in faces.get(name.lower(), ()):
            if member not in self.loaded:
                try:
                    number = QFontDatabase.addApplicationFontFromData(
                        catalog.named_font(self.book.font(member), name))
                except Exception:  # a broken font must not cost the reader the text
                    number = -1
                self.loaded[member] = number, (QFontDatabase.applicationFontFamilies(number) or [None])[0]
        found = next((self.loaded[m][1] for m in faces.get(name.lower(), ()) if self.loaded[m][1]), None)
        found = found or {"serif": SERIF[0], "sans-serif": SANS[0], "monospace": "Consolas"}.get(name.lower())
        found = found or (name if QFontDatabase.hasFamily(name) else None)
        return found if found and not re.search(r"['\"\\{};]", found) else None

    def step(self, step):
        """To the next page, or section when the text scrolls."""
        if not self.page.paged:
            self.go(self.page.chapter + step)
        elif not self.page.leaf(step):
            self.go(self.page.chapter + step, end=step < 0)

    def show_position(self):
        chapter, count, page = self.page.chapter, len(self.book.chapters), self.page
        text = tr("Část {} z {}").format(chapter + 1, count)
        if page.pages:
            text += " · " + tr("stránka {} z {}").format(page.index + 1, len(page.pages))
        self.position.setText(text)
        self.back.setEnabled(chapter > 0 or bool(page.pages) and page.index > 0)
        self.forward.setEnabled(chapter + 1 < count or bool(page.pages) and page.index + 1 < len(page.pages))

    def go(self, chapter, anchor="", end=False):
        if not 0 <= chapter < len(self.book.chapters):
            return
        self.place = None
        self.page.chapter = chapter
        with waiting(self.sizes[chapter]):
            self.load()
            self.page.mark = 0
            self.show_position()
            self.done_reading.setVisible(chapter + 1 == len(self.book.chapters) and bool(self.entry))
            if anchor:
                self.page.show_anchor(anchor)
            elif self.page.paged and self.isVisible():
                self.page.paginate()
                self.page.show_page(len(self.page.pages) - 1 if end else 0)
        current = [i for i, entry in enumerate(self.entries) if entry[1] <= chapter]
        if current:
            self.contents.setCurrentItem(self.items[next((i for i in current if self.entries[i][1:3] == (chapter, anchor)), current[-1])])
        if self.isVisible():  # not while opening: the saved place is still to be shown
            self.remember()
        self.page.setFocus()
        self.coming = self.draw_ahead()
        self.ahead.start()

    def draw_ahead(self):
        """Draw the formulas of the next section that has some, one at a time between other events. Hundreds of them take seconds."""
        for chapter in range(self.page.chapter + 1, min(self.page.chapter + 4, len(self.book.chapters))):  # title pages have none
            try:
                names = re.findall(rf'src="({catalog.INLINE_MATH}\d+)"', self.book.html(chapter, True))
                found = [self.book.resource(chapter, name) for name in names]
            except Exception:  # a damaged section says so when it is opened
                found = []
            yield True
            for formula in found:
                drawn_formula(formula)
                yield True
            if found:
                return

    def leave_trail(self):
        """Remember this place, before a jump elsewhere."""
        here = self.page.chapter, self.page.top()
        if self.trail[-1:] != [here]:
            self.trail = [*self.trail[-99:], here]
        self.hunting = False
        self.undo.show()

    def go_back(self):
        if not self.trail:
            return
        chapter, position = self.trail.pop()
        self.undo.setVisible(bool(self.trail))
        self.hunting = False
        if chapter != self.page.chapter:
            self.go(chapter)
        self.page.scroll_to(position)
        self.remember()
        self.page.setFocus()

    def follow(self, url):
        url = url.toString(QUrl.ComponentFormattingOption.FullyEncoded)
        try:
            note = catalog.note(self.book, self.page.chapter, url)
        except Exception:  # a damaged part of the book; going there says so
            note = None
        if note:
            self.show_note(*note)
        elif target := self.book.link(self.page.chapter, url):
            self.leave_trail()
            self.go(*target)

    def show_note(self, chapter, anchor, note):
        """A note, a source or an equation in a bubble next to its number. A click elsewhere or Escape closes it."""
        bubble = QWidget(self, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        bubble.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)  # for the round corners
        bubble.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        text = Page(openLinks=False, accessibleName=tr("Text poznámky"))  # it can show the pictures of the book
        text.setFrameShape(QTextBrowser.Shape.NoFrame)
        size = max(13, round(0.9 * self.page.size_))
        note_font = self.page.font().family()
        family = f"font-family: '{note_font}'; " if note_font and not re.search(r"['\"\\{};]", note_font) else ""
        text.setStyleSheet(f"QTextBrowser {{ {family}font-size: {size}px; }}")
        text.document().setDocumentMargin(0)
        text.document().setDefaultStyleSheet("p { margin: 0 0 6px 0; } img { max-width: 100%; } .caption { font-size: small; }")
        width = min(24 * size, self.page.width() - 32)
        if "<img" in note or "<table" in note:
            width = min(36 * size, self.page.width() - 32)
        text.book, text.chapter, text.look, text.size_ = self.book, chapter, self.look, size
        text.sketches, text.spacing = {}, min(Page.SPACINGS)
        text.ensurePolished()
        text.letters *= (width - 34) / text.column()  # as wide as the bubble
        text.AFTER_CAPTION = 4
        try:
            rules = self.book.rules(chapter)
        except Exception:
            rules = []
        text.typeset(without_colors(catalog.styled(self.sketch(catalog.placed(note, rules), text), [], size)), True, False)
        top = QTextBlockFormat()
        top.setTopMargin(0)
        QTextCursor(text.document()).mergeBlockFormat(top)
        whole = QPushButton(tr("Přejít na místo v knize"), objectName="flat", autoDefault=False)
        whole.clicked.connect(lambda: (bubble.close(), self.leave_trail(), self.go(chapter, anchor)))
        frame, around = QFrame(objectName="note"), QVBoxLayout(bubble)
        around.setContentsMargins(0, 0, 0, 0)
        around.addWidget(frame)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 14, 16, 8)
        layout.addWidget(text)
        layout.addWidget(whole, 0, Qt.AlignmentFlag.AlignRight)
        text.document().setTextWidth(width - 34)
        text.place_numbers(width - 34)  # it is not in its place yet
        text.setFixedHeight(min(math.ceil(text.document().size().height()) + 4, self.page.height() // 2))
        bubble.setFixedWidth(width)
        bubble.adjustSize()
        line, view = self.page.cursorRect(), self.page.viewport()
        corner = view.mapTo(self, line.bottomLeft()) - QPoint(width // 2, -6)
        if corner.y() + bubble.height() > self.height() - 8:
            corner.setY(max(8, view.mapTo(self, line.topLeft()).y() - bubble.height() - 6))
        corner.setX(max(8, min(corner.x(), self.width() - width - 8)))
        bubble.move(self.mapToGlobal(corner))
        bubble.show()
        text.setFocus()
        self.note = bubble
