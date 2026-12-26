# Book Catalog: development

How the app is built and how to change it. For what it does, see the [user guide](user-guide.md).

## Set up

```
uv sync --frozen
.venv\Scripts\python book-catalog.pyw
.venv\Scripts\python -m unittest
```

The tests open no windows and use only temporary folders. The app itself always works with the real catalog in `%APPDATA%\BookCatalog`; to try changes on other data, set `APPDATA` to another folder first.

Requirements: Windows 10 or 11 and Python 3.14, which uv downloads.

## Files

| Path | Purpose |
|---|---|
| `book-catalog.pyw` | Starts the app. Kept tiny because the helper process loads it too. |
| `app.py` | The main window with the book list, and the scanning thread |
| `dialogs.py` | Detail of a book, settings and the question where to open a book |
| `reader.py` | The reader: `Page` is the text, `Reader` the window around it |
| `widgets.py` | Small parts and texts shared by the windows |
| `theme.py` | Colours, style sheet, icons and fonts |
| `catalog.py` | Database, scanning, book formats, export. No windows. |
| `formulas.py` | Draws formulas written in MathML |
| `test_catalog.py` | All tests |
| `samples.py` | A book with every element the reader lays out, and hidden pictures of the reader before and after a change |
| `lang/` | Translations: `.ts` is the source, `.qm` the compiled file |
| `assets/`, `fonts/` | Icons and the bundled fonts |
| `setup.cmd` | Installs the libraries and creates the shortcut |

`theme.py` and `formulas.py` import none of the others, `catalog.py` only `formulas.py`, `widgets.py` only `theme.py` and `catalog.py`, and `dialogs.py` and `reader.py` import neither each other nor `app.py`. Keep it so, otherwise the imports run in a circle.

The only libraries are PySide6 Essentials (the window), pypdfium2 (title and first page of a PDF) and ziamath (formulas), which brings ziafont and latex2mathml.

## How it works

### Start

`main()` takes a lock so that the app runs once, then calls `catalog.prepare()`. That checks the database and either backs it up or restores the backup. `Window` then shows what the catalog already knows and starts a scan.

### Scanning

`Scan` is a thread with its own `Catalog` object. `Catalog.scan()`:

1. Lists the library. When the folder is not available, it stops and changes nothing.
2. Marks files that are gone as missing. It never deletes a book.
3. Gives a moved or renamed file its old record back when size, time and extension match exactly one missing file.
4. Reads new and changed files, best format first, and joins formats of one book.

PDFs and covers are decoded in a separate process (`Helper`). A broken file can crash or hang only that process, which is stopped after 30 seconds. Do not decode pictures in the scanning thread: together with painting it can hang the app.

A folder watcher starts another scan three seconds after the last change. A scan requested during another one is remembered and runs afterwards.

### Database

`books.db` is SQLite. The full definition with comments is `SCHEMA` in `catalog.py`.

| Table | Holds |
|---|---|
| `books` | one row per book: details, rating, status, notes |
| `files` | one row per file, with the details read from it |
| `places` | where reading stopped, per file |
| `folder_covers` | `cover.jpg` and similar found next to books |
| `settings` | values as JSON |

`title_locked` and `author_locked` protect the user's corrections from the next scan. `Catalog` creates missing tables at start; a new column in an existing table needs its own `alter table`, as `places.progress` has.

### Reading

`open_book()` returns an `Epub` or `Mobi` object. The reader needs these methods from it: `chapters`, `contents()`, `html()`, `sizes()`, `resource()`, `link()`, `font_rules()`, `rules()`. `Epub` also has `font()`.

`unsupported()` says what the reader cannot show properly: `fixed` layout, `math`, or pages from the `right`. `Window.where_to_open()` then asks before opening. The answer to read here is kept in the setting `read_here` as the id and size of the file. A fixed layout counts only when it holds for more than half of the book, because many ordinary books have a fixed cover.

In `reader.py`, `Reader` is the window: panels, settings, moving through the book. `Page` is the text. A section gets on the screen like this:

