"""Library data, scanning and ebook formats. No windows here; see app.py for the UI."""
import collections
import concurrent.futures
import csv
import datetime
import hashlib
import html
import itertools
import json
import os
import pathlib
import posixpath
import re
import sqlite3
import struct
import sys
import time
import urllib.parse
import winreg
import xml.etree.ElementTree as ET
import zipfile

from PySide6.QtCore import QT_TR_NOOP, QBuffer, QCoreApplication, QByteArray, QIODevice, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter

import formulas

# Order in which a book's formats are opened and their metadata preferred.
ORDER = ["epub", "mobi", "pdf", "azw3", "azw", "kfx", "docx"]
EXTENSIONS = {".epub": "epub", ".epub3": "epub", ".mobi": "mobi", ".pdf": "pdf", ".azw3": "azw3",
              ".azw": "azw", ".kfx": "kfx", ".docx": "docx"}
STATUSES = ["unread", "reading", "read"]
FIELDS = ["title", "author", "series", "series_index", "publisher", "year", "language", "description"]

MB = 1 << 20


def tr(text):
    """The text in the chosen language; see README for how to add one."""
    return QCoreApplication.translate("", text)
COVER_SIZE = QSize(330, 480)
COVER_NAMES = ("cover.jpg", "cover.jpeg", "cover.png")
MAX_COVER = 30 << 20
PDF_TIMEOUT = 30
PICTURES = ("jpeg", "png", "gif", "webp", "bmp")  # not SVG: it can load other files, so it goes through safe_svg
CAPTION = re.compile("(?i)caption|credit")  # in class names
IN_APP = ("epub", "mobi", "azw")  # formats the reader shows
MATH = re.compile(r"(?i)<(?:\w+:)?math\b")
RIGHT_TO_LEFT = ("ar", "ckb", "dv", "fa", "he", "iw", "ji", "ps", "sd", "ug", "ur", "yi")  # languages


class LibraryUnavailable(Exception):
    pass


class Protected(Exception):
    """The book's text is encrypted (DRM)."""


# ── Small helpers ─────────────────────────────────────────────────────────

def clean(value):
    value = re.sub(r"\s+", " ", (value or "").replace("\0", "")).strip()
    return value or None


def plain_text(markup):
    markup = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d)>", "\n", markup or "")
    text = html.unescape(re.sub(r"<[^<>]+>", "", markup)).replace("\0", "")
    return "\n".join(filter(None, map(str.strip, text.split("\n")))) or None


def find_year(value):
    match = re.search(r"\d{4}", value or "")
    return int(match[0]) if match else None


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def author_sort(author):
    """'Karel Čapek, Josef Čapek' -> 'Čapek, Karel' (first author decides)."""
    words = (author or "").split(",")[0].split()
    return f"{words[-1]}, {' '.join(words[:-1])}" if len(words) > 1 else author or ""


def natural_author(author):
    """'Čapek, Karel' -> 'Karel Čapek'. Lists of authors and anything longer than a name are left alone."""
    match = re.fullmatch(r"([^\s,]+), ([^\s,]+(?: [^\s,]+){0,2})", author or "")
    return f"{match[2]} {match[1]}" if match and match[2][0].isupper() else author


def parse_filename(stem):
    for pattern in (r"(.+?)\s+\(([^)]+)\)\s+\(Z-Library\)", r"(.+?)\s+-\s+(.+)$", r"(.+?)\s+\(([^)]+)\)$"):
        if match := re.match(pattern, stem, re.I):
            return match[1].strip(), match[2].strip()
    return re.sub(r"[_\-]+", " ", stem).strip() or stem, None


def parts_below(path, root):
    """Path components of path relative to root, or None when it is not inside root."""
    path, root = os.path.normpath(path), os.path.normpath(root)
    prefix = os.path.normcase(root).rstrip(os.sep) + os.sep
    if not os.path.normcase(path).startswith(prefix):
        return None
    return path[len(prefix):].split(os.sep)


def path_keys(path):
    """(folder, file name without extension), comparable with ==."""
    return os.path.split(os.path.splitext(os.path.normcase(path))[0])


def name_words(name):
    """'Čapek Karel' and 'Karel Čapek' are the same author."""
    return frozenset(re.findall(r"\w+", (name or "").casefold()))


def meta_key(meta):
    """Title and author reduced to plain words, or None when either is unknown."""
    words = [" ".join(re.findall(r"\w+", (meta.get(k) or "").casefold())) for k in ("title", "author")]
    return "|".join(words) if all(words) else None


def picture_reader(data):
    """A reader of the bytes of a picture, which knows its size before the picture is decoded."""
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    reader.buffer = buffer  # else it would be gone
    return reader


def picture_size(data):
    """The size of a picture without decoding it. Empty when it is not usable."""
    reader = picture_reader(data)
    size = reader.size()
    usable = bytes(reader.format().data()).decode() in PICTURES and size.width() * size.height() * 4 <= QImageReader.allocationLimit() * MB
    return size if usable else QSize()


def read_picture(data, limit=None):
    """Decode a picture from a book, scaled down to the limit. The image is null when it is not usable."""
    reader = picture_reader(data)
    if bytes(reader.format().data()).decode() not in PICTURES:
        return QImage()
    size = reader.size()
    if limit and (size.width() > limit.width() or size.height() > limit.height()):
        reader.setScaledSize(size.scaled(limit, Qt.AspectRatioMode.KeepAspectRatio))
    return reader.read()


def make_cover(data):
    """Shrink cover image bytes to a small JPEG, or None when they are not a usable image. Runs in the Helper process."""
    image = read_picture(data, COVER_SIZE)
    if image.isNull():
        return None
    if image.hasAlphaChannel():
        flat = QImage(image.size(), QImage.Format.Format_RGB32)
        flat.fill(Qt.GlobalColor.white)
        painter = QPainter(flat)
        painter.drawImage(0, 0, image)
        painter.end()
        image = flat
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    return bytes(out.data()) if image.save(out, "JPG", 85) else None


# ── Drawings (SVG) ────────────────────────────────────────────────────────

SVG_TAGS = {"svg", "g", "defs", "symbol", "use", "switch", "a", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
            "text", "tspan", "linearGradient", "radialGradient", "stop", "marker", "style"}  # no pictures, filters or animations
SVG_MOST = 200_000  # elements drawn, counting repeated ones each time
Drawing = collections.namedtuple("Drawing", "data width height box plain")
INLINE_SVG, INLINE_MATH = "inline-svg:", "inline-math:"  # in front of the number of a drawing or a formula written right in the text


def safe_svg(data):
    """A drawing from a book with only the parts that cannot reach outside of it or freeze the app.
    width and height are as written and can be empty, box is (width, height) of the drawn area or None.
    plain is a drawing in black only, usually a formula, which can take the colour of the text."""
    root, colours, ids, count = ET.fromstring(data), set(), {}, 0
    if local(root) != "svg":
        raise ValueError("not an SVG")

    def inside(css):
        """Whether the value of an attribute or a style sheet leads only to other parts of the drawing."""
        return "\\" not in css and "@" not in css and not re.search(r"""(?i)url\(\s*["']?\s*(?!["'#\s])""", css)

    def view(element):
        numbers = re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", attr(element, "viewBox"))
        box = [float(number) for number in numbers]
        return box if len(box) == 4 and box[2] > 0 and box[3] > 0 else None

    def copy(old, depth):
        nonlocal count
        count += 1
        if depth > 100 or count > SVG_MOST:
            raise ValueError("the drawing is too complicated")
        new = ET.Element(local(old))
        new.text, new.tail = old.text, old.tail
        for name, value in old.attrib.items():
            name = name.rsplit("}", 1)[-1]
            if inside(value) and not name.lower().startswith("on") and (name.lower() != "href" or value.startswith("#")):
                new.set(name, value)
                if name in ("fill", "stroke", "color", "stop-color"):
                    colours.add(value.strip().lower())
        styles = new.get("style", "") if new.tag != "style" else new.text or ""
        if new.tag == "style" and not inside(styles):
            new.text = styles = ""
        colours.update(c.strip().lower() for c in re.findall(r"(?i)(?<![\w-])(?:fill|stroke|color|stop-color)\s*:\s*([^;{}!]+)", styles))
        new.extend(copy(child, depth + 1) for child in old if local(child) in SVG_TAGS)
        if new.tag == "svg" and depth:  # Qt skips a drawing in a drawing, such as the parts of a tall bracket
            place = {name: new.attrib.pop(name) for name in ("x", "y") if name in new.attrib}
            if view(old):
                new.tag = "symbol"
                new.set("id", name := f"nested-{count}")
                place.update({side: new.get(side) for side in ("width", "height") if side in new.attrib})
                whole = ET.Element("g")
                whole.extend([new, use := ET.Element("use", {"href": "#" + name, **place})])
                whole.tail, new.tail, use.tail = new.tail, None, None
                ids[name] = new
                return whole
            numbers = [re.match(r"-?[\d.]+|$", place.get(side, "0"))[0] or 0 for side in ("x", "y")]
            new.tag, new.attrib = "g", {**new.attrib, "transform": f"translate({numbers[0]} {numbers[1]})"}
        if new.get("id"):
            ids.setdefault(new.get("id"), new)
        return new

    known, weighing = {}, set()

    def weight(element, depth=0):
        """How much there is to draw. Parts that repeat other repeated parts could grow without end."""
        if element in known:
            return known[element]
        if element in weighing or depth > 200:
            raise ValueError("the drawing repeats itself")
        weighing.add(element)
        total = 1 + len(element.get("d", "")) // 200 + sum(weight(child, depth + 1) for child in element)
        if element.tag == "use" and (target := ids.get(element.get("href", "")[1:])) is not None:
            total += weight(target, depth + 1)
        weighing.remove(element)
        known[element] = total
        return total

    new, box = copy(root, 0), view(root)
    if weight(new) > SVG_MOST:
        raise ValueError("the drawing is too complicated")
    width, height = new.attrib.pop("width", ""), new.attrib.pop("height", "")
    if not box and all(re.fullmatch(r"\d+(?:\.\d+)?(?:px)?", side) and float(side.removesuffix("px")) for side in (width, height)):
        box = [0, 0, float(width.removesuffix("px")), float(height.removesuffix("px"))]
        new.set("viewBox", " ".join(map(str, box)))
    new.set("xmlns", "http://www.w3.org/2000/svg")
    black = {"none", "currentcolor", "black", "#000", "#000000", "inherit", "transparent", "rgb(0,0,0)", "rgb(0, 0, 0)", "rgb(0%,0%,0%)"}
    return Drawing(ET.tostring(new), width, height, box and tuple(box[2:]), colours <= black)


def cut_out(text, name):
    """(start, end, attributes) of each outermost element with this name in a chapter."""
    depth, start = 0, None
    for tag in re.finditer(rf"(?i)<(/?)(?:[\w-]+:)?{name}(?=[\s/>])([^<>]*)>", text):
        if not tag[1]:
            depth += not tag[2].endswith("/")
            start = start or tag
        elif start:
            depth -= 1
        if start and not depth:
            yield start.start(), tag.end(), start[2]
            start = None


def stand_in(source, attributes, about):
    """The <img> that stands for a drawing or a formula written right in the text."""
    kept = (("src", source), *((name, attribute(attributes, name)) for name in ("id", "class", "style", "altimg")), ("alt", about))
    return "<img" + "".join(f' {name}="{value.replace(chr(34), "&quot;")}"' for name, value in kept if value) + "/>"


def inline_drawings(text):
    """The text of a chapter with <img> in place of each drawing written right in it, and [the drawings].
    One that only wraps a picture, usually the cover, stays; body_html takes the picture out."""
    out, found, last = [], [], 0
    for start, end, attributes in cut_out(text, "svg"):
        svg = text[start:end]
        if not re.search(r"(?i)<(?:[\w-]+:)?image\b", svg):
            title = re.search(r"(?i)<(?:[\w-]+:)?title\b[^<>]*>([^<>]*)<", svg)
            about = attribute(attributes, "aria-label") or title and " ".join(title[1].split())
            out += [text[last:start], stand_in(f"{INLINE_SVG}{len(found)}", attributes, about)]
            found.append(svg)
            last = end
    return "".join(out) + text[last:], found


def inline_formulas(text):
    """The same for formulas in MathML."""
    out, found, last = [], [], 0
    for start, end, attributes in cut_out(text, "math"):
        formula = text[start:end]
        about = attribute(attributes, "alttext") or " ".join(re.sub(r"<[^<>]*>", "", re.sub(
            r"<((?:[\w-]+:)?annotation)\b[^<>]*>[^<>]*</\1\s*>", "", formula)).split())
        image = stand_in(f"{INLINE_MATH}{len(found)}", attributes, about)
        if re.search(r"<mjx-assistive-mml\b[^<>]*>\s*$", text[max(last, start - 300):start]):
            image = ""  # MathJax has drawn it and this is a copy for programs
        elif is_block(formula):
            image = f'<span style="display: block; text-align: center">{image}</span>'
        out += [text[last:start], image]
        found.append(formula)
        last = end
    return "".join(out) + text[last:], found


def is_block(formula):
    """Whether a formula wants a line of its own."""
    attributes = re.match(r"<[^<>]*>", formula)[0]
    return attribute(attributes, "display") == "block" or attribute(attributes, "mode") == "display"


