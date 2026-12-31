"""Formulas written in MathML, drawn by ziamath as SVG. Nothing here knows about books or windows."""
import functools
import html
import re
import xml.etree.ElementTree as ET

SIZE = 40  # of the letters in the drawing, in its own units
X_HEIGHT = 0.467  # height of x in the font of the formulas, in multiples of the size
MOST = 3000  # elements; a page of a real book has fewer
DEEPEST = 60
TOKENS = {"mi", "mn", "mo", "mtext", "ms"}
# Elements drawn as they should be, with how many children they need, None for any number.
KNOWN = {"math": None, "mrow": None, "mstyle": None, "mi": 0, "mn": 0, "mo": 0, "mtext": 0, "ms": 0, "mspace": 0, "mphantom": None,
         "mpadded": None, "merror": None, "mfrac": 2, "msqrt": None, "mroot": 2, "msub": 2, "msup": 2, "msubsup": 3, "munder": 2,
         "mover": 2, "munderover": 3, "mmultiscripts": None, "mprescripts": 0, "none": None, "mfenced": None, "menclose": None,
         "mtable": None, "mtr": None, "mtd": None}
OTHER = {"semantics", "annotation", "annotation-xml", "maction", "mlabeledtr"}  # turned into the ones above
FORGET = {"mathcolor", "color", "mathbackground", "background", "style", "class", "id", "href", "xref", "mathsize", "fontsize", "fontfamily"}
STRETCHY = re.compile(r"[^\w\s+\-−=,.;:<>≤≥·×!'′]")  # signs that can grow with what stands next to them; a few more do no harm
TAG = re.compile(r"<(?:[\w.-]+:)?([A-Za-z][\w.-]*)")


def known(markup):
    """Whether everything in a formula can be drawn. Quick, because all the formulas of a book are asked about."""
    markup = re.sub(r"(?i)<(?:[\w.-]+:)?annotation\b[^<>]*>[^<>]*</[^<>]*>", "", markup)
    if re.search(r"(?i)<(?:[\w.-]+:)?annotation-xml\b", markup):
        try:
            markup = ET.tostring(tidy(parse(markup)), encoding="unicode")
        except (ValueError, ET.ParseError):
            return False
    return all(tag.lower() in KNOWN or tag.lower() in OTHER for tag in TAG.findall(markup))


def parse(markup):
    """The formula cut out of a book as a tree. The book can declare its prefixes and entities elsewhere."""
    markup = re.sub(r"(</?)(?:[\w.-]+:)?([A-Za-z][\w.-]*)", lambda tag: tag[1] + tag[2].lower(), markup)
    markup = re.sub(r"\s(?:xmlns(?::[\w.-]+)?|[\w.-]+:[\w.-]+)\s*=\s*(?:\"[^\"<>]*\"|'[^'<>]*')", "", markup)
    markup = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\w+);)\w+;", lambda entity: html.escape(html.unescape(entity[0])), markup)
    return ET.fromstring(re.sub(r"&(?!#?\w+;)", "&amp;", markup))


