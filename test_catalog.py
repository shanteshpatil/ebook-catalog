"""Run with: .venv\\Scripts\\python -m unittest"""
import ast
import bisect
import hashlib
import io
import math
import os
import pathlib
import re
import sqlite3
import struct
import tempfile
import time
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
import zipfile

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import (QBuffer, QEventLoop, QIODevice, QLocale, QPoint, QPointF, QSize, QTimer, QTranslator, QUrl,
                            Qt)
from PySide6.QtGui import (QAccessible, QColor, QFont, QFontDatabase, QFontInfo, QFontMetricsF, QImage, QLinearGradient,
                           QPainter, QPixmapCache,
                           QTextBlockFormat, QTextCursor, QTextDocument, QTextFormat, QTextLength, QWheelEvent)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QDialog, QLabel, QMessageBox, QPushButton, QTextBrowser,
                               QToolButton, QWidget)

import app
import catalog
import dialogs
import formulas
import reader as reader_module
from reader import PUBLISHER, waiting, without_colors
import samples
import theme
import widgets

qt = QApplication([])


def is_half(look):
    return look.maximumWidth().type() == QTextLength.Type.PercentageLength and round(look.maximumWidth().rawValue()) == 50


def picture(kind="PNG", width=600, height=900):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.darkGreen)
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(out, kind)
    return bytes(out.data())


def make_epub(path, title="Kniha", authors=("Karel Čapek",), description="", body="<p>Ahoj</p>", prefix="", extra=()):
    p = prefix
    creators = "".join(f"<dc:creator>{a}</dc:creator>" for a in authors)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="O/b.opf"/></rootfiles></container>')
        z.writestr("O/b.opf", f"""<{p}package xmlns:dc="d" xmlns:opf="o"><{p}metadata><dc:title>{title}</dc:title>{creators}
            <dc:description>{description}</dc:description></{p}metadata><{p}manifest>
            <{p}item id="c" href="c%201.xhtml" media-type="application/xhtml+xml"/>
            <{p}item id="i" href="img/cover.png" media-type="image/png"/></{p}manifest>
            <{p}spine><{p}itemref idref="c"/></{p}spine></{p}package>""")
        z.writestr("O/c 1.xhtml", f"<html><head><title/></head><body>{body}</body></html>")
        z.writestr("O/img/cover.png", picture())
        for name, data in extra:
            z.writestr(name, data)


