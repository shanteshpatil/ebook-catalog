# Book Catalog

**English:** [User guide](docs/user-guide.md) · [Development](docs/development.md)

Jednoduchý katalog e-knih pro Windows 10 a 11. Ukážete mu složku s knihami a on je zobrazí s obálkami, hodnocením, stavem čtení a poznámkami. Nic neposílá na internet a vaše soubory nemění.

Přepis [původní aplikace v Electronu](https://github.com/shanteshpatil/ebook-catalog) (autor shanteshpatil, licence MIT) do Pythonu a Qt.

## Instalace

1. Nainstalujte [uv](https://docs.astral.sh/uv/).
2. Spusťte `setup.cmd`. Nainstaluje tři balíčky do složky `.venv` a na plochu dá zástupce **Book Catalog**.

Složku aplikace pak nepřesouvejte, případně spusťte `setup.cmd` znovu.

## Formáty

| Formát | Název, autor, obálka | Otevření |
|---|---|---|
| EPUB | ano | v aplikaci |
| MOBI, starší AZW | ano | v aplikaci (bez DRM) |
| PDF, AZW3 | ano | ve výchozím programu |
| DOCX | bez obálky | ve výchozím programu |
| KFX | jen název souboru | ve výchozím programu |

Více formátů téže knihy ve stejné složce se ukáže jako jedna kniha. Spojí se soubory se stejným jménem, nebo se stejným názvem a autorem uvnitř. Otevírá se EPUB, pak MOBI, pak PDF; jiný formát vyberete šipkou u tlačítka.

## Kategorie

Vlevo je strom složek pod knihovnou. Složka s jedinou knihou se v něm neukáže, takže u uspořádání `Knihovna / kategorie / kniha` vidíte jen kategorie. Pokud automatika nesedí, zadejte v Nastavení, kolik úrovní složek jsou kategorie.

## Vzhled

V Nastavení (nabídka vpravo nahoře nebo `Ctrl` `,`) je světlý, tmavý nebo podle Windows. Vlastní téma je [styl Qt](https://doc.qt.io/qt-6/stylesheet-reference.html) uložený jako `%APPDATA%\BookCatalog\themes\název.qss`. Má-li v názvu `dark`, použijí i karty a čtečka tmavé barvy.

Obálka se bere ze souboru `cover.jpg` nebo `cover.png` ve složce knihy, jinak přímo z knihy. Když je ve složce víc různých knih, soubor se nepoužije.

Tlačítko **Aa** ve čtečce otevře nastavení čtení: barvu stránky (světlá, sépiová, šalvějová, tmavá), velikost písma, řádkování, šířku textu, zarovnání (podle knihy, vlevo, do bloku) a písmo. Text se buď posouvá, nebo se v něm listuje po celých stránkách. Klik mimo nastavení ho zavře. Dokud barvu stránky nevyberete, řídí se vzhledem aplikace. Velikost písma mění i `Ctrl` `+` a `Ctrl` `−` nebo kolečko myši s `Ctrl`, `Ctrl` `0` vrátí výchozí. Z obrázků SVG čtečka vykreslí jen části, které nesahají mimo obrázek; vložené fotografie a filtry v nich vynechá. Volba „Písmo vydavatele“ použije písma, která si nese sama kniha. Přibalená písma Literata, Vollkorn a Source Sans 3 mají licenci OFL, viz složka `fonts`.

Volba **Normalizovat** je zapnutá a dává všem knihám stejný vzhled: odstavce s mezerami a zarovnané vlevo, nadpisy s menším řádkováním, podpis citátu vpravo a běžnou velikost textu v MOBI, které ho mají celý zmenšený nebo zvětšený. Schová také větu „This page intentionally left blank“. Když ji vypnete, čtečka se řídí knihou: zarovnáním, odsazením a mezerami odstavců, obtékanými obrázky, rámečky, velikostí písma, kurzívou, kapitálkami i číslováním. Barvy knihy se nepoužijí nikdy, soubor knihy se nemění.

## Čtení a úpravy

- Čtečka si u každé knihy pamatuje, kde jste skončili, a tlačítko pak nabídne „Pokračovat“. U rozečtené knihy ukazuje proužek, kolik máte přečteno. Obsah knihy otevřete tlačítkem vlevo nahoře.
- Když soubor knihy vyměníte za opravený, aplikace si ho načte sama a otevřená čtečka přejde na novou verzi.
- Šipky po stranách textu i klávesy `←` a `→` přecházejí mezi částmi knihy. Při listování obracejí stránky, stejně jako kolečko myši, mezerník a `Page Up` a `Page Down`; mezi částmi pak přechází `Ctrl` `←` a `Ctrl` `→`. Na konci knihy je dole tlačítko „Dočteno“. Označí knihu jako přečtenou, nabídne hodnocení a příště ji otevře od začátku.
- Lupa nebo `Ctrl` `F` hledá v textu celé knihy, i bez háčků a čárek. `F3` a `Shift` `F3` přecházejí mezi nalezenými místy.
- Klik na odkaz na poznámku, citaci, rovnici, obrázek nebo tabulku je ukáže v bublině. Tlačítko „Přejít na místo v knize“ otevře stránku, kde jsou; klik jinam nebo `Esc` bublinu zavře.
- Po skoku z odkazu, obsahu nebo hledání vás tlačítko **Zpět** vlevo dole (nebo `Alt+←`) vrátí tam, odkud jste přišli.
- Pravým tlačítkem na knize ji rovnou otevřete nebo změníte stav a hodnocení. Více knih vyberete s `Ctrl` nebo `Shift`.
- Všechny zkratky najdete v nabídce **☰ → Klávesové zkratky**.

## Data a záloha

Vše je v `%APPDATA%\BookCatalog`: `books.db` (katalog), `books.bak.db` (záloha z posledního spuštění) a `covers` (obálky). Pro vlastní zálohu stačí zkopírovat celou složku při zavřené aplikaci.

- Neočekávané chyby se zapisují do `errors.log` ve stejné složce. Mohou v něm být názvy a cesty knih.
- Kniha, jejíž soubor zmizí, zůstane v katalogu jako chybějící i s poznámkou a hodnocením.
- Mazání z aplikace přesouvá soubory do Koše. Síťový disk Koš nemá, tam se aplikace zeptá na trvalé smazání.

## Jazyky a vývoj

Jazyk se vybírá v Nastavení, změna se projeví po příštím spuštění. Testy, aktualizace balíčků a překlady popisuje [vývojářská dokumentace](docs/development.md) (anglicky).

## Licence

Kód je pod licencí MIT, viz [LICENSE](LICENSE). Autorem původní aplikace je shanteshpatil.

Písma pod licenci MIT nespadají, mají SIL Open Font License 1.1:

- Literata, Vollkorn a Source Sans 3: texty licencí a zdroje jsou ve složce [fonts](fonts).

Knihovny nejsou součástí repozitáře, stáhnou se při instalaci: PySide6 (LGPL 3.0), pypdfium2 (BSD 3-Clause, Apache 2.0 a licence součástí PDFium) a ziamath, ziafont a latex2mathml (MIT), které kreslí vzorce.
