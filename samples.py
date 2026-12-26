"""A book with every element the reader lays out, and pictures of how the reader shows it. No window appears.

    python samples.py before "C:\\Books\\a.epub#8,13"
    ... change the reader ...
    python samples.py after --against before "C:\\Books\\a.epub#8,13"

Behind # are the sections to show, counted from 1 like in the reader. The sample is shown whole, a book only from
the top of the section. Add --normalize to see them with Normalize on. Changed pages are saved with the old one on the left."""
import argparse
import pathlib
import tempfile
import time
import zipfile

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QObject, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

LONG = ("Loď se pomalu blížila k ostrovu a nad mořem visela mlha. Kapitán mlčel, posádka také; jen plachty se občas "
        "pohnuly ve slabém větru. Nikdo z nás nevěděl, co nás na břehu čeká. ")

CSS = """
body { font-family: serif; margin: 5%; }
h1, h2 { text-align: center; }
p { margin: 0; text-indent: 1.2em; text-align: justify; }
p.first, h2 + p { text-indent: 0; }
.gaps p { text-indent: 0; margin: 0 0 1em 0; }
.motto { text-align: center; font-style: italic; margin: 1em 0; text-indent: 0; }
.sign { text-align: right; text-indent: 0; }
.slanted { font-style: italic; } .heavy { font-weight: bold; } .upright { font-style: normal; }
.caps { font-variant: small-caps; } .upper { text-transform: uppercase; } .spaced { letter-spacing: .2em; }
.larger { font-size: 1.4em; } .smaller { font-size: 80%; } .smaller .smaller { font-size: 80%; }
.quote { margin: 1em 2em; }
hr.wide { width: 60%; } hr.blank { visibility: hidden; }
.verse p { text-indent: -1.5em; margin-left: 3em; text-align: left; }
ol.roman { list-style-type: upper-roman; } ol.letters { list-style-type: lower-alpha; } ul.plain { list-style-type: none; }
table.lines { border-collapse: collapse; } table.lines td, table.lines th { border: 1px solid black; padding: 4px; }
td.number { text-align: right; }
.box { border: 1px solid #888; padding: 1em; margin: 1em 0; background-color: #eee; }
.left { float: left; width: 30%; margin-right: 1em; } .right { float: right; width: 30%; margin-left: 1em; }
.side { float: right; width: 45%; } .side img { width: 100%; } .broad { width: 70%; } .note { font-size: .8em; text-indent: 0; }
.full img { width: 100%; } .full figcaption { font-weight: bold; font-size: .8em; text-align: center; }
.drop:first-letter { font-size: 3em; float: left; }
.hidden { display: none; }
.dark { color: black; background-color: white; }
.tiny { font-size: 30%; } .outside { margin-left: -20em; } .far { margin-left: 60em; }
"""