def inline_svg(svg):
    """A drawing cut out of a chapter as a document of its own, with the names that the chapter declares around it."""
    cased = {tag.lower(): tag for tag in SVG_TAGS}  # HTML does not mind capitals, XML does
    svg = re.sub(r"(</?(?:[\w-]+:)?)([A-Za-z]\w*)", lambda tag: tag[1] + cased.get(tag[2].lower(), tag[2]), svg)
    head = re.match(r"<[^<>]*?(?=/?>)", svg)[0]
    names = set(re.findall(r"[<\s/]([A-Za-z][\w.-]*):[A-Za-z]", svg)) - {"xml", "xmlns"}
    missing = "".join(f' xmlns:{name}="x-{name}"' for name in sorted(names) if f"xmlns:{name}" not in head)
    svg = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\w+);)\w+;", lambda entity: html.escape(html.unescape(entity[0])), svg)
    return (head + missing + svg[len(head):]).encode()


# ── ZIP based formats (EPUB, DOCX) ────────────────────────────────────────

def zip_read(archive, name, limit):
    """Read one member. Books are untrusted, so the unpacked size is capped."""
    with archive.open(name) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(QT_TR_NOOP("soubor uvnitř knihy je příliš velký") + f": {name}")
    return data


def local(element):
    return element.tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1] if isinstance(element.tag, str) else ""


def attr(element, name):
    return next((v for k, v in element.attrib.items() if k.rsplit("}", 1)[-1] == name), "")


def from_right(language):
    """Whether a language is written from right to left, unless the book has it in Latin letters."""
    first, *rest = re.split("[-_]", (language or "").strip().lower())
    return first in RIGHT_TO_LEFT and "latn" not in rest


class Epub:
    def __init__(self, path):
        self.drawn = {}  # chapter -> (inline drawings, inline formulas)
        self.zip = zipfile.ZipFile(path)
        try:
            self.names = {n.lower(): n for n in self.zip.namelist()}
            container_name = self.names.get("meta-inf/container.xml")
            if not container_name:
                raise ValueError(QT_TR_NOOP("v knize chybí META-INF/container.xml"))
            container = ET.fromstring(zip_read(self.zip, container_name, MB))
            self.opf = next((attr(e, "full-path") for e in container.iter() if local(e) == "rootfile"), None)
            if not self.opf:
                raise ValueError(QT_TR_NOOP("v knize chybí odkaz na obsah"))
            self.package = ET.fromstring(zip_read(self.zip, self.opf, 16 * MB))
            self.items = [e for e in self.package.iter() if local(e) == "item"]
        except BaseException:
            self.close()
            raise

    def close(self):
        self.zip.close()

    def locate(self, base, href):
        """Name of the archive member that href points to from member base, or None."""
        target = urllib.parse.unquote(href.split("#")[0])
        joined = posixpath.normpath(posixpath.join(posixpath.dirname(base), target)).lstrip("/")
        return self.names.get(joined.lower())

    def metadata(self):
        node = next((e for e in self.package.iter() if local(e) == "metadata"), ET.Element("metadata"))
        texts = {}
        for e in node.iter():
            if e is not node and clean(e.text):
                texts.setdefault(local(e), []).append(e.text)
        first = lambda name: clean(texts.get(name, [None])[0])
        meta = {"title": first("title"), "publisher": first("publisher"), "language": first("language"),
                "author": ", ".join(filter(None, map(clean, texts.get("creator", [])))) or None,
                "year": find_year(first("date")),
                "description": plain_text(texts.get("description", [None])[0])}
        for e in node.iter():
            if local(e) != "meta":
                continue
            key, value = attr(e, "name") or attr(e, "property"), attr(e, "content") or clean(e.text)
            if key in ("calibre:series", "belongs-to-collection"):
                meta["series"] = clean(value)
            elif key in ("calibre:series_index", "group-position"):
                meta["series_index"] = to_float(value)
        return meta

    def cover(self):
        images = [i for i in self.items if attr(i, "media-type").startswith("image/")]
        wanted = next((attr(e, "content") for e in self.package.iter()
                       if local(e) == "meta" and attr(e, "name") == "cover"), None)
        tests = [lambda i: "cover-image" in attr(i, "properties").split(),
                 lambda i: wanted and wanted in (attr(i, "id"), attr(i, "href"), posixpath.basename(attr(i, "href"))),
                 lambda i: "cover" in (attr(i, "id") + attr(i, "href")).lower(),
                 lambda i: True]
        for test in tests:
            for item in filter(test, images):
                if name := self.locate(self.opf, attr(item, "href")):
                    return zip_read(self.zip, name, 20 * MB)
        return None

    # Reader interface, shared with Mobi: chapters, html(), resource(), link().
    def open_text(self):
        self.obfuscated = {}
        if "meta-inf/encryption.xml" in self.names:
            tree = ET.fromstring(zip_read(self.zip, self.names["meta-inf/encryption.xml"], 4 * MB))
            methods = [attr(e, "Algorithm") for e in tree.iter() if local(e) == "EncryptionMethod"]
            # Obfuscated fonts are normal in books without DRM.
            if any("idpf.org/2008/embedding" not in m and "ns.adobe.com/pdf/enc" not in m for m in methods):
                raise Protected
            for e in tree.iter():
                if local(e) == "EncryptedData":
                    method = next((attr(m, "Algorithm") for m in e.iter() if local(m) == "EncryptionMethod"), "")
                    uri = next((attr(r, "URI") for r in e.iter() if local(r) == "CipherReference"), "")
                    self.obfuscated[self.locate("", uri)] = method
        by_id = {attr(i, "id"): attr(i, "href") for i in self.items}
        spine = [attr(e, "idref") for e in self.package.iter() if local(e) == "itemref"]
        self.chapters = [n for n in (self.locate(self.opf, by_id[r]) for r in spine if r in by_id) if n]
        if not self.chapters:
            raise ValueError(QT_TR_NOOP("v knize není žádný čitelný text"))

    def unsupported(self):
        """What the reader cannot show properly: "fixed" layout, "math", text and pages from the "right"."""
        metas = {}
        for e in self.package.iter():
            if local(e) == "meta":
                metas.setdefault(attr(e, "property") or attr(e, "name"), clean(attr(e, "content") or e.text) or "")
        layout = metas.get("rendition:layout")
        fixed = layout.lower() in ("pre-paginated", "prepaginated") if layout else (
            metas.get("fixed-layout", "").lower() == "true" or self.fixed_for_apple())
        # One fixed page, usually the cover, does not make a fixed book; a part may differ from the rest both ways.
        parts = [attr(e, "properties").split() for e in self.package.iter() if local(e) == "itemref"]
        pages = sum("rendition:layout-pre-paginated" in p or fixed and "rendition:layout-reflowable" not in p for p in parts)
        math, turned = False, 0
        for index in range(len(self.chapters)):
            try:
                text = self.text(index)
            except Exception:  # the reader says so in its place
                continue
            if not math and MATH.search(text):
                math = not all(map(formulas.known, inline_formulas(without_hidden(text))[1]))
            turned += any(attribute(tag, "dir").lower() == "rtl" for tag in re.findall(r"(?i)<(?:html|body)\b([^<>]*)>", text))
        direction = next((attr(e, "page-progression-direction") for e in self.package.iter() if local(e) == "spine"), "").lower()
        right = (direction == "rtl" or metas.get("primary-writing-mode", "").lower().endswith("-rl")
                 or 2 * turned > len(self.chapters) or direction != "ltr" and from_right(self.metadata()["language"]))
        return [name for name, found in (("fixed", 2 * pages > len(parts)), ("math", math), ("right", right)) if found]

    def fixed_for_apple(self):
        """EPUB 2 had no word for a fixed layout, so Apple put it in a file of its own."""
        name = self.names.get("meta-inf/com.apple.ibooks.display-options.xml")
        try:
            options = ET.fromstring(zip_read(self.zip, name, MB)).iter() if name else ()
        except Exception:
            return False
        return any(attr(e, "name") == "fixed-layout" and (clean(e.text) or "").lower() == "true" for e in options)

    def contents(self):
        """[(title, chapter, anchor, level)]: the EPUB 3 navigation, or the older NCX."""
        def walk(node, level, base):
            for child in node:
                kind = local(child)
                if kind in ("navPoint", "li"):
                    # Its own label comes first; nested entries follow it.
                    link = next((e for e in child.iter() if local(e) in ("content", "a")), None)
                    name = next((e for e in child.iter() if local(e) in ("navLabel", "a", "span")), None)
                    target, _, anchor = (attr(link, "src") or attr(link, "href") if link is not None else "").partition("#")
                    title, member = clean("".join(name.itertext())) if name is not None else None, self.locate(base, target)
                    if title and member in self.chapters:
                        entries.append((title, self.chapters.index(member), anchor, level))
                    walk(child, level + 1, base)
                elif kind in ("navMap", "nav", "ol", "body", "section", "div", "ncx", "html"):
                    if kind != "nav" or attr(child, "type") in ("", "toc"):
                        walk(child, level, base)

        for wanted in (lambda i: "nav" in attr(i, "properties").split(),
                       lambda i: attr(i, "media-type") == "application/x-dtbncx+xml"):
            for item in filter(wanted, self.items):
                entries, name = [], self.locate(self.opf, attr(item, "href"))
                try:
                    walk(ET.fromstring(zip_read(self.zip, name, 8 * MB)), 0, name)
                except (ET.ParseError, ValueError, KeyError, TypeError):
                    continue
                if entries:
                    return entries
        return [(tr("Část {}").format(i + 1), i, "", 0) for i in range(len(self.chapters))]

    def html(self, index, normalize=False):
        text = free_equations(join_numbers(body_html(inline_formulas(inline_drawings(without_hidden(self.text(index), styles=False))[0])[0])))
        return without_blank_note(text) if normalize else text

    def text(self, index):
        data = zip_read(self.zip, self.chapters[index], 8 * MB)
        declared = re.search(rb"""(?i)(?:encoding|charset)\s*=\s*["']?([\w-]+)""", data[:1000])
        encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else declared[1].decode() if declared else "utf-8-sig"
        try:
            return data.decode(encoding, "replace")
        except LookupError:
            return data.decode("utf-8", "replace")

    def style_sheets(self, index):
        """[(archive member, css)] of a chapter."""
        text, base = self.text(index), self.chapters[index]
        sheets = []
        for tag in re.findall(r"(?i)<link\b[^<>]*>", text):
            href = re.search(r"""(?i)\bhref\s*=\s*["']([^"']+)""", tag)
            name = href and self.locate(base, href[1])
            if name and name.lower().endswith(".css"):
                sheets.append((name, zip_read(self.zip, name, 2 * MB).decode("utf-8", "replace")))
        return sheets + [(base, re.split("(?i)</style", part)[0]) for part in re.split(r"(?i)<style\b[^<>]*>", text)[1:]]

    def rules(self, index):
        """[(selector, declarations)] of a chapter."""
        return [rule for _, css in self.style_sheets(index) for rule in css_rules(css)]

    def font_rules(self, index):
        """Fonts the publisher chose for a chapter: {name: [archive members]}, [(selector, [names])]."""
        faces, rules = {}, []
        for base, css in self.style_sheets(index):
            for selector, names, source in css_fonts(css):
                if selector.lower() != "@font-face":
                    rules.append((selector, names))
                elif member := source and self.locate(base, source):
                    faces.setdefault(names[0].lower(), []).append(member)
        return faces, rules

    def font(self, member):
        """A font file, with the usual obfuscation of the first bytes undone."""
        data = zip_read(self.zip, member, 20 * MB)
        method = self.obfuscated.get(member)
        if not method:
            return data
        wanted = attr(self.package, "unique-identifier")
        known = [e for e in self.package.iter() if local(e) == "identifier" and e.text]
        known.sort(key=lambda e: attr(e, "id") != wanted)
        if "idpf" in method:
            key, length = hashlib.sha1(re.sub(r"\s", "", known[0].text if known else "").encode()).digest(), 1040
        else:
            uuids = (re.search(r"(?i)[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", e.text) for e in known)
            key, length = bytes.fromhex(next((u[0] for u in uuids if u), "00").replace("-", "")), 1024
        return bytes(b ^ key[i % len(key)] for i, b in enumerate(data[:length])) + data[length:]

    def sizes(self):
        return [self.zip.getinfo(name).file_size for name in self.chapters]

    def resource(self, index, url):
        if url.startswith((INLINE_SVG, INLINE_MATH)):
            if index not in self.drawn:
                text, drawings = inline_drawings(without_hidden(self.text(index), styles=False))
                self.drawn[index] = drawings, inline_formulas(text)[1]
                while len(self.drawn) > 4:
                    del self.drawn[next(iter(self.drawn))]
            number_text = url.partition(":")[2]
            if not (number_text.isascii() and number_text.isdigit()):
                return None
            number = int(number_text)
            drawings, maths = self.drawn[index]
            if url.startswith(INLINE_SVG):
                return inline_svg(drawings[number]) if number < len(drawings) else None
            return maths[number] if number < len(maths) else None
        name = self.locate(self.chapters[index], url)
        return zip_read(self.zip, name, 30 * MB) if name else None

    def link(self, index, url):
        if urllib.parse.urlsplit(url).scheme:
            return None
        target, _, fragment = url.partition("#")
        name = self.locate(self.chapters[index], target) if target else self.chapters[index]
        return (self.chapters.index(name), fragment) if name in self.chapters else None


def named_font(data, family):
    """Give a font its family name back; InDesign strips the names and Windows then refuses the font."""
    entries = {data[at:at + 4]: at for at in range(12, 12 + 16 * struct.unpack_from(">H", data, 4)[0], 16)}
    offset = struct.unpack_from(">L", data, entries[b"name"] + 8)[0]
    count = struct.unpack_from(">H", data, offset + 2)[0]
    if any(struct.unpack_from(">H", data, offset + 6 + 12 * i + 6)[0] == 1 for i in range(count)):
        return data
    # Qt garbles names outside ASCII when it loads a font from memory.
    text = re.sub("[^ -~]", lambda c: f"{ord(c[0]):x}", family)[:60].encode("utf-16-be")
    table = struct.pack(">3H", 0, 2, 30) + b"".join(
        struct.pack(">6H", 3, 1, 1033, number, len(text), 0) for number in (1, 4)) + text
    data = bytearray(data + bytes(-len(data) % 4))
    padded = table + bytes(-len(table) % 4)
    total = sum(struct.unpack(f">{len(padded) // 4}L", padded)) & 0xFFFFFFFF
    struct.pack_into(">3L", data, entries[b"name"] + 4, total, len(data), len(table))
    return bytes(data + padded)


