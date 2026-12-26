# Plán: vědecké knihy ve čtečce

26\. 12. 2026

**Čtečka dnes na vědecké knihy připravená není.** Běžné poznámky, tabulky a řecká písmena zvládá, ale vzorce buď rozbije, nebo úplně vynechá. Doporučuji začít obrázky SVG, protože tam vzorce mizí bez varování, a hned potom přidat vykreslování MathML. Obojí jde bez prohlížečového enginu.

## Co jsem vyzkoušel

Vlastní zkušební knihu s prvky odborných knih, knihu vytvořenou programem pandoc (MathML a citace) a tři knihy z Projektu Gutenberg: Einsteinovy *Relativity* a *The Meaning of Relativity* a Lehmerovu učebnici projektivní geometrie. Testoval jsem v Linuxu na verzi e2a6b7e, na Windows zatím ne.

| Prvek | Dnes | Stav |
| --- | --- | --- |
| Vzorce jako obrázky SVG | Nezobrazí se a čtečka nevaruje. V *The Meaning of Relativity* tak chybí všechny vzorce, v textu je jich přes 2 300. | **Chybí** |
| Vzorce MathML | Čtečka před otevřením varuje. Ze zlomku ½ zbude 12 a někdy se za vzorec vypíše i jeho zdrojový kód: `E=mc2E=mc^2`. | **Chybí** |
| Grafy a schémata v SVG | Soubor se nezobrazí, z grafu vloženého přímo v textu zbudou jen popisky. | **Chybí** |
| Vzorce jako PNG nebo GIF | Zobrazí se, ale nesedí na řádku a výška zadaná ve stylu se nepoužije. Černý vzorec s průhledným pozadím je na tmavé stránce skoro neviditelný. | Částečně |
| Citace \[12\] a (Dvořák 2019) | Odkaz funguje. Bublina se ukáže, jen když položka seznamu literatury začíná stejným číslem přímo v textu. Jinak čtečka skočí do literatury a zpět nevede žádné tlačítko. | Částečně |
| Poznámky pod čarou | Fungují v bublině, ale vzorec v poznámce zmizí. | Částečně |
| Odkazy na rovnice a obrázky | Skočí na místo, zpět nevede žádné tlačítko. | Částečně |
| Ukázky kódu | Odsazení zůstane, dlouhý řádek ale přeteče přes okraj. | Částečně |
| Tabulky se sloučeným záhlavím | V pořádku. | Hotové |
| Indexy, řečtina, matematické znaky | V pořádku. | Hotové |

PDF, AZW3 a KFX čtečka neotevírá vůbec, takže se jich plán netýká. Odborné knihy v PDF se dál otevřou v jiném programu.

## Jak vzorce vykreslit

Vzorec se převede na obrázek ve velikosti a barvě textu a vloží se do řádku. Na zkoušku jsem tak zobrazil 6 vzorců se zlomky, odmocninami, integrálem, sumou a maticí, ve světlém i tmavém vzhledu. Jeden vzorec trval asi 11 ms.

| Možnost | Pro | Proti |
| --- | --- | --- |
| **Knihovna ziamath (doporučuji)** | Licence MIT, matematické písmo v balíčku, funguje s Pythonem 3.14, hotové balíčky (wheels) | Tři nové balíčky, dohromady asi 3 MB. Některé značky nezná, ty je potřeba ošetřit předem. |
| Vlastní vykreslování | Žádná závislost | Sazba matematiky je velký kus práce s mnoha výjimkami. |
| Prohlížečový engine Qt WebEngine | Umí MathML i celé CSS | Velká závislost a přepsání čtečky. V plánu typografie jsme ho už odmítli. |

Pro SVG není potřeba nic nového, modul QtSvg je součástí nainstalovaného PySide6 Essentials. Načetl všech 600 souborů z *The Meaning of Relativity*. U 34 z nich vynechal kusy vysokých závorek, protože neumí SVG vložené v SVG.

## Kroky

Každý krok bude samostatný pull request s testy a snímky před a po.

### 1. Obrázky a vzorce v SVG

- Zobrazit soubory SVG i SVG vložené přímo v textu, ostře i při zvětšení Windows na 150 a 200 %.
- Před vykreslením pustit dál jen povolené značky a odkazy uvnitř obrázku. Čtečka tak dál nic nenačte z disku ani z internetu. Omezit velikost a složitost.
- Vnořené SVG převést na obyčejnou skupinu, aby nechyběly závorky.
- Velikost v jednotkách `ex` a `em` počítat z velikosti textu a dodržet posun vůči řádku (`vertical-align`).
- Když se obrázek nepodaří vykreslit, ukázat jeho textový popis místo prázdného místa.

**Hotovo, když** je v *The Meaning of Relativity* vidět každý vzorec a závorky jsou celé.

### 2. Vzorce MathML

- Vykreslit je přes ziamath a odstranit zdrojový kód, který se dnes vypisuje za vzorcem.
- Samostatné vzorce na střed, vzorce v textu na účaří. Dlouhý vzorec zmenšit na šířku sloupce.
- Když se vzorec nepovede, použít náhradní obrázek z knihy, potom textový popis, nakonec dnešní text.
- Vykreslené vzorce si pamatovat a při dlouhé kapitole kreslit jen ty, které jsou potřeba. Tisíc vzorců by jinak trvalo asi 11 sekund.
- Varování před otevřením ukázat jen u knihy, kde se některé vzorce vykreslit nedají.

**Hotovo, když** zkušební kniha projde bez varování a vzorce sedí ve všech čtyřech barvách stránky.

### 3. Citace a návrat zpět

- Tlačítko **Zpět** a klávesa Alt + šipka vlevo vrátí na místo, odkud odkaz vedl. Pomůže i u obsahu a hledání.
- Bublina i pro citace označené v EPUB 3, pro číslované seznamy literatury a pro citace typu (Dvořák 2019), které vedou do seznamu literatury.
- Bublina i pro odkaz na rovnici nebo obrázek. Vzorce se ukážou i uvnitř bublin.

**Hotovo, když** se všechny typy citací ze zkušební knihy ukážou v bublině a rejstřík ani obsah bubliny nedostanou.

### 4. Vzorce jako PNG a GIF

- Dodržet výšku a posun ze stylu knihy, aby vzorec seděl na řádku.
- Na tmavé stránce převrátit barvy u černobílých obrázků s průhledným pozadím. Fotografií a barevných grafů se to nedotkne.

### 5. Dlouhé řádky kódu

- Zalomit je a pokračování odsadit, aby nepřetékaly přes okraj.

## Rizika

- **Uložené místo čtení.** Počítá se ve znacích a vzorec bude nově jeden znak. V rozečtených knihách se vzorci se může jednou o kousek posunout.
- **Hledání.** Text uvnitř vzorců se přestane shodovat se stránkou. Hledání musí umět vzorec přeskočit.
- **Velikosti obrázků.** Čtečka dnes počítá v pixelech obrázku. S ostrými obrázky pro 150 a 200 % se musí všude počítat velikost na stránce.
- **Složité vzorce.** Ze 17 vyzkoušených zápisů ziamath na jednom spadl (ruční zalomení řádku) a významový zápis (Content MathML) neumí. Proto má krok 2 náhradní řešení.
- **Málo vzorků.** Než krok 2 uzavřeme, je dobré vyzkoušet aspoň jednu skutečnou knihu s MathML.

## Co vynechat

- Interaktivní grafy a skripty, čtení vzorců nahlas a kopírování vzorců jako LaTeX.
- Hledání podle vzorce.