1. `html()` returns the text. For MOBI, `mobi_styles()` first turns the `width` and `height` of paragraphs, which are the first line indent and the space above, into styles.
2. `catalog.styled()` works out which styles of the book hold for each element and writes them into it in pixels. Anything not in `STYLES` is dropped, colors always. With **Normalize** only `NORMAL` is left: hidden parts and raised or lowered text.
3. `Reader.load()` adds the default look, the widths of pictures (`picture_sizes()`, `picture_rules()`) and the fonts of the book (`publisher_rules()`).
4. `Page.typeset()` changes the finished document: headings, captions, pictures, lists, tables, alignment, code and line spacing.

Drawings (SVG), which are often formulas, go through `Reader.sketch()` before the styles. `Epub.html()` has already put `<img src="inline-svg:N">` in place of those written right in the text. `safe_svg()` copies only known parts of a drawing, `sketch()` counts its size and how deep it stands under the line, and `Page.picture()` paints it when it is to be seen. A drawing in black only takes the colour of the text; another one gets white paper on a dark page.

`Page.loadResource()` gives Qt only a blank picture of the right size. `Pictures` decodes and paints the real one when it comes into view, so a chapter with hundreds of formulas opens quickly. Drawing formulas in MathML is slow and their size must be known before the layout, so `Reader.draw_ahead()` draws those of the next section while the current one is being read; `drawn_formula()` keeps them.

Pictures made of pixels, which can be formulas too, get ready in `on_page()`. `ink_of()` recognizes black lines on white or on nothing and these take the colour of the text without the paper. Photos, engravings, and pictures with colours or filled areas stay as they are, so when in doubt, it must say no: a negative of a face is worse than a white box. A small picture whose height or depth under the line comes from the book goes through `Reader.sketch()` like a drawing. `catalog.placed()` finds these sizes in the style sheets first and writes them into `<img>` as `x-placed`.

Formulas in MathML take the same way as `<img src="inline-math:N">`. `formulas.draw()` turns one into SVG and says how deep it stands under the line. `tidy()` first makes a simpler tree of known elements only, because ziamath fails on some of the others and draws each row twice, so deep trees would take minutes. A formula that cannot be drawn leaves the picture named in its `altimg`, or else its `alttext`, or else its bare text. `formulas.known()` is the quick question behind the warning before a book opens.

Boxes and blocks with text flowing around them become tables with one cell, because Qt draws a line or a float around nothing else. A block floats only when a line of some 40 letters (`BESIDE`) fits next to it.

`catalog.note()` decides whether a link leads to something better shown in a bubble, and `Reader.show_note()` shows it, with its formulas and pictures. EPUB 3 marks notes and sources. Elsewhere the rules are strict, to keep out indexes, contents and links back to the text:

- `footnote()`: it begins with the number of the link, or is an item of a list while the number is raised. Only the first paragraph of a note marked by an anchor is shown.
- `source()`: an item of the list of sources has a class that says so, the number of the link, or both the name and the year.
- `figure()`: an equation, picture or table has the number of the link, and the link is more than a bare number, such as (2.1) or Fig. 3.

The number of an equation stands at the end of its line. `Page.number_equations()` joins the paragraph with the number to the one with the formula and `Page.place_numbers()` sets the tab stops for the width of the text. `catalog.free_equations()` takes the equation out of a table made only for this. `catalog.join_numbers()` does a similar thing for the numbers of sources.

`Reader.leave_trail()` remembers the place before a jump by a link, the contents or a search, and `Reader.go_back()` returns there. A whole search leaves one place.

Searching (`Reader.seek_on()`) goes through one section at a time between other events, over the plain text of the book. `flat()` removes accents letter for letter, so a place in the result is the same place in the text. The page can differ from the plain text, for example by hidden parts, so `mark_hits()` finds the current match on the page by the words around it.

Turning pages does not change the text. `Page.paginate()` cuts the finished document between lines, `Page.show_page()` moves the scroll bar there and `Page.paintEvent()` covers what belongs to the next page. `pages` is `None` when the layout has changed and the pages have to be counted again.

### Traps in Qt text