def css_rules(css):
    """[(selector, declarations)] of a style sheet, without those only for print, for Kindle or for some screens."""
    first, *rest = css.split("/*")
    found, skipped = [], False
    for block in (first + "".join(part.partition("*/")[2] for part in rest)).split("}"):
        head, _, body = block.rpartition("{")
        if not head.strip():
            skipped = False  # the end of @media
        elif media := re.search(r"(?i)@media([^{]*)", head):
            skipped = not re.fullmatch(r"(?i)\s*(?:only\s+)?(?:screen|all)\s*", media[1])
        if skipped:
            continue
        if selector := re.split("[{;]", head)[-1].strip():
            found.append((selector, body))
    return found


# How the styles of a book get to Qt, which knows only a part of CSS: styled() finds out which rules hold for each
# element and writes the result into it, in units and attributes that Qt understands.
STYLES = {"text-align", "font-style", "font-weight", "font-variant", "font-size", "text-transform", "letter-spacing",
          "vertical-align", "list-style-type", "display", "text-indent", "width", "visibility", "float",
          "border", "border-style", "border-width", "background", "background-color",
          *(f"{space}-{side}" for space in ("margin", "padding") for side in ("top", "right", "bottom", "left"))}
NORMAL = {"display", "vertical-align"}  # what Normalize leaves: hidden parts and raised numbers of notes
PLACED = {"height", "width", "vertical-align"}  # of pictures, counted before the rest, see Reader.sketch
SIZES = {"xx-small": 0.6, "x-small": 0.75, "small": 0.89, "medium": 1, "large": 1.2, "x-large": 1.5, "xx-large": 2}
TAG_SIZES = {"h1": 1.8, "h2": 1.5, "h3": 1.25, "h4": 1.1, "h5": 1, "h6": 1, "small": 0.8, "big": 1.2, "table": 0.9}
LISTS = {"none", "disc", "circle", "square", "decimal", "lower-alpha", "upper-alpha", "lower-roman", "upper-roman"}
ALIGNED = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th", "dt", "dd", "blockquote", "body"}
LISTED = {"ul", "ol", "li", "dl", "dt", "dd"}  # their distances above and below come from the book, the indent is ours
SPACED = ALIGNED - LISTED - {"td", "th", "body"}  # all their margins come from the book
ABOVE = {"p": 12, "ul": 12, "ol": 12, "blockquote": 12}  # what Qt leaves above them and below, in pixels
BOXES = {"div", "section", "aside", "blockquote"}
BESIDE = 19  # the least width of the text next to a picture in multiples of its size, some 40 letters
BOX = 0.8  # space between the line of a box and its text in multiples of the text size
QUOTE = 1.5  # indent of quotations and lists in multiples of the text size
EMPTY = {"br", "img", "hr", "col", "input", "wbr", "area", "meta", "link", "source"}


def declarations(css):
    """(property, value, important) of a rule; the shorthand of a list counts as its type, that of margins as all four."""
    for part in css.split(";"):
        name, _, value = part.partition(":")
        name, (value, _, mark) = name.strip().lower(), value.lower().partition("!")
        if name == "list-style":
            name, value = "list-style-type", next((word for word in value.split() if word in LISTS), "")
        if name in ("margin", "padding") and (sides := value.split()):
            for side, at in (("top", 0), ("right", 1), ("bottom", 2), ("left", 3)):  # a missing one is like the opposite
                yield f"{name}-{side}", sides[at if at < len(sides) else at - 2 if at - 2 in range(len(sides)) else 0], mark.strip() == "important"
        elif value := value.strip():
            yield name, value, mark.strip() == "important"


def length(value, em, root=1.0):
    """A CSS length in multiples of the text size. em is the size of the surrounding text, root one of 16 pixels."""
    if match := re.fullmatch(r"([+-]?(?:\d+\.?\d*|\.\d+))(%|em|rem|ex|px|pt)?", value):
        number, unit = float(match[1]), match[2]
        return number * {"%": em / 100, "em": em, "ex": em / 2, "rem": 1, "px": root / 16, "pt": root / 12}.get(unit, 0)
    return None


END_BOX = "</td></tr></table>"


def is_box(found):
    """Whether the book draws a line all round an element or gives it a background."""
    paper = found.get("background-color") or found.get("background", "")
    if paper and not re.search(
            r"transparent|none|white|inherit|initial|unset|url|#fff\b|#ffffff|\(\s*255\s*,\s*255\s*,\s*255|^0"
            r"|^(?:rgb|hsl)a?\((?:(?:[^,)]*,){3}|[^/)]*/)\s*(?:0(?:\.0*)?|\.0+)%?\s*\)|#(?:[0-9a-f]{3}0|[0-9a-f]{6}00)\b", paper):
        return True
    line = re.sub(r"\([^)]*\)", "", " ".join(found.get(name, "") for name in ("border", "border-style", "border-width")))
    return bool(re.search(r"solid|dotted|dashed|double|groove|ridge|inset|outset", line)
                and not re.search(r"none|hidden|(?<![\w.#])0(?:px|em|pt)?(?![\w.])", line))


class Element:
    """An element with everything that decides about its look. Elements that would come out the same share one."""
    def __init__(self, parent, before, tag, classes=(), name=""):
        self.parent, self.before, self.tag, self.classes, self.name = parent, before, tag, classes, name
        self.scale, self.root, self.align, self.raised, self.hidden, self.css = 1.0, 1.0, None, False, False, ""
        self.above, self.below = ABOVE.get(tag, 0), ABOVE.get(tag, 0)  # space in pixels
        self.rule = None  # width of a line, as an attribute
        self.gap = False  # an invisible line
        self.breaks = False  # a <span> that the book makes a block, usually with a formula
        self.shift = ""  # style of raised or lowered text
        self.beside = parent.beside if parent else 0  # width of the block that text flows around, in pixels
        self.smallest = 0.8 if tag == "table" else parent.smallest if parent else 0.7
        self.box, self.boxed = "", parent is not None and parent.boxed  # tags that draw a box around it; whether it is in one
        self.capitals = ""  # style of the small letters where the book wants small capitals
        self.indent, self.left, self.inset = 0, 0, 0  # of the first line, of the left edge, and what both edges take, in pixels

    def fits(self, part):
        tag, classes, name = part
        return tag in ("", "*", self.tag) and (not name or name == self.name) and all(c in self.classes for c in classes)

    def matches(self, parts):
        """Whether a selector holds: parts are its elements and the signs between them. The last one is known to fit."""
        places = [self]  # the deepest first
        for sign, part in zip(parts[-2::-2], parts[-3::-2]):
            if sign == " ":  # all lie on one line to the root, so the deepest one has the parents of the others too
                places, at = [], places[0].parent
                while at:
                    places.append(at)
                    at = at.parent
            else:
                places = [place.parent if sign == ">" else place.before for place in places]
            places = [place for place in places if place and place.fits(part)]
            if not places:
                return False
        return True

    def shown(self):
        """The size of the text, but never unreadable or huge."""
        return min(max(self.scale, self.smallest), 2.5)

    def dress(self, found, inline, size, width):
        """Count the look from the values that won. size of the text and width of the column are in pixels."""
        parent, css = self.parent, []
        self.root, self.raised = parent.root, parent.raised
        self.hidden = found.get("display") == "none" and self.tag != "body"
        self.breaks = found.get("display") == "block" and self.tag == "span" and parent.tag in ("p", "body", "figure", "td", *BOXES)
        # sizes
        self.scale, value = parent.scale * TAG_SIZES.get(self.tag, 1), found.get("font-size", "")
        if value in ("smaller", "larger"):
            self.scale = parent.scale * (1.2 if value == "larger" else 0.83)
        elif (counted := SIZES[value] * self.root if value in SIZES else length(value, parent.scale, self.root)):
            self.scale = max(counted, 0.01)
        if self.tag == "body":  # its size is the one that the reader sets
            self.root, self.scale = 1 / self.scale if value.endswith(("px", "pt")) else 1.0, 1.0
        if found.get("vertical-align") in ("super", "sub") and self.tag not in ("img", "td", "th", "tr"):
            css.append(f"vertical-align: {found['vertical-align']}")
            self.raised, self.shift = True, css[-1]
        self.raised = self.raised or self.tag in ("sup", "sub")  # Qt makes these smaller itself
        if not self.raised and (self.scale != parent.scale or self.tag in TAG_SIZES or "font-size" in inline):
            css.append(f"font-size: {self.shown() * size:.0f}px")
        # letters
        if (value := found.get("font-style")) in ("normal", "italic", "oblique"):
            css.append(f"font-style: {value}")
        if value := found.get("font-weight"):
            bold = value in ("bold", "bolder") or value.isdigit() and int(value) >= 600
            css.append(f"font-weight: {'bold' if bold else 'normal'}")
        # Qt draws its small capitals tiny and in a wrong font from the second time on, so they are made of big ones.
        variant = found.get("font-variant") or ("small-caps" if parent.capitals else "normal")
        if variant == "small-caps" and not self.raised:
            self.capitals = f"font-size: {self.shown() * 0.8 * size:.0f}px; text-transform: uppercase"
        if "font-variant" in inline:
            css.append("font-variant: normal")
        if (value := found.get("text-transform")) in ("none", "uppercase", "lowercase"):
            css.append(f"text-transform: {value}")
        if value := found.get("letter-spacing"):
            space = 0 if value == "normal" else length(value, self.scale, self.root)
            if space is not None:
                css.append(f"letter-spacing: {min(max(space, -0.05), 0.5) * size:.1f}px")
        if self.tag in ("ul", "ol") and (value := found.get("list-style-type", "").replace("latin", "alpha")) in LISTS:
            css.append(f"list-style-type: {value}")
        self.left, self.inset = parent.left, parent.inset

        def distance(value):
            if re.fullmatch(r"\d+\.?\d*%", value):
                return width / size * float(value[:-1]) / 100
            return 0 if value == "auto" else length(value, self.scale, self.root)
        box, outside = self.tag in BOXES and not self.boxed and is_box(found), []
        for side in ("top", "bottom", "left", "right") if self.tag in SPACED or box else ("top", "bottom") if self.tag in LISTED else ():
            space, inner = distance(found.get(f"margin-{side}", "")), distance(found.get(f"padding-{side}", "")) or 0
            if space is None and self.tag == "blockquote" and side in ("left", "right"):
                space = QUOTE
            if box:
                space = max(space or 0, BOX) if side in ("top", "bottom") else space
            elif inner and self.tag in SPACED:
                space = inner + (ABOVE.get(self.tag, 0) / size if space is None and side in ("top", "bottom") else space or 0)
            if space is not None:
                space = min(max(space, 0), 4) * size
                if side == "top":
                    self.above = space
                elif side == "bottom":
                    self.below = space
                if side in ("left", "right"):  # the text keeps most of the column, however deep it is
                    space = min(space, max(0.4 * width - self.inset, 0))
                    self.inset += space
                    self.left += space if side == "left" else 0
                (outside if box else css).append(f"margin-{side}: {space:.0f}px")
        if box:  # Qt draws lines only around tables
            self.boxed, self.left, self.below = True, 0, 0
            self.inset += 2 * BOX * size
            self.box = (f'<table border="1" cellspacing="0" cellpadding="{BOX * size:.0f}" width="100%" '
                        f'style="{"; ".join(outside)}"><tr><td>')
        # A block a bit too wide gets narrower, a wide one stays on a line of its own.
        most, wanted = width - BESIDE * size, (distance(found.get("width", "")) or 0) * size
        if self.tag in {*BOXES, "figure", "img"} and found.get("float") in ("left", "right") and not parent.boxed and (
                0 < wanted <= 1.25 * most):
            self.beside, wanted = min(wanted, most), 0
            self.boxed, self.left, self.below, self.inset = True, 0, 0, width
            css = [d for d in css if not d.startswith("margin")]
            self.box = (f'<table border="{int(box)}" cellspacing="0" cellpadding="0" width="{self.beside:.0f}" style="float: {found["float"]}; '
                        f'margin-top: {0.3 * size:.0f}px; margin-bottom: {0.5 * size:.0f}px; '
                        f'margin-{"left" if found["float"] == "right" else "right"}: {1.2 * size:.0f}px"><tr><td>')
        if self.tag == "img" and self.beside:
            value = found.get("width", "")
            if value.endswith("%") and wanted:
                wanted *= self.beside / width
            wanted = min(wanted or self.beside, self.beside)  # an odd number tells the reader to enlarge it, see width_limit
            css.append(f"x-beside: 1; max-width: {round(wanted) // 2 * 2 - bool(value)}px")
        self.indent, value = parent.indent, length(found.get("text-indent", ""), self.scale, self.root)
        if value is not None:
            self.indent = min(value, 4) * size
        if parent.tag == "li":
            self.indent = 0  # Qt would move the bullet too
        if self.tag in ALIGNED and (self.indent or value is not None):
            css.append(f"text-indent: {max(self.indent, -self.left):.0f}px")  # it may hang, but only over the margin
        if self.tag == "hr" and found.get("visibility") == "hidden":
            self.gap = True
        elif self.tag == "hr" and (match := re.fullmatch(r"(\d+\.?\d*)(%|px|em)", found.get("width", ""))):
            self.rule = f"{float(match[1]) * (size if match[2] == 'em' else 1):.0f}{'%' if match[2] == '%' else ''}"
        self.css = "; ".join(css)
        # Qt takes "justify" only from an attribute. Headings would have holes between the words.
        value = {"start": "left", "end": "right"}.get(found.get("text-align"), found.get("text-align"))
        inherited = "left" if self.tag == "th" and parent.align is None else parent.align
        self.align = value if value in ("left", "right", "center", "justify") else "center" if self.tag in ("center", "th") else inherited


