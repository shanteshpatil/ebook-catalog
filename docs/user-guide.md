# Book Catalog: user guide

Book Catalog shows the e-books in a folder of your choice with their covers. You can rate them, keep notes, track what you are reading, and read EPUB and MOBI books right in the app. It runs on Windows 10 and 11, works offline and never changes the contents of your books.

For how the code works, see [development.md](development.md).

## Install

1. Install [uv](https://docs.astral.sh/uv/), a tool that downloads Python and the libraries the app needs.
2. Run `setup.cmd` in the app's folder. It puts a **Book Catalog** shortcut on your desktop.

If you move the app's folder later, run `setup.cmd` again. To remove the app, delete its folder and the shortcut. Your catalog is stored elsewhere, see [Your data](#your-data).

## First start

1. Click **Choose book folder…** and pick the folder with your books. Its subfolders are included.
2. Wait for the scan. The progress is shown at the bottom, and you can use the app meanwhile.

The app follows the language of Windows if it can, and uses English otherwise. You can change it in **Settings → Language**; the settings are in the menu at the top right. The change takes effect the next time you start the app.

## Supported formats

| Format | Title, author and cover | Opens in |
|---|---|---|
| EPUB | yes | the app |
| MOBI, older AZW | yes | the app |
| PDF, AZW3 | yes | your default program |
| DOCX | no cover | your default program |
| KFX | file name only | your default program |

The reader cannot properly show books with a fixed page layout, books with formulas (MathML) that it does not know how to draw, and books read from right to left. Before it opens such a book, the app says what is wrong and offers **Open in another program**. If you choose **Read here**, it does not ask about that file again unless the file changes.

Copy-protected books (DRM) are listed, but the app cannot open their text. Read them in the app where you bought them.

Several formats of one book in the same folder appear as a single book. Files belong together when they have the same file name, or the same title and author inside. The app opens the format you read last, otherwise EPUB first, then MOBI, then PDF. Use the arrow next to the **Read** button to pick another one.

## Find a book

- **Search** (`Ctrl+F`) looks in titles, authors and series. Accents do not matter: `capek` finds Čapek.
- The list next to it filters by status: **Unread**, **Reading** or **Read**.
- On the left you can narrow the list to a category or a format. The number says how many books you would see.
- The button on the right sorts by title, author, year, rating, size or date added.
- Two buttons switch between covers and a list. In the list you can also click a column heading to sort.

### Categories

Categories are the subfolders of your book folder. A folder made for a single book is not shown, so with `Library / category / book` you see only the categories. If that does not fit your folders, set **Settings → Category levels** to the number of folder levels that are categories.

To leave some folders out, write their names in **Settings → Skipped folders**, one per line. Folders whose name starts with a dot are always skipped.

## Book details

Click a book to open its details. You can:

- set the status and the rating; clicking the current rating again clears it
- write notes, which are saved as you type
- correct the title and the author with the pencil button; an emptied field goes back to what the file says
- see all files of the book, show them in their folder, or delete them

**Reload details from file** reads the title, author and cover from the file again. Your own corrections stay.

To change several books at once, select them with `Ctrl` or `Shift` and right-click. `Ctrl+A` selects all.

### Covers

The app uses the picture inside the book. To use your own, put `cover.jpg` or `cover.png` in the book's folder. It is ignored when the folder holds several different books.

## Read a book

Open a book with **Read** in its details, with the right-click menu, or with `Ctrl+Enter`. The app remembers where you stopped, and the button then says **Continue**.

- The arrows beside the text, or the `←` and `→` keys, go to the previous and next section. Within a section, scroll.
- **Section 5 of 16** at the bottom counts the parts of the book's file. The cover and the title page count too, so the number can differ from the chapter number.
- The button at the top left opens the contents, where you can search chapter names.
- The magnifier or `Ctrl+F` searches the text of the whole book. Accents and capitals do not matter. Click a place in the list to go there, or use `F3` and `Shift+F3`. The search starts where you read. The list holds at most the 500 nearest places from there on.
- Clicking a link to a note, a source, an equation, a picture or a table shows it in a bubble. **Go to its place in the book** opens the page where it stands; a click elsewhere or `Esc` closes the bubble.
- After a jump by a link, the contents or a search, **Back** at the bottom left returns to where you were.
- **Finished** appears in the last section. It marks the book as read, offers a rating, and the book starts from the beginning next time.

### Reading settings

The **Aa** button opens the reading settings: page color, text size, line spacing, text width and font. They apply to all books, and a click outside them closes them. Until you pick a page color, the reader follows the colors of the app. Black formulas and line drawings take the color of the text; photos and colored pictures stay as they are. **Publisher’s font** uses the fonts that come with the book.

**Moving through the book** switches between scrolling and turning whole pages. When turning pages, the arrows beside the text, `←` and `→`, the mouse wheel, `Space`, `Page Up` and `Page Down` turn a page and go on to the next section after the last one. `Home` and `End` go to the first and the last page of the section. The page numbers at the bottom count the pages of the section; they change with the size of the text and of the window.

**Alignment** sets the usual text: as the book has it, to the left, or justified. Centered text and text on the right stay where the book puts them.

**Normalize** gives all books the same look, repairs badly formatted ones, and is on by default. It aligns headings to the left when the book justifies them, tightens their lines, sets the signature of a quotation on the right, does not justify the text, gives MOBI text that is too small or too large its normal size, and hides the sentence “This page intentionally left blank”. Turn it off to see the book the way it was made: with its alignment, paragraph indents and spacing, pictures beside the text, boxes, separator lines, text sizes, italics, small capitals and numbering. The file is never changed.

### Shortcuts

| Keys | Action |
|---|---|
| `Ctrl+F` | Search the library, or the text of an open book |
| `F3`, `Shift+F3` | Next and previous match in the book |
| `F5` | Rescan the library |
| `Ctrl+,` | Settings |
| `Enter` | Book details |
| `Ctrl+Enter` | Read the book |
| `Ctrl+A` | Select all books |
| `←`, `→` | Previous and next section, or page when turning pages |
| `Ctrl+←`, `Ctrl+→` | Previous and next section |
| `Alt+←` | Back to where a link, the contents or a search took you from |
| `Ctrl++`, `Ctrl+−`, `Ctrl+0` | Larger, smaller and default text |
| `Ctrl` + mouse wheel | Text size |
| `Esc` | Close the note, the search or the reading settings, then the book |

## Change the look

**Settings → App colors** offers light, dark, or the same as Windows. You can also put a picture or a color behind the covers.

For full control, save a [Qt style sheet](https://doc.qt.io/qt-6/stylesheet-reference.html) as `%APPDATA%\BookCatalog\themes\name.qss` and choose it in **App colors**. If its name contains `dark`, the cards and the reader use dark colors too. Save the file as UTF-8.

## Your data

Everything is in `%APPDATA%\BookCatalog`. Paste that path into the address bar of File Explorer to open it.

| File | What it holds |
|---|---|
| `books.db` | the catalog: ratings, notes, reading positions, settings |
| `books.bak.db` | a backup made at every start |
| `covers` | small copies of the covers |
| `themes` | your own style sheets, if you made any |
| `errors.log` | details of unexpected errors, if there were any |

**To back up,** close the app and copy the whole folder. To restore, copy it back.

If the catalog is missing or damaged at start, the app restores the backup by itself and tells you. A damaged file is kept under a new name.

To use the list elsewhere, open the menu at the top right and choose **Export to CSV (Excel)…** or **Export to JSON…**.

## When something goes wrong

| What you see | What to do |
|---|---|
| New books do not appear | The app notices changes a few seconds after copying ends. On some network drives it cannot, so press `F5`. |
| You replaced a file with a corrected one | The app notices it like a new book. If the book is open, the reader switches to the new version by itself. |
| “File missing” on a book | The file was deleted, or its drive is disconnected. The book keeps its rating and notes, and the mark disappears when the file is back. A renamed or moved file is usually recognized. |
| **Unreadable files** at the bottom | Click it to see which files and why. They are usually incomplete downloads. |
| A wrong title or author | Correct it with the pencil in the book's details. |
| A picture is missing in a book | The reader shows JPEG, PNG, GIF, WebP, BMP and SVG. In SVG drawings it skips photos, filters and links to other files on purpose. When it cannot show a drawing, you see its description if the book has one. |
| “The app is already running” | Look for its window on the taskbar. Only one can run at a time. |
| An unexpected error | Details are in `errors.log`. The file can contain names and paths of your books, so check it before you send it to anyone. |

**Deleting:** files deleted in the app go to the Recycle Bin. Network drives have none, so there the app asks before it deletes a file permanently.