# (name, html); the name is a heading in the book, so that a test and a person find the element.
PARTS = [
    ("Nadpisy", "<h1>Nadpis první úrovně</h1><h2>Nadpis druhé úrovně, který je tak dlouhý, že se na jeden řádek nevejde</h2>"
                "<h3>Nadpis třetí úrovně</h3><h4>Nadpis čtvrté úrovně</h4><h5>Pátá</h5><h6>Šestá</h6>"),
    ("Odstavce s odsazením", f'<p class="first">První. {LONG}</p><p>Druhý. {LONG}</p><p>Třetí. {LONG}</p>'),
    ("Odstavce s mezerou", f'<div class="gaps"><p>První. {LONG}</p><p>Druhý. {LONG}</p></div>'),
    ("Motto a podpis", '<p class="motto">Kdo se ptá, ten se dozví.</p><p class="sign">Karel Čapek</p>'),
    ("Písmo", '<p>Značky: <em>kurzíva</em>, <strong>tučné</strong>, <u>podtržené</u>, <s>škrtnuté</s>, <small>malé</small>. '
              'Styly: <span class="slanted">kurzíva</span>, <span class="heavy">tučné</span>, <em>v kurzívě '
              '<span class="upright">stojaté</span></em>, <span class="caps">Kapitálky</span>, <span class="upper">verzálky</span>, '
              '<span class="spaced">prostrkané</span>, <span class="larger">větší</span>, <span class="smaller">menší '
              '<span class="smaller">a ještě menší</span></span>. Černá <span class="dark">na bílé</span> musí být vidět.</p>'),
    ("Indexy a poznámka", f'<p>{LONG}<sup><a id="back" epub:type="noteref" href="#note">1</a></sup> Voda je H<sub>2</sub>O. {LONG}</p>'
                          '<aside id="note" epub:type="footnote"><p><a href="#back">1</a> Text poznámky pod čarou.</p></aside>'),
    ("Citace", f'<p>{LONG}</p><blockquote><p>Značka. {LONG}</p></blockquote><div class="quote"><p>Styl. {LONG}</p></div><p>{LONG}</p>'),
    ("Verše", '<div class="verse"><p>Byl pozdní večer, první máj,</p><p>večerní máj, byl lásky čas, a tenhle verš je tak dlouhý, '
              'že pokračuje na dalším řádku.</p><p>Hrdliččin zval ku lásce hlas,<br/>kde borový zaváněl háj.</p></div>'),
    ("Seznamy", '<ul><li>odrážka<ul><li>vnořená</li></ul></li><li>druhá</li></ul><ol><li>číslo</li><li>další</li></ol>'
                '<ol class="roman"><li>římská</li><li>další</li></ol><ol class="letters"><li>písmeno</li></ol><ol start="1988"><li>velké číslo</li></ol>'
                f'<ul class="plain"><li>bez značky</li></ul><ul><li><p>Odstavec v položce. {LONG}</p></li></ul>'),
    ("Seznam pojmů", f"<dl><dt>Pojem</dt><dd>Vysvětlení. {LONG}</dd><dt>Další</dt><dd>Krátké.</dd></dl>"),
    ("Tabulky", "<table><thead><tr><th>Rok</th><th>Letadlo</th><th>Počet</th></tr></thead><tbody><tr><td>1976</td><td>A-10</td>"
                '<td class="number">715</td></tr><tr><td>1982</td><td>F-16XL</td><td class="number">2</td></tr></tbody></table><p>Mezi.</p>'
                f'<table class="lines"><tr><th>Linky</th><th>Text</th></tr><tr><td>1</td><td>{LONG}</td></tr></table>'),
    ("Rámeček", f'<div class="box"><p>V rámečku. {LONG}</p><p>Druhý odstavec.</p></div>'),
    ("Oddělovací čára", '<p>Před čarou.</p><hr/><p>Za čarou.</p><hr class="wide"/><p>Neviditelná:</p><hr class="blank"/><p>Konec.</p>'),
    ("Kód", "<p>V textu <code>print(x)</code>.</p><pre>def soucet(a, b):\n    return a + b  # odsazeno mezerami</pre>"),
    ("Obrázky", f'<p>{LONG}</p><figure class="full"><img src="wide.png"/><figcaption>Popisek přes celou šířku</figcaption></figure>'
                f'<p>{LONG}</p><p><img src="small.png"/></p><p>Malý v textu <img src="icon.png"/> zůstane na řádku.</p>'),
    ("Kresby", '<p>Vzorec <img src="formula.svg" style="vertical-align: -.5ex; width: 6ex; height: 2.5ex"/> stojí na řádku.</p>'
               '<p><img src="chart.svg"/></p><p>V textu <svg viewBox="0 0 10 10" width="1em" height="1em"><circle cx="5" cy="5" r="4"/></svg>.</p>'),
    ("Vzorce", '<p>Na řádku <math><mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi><mn>2</mn></msup></math>, zlomek <math><mfrac><mrow><mi>a</mi>'
               '<mo>+</mo><mi>b</mi></mrow><mn>2</mn></mfrac></math> a odmocnina <math><msqrt><mi>x</mi><mo>+</mo><mn>1</mn></msqrt></math>.</p>'
               '<p>Na vlastním <math display="block"><semantics><mrow><msubsup><mo>∫</mo><mn>0</mn><mi>∞</mi></msubsup><msup><mi>e</mi><mrow>'
               '<mo>−</mo><msup><mi>x</mi><mn>2</mn></msup></mrow></msup><mi>d</mi><mi>x</mi><mo>=</mo><mfrac><msqrt><mi>π</mi></msqrt>'
               '<mn>2</mn></mfrac></mrow><annotation encoding="application/x-tex">NEVIDĚT</annotation></semantics></math> řádku.</p>'
               '<p>Matice <math display="block"><mi>A</mi><mo>=</mo><mrow><mo>(</mo><mtable><mtr><mtd><mi>a</mi></mtd><mtd><mi>b</mi></mtd></mtr>'
               '<mtr><mtd><mi>c</mi></mtd><mtd><mi>d</mi></mtd></mtr></mtable><mo>)</mo></mrow></math></p>'
               '<h4>V nadpisu <math><mfrac><mi>a</mi><mi>b</mi></mfrac></math></h4>'),
    ("Obtékání", f'<p><img class="left" src="small.png"/>Vlevo. {LONG * 2}</p><p><img class="right" src="small.png"/>Vpravo. {LONG * 2}</p>'
                 f'<div class="side"><img src="small.png"/><p class="note">Popisek plovoucího bloku, který má dva řádky.</p></div><p>Blok. {LONG * 3}</p>'
                 f'<div class="side broad"><img src="small.png"/></div><p>Moc široký. {LONG}</p>'),
    ("Iniciála", f'<p class="drop">Iniciála. {LONG}</p>'),
    ("Skryté", '<p>Vidět.</p><p class="hidden">NEVIDĚT</p>'),
    ("Rozbité styly", f'<p class="tiny">Drobné. {LONG}</p><p class="outside">Mimo stránku.</p><p class="far">Daleko vpravo.</p>'),
]