def css_index(rules, wanted):
    """{last tag, .class or #id of a selector: [(its parts, weight, declarations)]}. Selectors that need more are left out."""
    index = collections.defaultdict(list)
    for order, (group, body) in enumerate(rules[:10000]):
        kept = [d for d in declarations(body) if d[0] in wanted]
        for selector in group.split(",") if kept else ():
            selector = re.sub(r"(?i)^\s*html\b\s*>?\s*(?=\S)", "", selector)
            words = re.sub(r"\s*([>+])\s*", r" \1 ", selector).split()
            parts = []
            for word in words:
                if word in (">", "+"):
                    parts.append(word)
                    continue
                match = re.fullmatch(r"(\*|[\w-]*)((?:[.#][\w-]+)*)", word)
                if not match:
                    break
                if len(parts) % 2:
                    parts.append(" ")
                names = re.findall(r"[.#][\w-]+", match[2])
                parts.append(("body" if match[1].lower() == "html" else match[1].lower(), [n[1:] for n in names if n[0] == "."],
                              next((n[1:] for n in names if n[0] == "#"), "")))
            else:
                if len(parts) % 2 and all((type(part) is tuple) == (at % 2 == 0) for at, part in enumerate(parts)):
                    weight = (sum(bool(p[2]) for p in parts[::2]), sum(len(p[1]) for p in parts[::2]),
                              sum(p[0] not in ("", "*") for p in parts[::2]), order)
                    tag, classes, name = parts[-1]
                    index["#" + name if name else "." + classes[0] if classes else tag or "*"].append((parts, weight, kept))
    return index


def with_style(attributes, css):
    style = re.search(r"""(?i)(?<![\w:-])style\s*+=\s*+(?:"[^"]*+"|'[^']*+')""", attributes)
    if style:
        return f"{attributes[:style.end() - 1]}; {css}{attributes[style.end() - 1:]}"
    return f' style="{css}"{attributes}'


EPIGRAPH = re.compile(r"""(?i)(?<![\w:-])(?:class|role|epub:type)\s*=\s*["'](?:[^"']*\s)?(?:doc-)?epigraph(?=[\s"'])""")


def epigraphs(text, size):
    """Set quotations at the start of a chapter and signed ones: the signature on the right, close under the words."""
    out, stack, under = [], [], False  # under: right under a heading
    for piece in re.finditer(r"<(/?)([A-Za-z][\w:-]*+)([^<>]*+)>|[^<]++|<", text):
        whole, (end, tag, attributes) = piece[0], piece.groups()
        out.append(whole)
        tag = (tag or "").lower()
        if not tag:
            under = under and not whole.strip()
        elif re.fullmatch("h[1-6]", tag):
            under = bool(end)
        elif tag == "p" and not end:
            for quote in stack:
                quote[3].append(len(out) - 1)
        elif tag in ("blockquote", "div", "section", "aside") and not end and not attributes.endswith("/"):
            stack.append((tag, len(out) - 1, under, []))
            if len(stack) > 50:
                return text  # broken, and slow to go through
        elif end and (at := next((i for i in range(len(stack) - 1, -1, -1) if stack[i][0] == tag), None)) is not None:
            (_, start, headed, lines), marked = stack[at], bool(EPIGRAPH.search(out[stack[at][1]]))
            del stack[at:]
            if not marked and tag != "blockquote":
                continue
            words = {a: clean(plain_text("".join(out[a:b]))) or "" for a, b in zip(lines, (*lines[1:], len(out)))}
            lines = [line for line in lines if words[line]]
            dash = [words[line][0] in "—–―-" for line in lines[-2:]]
            signed = dash == [False, True] and len(words[lines[-1]]) < 150  # more dashes are a conversation
            if not marked and not signed:
                continue
            looks = [(start, f"margin: {(1.5 if headed else 0.8) * size:.0f}px {QUOTE * size:.0f}px 0px")]
            if signed:
                looks += [(lines[-2], "margin-bottom: 0px"), (lines[-1], "margin-top: 0px; text-align: right")]
            if lines:
                looks.append((lines[-1], f"margin-bottom: {0.8 * size:.0f}px"))
            for line, css in looks:
                name = re.match(r"<[\w:-]+", out[line])[0]
                out[line] = f"{name}{with_style(out[line][len(name):-1], css)}>"
    return "".join(out)


def small_capitals(text, style):
    pieces = re.split(r"(&[#\w]{1,10};)", text)  # entities stay as they are
    for at in range(0, len(pieces), 2):
        pieces[at] = "".join(f'<span style="{style}">{run}</span>' if small else run for small, run in (
            (small, "".join(run)) for small, run in itertools.groupby(pieces[at], str.islower)))
    return "".join(pieces)


def placed(text, rules):
    """The text with the sizes of pictures and their places in the line, if the style sheets of the book set any, written into <img>.
    It is a mark of ours, so that Qt places the others as before."""
    wanted = [rule for rule in rules if re.search(r"(?i)(?<![\w-])(?:height|vertical-align)\s*:", rule[1])] if "<img" in text.lower() else []
    if not any(rule[0][-1][0] in ("", "*", "img") for found in css_index(wanted, PLACED - {"width"}).values() for rule in found):
        return text
    return styled(text, rules, 16, PLACED)


def styled(text, rules, size, wanted=STYLES, width=600):
    """The text of a chapter with the wanted styles of the book written into its elements for Qt, without hidden parts.
    size of the text and width of the column are in pixels. Colours and borders of the book are left out."""
    index = css_index(rules, wanted)
    if not index and "style" not in text.lower():
        return text
    parts = [part for found in index.values() for rule in found for part in rule[0][::2]]
    classes, names = {c for part in parts for c in part[1]}, {part[2] for part in parts}
    siblings = any("+" in rule[0] for found in index.values() for rule in found)
    known, out, work = {}, [], 0
    paragraph, tail = 0, ""  # where in out the last <p> begins, and one that goes on after a block inside it
    below = 0  # space under an element that just ended; Qt forgets it, so the next one gets it above
    stack = [[Element(None, None, ""), "", 0, None]]  # element, tag, where it starts in out, the child before
    for piece in re.finditer(r"<(/?)([A-Za-z][\w:-]*+)([^<>]*+)>|[^<]++|<", text):
        whole, (end, tag, attributes) = piece[0], piece.groups()
        if not tag:
            if whole.strip():
                below = 0
            style = wanted is STYLES and stack[-1][0].capitals
            out.append(small_capitals(whole, style) if style else whole)
            continue
        tag = tag.lower()
        if end:
            out.append(whole)
            at = next((i for i in range(len(stack) - 1, 0, -1) if stack[i][1] == tag), 0)
            if at:
                if any(s[0].box for s in stack[at:]):
                    out.append(END_BOX)
                if stack[at][0].breaks and not any(s[0].hidden for s in stack):
                    out[-1] = "</div>"
                    if stack[at - 1][1] == "p":
                        paragraph = len(out)
                        out.append(tail)
                elif tag == "p" and tail and out[paragraph] == tail and not "".join(out[paragraph + 1:-1]).strip():
                    out[paragraph] = out[-1] = ""  # nothing follows the block
                hidden = next((s[2] for s in stack[at:at + 1] if s[0].hidden), None)
                if tag in ("div", "blockquote") and hidden is None:
                    below = max(below, stack[at][0].below)
                del stack[at:]
                if hidden is not None:
                    del out[hidden:]
            continue
        if tag == "p" and stack[-1][1] == "p":  # never closed
            del stack[-1]
        if len(stack) > 200:
            return text  # no real book is so deep
        given = {}
        if len(attributes) < 5000:
            for name, value in re.findall(r"""(?<![\w:-])([\w:-]++)\s*+=\s*+("[^"]*+"|'[^']*+')""", attributes):
                given.setdefault(name.lower(), value[1:-1])
        kinds = given.get("class", "").split()
        kind = "body" if tag == "div" and "x-body" in kinds else tag
        parent, before = stack[-1][0], stack[-1][3] if siblings else None
        key = (parent, before, kind, frozenset(classes.intersection(kinds)), given.get("id") if given.get("id") in names else "",
               given.get("style", ""), given.get("align", "") if tag in ALIGNED else "", given.get("width", "") if tag == "img" else "")
        element = known.get(key)
        if not element:
            element = known[key] = Element(parent, before and Element(parent, None, *before), *key[2:5])
            winners = {"text-align": ((-1,), key[6].lower())} if key[6] else {}
            if key[7]:
                html_width = key[7].strip().lower()
                if re.fullmatch(r"\d+(?:\.\d+)?", html_width):
                    html_width += "px"
                winners["width"] = ((-1,), html_width)
            matching = [r for name in ("*", kind, "#" + key[4], *("." + c for c in key[3])) for r in index.get(name, ())]
            work += len(matching) * len(stack)
            if work > 300_000:
                return text  # made to freeze the reader; real books need a tenth
            matching = [r for r in matching if element.fits(r[0][-1]) and element.matches(r[0])]
            inline = [d for d in declarations(html.unescape(key[5])) if d[0] in wanted]
            for _, weight, found in (*matching, (None, (9999,), inline)):
                for name, value, important in found:
                    if (important, *weight) >= winners.get(name, ((-2,),))[0]:
                        winners[name] = (important, *weight), value
            winners = {name: value for name, (_, value) in winners.items()}
            if wanted is not PLACED:
                element.dress(winners, {d[0] for d in inline}, size, width)
            elif tag == "img" and ("height" in winners or "vertical-align" in winners):
                element.shift = "; ".join(f"{name}: {html.escape(value)}" for name, value in winners.items())
        stack[-1][3] = key[2:5]
        empty = tag in EMPTY or attributes.endswith("/")
        if empty and element.hidden:
            continue
        if not empty:
            stack.append([element, tag, len(out), None])
            if element.box:
                out.append(element.box)
        extra, css = "", element.css
        if below > element.above and tag in ("p", "div", "ul", "ol", "dl", "blockquote"):
            css += f"{'; ' if css else ''}margin-top: {below:.0f}px"
        below = 0
        if element.gap:
            out.append('<p style="margin: 0px">&#160;</p>')  # Qt would leave a dot of a line without width
            continue
        if element.rule:
            attributes = f' width="{element.rule}"' + re.sub(r"""(?i)(?<![\w:-])width\s*+=""", "x-width=", attributes)
        if wanted is STYLES and element.align and tag in ALIGNED:
            attributes = re.sub(r"""(?i)(?<![\w:-])align\s*+=\s*+("[^"]*+"|'[^']*+'|[^\s"'>]++)""", "", attributes)
            justified_heading = element.align == "justify" and re.fullmatch("h[1-6]", tag)
            extra = f' align="{"left" if justified_heading else element.align}"'
        if wanted is STYLES and css:
            attributes = with_style(attributes, css)
        elif wanted is PLACED:
            extra, css = f' x-placed="{element.shift}"' if element.shift else "", ""
        elif element.shift:
            css = element.shift
            attributes = with_style(attributes, css)
        elif wanted is not STYLES:
            css = ""
        if wanted is STYLES and "float" in attributes:
            attributes = re.sub(r"(?i)\bfloat(?=\s*:)", "x-float", attributes)  # Qt would leave no space around it
            extra = extra or " "
        whole = f"<{piece[2]}{extra}{attributes}>" if extra or css or element.rule else whole
        if empty and element.box and not any(s[0].hidden for s in stack):  # a picture, it goes before its paragraph
            around = next((at for at, s in enumerate(stack) if at and s[1] not in BOXES and s[1] not in ("body", "figure")), len(stack))
            out.insert(stack[around][2] if around < len(stack) else len(out), element.box + whole + END_BOX)
            for entry in stack[around:]:
                entry[2] += 1
            continue
        if element.breaks and not any(s[0].hidden for s in stack):
            if parent.tag != "p":
                pass
            elif not "".join(out[paragraph + 1:]).strip() and not re.search(r"(?i)\s(?:id|name)\s*+=", out[paragraph]):
                out[paragraph] = ""  # nothing stands before the block
            else:
                out.append("</p>")
            space = f"margin-top: {0.5 * size:.0f}px; margin-bottom: {0.5 * size:.0f}px"
            whole = f'<div align="{element.align or "left"}"' + with_style(re.sub(r"(?i)(?<![\w:-])align\s*+=", "x-align=", attributes), f"{css}; {space}" if css else space) + ">"
        elif tag == "p":
            paragraph = len(out)
            tail = "<p" + with_style(re.sub(r"(?i)(?<![\w:-])(?:id|name)\s*+=", "x-id=", whole[2:-1]), "text-indent: 0px; margin-top: 0px") + ">"
        out.append(whole)
    if any(s[0].box for s in stack):
        out.append(END_BOX)
    return "".join(out)


def css_fonts(css):
    """[(selector, [font names], url)] of the rules that set a font. Everything else in the style sheet is ignored."""
    found = []
    for selector, body in css_rules(css):
        family = re.search(r"(?i)(?:^|[;\s])font-family\s*:([^;]+)", body)
        if family:
            names = [n.strip().strip("\"'").strip() for n in family[1].split("!")[0].split(",")]
            source = re.search(r"""(?i)url\(\s*["']?([^"')]+)""", body)
            found.append((selector, names, source and source[1].strip()))
    return found


