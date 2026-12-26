"""Small parts and texts shared by the windows."""
import ctypes
import html
import unicodedata

from PySide6.QtCore import QLibraryInfo, QLocale, QRect, QT_TR_NOOP, QTimer, QTranslator, Qt
from PySide6.QtGui import QColor, QPixmap, QPixmapCache
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QToolButton

from catalog import tr
from theme import colors, HERE

# Texts up here are only marked for translation, tr() is called where they are shown.
STATUS_NAMES = {"unread": QT_TR_NOOP("Nepřečteno"), "reading": QT_TR_NOOP("Rozečteno"), "read": QT_TR_NOOP("Přečteno")}
EDGE = 20  # margin of dialogs


def languages():
    """Code and own name of Czech, in which the texts are written, and of every translation in the lang folder."""
    names, own_name = {"cs": "Čeština"}, QT_TR_NOOP("Čeština")  # a translation puts its own name there
    for path in sorted((HERE / "lang").glob("*.qm")):
        translator = QTranslator()
        if translator.load(str(path)):
            names[path.stem] = translator.translate("", own_name) or path.stem
    return names


def set_language(code):
    """code: "system" or a key of languages(). Windows opened before keep their texts."""
    application, known = QApplication.instance(), languages()
    if code not in known:
        code = next((c for c in (name.split("-")[0] for name in QLocale.system().uiLanguages()) if c in known), "en")
    for old in application.findChildren(QTranslator):
        application.removeTranslator(old)
        old.deleteLater()
    qt_texts = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)  # Yes, No and the like
    for name, folder in ((f"qtbase_{code}.qm", qt_texts), (f"{code}.qm", str(HERE / "lang"))):
        translator = QTranslator(application)
        if translator.load(name, folder):
            application.installTranslator(translator)


def show_painted(window):
    """Windows shows a new window white until its first paint, so keep it hidden from the screen until then."""
    if QApplication.platformName() != "windows":
        window.show()
        return
    handle = ctypes.c_void_p(int(window.winId()))

    def cloak(on):
        ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(handle, 13, ctypes.byref(ctypes.c_int(on)), 4)  # DWMWA_CLOAK

    def reveal():
        if window.isVisible() and not window.windowHandle().isExposed():
            QTimer.singleShot(5, window, reveal)  # Windows has not asked for the first paint yet
        else:
            cloak(False)

    cloak(True)
    window.show()
    reveal()


def folded(text):
    """Lower case without accents, so that 'capek' finds 'Čapek'."""
    return "".join(c for c in unicodedata.normalize("NFKD", (text or "").casefold()) if not unicodedata.combining(c))


def size_text(size):
    return f"{size / 1024:.0f} KB" if size < 1 << 20 else f"{size / (1 << 20):.1f} MB".replace(".", QLocale().decimalPoint())


def stars(rating):
    """Dots mean "not rated yet"; five empty stars would look like a rating of zero."""
    return "★" * rating + "☆" * (5 - rating) if rating else "• • • • •"


def status_text(book):
    """For screen readers, which cannot see the progress bar."""
    name = tr(STATUS_NAMES[book["status"]])
    return f"{name} {max(1, int(book['progress'] * 100))} %" if book["progress"] else name


def draw_progress(painter, track, book, back, color):
    painter.fillRect(track, back)
    painter.fillRect(QRect(track.left(), track.top(), max(4, round(track.width() * book["progress"])), track.height()),
                     QColor(color))


def star_buttons(rate):
    buttons = [QToolButton(objectName="star", accessibleName=tr("Hodnocení {} z 5").format(number)) for number in range(1, 6)]
    for number, button in enumerate(buttons, 1):
        button.setFixedWidth(36)
        button.clicked.connect(lambda _=False, n=number: rate(n))
    return buttons


def show_stars(buttons, rating, palette=colors):
    for number, button in enumerate(buttons, 1):
        button.setText("•" if not rating else "★" if number <= rating else "☆")
        button.setStyleSheet("" if rating else f"color: {palette['muted']};")
        button.setAccessibleDescription(tr("Nyní {} z 5").format(rating) if rating else tr("Zatím bez hodnocení"))


def label(text="", muted=False):
    """Labels guess rich text by default; text from books must never be treated as HTML."""
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    if muted:
        widget.setObjectName("muted")
    return widget


class Heading(QLabel):
    """The title of a book. Only rich text can bring the lines closer, so the title is escaped."""

    def __init__(self, title):
        super().__init__(objectName="heading", textFormat=Qt.TextFormat.RichText, wordWrap=True)
        self.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.setText(title)

    def heightForWidth(self, width):
        return super().heightForWidth(width) + 5  # the closer lines would cut off the bottom of p and y, centred ones too

    def setText(self, title):
        super().setText(f'<p style="line-height:87%">{html.escape(title)}</p>')  # 1.3 of the font size, Literata has 1.5


def explain(error):
    """What happened and what to do about it. Takes an exception or the "Type: text" stored with a file."""
    text = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
    kind, _, detail = text.partition(": ")
    if kind == "PdfiumError" and "password" in detail.lower():  # as PDFium says it, so that older catalogs get it right too
        return tr("PDF je chráněné heslem, proto z něj nejde načíst název ani obálku. Otevřete ho ve svém prohlížeči PDF.")
    if kind == "ValueError":  # our own, already readable
        text, colon, rest = detail.partition(": ")
        text = tr(text) + colon + rest
        return text[:1].upper() + text[1:] + "."
    known = {"PermissionError": tr("Soubor používá jiný program, nebo k němu nemáte přístup. Zavřete ho tam a zkuste to znovu."),
             "FileNotFoundError": tr("Soubor nebo složka teď nejsou dostupné. Zkontrolujte, jestli je disk připojený."),
             "OSError": tr("Disk neodpovídá nebo je plný. Zkontrolujte připojení a volné místo."),
             "OperationalError": tr("Katalog se teď nepodařilo otevřít nebo uložit. Zkuste to za chvíli znovu.")}
    return known.get(kind, tr("Soubor je poškozený nebo neúplný. Zkuste ho stáhnout znovu.")) + "\n\n" + tr("Podrobnosti: {}").format(text)


def run(dialog):
    """Show a dialog and free it afterwards; its parent would keep it until the end."""
    result = dialog.exec()
    dialog.deleteLater()
    return result


def message(parent, title, text, buttons=QMessageBox.StandardButton.Ok, icon=QMessageBox.Icon.Information,
            default=QMessageBox.StandardButton.NoButton):
    box = QMessageBox(icon, title, text, buttons, parent)
    box.setDefaultButton(default)
    box.setTextFormat(Qt.TextFormat.PlainText)
    return run(box)


def scaled_cover(book, size, ratio):
    """The cover as sharp as the display can show it; ratio is its scaling, such as 1.5 for 150 %."""
    pixmap = QPixmap(book["cover"])
    if pixmap.isNull():
        return None
    pixmap = pixmap.scaled(size * ratio, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def cover_pixmap(book, size, ratio):
    if not book["cover"]:
        return None
    key = f"{book['cover_key']}-{size.width()}-{ratio}"
    pixmap = QPixmap()
    if not QPixmapCache.find(key, pixmap):
        if not (pixmap := scaled_cover(book, size, ratio)):
            return None
        QPixmapCache.insert(key, pixmap)
    return pixmap


def animations_enabled():
    """The "Show animations in Windows" setting."""
    on = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)  # SPI_GETCLIENTAREAANIMATION
    return bool(on.value)