- Qt lays out a long text bit by bit. Changing a paragraph before it has finished can leave the end of the section invisible, so call `documentSize()` first, as `Page.fit()` does. The scroll bar ends too early for the same reason; go to a place with `Page.scroll_to()`.
- Make changes to the document inside one edit block. Otherwise Qt lays out the whole text after each of them.
- It takes `justify` only from the `align` attribute, and lengths in CSS only in pixels.
- It cannot place a picture at a given height in the line. With `AlignBaseline` it stands as deep under the line as the font of its character goes, so `sketch()` finds the font size that fits the depth. The other alignments move it when the line holds something taller.
- It shrinks a picture by leaving out its pixels, so thin lines and letters break. `Pictures` draws them instead, scaled smoothly to the pixels of the screen.
- It does not know `display: block` on a `<span>`, which books use for formulas on a line of their own; `styled()` ends the paragraph and begins another after it.
- Its SVG leaves out a drawing inside a drawing; `safe_svg()` turns it into a `symbol`.
- It forgets the bottom margin of `div` and `blockquote`; `styled()` hands it to the next element.
- It knows neither `display: none` nor small capitals that look right; `styled()` cuts out the first and builds the second.
- It never wraps a line of `<pre>`. `Page.wrap_code()` lets it and hangs the rest of the line under its beginning.
- `constBits()` does not keep its `QImage` alive, so never call it on a temporary one.

## Rules worth keeping

- **Books are untrusted.** Limit the unpacked size (`zip_read`), decode pictures only with `read_picture` and drawings with `safe_svg`, show text from books only through `label()` or escaped. The reader never loads anything from disk or the network.
- **No regular expression may slow down with the square of the text.** Use `[^<>]` instead of `[^>]` in tags; `test_endless_tags_do_not_freeze` checks this.
- **User data comes first.** A scan must never lose ratings or notes. The `DataSafety` tests cover this.
- **Dialogs are shown with `run()`,** which frees them after closing.
- **Settings are read with `Catalog.get()`** and a default, so an older catalog keeps working.

## Translations

The texts in the code are Czech. Wrap each one in `tr()`. For a constant, mark it with `QT_TR_NOOP()` and call `tr()` where it is shown. Do not put `tr()` inside an f-string, the tool may not find it; write `tr("Knih: {}").format(count)`.

After changing a text, or to add a language (for example `de` instead of `en`):

```
.venv\Scripts\pyside6-lupdate app.py catalog.py dialogs.py reader.py theme.py widgets.py -ts lang/en.ts -source-language cs -target-language en -locations none -no-obsolete
.venv\Scripts\pyside6-linguist lang/en.ts
.venv\Scripts\pyside6-lrelease lang/en.ts -qm lang/en.qm
```

The first command collects the texts, the second opens the editor, the third compiles the file. Translate “Čeština” as the language's own name, such as “Deutsch”. Keep every `{}`. A new language appears in the settings by itself. The tests fail when a translation is missing or not compiled.

## Dependencies

Versions are locked in `uv.lock` with checksums. Only ready-made packages (wheels) older than 14 days are installed, so no foreign build scripts run. To update one, change its version in `pyproject.toml`, then run `uv lock`, `uv sync` and the tests.

## Checking changes on screen

The tests use Qt's `offscreen` platform, whose fonts differ from the real ones. To check the look without windows popping up, use the normal platform, set `WA_DontShowOnScreen` on each window and call `grab()`.

`samples.py` does this for the reader. It renders a sample book with every element, and sections of real books you name, and puts the changed pages next to the old ones:

```
.venv\Scripts\python samples.py before "C:\Books\a.epub#8,13"
.venv\Scripts\python samples.py after --against before "C:\Books\a.epub#8,13"
```

Run the first command before the change and the second after it. Add `--normalize` to see the pages with Normalize on.

## License

The code is MIT, see [LICENSE](../LICENSE). It is a rewrite of [ebook-catalog](https://github.com/shanteshpatil/ebook-catalog) by shanteshpatil. The bundled fonts have the SIL Open Font License, see [fonts](../fonts).