def without_hidden(text, styles=True):
    """Cut out scripts, styles and comments. A single regular expression would take minutes on many that never end."""
    kept, at, endless = [], 0, set()
    pattern = r"(?i)<(?:(script|style)\b|!--)" if styles else r"(?i)<(?:(script)\b|!--)"
    for start in re.finditer(pattern, text):
        kind = (start[1] or "").lower()
        if start.start() < at or kind in endless:
            continue
        end = re.compile(rf"(?i)</{kind}\s*>" if kind else "-->").search(text, start.end())
        if end:
            kept.append(text[at:start.start()])
            at = end.end()
        else:
            endless.add(kind)
    return "".join(kept) + text[at:]


def body_html(text):
    # The body becomes a <div>, so that its class still works in the publisher's font rules.
    text = without_hidden(text)
    if match := re.search(r"(?i)<body\b[^<>]*>", text):
        kind = re.search(r"""(?i)\bclass\s*=\s*["']([\w\s-]*)""", match[0])
        text = (f'<div class="x-body {kind[1] if kind else ""}">' + re.split(r"(?i)</body\s*>", text[match.end():])[0] + "</div>")
    # SVG wrapped cover pages: Qt knows <img> only.
    def image(tag):
        source = re.search(r"""(?i)href\s*=\s*(["'])(.*?)\1""", tag[0])
        return f'<img src="{source[2]}">' if source else tag[0]
    text = re.sub(r"(?i)<image\b[^<>]*>", image, text)
    # Qt does not know the blocks of HTML 5 and would glue them to the text before them.
    text = re.sub(r"(?i)<(?:section|figure|figcaption|article|aside|header|footer|nav)\b[^<>]*(?<!/)>", r"<div>\g<0>", text)
    text = re.sub(r"(?i)</(?:section|figure|figcaption|article|aside|header|footer|nav)\s*>", r"\g<0></div>", text)
    # Qt has no XHTML mode: an empty <a id="x"/> would swallow the text after it.
    return re.sub(r"<(a|span|div|p|i|b|em|strong)\b([^<>]*)/>", r"<\1\2></\1>", text)


# An item of a list written as <div><span>[1]</span><div>text</div></div>, with nothing else in it.
NUMBERED = re.compile(r"""(?ix)<(ol|ul)\b|(<(?:div|li)\b[^<>]*>\s*)
    <(span|div|p)\b([^<>]*)>((?:\s*<(?:a|b|strong|span)\b[^<>]*>)*+\s*(?:\[\d{1,4}\]|\(\d{1,4}\)|\d{1,4}[.)])\s*(?:</(?:a|b|strong|span)>\s*)*?)</\3>\s*
    <(div|p)\b([^<>]*)>((?:[^<]++|<(?!/?(?:div|p|table|ul|ol|dl|li|blockquote|h[1-6])\b))*+)</\6>(?=\s*</(?:div|li)>)""")


def join_numbers(text):
    """Books put the number of a source beside its text by styles that Qt does not know, and it would stand above it."""
    ordered = False

    def span(attributes, inside):
        name = attribute(attributes, "id")
        return f'<span id="{name}">{inside}</span>' if name else f"<span>{inside}</span>"

    def join(m):
        nonlocal ordered
        if m[1]:
            ordered = m[1].lower() == "ol"
            return m[0]
        number, item = m[5].strip(), m[2]
        if ordered and item[1:3].lower() == "li":  # the list numbers it, once is enough
            item = f'<li value="{re.search("[0-9]+", bare(number))[0]}"' + re.sub(r"(?i)\bvalue\s*=", "x-value=", item[3:])
            number = ""
        return f"{item}{span(m[4], number)}{' ' if number else ''}{span(m[7], m[8])}"
    return NUMBERED.sub(join, text)


EQUATION_NUMBER = r"[(\[][A-Z]?\.?\d+(?:[.\-–]\d+)*[a-z]?[)\]]"


def free_equations(text):
    """A table that only puts the number of an equation to the end of its line becomes a paragraph; the reader does the rest."""
    def free(table):
        inside = table[2]
        images = re.findall(r"<img\b[^<>]*>", inside)
        if (len(images) != 1 or not re.search(rf"""src=["'](?:{INLINE_MATH}|{INLINE_SVG}|[^"']+\.svg)""", images[0])
                or len(re.findall(r"(?i)<tr\b", inside)) != 1 or not re.fullmatch(EQUATION_NUMBER, bare(inside))):
            return table[0]
        names = "".join(f'<a id="{name}"></a>' for name in re.findall(r"""(?i)\sid\s*=\s*["']([^"'<>]+)["']""", re.sub(r"<img\b[^<>]*>", "", table[0])))
        return f'<div>{names}<span style="display: block; text-align: center">{images[0]}</span> {bare(inside)}</div>'
    return re.sub(r"(?is)<table\b([^<>]*)>((?:[^<]++|<(?!/?table\b))*+)</table>", free, text)


BLOCK = re.compile(r"(?i)<(/?)(p|div|li|dd|dt|td|th|tr|table|ul|ol|dl|aside|section|blockquote|h[1-6])\b([^<>]*)>")
NOTE_TAGS = r"(?i)<(?!/?(?:p|div|br|i|em|b|strong|cite|sup|sub|ul|ol|li|blockquote|img|center|table|tr|td|th)\b)[^<>]*>"
SOURCE = re.compile(r"biblio|csl-entry|bibitem|bib-?entry|\breferences?\b")  # how books mark an item of the list of sources


def bare(text):
    """The letters of a piece of HTML, without spaces and arrows that lead back."""
    return html.unescape(re.sub(r"<[^<>]*>|\s|&nbsp;|&#160;|[\xa0↩↑⏎↵←\ufe0e]", "", text))


def element_end(text, start):
    """Where the element ends whose opening tag was matched."""
    depth, name = 0, re.match(r"<(\w+)", start[0])[1]
    if name.lower() == "p" and (tag := next((m for m in BLOCK.finditer(text, start.end()) if m[2].lower() == "p" or not m[1]), None)):
        return tag.end() if tag[1] else tag.start()  # some are never closed
    for tag in re.finditer(rf"(?i)<(/?){re.escape(name)}(?![\w:-])[^<>]*>", text[start.start():start.start() + 100_000]):
        depth += -1 if tag[1] else not tag[0].endswith("/>")
        if depth <= 0:
            return start.start() + tag.end()
    return len(text)


def simple_note(text):
    """A piece of a chapter as simple HTML for the bubble. Pictures and formulas keep what they need to be drawn."""
    text = re.sub(r"(?is)<a\b[^<>]*>(?:[\s\[]|<[^<>]*>)*[↩↑⏎↵←]\ufe0e?(?:[\s\]]|<[^<>]*>)*</a>", "", text)
    text = re.sub(r'<span style="display: block; text-align: center">(<img\b[^<>]*>)</span>', r"<center>\1</center>", text)  # inline_formulas
    text = re.sub(r"(?i)<(/?)figcaption\b[^<>]*>", lambda tag: "</div>" if tag[1] else '<div class="caption">', text)
    text = re.sub(r"(?is)(<table\b[^<>]*>)\s*<caption\b[^<>]*>(.{0,2000}?)</caption>", r"<p>\2</p>\1", text)
    text = re.sub(r"(?i)</?(?:li|blockquote)\b[^<>]*>", "", re.sub(NOTE_TAGS, "", re.sub(r"(?i)</dt\s*>", " ", text)))

    def plain(tag):
        if tag[2].lower() == "center":
            return "</span>" if tag[1] else '<span style="display: block; text-align: center">'
        if tag[2].lower() != "img":
            return f'<{tag[1]}{tag[2]}{" class=" + chr(34) + "caption" + chr(34) if CAPTION.search(attribute(tag[3], "class")) else ""}>'
        kept = ((name, attribute(tag[3], name)) for name in ("src", "altimg", "alt", "style", "width", "height"))
        return "<img" + "".join(f' {name}="{value.replace(chr(34), "&quot;")}"' for name, value in kept if value) + "/>"
    return re.sub(r"<(/?)(\w+)([^<>]*)>", plain, text)


def note(book, chapter, url):
    """What a link in the text leads to, when it is better shown in a bubble: (chapter, anchor, simple HTML). None for other links.
    It is a note, an item of the list of sources, an equation, a picture or a table. EPUB 3 marks some of them. Elsewhere the
    target has to begin with the number of the link, be the item with this number in a list, or name the author and the year.
    Contents, numbers of pages in an index and links from the note back to the text get no bubble."""
    place = book.link(chapter, url)
    if not place or not place[1]:
        return None
    text = book.html(chapter)
    wanted = urllib.parse.unquote(url)
    link = next((m for m in re.finditer(r"(?is)<a\b([^<>]*)>(.{0,300}?)</a>", text)
                 if urllib.parse.unquote(html.unescape(attribute(m[1], "href"))) == wanted), None)
    if not link:
        return None
    words = bare(link[2])
    number = re.fullmatch(r"[\[(]?(\d{1,4}|[*†‡§]+)[\])]?[.:]?", words)
    marked = re.search(r"noteref|biblioref", link[1])
    line = max((m.end() for m in BLOCK.finditer(text, 0, link.start())), default=0)
    before = bare(text[line:link.start()])
    raised = "<sup" in link[2] or text.rfind("<sup", line, link.start()) > text.rfind("</sup", line, link.start())
    around = html.unescape(re.sub(r"<[^<>]*>", "", text[max(line, link.start() - 200):link.start()] + link[2]))

    text = book.html(place[0])
    target = next((m for m in re.finditer(r"<(\w+)\b([^<>]*)>", text)
                   if urllib.parse.unquote(place[1]) in (attribute(m[2], "id"), attribute(m[2], "name"))), None)
    if not target:
        return None
    if (marked or number and before) and (found := footnote(text, target, number and number[1], marked, raised)):
        return *place, simple_note(found)
    if found := source(text, target, around, number and before and number[1]) or before and figure(text, target, words):
        return *place, simple_note(found)
    return None


def first_block(text, target):
    """The block that begins at the anchor, or the one that the anchor stands in or before."""
    if start := BLOCK.match(text, target.start()):
        return start
    last = None
    for last in BLOCK.finditer(text, 0, target.start()):
        pass
    start = last if last and not last[1] else next((m for m in BLOCK.finditer(text, target.end()) if not m[1]), None)
    if last and last[1] and start and bare(text[target.end():start.start()]):
        return None
    return start


def footnote(text, target, number, marked, raised):
    start = BLOCK.match(text, target.start())
    if number and raised and (item := re.compile(rf"""(?i)<li\b[^<>]*\bvalue=["']?{re.escape(number)}\b""").search(
            text, max(0, target.start() - 5000), target.end() + 500)):
        start = BLOCK.match(text, item.start())  # in MOBI the anchor can stand behind the item
    elif not start:
        start = first_block(text, target)
    if not start or start[2].lower().startswith("h"):
        return None
    end, found, block = start.end(), "", start
    for _ in range(4):  # the number alone can have a paragraph of its own
        depth = 1
        for tag in BLOCK.finditer(text, end):
            if block[2].lower() == "p" and not tag[1]:  # a paragraph never closed
                end = tag.start()
                break
            depth += 0 if tag[2].lower() != block[2].lower() else -1 if tag[1] else 1
            if not depth:
                end = tag.end()
                break
        else:
            end = len(text)
        found = bare(text[start.start():end])
        following = next((m for m in BLOCK.finditer(text, end) if not m[1]), None)
        if not following or found and (not number or found.strip("[]().:") != number):
            break
        end, block = following.end(), following
        start = following if not found else start
    typed = marked or re.search(r"(?:foot|end|rear)note\b", target[2] + start[3])
    same = number and (re.match(rf"[\[(]?{re.escape(number)}(?!\d)", found) or attribute(start[3], "value") == number)
    if not found or end - start.start() > 20_000 or not (typed or same or raised and start[2].lower() == "li"):
        return None
    # shortcut: only the first paragraph of a note marked by an anchor; the reader offers to go to the whole note.
    return text[start.start():end]


def source(text, target, around, number):
    """The item of the list of sources with the anchor: marked as one, with the same number, or with the same name and year."""
    start = first_block(text, target)
    if not start or start[2].lower() in ("h1", "h2", "h3", "h4", "h5", "h6", "table", "ol", "ul", "dl", "section"):
        return None
    for outer in reversed([m for m in BLOCK.finditer(text, max(0, start.start() - 500), start.start()) if not m[1]][-3:]):
        between = bare(text[outer.end():start.start()]).strip("[]().:")
        if outer[2].lower() in ("li", "div", "tr", "p", "dt") and (
                outer[2].lower() == "li" and not between or number and between == number) and (
                outer[2].lower() == "dt" or element_end(text, outer) > start.start()):
            start = outer  # the anchor stands inside the item, behind its number
            break
    end = element_end(text, start)
    if start[2].lower() == "dt" and (rest := re.compile(r"(?i)\s*<dd\b[^<>]*>").match(text, end)):
        end = element_end(text, rest)
    whole = text[start.start():end]
    if len(whole) > 20_000 or re.search(r"(?i)<h[1-6]\b", whole) or not (found := bare(whole)):
        return None
    if SOURCE.search(target[2] + start[3]):
        return whole
    if number:
        if re.match(rf"[\[(]?{re.escape(number)}(?!\d)", found):
            return whole
        if start[2].lower() == "li" and str(ordinal(text, start)) == number:
            return re.sub(r"^<[^<>]*>(?:\s*<(?:p|div)\b[^<>]*>)?", lambda opening: f"{opening[0]}{number}. ", whole)
    # Dvořák (2019), or (Dvořák 2019); the item begins with the name and has the same year.
    if len(found) < 1500 and (years := re.findall(r"(?<!\d)(?:1[4-9]|20)\d\d(?!\d)", around)) and years[-1] in found:
        names = re.findall(r"[^\W\d_]{2,}", around.rpartition(years[-1])[0])[-8:]
        if any(name[0].isupper() and name.casefold() in found[:40 + len(name)].casefold() for name in names):
            return whole
    return None