def tidy(old, depth=0):
    """A simpler tree that draws the same: only the shown form of the formula, without colours and needless rows."""
    if depth > DEEPEST:
        raise ValueError("the formula is too deep")
    tag, children = old.tag, list(old)
    if tag in ("semantics", "maction"):  # the shown form comes first, others are for programs or a click
        shown = next((child for child in children if child.tag in KNOWN or child.tag in OTHER - {"annotation", "annotation-xml"}), None)
        if shown is None:
            shown = next((child for child in children if child.tag == "annotation-xml" and "resentation" in child.get("encoding", "")), None)
        if shown is None:
            raise ValueError("the formula has no form to show")
        return tidy(shown, depth + 1)
    if tag == "mlabeledtr":  # the label comes first and belongs to the end of the line
        tag, children = "mtr", [*children[1:], *children[:1]]
    elif tag == "annotation-xml":
        tag = "mrow"
    if tag not in KNOWN:
        raise ValueError(f"unknown <{tag}>")
    if tag not in TOKENS and "".join(filter(None, [old.text, *(child.tail for child in children)])).strip():
        raise ValueError("a text outside the parts of the formula would be lost")
    new = ET.Element(tag, {name: value for name, value in old.attrib.items() if name not in FORGET and name != "linebreak"})
    if tag in TOKENS:
        new.text = " ".join("".join(old.itertext()).split())  # some books put <span> or <sub> into the text
        if tag == "mtext" and new.text:  # the spaces around a word in a formula count
            new.text = re.match(r"\s?", old.text or "")[0].replace("\n", " ").replace(" ", "\xa0") + new.text
            new.text += "\xa0" if "".join(old.itertext())[-1:].isspace() else ""
        elif tag == "mo" and new.text == "-":
            new.text = "\u2212"  # books write a minus as a hyphen
        return new
    if tag == "mstyle" and not new.attrib:
        tag = new.tag = "mrow"
    for child in children:
        child = tidy(child, depth + 1)
        plain = child.tag == "mrow" and not child.attrib
        if plain:  # the space around a sign depends on its place in the row
            for place, part in enumerate(child):
                if part.tag == "mo":
                    part.attrib.setdefault("form", "none" if len(child) == 1 else "prefix" if not place else
                                           "postfix" if place == len(child) - 1 else "infix")
        if plain and len(child) == 1:
            child = child[0]
        elif plain and tag in ("math", "mrow", "mtd", "mstyle") and not any(part.tag == "mo" and grows(part) for part in child):
            new.extend(child)
            continue
        if tag in ("mover", "munder", "munderover") and len(new) and child.tag == "mo":  # an accent brings no space around it
            child.attrib.update(lspace="0", rspace="0")
            if tag == "mover" and child.text in ("\xaf", "\u203e") and len(new[0]):
                child.text = "\u2015"  # ziamath draws this one as a line over the whole part, others as a short sign
        new.append(child)
    if tag in ("math", "mrow", "mtd", "mstyle", "none") and not len(new):
        ET.SubElement(new, "mspace", width="0em")  # ziamath gives an empty place an endless size
    if tag == "mstyle" and len(new) > 1:  # ziamath takes the element away, so its parts have to stay together
        row = ET.Element("mrow")
        row.extend(new)
        new[:] = [row]
    if KNOWN[tag] is not None and len(new) != KNOWN[tag]:
        raise ValueError(f"<{tag}> has {len(new)} parts")
    return new


def grows(sign):
    return bool(STRETCHY.search(sign.text or "")) or sign.get("stretchy") == "true"


@functools.cache
def painter():
    """ziamath, loaded when the first formula is needed."""
    import ziamath
    from ziamath.nodes.mrow import Mrow
    ziamath.config.svg2 = False
    measure = Mrow._get_height_nostretch

    def quicker(self, line, **options):
        # It builds each row twice, to find how tall its brackets are, so rows in rows took twice as long with each level.
        # The height is not needed without brackets, nor while a row around this one is being measured.
        if options.get("nostretch") or not any(grows(sign) for part in line for sign in part.iter("mo")):
            return 0, 0
        return measure(self, line, **options)
    Mrow._get_height_nostretch = quicker
    return ziamath


def draw(markup, block=False):
    """(SVG, width, height, depth under the line) of a formula, all in multiples of the size of the text.
    Raises an exception when it cannot be drawn."""
    formula = tidy(parse(markup))
    if sum(1 for _ in formula.iter()) > MOST:
        raise ValueError("the formula is too long")
    if not "".join(formula.itertext()).strip():
        raise ValueError("the formula is empty")
    formula.attrib.setdefault("displaystyle", "true" if block else "false")  # smaller fractions and sums in a line of text
    svg = painter().Math(formula, size=SIZE, margin=1).svgxml()
    left, top, width, height = map(float, svg.get("viewBox").split())
    if not (0 < width < 1000 * SIZE and 0 < height < 1000 * SIZE):
        raise ValueError("the formula has no size")
    return ET.tostring(svg), width / SIZE, height / SIZE, (top + height) / SIZE