LOCKED_PDF = b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 100 150]>>endobj
4 0 obj<</V 2/R 3/Length 128/P 4294967292/Filter/Standard
/O<5487b6327e9a2c52c26378f78a3ff0767dfff5c84077493dd8bc7f6857b65385>
/U<48b1389f945437457a6668df340dd1a128bf4e5e4e758a4164004e56fffa0108>>>endobj
trailer<</Size 5/Root 1 0 R/Encrypt 4 0 R/ID[<1f8c035a117db0dcf5e87ea15295a74f><1f8c035a117db0dcf5e87ea15295a74f>]>>
%%EOF
"""  # opens with the password "heslo"


def make_pdf(path, title="PDF kniha", author="Autor"):
    objects = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
               "<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 300]>>", f"<</Title({title})/Author({author})>>"]
    data, offsets = "%PDF-1.4\n", []
    for number, content in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{number} 0 obj{content}endobj\n"
    start = len(data)
    data += "xref\n0 5\n0000000000 65535 f \n" + "".join(f"{o:010} 00000 n \n" for o in offsets)
    pathlib.Path(path).write_text(data + f"trailer<</Root 1 0 R/Info 4 0 R/Size 5>>\nstartxref\n{start}\n%%EOF")


def make_mobi(path, title="Kniha", author="Karel Čapek", version=6, encrypted=0, text=b"<html><body>Ahoj</body></html>",
              compression=1, extra_records=(), flags=0):
    exth = b""
    items = [(100, author.encode()), (503, title.encode()), (201, struct.pack(">L", 0))]
    for kind, value in items:
        exth += struct.pack(">LL", kind, len(value) + 8) + value
    exth = b"EXTH" + struct.pack(">LL", len(exth) + 12, len(items)) + exth
    head = bytearray(16 + 232)
    struct.pack_into(">HHLHHH", head, 0, compression, 0, len(text), 1, 4096, encrypted)
    head[16:20] = b"MOBI"
    first_image = 2 + len(extra_records)
    for offset, value in ((20, 232), (28, 65001), (36, version), (108, first_image), (112, 2), (116, len(extra_records))):
        struct.pack_into(">L", head, offset, value)
    struct.pack_into(">H", head, 242, flags)
    records = [bytes(head) + exth, text, *extra_records, picture("JPG")]
    position = 78 + 8 * len(records)
    table = b""
    for record in records:
        table += struct.pack(">LL", position, 0)
        position += len(record)
    pathlib.Path(path).write_bytes(b"x".ljust(60, b"\0") + b"BOOKMOBI" + bytes(8) + struct.pack(">H", len(records)) + table + b"".join(records))


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lib, self.data = pathlib.Path(temp.name, "BookCatalog", "Knihy"), pathlib.Path(temp.name, "data")
        self.lib.mkdir(parents=True)
        catalog.prepare(self.data)
        self.cat = catalog.Catalog(self.data)
        self.addCleanup(lambda: self.cat.close())
        self.cat.set("library", str(self.lib))
        self.cat.set("language", "cs")  # the tests read the texts

    def scan(self):
        result = self.cat.scan()
        self.books = {b["title"]: b for b in self.cat.books()}
        return result

    def only(self):
        self.assertEqual(len(self.books), 1, list(self.books))
        return next(iter(self.books.values()))


class DataSafety(Base):
    def setUp(self):
        super().setUp()
        make_epub(self.lib / "a.epub")
        self.scan()
        self.cat.update(self.only()["id"], notes="důležité", rating=5, status="read")

    def assert_kept(self):
        book = self.only()
        self.assertEqual((book["notes"], book["rating"], book["status"]), ("důležité", 5, "read"))
        return book

    def test_unavailable_library_changes_nothing(self):
        self.lib.rename(self.lib.with_name("pryč"))
        with self.assertRaises(catalog.LibraryUnavailable):
            self.cat.scan()
        self.books = {b["title"]: b for b in self.cat.books()}
        self.assertFalse(self.assert_kept()["missing"])

    def test_missing_file_is_marked_and_comes_back(self):
        (self.lib / "a.epub").rename(self.lib.parent / "a.epub")
        self.assertEqual(self.scan()["missing"], 1)
        self.assertTrue(self.assert_kept()["missing"])
        (self.lib.parent / "a.epub").rename(self.lib / "a.epub")
        self.scan()
        self.assertFalse(self.assert_kept()["missing"])

    def test_rename_and_move_keep_notes(self):
        (self.lib / "b").mkdir()
        (self.lib / "a.epub").rename(self.lib / "b" / "jiné jméno.epub")
        self.assertEqual(self.scan()["missing"], 0)
        self.assertEqual(self.assert_kept()["folder"], "b")

    def test_ambiguous_rename_is_not_guessed(self):
        data, stat = (self.lib / "a.epub").read_bytes(), (self.lib / "a.epub").stat()
        (self.lib / "a.epub").unlink()
        for name in ("x.epub", "y.epub"):
            (self.lib / name).write_bytes(data)
            os.utime(self.lib / name, ns=(stat.st_mtime_ns, stat.st_mtime_ns))
        self.scan()
        books = self.cat.books()
        self.assertEqual(sorted((b["missing"], b["notes"]) for b in books), [(False, ""), (False, ""), (True, "důležité")])

    def test_changed_file_keeps_user_data(self):
        make_epub(self.lib / "a.epub", title="Nový název")
        self.scan()
        self.assertEqual(self.assert_kept()["title"], "Nový název")

    def test_edited_title_survives_rescan_and_can_be_reset(self):
        book = self.only()
        self.cat.update(book["id"], title="Můj název")
        make_epub(self.lib / "a.epub", title="Jiný")
        self.scan()
        self.assertEqual(self.only()["title"], "Můj název")
        self.cat.update(book["id"], title="")
        self.assertEqual(self.cat.books()[0]["title"], "Jiný")

    def test_damaged_database_is_restored_from_backup(self):
        self.cat.close()
        self.assertIsNone(catalog.prepare(self.data))
        (self.data / "books.db").write_bytes(b"rozbito" * 1000)
        self.assertIn("obnovený", catalog.prepare(self.data))
        self.assertEqual(len(list(self.data.glob("books.damaged-*"))), 1)
        self.cat = catalog.Catalog(self.data)
        self.scan()
        self.assert_kept()

    def test_empty_database_never_replaces_the_backup(self):
        self.cat.close()
        catalog.prepare(self.data)
        (self.data / "books.db").write_bytes(b"")
        self.assertIn("obnovený", catalog.prepare(self.data))
        self.cat = catalog.Catalog(self.data)
        self.scan()
        self.assert_kept()

    def test_old_journal_is_not_replayed_into_restored_database(self):
        self.cat.close()
        catalog.prepare(self.data)
        (self.data / "books.db").unlink()
        (self.data / "books.db-wal").write_bytes(b"stary zurnal")
        self.assertIn("chyběla", catalog.prepare(self.data))
        self.assertEqual(len(list(self.data.glob("books.leftover-*-wal"))), 1)
        self.cat = catalog.Catalog(self.data)
        self.scan()
        self.assert_kept()

    def test_changing_library_hides_but_keeps(self):
        other = self.lib.parent / "jinam"
        other.mkdir()
        self.cat.set("library", str(other))
        self.scan()
        self.assertEqual(self.books, {})
        self.cat.set("library", str(self.lib))
        self.scan()
        self.assertFalse(self.assert_kept()["missing"])

    def test_healthy_raises_when_database_is_locked(self):
        for message in ("database is locked", "database table is busy"):
            conn = mock.MagicMock()
            conn.execute.side_effect = sqlite3.OperationalError(message)
            with mock.patch("catalog.sqlite3.connect", return_value=conn) as connect:
                with self.assertRaises(sqlite3.OperationalError):
                    catalog.healthy(self.data / "books.db")
                connect.assert_called_once_with(self.data / "books.db", timeout=10)
                conn.close.assert_called_once()


class OldCatalog(unittest.TestCase):
    def test_places_from_before_progress_are_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            db = sqlite3.connect(pathlib.Path(folder) / "books.db")
            db.executescript(catalog.SCHEMA.replace("progress real", "x real"))
            db.executescript("""alter table places drop column x; insert into books(id) values (1);
                insert into files(id, book_id, path, format, size, mtime, folder_key, name_key) values (1, 1, 'a', 'epub', 1, 1, '', '');
                insert into places values (1, 2, 3, 4);""")
            db.close()
            for _ in range(2):  # the second start must not add the column again
                cat = catalog.Catalog(folder)
                self.assertEqual(cat.places(1), {1: (2, 3)})
                cat.set_place(1, 2, 3, 0.4)
                cat.close()


class Scanning(Base):
    def test_excluded_folders_count_only_below_library(self):
        for name in ("Vynechat", ".skryté", "Ano"):
            (self.lib / name).mkdir()
            make_epub(self.lib / name / f"{name}.epub", title=name)
        self.cat.set("excluded", ["BookCatalog", "vynechat"])  # the library itself is inside a "BookCatalog" folder
        self.scan()
        self.assertEqual(list(self.books), ["Ano"])

    def test_cover_picture_in_the_folder(self):
        for name in ("jedna", "dvě"):
            (self.lib / name).mkdir()
            make_epub(self.lib / name / "a.epub", title=name)
        make_epub(self.lib / "dvě" / "b.epub", title="druhá v téže složce")
        self.scan()
        embedded = self.books["jedna"]["cover_key"]
        for name in ("jedna", "dvě"):
            (self.lib / name / "Cover.JPG").write_bytes(picture("JPG", 300, 450))
        self.scan()
        folder_cover = pathlib.Path(self.books["jedna"]["cover"])
        self.assertEqual(QImage(str(folder_cover)).width(), 300)
        self.assertNotIn("folder", self.books["dvě"]["cover_key"])  # whose would it be?
        (self.lib / "jedna" / "Cover.JPG").write_bytes(b"nic")
        self.scan()
        self.assertEqual(self.books["jedna"]["cover_key"], embedded)
        self.assertFalse(folder_cover.exists())
        (self.lib / "jedna" / "Cover.JPG").write_bytes(picture("JPG", 200, 300))
        self.scan()
        self.assertEqual(QImage(self.books["jedna"]["cover"]).width(), 200)
        (self.lib / "jedna" / "Cover.JPG").unlink()
        self.scan()
        self.assertEqual(self.books["jedna"]["cover_key"], embedded)

    def test_missing_count_ignores_previously_missing_renames(self):
        make_epub(self.lib / "a.epub", title="A")
        make_epub(self.lib / "b.epub", title="B")
        self.scan()
        (self.lib / "a.epub").rename(self.lib.parent / "a-moved.epub")
        first = self.cat.scan()
        self.assertEqual(first["missing"], 1)
        (self.lib.parent / "a-moved.epub").rename(self.lib / "a-renamed.epub")
        (self.lib / "b.epub").unlink()
        second = self.cat.scan()
        self.assertEqual(second["missing"], 1)

    def test_scan_never_decodes_pictures_in_its_own_thread(self):
        make_epub(self.lib / "a.epub")
        (self.lib / "cover.jpg").write_bytes(picture("JPG", 300, 450))
        with mock.patch("catalog.QImageReader", side_effect=AssertionError("this hangs the app")):
            self.scan()
        self.assertEqual(QImage(self.books["Kniha"]["cover"]).width(), 300)

    def test_broken_files_are_reported(self):
        (self.lib / "vadná.epub").write_bytes(b"nic")
        (self.lib / "vadné.pdf").write_bytes(b"nic")
        (self.lib / "vadná.mobi").write_bytes(b"nic")
        (self.lib / "vadné.azw3").write_bytes(b"\0" * 60 + b"BOOKMOBI" + b"\xff" * 50)
        self.scan()
        files = [f for b in self.books.values() for f in b["files"]]
        self.assertEqual(len(files), 4)
        self.assertTrue(all(f["error"] for f in files), files)

    def test_second_scan_does_nothing(self):
        make_epub(self.lib / "a.epub")
        self.scan()
        result = self.scan()
        self.assertEqual((result["added"], result["updated"], result["missing"]), (0, 0, 0))


class Grouping(Base):
    def test_formats_of_one_book_show_once_with_epub_first(self):
        make_pdf(self.lib / "kniha.pdf")
        make_mobi(self.lib / "Kniha.mobi")
        make_epub(self.lib / "kniha.epub", authors=("Karel Čapek", "Josef Čapek"))
        make_mobi(self.lib / "jiné jméno.azw3", version=8, author="Karel Čapek, Josef Čapek")
        self.scan()
        book = self.only()
        self.assertEqual(book["formats"], ["epub", "mobi", "pdf", "azw3"])
        self.assertEqual((book["title"], book["author"]), ("Kniha", "Karel Čapek, Josef Čapek"))

    def test_author_first_in_the_file_name(self):
        make_pdf(self.lib / "Marcotte Ethan - Responsive Web Design.pdf", title="", author="")
        make_pdf(self.lib / "Neznámý Někdo - Cosi.pdf", title="", author="")
        self.scan()
        self.assertEqual(self.books["Marcotte Ethan"]["author"], "Responsive Web Design")  # nothing to tell them apart yet
        make_epub(self.lib / "jiná.epub", title="Jiná", authors=("Ethan Marcotte",))
        self.assertEqual(self.scan()["updated"], 1)
        self.assertEqual(self.books["Responsive Web Design"]["author"], "Ethan Marcotte")
        self.assertEqual(self.books["Neznámý Někdo"]["author"], "Cosi")
        self.assertEqual(self.scan()["updated"], 0)

    def test_book_deleted_while_it_is_being_read(self):
        make_epub(self.lib / "a.epub")
        self.scan()
        number = self.only()["files"][0]["id"]
        self.cat.scan(progress=lambda done, total: self.cat.forget_files([number]), force={number})
        self.assertEqual(self.cat.books(), [])

    def test_label_of_a_deleted_format_disappears(self):
        make_epub(self.lib / "a.epub")
        make_mobi(self.lib / "a.mobi")
        self.scan()
        (self.lib / "a.epub").unlink()
        self.scan()
        book = self.only()
        self.assertEqual((book["formats"], book["missing"]), (["mobi"], False))
        self.assertEqual(book["size"], (self.lib / "a.mobi").stat().st_size)
        (self.lib / "a.mobi").unlink()
        self.scan()
        book = self.only()
        self.assertEqual((book["formats"], book["missing"]), (["epub", "mobi"], True))

    def test_different_books_stay_apart(self):
        (self.lib / "x").mkdir()
        make_epub(self.lib / "1.epub")
        make_epub(self.lib / "2.epub")              # same title, same format: maybe another edition
        make_mobi(self.lib / "3.mobi")              # fits both of them, so no guess
        make_pdf(self.lib / "x" / "1.pdf")          # other folder
        self.scan()
        self.assertEqual(len(self.cat.books()), 4)

    def test_removing_one_format_keeps_the_book(self):
        make_epub(self.lib / "k.epub")
        make_pdf(self.lib / "k.pdf")
        self.scan()
        book = self.only()
        self.cat.update(book["id"], notes="n")
        self.cat.forget_files([book["files"][0]["id"]])
        (self.lib / "k.epub").unlink()
        self.scan()
        self.assertEqual((self.only()["formats"], self.only()["notes"], self.only()["missing"]), (["pdf"], "n", False))
        self.cat.forget_files([self.only()["files"][0]["id"]])
        self.assertEqual(self.cat.books(), [])
        self.assertEqual(list(self.cat.covers.iterdir()), [])


class NotABook(Base):
    def test_web_page_named_mobi_is_explained(self):
        (self.lib / "x.mobi").write_text("<!DOCTYPE html>" + "x" * 500)
        self.scan()
        book, = self.cat.books()
        self.assertIn("není kniha MOBI", book["files"][0]["error"])


class Categories(Base):
    def test_book_folders_are_not_categories(self):
        for folder, title in (("Sci-fi/Válka", "Válka"), ("Sci-fi/Robot", "Robot"), ("Sci-fi/Série", "Díl 1"),
                              ("Sci-fi/Série", "Díl 2"), ("Poezie/Máj", "Máj"), ("", "Volná")):
            (self.lib / folder).mkdir(parents=True, exist_ok=True)
            make_epub(self.lib / folder / f"{title}.epub", title=title)
        self.scan()
        shown = lambda: {t: b["category"].replace(os.sep, "/") for t, b in self.books.items()}
        self.assertEqual(shown(), {"Válka": "Sci-fi", "Robot": "Sci-fi", "Díl 1": "Sci-fi/Série", "Díl 2": "Sci-fi/Série",
                                   "Máj": "Poezie", "Volná": ""})
        self.cat.set("levels", 1)
        self.scan()
        self.assertEqual(shown(), {"Válka": "Sci-fi", "Robot": "Sci-fi", "Díl 1": "Sci-fi", "Díl 2": "Sci-fi",
                                   "Máj": "Poezie", "Volná": ""})


class Formats(Base):
    def test_epub(self):
        make_epub(self.lib / "a.epub", authors=("A B", "C D"), prefix="opf:", description="&lt;b&gt;Popis&lt;/b&gt; &amp;amp; víc",
                  body='<script>x</script><a id="t"/>Text<svg><image xlink:href="img/cover.png"/></svg>')
        self.scan()
        book = self.only()
        self.assertEqual((book["author"], book["description"]), ("A B, C D", "Popis & víc"))
        cover = QImage(book["cover"])
        self.assertTrue(0 < cover.width() <= 330 and cover.height() <= 480)
        reader = catalog.open_book(book["files"][0]["path"], "epub")
        self.addCleanup(reader.close)
        self.assertNotIn("script", reader.html(0))
        self.assertIn('<img src="img/cover.png">', reader.html(0))
        self.assertEqual(reader.resource(0, "img/cover.png"), picture())
        self.assertIsNone(reader.resource(0, "../../../../Windows/win.ini"))
        self.assertEqual(reader.link(0, "c%201.xhtml#t"), (0, "t"))
        self.assertIsNone(reader.link(0, "https://example.com/"))

    def test_zip_bomb_and_drm_are_refused(self):
        make_epub(self.lib / "bomba.epub", body=" " * (9 << 20))
        bomb = catalog.open_book(self.lib / "bomba.epub", "epub")
        self.addCleanup(bomb.close)
        with self.assertRaisesRegex(ValueError, "příliš velký"):
            bomb.html(0)
        for name, method, blocked in (("drm", "http://www.w3.org/2001/04/xmlenc#aes128-cbc", True),
                                      ("font", "http://www.idpf.org/2008/embedding", False)):
            make_epub(self.lib / f"{name}.epub", extra=[("META-INF/encryption.xml", f'<e><EncryptionMethod Algorithm="{method}"/></e>')])
            if blocked:
                self.assertRaises(catalog.Protected, catalog.open_book, self.lib / f"{name}.epub", "epub")
            else:
                catalog.open_book(self.lib / f"{name}.epub", "epub").close()

    def test_kindle_kind_is_read_from_content(self):
        make_mobi(self.lib / "old.azw", title="Old")
        make_mobi(self.lib / "new.azw", title="New", version=8)
        (self.lib / "kfx.azw").write_bytes(b"CONT" + bytes(100))
        self.scan()
        self.assertEqual({t: b["formats"] for t, b in self.books.items()}, {"Old": ["azw"], "New": ["azw3"], "kfx": ["kfx"]})
        self.assertTrue(self.books["New"]["cover"])

    def test_mobi_text(self):
        text = '<html><body><a filepos=0000000000>Dál</a><mbp:pagebreak/><p>Čau</p><img recindex="00001"/></body></html>'.encode()
        target = text.index(b"<p>")
        text = text.replace(b"0000000000", b"%010d" % target)
        make_mobi(self.lib / "m.mobi", text=text)
        book = catalog.open_book(self.lib / "m.mobi", "mobi")
        self.addCleanup(book.close)
        self.assertEqual(len(book.chapters), 2)
        self.assertEqual(book.link(0, f"#fp{target}"), (1, f"fp{target}"))
        self.assertIn("Čau", book.html(1))
        self.assertEqual(book.resource(1, "00001"), picture("JPG"))
        self.assertIsNone(book.resource(1, "99999"))
        make_mobi(self.lib / "drm.mobi", encrypted=2)
        self.assertRaises(catalog.Protected, catalog.open_book, self.lib / "drm.mobi", "mobi")

    def test_mobi_links_into_empty_parts(self):
        text = ('<html><body><a filepos=0000000001>A</a><a filepos=0000000002>B</a><mbp:pagebreak/><hr/><mbp:pagebreak/>'
                '<p>Druhá</p><mbp:pagebreak/><br/></body></html>').encode()
        first, last = text.index(b"<hr/>"), text.index(b"<br/>")
        text = text.replace(b"0000000001", b"%010d" % first).replace(b"0000000002", b"%010d" % last)
        make_mobi(self.lib / "m.mobi", text=text)
        book = catalog.open_book(self.lib / "m.mobi", "mobi")
        self.addCleanup(book.close)
        self.assertEqual(len(book.chapters), 2)
        self.assertEqual(book.link(0, f"#fp{first}"), (1, f"fp{first}"))
        self.assertEqual(book.link(0, f"#fp{last}"), (1, f"fp{last}"))
        self.assertEqual(book.contents()[1][0], "Druhá")

    def test_palmdoc_text_with_data_behind_it(self):
        text = (b"<html><body><p>Ahoj" + b"\xe1hoj"  # a space and a letter in one byte
                + struct.pack(">H", 0x8000 | 5 << 3 | 2)  # five characters back, five long
                + b"\x02" + "č".encode() + b"</p></body></html>")
        behind = b"\xc4\x01" + b"\x01\x02\x03\x84"  # half a letter and its count, then four bytes of index data
        make_mobi(self.lib / "p.mobi", compression=2, text=text + behind, flags=0b11)
        book = catalog.open_book(self.lib / "p.mobi", "mobi")
        self.addCleanup(book.close)
        self.assertEqual(catalog.plain_text(book.html(0)), "Ahoj ahoj ahojč")
        self.assertTrue(book.html(0).endswith("</p></div>"), book.html(0))

    def test_endless_tags_do_not_freeze(self):
        for tag in ("<!--", "<script ", "<style ", "<image ", "<body ", "<font ", "<svg ", "<svg>", "<svg><title>", "<svg></svg>",
                    "<math ", "<math>", "<math></math>", "<math><annotation>", "<mjx-assistive-mml ",
                    "<div>", "<div><span>", "<div><span>1.</span><div>", "<ol><li><div>1.</div><div>x", "<table>", "<table><tr><td>"):
            start = time.perf_counter()
            catalog.usual_size([catalog.body_html(catalog.inline_formulas(catalog.inline_drawings(tag * 20000)[0])[0])])
            formulas.known(tag * 20000)
            catalog.free_equations(catalog.join_numbers(tag * 20000))
            self.assertLess(time.perf_counter() - start, 2, tag)
        start = time.perf_counter()
        self.assertEqual(catalog.plain_text("a" + " " * 200000 + "b \n\n \t c<br>d")[-6:], " b\nc\nd")
        book = mock.Mock(html=lambda *_: '<p>a<sup><a href="#x">1</a></sup></p><p id="x">1 ' + '<a href="">' * 20000 + "</p>", link=lambda *_: (0, "x"))
        self.assertIsNone(catalog.note(book, 0, "#x"))
        self.assertLess(time.perf_counter() - start, 2)
        self.assertEqual(catalog.body_html("a<!-- > <p> -->b<SCRIPT>x</script >c<style>d</style>e<!-- f"), "abce<!-- f")
        self.assertEqual(catalog.body_html("<svg><image width='1' xlink:href='a.png'/></svg>"), '<svg><img src="a.png"></svg>')

    def test_svg_cannot_reach_other_files(self):
        (self.lib / "secret.png").write_bytes(picture())
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="50" height="50">
            <image width="50" height="50" xlink:href="{(self.lib / "secret.png").as_posix()}"/></svg>""".encode()
        self.assertIsNone(catalog.make_cover(svg))
        self.assertTrue(catalog.read_picture(svg).isNull())
        for kind in ("PNG", "JPG", "BMP"):
            self.assertEqual(catalog.read_picture(picture(kind)).width(), 600)

    def test_drawings_are_safe(self):
        def svg(body, attributes='viewBox="0 0 10 10"'):
            return f"""<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" {attributes}>{body}</svg>""".encode()

        risky = svg('<image xlink:href="file:///C:/secret.png"/><script>x</script><foreignObject/><animate/><use xlink:href="other.svg#a"/>'
                    '<rect onload="x()" fill="url(http://example.com/a)" style="fill: URL( \'a.svg\')"/><style>@import "a.css";</style>'
                    '<style>.a { fill: u\\72l(a) }</style><filter/><g><a xlink:href="https://example.com/"><path d="M0 0"/></a></g>')
        safe = catalog.safe_svg(risky).data.decode()
        for word in ("secret", "script", "foreign", "animate", "other", "onload", "example", "a.svg", "import", "72l", "filter", "image"):
            self.assertNotIn(word, safe)
        self.assertIn("<path", safe)
        kept = catalog.safe_svg(svg('<linearGradient id="g"/><style>.a{fill:url(#g)}</style><use xlink:href="#p"/>')).data.decode()
        self.assertIn("url(#g)", kept)
        self.assertIn('href="#p"', kept)
        self.assertTrue(catalog.safe_svg(svg('<g fill="currentColor" stroke="none"><path style="fill: #000"/></g>')).plain)
        for colourful in ('<g fill="red"/>', '<g style="stroke:#c00"/>', "<style>.a{fill:#fff}</style>"):
            self.assertFalse(catalog.safe_svg(svg(colourful)).plain, colourful)
        self.assertEqual(catalog.safe_svg(svg("", 'width="20px" height="10"'))[1:4], ("20px", "10", (20, 10)))

        bomb = '<g id="a0"><path d="M0 0"/></g>' + "".join(
            f'<g id="a{n}">' + f'<use xlink:href="#a{n - 1}"/>' * 10 + "</g>" for n in range(1, 12))
        start = time.perf_counter()
        for bad in (svg(bomb), svg('<g id="a"><use href="#a"/></g>'), svg("<g>" * 5000 + "</g>" * 5000), b"<html/>", b"<svg"):
            with self.assertRaises((ValueError, ET.ParseError)):
                catalog.safe_svg(bad)
        self.assertLess(time.perf_counter() - start, 2)

    def test_drawing_in_a_drawing_is_cut_to_its_window(self):
        """MathJax makes tall brackets this way and Qt would leave them out."""
        whole = '<rect x="-100" y="-100" width="300" height="300"/>'
        drawing = catalog.safe_svg(f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 90 90">
            <svg x="30" y="30" width="30" height="30" viewBox="0 0 5 5">{whole}</svg></svg>""".encode())
        sketch = reader_module.Sketch(drawing, 90, 90, None, 0, (90, 90), 0, True)
        image = reader_module.paint_sketch(sketch, {"page": "#ffffff", "text": "#000000"}, 1, 500)
        self.assertEqual([image.pixelColor(x, y).alpha() for x, y in ((45, 45), (15, 45), (75, 45), (45, 15), (45, 75))], [255, 0, 0, 0, 0])

    def test_drawings_written_in_the_text(self):
        body = ('<!-- <svg></svg> --><p>a <svg:svg viewBox="0 0 4 2" id="f" style="width: 2em"><title>Kruh</title><svg:g epub:type="x">&nbsp;<svg/></svg:g>'
                '</svg:svg> b</p><svg width="4" height="2"><style>.a{fill:red}</style><use xlink:href="#x"/></svg><svg><image href="img/cover.png"/></svg>')
        make_epub(self.lib / "a.epub", body=body)
        book = catalog.open_book(self.lib / "a.epub", "epub")
        self.addCleanup(book.close)
        text = book.html(0)
        self.assertIn('<p>a <img src="inline-svg:0" id="f" style="width: 2em" alt="Kruh"/> b</p><img src="inline-svg:1"/>', text)
        self.assertIn('<img src="img/cover.png">', text)
        self.assertEqual(catalog.safe_svg(book.resource(0, "inline-svg:0")).box, (4, 2))
        self.assertIn(b"fill:red", catalog.safe_svg(book.resource(0, "inline-svg:1")).data)

    def test_formulas_written_in_the_text(self):
        body = ('<p>a <math id="f"><semantics><mn>1</mn><annotation encoding="application/x-tex">ZDROJ</annotation></semantics></math> b '
                '<m:math display="block" alttext="x &lt; y" altimg="img/f.png"><m:mi>x</m:mi></m:math></p>'
                '<mjx-assistive-mml unselectable="on"><math><mi>kopie</mi></math></mjx-assistive-mml>')
        make_epub(self.lib / "a.epub", body=body)
        book = catalog.open_book(self.lib / "a.epub", "epub")
        self.addCleanup(book.close)
        text = book.html(0)
        self.assertIn('<p>a <img src="inline-math:0" id="f" alt="1"/> b <span style="display: block; text-align: center">'
                      '<img src="inline-math:1" altimg="img/f.png" alt="x &lt; y"/></span></p>', text)
        self.assertNotIn("inline-math:2", text)
        self.assertNotIn("ZDROJ", text)
        self.assertEqual(formulas.draw(book.resource(0, "inline-math:0")), formulas.draw("<math><mn>1</mn></math>"))

    def test_formulas_drawn(self):
        def shape(inside, **more):
            return formulas.draw(f"<math>{inside}</math>", **more)

        x, fraction = shape("<mi>x</mi>"), shape("<mfrac><mi>a</mi><mi>b</mi></mfrac>")
        self.assertLess(x[3], 0.1)  # stands on the line
        self.assertGreater(fraction[3], 0.2)  # reaches under it
        self.assertGreater(shape("<mfrac><mi>a</mi><mi>b</mi></mfrac>", block=True)[2], fraction[2])
        same = [("<mi>x</mi>", '<semantics><mi>x</mi><annotation-xml><ci>x</ci></annotation-xml></semantics>'),
                ("<mi>x</mi>", '<mstyle mathcolor="red"><mrow><mrow><mi mathvariant="italic" href="http://a.b">x</mi></mrow></mrow></mstyle>'),
                ("<mfrac><mrow><mi>a</mi><mi>b</mi></mrow><mi>c</mi></mfrac>",
                 '<mfrac><mstyle dir="ltr"><mi>a</mi><mi>b</mi></mstyle><mi>c</mi></mfrac>'),
                ("<mi>x</mi>", '<maction actiontype="toggle"><mi>x</mi><mi>y</mi></maction>'), ("<mo>−</mo>", "<mo>-</mo>"),
                ("<mi>a</mi><mi>b</mi>", '<mi>a</mi><mspace linebreak="newline"/><mi>b</mi>'), ("<mi>α</mi>", "<mi>&alpha;</mi>")]
        for expected, written in same:
            self.assertAlmostEqual(shape(expected)[1], shape(written)[1], places=2, msg=written)
        self.assertGreater(shape("<mover><mrow><mi>a</mi><mi>b</mi></mrow><mo>¯</mo></mover>")[2], shape("<mi>b</mi>")[2])
        shape("<mtable><mtr><mtd></mtd><mtd><mi>x</mi></mtd></mtr></mtable>")
        for bad in ("<apply><plus/></apply>", "<mfrac><mi>x</mi></mfrac>", "", "x", "<mi>x", "<mi>&bad</mi><b/>"):
            with self.assertRaises((ValueError, ET.ParseError), msg=bad):
                shape(bad)

    def test_formulas_do_not_freeze(self):
        start = time.perf_counter()
        nested = "<mrow><mo>(</mo>" * 25 + "<mi>x</mi>" + "<mo>)</mo></mrow>" * 25
        formulas.draw(f"<math>{nested}</math>")
        for bad in ("<mrow>" * 5000 + "</mrow>" * 5000, "<mi>x</mi>" * 50000, "<msqrt>" * 5000, "&" * 50000, "<!DOCTYPE a>" * 5000):
            with self.assertRaises((ValueError, ET.ParseError, RecursionError)):
                formulas.draw(f"<math>{bad}</math>")
        self.assertLess(time.perf_counter() - start, 4)

    def test_huffman_text(self):
        # Two 8 bit codes: 0xFF -> phrase 0, 0xFE -> phrase 1. Phrase 1 is itself compressed.
        quick = b"".join(struct.pack(">L", 0xFF << 8 | 0x80 | 8) for _ in range(256))
        huff = b"HUFF" + struct.pack(">LLL", 24, 24, 24 + 1024) + bytes(8) + quick + bytes(256)
        cdic = b"CDIC" + struct.pack(">LLL", 16, 2, 8) + struct.pack(">HH", 4, 9) + b"\x80\x03abc" + b"\x00\x02\xff\xff"
        make_mobi(self.lib / "h.mobi", compression=17480, text=b"\xfe\xff", extra_records=(huff, cdic))
        book = catalog.open_book(self.lib / "h.mobi", "mobi")
        self.addCleanup(book.close)
        self.assertEqual(book.html(0), "abcabcabc")

    def test_pdf_and_docx(self):
        make_pdf(self.lib / "p.pdf")
        with zipfile.ZipFile(self.lib / "d.docx", "w") as z:
            z.writestr("docProps/core.xml", '<c xmlns:dc="d"><dc:title>Dokument</dc:title><dc:creator>Já</dc:creator></c>')
        self.scan()
        self.assertEqual({(b["title"], b["author"], bool(b["cover"])) for b in self.books.values()},
                         {("PDF kniha", "Autor", True), ("Dokument", "Já", False)})

    def test_pdf_with_a_password_is_explained(self):
        (self.lib / "locked.pdf").write_bytes(LOCKED_PDF)
        self.scan()
        error = self.books["locked"]["files"][0]["error"]
        self.assertIn("chráněné heslem", app.explain(error))
        self.assertIn("poškozený", app.explain("PdfiumError: Failed to load document (PDFium: Data format error)."))

    def test_csv_does_not_run_formulas(self):
        make_epub(self.lib / "a.epub", title="=1+1")
        self.scan()
        with mock.patch("winreg.QueryValueEx", return_value=(";", 1)):
            self.cat.export_csv(self.data / "x.csv")
        self.cat.export_json(self.data / "x.json")
        self.assertIn("Název;Autor;", (self.data / "x.csv").read_text("utf-8-sig"))
        self.assertIn("'=1+1", (self.data / "x.csv").read_text("utf-8-sig"))
        with mock.patch("winreg.OpenKey", side_effect=FileNotFoundError("no sList")):
            self.cat.export_csv(self.data / "fallback.csv")
        self.assertIn("Název,Autor,", (self.data / "fallback.csv").read_text("utf-8-sig"))

    def test_epub_container_case_and_missing_rootfile(self):
        lower = self.lib / "lower.epub"
        with zipfile.ZipFile(lower, "w") as z:
            z.writestr("meta-inf/container.xml", '<container><rootfiles><rootfile full-path="O/b.opf"/></rootfiles></container>')
            z.writestr("O/b.opf", '<package><metadata/><manifest><item id="c" href="c.xhtml"/></manifest><spine><itemref idref="c"/></spine></package>')
            z.writestr("O/c.xhtml", "<html><body><p>Ahoj</p></body></html>")
        book = catalog.Epub(lower)
        book.close()

        no_container = self.lib / "no-container.epub"
        with zipfile.ZipFile(no_container, "w") as z:
            z.writestr("O/c.xhtml", "<p>x</p>")
        with self.assertRaisesRegex(ValueError, "container.xml"):
            catalog.Epub(no_container)

        no_rootfile = self.lib / "no-rootfile.epub"
        with zipfile.ZipFile(no_rootfile, "w") as z:
            z.writestr("META-INF/container.xml", "<container><rootfiles/></container>")
        with self.assertRaisesRegex(ValueError, "odkaz na obsah"):
            catalog.Epub(no_rootfile)

    def test_mobi_resource_ignores_non_ascii_digits(self):
        book = object.__new__(catalog.Mobi)
        book.first_image = 1
        book.offsets = [0, 10, 20]
        self.assertIsNone(book.resource(0, "²"))


class Contents(Base):
    def test_epub_navigation_with_levels(self):
        item = lambda title, inner="": f'<li><a href="c%201.xhtml#{title}">{title}</a>{inner}</li>'
        nav = ('<html xmlns:epub="e"><body><nav epub:type="landmarks"><ol>' + item("špatně") + '</ol></nav><nav epub:type="toc"><ol>'
               + item("Úvod", "<ol>" + item("Podkapitola") + "</ol>") + item("Konec") + "</ol></nav></body></html>")
        ncx = ('<ncx><navMap><navPoint><navLabel><text>První</text></navLabel><content src="c%201.xhtml"/><navPoint><navLabel>'
               '<text>Druhá</text></navLabel><content src="c%201.xhtml#x"/></navPoint></navPoint></navMap></ncx>')
        for kind, data, expected in (
                ('properties="nav" media-type="application/xhtml+xml"', nav,
                 [("Úvod", 0, "Úvod", 0), ("Podkapitola", 0, "Podkapitola", 1), ("Konec", 0, "Konec", 0)]),
                ('media-type="application/x-dtbncx+xml"', ncx, [("První", 0, "", 0), ("Druhá", 0, "x", 1)]),
                ('media-type="application/x-dtbncx+xml"', "<rozbité", [("Část 1", 0, "", 0)])):
            path = self.lib / "a.epub"
            make_epub(path, extra=(("O/toc.xml", data),))
            with zipfile.ZipFile(path) as z:
                members = {n: z.read(n) for n in z.namelist()}
            members["O/b.opf"] = members["O/b.opf"].replace(b"</manifest>", f'<item id="t" href="toc.xml" {kind}/></manifest>'.encode())
            with zipfile.ZipFile(path, "w") as z:
                for name, content in members.items():
                    z.writestr(name, content)
            book = catalog.open_book(path, "epub")
            self.addCleanup(book.close)
            self.assertEqual(book.contents(), expected)
            book.close()

    def test_mobi_parts_are_named_by_their_first_line(self):
        make_mobi(self.lib / "a.mobi", text=b"<html><body><h1>Prvni</h1><p>x</p><mbp:pagebreak/><p>Druha</p></body></html>")
        book = catalog.open_book(self.lib / "a.mobi", "mobi")
        self.addCleanup(book.close)
        self.assertEqual([entry[:2] for entry in book.contents()], [("Prvni", 0), ("Druha", 1)])

    def test_author_order_and_nonsense_year(self):
        make_epub(self.lib / "a.epub", authors=("Čapek, Karel",))
        self.scan()
        book = self.only()
        self.assertEqual(book["author"], "Karel Čapek")
        self.assertEqual(catalog.natural_author("Karel Čapek, Josef Čapek"), "Karel Čapek, Josef Čapek")
        self.assertEqual(catalog.natural_author("SSH, the Secure Shell - The Guide"), "SSH, the Secure Shell - The Guide")
        with self.cat.db:
            self.cat.db.execute("update books set year = 101")
        self.assertIsNone(self.cat.books()[0]["year"])
        self.cat.update(book["id"], author="Čapek, Karel")  # what the user typed is never changed
        self.assertEqual(self.cat.books()[0]["author"], "Čapek, Karel")


class Translations(Base):
    def test_every_text_has_a_translation(self):
        used = set()
        for module in (app, catalog, dialogs, reader_module, theme, widgets):
            for node in ast.walk(ast.parse(pathlib.Path(module.__file__).read_text("utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("tr", "QT_TR_NOOP"):
                    used.update(n.value for n in node.args if isinstance(n, ast.Constant))
        sources = list((app.HERE / "lang").glob("*.ts"))
        self.assertTrue(sources)
        for path in sources:
            compiled = QTranslator()
            self.assertTrue(compiled.load(str(path.with_suffix(".qm"))))
            texts = {m.findtext("source"): m.findtext("translation") for m in ET.parse(path).iter("message")}
            self.assertEqual(used, set(texts), "run lupdate, see README")
            for text, translation in texts.items():
                self.assertTrue(translation, text)
                self.assertEqual(text.count("{}"), translation.count("{}"), text)
                self.assertEqual(compiled.translate("", text), translation, "run lrelease, see README")

    def test_language_from_the_settings(self):
        self.addCleanup(app.set_language, "cs")
        self.cat.set("language", "en")
        window = app.Window(self.data)
        self.addCleanup(window.close)
        self.assertEqual((window.sort.text(), window.clear.text()), ("Title: A–Z", "Clear filters"))
        self.assertEqual(app.explain("ValueError: soubor uvnitř knihy je příliš velký: a.xhtml"),
                         "A file inside the book is too large: a.xhtml.")
        settings = dialogs.Settings(window)
        self.assertEqual(settings.language.currentText(), "English")
        settings.language.setCurrentIndex(settings.language.findData("cs"))
        settings.save()
        self.assertEqual(self.cat.get("language"), "cs")

    def test_system_language_falls_back_to_english(self):
        self.addCleanup(app.set_language, "cs")
        for names, text in ((["cs-CZ"], "Hledat"), (["de-DE", "en-US"], "Search"), (["ja-JP"], "Search")):
            with mock.patch.object(QLocale, "system", return_value=mock.Mock(uiLanguages=lambda: names)):
                app.set_language("system")
            self.assertEqual(app.tr("Hledat"), text)


class Unsupported(Base):
    """Books the reader cannot show properly are recognized, ordinary ones are left alone."""

    def found(self, metadata="", spine="", parts=("<html><body><p>Text</p></body></html>",), properties=(), extra=(), language="cs"):
        path = self.lib / "u.epub"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="b.opf"/></rootfiles></container>')
            items = "".join(f'<item id="c{i}" href="c{i}.xhtml"/>' for i in range(len(parts)))
            refs = "".join(f'<itemref idref="c{i}" properties="{properties[i] if properties else ""}"/>' for i in range(len(parts)))
            z.writestr("b.opf", f'<package xmlns:dc="d"><metadata><dc:language>{language}</dc:language>{metadata}</metadata>'
                                f"<manifest>{items}</manifest><spine {spine}>{refs}</spine></package>")
            for i, part in enumerate(parts):
                if part is not None:
                    z.writestr(f"c{i}.xhtml", part)
            for name, data in extra:
                z.writestr(name, data)
        book = catalog.open_book(path, "epub")
        self.addCleanup(book.close)
        return book.unsupported()

    def test_ordinary_books(self):
        text = "<html><body><p>Text</p></body></html>"
        self.assertEqual(self.found(), [])
        self.assertEqual(self.found('<meta property="rendition:layout">reflowable</meta>', 'page-progression-direction="ltr"'), [])
        self.assertEqual(self.found(parts=(text,) * 3, properties=("rendition:layout-pre-paginated", "", "")), [])  # the cover
        self.assertEqual(self.found(parts=(text, '<html><body dir="rtl"><p>x</p></body></html>', text)), [])  # one quoted part
        self.assertEqual(self.found(parts=("<html><body><!-- <math> --><p>&lt;math> <mathematics/></p></body></html>",)), [])
        self.assertEqual(self.found(extra=[("META-INF/com.apple.ibooks.display-options.xml", "rozbité")]), [])

    def test_fixed_layout(self):
        text = "<html><body><p>Text</p></body></html>"
        fixed = '<meta property="rendition:layout">pre-paginated</meta>'
        apple = '<display_options><platform name="*"><option name="fixed-layout">true</option></platform></display_options>'
        self.assertEqual(self.found(fixed), ["fixed"])
        self.assertEqual(self.found('<meta name="fixed-layout" content="true"/>'), ["fixed"])
        self.assertEqual(self.found(extra=[("META-INF/com.apple.ibooks.display-options.xml", apple)]), ["fixed"])
        self.assertEqual(self.found(parts=(text,) * 3, properties=("", *["rendition:layout-pre-paginated"] * 2)), ["fixed"])
        self.assertEqual(self.found(fixed, parts=(text,) * 3, properties=("", *["rendition:layout-reflowable"] * 2)), [])

    def test_formulas(self):
        for tag in ('math xmlns="http://www.w3.org/1998/Math/MathML"', "m:math"):
            for inside, expected in (("<mn>1</mn>", []), ("<semantics><mn>1</mn><annotation>1</annotation></semantics>", []),
                                     ("<apply><plus/><cn>1</cn></apply>", ["math"])):
                formula = f"<html><body><p><{tag}>{inside}</{tag.split()[0]}></p></body></html>"
                self.assertEqual(self.found(parts=("<html><body>a</body></html>", formula)), expected)

    def test_right_to_left(self):
        self.assertEqual(self.found(spine='page-progression-direction="rtl"'), ["right"])
        self.assertEqual(self.found('<meta name="primary-writing-mode" content="vertical-rl"/>'), ["right"])
        self.assertEqual(self.found(parts=("<html dir='rtl'><body>x</body></html>",)), ["right"])
        self.assertEqual(self.found(language="he-IL"), ["right"])
        self.assertEqual(self.found(language="ar-Latn"), [])
        self.assertEqual(self.found(language="ar", spine='page-progression-direction="ltr"'), [])

    def test_several_reasons_and_a_broken_part(self):
        self.assertEqual(self.found('<meta property="rendition:layout">pre-paginated</meta>', 'page-progression-direction="rtl"',
                                    ("<html><body><math><ci>x</ci></math></body></html>",)), ["fixed", "math", "right"])
        with mock.patch.object(catalog.Epub, "text", side_effect=ValueError):
            self.assertEqual(self.found(), [])

    def test_mobi(self):
        path = self.lib / "a.mobi"
        for text, exth, expected in ((b"<p>Ahoj</p>", {}, []), (b"<p><math>1</math></p>", {}, ["math"]),
                                     (b"<p>x</p>", {122: [b"true"]}, ["fixed"]), (b"<p>x</p>", {122: [b"false"]}, []),
                                     (b"<p>x</p>", {525: [b"horizontal-rl"]}, ["right"]), (b"<p>x</p>", {527: [b"rtl"]}, ["right"]),
                                     (b"<p>x</p>", {524: [b"he"]}, ["right"]), (b"<p>x</p>", {524: [b"cs"]}, [])):
            make_mobi(path, text=text)
            book = catalog.open_book(path, "mobi")
            with mock.patch.object(book, "exth", return_value=exth):
                self.assertEqual(book.unsupported(), expected, (text, exth))
            book.close()


class Windows(Base):
    def window(self):
        window = app.Window(self.data)
        self.addCleanup(window.close)
        window.show()
        self.wait(lambda: window.thread_ is None and window.books)
        return window

    def wait(self, ready, seconds=20):
        end = time.monotonic() + seconds
        while not ready():
            self.assertLess(time.monotonic(), end, "timed out")
            loop = QEventLoop()
            QTimer.singleShot(20, loop.quit)
            loop.exec()

    def test_note_typed_just_before_closing_is_saved(self):
        make_epub(self.lib / "a.epub", title="A <img src='x'>".replace("<", "&lt;"), description="&lt;a href='http://x'&gt;odkaz&lt;/a&gt;")
        make_pdf(self.lib / "a.pdf")
        window = self.window()
        detail = dialogs.Detail(window, window.books[0])
        detail.notes.setPlainText("rychlá poznámka")
        detail.rate(4)
        detail.accept()
        window.reload()
        self.assertEqual((window.books[0]["notes"], window.books[0]["rating"]), ("rychlá poznámka", 4))
        self.assertIn("A &lt;img src=", detail.heading.text())  # the only rich text, so it has to be escaped
        for widget in set(detail.findChildren(QLabel)) - {detail.heading}:
            self.assertTrue(widget.pixmap() or widget.textFormat() == Qt.TextFormat.PlainText or widget.text() in
                            ("Název", "Autor", "Stav", "Hodnocení"), widget.text())

    def test_filter_ignores_accents_and_paints(self):
        make_epub(self.lib / "a.epub", title="Válka s mloky")
        make_epub(self.lib / "b.epub", title="Babička", authors=("Božena Němcová",))
        window = self.window()
        window.search.setText("capek VALKA")
        self.assertEqual([b["title"] for b in window.model.rows], ["Válka s mloky"])
        window.search.setText("")
        window.set_sort("author")
        self.assertEqual([b["title"] for b in window.model.rows], ["Válka s mloky", "Babička"])
        self.assertFalse(window.grab().isNull())
        window.as_list.setChecked(True)
        self.assertFalse(window.grab().isNull())

    def test_wheel_scrolls_part_of_a_card(self):
        for number in range(12):
            make_epub(self.lib / f"{number}.epub", title=f"Kniha {number}")
        window = self.window()
        window.resize(700, 500)
        bar = window.grid.verticalScrollBar()
        self.wait(lambda: bar.maximum() > 500)
        for animated in (True, False):
            with mock.patch("app.animations_enabled", return_value=animated):
                bar.setValue(0)
                for _ in range(2):  # the second notch comes while the first one still glides
                    QApplication.sendEvent(window.grid.viewport(), QWheelEvent(
                        QPointF(50, 50), QPointF(50, 50), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
                self.wait(lambda: bar.value() == 2 * QApplication.wheelScrollLines() * window.grid.LINE)

    def test_own_colors_show_at_once_and_can_be_switched_off(self):
        make_epub(self.lib / "a.epub")
        window = self.window()
        shown = lambda: window.grid.grab().toImage().pixelColor(2, 2).name()
        original = shown()
        dialog = dialogs.Settings(window)
        check, button, *_ = dialog.colors["background"]
        with mock.patch("dialogs.QColorDialog.getColor", return_value=QColor()):
            check.click()
        self.assertFalse(check.isChecked())  # nothing picked
        with mock.patch("dialogs.QColorDialog.getColor", return_value=QColor("#ff0000")):
            check.click()
        self.assertEqual((shown(), button.text()), ("#ff0000", "#ff0000"))
        dialog.reject()
        self.assertEqual(shown(), original)
        dialog.save()
        window.customize()
        self.assertEqual(shown(), "#ff0000")
        dialog = dialogs.Settings(window)
        check, button, *_ = dialog.colors["background"]
        check.click()
        self.assertEqual((shown(), button.text()), (original, original))
        dialog.save()
        self.assertIsNone(window.catalog.get("background"))

    def test_menu_opens_inside_the_window(self):
        make_epub(self.lib / "a.epub")
        window = self.window()
        menu = window.more.menu()
        QTimer.singleShot(0, lambda: (places.append((menu.geometry(), window.more.mapToGlobal(window.more.rect().bottomRight()))), menu.close()))
        places = []
        window.more.click()
        self.wait(lambda: places)
        shown, corner = places[0]
        self.assertEqual(shown.right(), corner.x())
        self.assertGreater(shown.top(), corner.y() - 5)  # below the button
        with mock.patch.object(app, "run", return_value=False) as opened:
            window.activateWindow()
            qt.processEvents()
            QTest.keyClick(window, Qt.Key.Key_Comma, Qt.KeyboardModifier.ControlModifier)
            self.assertIsInstance(opened.call_args[0][0], dialogs.Settings)

    def test_sort_menu_and_table_header(self):
        for title in "AB":
            make_epub(self.lib / f"{title}.epub", title=title)
        window = self.window()
        window.catalog.update(window.books[0]["id"], rating=2)
        window.catalog.update(window.books[1]["id"], rating=5)
        window.reload()

        def choose(name):
            window.fill_sort_menu()
            next(a for a in window.sort_menu.actions() if a.text() == name).trigger()
            return [b["rating"] for b in window.model.rows]
        self.assertEqual((app.stars(0), app.stars(2)), ("• • • • •", "★★☆☆☆"))
        self.assertEqual(choose("Hodnocení"), [5, 2])  # best first without asking
        self.assertEqual(choose("Od nejnižšího"), [2, 5])
        self.assertEqual(window.sort.text(), "Hodnocení: od nejnižšího")
        window.sort_by_column(0)
        window.sort_by_column(0)
        self.assertEqual(window.sort.text(), "Název: Z–A")

    def test_folder_tree_filters_with_subfolders(self):
        for folder, title in (("A/x", "1"), ("A/s", "2"), ("A/s", "3"), ("AB/y", "4")):
            (self.lib / folder).mkdir(parents=True, exist_ok=True)
            make_epub(self.lib / folder / f"{title}.epub", title=title)
        window = self.window()
        self.assertEqual(list(filter(None, window.folder_items)), ["A", f"A{os.sep}s", "AB"])
        window.folders.setCurrentItem(window.folder_items["A"])
        window.folder_items["A"].setExpanded(True)
        self.assertEqual([b["title"] for b in window.model.rows], ["1", "2", "3"])
        window.reload()
        self.assertTrue(window.folder_items["A"].isExpanded())
        self.assertEqual(len(window.model.rows), 3)

    def test_keyboard_keeps_its_place_and_is_visible(self):
        for title in "ABCDE":
            make_epub(self.lib / f"{title}.epub", title=title)
        window = self.window()
        for view in (window.grid, window.table):
            view.setCurrentIndex(window.model.index(2, 0))
        window.reload()
        self.assertEqual((window.grid.currentIndex().row(), window.table.currentIndex().row()), (2, 2))
        window.catalog.forget_files([window.model.rows[4]["files"][0]["id"]])
        window.grid.setCurrentIndex(window.model.index(4, 0))
        window.reload()
        self.assertEqual(window.grid.currentIndex().row(), 3)

        window.activateWindow()
        for box in (window.folders, window.formats):
            window.search.setFocus()
            before = box.grab().toImage()
            box.setFocus()
            self.assertNotEqual(before, box.grab().toImage())

        shown = dialogs.Detail(window, window.books[0]), dialogs.Settings(window)
        for dialog, editor in zip(shown, (shown[0].notes, shown[1].excluded)):
            dialog.show()
            dialog.activateWindow()
            editor.setFocus()
            QTest.keyClick(editor, Qt.Key.Key_Tab)
            self.assertFalse(editor.hasFocus())
            self.assertEqual(editor.toPlainText(), "")
        for top in (window, *shown):
            for widget in top.findChildren(QWidget):
                inner = isinstance(widget.parent(), QAbstractSpinBox)
                if widget.isVisibleTo(top) and widget.focusPolicy() & Qt.FocusPolicy.TabFocus and not inner:
                    self.assertTrue(QAccessible.queryAccessibleInterface(widget).text(QAccessible.Text.Name), widget)
        for dialog in shown:
            dialog.reject()

    def test_reader_font_and_line_spacing(self):
        body = """<p style="font-family: 'Courier New', serif">a</p><p><font face="Arial">b</font></p>""" + "<p>slovo </p>" * 200
        make_epub(self.lib / "a.epub", body=body)
        show = lambda: app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader = show()
        reader.show()
        def choose(value):
            slider, values, _ = reader.sliders["reader_spacing"]
            slider.setValue(values.index(value))
        shown = lambda: reader.sliders["reader_spacing"][2].text()
        self.assertEqual(shown(), "1,5")
        choose(1.3)
        height = reader.page.document().size().height()
        reader.page.verticalScrollBar().setValue(1500)
        top = reader.page.cursorForPosition(QPoint(0, 0)).position()
        choose(1.75)
        self.assertGreater(reader.page.document().size().height(), height + 200 * 6)
        self.assertLess(abs(reader.page.cursorForPosition(QPoint(0, 0)).position() - top), 15)
        reader.kinds[1].click()
        self.assertEqual(reader.page.font().family(), "Source Sans 3")
        self.assertEqual([b.isChecked() for b in reader.kinds], [False, True])
        reader.change_text(reader_font="Verdana")
        self.assertFalse(any(b.isChecked() for b in reader.kinds))
        reader.close()
        reader = show()
        reader.show()
        self.assertEqual((reader.page.font().family(), reader.page.spacing, shown()), ("Verdana", 1.75, "1,75"))
        block = reader.page.document().begin()
        while block.isValid():  # the book must not override the chosen font
            self.assertFalse(block.begin().fragment().charFormat().fontFamilies())
            block = block.next()
        for family in ("Literata", "Georgia"):  # the same distance whatever the font adds on its own
            reader.change_text(reader_font=family)
            reader.page.setHtml("<p>" + "slovo " * 300 + "</p>")
            reader.page.space_lines()
            lines = reader.page.document().begin().layout()
            self.assertAlmostEqual(lines.lineAt(2).y() - lines.lineAt(1).y(), 1.75 * 18, delta=1.1)
        reader.change_text(reader_font=PUBLISHER)  # also when the book brings a font unlike the one of the theme
        for value in (1.5, 2.25):
            choose(value)
            reader.page.setHtml("<p style=\"font-family: Arial\">" + "slovo " * 300 + "</p>")
            reader.page.space_lines()
            lines = reader.page.document().begin().layout()
            self.assertAlmostEqual(lines.lineAt(2).y() - lines.lineAt(1).y(), value * 18, delta=1.1)
        reader.close()

    def test_reading_settings(self):
        make_epub(self.lib / "a.epub", body="<p>" + "slovo " * 400 + "</p>")
        self.addCleanup(lambda: app.apply_theme("light"))
        app.apply_theme("light")
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.resize(1400, 700)
        reader.show()
        width = reader.page.viewport().width()
        reader.show_panel.click()
        self.assertEqual((reader.panel.isVisible(), reader.page.viewport().width()), (True, width))  # the text stays put
        self.assertLessEqual(reader.panel.geometry().bottom(), reader.height())
        checked = lambda: [key for key, button in reader.swatches.items() if button.isChecked()]
        self.assertEqual(checked(), ["light"])  # follows the application
        for key, (_, palette) in theme.PAGES.items():
            reader.swatches[key].click()
            self.assertEqual((checked(), self.cat.get("reader_page")), ([key], key))
            corner = reader.page.grab().toImage().pixelColor(60, 5).name()
            self.assertEqual(corner, palette["page"])
        reader.sliders["reader_width"][0].setValue(0)
        self.assertLess(reader.page.viewport().width(), 0.85 * width)
        reader.sliders["reader_size"][0].setValue(9)
        self.assertEqual((reader.page.size_, self.cat.get("reader_size")), (30, 30))
        next(b for b in reader.panel.findChildren(QPushButton) if b.text() == "Výchozí nastavení").click()
        self.assertEqual((checked(), reader.page.size_, reader.page.viewport().width()), (["light"], 18, width))
        QTest.keyClick(reader.fonts, Qt.Key.Key_Escape)
        self.assertEqual((reader.panel.isVisible(), reader.isVisible()), (False, True))
        reader.close()
        self.assertFalse(reader.isVisible())

    def test_contents_of_a_book(self):
        make_epub(self.lib / "a.epub", body="<p>slovo </p>" * 400)
        book = catalog.open_book(self.lib / "a.epub", "epub")
        book.contents = lambda: [("Úvod", 0, "", 0), ("Díl první", 0, "a", 0), ("Bouře", 0, "b", 1), ("Ticho", 0, "c", 1), ("Závěr", 0, "d", 0)]
        reader = app.Reader(None, "a", book, self.cat)
        reader.show()
        self.assertEqual(reader.position.text(), "Část 1 z 1")
        self.assertEqual([item.childCount() for item in reader.items], [0, 2, 0, 0, 0])
        reader.page.verticalScrollBar().setValue(3000)
        line = lambda: reader.page.cursorForPosition(QPoint(0, 0)).position()
        top = line()
        reader.show_contents.click()
        self.assertTrue(reader.contents.isVisible())
        self.assertLess(abs(line() - top), 15)
        for text, shown in (("bou", [False, True, True, False, False]), ("dil", [False, True, True, True, False]), ("", [True] * 5)):
            reader.wanted.setText(text)
            self.assertEqual([not item.isHidden() for item in reader.items], shown, text)
        reader.open_entry(reader.items[2])
        self.assertIs(reader.contents.currentItem(), reader.items[2])
        reader.wanted.setFocus()
        QTest.keyClick(reader.wanted, Qt.Key.Key_Escape)
        self.assertEqual((reader.side.isVisible(), reader.isVisible()), (False, True))
        reader.close()

    def test_big_text_is_a_heading(self):
        words = "The Victory of Airpower over a Fielded Army as Told by the Airmen Who Fought in It "
        make_epub(self.lib / "a.epub", body=f'<p align="justify"><font size="6"><b>{words}</b></font></p><h2 align="center">{words}</h2>'
                  f'<p align="justify"><font size="6">T</font>{words * 3}</p>')
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.resize(600, 700)
        reader.show()
        for steps in (0, 3):
            reader.zoom(steps)
            blocks = [reader.page.document().begin()]
            blocks += [blocks[0].next(), blocks[0].next().next()]
            flags = Qt.AlignmentFlag
            for block, side in zip(blocks, (flags.AlignLeft, flags.AlignHCenter, flags.AlignLeft)):
                self.assertTrue(block.blockFormat().alignment() & side, block.text()[:20])
            for block, spacing in zip(blocks, (1.3, 1.3, 1.5)):
                last = block.layout().lineCount() - 1
                font = QFontInfo(block.begin().fragment().charFormat().font()).pixelSize() if spacing == 1.3 else reader.page.size_
                pitch = block.layout().lineAt(last).y() - block.layout().lineAt(last - 1).y()
                self.assertAlmostEqual(pitch / font, spacing, delta=0.06)
        reader.normalize.click()  # off: the way the book has it
        self.assertFalse(self.cat.get("reader_normalize"))
        self.assertTrue(reader.page.document().begin().blockFormat().alignment() & flags.AlignJustify)
        reader.close()

    def test_styles_of_a_book(self):
        def look(css, body, **more):
            return catalog.styled(f'<div class="x-body">{body}</div>', catalog.css_rules(css), 20, **more)
        for css, body, wanted in (
                ("p { font-style: italic } .a { font-style: normal }", '<p class="a">x</p>', "font-style: normal"),
                (".a { font-style: normal } p { font-style: italic }", '<p class="a">x</p>', "font-style: normal"),  # weight, not order
                ("p { font-style: italic !important } #i { font-style: normal }", '<p id="i">x</p>', "font-style: italic"),
                ("div > p { font-style: italic }", "<div><p>x</p></div>", "font-style: italic"),
                ("section > p { font-style: italic }", "<section><div><p>x</p></div></section>", None),
                (".a .b > i { font-weight: bold }", '<div class="a"><p class="b"><b><i>x</i></b></p></div>', None),
                (".a .b > i { font-weight: bold }", '<div class="a"><div class="b"><p class="b"><i>x</i></p></div></div>', "font-weight: bold"),
                ("h2 + p { font-weight: 700 }", "<h2>n</h2><p>x</p>", "font-weight: bold"),
                ("h2 + p { font-weight: 700 }", "<h2>n</h2><p>a</p><p>x</p>", None),
                ("div { font-size: .8em } span { font-size: 150% }", "<div><span>x</span></div>", "font-size: 24px"),
                ("body { font-size: 12px } p { font-size: 18px }", "<p>x</p>", "font-size: 30px"),
                ("p { font-size: 1% }", "<p>x</p>", "font-size: 14px"),
                ("@media print { p { font-weight: bold } }", "<p>x</p>", None),
                ("@media print { b { color: red } } p { font-weight: bold }", "<p>x</p>", "font-weight: bold"),
                ("p:hover, p { font-weight: bold }", "<p>x</p>", "font-weight: bold"),
                ("p { margin: 1em 2em 0 }", "<p>x</p>", "margin-top: 20px; margin-bottom: 0px; margin-left: 40px; margin-right: 40px"),
                ("p { margin: 10% } p { margin-top: auto }", "<p>x</p>", "margin-top: 0px; margin-bottom: 60px; margin-left: 60px"),
                ("div { margin-left: 90em }", "<div><div><div><div>x</div></div></div></div>", "margin-left: 0px"),
                ("div { text-indent: 1em } p { font-size: 2em }", "<div><p>x</p></div>", "text-indent: 20px"),
                ("p { margin: 0; padding-left: 1em }", "<p>x</p>", "margin-left: 20px"),
                ("p { padding-top: 1em }", "<p>x</p>", "margin-top: 32px"),
                (".q { margin: 1em 0 } p { margin: 0 }", '<div class="q"><p>a</p></div><p>x</p>', "margin-top: 20px"),
                (".q { margin: 1em 0 } p { margin: 2em 0 }", '<div class="q"><p>a</p></div><p>x</p>', "margin-top: 40px"),
                (".q { margin: 1em 0 } p { margin: 0 }", '<div class="q"><p>a</p></div>text<p>x</p>', "margin-top: 0px"),
                ("li { margin: 1em 5em }", "<ul><li>x</li></ul>", "margin-top: 20px; margin-bottom: 20px"),
                ("p { text-indent: -2em }", "<p>x</p>", "text-indent: 0px"),
                ("", '<p style="font-size: 1.5em">x</p>', "font-size: 30px")):
            tag = catalog.re.search(r"<[^<>]*>(?=x<)", look(css, body))[0]
            self.assertIn(wanted, tag) if wanted else self.assertNotIn("font-", tag, css)
        capitals = look(".c { font-variant: small-caps } i { font-variant: normal }", '<p class="c">Ab&amp;Č<i>ne</i></p>')
        self.assertRegex(capitals, r'A<span style="[^"]*uppercase">b</span>&amp;Č<i>ne</i>')
        self.assertIn('<p align="justify">', look("body { text-align: justify }", "<p>x</p>"))
        self.assertIn('<h1 align="left"', look("body { text-align: justify }", "<h1>x</h1>"))
        self.assertIn('<p align="center">', look("body { text-align: justify }", '<div align="center"><p>x</p></div>'))
        self.assertIn('<hr width="45%"', look("hr { width: 45% }", '<hr width="9"/>'))
        self.assertIn('<hr width="30"', look("hr { width: 1.5em }", "<hr/>"))
        self.assertNotIn("<hr", look("hr { visibility: hidden }", "<p>a</p><hr/><p>b</p>"))
        hidden = ".h { display: none }"
        self.assertEqual(look(hidden, 'a<p class="h">b<i>c</i></p>d<img class="h"/>e'), '<div class="x-body">ade</div>')
        self.assertIn("text", look(hidden, '<span class="h">text'))  # never closed: better too much than nothing
        self.assertEqual(look("p { font-weight: bold }", "<p>x</p>", wanted={"display"}), '<div class="x-body"><p>x</p></div>')
        self.assertIn('align="center"', catalog.styled('<p STYLE="text-align: center">Hello</p>', [], 18))
        self.assertIn("x-beside", catalog.styled('<img width="150" style="float: left" src="a.jpg">', [], 18))
        self.assertNotIn("x-beside", catalog.styled('<img width="150" src="a.jpg">', [], 18))
        self.assertNotIn("x-beside", catalog.styled('<img width="150" style="float: left; width: 900px" src="a.jpg">', [], 18))
        both = catalog.styled('<img width="150" style="float: left" src="a.jpg"><img width="200" style="float: left" src="b.jpg">', [], 18)
        self.assertEqual(both.count("x-beside"), 2)
        self.assertNotEqual(*catalog.re.findall(r'width="(\d+)"', both)[:2])

    def test_styles_do_not_freeze_on_a_wicked_book(self):
        many = 200_000
        rules = catalog.css_rules("div div div > div div { font-weight: bold } " * 300)
        for text in ("<" + "a" * many, "<a " * many, "<a b" + "c" * many + ">", "<div>" * many, '<p class="' * many, "<p style='" + "a:b;" * 50_000 + "'>",
                     "<p>x" * 50_000, "<div>" * 150 + "</div><div>" * 50_000):
            start = time.perf_counter()
            catalog.styled(text, rules, 18)
            self.assertLess(time.perf_counter() - start, 4, text[:20])

    def test_mobi_text_in_an_odd_size(self):
        text = "slovo " * 50
        for size, small in (("1", "1"), ("-1", "-2"), ("+1", "2")):
            pages = catalog.usual_size([f'<font size="6">Nadpis</font><p><font size="{size}" color="red">{text}</font></p></font>',
                                        f'<font size="{small}">drobné</font><font size={size}>{text}</font>'])
            self.assertIn('<font size="6">Nadpis', pages[0])
            self.assertIn(f'<font size="3" color="red">{text}', pages[0])
            self.assertIn(f'<font size="3">{text}', pages[1])
            self.assertEqual('size="3">drobné' in pages[1], size == small)
        mixed = [f'<font size="1">{text}</font>{text * 2}']
        self.assertEqual(catalog.usual_size(mixed), mixed)

    def test_mobi_contents_skip_the_note_on_blank_pages(self):
        note = "THIS PAGE INTENTIONALLY LEFT BLANK"
        parts = f"<p>{note} Enemy Action</p>", f"<p>{note}</p><p>Epilogue</p>", f"<p>{note}</p>", "<p>Konec</p>"
        make_mobi(self.lib / "a.mobi", text=("<html><body>" + "<mbp:pagebreak/>".join(parts) + "</body></html>").encode())
        book = catalog.open_book(self.lib / "a.mobi", "mobi")
        self.assertEqual([entry[:2] for entry in book.contents()], [("Enemy Action", 0), ("Epilogue", 1), ("Konec", 3)])
        self.assertIn(note, book.html(0))
        self.assertEqual(book.html(0, normalize=True).count("<p>Enemy Action</p>"), 1)
        book.close()

    def test_finishing_a_book(self):
        make_epub(self.lib / "a.epub", body="<p>slovo </p>" * 200)
        window = self.window()
        window.status.setCurrentIndex(window.status.findData("reading"))
        self.assertEqual(window.empty.text(), "Teď nemáte nic rozečteného.")
        window.clear_filters()
        window.read(window.model.index(0, 0))
        reader, book = next(iter(window.readers)), window.books[0]["id"]
        status = lambda: next(b["status"] for b in window.catalog.books() if b["id"] == book)
        self.assertEqual((reader.done_reading.isVisibleTo(reader), status()), (True, "reading"))
        reader.page.verticalScrollBar().setValue(500)
        reader.done_reading.click()
        self.assertEqual(status(), "read")
        reader.reopen()  # a wrong click loses neither the status nor the place
        reader.remember()
        self.assertEqual((status(), len(window.catalog.places(book))), ("reading", 1))
        reader.done_reading.click()
        reader.stars[3].click()
        reader.accept()
        self.assertEqual((window.books[0]["status"], window.books[0]["rating"]), ("read", 4))
        self.assertFalse(window.catalog.places(book))  # the next reading starts from the beginning

    def test_lines_stay_readable_in_a_wide_window(self):
        make_epub(self.lib / "a.epub", body="<p>" + "Loď se pomalu blížila k ostrovu. " * 60 + "</p>")
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.resize(1900, 800)
        reader.show()

        def check():
            reader.page.document().size()  # finishes the layout
            block = reader.page.document().begin()
            self.assertEqual(reader.page.document().textWidth(), reader.page.viewport().width())
            self.assertTrue(55 <= block.layout().lineAt(1).textLength() <= 78, block.layout().lineAt(1).textLength())
        check()
        for family, size in (("Literata", 18), ("Source Sans 3", 24)):
            reader.change_text(reader_size=size)
            reader.change_text(reader_font=family)
            check()
        for width in (1300, 1700):
            reader.resize(width, 800)
            QApplication.processEvents()
            check()
        left = reader.page.viewport().x()
        self.assertLess(abs(reader.page.width() - reader.page.viewport().geometry().right() - left), 30)
        reader.close()

    def test_nameless_font_gets_a_name(self):
        font = bytearray((pathlib.Path(app.__file__).parent / "fonts" / "Vollkorn-Regular.ttf").read_bytes())
        self.assertEqual(catalog.named_font(bytes(font), "X"), font)
        entry = next(at for at in range(12, 1000, 16) if font[at:at + 4] == b"name")
        struct.pack_into(">H", font, struct.unpack_from(">L", font, entry + 8)[0] + 2, 0)  # no names at all
        number = QFontDatabase.addApplicationFontFromData(catalog.named_font(bytes(font), "Můj font"))
        self.assertEqual(QFontDatabase.applicationFontFamilies(number), ["M16fj font"])
        QFontDatabase.removeApplicationFont(number)

    def test_publisher_fonts(self):
        font = (pathlib.Path(app.__file__).parent / "fonts" / "Vollkorn-Regular.ttf").read_bytes()
        key = hashlib.sha1(b"urn:x:1").digest()
        hidden = bytes(b ^ key[i % 20] for i, b in enumerate(font[:1040])) + font[1040:]
        css = """/* p { font-family: Arial } */ @font-face { font-family: "Kniha"; src: url(f/k.ttf) }
            @font-face { font-family: Vadné; src: url(f/v.ttf) } @media all { body { font-family: Vadné, 'Kniha', serif } }
            p::first-line { font-family: Arial } h1.a, h2 { color: red; font-family: sans-serif !important }"""
        make_epub(self.lib / "a.epub", body='<link rel="stylesheet" href="s.css"/><p>text</p><h2>nadpis</h2><p>konec</p>',
                  description="</dc:description><dc:identifier>urn:x:1</dc:identifier><dc:description>", extra=(
                  ("O/s.css", css), ("O/f/k.ttf", hidden), ("O/f/v.ttf", b"nic"), ("META-INF/encryption.xml",
                   '<e><EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/><CipherData>'
                   '<CipherReference URI="O/f/k.ttf"/></CipherData></EncryptedData></e>')))
        book = catalog.open_book(self.lib / "a.epub", "epub")
        self.assertEqual(book.font("O/f/k.ttf"), font)
        reader = app.Reader(None, "a", book, self.cat)
        reader.show()

        def families():
            block, found = reader.page.document().begin(), {}
            while block.isValid():
                if block.text().strip():
                    found[block.text()] = (block.begin().fragment().charFormat().fontFamilies() or [None])[0]
                block = block.next()
            return found
        self.assertEqual(families(), dict.fromkeys(("text", "nadpis", "konec")))
        reader.fonts.setCurrentIndex(0)
        self.assertEqual(families(), {"text": "Vollkorn", "nadpis": "Source Sans 3", "konec": "Vollkorn"})
        self.assertFalse(any(b.isChecked() for b in reader.kinds))
        reader.kinds[0].click()
        self.assertEqual(families(), dict.fromkeys(("text", "nadpis", "konec")))
        reader.close()

    def test_detail_texts_take_only_the_space_they_need(self):
        make_epub(self.lib / "a.epub", description="Dlouhý popis knihy. " * 80)
        window = self.window()
        detail = dialogs.Detail(window, window.books[0])
        detail.show()
        qt.processEvents()
        short, empty = detail.description.height(), detail.notes.height()
        self.assertTrue(detail.more.isVisible())
        detail.more.click()
        self.assertGreater(detail.description.height(), 2 * short)
        detail.more.click()
        self.assertEqual(detail.description.height(), short)
        detail.notes.setPlainText("a\nb\nc\nd\ne")
        self.assertGreater(detail.notes.height(), empty * 1.5)
        detail.close()

    def test_dialogs_follow_the_order_on_screen(self):
        make_epub(self.lib / "a.epub", description="Dlouhý popis knihy. " * 80)
        window = self.window()
        detail = dialogs.Detail(window, window.books[0])
        detail.show()
        qt.processEvents()
        chain, widget = [], detail.status
        while widget is not detail.notes:
            chain.append(widget)
            widget = widget.nextInFocusChain()
        self.assertEqual([w for w in chain if w in (detail.status, *detail.stars, detail.description, detail.more)],
                         [detail.status, *detail.stars, detail.description, detail.more])
        height = detail.height()
        detail.edit_names(True)
        qt.processEvents()
        self.assertLess(detail.height(), height + 30)  # the fields replace the heading, they do not come on top of it
        detail.close()

    def test_theme_changes_at_once_and_cancel_takes_it_back(self):
        make_epub(self.lib / "a.epub")
        self.addCleanup(lambda: app.apply_theme("light"))
        self.cat.set("theme", "light")
        window = self.window()
        scans = []
        window.scan = lambda *a: scans.append(a)
        for close, after in (("reject", theme.LIGHT), ("save", theme.DARK)):
            def use():
                dialog = next(w for w in qt.topLevelWidgets() if isinstance(w, dialogs.Settings) and w.isVisible())
                dialog.theme.setCurrentIndex(dialog.theme.findData("dark"))
                self.assertEqual(app.colors, theme.DARK)
                self.assertEqual(dialog.colors["background"][1].text(), theme.DARK["grid"])
                getattr(dialog, close)()
            QTimer.singleShot(50, use)
            window.settings()
            self.assertEqual(app.colors, after)
        self.assertEqual((window.catalog.get("theme"), scans), ("dark", []))

    def test_card_is_filled_around_a_narrow_cover(self):
        picture = QImage(100, 300, QImage.Format.Format_RGB32)
        picture.fill(QColor("#c02020"))
        picture.save(str(self.data / "narrow.png"))
        QPixmapCache.clear()
        card = app.card_cover({"cover": str(self.data / "narrow.png"), "cover_key": "narrow"}, QSize(172, 226), 1).toImage()
        self.assertEqual(card.size().toTuple(), (172, 226))
        side = card.pixelColor(5, 113)
        self.assertGreater(side.red(), 2 * side.green())
        self.assertEqual(card.pixelColor(0, 0).alpha(), 0)  # the corner of the card stays round

    def test_covers_are_sharp_on_scaled_displays(self):
        (self.data / "sharp.jpg").write_bytes(picture("JPG", 320, 480))
        book, size = {"cover": str(self.data / "sharp.jpg"), "cover_key": "sharp"}, QSize(172, 226)
        QPixmapCache.clear()
        for ratio in (1, 1.25, 1.5, 2):
            card, cover = app.card_cover(book, size, ratio), widgets.cover_pixmap(book, size, ratio)
            self.assertEqual((card.width(), card.height()), (math.ceil(172 * ratio), math.ceil(226 * ratio)))
            self.assertEqual(card.devicePixelRatio(), ratio)
            self.assertAlmostEqual(cover.height(), 226 * ratio, delta=1)
            self.assertAlmostEqual(cover.deviceIndependentSize().height(), 226, delta=1)  # as big as before, only sharper

    def test_cards_keep_their_distance_in_any_width(self):
        for name in "abcdefgh":
            make_epub(self.lib / f"{name}.epub", title=name)
        window = self.window()
        for width in (900, 1000, 1090, 1300):
            window.resize(width, 600)
            qt.processEvents()
            lefts = sorted({window.grid.visualRect(window.model.index(row, 0)).left() for row in range(8)})
            self.assertEqual({b - a for a, b in zip(lefts, lefts[1:])}, {190}, width)
            free = window.grid.viewport().width() - lefts[-1] - 190
            self.assertTrue(len(lefts) == 8 or free < 200, (width, free))  # another card would not fit

    def test_open_button_answers_at_once(self):
        make_pdf(self.lib / "a.pdf")
        window = self.window()
        detail = dialogs.Detail(window, window.books[0])
        before = detail.opener.text()
        with mock.patch("app.QDesktopServices.openUrl", return_value=True):
            detail.opener.click()
        self.assertEqual((detail.opener.text(), detail.opener.isEnabled()), ("Otevírám…", False))
        self.wait(detail.opener.isEnabled)
        self.assertEqual(detail.opener.text(), before)

    def test_small_picture_stays_in_the_middle(self):
        make_epub(self.lib / "a.epub", body='<p align="justify"><img src="img/cover.png"/></p><p>text</p>')
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        blocks = [reader.page.document().begin(), reader.page.document().begin().next()]
        self.assertEqual([bool(b.blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter) for b in blocks], [True, False])
        reader.fonts.fill()
        heights = {reader.fonts.view().sizeHintForRow(row) for row in range(reader.fonts.count())}
        self.assertEqual(len(heights), 1)  # or the list of fonts hops under the mouse
        reader.close()

    def test_caption_goes_under_a_big_picture_and_symbols_stay_in_the_line(self):
        image, buffer = QImage(300, 200, QImage.Format.Format_RGB32), QBuffer()
        image.fill(QColor("#ff0000"))
        image.save(buffer, "PNG")
        big = '<img src="big.png"/>'
        body = (f'<p align="justify">{big}<b>Foto</b><br/>popisek</p><p>před <br/>{big} po</p>'
                '<p>znak <img src="big.png" width="20" height="13"/> v textu</p>' f"<p>{big}<br/>dole</p>")
        make_epub(self.lib / "a.epub", body=body, extra=[("O/big.png", bytes(buffer.data()))])
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        self.assertEqual([line.strip() for line in reader.page.document().toRawText().split("\u2029")],
                         ["\ufffc", "Foto\u2028popisek", "před", "\ufffc", "po", "znak \ufffc v textu", "\ufffc", "dole"])
        reader.close()

    def test_drawings_on_the_page(self):
        square = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"{}><path d="M0 0H10V10H0Z"{}/></svg>'
        body = ('<p>x<img src="f.svg" style="width: 40px; height: 20px; vertical-align: -5px"/>x</p><p>x<img src="f.svg" style="height: 60px; vertical-align: -30px"/>x</p>'
                '<p><img src="g.svg"/></p><p>x<img src="broken.svg" alt="a &lt; b"/></p><p>x<img src="none.svg" data-tex="y"/></p>'
                '<p><img src="wide.svg"/></p><p><img src="f.svg" style="width: 50%"/></p>')
        make_epub(self.lib / "a.epub", body=body, extra=[
            ("O/f.svg", square.format("", "")), ("O/g.svg", square.format(' width="30pt" height="30pt"', ' fill="#c00000"')),
            ("O/wide.svg", square.format(' width="28000px" height="28000px"', "")), ("O/broken.svg", "<svg")])
        for normalize in (True, False):
            for page in ("light", "dark"):
                self.cat.set("reader_normalize", normalize)
                self.cat.set("reader_page", page)
                reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
                reader.resize(900, 900)
                reader.show()
                qt.processEvents()
                document = reader.page.document()
                sizes, block = [], document.begin()
                while block.isValid():
                    parts = block.begin()
                    while not parts.atEnd():
                        if parts.fragment().charFormat().isImageFormat():
                            look = parts.fragment().charFormat().toImageFormat()
                            sizes.append((look, reader.page.picture(QUrl(look.name()))))
                        parts += 1
                    block = block.next()
                self.assertEqual([look.width() for look, _ in sizes[:3]], [40, 60, 0])
                self.assertAlmostEqual(reader_module.picture_size(sizes[2][1])[0], 40, delta=1)
                self.assertLessEqual(reader_module.picture_size(sizes[3][1])[0], reader.page.column() + 1)
                self.assertTrue(is_half(sizes[4][0]))
                self.assertIn("a < b", document.toPlainText())
                self.assertIn("xy", document.toPlainText())

                # The bottom of the drawing stands as far under the line as the book wants.
                shot = reader.page.viewport().grab().toImage()
                line = document.begin().layout().lineAt(0)
                baseline = document.documentLayout().blockBoundingRect(document.begin()).top() + line.y() + line.ascent()
                x = int(document.documentMargin() + line.cursorToX(1)[0]) + 20
                ink, paper = QColor(reader.look["text"]), QColor(reader.look["page"])
                ratio = shot.devicePixelRatio()
                column = [shot.pixelColor(int(x * ratio), int(y * ratio)) for y in range(int(baseline) + 12)]
                rows = [y for y, color in enumerate(column) if abs(color.lightness() - ink.lightness()) < 20]
                self.assertAlmostEqual(rows[-1] + 1, baseline + 5, delta=1.5)
                self.assertAlmostEqual(len(rows), 20, delta=2)
                self.assertNotEqual(ink, paper)
                self.assertAlmostEqual(line.height(), QFontMetricsF(reader.page.font()).height(), delta=7)
                corner = sizes[2][1].pixelColor(1, 1)
                self.assertEqual(corner, QColor("#c00000"))  # a drawing in colours keeps them
                reader.close()

    def test_mathml_on_the_page(self):
        fraction = "<mfrac><mi>a</mi><mi>b</mi></mfrac>"
        long = "<mi>x</mi><mo>+</mo>" * 60
        body = (f'<p>x<math>{fraction}</math>x <math display="block">{fraction}</math> y</p><h1>x<math>{fraction}</math></h1><p><math>{long}</math></p>'
                '<p>x<math alttext="a &lt; b"><ci>c</ci></math>x<math><cn>7</cn></math>x<math/>x<math altimg="f.svg" alttext="NE"><ci>c</ci></math></p>')
        make_epub(self.lib / "a.epub", body=body, extra=[
            ("O/f.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" width="33" height="33"><path d="M0 0H10V10H0Z"/></svg>')])
        for normalize, page in ((True, "light"), (True, "dark"), (False, "sepia"), (False, "sage")):
            self.cat.set("reader_normalize", normalize)
            self.cat.set("reader_page", page)
            reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
            reader.resize(900, 900)
            reader.show()
            qt.processEvents()
            document, sizes, block = reader.page.document(), [], reader.page.document().begin()
            while block.isValid():
                parts = block.begin()
                while not parts.atEnd():
                    if parts.fragment().charFormat().isImageFormat():
                        sizes.append((reader.page.sketches[parts.fragment().charFormat().toImageFormat().name()], block))
                    parts += 1
                block = block.next()
            inline, alone, heading, wide, spare = sizes
            self.assertEqual(alone[1].text().strip(), "\ufffc")
            self.assertTrue(alone[1].blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter)
            self.assertGreater(alone[0].height, inline[0].height)
            self.assertGreater(heading[0].height, inline[0].height * 1.2)
            self.assertLessEqual(wide[0].width, reader.page.column() + 1)
            self.assertAlmostEqual(spare[0].width, 33, delta=1)
            self.assertIn("xa < bx7xx\ufffc", document.toPlainText().replace("\n", ""))
            # Something in the colour of the text is painted where the formula is.
            line = inline[1].layout().lineAt(0)
            top = document.documentLayout().blockBoundingRect(inline[1]).top()
            left = document.documentMargin() + line.cursorToX(1)[0]
            shot, ink = reader.page.viewport().grab().toImage(), QColor(reader.look["text"]).lightness()
            drawn = [y for y in range(int(top), int(top + line.height())) for x in range(int(left), int(left + inline[0].width))
                     if abs(shot.pixelColor(x, y).lightness() - ink) < 40]
            baseline = top + line.y() + line.ascent()
            self.assertLess(min(drawn), baseline - 5)
            self.assertAlmostEqual(max(drawn), baseline + inline[0].drop, delta=3)
            reader.close()

    def test_formulas_of_the_next_section_are_drawn_ahead(self):
        make_epub(self.lib / "a.epub", body="<p>a</p>")
        book = catalog.open_book(self.lib / "a.epub", "epub")
        sections = ["<p>a</p>", "<p>b</p>", "<math><mn>1</mn></math><math><ci>x</ci></math><math><mn>2</mn></math>", "<math><mn>3</mn></math>"]
        book.chapters = list(range(len(sections)))
        book.text, book.rules = lambda index: f"<html><body>{sections[index]}</body></html>", lambda index: []
        book.sizes = lambda: [1] * len(sections)
        reader_module.drawn_formula.cache_clear()
        with mock.patch.object(formulas, "draw", wraps=formulas.draw) as draw:
            reader = app.Reader(None, "a", book, self.cat)
            draw.assert_not_called()
            while reader.ahead.isActive():
                app.QApplication.processEvents()
            self.assertEqual(draw.call_count, 3)  # over the section without any, but no further
            reader.go(2)
            self.assertEqual((draw.call_count, len(reader.page.sketches)), (3, 2))
            reader.done(0)
            self.assertFalse(reader.ahead.isActive())

    def test_formulas_of_different_height_share_a_line(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0H10V10H0Z"/></svg>'
        cases = [(20, 0), (80, 40), (12, 4), (50, 10)]  # height and depth under the line
        body = "".join(f'<img src="f.svg" style="width: 20px; height: {height}px; vertical-align: -{deep}px"/> ' for height, deep in cases)
        make_epub(self.lib / "a.epub", body=f"<p>x {body}x</p>", extra=[("O/f.svg", svg)])
        for spacing in (1.3, 2.0):
            self.cat.set("reader_spacing", spacing)
            reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
            reader.resize(900, 700)
            reader.show()
            qt.processEvents()
            document = reader.page.document()
            block = document.begin()
            line = block.layout().lineAt(0)
            baseline = document.documentLayout().blockBoundingRect(block).top() + line.y() + line.ascent()
            shot, ink = reader.page.viewport().grab().toImage(), QColor(reader.look["text"]).lightness()
            for number, (height, deep) in enumerate(cases):
                x = int(document.documentMargin() + line.cursorToX(2 + 2 * number)[0]) + 10
                rows = [y for y in range(shot.height()) if abs(shot.pixelColor(x, y).lightness() - ink) < 20]
                self.assertAlmostEqual(rows[-1] + 1, baseline + deep, delta=1.5)
                self.assertAlmostEqual(len(rows), height, delta=1)
            reader.close()

    def test_block_inside_a_paragraph_has_a_line_of_its_own(self):
        rules = [(".e", "display: block; text-align: center")]
        text = catalog.styled('<p id="a" align="justify">x <span class="e"><b>f</b></span> y</p><p><span class="e">g</span></p>', rules, 18)
        self.assertEqual(re.sub(r"<(/?\w+)[^<>]*>", r"<\1>", text), "<p>x </p><div><b>f</b></div><p> y</p><div>g</div>")
        self.assertEqual((text.count('align="center"'), len(re.findall(r"\sid=", text))), (2, 1))
        self.assertIn("text-indent: 0px", text)
        hidden = catalog.styled('<p>x<i style="display: none"><span class="e">f</span></i>y</p>', rules, 18)
        self.assertEqual(hidden, "<p>xy</p>")
        for normalize in (True, False):
            self.cat.set("reader_normalize", normalize)
            make_epub(self.lib / "a.epub", body='<style>.e { display: block; text-align: center }</style><p>x <span class="e">'
                      '<img src="img/cover.png" width="50"/></span> y</p><p>z</p>')
            reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
            blocks = [reader.page.document().findBlockByNumber(number) for number in range(4)]
            self.assertEqual([block.text().strip() for block in blocks], ["x", "\ufffc", "y", "z"])
            self.assertTrue(blocks[1].blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter)
            reader.done(0)  # close() does nothing in a window never shown and the book would stay open

    def test_small_caption_has_even_lines_and_ends_before_the_heading(self):
        image, buffer = QImage(300, 200, QImage.Format.Format_RGB32), QBuffer()
        image.save(buffer, "PNG")
        body = ('<p align="justify"><img src="big.png"/><font size="1">Foto</font><br/><font size="1">' + "slovo " * 40 +
                "</font><br/><b> Nadpis</b></p><p>text</p>")
        make_epub(self.lib / "a.epub", body=body, extra=[("O/big.png", bytes(buffer.data()))])
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        caption = reader.page.document().begin().next()
        self.assertEqual((caption.next().text(), caption.blockFormat().bottomMargin()), ("Nadpis", reader.page.AFTER_CAPTION))
        for steps in (0, 6):
            reader.zoom(steps)
            lines = [caption.layout().lineAt(n).y() for n in range(caption.layout().lineCount())]
            steps = [b - a for a, b in zip(lines, lines[1:])]
            self.assertGreater(len(steps), 1)
            self.assertLessEqual(max(steps) - min(steps), 1)
            self.assertLess(max(steps), 1.3 * reader.page.size_)
        reader.close()

    def test_pictures_have_the_size_from_the_book(self):
        css = """/* x */ .num img { width: 42%; height: auto } figure img { max-width: 100% } figure.p img { width: 30%; }
            .seal { width: 90%; max-width: 100px } #box { width: 50% } img.all { min-width: 5%; width: 100% }
            @media print { p::first-line, body { width: 10% } } .icon { width: 1em }"""
        cases = {'<div class="num"><img src="p.png"/></div>': 0.42, '<figure class="p"><img src="p.png"/></figure>': 0.3,
                 '<figure><img src="p.png"/></figure>': 1, '<p><img class="seal" src="p.png"/></p>': 100,
                 '<div id="box"><div><img class="all" src="p.png"/></div></div>': 0.5, '<p><img class="all" src="p.png"/></p>': 1,
                 '<p><img src="p.png" style="height:auto; width:51%"/></p>': 0.51, '<p><img src="p.png"/></p>': 1,
                 '<p>text <img class="icon" src="p.png"/> text</p>': 18}
        for number, (body, size) in enumerate(cases.items()):
            path = self.lib / f"{number}.epub"
            make_epub(path, body=f"<style>{css}</style>{body}", extra=[("O/p.png", picture(width=1200, height=1200))])
            reader = app.Reader(None, "a", catalog.open_book(path, "epub"), self.cat)
            reader.show()
            qt.processEvents()
            found, block = [], reader.page.document().begin()
            while block.isValid():
                parts = block.begin()
                while not parts.atEnd():
                    if parts.fragment().charFormat().isImageFormat():
                        found.append((parts.fragment().charFormat().toImageFormat().maximumWidth().value(1000), block.text().count("text")))
                    parts += 1
                block = block.next()
            (width, text), = found
            self.assertAlmostEqual(width, size if size > 1 else size * 1000, delta=1.1, msg=body)
            self.assertEqual(text, 2 if "text" in body else 0, body)
            reader.close()

    def test_only_a_width_from_the_book_enlarges_a_picture(self):
        css = """img { max-width: 100% } figure.full img { width: 100% } figure.full img.own { width: auto } .part img { width: 80% }
            .most img { max-width: 80% } #box { width: 90% } .em img { width: 100%; max-width: 20em }"""
        cases = {'<img src="p.png"/>': 200, '<figure><img src="p.png"/></figure>': 200, '<figure class="full"><img src="p.png"/></figure>': 1,
                 '<figure class="full"><img class="own" src="p.png"/></figure>': 200, '<div class="part"><img src="p.png"/></div>': 0.8,
                 '<div class="most"><img src="p.png"/></div>': 200, '<div id="box"><img src="p.png"/></div>': 200,
                 '<div class="em"><img src="p.png"/></div>': 360, '<p><img src="p.png" style="width: 70%"/></p>': 0.7,
                 '<p><img src="p.png" width="525" height="262"/></p>': 1, '<p><img src="p.png" width="300"/></p>': 300,
                 '<p><img src="p.png" height="50"/></p>': 100,
                 '<p><img src="p.png" height="100%"/></p>': 200, '<p>\xa0 <img src="p.png"/><span>\xa0 \xa0\xa0</span></p>': 200, '<p><img src="p.png" width="50%"/></p>': 0.5,
                 '<p><img src="p.png" width="100%" height="100%"/></p>': 1, '<div class="part"><img src="p.png" width="30%"/></div>': 0.8}
        make_epub(self.lib / "a.epub", body=f"<style>{css}</style>" + "".join(cases), extra=[("O/p.png", picture(width=200, height=100))])
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.resize(1100, 800)
        reader.show()
        for letters in (68, 85):  # the pictures follow the column
            reader.change_text(reader_width=letters)
            qt.processEvents()
            room = reader.page.viewport().width() - 2 * reader.page.document().documentMargin()
            self.assertGreater(room, 500)
            block, found = reader.page.document().begin(), []
            while block.isValid():
                line = block.layout().lineAt(0)
                found.append((line.naturalTextWidth(), line.ascent()))
                block = block.next()
            for (width, height), (body, wanted) in zip(found, cases.items(), strict=True):
                wanted = wanted * room if wanted <= 1 else wanted
                self.assertAlmostEqual(width, wanted, delta=2, msg=body)
                self.assertAlmostEqual(height, wanted / 2, delta=3, msg=body)
        reader.close()

    def test_section_with_a_tall_picture_opens_at_its_top(self):
        make_epub(self.lib / "a.epub", body='<p><img src="p.png" height="100%"/><br/>x</p><p>Text</p>', extra=[("O/p.png", picture(width=600, height=2000))])
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        qt.processEvents()
        self.assertGreater(reader.page.verticalScrollBar().maximum(), 500)
        self.assertEqual(reader.page.verticalScrollBar().value(), 0)
        reader.page.verticalScrollBar().setValue(300)
        reader.page.scroll_to(0)
        self.assertLess(reader.page.verticalScrollBar().value(), 60)  # at most the margin
        reader.close()

    def test_hourglass_while_a_long_section_is_made_ready(self):
        make_epub(self.lib / "a.epub", body="<p>text</p>")
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        self.addCleanup(lambda: reader.done(0))
        seen, load = [], reader.load

        def watched():
            seen.append(qt.overrideCursor() and qt.overrideCursor().shape())
            load()
        with mock.patch.object(reader, "load", watched):
            for reader.sizes[0] in (100, 200_000):
                reader.go(0)
                reader.zoom(1)
                self.assertIsNone(qt.overrideCursor())
        self.assertEqual(seen, [None, None, Qt.CursorShape.WaitCursor, Qt.CursorShape.WaitCursor])
        with self.assertRaises(ZeroDivisionError), waiting(200_000):
            1 / 0
        self.assertIsNone(qt.overrideCursor())  # not even an error leaves it there

    def test_credit_and_caption_under_a_picture(self):
        make_epub(self.lib / "a.epub", body="""<style>figure p.credit, figcaption { font-weight: bold }</style><p>Text.</p>
            <figure><img src="p.png"/><p class="credit">USAF Photo</p><figcaption>Popisek</figcaption></figure><p>Další.</p>
            <p><img src="p.png"/></p><p><font size="1">a</font></p><p><font size="1">b</font></p><p><font size="1">c</font></p>""",
                  extra=[("O/p.png", picture(width=300, height=200))])
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.resize(1000, 700)
        reader.show()
        for letters in (68, 48, 100):
            reader.change_text(reader_width=letters)
            qt.processEvents()
            blocks, block = {}, reader.page.document().begin()
            while block.isValid():
                blocks[block.text()] = block
                block = block.next()
            left = lambda name: blocks[name].blockFormat().leftMargin()
            room = reader.page.viewport().width() - 2 * reader.page.document().documentMargin()
            self.assertAlmostEqual(left("USAF Photo"), (room - 300) / 2, delta=2)
            self.assertEqual((left("Popisek"), blocks["Popisek"].blockFormat().alignment()), (0, Qt.AlignmentFlag.AlignHCenter))
            for name in ("USAF Photo", "Popisek"):
                font = blocks[name].begin().fragment().charFormat().font()
                self.assertTrue(font.bold() and QFontInfo(font).pixelSize() < 18, name)
            self.assertNotEqual(blocks["a"].blockFormat().alignment(), Qt.AlignmentFlag.AlignHCenter)  # three: just small text
        reader.close()

    def test_arrow_keys_turn_sections(self):
        text = "<html><body>" + "<mbp:pagebreak/>".join(f"<p>{i}</p>" for i in range(3)) + "</body></html>"
        make_mobi(self.lib / "a.mobi", text=text.encode())
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.mobi", "mobi"), self.cat)
        reader.show()
        reader.activateWindow()
        reader.page.setFocus()
        qt.processEvents()
        for key, chapter in ((Qt.Key.Key_Right, 1), (Qt.Key.Key_Right, 2), (Qt.Key.Key_Right, 2), (Qt.Key.Key_Left, 1)):
            QTest.keyClick(reader.page, key)
            self.assertEqual(reader.page.chapter, chapter)
        reader.show_contents.click()
        QTest.keyClick(reader.wanted, Qt.Key.Key_Left)
        self.assertEqual(reader.page.chapter, 1)
        reader.close()

    def test_changes_wait_for_a_dialog_without_new_scans(self):
        make_epub(self.lib / "a.epub")
        self.scan()
        with mock.patch.object(app, "SETTLE_MS", 10), mock.patch.object(app, "Scan", wraps=app.Scan) as scans:
            window = self.window()
            self.wait(lambda: scans.called and not window.thread_)
            dialog = QDialog(window)
            dialog.setModal(True)
            dialog.show()
            make_epub(self.lib / "b.epub", title="Nová")
            window.scan()
            count = len(scans.call_args_list)
            self.wait(lambda: not window.thread_)
            QTest.qWait(300)
            self.assertLessEqual(len(scans.call_args_list), count + 1)  # the folder watcher may ask for one
            self.assertEqual(len(window.books), 1)
            dialog.close()
            self.wait(lambda: len(window.books) == 2)
            window.close()

    def test_sample_book_is_shown_whole(self):
        samples.write(self.lib / "a.epub")
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        qt.processEvents()
        squeeze = lambda text: "".join(text.split()).replace("\ufffc", "").casefold()
        shown, at = squeeze(reader.page.toPlainText()), 0
        for name, html in samples.PARTS:
            html = re.sub(r"<math.*?</math>", "", html)  # drawn
            for text in (name, *ET.fromstring(f'<x xmlns:epub="e">{html}</x>').itertext()):
                found = shown.find(squeeze(text), at)
                if text == "NEVIDĚT":
                    self.assertNotIn(squeeze(text), shown)
                else:
                    self.assertGreaterEqual(found, 0, f"{name}: {text[:40]}")
                    at = found + len(squeeze(text))
        self.assertGreaterEqual(len(reader.page.sketches), sum(html.count("<math") for _, html in samples.PARTS))
        self.assertEqual(reader.page.horizontalScrollBar().maximum(), 0)
        reader.close()

    def test_look_from_the_book(self):
        samples.write(self.lib / "a.epub")
        self.cat.set("reader_normalize", False)
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        document, flags = reader.page.document(), Qt.AlignmentFlag

        def look(text):
            cursor = document.find(text, 0, QTextDocument.FindFlag.FindCaseSensitively)
            self.assertFalse(cursor.isNull(), text)
            return cursor.charFormat(), cursor.blockFormat().alignment()
        self.assertTrue(look("Kdo se ptá")[0].fontItalic())
        self.assertFalse(look("stojaté")[0].fontItalic())
        self.assertEqual(look("verzálky")[0].fontCapitalization(), QFont.Capitalization.AllUppercase)
        self.assertIn("Kapitálky", document.toPlainText())  # to copy and search
        self.assertEqual(look("K")[0].fontCapitalization(), QFont.Capitalization.MixedCase)
        self.assertEqual(look("apitálky")[0].fontCapitalization(), QFont.Capitalization.AllUppercase)
        self.assertEqual(QFontInfo(look("apitálky")[0].font()).pixelSize(), 14)
        self.assertGreater(look("prostrkané")[0].fontLetterSpacing(), 3)
        for normal in (18, 24):  # sizes follow the size of the text
            for text, size in (("Druhý. Loď", 1), ("větší", 1.4), ("a ještě menší", 0.7), ("Nadpis první", 1.8), ("Drobné", 0.7)):
                self.assertAlmostEqual(QFontInfo(look(text)[0].font()).pixelSize(), size * normal, delta=0.6, msg=text)
            reader.change_text(reader_size=24)
        sides = {"Kdo se ptá": flags.AlignHCenter, "Karel Čapek": flags.AlignRight, "Nadpis druhé": flags.AlignHCenter, "715": flags.AlignRight}
        for choice, usual in ((None, flags.AlignJustify), ("left", flags.AlignLeft), ("justify", flags.AlignJustify)):
            reader.sides[choice].click()
            for text, side in {**sides, "Druhý. Loď": usual, "Nadpis třetí": flags.AlignLeft}.items():
                self.assertTrue(look(text)[1] & side, f"{choice}: {text}")
        self.assertNotIn("NEVIDĚT", document.toPlainText())
        reader.close()

    def test_paragraphs_and_headings(self):
        samples.write(self.lib / "a.epub")
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()

        def shape(text):
            return reader.page.document().find(text).blockFormat()
        for size in (18, 26):
            reader.change_text(reader_size=size, reader_normalize=True)
            for text in ("Druhý. Loď", "První. Loď"):
                self.assertEqual((shape(text).textIndent(), shape(text).topMargin()), (0, 12))
            for text, level in (("Písmo", 3), ("Citace", 3)):
                above, below = shape(text).topMargin(), shape(text).bottomMargin()
                self.assertGreater(above, 2 * below - 2)
                self.assertGreater(below, 0.5 * size)
            self.assertEqual(shape("Nadpis první").topMargin(), 0)  # right under another heading
            self.assertAlmostEqual(QFontInfo(reader.page.document().find("Nadpis první").charFormat().font()).pixelSize(), 1.8 * size, delta=1)
            reader.change_text(reader_normalize=False)
            second = shape("Druhý. Loď")
            self.assertAlmostEqual(second.textIndent(), 1.2 * size, delta=1)
            self.assertEqual((second.topMargin(), second.bottomMargin()), (0, 0))
            self.assertEqual(shape("První. Loď").textIndent(), 0)
            self.assertAlmostEqual(shape("Byl pozdní").textIndent(), -1.5 * size, delta=1)
            self.assertAlmostEqual(shape("Byl pozdní").leftMargin(), 3 * size, delta=1)
            self.assertLessEqual(shape("Daleko").leftMargin(), 4 * size)
            self.assertEqual(shape("Mimo stránku").leftMargin(), 0)
        reader.close()

    def test_system_fonts_wait_until_they_are_wanted(self):
        make_epub(self.lib / "a.epub")
        self.cat.set("reader_font", "Nějaké systémové")
        with mock.patch.object(QFontDatabase, "families", return_value=["Jiné", "Nějaké systémové", "@Jiné"]) as families, \
                mock.patch.object(QFontDatabase, "isSmoothlyScalable", return_value=True):
            reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
            reader.show()
            reader.show_panel.click()
            families.assert_not_called()
            self.assertEqual(reader.fonts.currentText(), "Nějaké systémové")
            reader.fonts.setFocus()
            reader.fonts.fill()
            families.assert_called_once()
            self.assertEqual(reader.fonts.currentText(), "Nějaké systémové")
            self.assertGreaterEqual(reader.fonts.findText("Jiné"), 0)
            self.assertEqual(self.cat.get("reader_font"), "Nějaké systémové")
        reader.close()

    def test_quotes_lists_and_lines(self):
        samples.write(self.lib / "a.epub")
        self.cat.set("reader_size", 20)
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.resize(1000, 800)
        reader.show()
        for normalize in (True, False):
            reader.change_text(reader_normalize=normalize)
            qt.processEvents()
            document = reader.page.document()
            block = lambda text, document=document: document.find(text).block()
            quote = block("Značka. Loď").blockFormat()
            self.assertEqual((quote.leftMargin(), quote.rightMargin()), (30, 30))
            self.assertEqual(block("Vysvětlení").blockFormat().leftMargin(), 30)
            self.assertTrue(document.find("Pojem", document.find("Seznam pojmů")).charFormat().font().bold())
            self.assertGreater(block("odrážka").blockFormat().bottomMargin(), 5)
            number = block("velké číslo")
            wide = QFontMetricsF(reader.page.font()).horizontalAdvance(number.textList().itemText(number))
            self.assertGreater(document.indentWidth(), wide)
            lines, at = [], document.begin()
            while at.isValid():
                if at.blockFormat().hasProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth.value):
                    lines.append(at.blockFormat().lengthProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth.value).value(100))
                at = at.next()
            self.assertEqual(lines, [25, 25, 25] if normalize else [25, 60])
        layout = document.documentLayout()  # under a quotation made of a <div>
        above, below = block("Styl. Loď"), block("Styl. Loď").next()
        gap = layout.blockBoundingRect(below).top() - layout.blockBoundingRect(above).bottom()
        self.assertAlmostEqual(gap, 20, delta=1)
        reader.close()

    def test_epigraphs(self):
        quote = '<blockquote epub:type="epigraph"><p><em>Slova.</em></p><p class="attrib">—Autor</p></blockquote>'
        texts = (f"<h1>Kapitola</h1>{quote}<p>Dál.</p>", quote.replace(' epub:type="epigraph"', "") + "<p>Dál.</p>",
                 '<h1>K</h1><div class="big epigraph"><div><p>Slova.</p></div><p>&#8212;Autor</p><p> </p></div><p>Dál.</p>',
                 "<blockquote><p>– Ahoj.</p><p>– Nazdar.</p></blockquote><p>Dál.</p>",
                 '<div class="epigraph-x"><p>Slova.</p><p>—Autor</p></div><p>Dál.</p>')
        self.cat.set("reader_size", 20)

        def open_reader(chapter):
            make_epub(self.lib / f"{chapter}.epub", body=texts[chapter])
            return app.Reader(None, "a", catalog.open_book(self.lib / f"{chapter}.epub", "epub"), self.cat)
        for chapter, above in ((0, 30), (1, 16), (2, 30)):
            reader = open_reader(chapter)
            reader.show()
            page = reader.page.document()
            words, name = page.find("Slova.").block(), page.find("Autor").block()
            look, sign = words.blockFormat(), name.blockFormat()
            self.assertEqual((look.topMargin(), look.bottomMargin(), look.leftMargin(), look.rightMargin()), (above, 0, 30, 30), chapter)
            self.assertEqual((sign.topMargin(), sign.bottomMargin(), sign.leftMargin(), sign.rightMargin()), (0, 16, 30, 30), chapter)
            self.assertTrue(sign.alignment() & Qt.AlignmentFlag.AlignRight)
            reader.close()
        for chapter, words in ((3, "Nazdar"), (4, "Autor")):
            reader = open_reader(chapter)
            reader.show()
            page = reader.page.document()
            self.assertFalse(page.find(words).block().blockFormat().alignment() & Qt.AlignmentFlag.AlignRight)
            reader.close()

    def test_boxes(self):
        def boxed(css, body='<div class="b"><p>x</p></div>'):
            text = catalog.styled(body, [(".b", css)], 20)
            self.assertEqual((text.count("<table"), text.count("</table>")), (1, 1) if "<table" in text else (0, 0))
            return "<table" in text
        for css in ("border: 1px solid black", "border: solid #000", "border: .5pt dotted rgb(0, 0, 0)", "background: #eee",
                    "border-style: solid; border-width: 1px", "background-color: rgba(1, 2, 3, 0.2)",
                    "background-color: rgb(0, 0, 0)", "background-color: rgb(0 0 0 / 5%)", "background-color: #000", "background-color: #e0e0e0",
                    "background-color: #00000080"):
            self.assertTrue(boxed(css), css)
        for css in ("border: 0", "border: none", "border: 0 solid", "border-style: solid; border-width: 0", "border-top: 1px solid",
                    "border-style: solid; border-width: 0 0 0 2px", "background: white", "background: transparent",
                    "background-color: #ffffff", "background-color: rgba(0, 0, 0, 0)", "background-color: rgba(255, 255, 255, 0)",
                    "background-color: rgba(0, 0, 0, 0.0)", "background-color: rgba(0, 0, 0, .0)",
                    "background-color: hsla(120, 50%, 50%, 0)", "background: rgba(0, 0, 0, 0) no-repeat",
                    "background-color: rgba(0, 0, 0, 0%)", "background-color: rgb(0 0 0 / 0)", "background-color: hsl(0 0% 0% / 0%)",
                    "background-color: #00000000", "background-color: #0000",
                    "border-color: red", "border: 1px solid; display: none"):
            self.assertFalse(boxed(css), css)
        self.assertTrue(boxed("border: 1px solid", '<div class="b"><p>x</p><div class="b">y</div></div>'))  # one is enough
        self.assertTrue(boxed("border: 1px solid", '<div class="b"><p>x</p>'))  # never closed
        self.assertFalse(boxed("border: 1px solid", '<p class="b">x</p>'))

    def test_tables(self):
        longest = "nejneobhospodařovávatelnějšími"
        body = ('<table><tr><th>Rok</th><th>Text</th><th>Počet</th></tr><tr><td>1976</td><td>' + "Dlouhý popis. " * 30 + longest
                + '</td><td align="right">15,000</td></tr><tr><td>1982</td><td><p>a</p><p>b</p></td><td>2</td></tr></table>'
                '<p><img src="img/cover.png"/></p><table><tr><td>První</td><td>x</td></tr></table>')
        make_epub(self.lib / "a.epub", body=body)
        self.cat.set("reader_size", 20)
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.resize(860, 800)
        reader.show()
        for normalize in (True, False):
            reader.change_text(reader_normalize=normalize)
            qt.processEvents()
            document = reader.page.document()
            table = document.rootFrame().childFrames()[0]
            line = lambda row, table=table: table.cellAt(row, 0).format().toTableCellFormat()
            self.assertEqual([line(row).bottomBorder() for row in range(3)], [1, 1, 0])
            self.assertEqual([line(row).bottomBorderBrush().color().name() for row in range(2)],
                             [reader.look["muted"], reader.look["border"]])
            self.assertEqual((line(1).leftPadding(), line(1).topPadding()), (12, 6))
            self.assertEqual(QFontInfo(document.find("1976").charFormat().font()).pixelSize(), 18)
            self.assertEqual(table.cellAt(2, 1).firstCursorPosition().blockFormat().topMargin(), 0)
            self.assertEqual(table.cellAt(2, 1).lastCursorPosition().blockFormat().bottomMargin(), 0)
            for words in ("1976", "15,000", "Počet"):  # not broken by the long text next to them
                self.assertEqual(document.find(words).block().layout().lineCount(), 1, words)
            self.assertEqual(reader.page.horizontalScrollBar().maximum(), 0)
            self.assertFalse(reader.page.captions)  # a cell under a picture is not its caption
        reader.close()

    def test_text_is_laid_out_before_a_credit_moves(self):
        make_epub(self.lib / "a.epub", body="<p>Slova v řádku.</p>" * 3000)
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        page, missing = reader.page, []

        class Credit:  # whether the end of the text gets lost after a change that comes too early depends on time
            def blockFormat(self):
                return QTextBlockFormat()

            def mergeBlockFormat(self, look):
                missing.append(page.document().lastBlock().layout().lineCount() == 0)

        reader.load()
        page.credits = [(Credit(), 10, QTextLength(QTextLength.Type.PercentageLength, 100))]
        page.fit()
        reader.close()
        self.assertEqual(missing, [False])

    def test_notes(self):
        body = ('<h2>Nadpis<sup><a href="#h">1</a></sup></h2>'
                '<p id="back">Text<a id="r1" href="#n1">1</a> a <sup><a href="#n2">2</a></sup> a <a epub:type="noteref" href="#n3">x</a>.</p>'
                '<p>Rejstřík: <a href="#p136">136</a>, <a href="#back">1</a>, <a href="#h">1</a>, <a href="#nic">7</a>, <a href="#n1">viz</a></p>'
                '<p><a href="#n1">1</a> Obsah</p><p id="p136">Strana, kde 136 je uvnitř.</p><h3 id="h">1 Kapitola</h3>'
                '<div id="n1"><p><a href="#r1">1</a>. První <i class="k">kurzíva</i> <img src="x"/>text. <a href="#r1">↩</a></p></div>'
                '<ol><li>Jiná</li><li id="n2">Druhá &amp; poslední</li></ol><aside id="n3" epub:type="footnote"><p>Třetí</p><p>dva</p></aside>')
        make_epub(self.lib / "a.epub", body=body)
        book = catalog.open_book(self.lib / "a.epub", "epub")
        def note(url):
            found = catalog.note(book, 0, url)
            return found and " ".join(found[2].split())
        self.assertEqual(note("#n1"), "<div><p>1. První <i>kurzíva</i> <img src=\"x\"/>text. </p></div>")
        self.assertEqual(note("#n2"), "Druhá &amp; poslední")
        self.assertIn("<p>Třetí</p><p>dva</p>", note("#n3"))
        for url in ("#p136", "#back", "#h", "#nic", "#r1", "c%201.xhtml", "http://a.cz/#n1"):
            self.assertIsNone(note(url), url)

        reader = app.Reader(None, "a", book, self.cat)
        reader.show()
        reader.follow(QUrl("#n1"))
        self.assertTrue(reader.note.isVisible())
        self.assertIn("První kurzíva", reader.note.findChild(QTextBrowser).toPlainText())
        QTest.keyClick(reader.note.findChild(QTextBrowser), Qt.Key.Key_Escape)
        self.assertFalse(reader.note.isVisible())
        self.assertTrue(reader.isVisible())
        spot = next(QPoint(x, y) for y in range(0, 300, 4) for x in range(0, reader.page.viewport().width(), 3)
                    if reader.page.anchorAt(QPoint(x, y)) == "#n1")
        QTest.mouseClick(reader.page.viewport(), Qt.MouseButton.LeftButton, pos=spot)
        above = reader.note.y() - reader.page.viewport().mapToGlobal(spot).y()
        self.assertTrue(0 < above < 40, above)  # right under the number
        with mock.patch.object(reader, "go") as go:
            reader.note.findChild(QPushButton).click()
        go.assert_called_once_with(0, "n1")
        reader.close()

    def test_sources_equations_and_pictures_in_a_bubble(self):
        formula = "<math display='block'><mfrac><mi>a</mi><mi>b</mi></mfrac></math>"
        body = ('<p><a href="#t1">Tab. 1</a> Seznam tabulek</p>'
                '<p>Viz [<a href="#c2">2</a>], [<a href="#c13">13</a>], [<a href="#c14">14</a>], [<a href="#c15">15</a>], (<a href="#d">Dvořák 2019</a>), Malá '
                '(<a href="#m">2005</a>), <a epub:type="biblioref" href="#k">Knuth</a>, [<a href="#e">Ein05</a>], <a href="#eq">(2.1)</a>, <a href="#f">obr. 1</a>.</p>'
                '<p>Rejstřík: <a href="#p1">1</a>, <a href="#p1">2005</a>, <a href="#li3">3</a>, <a href="#h">kap. 2</a>, <a href="#p7">s. 7</a>, Malá <a href="#d2">2005</a></p>'
                f'<h2 id="h">2 Kapitola</h2><p>Strana<a id="p1"></a> 1 v textu, Malá 2005.</p><p id="p7">Strana 7</p><p id="d2">V roce 2005 sníh.</p>'
                f'<table><tr><td id="eq">{formula}</td><td>(2.1)</td></tr></table><figure><a id="f"></a><img src="img/cover.png"/><figcaption>Obr. 1</figcaption></figure>'
                '<table id="t1"><caption>Tab. 1</caption><tr><td>a</td></tr></table><ul><li>x</li><li>x</li><li id="li3">Tři</li></ul>'
                '<ol><li>První</li><li id="c2"><p>Druhá</p></li></ol><div><span>13.</span><div id="c13">Třináctá</div></div><dl><dt id="c14">[14]</dt><dd>Čtrnáctá</dd></dl>'
                '<table><tr><td>[15]</td><td id="c15">Patnáctá</td></tr></table><p id="d">DVOŘÁK, P. Geologie. 2019.</p><p id="m">Malá A. (2005) Chemie</p>'
                '<p id="k">Knuth D.</p><div class="csl-entry" id="e">Einstein</div>')
        make_epub(self.lib / "a.epub", body=body)
        book = catalog.open_book(self.lib / "a.epub", "epub")

        def note(url):
            found = catalog.note(book, 0, url)
            return found and " ".join(re.sub(r"<(?!img)[^<>]*>", " ", found[2]).split())
        for url, expected in (("#c2", "2. Druhá"), ("#c13", "13. Třináctá"), ("#c14", "[14] Čtrnáctá"), ("#c15", "[15] Patnáctá"), ("#d", "DVOŘÁK, P. Geologie. 2019."),
                              ("#m", "Malá A. (2005) Chemie"), ("#k", "Knuth D."), ("#e", "Einstein"), ("#eq", '<img src="inline-math:0" alt="ab"/> (2.1)'),
                              ("#f", '<img src="img/cover.png"/> Obr. 1'), ("#t1", None), ("#p1", None), ("#li3", None), ("#h", None), ("#p7", None), ("#d2", None)):
            self.assertEqual(note(url), expected, url)
        reader = app.Reader(None, "a", book, self.cat)
        reader.show()
        reader.follow(QUrl("#eq"))
        text = reader.note.findChild(QTextBrowser)
        self.assertEqual(len(text.sketches), 1)
        self.assertFalse(text.grab().isNull())
        self.assertEqual(text.document().toPlainText().strip("\n"), "\t\ufffc\t(2.1)")
        reader.note.close()
        reader.follow(QUrl("#f"))
        text = reader.note.findChild(QTextBrowser)
        name = text.document().find("Obr. 1").block()
        self.assertTrue(name.blockFormat().alignment() & name.previous().blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter)
        reader.note.close()
        reader.close()

    def test_smaller_picture_is_smooth(self):
        """Lines one pixel wide, like those of a formula, turn grey; Qt would leave some out and keep others black."""
        stripes, buffer = QImage(900, 300, QImage.Format.Format_RGB32), QBuffer()
        stripes.fill(QColor("white"))
        for x in range(0, 900, 3):
            for y in range(300):
                stripes.setPixelColor(x, y, QColor("black"))
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        stripes.save(buffer, "PNG")
        make_epub(self.lib / "a.epub", body='<p><img src="s.png" width="300"/></p>', extra=[("O/s.png", bytes(buffer.data()))])
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        qt.processEvents()
        page = reader.page
        shot = page.viewport().grab().toImage()
        middle, y = shot.width() // 2, int((page.document().documentMargin() + 40) * shot.devicePixelRatio())
        shades = [shot.pixelColor(x, y).lightness() for x in range(middle - 50, middle + 50)]
        self.assertTrue(all(140 < shade < 200 for shade in shades), shades)
        reader.close()

    def picture(self, paint, size=(400, 120), paper=None, form="PNG"):
        image, buffer = QImage(*size, QImage.Format.Format_ARGB32), QBuffer()
        image.fill(QColor(paper) if paper else Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setFont(QFont("Literata", 40))
        paint(painter)
        painter.end()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, form)
        return bytes(buffer.data())

    def test_formula_in_pixels_has_the_colour_of_the_text(self):
        """Black on white or on nothing. Photos and charts with colours stay as they are, only never black on black."""
        def formula(painter):
            painter.drawText(20, 80, "x = a + b")
            painter.fillRect(20, 95, 300, 3, QColor("black"))

        def photo(painter):
            shades = QLinearGradient(0, 0, 400, 0)
            shades.setColorAt(0, QColor("white"))
            shades.setColorAt(1, QColor("black"))
            painter.fillRect(0, 0, 400, 120, shades)

        def chart(painter):
            painter.fillRect(20, 20, 40, 100, QColor("#2a78c8"))
            painter.fillRect(10, 110, 300, 3, QColor("black"))

        def shape(painter):  # a filled one would be a negative
            painter.fillRect(150, 30, 60, 60, QColor("black"))
        look = {"page": "#1c1c1c", "text": "#e0e0e0"}
        for paper, form in ((None, "PNG"), ("white", "PNG"), ("white", "JPG")):
            shown = reader_module.on_page(catalog.read_picture(self.picture(formula, paper=paper, form=form)), look)
            self.assertEqual(shown.pixelColor(2, 2).alpha(), 0, (paper, form))
            self.assertGreater(shown.pixelColor(100, 96).alpha(), 240, (paper, form))
            self.assertAlmostEqual(shown.pixelColor(100, 96).red(), 0xe0, delta=2)
        for paint in (photo, chart, shape):
            image = catalog.read_picture(self.picture(paint, paper="white"))
            shown = reader_module.on_page(image, look)
            self.assertEqual(shown.convertToFormat(QImage.Format.Format_ARGB32), image.convertToFormat(QImage.Format.Format_ARGB32), paint.__name__)
        bare = catalog.read_picture(self.picture(chart))
        self.assertEqual(reader_module.on_page(bare, look).pixelColor(2, 2).name(), "#ffffff")
        self.assertIs(reader_module.on_page(bare, {"page": "#ffffff", "text": "#000000"}), bare)
        light = catalog.read_picture(self.picture(lambda painter: painter.fillRect(20, 20, 40, 60, QColor("#ffcc00"))))
        self.assertIs(reader_module.on_page(light, look), light)
        for size in ((1, 1), (1, 300), (300, 1)):
            for paper in ("white", "black", None):
                reader_module.on_page(catalog.read_picture(self.picture(lambda painter: None, size, paper)), look)

    def test_only_shown_pictures_are_decoded(self):
        """A chapter with hundreds of formulas would open slowly. Copied text takes the real pictures along."""
        formula = self.picture(lambda painter: painter.drawText(20, 80, "x = a"), paper="white")
        make_epub(self.lib / "a.epub", body="".join(f'<p>Text</p><p><img src="f{i}.png"/></p>' for i in range(60)),
                  extra=[(f"O/f{i}.png", formula) for i in range(60)])
        with mock.patch.object(catalog, "read_picture", side_effect=catalog.read_picture) as decoded:
            reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
            reader.show()
            qt.processEvents()
            shot = reader.page.viewport().grab()
            self.assertGreater(decoded.call_count, 0)
            self.assertLess(decoded.call_count, 20)
            before = decoded.call_count
            self.assertEqual(reader.page.viewport().grab().toImage(), shot.toImage())
            self.assertEqual(decoded.call_count, before)
        reader.page.selectAll()
        data = reader.page.createMimeDataFromSelection().data("application/vnd.oasis.opendocument.text")
        with zipfile.ZipFile(io.BytesIO(bytes(data))) as copied:
            pictures = [copied.read(name) for name in copied.namelist() if name.startswith("Pictures/")]
        self.assertTrue(pictures)
        self.assertGreater(QImage.fromData(pictures[0]).depth(), 1)
        reader.close()

    def test_formula_in_pixels_stands_in_its_line(self):
        """The height and the depth come from the style of the picture, a class, an element around it, or the old align."""
        size = reader_module.Reader.SIZE
        cases = (('<img src="f.png" style="height: 2em; vertical-align: -0.5em"/>', 2 * size, 0.5 * size),
                 ('<img class="f" src="f.png"/>', 30, 8), ('<span class="m"><img src="f.png"/></span>', 24, 6),
                 ('<img src="f.png" align="middle" width="100" height="30"/>', 30, 15))
        css = ".f { height: 30px; vertical-align: -8px } span.m img { height: 24px; vertical-align: -6px } .big { height: 700px }"
        files = [("O/f.png", self.picture(lambda painter: painter.drawText(20, 80, "x = a"))), ("O/s.css", css.encode())]
        for normalize in (True, False):
            self.cat.set("reader_normalize", normalize)
            for tag, height, drop in cases:
                make_epub(self.lib / "a.epub", body=f'<link rel="stylesheet" href="s.css"/><p>x {tag} x</p>', extra=files)
                reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
                self.assertEqual(len(reader.page.sketches), 1, tag)
                sketch = next(iter(reader.page.sketches.values()))
                self.assertAlmostEqual(sketch.height, height, 3, tag)
                self.assertAlmostEqual(sketch.drop, drop, 3, tag)
                self.assertAlmostEqual(sketch.width, height * 400 / 120 if "width" not in tag else 100, 3, tag)
                reader.done(0)  # close() does nothing in a window never shown and the book would stay open
            for tag in ('<img src="f.png"/>', '<img class="big" src="f.png"/>', '<img src="f.png" style="width: 50%; vertical-align: middle"/>',
                        '<img src="gone.png" style="height: 2em"/>'):  # Qt places these
                make_epub(self.lib / "a.epub", body=f'<link rel="stylesheet" href="s.css"/><p>x {tag} x</p>', extra=files)
                reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
                self.assertFalse(reader.page.sketches, tag)
                reader.done(0)  # close() does nothing in a window never shown and the book would stay open

    def test_long_lines_of_code_wrap(self):
        """They go on under their beginning, behind the number of the line, and never stick out of the page."""
        words = "slovo(a, b) + " * 12
        lines = ["kratky", words, "    " + words, "\t" + words, " 7   " + words, "x" * 300, " " * 200 + words]
        code = f"<pre>{chr(10).join(lines)}</pre>"
        make_epub(self.lib / "a.epub", body=f'<p>Text</p>{code}<div style="border: 1px solid">{code}</div><p>Text</p>')
        for normalize, align in ((True, None), (False, "justify")):
            self.cat.set("reader_normalize", normalize)
            self.cat.set("reader_align", align)
            reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
            reader.show()
            qt.processEvents()
            document, starts = reader.page.document(), []
            self.assertEqual(document.toPlainText().count("\n".join(lines)), 2)
            self.assertEqual(reader.page.horizontalScrollBar().maximum(), 0)
            block = document.findBlockByNumber(1)
            for text in lines:
                self.assertEqual(block.text(), text)
                layout = block.layout()
                letters = QFontMetricsF(block.begin().fragment().charFormat().font())
                letter = letters.horizontalAdvance(" ")
                edge = block.blockFormat().leftMargin() + block.blockFormat().textIndent()
                self.assertAlmostEqual(edge, 0, delta=1)
                self.assertEqual(layout.lineCount() > 1, text != "kratky")
                self.assertFalse(block.blockFormat().alignment() & Qt.AlignmentFlag.AlignJustify)
                first = layout.lineAt(0)
                begin = first.cursorToX(len(text) - len(text.lstrip(" \t7")))[0]
                begin -= text.count("7") * (letters.horizontalAdvance("7") - letter)  # offscreen Windows has no font with equal letters
                if layout.lineCount() > 1:
                    starts.append(round((layout.lineAt(1).cursorToX(layout.lineAt(1).textStart())[0] - begin) / letter))
                block = block.next()
            self.assertEqual(starts[:5], [2] * 5)
            reader.close()

    def test_name_of_a_table_stays_on_its_page(self):
        self.cat.set("reader_paged", True)
        table = '<table><caption>Tab. 1</caption><tr><th>Hlava</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>'
        for lines in range(12, 24):
            make_epub(self.lib / "a.epub", body="<p>Text</p>" * lines + table)
            reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
            reader.show()
            qt.processEvents()
            page, document = reader.page, reader.page.document()
            name, head = (document.find(text).block() for text in ("Tab. 1", "Hlava"))
            self.assertEqual(bisect.bisect_right(page.marks, name.position()), bisect.bisect_right(page.marks, head.position()), lines)
            reader.close()

    def test_number_of_an_equation_ends_its_line(self):
        f = "<math display='block'><mfrac><mi>a</mi><mi>b</mi></mfrac></math>"
        long = "<math display='block'>" + "<mi>x</mi><mo>+</mo>" * 60 + "</math>"
        body = (f'<div>{f}<span>(1)</span></div><div><span>(2)</span>{f}</div><p id="p">Text {f} (3.1a)</p><table id="t"><tr><td></td><td>{f}</td><td id="c">(4)</td></tr></table>'
                f'<p>{f} (5) dál</p><p>{long} (6)</p><table><tr><td>{f}</td><td>dva</td></tr></table>')
        for normalize, paged, rest in ((True, False, ""), (False, False, "<p>Text</p>" * 100), (True, True, "")):
            self.cat.set("reader_normalize", normalize)
            self.cat.set("reader_paged", paged)
            make_epub(self.lib / "a.epub", body=body + rest)
            reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
            reader.show()
            qt.processEvents()
            for width in (900, 600, 1100):
                reader.resize(width, 800)
                qt.processEvents()
                document, edge = reader.page.document(), reader.page.viewport().width() - reader.page.document().documentMargin()
                for number in ("(1)", "(2)", "(3.1a)", "(4)"):
                    found = document.find(number)
                    self.assertEqual(found.block().text(), f"\t\ufffc\t{number}")
                    self.assertEqual(found.block().layout().lineCount(), 1, (number, width))
                    self.assertAlmostEqual(reader.page.cursorRect(found).left(), edge, delta=3)
                    found.setPosition(found.block().position() + 1)
                    left = reader.page.cursorRect(found).left()
                    found.setPosition(found.block().position() + 2)
                    self.assertAlmostEqual((left + reader.page.cursorRect(found).left()) / 2, reader.page.viewport().width() / 2, delta=3)
            self.assertIn("\n(5) dál", document.toPlainText())
            self.assertTrue(document.find("(6)").blockFormat().alignment() & Qt.AlignmentFlag.AlignRight)  # no room beside it
            self.assertTrue(document.find("dva").currentTable())
            reader.close()

    def test_number_of_a_source_stands_beside_it(self):
        for text, expected in (
                ('<div class="x"><span>13.</span><div id="a" class="c">Text <i>k</i></div></div>', '<div class="x"><span>13.</span> <span id="a">Text <i>k</i></span></div>'),
                ('<div id="r"><div class="l">[1] </div><div>T</div>\n</div>', '<div id="r"><span>[1]</span> <span>T</span>\n</div>'),
                ('<ol><li class="c"><div>7.</div><div id="b">T</div></li></ol>', '<ol><li value="7" class="c"><span></span><span id="b">T</span></li></ol>')):
            self.assertEqual(catalog.join_numbers(text), expected)
        for text in ("<div><p>1</p><p>T</p></div>", "<div><p>1.</p><p>T</p><p>U</p></div>", "<div><span>1.</span><div><p>T</p><p>U</p></div></div>"):
            self.assertEqual(catalog.join_numbers(text), text)

    def test_way_back(self):
        make_epub(self.lib / "a.epub", body='<p>Začátek</p>' + "<p>Text s hledaným slovem.</p>" * 200 + '<p id="x">Cíl</p>' + "<p>Konec.</p>" * 100)
        for paged in (False, True):
            self.cat.set("reader_paged", paged)
            reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
            reader.show()
            reader.activateWindow()
            qt.processEvents()
            self.assertTrue(reader.undo.isHidden())
            reader.page.scroll_to(1000)
            start = reader.page.top()
            reader.follow(QUrl("#x"))
            middle = reader.page.top()
            self.assertGreater(middle, start)
            reader.sought.setText("hledaným")
            reader.seek()
            for _ in range(3):
                reader.next_hit(1)
            self.assertEqual(len(reader.trail), 2)  # one for the whole search
            QTest.keyClick(reader.page, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
            self.assertEqual(reader.page.top(), middle)
            self.assertFalse(reader.undo.isHidden())
            reader.undo.click()
            self.assertEqual(reader.page.top(), start)
            self.assertTrue(reader.undo.isHidden())
            reader.go_back()  # nowhere to go
            self.assertEqual(reader.page.top(), start)
            reader.close()

    def test_normalize_keeps_raised_numbers(self):
        text = catalog.styled('<h2>N</h2><p class="n">a<span class="n">1</span></p>', catalog.css_rules(".n { vertical-align: super; color: red }"), 20,
                              catalog.NORMAL)
        self.assertIn('<h2>N</h2>', text)
        self.assertIn('<span style="vertical-align: super" class="n">1</span>', text)

    def test_mobi_keeps_indents_and_spaces(self):
        make_mobi(self.lib / "a.mobi", text=b'''<html><body><p width="1em" align="justify">Jedna</p><p height="2em" width="11">Dva
            <sup><small><font size="1">1</font></small></sup></p><p width="1em" align="center">Tri</p><div height="1em"></div><p width="1em">Ctyri</p>
            <blockquote height="10%"><p width="0pt">Pet</p></blockquote></body></html>''')
        book = catalog.open_book(self.lib / "a.mobi", "mobi")
        for normalize in (False, True):
            self.cat.set("reader_normalize", normalize)
            reader = app.Reader(None, "a", book, self.cat)
            reader.show()
            size, look, block = reader.page.size_, {}, reader.page.document().begin()
            while block.isValid():
                shape = block.blockFormat()
                look[block.text()[:3].strip()] = round(shape.textIndent()), round(shape.topMargin()), shape.alignment() & Qt.AlignmentFlag.AlignJustify
                block = block.next()
            if normalize:
                self.assertEqual({k: v[0] for k, v in look.items() if k}, dict.fromkeys(["Jed", "Dva", "Tri", "Cty", "Pet"], 0))
                self.assertFalse(look["Jed"][2])
            else:
                self.assertEqual([look[k][0] for k in ("Jed", "Dva", "Tri", "Cty", "Pet")], [size, round(11 / 16 * size), 0, size, 0])
                self.assertEqual([look[k][1] for k in ("Dva", "Tri", "Cty")], [2 * size, 0, size])  # an empty block makes space
                self.assertTrue(look["Jed"][2])
        self.assertIn(">1</sup>", book.html(0).replace("<sup>1", ">1"))
        reader.close()

    def test_notes_in_mobi(self):
        """The anchors stand before the paragraph, behind the text of the note or behind its item in a list."""
        class Book:
            text = ('<p>Věta<a name="fp1"></a><a href="#fp2">1</a> a<a href="#fp3">2</a> a<sup><small><a href="#fp4">3</a></small></sup></p>'
                    '<a name="fp2"></a><p width="1em"><a href="#fp1"><font size="2">1</font></a> Před</p><p>2. Za<a name="fp3"></a></p>'
                    '<ol><li value="3">Seznam</li><a name="fp4"></a><li value="4">Další</li></ol>')
            def html(self, chapter): return self.text
            def link(self, chapter, url): return 0, url[1:]
        self.assertEqual([(catalog.note(Book(), 0, f"#fp{n}") or [None])[-1] for n in (1, 2, 3, 4)],
                         [None, "<p>1 Před</p>", "<p>2. Za</p>", "Seznam"])

    def test_search_in_the_book(self):
        parts = ['<h1>Úvod</h1><p>Karel Čapek psal</p><p>&#x1F600; o robotech.</p>', "<p>nic</p>",
                 "<table><tr><td>ro</td><td>bot</td></tr></table>" + "<p>Dlouhý odstavec o něčem jiném.</p>" * 900
                 + "<p>První ro&shy;bot, druhý <b>Ro</b>bot’s konec.</p>"]
        make_epub(self.lib / "a.epub")
        book = catalog.open_book(self.lib / "a.epub", "epub")
        book.chapters *= 3
        book.html = lambda index, normalize=True: parts[index]
        book.contents = lambda: [("Začátek", 0, "", 0), ("Stroje", 2, "", 0)]
        reader = app.Reader(None, "a", book, self.cat)
        reader.show()
        reader.activateWindow()
        qt.processEvents()
        QTest.keyClick(reader.page, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(reader.search.isVisible())

        def current():
            marks = reader.page.extraSelections()
            found = [m.cursor for m in marks if m.format.foreground().color().name() == reader.look["page"]]
            self.assertTrue(0 <= reader.page.cursorRect(found[0]).top() < reader.page.height())
            return reader.page.chapter, found[0].selectedText()
        reader.sought.setText("ROBOT")
        QTest.keyClick(reader.sought, Qt.Key.Key_Return)  # without waiting for the list
        self.assertEqual(current(), (0, "robot"))
        while reader.seeker.isActive():
            reader.seek_on()
        self.assertEqual(len(reader.hits), 3)  # not the two cells of the table
        self.assertIn("Stroje", reader.found.toPlainText())
        for key, shown, count in ((Qt.Key.Key_F3, (2, "ro\xadbot"), "2 z 3"), (Qt.Key.Key_F3, (2, "Robot"), "3 z 3"), (Qt.Key.Key_F3, (0, "robot"), "1 z 3")):
            QTest.keyClick(reader.page, key)
            self.assertEqual((current(), reader.count.text()), (shown, count))
        reader.found.anchorClicked.emit(QUrl("2-1"))
        self.assertEqual(current(), (2, "Robot"))
        reader.zoom(1)  # the text is laid out again
        self.assertEqual(current(), (2, "Robot"))
        for wanted, count in (("capek  psal", 1), ("robot's", 1), ("neni", 0), (".*", 0), ("o", 0), ("odstavec", 500)):
            reader.sought.setText(wanted)
            reader.seek()
            while reader.seeker.isActive():
                reader.seek_on()
            self.assertEqual(len(reader.hits), count, wanted)
        QTest.keyClick(reader.sought, Qt.Key.Key_Escape)
        self.assertEqual((reader.search.isVisible(), reader.isVisible(), reader.page.extraSelections()), (False, True, []))
        reader.close()

    def test_wheel_turns_pages(self):
        make_epub(self.lib / "a.epub", body="<p>Odstavec textu.</p>" * 600)
        self.cat.set("reader_paged", True)
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        qt.processEvents()

        def wheel(*steps):
            for step in steps:
                qt.sendEvent(reader.page.viewport(), QWheelEvent(
                    QPointF(9, 9), QPointF(9, 9), QPoint(), QPoint(0, step), Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
            return reader.page.index
        with mock.patch.object(time, "monotonic", return_value=100.0) as now:
            self.assertEqual(wheel(-120, -120, -120), 3)  # a mouse: one page a notch
            self.assertEqual(wheel(120), 2)
            now.return_value = 101.0
            self.assertEqual(wheel(*[-25] * 40), 3)  # a swipe over a touchpad
            now.return_value = 102.0
            self.assertEqual(wheel(*[25] * 40), 2)
        reader.close()

    def test_search_starts_where_the_user_reads(self):
        make_epub(self.lib / "a.epub", body="".join(f"<p>slovo {i} textu</p>" for i in range(900)))
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        qt.processEvents()
        for paged in (False, True):
            reader.change_text(reader_paged=paged)
            for paragraph, count in ((700, 500), (3, 500)):
                reader.page.scroll_to(reader.page.document().findBlockByNumber(paragraph).position())
                first = reader.page.document().findBlock(reader.page.top()).blockNumber()
                reader.start_search()
                reader.sought.setText("slovo")
                reader.next_hit(1)
                self.assertLessEqual(abs(reader.hits[reader.hit][1] - first), 1, (paged, paragraph))
                while reader.seeker.isActive():
                    reader.seek_on()
                self.assertEqual(len(reader.hits), count)
                self.assertEqual(reader.hits, sorted(reader.hits))
                self.assertLessEqual(abs(reader.hits[reader.hit][1] - first), 1, (paged, paragraph))  # more came before it
                reader.sought.clear()
                reader.seek()
        reader.close()

    def test_click_on_a_found_place_while_the_search_goes_on(self):
        make_epub(self.lib / "a.epub")
        book = catalog.open_book(self.lib / "a.epub", "epub")
        book.chapters *= 40
        book.html = lambda index, normalize=True: f"<p>slovo {index}</p>" * 3
        reader = app.Reader(None, "a", book, self.cat)
        self.addCleanup(lambda: reader.done(0))
        reader.sought.setText("slovo")
        reader.seek()
        reader.start = 38, 0  # the end of the book first, then its beginning
        with mock.patch.object(time, "monotonic", return_value=reader.shown), mock.patch.object(
                reader, "list_hits", wraps=reader.list_hits) as drawn:
            reader.seek_on()
            reader.list_hits()
            link = re.search(r'href="([^"]+)"', reader.found.toHtml())[1]
            drawn.reset_mock()
            reader.seek_on()
            reader.seek_on()  # goes in front of what is shown
            drawn.assert_not_called()  # drawing after every section would make the search slow
        reader.found.anchorClicked.emit(QUrl(link))
        self.assertEqual((reader.hits[0][0], reader.hits[reader.hit][:2], reader.page.chapter), (0, (38, 0), 38))

    def test_slider_waits_for_the_mouse(self):
        make_epub(self.lib / "a.epub")
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        slider, values, shown = reader.sliders["reader_size"]
        slider.setSliderDown(True)
        slider.setValue(9)
        self.assertEqual((shown.text(), self.cat.get("reader_size")), (str(values[9]), None))
        slider.setSliderDown(False)
        self.assertEqual((reader.page.size_, self.cat.get("reader_size")), (values[9], values[9]))
        reader.close()

    def test_pages(self):
        words = "Loď se pomalu blížila k ostrovu a nad mořem visela mlha. " * 6
        parts = ["<h1>Úvod</h1>" + "".join(f"<h3>Nadpis {i}</h3><p>{words}</p><p>{words}</p>" for i in range(12)) + '<p id="end">Konec</p>',
                 '<p><img src="img/cover.png" width="560" height="9"/></p><p>Text</p><p><img src="none.png" width="1"/></p><p>Za</p>',
                 "<table><tr><td>" + "<p>Řádek</p>" * 90 + "</td><td>Vedle</td></tr></table><p>Pod</p>"]
        make_epub(self.lib / "a.epub")
        book = catalog.open_book(self.lib / "a.epub", "epub")
        book.chapters *= 3
        book.html = lambda index, normalize=True: parts[index]
        self.cat.set("reader_paged", True)
        reader = app.Reader(None, "a", book, self.cat)
        page, bar = reader.page, reader.page.verticalScrollBar()
        reader.resize(700, 600)
        reader.show()
        reader.activateWindow()
        page.setFocus()
        qt.processEvents()

        def lines():
            """(block, top, bottom) of all lines in the document."""
            layout, block = page.document().documentLayout(), page.document().begin()
            while block.isValid():
                for i in range(block.layout().lineCount()):
                    line = block.layout().lineAt(i)
                    top = layout.blockBoundingRect(block).top() - block.layout().boundingRect().top() + line.y()
                    if block.text().strip() and line.height() >= 1:
                        yield block, top, top + line.height()
                block = block.next()
        for chapter in range(3):
            reader.go(chapter)
            for block, top, bottom in lines():
                self.assertTrue(any(start - 5 <= top and bottom <= end + 5 for start, end in page.pages), (chapter, block.text()[:20]))
            for index in range(len(page.pages)):  # a saved place opens the page where it was saved
                page.show_page(index)
                page.scroll_to(page.mark)
                self.assertEqual(page.index, index, (chapter, page.pages, page.mark, page.cursorRect(QTextCursor(page.document()))))
                end = page.pages[index][1]  # nothing of the next page looks out at the bottom
                if chapter != 2 or index == len(page.pages) - 1:  # but for the table longer than a page
                    self.assertFalse([block.text() for block, top, bottom in lines() if top < end - 5 and bottom > end + 5])
            self.assertTrue(all(0 < end - start <= page.viewport().height() + 1 for start, end in page.pages), page.pages)
            if chapter < 2:
                self.assertTrue(all(end <= start for (_, end), (start, _) in zip(page.pages, page.pages[1:])), page.pages)
        self.assertLess(page.document().size().height(), 5000)  # the missing picture is not endless
        reader.go(0)
        last = [max((bottom, block.text()) for block, top, bottom in lines() if bottom <= end + 5)[1] for _, end in page.pages]
        self.assertFalse([text for text in last if text.startswith("Nadpis")])
        count = len(page.pages)
        self.assertGreater(count, 4)
        self.assertEqual(reader.position.text(), f"Část 1 z 3 · stránka 1 z {count}")
        for key, index in ((Qt.Key.Key_Right, 1), (Qt.Key.Key_Space, 2), (Qt.Key.Key_PageDown, 3), (Qt.Key.Key_Left, 2), (Qt.Key.Key_Up, 1),
                           (Qt.Key.Key_Home, 0), (Qt.Key.Key_Left, 0), (Qt.Key.Key_End, count - 1)):
            QTest.keyClick(page, key)
            self.assertEqual((page.index, bar.value()), (index, page.pages[index][0]))
        QTest.keyClick(page, Qt.Key.Key_Right)  # over the end of the section and back
        self.assertEqual((page.chapter, page.index), (1, 0))
        QTest.keyClick(page, Qt.Key.Key_Left)
        self.assertEqual((page.chapter, page.index), (0, count - 1))
        reader.go(0, "end")
        self.assertEqual(page.index, count - 1)
        page.show_page(3)
        mark = page.mark
        reader.resize(900, 500)
        page.later.timeout.emit()
        reader.zoom(2)
        page.scroll_to(mark)
        shown, (top, bottom) = QTextCursor(page.document()), page.pages[page.index]
        shown.setPosition(mark)
        self.assertTrue(0 <= page.cursorRect(shown).center().y() <= bottom - top)
        reader.ways[False].click()
        self.assertEqual((page.pages, page.paged, reader.position.text()), (None, False, "Část 1 z 3"))
        self.assertLess(abs(page.cursorForPosition(QPoint(0, 0)).position() - mark), 200)
        reader.close()

    def test_pictures_beside_the_text(self):
        css = ("img, .a { width: 100% } .a, .wide, .own { float: right } .a { width: 45% } .wide { width: 80% } .own { width: 30% } "
               ".h { display: none }")
        def look(body):
            text = catalog.styled(body, catalog.css_rules(css), 20, width=600)
            self.assertEqual(text.count("<table"), text.count("</table>"))
            return text
        text = look('<div class="a"><img src="x"/><p>Popisek</p></div><p>Text</p>')
        self.assertIn('width="220" style="float: right', text)  # 270 would leave too little for the text
        self.assertIn("max-width: 219px", text)  # odd: as wide as the block
        self.assertLess(text.index("</table>"), text.index("Text"))
        self.assertNotIn("<table", look('<div class="wide"><img src="x"/></div><p>Text</p>'))
        text = look('<p>Dlouhý <b>text <img class="own" src="x"/>dál</b></p>')
        self.assertTrue(text.startswith("<table"), text)
        self.assertIn('width="180"', text)
        self.assertRegex(text, r"</table><p[^>]*>Dlouhý <b>text dál</b></p>")
        self.assertNotIn("src", look('<div class="h"><p><img class="own" src="x"/></p></div>'))
        self.assertNotRegex(look('<p><img style="float: left" src="x"/>Text</p>'), r"[ ;\"]float")

    def test_click_elsewhere_closes_the_settings(self):
        make_epub(self.lib / "a.epub")
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        for elsewhere in (reader.page.viewport(), reader.position, reader.show_contents):
            reader.show_panel.click()
            QTest.mouseClick(reader.sides["justify"], Qt.MouseButton.LeftButton)
            QTest.mouseClick(reader.panel.widget(), Qt.MouseButton.LeftButton, pos=QPoint(3, 3))
            self.assertTrue(reader.panel.isVisible())
            QTest.mouseClick(elsewhere, Qt.MouseButton.LeftButton)
            self.assertFalse(reader.panel.isVisible())
            self.assertEqual(self.cat.get("reader_align"), "justify")
        QTest.mouseClick(reader.show_panel, Qt.MouseButton.LeftButton)
        self.assertTrue(reader.panel.isVisible())
        QTest.mouseClick(reader.show_panel, Qt.MouseButton.LeftButton)
        self.assertFalse(reader.panel.isVisible())
        reader.close()

    def test_figure_is_not_glued_to_the_text_before_it(self):
        make_epub(self.lib / "a.epub", body='<section><p>První.</p></section><section><figure class="p"><img src="p.png"/> <figcaption>Popisek</figcaption></figure>'
                  '<p>Druhý.</p></section>', extra=[("O/p.png", picture(width=90, height=120))])
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        reader.show()
        self.assertEqual([line.strip() for line in reader.page.toPlainText().split("\n")], ["První.", "\ufffc", "Popisek", "Druhý."])
        reader.close()

    def test_pictures_never_stick_out_of_the_column(self):
        image, buffer = QImage(2000, 1000, QImage.Format.Format_RGB32), QBuffer()
        image.fill(QColor("#ff0000"))
        image.save(buffer, "PNG")
        for number, size in enumerate(("", 'width="2000" height="1000"')):
            make_epub(self.lib / f"{number}.epub", body=f'<img src="big.png" {size}/>', extra=[("O/big.png", bytes(buffer.data()))])
            reader = app.Reader(None, "a", catalog.open_book(self.lib / f"{number}.epub", "epub"), self.cat)
            reader.show()
            for steps in (0, 2, -4):
                reader.zoom(steps)
                qt.processEvents()
                self.assertEqual(reader.page.horizontalScrollBar().maximum(), 0)
            page = reader.page.viewport().grab().toImage()
            red = lambda x, y: page.pixelColor(x, y).getRgb()[:3] == (255, 0, 0)
            x, y = page.width() // 2, 100
            wide = sum(red(i, y) for i in range(page.width()))
            left = next(i for i in range(page.width()) if red(i, y))
            self.assertAlmostEqual(left + wide / 2, page.width() / 2, delta=2)
            high = sum(red(x, i) for i in range(page.height()))
            self.assertAlmostEqual(wide / high, 2, delta=0.05)
            reader.close()

    def test_all_formats_fit_without_scrolling(self):
        make_epub(self.lib / "a.epub")
        make_pdf(self.lib / "b.pdf")
        window = self.window()
        window.resize(900, 600)
        qt.processEvents()
        self.assertEqual(window.formats.count(), 3)
        self.assertEqual(window.formats.verticalScrollBar().maximum(), 0)

    def test_reader_text_size_is_remembered(self):
        make_epub(self.lib / "a.epub")
        def show():
            reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
            self.addCleanup(reader.done, 0)
            reader.show()
            return reader
        reader = show()
        height = reader.page.document().defaultFont().pixelSize()
        reader.zoom(3)
        self.assertEqual((height, reader.page.document().defaultFont().pixelSize()), (18, 24))
        reader.done(0)
        reader = show()
        self.assertEqual(reader.page.document().defaultFont().pixelSize(), 24)
        reader.zoom(99)
        self.assertEqual((reader.page.size_, reader.larger.isEnabled()), (40, False))
        reader.done(0)

    def read_long_book(self):
        text = "".join(f"<p>Odstavec {i} " + "slovo " * 40 + "</p>" for i in range(80))
        make_epub(self.lib / "a.epub", body=text)
        window = self.window()
        book = window.books[0]

        def show():
            window.open_file(book, book["files"][0], window)
            reader = next(iter(window.readers))
            self.wait(lambda: reader.place is None)
            return reader
        return window, book, show

    def test_reading_continues_where_it_stopped(self):
        window, book, show = self.read_long_book()
        self.assertEqual(dialogs.Detail(window, book).findChild(QToolButton, "primary").text(), "Číst EPUB")
        reader = show()
        reader.page.verticalScrollBar().setValue(3000)
        reader.close()
        (chapter, place), = self.cat.places(book["id"]).values()
        self.assertEqual(chapter, 0)
        self.assertGreater(place, 1000)
        self.cat.set("reader_size", 26)  # the place must not depend on the text size
        reader = show()
        self.assertLess(abs(reader.page.cursorForPosition(QPoint(0, 0)).position() - place), 150)
        reader.close()
        self.assertEqual(self.cat.books()[0]["status"], "reading")
        self.assertEqual(dialogs.Detail(window, book).findChild(QToolButton, "primary").text(), "Pokračovat v EPUB")

    def test_place_is_saved_while_reading(self):
        make_epub(self.lib / "a.epub", body="<p>slovo slovo</p>" * 500)
        self.scan()
        book = self.only()
        number = book["files"][0]["id"]
        self.cat.set_place(number, 0, 3000, 0.4)
        reader = app.Reader(None, "a", catalog.open_book(self.lib / "a.epub", "epub"), self.cat, number, (0, 3000), book)
        self.assertEqual(self.cat.places(book["id"]), {number: (0, 3000)})  # opening must not lose it
        reader.saver.setInterval(10)
        reader.show()
        self.wait(lambda: not reader.place)
        bar = reader.page.verticalScrollBar()
        bar.setValue(bar.value() + 2000)
        self.wait(lambda: self.cat.places(book["id"])[number][1] > 3500)
        reader.close()

    def test_scan_asked_for_during_another_one_is_not_lost(self):
        make_epub(self.lib / "a.epub")
        self.scan()
        number = self.only()["files"][0]["id"]
        with mock.patch.object(app, "SETTLE_MS", 10), mock.patch.object(app, "Scan", wraps=app.Scan) as scans:
            window = self.window()
            self.wait(lambda: len(scans.call_args_list) == 1 and not window.thread_)
            window.scan()
            window.scan(force={number})
            self.wait(lambda: len(scans.call_args_list) == 3 and not window.thread_)
            self.assertEqual([call.args[1] for call in scans.call_args_list], [set(), set(), {number}])
            window.catalog.set("library", str(self.lib / "nic"))
            window.scan()
            window.scan()  # and the first one ends with an error
            self.wait(lambda: len(scans.call_args_list) == 5 and not window.thread_)
            window.close()

    def test_a_book_opens_in_one_window(self):
        make_epub(self.lib / "a.epub", body="<p>Text</p>" * 300)
        self.scan()
        window = self.window()
        book = window.books[0]
        file = book["files"][0]
        window.open_file(book, file, window)
        first = next(iter(window.readers))
        window.open_file(book, file, window)
        self.assertEqual(window.readers, {first})
        first.end = QWidget()  # the closing page: reading starts again
        window.open_file(book, file, window)
        self.assertEqual(len(window.readers), 1)
        self.assertNotIn(first, window.readers)
        window.close()

    def test_unsupported_book_asks_where_to_open(self):
        make_epub(self.lib / "a.epub", body="<p><math><cn>1</cn></math></p>")
        window = self.window()
        book = window.books[0]
        file, asked = book["files"][0], []

        def choose(name):
            def click():
                dialog = QApplication.activeModalWidget()
                sign, heading, *reasons = dialog.findChildren(QLabel)
                buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
                first = buttons["Otevřít v jiném programu"]
                asked.append((dialog.windowTitle(), heading.text(), [r.text() for r in reasons]))
                self.assertEqual((sign.x(), sign.y(), heading.y()), (widgets.EDGE,) * 3)
                self.assertEqual({heading.x(), first.x()}, {r.x() for r in reasons})  # one left edge
                self.assertEqual(first.y() - reasons[-1].geometry().bottom() - 1, 24)
                self.assertTrue(first.isDefault())
                buttons[name].click() if name else QTest.keyClick(dialog, Qt.Key.Key_Escape)
            QTimer.singleShot(0, click)

        def status():
            return self.cat.books()[0]["status"]

        with mock.patch("app.QDesktopServices.openUrl", return_value=True) as opened:
            choose(None)
            window.open_file(book, file, window)
            self.assertEqual((len(asked), opened.call_count, window.readers, status()), (1, 0, set(), "unread"))
            self.assertEqual(asked[0], ("Kniha", "Čtečka knihu neukáže správně", [dialogs.UNSUPPORTED["math"]]))
            choose("Zrušit")
            window.open_file(book, file, window)
            self.assertEqual((asked.pop(), opened.call_count, window.readers), (asked[0], 0, set()))
            choose("Otevřít v jiném programu")
            window.open_file(book, file, window)
            self.assertEqual((len(asked), opened.call_count, window.readers, status()), (2, 1, set(), "unread"))
            choose("Číst tady")
            window.open_file(book, file, window)
            self.assertEqual((len(asked), opened.call_count, len(window.readers), status()), (3, 1, 1, "reading"))
            next(iter(window.readers)).close()
            window.open_file(book, file, window)  # chosen already, so it asks no more
            self.assertEqual((len(asked), len(window.readers)), (3, 1))
            next(iter(window.readers)).close()
            choose(None)
            window.open_file(book, {**file, "size": file["size"] + 1}, window)  # another version of the file
            self.assertEqual((len(asked), window.readers), (4, set()))

    def test_ordinary_book_opens_without_a_question(self):
        make_epub(self.lib / "a.epub")
        window = self.window()
        with mock.patch("app.ask_where") as ask:
            with mock.patch.object(catalog.Epub, "unsupported", side_effect=ValueError):  # odd details do not close it
                window.open_file(window.books[0], window.books[0]["files"][0], window)
            next(iter(window.readers)).close()
            window.open_file(window.books[0], window.books[0]["files"][0], window)
        self.assertFalse(ask.called)
        self.assertEqual(len(window.readers), 1)

    def test_replaced_file_shows_in_the_open_reader(self):
        make_epub(self.lib / "a.epub", body="<p>starý text</p>" * 300)
        self.scan()
        with mock.patch.object(app, "SETTLE_MS", 10):
            window = self.window()
            window.open_file(window.model.rows[0], window.model.rows[0]["files"][0], window)
            old = next(iter(window.readers))
            self.wait(lambda: not old.place)
            old.page.verticalScrollBar().setValue(3000)
            (self.lib / "a.epub").write_bytes(b"PK half copied")
            window.scan()
            self.wait(lambda: not window.thread_ and window.books[0]["files"][0]["error"])
            self.assertEqual(window.readers, {old})  # a broken file does not take the text away
            make_epub(self.lib / "a.epub", body="<p>nový text</p>" * 300)
            window.scan()
            self.wait(lambda: window.readers and old not in window.readers)
            new, = window.readers
            self.assertIn("nový text", new.page.toPlainText())
            self.wait(lambda: not new.place)
            self.assertGreater(new.page.verticalScrollBar().value(), 2000)
            window.close()

    def test_closing_twice_is_harmless(self):
        make_epub(self.lib / "a.epub")
        self.scan()
        window = self.window()
        with mock.patch("sys.excepthook") as hook:
            window.close()
            window.close()
            window.scanned({}, None)  # a result that was on its way
        hook.assert_not_called()

    def test_closed_windows_are_freed(self):
        make_epub(self.lib / "a.epub")
        self.scan()
        window, before = self.window(), set(qt.allWidgets())
        for _ in range(3):
            QTimer.singleShot(0, lambda: qt.activeModalWidget().accept())
            window.show_detail(window.model.rows[0])
            window.open_file(window.model.rows[0], window.model.rows[0]["files"][0], window)
            next(iter(window.readers)).close()
        self.wait(lambda: not any(isinstance(w, (dialogs.Detail, app.Reader)) for w in set(qt.allWidgets()) - before))
        window.close()

    def test_unexpected_error_is_written_down(self):
        with mock.patch.object(app, "message") as shown, mock.patch("sys.excepthook"):
            app.report_errors(self.data)
            for _ in range(2):
                try:
                    raise KeyError("ouha")
                except KeyError as error:
                    app.sys.excepthook(type(error), error, error.__traceback__)
            self.wait(lambda: shown.called)
        self.assertEqual((self.data / "errors.log").read_text("utf-8").count("KeyError: 'ouha'"), 1)
        self.assertEqual(shown.call_count, 1)

    def test_progress_is_shown_for_books_being_read(self):
        window, book, show = self.read_long_book()
        reader = show()
        bar = reader.page.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        reader.close()
        shown = window.books[0]  # refreshed without any other action
        self.assertAlmostEqual(shown["progress"], 0.5, delta=0.1)
        self.assertRegex(app.status_text(shown), r"^Rozečteno [45]\d %$")
        window.grid.grab()
        window.as_list.setChecked(True)
        window.table.grab()
        reader = show()
        reader.page.verticalScrollBar().setValue(reader.page.verticalScrollBar().maximum())
        reader.close()
        self.assertEqual(app.status_text(window.books[0]), "Rozečteno 100 %")
        self.cat.update(book["id"], status="read")
        self.assertEqual(app.status_text(self.cat.books()[0]), "Přečteno")

    def test_progress_counts_the_size_of_chapters(self):
        reader = mock.Mock(sizes=[100, 300, 600])
        reader.page.chapter = 1
        reader.page.document().characterCount.return_value = 50
        self.assertAlmostEqual(app.Reader.progress(reader, 25), 0.25)

    def test_closing_the_window_keeps_the_place(self):
        window, book, show = self.read_long_book()
        show().page.verticalScrollBar().setValue(3000)
        window.close()
        self.assertTrue(self.cat.places(book["id"]))

    def delete(self, network, trash):
        make_epub(self.lib / "a.epub")
        window = self.window()
        detail = dialogs.Detail(window, window.books[0])
        yes = QMessageBox.StandardButton.Yes
        with mock.patch.object(dialogs, "on_network", lambda p: network), mock.patch.object(dialogs, "message", return_value=yes) as asked, \
                mock.patch.object(dialogs, "move_to_trash", lambda p: trash):
            detail.delete(detail.book["files"])
        return asked.call_args_list

    def test_delete_on_a_network_disk_asks_and_works(self):
        asked, = self.delete(network=True, trash=False)
        self.assertIn("trvale", asked.args[1])
        self.assertFalse((self.lib / "a.epub").exists())
        self.assertEqual(self.cat.books(), [])

    def test_failed_trash_on_a_local_disk_never_deletes(self):
        self.assertEqual(len(self.delete(network=False, trash=False)), 2)
        self.assertTrue((self.lib / "a.epub").exists())
        self.assertEqual(len(self.cat.books()), 1)

    def test_many_books_counts_and_remembered_view(self):
        for folder, title in (("A", "Jedna"), ("A", "Dvě"), ("B", "Tři"), ("B", "Čtyři")):
            (self.lib / folder).mkdir(exist_ok=True)
            make_epub(self.lib / folder / f"{title}.epub", title=title)
        window = self.window()
        window.grid.selectAll()
        window.change([b["id"] for b in window.selected(window.grid)], rating=3, status="read")
        self.assertEqual({(b["rating"], b["status"]) for b in self.cat.books()}, {(3, "read")})
        self.assertIn("Vybráno: 4", window.count.text())  # the selection survives the refresh
        window.search.setText("jedna")
        self.assertEqual([window.folder_items[k].text(0) for k in ("A", "B")], ["A  (1)", "B  (0)"])
        window.search.setText("nic takového")
        self.assertTrue(window.clear.isVisible())
        window.clear.click()
        self.assertEqual(len(window.model.rows), 4)
        window.as_list.setChecked(True)
        window.set_sort("author")
        window.close()
        window = self.window()
        self.assertTrue(window.as_list.isChecked())
        self.assertEqual((window.sort_key, window.sort.text()), ("author", "Autor: A–Z"))

    def test_theme_in_another_encoding_does_not_stop_the_start(self):
        (self.data / "themes").mkdir()
        (self.data / "themes" / "moje.qss").write_bytes("/* žluté */ * { color: red; }".encode("cp1250"))
        app.apply_theme("moje.qss", self.data)
        self.assertIn("color: red", qt.styleSheet())
        app.apply_theme("light")

    def test_themes(self):
        self.addCleanup(lambda: app.apply_theme("light"))
        (self.data / "themes").mkdir()
        (self.data / "themes" / "Moje dark.qss").write_text("QWidget { color: #abcdef; }")
        for name, expected in (("dark", theme.DARK), ("light", theme.LIGHT), ("Moje dark.qss", theme.DARK), ("light", theme.LIGHT)):
            app.apply_theme(name, self.data)
            self.assertEqual(app.colors, expected, name)
        app.apply_theme("Moje dark.qss", self.data)
        self.assertIn("#abcdef", qt.styleSheet())

        def contrast(a, b):
            light = []
            for color in (a, b):
                parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
                parts = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
                light.append(0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2] + 0.05)
            return max(light) / min(light)
        for c in (theme.LIGHT, theme.DARK, theme.SEPIA, theme.SAGE):
            for text, back in (("text", "window"), ("text", "field"), ("text", "selected"), ("text", "hover"), ("text", "card"),
                               ("text", "page"), ("muted", "window"), ("accent", "selected"), ("star", "card"), ("danger", "button"),
                               ("danger", "hover"), ("star", "page"), ("muted", "page"), ("accent", "page")):
                self.assertGreaterEqual(contrast(c[text], c[back]), 4.5, (text, back))
            self.assertGreaterEqual(contrast("#ffffff", c["primary"]), 4.5)

    def test_reader_drops_book_colours_only(self):
        self.assertEqual(without_colors('<p style="color:#000; margin:1px">color: red <font color="black">x</font></p>'),
                         '<p style=" margin:1px">color: red <font >x</font></p>')
        self.assertEqual(without_colors('<td style="border-color: black; border-left-color:#000; color: black; margin:1px">x</td>'),
                         '<td style="   margin:1px">x</td>')

    def test_reader_leave_stops_timers_and_removes_event_filter(self):
        make_epub(self.lib / "a.epub")
        reader = app.Reader(None, "t", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        self.addCleanup(reader.deleteLater)
        reader.show_panel.setChecked(True)
        reader.delay.start()
        reader.page.later.start()
        with mock.patch.object(qt, "removeEventFilter", wraps=qt.removeEventFilter) as remove_filter:
            reader.leave()
            remove_filter.assert_called_once_with(reader)
        self.assertFalse(reader.delay.isActive())
        self.assertFalse(reader.page.later.isActive())

    def test_reader_sanitizes_font_family_and_note_links(self):
        make_epub(self.lib / "a.epub")
        self.cat.set("reader_font", 'Evil"; color: red; /*')
        reader = app.Reader(None, "t", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        self.addCleanup(lambda: reader.done(0))
        self.assertNotIn("font-family:", reader.page.styleSheet())
        reader.show_note(0, "n1", "<p>Poznámka</p>")
        note_browser = next(w for w in reader.findChildren(QTextBrowser) if w.accessibleName() == "Text poznámky")
        self.assertFalse(note_browser.openLinks())
        note_browser.window().close()
        qt.processEvents()
        with mock.patch.object(reader.page, "font", return_value=QFont("Evil'; color: red; /*")):
            reader.show_note(0, "n1", "<p>Poznámka</p>")
        note_browser = next(w for w in reader.findChildren(QTextBrowser) if w.accessibleName() == "Text poznámky")
        self.assertNotIn("font-family:", note_browser.styleSheet())
        note_browser.window().close()

    def test_new_file_appears_by_itself(self):
        make_epub(self.lib / "a.epub")
        window = self.window()
        make_epub(self.lib / "b.epub", title="Nová")
        self.wait(lambda: len(window.books) == 2)

    def test_reader_never_loads_disk_or_network(self):
        make_epub(self.lib / "a.epub")
        reader = app.Reader(None, "t", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        self.addCleanup(lambda: reader.done(0))
        secret = self.lib / "tajné.png"
        secret.write_bytes(picture())
        kind = QTextDocument.ResourceType.ImageResource.value
        for url in (QUrl.fromLocalFile(str(secret)), QUrl("http://127.0.0.1:9/x.png"), QUrl("//server/share/x.png")):
            self.assertTrue(reader.page.loadResource(kind, url).isNull(), url)
        self.assertEqual(reader.page.loadResource(QTextDocument.ResourceType.StyleSheetResource.value, QUrl("c 1.xhtml")), b"")
        self.assertFalse(reader.page.loadResource(kind, QUrl("img/cover.png")).isNull())

    def test_inline_svg_and_math_ignore_comments_and_case(self):
        body = '<!-- <svg> --><p>Text</p><SVG><rect width="10" height="10"/></SVG><MATH><mi>x</mi></MATH>'
        make_epub(self.lib / "a.epub", body=body)
        book = catalog.open_book(self.lib / "a.epub", "epub")
        self.addCleanup(book.close)
        html_text = book.html(0)
        self.assertIn('src="inline-svg:0"', html_text)
        self.assertIn('src="inline-math:0"', html_text)
        self.assertIn(b"<rect", catalog.safe_svg(book.resource(0, "inline-svg:0")).data)
        self.assertTrue(formulas.draw(book.resource(0, "inline-math:0")))
        self.assertIsNone(book.resource(0, "inline-svg:abc"))
        self.assertIsNone(book.resource(0, "inline-svg:99"))
        self.assertTrue(formulas.known("<MATH><mi>x</mi></MATH>"))
        self.assertEqual(book.unsupported(), [])

    def test_capitals_in_drawings(self):
        make_epub(self.lib / "a.epub", body='<SVG><IMAGE HREF="img/cover.png"/></SVG>')
        book = catalog.open_book(self.lib / "a.epub", "epub")
        self.addCleanup(book.close)
        self.assertIn('<img src="img/cover.png">', book.html(0))
        drawing = catalog.safe_svg(catalog.inline_svg("<SVG><LINEARGRADIENT/><Rect/></svg>")).data
        self.assertIn(b"<linearGradient", drawing)
        self.assertIn(b"<rect", drawing)

    def test_drawings_of_a_few_chapters_are_kept(self):
        make_epub(self.lib / "a.epub", body="<svg><rect/></svg>")
        book = catalog.open_book(self.lib / "a.epub", "epub")
        self.addCleanup(book.close)
        book.chapters = book.chapters * 6
        with mock.patch.object(book, "text", wraps=book.text) as text:
            for chapter in (0, 1, 2, 3) * 2:  # the open one and those that draw_ahead looks at
                self.assertIsNotNone(book.resource(chapter, "inline-svg:0"))
            self.assertEqual(text.call_count, 4)
            for chapter in range(6):
                book.resource(chapter, "inline-svg:0")
        self.assertEqual(len(book.drawn), 4)

    def test_damaged_picture_is_decoded_once(self):
        make_epub(self.lib / "a.epub", body='<p><img src="img/cover.png"/></p>')
        reader = app.Reader(None, "t", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        self.addCleanup(lambda: reader.done(0))
        reader.show()
        qt.processEvents()
        reader.page.painted.scaled.clear()
        with mock.patch.object(reader.page, "picture", return_value=QImage()) as picture_:
            for _ in range(3):
                reader.page.viewport().grab()
        self.assertEqual(picture_.call_count, 1)

    def test_position_keeps_clear_of_the_buttons(self):
        make_epub(self.lib / "a.epub")
        reader = app.Reader(None, "t", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        self.addCleanup(lambda: reader.done(0))
        reader.show()
        reader.undo.show()
        reader.done_reading.show()
        for width in (860, 300):
            reader.resize(width, 700)
            qt.processEvents()
            self.assertLess(reader.undo.geometry().right(), reader.position.geometry().left())
            self.assertLess(reader.position.geometry().right(), reader.done_reading.geometry().left())

    def test_inline_svg_escapes_entities_and_drops_href_case_insensitively(self):
        self.assertEqual(catalog.inline_svg("<svg><text>&alpha;</text></svg>"), "<svg><text>α</text></svg>".encode())
        self.assertEqual(catalog.inline_svg("<svg><text>&LT;&AMP;</text></svg>"), b"<svg><text>&lt;&amp;</text></svg>")
        self.assertEqual(catalog.inline_svg("<svg><text>&lt; &amp;</text></svg>"), b"<svg><text>&lt; &amp;</text></svg>")
        svg = catalog.safe_svg(b'<svg xmlns="http://www.w3.org/2000/svg"><a HREF="https://evil.com"/></svg>')
        self.assertNotIn(b"evil.com", svg.data)

    def test_open_hit_ignores_missing_hit_and_show_note_survives_bad_rules(self):
        make_epub(self.lib / "a.epub")
        reader = app.Reader(None, "t", catalog.open_book(self.lib / "a.epub", "epub"), self.cat)
        self.addCleanup(lambda: reader.done(0))
        reader.open_hit(QUrl("99-99"))  # must not raise StopIteration
        with mock.patch.object(reader.book, "rules", side_effect=RuntimeError("bad css")):
            reader.show_note(0, "n1", "<p>Poznámka</p>")
        note_browser = next(w for w in reader.findChildren(QTextBrowser) if w.accessibleName() == "Text poznámky")
        self.assertIn("Poznámka", note_browser.toPlainText())
        note_browser.window().close()


if __name__ == "__main__":
    unittest.main()