def ordinal(text, item):
    """The number that a list gives to its item, 0 in a list without numbers."""
    lists, count = [], 0
    for tag in re.finditer(r"(?i)<(/?)(ol|ul|li)\b([^<>]*)>", text[:item.end()]):
        name = tag[2].lower()
        if name == "li":
            if not tag[1] and lists:
                value = attribute(tag[3], "value")
                lists[-1][1] = int(value) if re.fullmatch(r"\d{1,6}", value) else lists[-1][1] + 1
        elif tag[1]:
            del lists[-1:]
        else:
            first = attribute(tag[3], "start")
            lists.append([name, int(first) - 1 if re.fullmatch(r"\d{1,6}", first) else 0])
    return lists[-1][1] if lists and lists[-1][0] == "ol" else 0


def figure(text, target, words):
    """The equation, picture or table with the anchor, when the link names its number, as "(2.1)" or "Fig. 3".
    A number alone does not count, it can be a page."""
    number = re.fullmatch(r"([^\d()\[\]]{0,15})([(\[]?)([A-Z]?\.?\d{1,3}(?:[.–-]\d{1,3}){0,3}[a-z]?)[)\]]?\.?", words)
    if not number or not (number[1] or number[2] or "." in number[3]):
        return None
    start = target
    if not re.fullmatch(r"(?i)figure|table|div|p|tr|section|aside", target[1]):
        start = first_block(text, target)
    for around in ("figure", "table"):  # the whole of it, when the anchor is inside
        near = [m for m in re.finditer(rf"(?i)<{around}\b[^<>]*>", text[:target.start()])][-1:]
        if near and element_end(text, near[0]) > target.start():
            start = near[0]
            break
    if not start or (end := element_end(text, start)) - start.start() > 20_000:
        return None
    whole = text[start.start():end]
    if re.search(r"(?i)<h[1-6]\b", whole) or not re.search(r"(?i)<(?:img|table)\b", whole):
        return None
    found = bare(whole)
    named = re.search(rf"(?<!\d)(?<!\d\.){re.escape(number[3])}(?!\d|\.\d)", found)
    return whole if len(found) < 3000 and (named or not found) else None


def attribute(attributes, name):
    found = re.search(rf"""(?i)(?<![\w:-]){name}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", attributes)
    return next(filter(None, found.groups()), "") if found else ""


def read_docx(path):
    with zipfile.ZipFile(path) as archive:
        if "docProps/core.xml" not in archive.namelist():
            return {}, None
        core = ET.fromstring(zip_read(archive, "docProps/core.xml", MB))
    values = {local(e): e.text for e in core}
    return {"title": clean(values.get("title")), "author": clean(values.get("creator")),
            "description": plain_text(values.get("description") or values.get("subject")),
            "year": find_year(values.get("created"))}, None


# ── MOBI, AZW, AZW3 ───────────────────────────────────────────────────────

class Mobi:
    """Mobipocket container. Metadata works for all of them, text only for version 6 and older."""

    def __init__(self, path):
        self.file = open(path, "rb")
        try:
            head = self.file.read(78)
            if head[60:68] not in (b"BOOKMOBI", b"TEXtREAd"):
                raise ValueError(QT_TR_NOOP("soubor není kniha MOBI, jen má její příponu"))
            count = struct.unpack_from(">H", head, 76)[0]
            table = self.file.read(count * 8)
            self.offsets = [struct.unpack_from(">L", table, i * 8)[0] for i in range(count)]
            self.offsets.append(os.fstat(self.file.fileno()).st_size)
            self.head = self.record(0)
            self.compression, _, _, self.text_records, _, self.encryption = struct.unpack_from(">HHLHHH", self.head)
            self.is_mobi = self.head[16:20] == b"MOBI"
            self.header_length = self.u32(20) if self.is_mobi else 0
            self.version = self.u32(36) if self.is_mobi else 1
            self.encoding = "utf-8" if self.is_mobi and self.u32(28) == 65001 else "cp1252"
            self.first_image = self.u32(108) if self.is_mobi else None
            self.name = head[:32].split(b"\0")[0].decode("latin-1")
        except BaseException:
            self.close()
            raise

    def close(self):
        self.file.close()

    def u32(self, offset):
        return struct.unpack_from(">L", self.head, offset)[0]

    def record(self, index):
        start, end = self.offsets[index], self.offsets[index + 1]
        if not 0 <= end - start <= 64 * MB:
            raise ValueError(QT_TR_NOOP("soubor je poškozený"))
        self.file.seek(start)
        return self.file.read(end - start)

    def exth(self):
        found = {}
        position = 16 + self.header_length
        if not self.is_mobi or self.head[position:position + 4] != b"EXTH":
            return found
        count = struct.unpack_from(">L", self.head, position + 8)[0]
        position += 12
        for _ in range(count):
            if position + 8 > len(self.head):
                break
            kind, length = struct.unpack_from(">LL", self.head, position)
            if length < 8:
                break
            found.setdefault(kind, []).append(self.head[position + 8:position + length])
            position += length
        return found

    def metadata(self):
        exth = self.exth()
        texts = lambda kind: [clean(html.unescape(v.decode(self.encoding, "replace"))) for v in exth.get(kind, [])]
        first = lambda kind: next(iter(texts(kind)), None)
        title = first(503)
        if not title and self.is_mobi:
            start, length = self.u32(84), self.u32(88)
            title = clean(self.head[start:start + length].decode(self.encoding, "replace"))
        return {"title": title or clean(self.name.replace("_", " ")),
                "author": ", ".join(filter(None, texts(100))) or None,
                "publisher": first(101), "year": find_year(first(106)), "language": first(524),
                "description": plain_text(exth[103][0].decode(self.encoding, "replace")) if 103 in exth else None}

    def cover(self):
        for value in self.exth().get(201, []):
            index = self.first_image + int.from_bytes(value, "big")
            if len(value) == 4 and index < len(self.offsets) - 1:
                return self.record(index)
        return None

    def open_text(self):
        if self.encryption:
            raise Protected
        if self.version >= 8:
            raise ValueError(QT_TR_NOOP("formát AZW3 aplikace neumí zobrazit"))
        flags = struct.unpack_from(">H", self.head, 242)[0] if self.header_length >= 228 else 0
        if self.compression == 1:
            unpack = bytes
        elif self.compression == 2:
            unpack = palmdoc_unpack
        elif self.compression == 17480:
            first, count = self.u32(112), self.u32(116)
            unpack = Huffman([self.record(first + i) for i in range(count)]).unpack
        else:
            raise ValueError(QT_TR_NOOP("neznámý způsob komprese"))
        text, size = [], 0
        for i in range(1, self.text_records + 1):
            text.append(unpack(strip_trailing(self.record(i), flags)))
            size += len(text[-1])
            if size > 64 * MB:
                raise ValueError(QT_TR_NOOP("text knihy je příliš velký"))
        text = b"".join(text)
        # Links are byte offsets into the text; turn the targets into named anchors.
        targets = sorted({int(n) for n in re.findall(rb"""filepos=["']?(\d+)""", text)})
        pieces, last = [], 0
        for target in targets:
            if target <= len(text):
                pieces += [text[last:target], b'<a name="fp%d"></a>' % target]
                last = target
        text = b"".join(pieces + [text[last:]])
        text = re.sub(rb"""filepos=["']?(\d+)["']?""", lambda m: b'href="#fp%d"' % int(m[1]), text)
        text = re.sub(rb"""(?i)(<img\b[^<>]*?)recindex=["']?(\d+)["']?""", rb'\1src="\2"', text)
        parts = re.split(r"(?i)<mbp:pagebreak\b[^<>]*>(?:</mbp:pagebreak>)?", body_html(text.decode(self.encoding, "replace")))
        self.chapters, anchors = [], ""
        for part in parts:
            if re.search(r"(?i)<img\b", part) or plain_text(part):
                self.chapters.append(anchors + part)
                anchors = ""
            else:  # an empty part is left out, but links into it have to lead somewhere: to the next one
                anchors += "".join(re.findall(r'<a name="fp\d+"></a>', part))
        if not self.chapters:
            raise ValueError(QT_TR_NOOP("v knize není žádný čitelný text"))
        self.chapters[-1] += anchors
        self.normal = usual_size(self.chapters)
        # Whether the usual paragraph is indented; a few thousand of them are enough to know.
        widths = [w for w in itertools.islice((attribute(m[1], "width") for part in self.chapters
                                               for m in re.finditer(r"<p\b([^<>]*)>", part)), 3000) if w]
        self.indented = 2 * sum(w[0] in "123456789." for w in widths) > len(widths)

    def unsupported(self):
        """The same as in Epub."""
        exth = self.exth()
        value = lambda kind: exth.get(kind, [b""])[0].decode("latin-1").strip("\0 ").lower()
        # 122 fixed layout, 524 language, 525 writing mode, 527 page progression
        right = value(527) == "rtl" or value(525).endswith("-rl") or value(527) != "ltr" and from_right(value(524))
        return [name for name, found in (("fixed", value(122) == "true"), ("math", any(map(MATH.search, self.chapters))),
                                         ("right", right)) if found]

    def contents(self):
        """MOBI has no reliable list of chapters, so take the first line of each part."""
        entries = []
        for i, chapter in enumerate(self.chapters):
            text = plain_text(chapter)
            line = BLANK_PAGE.sub("", text or tr("Obrázek")).split("\n")[0]
            if line:  # else a blank page and nothing more
                entries.append((line if len(line) <= 60 else line[:59] + "…", i, "", 0))
        return entries

    def html(self, index, normalize=False):
        text = without_blank_note(self.normal[index]) if normalize else mobi_styles(self.chapters[index], self.indented)
        # Raised numbers are small by themselves; made smaller once more they cannot be read.
        return re.sub(r"(?s)<su[pb]>.{0,300}?</su[pb]>", lambda m: re.sub(r"</?(?:small|font)\b[^<>]*>", "", m[0]), text)

    def rules(self, index):
        return []

    def font_rules(self, index):
        return {}, []

    def sizes(self):
        return [len(chapter) for chapter in self.chapters]

    def resource(self, index, url):
        number = int(url) if url.isascii() and url.isdigit() else 0
        record = (self.first_image or 0) + number - 1
        return self.record(record) if number and self.first_image and record < len(self.offsets) - 1 else None

    def link(self, index, url):
        if not re.fullmatch(r"#fp\d+", url):
            return None
        anchor = f'<a name="{url[1:]}">'
        return next(((i, url[1:]) for i, chapter in enumerate(self.chapters) if anchor in chapter), None)


# Books made from a PDF have it at the start of a part, often with the name of the chapter right behind it.
BLANK_NOTE = r"this page (?:is |was )?intentionally left blank\b[\s.]*"
BLANK_PAGE = re.compile(rf"(?i)^(?:\s*{BLANK_NOTE})+")


def without_blank_note(text):
    return re.sub(rf"(?i)(>\s*){BLANK_NOTE}", r"\1", text)


def mobi_styles(text, indented):
    """In MOBI the width of a paragraph is the indent of its first line and the height is the space above it. Write them
    as styles. In a book with indented paragraphs those without a height have no space between them."""
    def size(attributes, name):
        found = re.fullmatch(r"(-?\d*\.?\d+)(em|pt|px|%)?", attribute(attributes, name).lower())
        if not found or found[2] == "%" and float(found[1]):  # parts of a page
            return None
        return found[1] + (found[2] or "px").replace("%", "px")

    def styles(tag):
        name, attributes = tag[1].lower(), tag[2]
        indent, space = size(attributes, "width"), size(attributes, "height")
        if attribute(attributes, "align").lower() in ("center", "right"):
            indent = "0px"  # else the line would not be in the middle
        css = [f"text-indent: {indent}"] if indent else []
        if name == "p" and not space and indented:
            space = "0px"
        if space:
            css.append(f"margin-{'bottom' if tag[3] and name == 'div' else 'top'}: {space}")
            if name == "p":
                css.append("margin-bottom: 0px")
        if name == "blockquote":
            css.append(f"margin-left: {QUOTE}em; margin-right: {QUOTE}em")
        return f"<{tag[1]}{with_style(attributes, '; '.join(css))}>{tag[3] or ''}" if css else tag[0]
    # An empty <div> only makes space; styled() hands it over to what follows.
    return re.sub(r"(?i)<(p|div|blockquote|li|h[1-6])\b([^<>]*)>(\s*</div>)?", styles, text)


def usual_size(chapters):
    """Many books have all their text in <font size="-1"> or the like. Make the size that most of the text has
    the normal one, so that the reader decides how big it is; headings and small print keep theirs."""
    def step(tag):
        size = re.search(r"""(?i)\bsize\s*=\s*["']?\s*([+-]?)(\d)""", tag)
        return size and (int(size[1] + size[2]) if size[1] else int(size[2]) - 3)

    letters = collections.Counter()
    for chapter in chapters:
        open_tags = [0]
        for tag, end, text in re.findall(r"(?i)(<(/?)font\b[^<>]*>)|<[^<>]*>|([^<]+)", chapter):
            if text:
                letters[open_tags[-1]] += len(text.strip())
            elif end:
                del open_tags[max(1, len(open_tags) - 1):]  # a stray end tag must not take the first one
            elif tag:
                size = step(tag)
                open_tags.append(open_tags[-1] if size is None else size)
    usual, count = letters.most_common(1)[0] if letters else (0, 0)
    if not usual or count * 2 <= letters.total():
        return chapters
    between = range(min(usual, 1), max(usual, -1) + 1)

    def normal(tag):
        return re.sub(r"""(?i)\bsize\s*=\s*["']?\s*[+-]?\d+["']?""", 'size="3"', tag[0]) if step(tag[0]) in between else tag[0]
    return [re.sub(r"(?i)<font\b[^<>]*>", normal, chapter) for chapter in chapters]


