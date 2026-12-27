# Dokumentace FISHAO Market

Tato složka je pro vývojáře, maintainery a další agenty. Uživatelská příručka
je v [hlavním README](../README.md) (anglicky) a [README.cs.md](../README.cs.md) (česky). Tady jde o to, **proč** je aplikace
postavená takhle, **kam** se má ubírat a **kde** v kódu hledat.

## Co projekt je

FISHAO Market je offline-first desktopový přehled výkupních cen pro fanouškovský
remake FISHAO. Data drží lokálně v SQLite, umí se přenášet přes JSON zálohu a
veřejné zdroje čte po výslovné akci uživatele; jedinou vědomou výjimkou je
volitelná automatická synchronizace z centrálního serveru při startu
(vypínatelná v Nastavení, viz rozhodnutí č. 17).

### Trvalé zásady

- **Offline-first.** Start, hledání, historie i odhady fungují bez internetu.
- **Síť jen na vyžádání.** Žádné opakování při chybě a žádné dotazy na
  jednotlivé ryby. Jediná automatická síťová aktivita je volitelná startup
  synchronizace z centrálního serveru (rozhodnutí č. 17), kterou lze vypnout.
- **Data mají přednost.** Chyba sítě nebo změna formátu nesmí zničit uloženou
  historii; zápisy jsou transakční a zálohy se před obnovou validují.
- **Vysvětlitelný výpočet.** Odhad je veřejný vzorec, ne černá skříňka.
  Nejistota a omezení mají být v UI vidět.
- **Malý síťový rozpočet.** Wiki trh jedním požadavkem, katalog několika
  verzovanými assety, Tracker po měsících.
- **Jednoduché, ale poctivé UI.** Dvojjazyčné rozhraní, barva nikdy není jediný
  nositel informace, žádné skryté automatické chování.
- **HUD je volitelný a pasivní.** Snímání se spouští jen zkratkou, nezasahuje do
  hry, paměti ani sítě.

### Směr projektu

Nové funkce by měly nejdřív projít těmito otázkami:

1. Funguje to offline a bez účtu?
2. Přidává to automatickou síťovou aktivitu? Pokud ano, je to výjimka, která
   musí být vědomě rozhodnutá a zdokumentovaná.
3. Může to poškodit uložená data nebo staré zálohy?
4. Je výpočet nebo chování vysvětlitelné uživateli?
5. Zvyšuje to počet požadavků nebo složitost neúměrně přínosu?
6. Je změna pokrytá testem a oběma jazyky?

### Non-goals

Projekt záměrně neřeší účty, cloudovou synchronizaci, telemetrii, automatické
stahování na pozadí, scraping jednotlivých ryb, automatické opakování chybujících
požadavků ani skrytou práci se hrou.

## Rozcestník

| Chci… | Dokument |
|---|---|
| Pochopit trvalá rozhodnutí a směr projektu | [Rozhodnutí](decisions.md) |
| Zorientovat se v souborech a funkcích | [Mapa kódu](code-map.md) |
| Pochopit, jak jsou části aplikace propojené | [Architektura](architecture.md) |
| Pracovat s databází, zálohami, zdroji nebo odhady | [Data a zdroje](data-and-sources.md) |
| Měnit tabulku, detail, graf nebo QML | [Uživatelské rozhraní](ui.md) |
| Spustit projekt, testy a build | [Vývoj](development.md) |
| Poslat změnu do repozitáře | [Přispívání](contributing.md) |
| Přečíst si uživatelskou příručku | [README (EN)](../README.md) · [README (CS)](../README.cs.md) |

## Jak číst dokumentaci

- **Rozhodnutí** vysvětlují „proč“ a jsou závazná, dokud je nové rozhodnutí
  nenahradí.
- **Architektura, data a UI** popisují kontrakty a hranice, ne každý řádek kódu.
- **Vývoj** obsahuje příkazy, testy, build a release postup.
- **README** popisuje chování viditelné uživatelem.
- **Kód a testy** jsou zdrojem pravdy pro implementační detaily. Pokud se
  dokumentace a kód rozcházejí, oprav dokumentaci nebo kód; nenechávej obojí.

Odkazy do kódu míří na soubory a pojmenované symboly. Záměrně nepoužíváme
odkazy na konkrétní čísla řádků, protože ta rychle zastarají; hledej symbol
podle názvu uvedeného v [mapě kódu](code-map.md).

## Pracovní postup pro agenta

1. Přečti [rozhodnutí](decisions.md) a [mapu kódu](code-map.md).
2. Otevři konkrétní soubor a symbol z mapy; nehádej cestu ani API.
3. U změn dat, záloh nebo zdrojů projdi [data a zdroje](data-and-sources.md).
4. U změn UI projdi [UI](ui.md) a příslušné QML.
5. Doplň test a aktualizuj dokumentaci na správné vrstvě.
6. Spusť testy, `mypy`, `tests.test_typing` a při změně startu nebo UI i
   `main.py --check`.

## Poznámka k údržbě

Když měníš trvalé rozhodnutí, uprav [decisions.md](decisions.md). Když měníš
chování viditelné uživatelem, uprav [README.md](../README.md), [README.cs.md](../README.cs.md) a příslušný test.
Když měníš datový formát nebo veřejné API, uprav dokumentaci v této složce.