FORMULA = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 -20 60 25"><path d="M0 0L10 -20L20 0Z"/><path d="M25 -8h12v-2h-12z"/>'
           '<path d="M42 0h10v-15h-10z"/></svg>')
CHART = ('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="120"><path d="M10 5V110H290" fill="none" stroke="black"/>'
         '<path d="M10 100L100 60L190 80L280 15" fill="none" stroke="#c02020" stroke-width="3"/></svg>')


def picture(width, height):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#5b7f95"))
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(out, "PNG")
    return bytes(out.data())


def write(path):
    body = "".join(f"<h3>{name}</h3>{html}" for name, html in PARTS)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="b.opf"/></rootfiles></container>')
        z.writestr("b.opf", '<package version="3.0" xmlns:dc="d"><metadata><dc:title>Zkušební kniha</dc:title></metadata><manifest>'
                   '<item id="t" href="t.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="t"/></spine></package>')
        z.writestr("t.xhtml", f'<html><head><link rel="stylesheet" href="s.css"/></head><body>{body}</body></html>')
        z.writestr("s.css", CSS)
        for name, size in (("wide", (400, 160)), ("small", (120, 90)), ("icon", (16, 16))):
            z.writestr(f"{name}.png", picture(*size))
        z.writestr("formula.svg", FORMULA)
        z.writestr("chart.svg", CHART)


class Hide(QObject):
    def eventFilter(self, thing, event):
        if event.type() == QEvent.Type.Polish and thing.isWidgetType() and thing.isWindow():
            thing.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        return False


def side_by_side(old, new):
    both = QImage(old.width() + new.width() + 10, max(old.height(), new.height()), QImage.Format.Format_RGB32)
    both.fill(QColor("#777777"))
    painter = QPainter(both)
    painter.drawImage(0, 0, old)
    painter.drawImage(old.width() + 10, 0, new)
    painter.end()
    return both


def main():
    import app
    import catalog
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("folder", type=pathlib.Path)
    options.add_argument("books", nargs="*")
    options.add_argument("--against", type=pathlib.Path)
    options.add_argument("--normalize", action="store_true")
    options = options.parse_args()
    qt, hide = QApplication([]), Hide()
    qt.setStyle("Fusion")
    qt.installEventFilter(hide)
    app.load_fonts()
    app.apply_theme("light")
    options.folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        temp = pathlib.Path(temp)
        write(temp / "sample.epub")
        settings = catalog.Catalog(temp / "catalog")
        settings.set("reader_normalize", options.normalize)
        for number, name in enumerate([str(temp / "sample.epub"), *options.books]):
            name, _, sections = name.partition("#")
            path = pathlib.Path(name)
            reader = app.Reader(None, path.stem, catalog.open_book(path, path.suffix[1:].lower()), settings)
            reader.resize(860, 1100)
            reader.show()
            for section in map(int, (sections or "1").split(",")):
                times = []
                for _ in range(3):
                    start = time.perf_counter()
                    reader.go(section - 1)
                    qt.processEvents()
                    times.append(time.perf_counter() - start)
                print(f"{path.stem[:40]}, section {section}: {min(times) * 1000:.0f} ms")
                bar, screen = reader.page.verticalScrollBar(), 1
                while True:
                    shot, file = reader.grab().toImage().convertToFormat(QImage.Format.Format_RGB32), f"{number}-{section}-{screen}"
                    shot.save(str(options.folder / f"{file}.png"))
                    if options.against:
                        old = QImage(str(options.against / f"{file}.png")).convertToFormat(QImage.Format.Format_RGB32)
                        print(f"    {file}.png", "no old picture" if old.isNull() else "same" if old == shot else "CHANGED")
                        if not old.isNull() and old != shot:
                            side_by_side(old, shot).save(str(options.folder / f"{file}-both.png"))
                    if number or bar.value() == bar.maximum():
                        break
                    bar.setValue(bar.value() + bar.pageStep())
                    qt.processEvents()
                    screen += 1
            reader.close()


if __name__ == "__main__":
    main()