def strip_trailing(data, flags):
    """Drop the index data some records carry after the text."""
    size = len(data)
    for bit in range(15, 0, -1):
        if flags >> bit & 1:
            value = 0
            for byte in data[max(0, size - 4):size]:
                value = (0 if byte & 0x80 else value) << 7 | byte & 0x7F
            size -= value
    if flags & 1 and size > 0:
        size -= (data[size - 1] & 3) + 1
    return data[:max(0, size)]


def palmdoc_unpack(data):
    out, i = bytearray(), 0
    while i < len(data):
        c = data[i]
        i += 1
        if 1 <= c <= 8:
            out += data[i:i + c]
            i += c
        elif c < 0x80:
            out.append(c)
        elif c >= 0xC0:
            out += bytes((32, c ^ 0x80))
        elif i < len(data):
            pair = c << 8 | data[i]
            i += 1
            distance = pair >> 3 & 0x7FF
            if not 0 < distance <= len(out):
                raise ValueError(QT_TR_NOOP("text knihy je poškozený"))
            for _ in range((pair & 7) + 3):
                out.append(out[-distance])
    return bytes(out)


class Huffman:
    """HUFF/CDIC compression used by some Kindle books."""

    def __init__(self, records):
        huff = records[0]
        if huff[:4] != b"HUFF":
            raise ValueError(QT_TR_NOOP("soubor je poškozený"))
        table1, table2 = struct.unpack_from(">LL", huff, 8)
        self.quick = struct.unpack_from(">256L", huff, table1)
        limits = struct.unpack_from(">64L", huff, table2)
        # Per code length: smallest and largest code, left aligned to 32 bits.
        self.low = [0] + [limits[i * 2] << 31 - i for i in range(32)]
        self.high = [0] + [(limits[i * 2 + 1] + 1 << 31 - i) - 1 for i in range(32)]
        self.phrases = []
        for record in records[1:]:
            if record[:4] != b"CDIC":
                raise ValueError(QT_TR_NOOP("soubor je poškozený"))
            total, bits = struct.unpack_from(">LL", record, 8)
            for i in range(min(1 << min(bits, 16), total - len(self.phrases))):
                start = 16 + struct.unpack_from(">H", record, 16 + i * 2)[0]
                length = struct.unpack_from(">H", record, start)[0]
                self.phrases.append((record[start + 2:start + 2 + (length & 0x7FFF)], bool(length & 0x8000)))

    def unpack(self, data, depth=0):
        if depth > 20:
            raise ValueError(QT_TR_NOOP("soubor je poškozený"))
        bits, left, out, size = int.from_bytes(data + bytes(8), "big"), len(data) * 8, [], 0
        shift = left + 32
        while left > 0:
            code = bits >> shift & 0xFFFFFFFF
            entry = self.quick[code >> 24]
            length = entry & 31
            if not length:
                raise ValueError(QT_TR_NOOP("text knihy je poškozený"))
            if entry & 0x80:
                high = ((entry >> 8) + 1 << 32 - length) - 1
            else:
                while length < 32 and code < self.low[length]:
                    length += 1
                high = self.high[length]
            shift -= length
            left -= length
            if left < 0:
                break
            index = high - code >> 32 - length
            phrase, ready = self.phrases[index]
            if not ready:
                phrase = self.unpack(phrase, depth + 1)
                self.phrases[index] = phrase, True
            out.append(phrase)
            size += len(phrase)
            if size > 16 * MB:
                raise ValueError(QT_TR_NOOP("text knihy je příliš velký"))
        return b"".join(out)


# ── PDF ───────────────────────────────────────────────────────────────────

def read_pdf(path):
    """Runs in the Helper process."""
    import pypdfium2
    document = pypdfium2.PdfDocument(path)
    info = document.get_metadata_dict()
    title = clean(info.get("Title"))
    # Leftovers such as "cover.pdf", "Microsoft Word - x.doc" or a bare ISBN are worse than the file name.
    if title and re.search(r"(?i)\.(pdf|docx?|epub|mobi|indd|qxd)$|^[\d\-_]+$|^untitled$", title):
        title = None
    page = document[0]
    width, height = page.get_size()
    scale = min(COVER_SIZE.width() / width, COVER_SIZE.height() / height)
    bitmap = page.render(scale=scale, rev_byteorder=True)
    formats = {1: QImage.Format.Format_Grayscale8, 3: QImage.Format.Format_RGB888, 4: QImage.Format.Format_RGBX8888}
    pixels = bytes(bitmap.buffer)  # QImage does not copy, keep it alive
    image = QImage(pixels, bitmap.width, bitmap.height, bitmap.stride, formats[bitmap.n_channels])
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(out, "PNG")
    return {"title": title, "author": clean(info.get("Author")), "description": plain_text(info.get("Subject")),
            "year": find_year(info.get("CreationDate"))}, bytes(out.data())


class Helper:
    """Reads PDFs and pictures in a separate process, so that a broken file cannot crash or freeze the app.

    Pictures must not be decoded in the scanning thread: Qt's image loader and Python's global lock then block
    each other when the window draws covers at the same moment, and the app hangs."""

    def __init__(self):
        self.pool = None

    def cover(self, data):
        try:
            return self.run(make_cover, data)
        except ValueError:
            return None

    def run(self, function, argument):
        self.pool = self.pool or concurrent.futures.ProcessPoolExecutor(max_workers=1)
        try:
            return self.pool.submit(function, argument).result(timeout=PDF_TIMEOUT)
        except (TimeoutError, concurrent.futures.BrokenExecutor) as error:
            self.close()
            raise ValueError(QT_TR_NOOP("soubor se nepodařilo přečíst včas")) from error

    def close(self):
        if self.pool:
            self.pool.kill_workers()
            self.pool = None


# ── Any format ────────────────────────────────────────────────────────────

def detect_format(path):
    """Kindle extensions are unreliable (.azw may hold three different formats), so look inside."""
    by_name = EXTENSIONS[os.path.splitext(path)[1].lower()]
    with open(path, "rb") as file:
        head = file.read(68)
    if by_name not in ("mobi", "azw", "azw3", "kfx"):
        return by_name
    if head[:4] == b"CONT" or head[:8] == b"\xeaDRMION\xee":
        return "kfx"
    if head[60:68] == b"BOOKMOBI":
        try:
            book = Mobi(path)
        except (struct.error, IndexError, ValueError):
            return by_name
        book.close()
        return "azw3" if book.version >= 8 else "azw" if by_name in ("azw", "azw3") else "mobi"
    return by_name


def extract(path, fmt, helper):
    """Return (metadata, cover image bytes or None)."""
    if fmt == "pdf":
        return helper.run(read_pdf, path)
    if fmt == "docx":
        return read_docx(path)
    if fmt == "kfx":
        return {}, None
    book = Epub(path) if fmt == "epub" else Mobi(path)
    try:
        meta = book.metadata()
        try:
            cover = book.cover()
        except Exception:  # a broken cover must not cost the book its title
            cover = None
        return meta, cover
    finally:
        book.close()


def open_book(path, fmt):
    book = Epub(path) if fmt == "epub" else Mobi(path)
    try:
        book.open_text()
    except BaseException:
        book.close()
        raise
    return book


# ── Catalog ───────────────────────────────────────────────────────────────

SCHEMA = """
create table if not exists settings(key text primary key, value text not null);
create table if not exists books(
    id integer primary key, title text, author text, series text, series_index real, publisher text,
    year integer, language text, description text,
    title_locked integer not null default 0, author_locked integer not null default 0,
    rating integer not null default 0, status text not null default 'unread', notes text not null default '',
    added text not null default current_timestamp);
create table if not exists files(
    id integer primary key, book_id integer not null references books(id) on delete cascade,
    path text not null unique, format text not null, size integer not null, mtime integer not null,
    meta text not null default '{}', cover integer not null default 0,
    missing integer not null default 0, error text,
    folder_key text not null, name_key text not null, meta_key text);  -- for matching formats of one book
create table if not exists places(  -- where reading stopped; position counts characters, so text size does not matter
    file_id integer primary key references files(id) on delete cascade,
    chapter integer not null, position integer not null, updated real not null,
    progress real);  -- part of the book already read, 0 to 1
create table if not exists folder_covers(  -- cover.jpg or cover.png lying next to a book
    id integer primary key, folder text not null unique, stamp text not null, usable integer not null);
create index if not exists files_book on files(book_id);
create index if not exists files_folder_name on files(folder_key, name_key);
create index if not exists files_folder_meta on files(folder_key, meta_key);
"""


def prepare(folder):
    """Check the database once at start-up, back it up or restore it. Returns a warning or None."""
    folder = pathlib.Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    database, backup = folder / "books.db", folder / "books.bak.db"
    warning = None
    if database.exists() and not healthy(database):
        damaged = folder / f"books.damaged-{datetime.datetime.now():%Y%m%d-%H%M%S}.db"
        set_aside(database, damaged)
        warning = tr("Databáze byla poškozená. Odložena jako {}.").format(damaged.name)
    if not database.exists() and backup.exists() and healthy(backup):
        # A leftover journal of the old database must never be replayed into the restored one.
        set_aside(database, folder / f"books.leftover-{datetime.datetime.now():%Y%m%d-%H%M%S}.db")
        copy_database(backup, database)
        warning = (warning or tr("Databáze chyběla.")) + " " + tr("Katalog je obnovený z poslední zálohy.")
    elif database.exists():
        partial = folder / "books.bak.tmp"
        partial.unlink(missing_ok=True)
        copy_database(database, partial)
        partial.replace(backup)
    return warning


def set_aside(database, target):
    for suffix in ("", "-wal", "-shm"):
        source = pathlib.Path(f"{database}{suffix}")
        if source.exists():
            source.replace(f"{target}{suffix}")


def healthy(path):
    connection = sqlite3.connect(path, timeout=10)
    try:
        connection.execute("select 1 from books limit 1")  # an empty file passes the check below
        return connection.execute("pragma quick_check").fetchone()[0] == "ok"
    except sqlite3.OperationalError as error:
        if any(word in str(error).lower() for word in ("locked", "busy")):
            raise
        return False
    except sqlite3.DatabaseError:
        return False
    finally:
        connection.close()


def copy_database(source, target):
    a, b = sqlite3.connect(source), sqlite3.connect(target)
    try:
        a.backup(b)
    finally:
        a.close()
        b.close()


def set_categories(books, levels):
    """Add "category", the part of the folder path worth showing in the folder tree.

    levels > 0: that many folder levels. 0: everything except folders made for a single book."""
    counts, parents = {}, set()
    for book in books:
        counts[book["folder"]] = counts.get(book["folder"], 0) + 1
        parent = os.path.dirname(book["folder"])
        while parent and parent not in parents:
            parents.add(parent)
            parent = os.path.dirname(parent)
    for book in books:
        folder = book["folder"]
        if levels:
            folder = os.sep.join(folder.split(os.sep)[:levels])
        elif counts[folder] == 1 and folder not in parents:
            folder = os.path.dirname(folder)
        book["category"] = folder


class Catalog:
    """One instance per thread; SQLite handles the locking between them."""

    def __init__(self, folder):
        self.folder = pathlib.Path(folder)
        self.covers = self.folder / "covers"
        self.covers.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.folder / "books.db", timeout=20)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma foreign_keys = on")
        self.db.execute("pragma journal_mode = wal")
        self.db.executescript(SCHEMA)
        if "progress" not in [column["name"] for column in self.db.execute("pragma table_info(places)")]:
            self.db.execute("alter table places add column progress real")  # catalogs made before it existed

    def close(self):
        self.db.close()

    def get(self, key, default=None):
        row = self.db.execute("select value from settings where key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.db:
            self.db.execute("insert or replace into settings values (?, ?)", (key, json.dumps(value)))

    # ── Reading ──
    def in_library(self, path):
        parts = parts_below(path, self.get("library") or "\0")
        return self.visible(parts) if parts else False

    def visible(self, parts):
        excluded = {name.strip(" \\/").casefold() for name in self.get("excluded", [])}
        return not any(p.startswith(".") or p.casefold() in excluded for p in parts[:-1])

    def books(self):
        """Books with at least one file (present or missing) in the current library."""
        root = self.get("library") or ""
        files = {}
        checked = {}  # folder -> is it in the library
        owners = {}  # folder -> books that have a file there
        pictures = {r["folder"]: r for r in self.db.execute("select * from folder_covers where usable")}
        for row in self.db.execute("select * from files"):
            folder = os.path.dirname(row["path"])
            if folder not in checked:
                checked[folder] = self.in_library(row["path"])
            if checked[folder]:
                files.setdefault(row["book_id"], []).append(dict(row))
                if not row["missing"]:
                    owners.setdefault(os.path.normcase(folder), set()).add(row["book_id"])
        progress = {row[0]: row[1] for row in self.db.execute(  # the file read last wins
            "select book_id, progress from places join files on files.id = file_id order by updated")}
        books = []
        for row in self.db.execute("select * from books"):
            if row["id"] not in files:
                continue
            book = dict(row)
            book["progress"] = progress.get(row["id"]) if row["status"] == "reading" else None
            if not book["author_locked"]:
                book["author"] = natural_author(book["author"])
            if not 1400 <= (book["year"] or 0) <= datetime.date.today().year + 1:
                book["year"] = None  # converters write year 101 when they do not know it
            book["files"] = sorted(files[row["id"]], key=lambda f: (f["missing"], ORDER.index(f["format"])))
            first = book["files"][0]
            book["folder"] = os.sep.join(parts_below(first["path"], root)[:-1])
            present = [f for f in book["files"] if not f["missing"]] or book["files"]  # a book with no file left keeps its labels
            book["formats"] = list(dict.fromkeys(f["format"] for f in present))
            book["size"] = sum(f["size"] for f in present)
            book["missing"] = bool(first["missing"])
            cover = next((f for f in book["files"] if f["cover"]), None)
            book["cover"] = str(self.covers / f"{cover['id']}.jpg") if cover else None
            book["cover_key"] = f"{cover['id']}-{cover['mtime']}" if cover else None
            # A picture put next to the book wins over the one inside it, unless several books share the folder.
            folder = os.path.normcase(os.path.dirname(first["path"]))
            if folder in pictures and len(owners.get(folder, ())) <= 1:
                picture = pictures[folder]
                book["cover"] = str(self.covers / f"folder-{picture['id']}.jpg")
                book["cover_key"] = f"folder-{picture['id']}-{picture['stamp']}"
            books.append(book)
        set_categories(books, self.get("levels", 0))
        return books

    def places(self, book_id):
        """{file id: (chapter, position)}, the file read last comes first."""
        return {row[0]: (row[1], row[2]) for row in self.db.execute(
            "select file_id, chapter, position from places join files on files.id = file_id where book_id = ? "
            "order by updated desc", (book_id,))}

    def count_read(self):
        return self.db.execute("select count(*) from books where status = 'read' and id in (select book_id from files)").fetchone()[0]

    # ── Editing ──
    def set_place(self, file_id, chapter, position, progress=None):
        with self.db:
            if chapter or position:
                # The file may have been removed from the catalog while it was open.
                self.db.execute("insert or replace into places(file_id, chapter, position, updated, progress) "
                                "select id, ?, ?, ?, ? from files where id = ?",
                                (chapter, position, time.time(), progress, file_id))
            else:
                self.db.execute("delete from places where file_id = ?", (file_id,))

    def update(self, *book_ids, **values):
        """Change rating, status, notes, title or author. An empty title or author goes back to the file's own."""
        if not values.keys() <= {"rating", "status", "notes", "title", "author"}:
            raise ValueError("unknown field")
        with self.db:
            for book_id in book_ids:
                for key, value in values.items():
                    self.db.execute(f"update books set {key} = ? where id = ?", (value, book_id))
                    if key in ("title", "author"):
                        self.db.execute(f"update books set {key}_locked = ? where id = ?", (bool(value), book_id))
                if "title" in values or "author" in values:
                    self._refresh(book_id)

    def forget_files(self, file_ids):
        """Drop files from the catalog. A book goes with its last file."""
        with self.db:
            for file_id in file_ids:
                row = self.db.execute("delete from files where id = ? returning book_id", (file_id,)).fetchone()
                if row and self.db.execute("select 1 from files where book_id = ?", (row[0],)).fetchone():
                    self._refresh(row[0])
                elif row:
                    self.db.execute("delete from books where id = ?", (row[0],))
        for file_id in file_ids:
            (self.covers / f"{file_id}.jpg").unlink(missing_ok=True)

    def _known_authors(self):
        """{words of the name: author} as the files themselves say, not guessed from their names."""
        return {name_words(row[0]): row[0] for row in self.db.execute(
            "select distinct json_extract(meta, '$.author') from files where json_extract(meta, '$.author') is not null")}

    def _refresh(self, book_id, known=None):
        """Recompute a book's metadata from its files, best format first."""
        rows = self.db.execute("select * from files where book_id = ?", (book_id,)).fetchall()
        rows.sort(key=lambda r: (r["missing"], ORDER.index(r["format"])))
        metas = [json.loads(r["meta"]) for r in rows]
        merged = {f: next((m[f] for m in metas if m.get(f)), None) for f in FIELDS}
        title, author = parse_filename(pathlib.Path(rows[0]["path"]).stem)
        if author and not (merged["title"] and merged["author"]):
            known = self._known_authors() if known is None else known
            if name_words(title) in known:  # "author - title" and not the other way round
                title, author = author, known[name_words(title)]
        merged["title"] = merged["title"] or title
        merged["author"] = merged["author"] or author
        assignments = ", ".join(f"{f} = case when {f}_locked then {f} else :{f} end" if f in ("title", "author")
                                else f"{f} = :{f}" for f in FIELDS)
        self.db.execute(f"update books set {assignments} where id = :id", {**merged, "id": book_id})

    # ── Scanning ──
    def walk(self):
        root = self.get("library")
        if not root or not os.path.isdir(root):
            raise LibraryUnavailable(root or "")
        found, folders, unreadable, pictures = {}, [], [], {}
        for folder, subfolders, names in os.walk(root, onerror=lambda e: unreadable.append(e.filename)):
            inner = parts_below(folder, root) or []
            subfolders[:] = [s for s in subfolders if self.visible([*inner, s, ""])]
            folders.append(folder)
            picture = next((n for wanted in COVER_NAMES for n in names if n.lower() == wanted), None)
            pictures[os.path.normcase(os.path.normpath(folder))] = picture and os.path.join(folder, picture)
            for name in names:
                if os.path.splitext(name)[1].lower() in EXTENSIONS:
                    path = os.path.normpath(os.path.join(folder, name))
                    found[os.path.normcase(path)] = path
        return found, folders, unreadable, pictures

    def scan(self, progress=lambda done, total: None, cancelled=lambda: False, force=()):
        """Bring the catalog up to date. Never deletes a book: files that are gone are only marked."""
        found, folders, unreadable, pictures = self.walk()
        # Scanned data can be read again, so do not wait for the disk after every book. User edits do wait.
        self.db.execute("pragma synchronous = normal")
        result = {"added": 0, "updated": 0, "missing": 0, "changed": set(), "busy": [], "folders": folders, "unreadable": unreadable}
        missing_now = set()
        rows = {os.path.normcase(r["path"]): r for r in self.db.execute("select * from files")}
        with self.db:
            for key, row in rows.items():
                if key in found:
                    if row["missing"] or row["path"] != found[key]:
                        self.db.execute("update files set missing = 0, path = ? where id = ?", (found[key], row["id"]))
                elif (not row["missing"] and self.in_library(row["path"])
                        and not any(parts_below(row["path"], folder) for folder in unreadable)):
                    self.db.execute("update files set missing = 1 where id = ?", (row["id"],))
                    missing_now.add(row["id"])

        todo, new = [], {}
        for key, path in found.items():
            try:
                stat = os.stat(path)
            except OSError:
                result["busy"].append(path)
                continue
            row = rows.get(key)
            if row is None:
                new.setdefault(self._identity(path, stat.st_size, stat.st_mtime_ns), []).append((path, stat))
            elif row["id"] in force or (row["size"], row["mtime"]) != (stat.st_size, stat.st_mtime_ns):
                todo.append((path, stat, row["id"]))
        result["missing"] = len(missing_now - self._follow_renames(new))
        todo += [(path, stat, None) for group in new.values() for path, stat in group]
        # Better formats first, so that grouping does not depend on file names.
        todo.sort(key=lambda t: (ORDER.index(EXTENSIONS[os.path.splitext(t[0])[1].lower()]), t[0].casefold()))

        helper = Helper()
        try:
            for done, (path, stat, file_id) in enumerate(todo):
                if cancelled():
                    break
                progress(done, len(todo))
                try:
                    fmt = detect_format(path)
                except OSError:  # still being copied, or locked by another program
                    result["busy"].append(path)
                    continue
                meta, cover, error = {}, None, None
                try:
                    meta, cover = extract(path, fmt, helper)
                    cover = helper.cover(cover) if cover else None
                except Exception as problem:
                    error = f"{type(problem).__name__}: {problem}"
                self._store(path, stat, file_id, fmt, meta, cover, error)
                result["updated" if file_id else "added"] += 1
                if file_id:
                    result["changed"].add(file_id)
            self._folder_covers(pictures, cancelled, helper)
            result["updated"] += self._guess_again()
        finally:
            helper.close()
        return result

    def _guess_again(self):
        """Names guessed from file names can be put right by authors that were read later. Returns the number of changes."""
        names = lambda: {row[0]: tuple(row) for row in self.db.execute(
            "select id, title, author from books where id in (select book_id from files "
            "where json_extract(meta, '$.title') is null or json_extract(meta, '$.author') is null)")}
        before, known = names(), self._known_authors()
        with self.db:
            for book_id in before:
                self._refresh(book_id, known)
        return len(set(names().values()) - set(before.values()))

    def _folder_covers(self, pictures, cancelled, helper):
        """pictures: every folder that was read -> its cover picture or None."""
        known = {r["folder"]: r for r in self.db.execute("select * from folder_covers")}
        for folder, path in pictures.items():
            if cancelled():
                return
            row = known.get(folder)
            if path is None:
                if row:
                    with self.db:
                        self.db.execute("delete from folder_covers where id = ?", (row["id"],))
                    (self.covers / f"folder-{row['id']}.jpg").unlink(missing_ok=True)
                continue
            try:
                stat = os.stat(path)
                stamp = f"{stat.st_size}-{stat.st_mtime_ns}"
                if row and row["stamp"] == stamp:
                    continue
                image = helper.cover(pathlib.Path(path).read_bytes()) if stat.st_size <= MAX_COVER else None
            except OSError:  # still being copied; the next scan tries again
                continue
            with self.db:
                number = self.db.execute("insert into folder_covers(folder, stamp, usable) values (?, ?, ?) on conflict(folder) "
                                         "do update set stamp = excluded.stamp, usable = excluded.usable returning id",
                                         (folder, stamp, bool(image))).fetchone()[0]
                target = self.covers / f"folder-{number}.jpg"
                if image:
                    target.write_bytes(image)
                else:
                    target.unlink(missing_ok=True)

    @staticmethod
    def _identity(path, size, mtime):
        return size, mtime, os.path.splitext(path)[1].lower()

    def _follow_renames(self, new):
        """Give a moved or renamed file its old record back. Ambiguous cases are left alone."""
        lost = {}
        for row in self.db.execute("select * from files"):
            key = self._identity(row["path"], row["size"], row["mtime"])
            if key in new and (row["missing"] or not self.in_library(row["path"]) and not os.path.exists(row["path"])):
                lost.setdefault(key, []).append(row)
        moved = set()
        with self.db:
            for key, rows in lost.items():
                if len(rows) == 1 and len(new[key]) == 1 and key[0]:
                    path = new.pop(key)[0][0]
                    self.db.execute("update files set path = ?, folder_key = ?, name_key = ?, missing = 0 where id = ?",
                                    (path, *path_keys(path), rows[0]["id"]))
                    self._refresh(rows[0]["book_id"])
                    moved.add(rows[0]["id"])
        return moved

    def _find_book(self, fmt, folder_key, name_key, meta_key):
        """The one book in the same folder that this file is another format of, or None."""
        for column, key in (("name_key", name_key), ("meta_key", meta_key)):
            rows = self.db.execute(f"""select distinct book_id from files f where folder_key = ? and {column} = ?
                and not exists (select 1 from files where book_id = f.book_id and format = ?) limit 2""",
                                   (folder_key, key, fmt)).fetchall()
            if len(rows) == 1:
                return rows[0][0]
        return None

    def _store(self, path, stat, file_id, fmt, meta, cover, error):
        keys = (*path_keys(path), meta_key(meta))
        values = (path, fmt, stat.st_size, stat.st_mtime_ns, json.dumps(meta, ensure_ascii=False), bool(cover), error, *keys)
        with self.db:
            if file_id:
                row = self.db.execute("update files set path = ?, format = ?, size = ?, mtime = ?, meta = ?, cover = ?, "
                                          "error = ?, folder_key = ?, name_key = ?, meta_key = ?, missing = 0 "
                                          "where id = ? returning book_id", (*values, file_id)).fetchone()
                if not row:  # removed from the catalog while it was being read
                    return
                book_id = row[0]
            else:
                book_id = self._find_book(fmt, *keys) or self.db.execute("insert into books default values").lastrowid
                file_id = self.db.execute("insert into files(path, format, size, mtime, meta, cover, error, folder_key, "
                                          "name_key, meta_key, book_id) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (*values, book_id)).lastrowid
            target = self.covers / f"{file_id}.jpg"
            if cover:
                target.write_bytes(cover)
            else:
                target.unlink(missing_ok=True)
            self._refresh(book_id)

    # ── Export ──
    def export_csv(self, path):
        # A title starting with = would run as a formula in Excel.
        safe = lambda v: "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\International") as key:
                separator = winreg.QueryValueEx(key, "sList")[0]  # Excel splits columns by it, Czech has a semicolon
        except OSError:
            separator = ","
        with open(path, "w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file, delimiter=separator if len(separator) == 1 else ",")
            writer.writerow([tr("Název"), tr("Autor"), tr("Série"), tr("Díl"), tr("Rok"), tr("Vydavatel"), tr("Formáty"), tr("Složka"),
                             tr("Velikost (B)"), tr("Hodnocení"), tr("Stav"), tr("Poznámka"), tr("Soubory")])
            for b in self.books():
                writer.writerow(map(safe, [b["title"], b["author"], b["series"], b["series_index"], b["year"], b["publisher"],
                                           ", ".join(b["formats"]), b["folder"], b["size"], b["rating"], b["status"], b["notes"],
                                           " | ".join(f["path"] for f in b["files"])]))

    def export_json(self, path):
        keys = [*FIELDS, "rating", "status", "notes", "added", "folder", "formats", "missing"]
        data = [{**{k: b[k] for k in keys}, "files": [{k: f[k] for k in ("path", "format", "size")} for f in b["files"]]}
                for b in self.books()]
        with open(path, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)


def data_folder():
    return pathlib.Path(os.environ["APPDATA"]) / "BookCatalog"


if __name__ == "__main__":
    sys.exit("Spusťte book-catalog.pyw.")
