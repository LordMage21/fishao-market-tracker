# Rozhodnutí projektu

Tento dokument zachycuje trvalá rozhodnutí, která určují směr FISHAO Marketu.
Není to changelog ani seznam všech implementačních detailů. Pokud nová změna
některé rozhodnutí mění, uprav tento dokument společně s kódem a testy.

Každé rozhodnutí má **kontext**, **rozhodnutí**, **důsledky** a odkazy do kódu.
Symboly hledej v [mapě kódu](code-map.md); odkazy na soubory jsou záměrně bez
čísel řádků.

Rozhodnutí popisují cílový stav. Pokud se kód ještě rozchází, je to dluh, který
se má dokončit, ne alternativní směr.

## 1. Offline-first a síť jen na vyžádání

**Kontext:** Aplikace má fungovat bez účtu, bez internetu a bez překvapení na
pozadí.

**Rozhodnutí:** Start, hledání, historie, odhady i zálohy fungují lokálně.
Veřejné zdroje se čtou pouze po výslovné akci uživatele. Aplikace sama
neaktualizuje ceny, neopakuje požadavky a nestahuje nic při startu.

**Důsledky:** Data mohou být starší než zdroj; uživatel to vidí v UI. Každá
síťová akce musí být ruční, viditelná a ideálně chráněná cooldownem.

**Kód:** [ui/app.py](../fishao_market/ui/app.py) (`main`, `_check`),
[ui/jobs.py](../fishao_market/ui/jobs.py) (`prepare`, `run_job`),
[sources.py](../fishao_market/sources.py).

## 2. Malý síťový rozpočet a žádné dotazy na jednotlivé ryby

**Kontext:** Veřejné zdroje jsou cizí servery a aplikace je fanouškovský nástroj,
ne scraper.

**Rozhodnutí:** Wiki trh se stahuje jedním požadavkem, katalog z verzovaných
assetů a Tracker po měsících. Nikdy se nedotazuje jednotlivá ryba. Při chybě se
automaticky neopakuje; při `429` se další archivní požadavky v dané aktualizaci
přeskočí. Odpověď je omezená na 4 MB i po rozbalení gzipu.

**Důsledky:** Některé funkce musí počkat na dávkové načtení. Nový zdroj nebo
parser musí respektovat stejný rozpočet a mít test počtu požadavků.

**Kód:** [sources.py](../fishao_market/sources.py) (`fetch_market`,
`fetch_estimates`, `fetch_tracker_history`, `fetch_catalog_details`),
[ui/jobs.py](../fishao_market/ui/jobs.py) (`tracker`, `sync_catalog`).

## 3. Data se při chybě nikdy nezničí

**Kontext:** Uživatelská historie je cennější než pohodlí automatické opravy.

**Rozhodnutí:** Chyba sítě, změna formátu nebo neplatný import nesmí změnit
uložená data. Zápisy jsou transakční. Záloha se před obnovou nejdřív celá ověří
a teprve potom nahradí tabulky. Neúplný wiki snímek se odmítne.

**Důsledky:** Operace mohou selhat viditelně a nechat data beze změny. Nová
operace musí být transakční a musí mít test, že po chybě zůstala původní data.

**Kód:** [store.py](../fishao_market/store.py) (`StoreError`,
`read_backup`, `validate_backup`, `Store._replace`),
[sources.py](../fishao_market/sources.py) (`SourceError`, `MarketClosed`,
`CatalogChanged`, `SourceHttpError`).

## 4. Jeden lokální SQLite model a přenosná JSON záloha

**Kontext:** Aplikace potřebuje rychlé lokální dotazy a současně přenositelná
data mezi počítači i verzemi.

**Rozhodnutí:** Kanonická data jsou v `fishao.sqlite3`. Uživatelská záloha je
verzovaný JSON (`format: 2`), který obsahuje katalog, odhady, denní ceny i
nastavení. První release je čistý start: aplikace vytvoří aktuální schéma a
přijímá jen současný formát zálohy i výjimek (`format: 2`); staré databáze a
starší formáty se nepřevádějí.

**Důsledky:** Změna schématu nebo formátu zálohy po prvním release vyžaduje
novou migraci a zvýšení `FORMAT`; do té doby se starší soubory odmítají.

**Kód:** [store.py](../fishao_market/store.py) (`SCHEMA`, `TABLES`,
`Store._prepare_schema`, `Store.export`, `Store.restore`),
[ui/app.py](../fishao_market/ui/app.py) (`_paths`),
[ui/jobs.py](../fishao_market/ui/jobs.py) (`prepare`).

## 5. Katalog je append-only a staré snímky musí zůstat validní

**Kontext:** Wiki může přidávat ryby, ale staré denní snímky nesmí zpětně
ztratit platnost.

**Rozhodnutí:** Katalog se nikdy nemaže. Nové ryby dostanou `catalog_added` a
do starších snímků se nepromítají. Pokud se dnes přidávají nové ryby a dnešní
wiki snímek už existuje, aplikace se ho pokusí doplnit; když to selže, nové ryby
začnou až dalším tržním dnem.

**Důsledky:** Synchronizace nesmí „opravovat“ historii ani doplňovat ceny za
dny, kdy ryba v katalogu ještě nebyla. Validace zálohy kontroluje úplnost
každého wiki snímku.

**Kód:** [store.py](../fishao_market/store.py) (`Store.add_catalog_fish`,
`Store._advance_catalog_added`, `validate_backup`),
[ui/jobs.py](../fishao_market/ui/jobs.py) (`sync_catalog`).

## 6. Cenový model: výchozí odhad, vlastní odhad a vzácnost

**Kontext:** Tracker je hlavní reference, ale aplikace musí umět spočítat odhad
i bez něj a vysvětlit, odkud čísla jsou.

**Rozhodnutí:** Výchozí odhad používá pevné konstanty aplikace. Vlastní odhad
používá uživatelskou konfiguraci. Oba používají vzácnost, lokace ryby,
faktor vzácnosti v kategorii a návnady. Základ ceny je
`global × base[vzácnost] × násobek`, kde násobek je nejlevnější lokace ryby
(`location_factors[id]`, jinak `1 + level_lokace / level_step`, Lucky Raft
jako level 0). Bez lokací se použije `1 + level / level_step`. Skutečná cena se
losuje uniformně mezi `range_low` a `range_high` násobkem tohoto základu. Výchozí
rozmezí je aktuální herní `0,8–1,3` (od 14. 12. 2026; dřívější širší `0,6–1,5`
zůstává dostupné v nastavení), takže obě hranice
jsou samostatná pole konfigurace i výjimky a uživatel je může změnit. Zářivá
cena se při čtení
odvozuje jako `round(3 × běžná cena)`, pokud pro daný den není přesný záznam;
odhady používají `shiny_factor` (výchozí 3). Přesná data mají přednost a
odvozené hodnoty se do databáze neukládají. Násobky návnad jsou uložené v mapě
`bait_factors`; výchozí je `{"monster": 2}`. U ryby s více návnadami se použije
nejnižší násobek a chybějící násobek se bere jako `1`. Hodnoty jsou kladná čísla,
takže násobek pod `1` cenu snižuje. Ceny zadané před 1. 12. 2026 se při importu
ze zdrojů přepočítávají na model vzácnosti trvale; nejde o jednorázovou migraci
databáze.

**Důsledky:** Změna konstanty nesmí přepsat historii. Odhad je pomůcka, ne
předpověď ani garance herních hranic. Rozmezí bylo ověřené na archivu 615 ryb
z wiki i Trackeru: kvantily pozorovaných cen odpovídají uniformnímu rozdělení
na zadaném intervalu a střed je `1,05` násobek základu. Konstanty, krok levelu
`40` i násobek zářivé ceny `3` tím zůstávají potvrzené. Násobek lokace je
před slevou, takže `global` se aplikuje i na něj; v dialogu se zobrazuje
i efektivní hodnota. Lokace se stejným levelem nelze z cen rozlišit, proto
mají stejný výchozí násobek a případný rozdíl může nastavit jen uživatel.
Výchozí hodnoty jsou přibalená data ve třech JSON souborech
(`price_defaults.json`, `bait_multipliers.json`, `location_multipliers.json`),
které aplikace načítá při startu; správce je tak při updatu marketu upraví
jedním commitem a release je obsahuje. Metadata zůstávají v přibalených JSON
souborech a synchronizace je ukládá jako override mapy. Konfigurace musí
obsahovat všechny klíče současného formátu.

**Kód:** [estimate.py](../fishao_market/estimate.py) (`DEFAULT_CONFIG`,
`normalize_config`, `estimate`, `location_multiplier`, `load_meta`,
`load_factors`, `load_baits`, `load_locations`, `load_fish_locations`,
`load_default_config`, `load_bait_multipliers`, `load_location_multipliers`),
[store.py](../fishao_market/store.py)
(`RARITY_PRICE_START`, `Store.fish_meta`, `Store.fish_factors`,
`Store.fish_baits`, `Store.locations`, `Store.fish_locations`).

## 7. Výjimky mění jen výpočet a mají tři vrstvy

**Kontext:** Některé ryby se ve hře chovají jinak než standardní vzorec a
uživatel může chtít konkrétní rybu doladit. Zároveň se nesmí plést „výchozí
hodnota ryby“ se „systémovou úpravou“.

**Rozhodnutí:** Platí tři vrstvy:

1. **Default** – hodnota z katalogu a konfigurace. Vlastní násobek lokace má
   výchozí `1`, což znamená „žádný vlastní násobek“: použije se násobek
   nejlevnější lokace ryby (u Flying Fish Seagull Harbor `2,5`).
2. **Systémová výjimka** – pravidlo hry uložené v aplikaci, u Flying Fish
   `location_factor: 2.0`, který přebije násobek lokace.
3. **Uživatelská výjimka** – volitelná úprava, která má přednost před systémovou.

Výjimky mění pouze výpočet, nikdy katalog ani historii. Reset u jednotlivého
pole vrátí jeho skutečnou výchozí hodnotu (`1` i u Flying Fish); potom se tlačítko
vypne a nedochází k přepínání mezi systémovou a výchozí hodnotou. Celkové tlačítko
**Obnovit** u výjimky odstraní uživatelskou vrstvu a vrátí systémovou hodnotu
(`2,0`). Systémové pravidlo se tedy nemaže, jen se nad něj položí uživatelská
vrstva. Vlastní násobek různý od `1` má přednost před lokacemi ryby; hodnota
přesně `1` znamená použít lokace. Export/import výjimek se týká jen uživatelských výjimek; systémová
pravidla jsou součástí aplikace. Hodnota, která se rovná zděděné, se nepovažuje
za změnu a neukládá se jako pevná.

Ve správci výjimek, v nabídce ryb i v editoru se celkový stav zobrazuje jednotně:
**Systémová**, **Vlastní**, nebo **Systémová · Vlastní**, když existují obě
vrstvy. Po obnovení uživatelské vrstvy se výjimka vrátí na **Systémová**.
Systémové pravidlo samo o sobě smazat nelze.

Jednotlivá pole nemají vlastní stavové popisky ani souhrny s výchozími hodnotami.
Pole obsahuje jen název, hodnotu a reset; stav výjimky nese celkový badge.
Logika hodnot a souhrnu ve správci je v `EXCEPTION_FIELDS`.

Návnady a lokace se v editoru nevybírají volným textem, ale z nabídky známých
typů v samostatném modálním dialogu. Ukládají se nadále klíče/ID, takže formát
exportu a importu zůstává kompatibilní; neznámé hodnoty z importu se zachovají.
Nastavení **Výpočet cen** (dříve Vlastní odhad) používá mapy násobků
`bait_factors` a `location_factors`; zadávají se v dialozích **Násobky návnad**
a **Násobky lokací**. U ryby s více návnadami platí nejnižší násobek, u lokací
nejlevnější z nich, včetně neupravených hodnot `1`. Výsledný sloupec se dál
jmenuje **Vlastní odhad**.

**Důsledky:** Přidání systémové výjimky znamená zapsat jen skutečně změněné
hodnoty. Defaulty se nekopírují do uložené výjimky, protože je už zná katalog a
konfigurace. Controller rozlišuje vrstvy `default`, `builtin` a `fixed` pro
výpočet a reset; pole v QML zobrazují jen hodnotu a reset. Stav výjimky a
souhrn ve správci se počítají na jednom místě v controlleru.

**Kód:** [fish_exceptions.json](../fishao_market/fish_exceptions.json),
[estimate.py](../fishao_market/estimate.py) (`load_builtin_exceptions`,
`normalize_exception`, `effective_exception`),
[ui/controller.py](../fishao_market/ui/controller.py) (`EXCEPTION_FIELDS`,
`exceptionFor`, `exceptionPreview`, `saveEstimateException`,
`deleteEstimateException`, `baitOptions`, `locationFactorRows`,
`saveCustomEstimate`, `saveLocationFactors`),
[ui/qml/BaitPickerField.qml](../fishao_market/ui/qml/BaitPickerField.qml),
[ui/qml/BaitPickerDialog.qml](../fishao_market/ui/qml/BaitPickerDialog.qml),
[ui/qml/BaitFactorsDialog.qml](../fishao_market/ui/qml/BaitFactorsDialog.qml),
[ui/qml/LocationFactorsDialog.qml](../fishao_market/ui/qml/LocationFactorsDialog.qml),
[store.py](../fishao_market/store.py) (`Store.estimate_exceptions`,
`Store.set_estimate_exception`),
[ui/qml/main.qml](../fishao_market/ui/qml/main.qml),
[ui/qml/EstimateValueField.qml](../fishao_market/ui/qml/EstimateValueField.qml),
[ui/qml/StateBadge.qml](../fishao_market/ui/qml/StateBadge.qml).

## 8. Samostatný export a import výjimek

**Kontext:** Výjimky jsou uživatelská konfigurace, kterou chce uživatel přenést
mezi instalacemi, aniž by musel obnovovat celou databázi.

**Rozhodnutí:** Export i import mají jednu vstupní akci, která nabídne volbu
mezi úplnou zálohou (ceny, katalog, nastavení) a samostatnými uživatelskými
výjimkami. Výjimky mají malý verzovaný JSON s `format`, `kind` a mapou
`exceptions`. Systémová pravidla se neexportují. Import nové výjimky přidá a
existující výjimky ponechá; pokud dojde ke konfliktu u stejné ryby, zeptá se, zda
konfliktní výjimky přepsat importovanými, nebo ponechat stávající. Neznámé ryby
přeskočí a nahlásí; neplatný soubor odmítne ještě před zápisem. Popisky voleb
jsou v dialozích nad tlačítky, aby bylo jasné, co které tlačítko dělá.

**Důsledky:** Formát výjimek je nezávislý na formátu plné zálohy. Stejný
verzovaný formát používá i přibalený `fish_exceptions.json`, takže soubor
vytvořený správcem lze ověřit a použít jako systémová pravidla nebo importovat
jako uživatelské výjimky. Import musí být transakční a nesmí změnit katalog ani
historii. Export nesmí zahrnout systémová pravidla, protože ta patří k verzi
aplikace.

**Kód:** [store.py](../fishao_market/store.py) (`read_exception_export`,
`Store.export_exceptions`, `Store.import_exceptions`),
[ui/jobs.py](../fishao_market/ui/jobs.py) (`run_job`),
[ui/controller.py](../fishao_market/ui/controller.py) (`fileAction`,
`importExceptions`, `resolveExceptionImport`),
[ui/qml/main.qml](../fishao_market/ui/qml/main.qml).

## 9. UI je PySide6/QML a QML mluví jen s objektem `Market`

**Kontext:** Je potřeba oddělit deklarativní rozhraní od datové a síťové logiky.

**Rozhodnutí:** QML nikdy nevolá SQLite ani síť přímo. Vidí pouze kontextovou
proměnnou `market`, tedy instanci `Market` z controlleru. `Market` drží stav,
fronty úloh a cooldowny; `jobs.py` provádí disk a síť; `store.py` a `sources.py`
jsou datová a síťová vrstva. Model tabulky je `Catalog`, data grafu `History`.

**Důsledky:** Nová UI akce jde přes slot nebo property na `Market`. Nová datová
operace patří do `Store`, nový síťový požadavek do `sources.py`. UI testy běží
headless s `QT_QPA_PLATFORM=offscreen`.

**Kód:** [ui/app.py](../fishao_market/ui/app.py) (`_engine`),
[ui/controller.py](../fishao_market/ui/controller.py) (`Market`),
[ui/jobs.py](../fishao_market/ui/jobs.py) (`run_job`),
[ui/catalog.py](../fishao_market/ui/catalog.py) (`Catalog`),
[ui/history.py](../fishao_market/ui/history.py) (`History`),
[ui/qml/main.qml](../fishao_market/ui/qml/main.qml).

## 10. Dvojjazyčné UI a barva není jediný nositel informace

**Kontext:** Uživatelé jsou čeští i angličtí a někteří nerozlišují barvy.

**Rozhodnutí:** Všechny viditelné texty mají českou i anglickou variantu a patří
do `text.py` nebo `ui/strings.py`. Změny cen a směr pohybu nesou i šipku nebo
znaménko, ne jen barvu. Přístupnost a testovatelnost zajišťují `objectName` a
`Accessible.name`.

**Důsledky:** Každá nová textová položka musí mít oba překlady. Nové ovládací
prvky musí mít stabilní `objectName` pro headless testy.

**Kód:** [text.py](../fishao_market/text.py),
[ui/strings.py](../fishao_market/ui/strings.py),
[ui/qml/CatalogPane.qml](../fishao_market/ui/qml/CatalogPane.qml),
[ui/qml/DetailPane.qml](../fishao_market/ui/qml/DetailPane.qml).

## 11. Herní HUD je pasivní a spouští se jen explicitně

**Kontext:** HUD má pomáhat u Johna, ale nesmí zasahovat do hry ani běžet bez
vědomí uživatele.

**Rozhodnutí:** Snímání se spouští globální zkratkou, funguje pouze pasivně ze
snímku okna a nikdy nečte paměť, neposílá vstupy do hry ani nepoužívá síť.
Na Windows a X11 se při ztrátě fokusu pauzne; na Waylandu jsou známá omezení
portálu a overlay. HUD je volitelná část, základní aplikace funguje bez něj.

**Důsledky:** HUD vyžaduje platformní adaptéry a může se chovat odlišně podle
prostředí. Změny musí respektovat, že aplikace nedostává ostatní klávesy, jen
oznámení o registrované zkratce. HUD engine je výhradně nativní Rust
([hud_rs/](../hud_rs/README.md)); Python drží jen tenký bridge a platformní
adaptér globální zkratky.

**Kód:** [hud/service.py](../fishao_market/hud/service.py) (`ShopHudService`),
[hud/rust_bridge.py](../fishao_market/hud/rust_bridge.py),
[hud/hotkey.py](../fishao_market/hud/hotkey.py),
[hud_rs/](../hud_rs/README.md).

## 12. Dokumentace popisuje rozhodnutí a kontrakty, ne každý detail

**Kontext:** Dokumentace snadno zastará, pokud opisuje každý pixel nebo každou
implementační větev.

**Rozhodnutí:** Trvalá rozhodnutí patří sem. Architektura, data a UI popisují
kontrakty a hranice. Vývoj obsahuje příkazy a release postup. Uživatelské
chování patří do README. Implementační detaily patří do kódu, docstringů a testů.
Odkazy do kódu mají být na soubory a symboly, ne na pomíjivá čísla řádků.

**Důsledky:** Při změně chování se aktualizuje jen relevantní vrstva dokumentace.
Dokumentace nesmí opisovat kód do posledního detailu; musí ale vždy umožnit najít
správné místo a pochopit důvod rozhodnutí.

## 13. Pravidla a výjimky jsou data, ne kód

**Kontext:** Hra se mění a aplikace má dlouhodobě odolat změnám bez velkých
updatů. Správce chce umět vytvořit nebo importovat výjimku jako JSON a uživatel
si má moci přizpůsobit odhad bez čekání na novou verzi aplikace.

**Rozhodnutí:** Cenová pravidla a výjimky jsou datový formát. Systémová pravidla
jsou v přibaleném `fish_exceptions.json` a načítají se při startu. Uživatelské
výjimky se ukládají do databáze a importují/exportují jako stejný verzovaný JSON.
Validace dokumentu je společná (`load_exception_document`, `load_exception_file`),
takže soubor vytvořený správcem lze použít jako systémová pravidla i jako import
uživatelských výjimek. Logika hodnot a souhrnu ve správci je v
`EXCEPTION_FIELDS`; QML obsahuje jen konkrétní vstupy, ne ruční popisky
změněných hodnot. Nová herní změna má být záznam v JSON, ne nová větev v Pythonu
nebo QML.

**Důsledky:** Systémové pravidlo se nikdy nekopíruje do uživatelské výjimky;
uživatelský import ho jen překryje uživatelskou vrstvou. První release přijímá
jen aktuální `format: 2`; budoucí změna schématu zvýší `format` a přidá
odpovídající migraci. Validace musí odmítnout neplatný soubor ještě před
zápisem. Přibalený JSON musí být součástí balíčku a testů.

**Kód:** [fishao_market/fish_exceptions.json](../fishao_market/fish_exceptions.json),
[estimate.py](../fishao_market/estimate.py) (`EXCEPTIONS_PATH`,
`load_exception_document`, `load_exception_file`, `load_builtin_exceptions`),
[store.py](../fishao_market/store.py) (`read_exception_export`,
`Store.export_exceptions`, `Store.import_exceptions`),
[ui/controller.py](../fishao_market/ui/controller.py) (`EXCEPTION_FIELDS`,
`exceptionFor`, `exceptionPreview`).

## 14. Typová kázeň a hranice Qt/QML

**Kontext:** Projekt je offline-first nástroj, kde chyba v datovém modelu nebo
v předání mezi Pythonem a QML může tiše poškodit ceny, historii nebo stav HUDu.
`AGENTS.md` proto vyžaduje kompletní anotace, konkrétní kolekce a vyhýbání se
`Any`. QML zároveň nemá typovanou obdobu `QVariantMap` ani JavaScriptového
objektu, takže část dynamických dat musí zůstat na hranici `var`.

**Rozhodnutí:** Všechny produkční i testovací funkce, metody a modulové
proměnné mají úplné typové anotace. Sdílené datové kontrakty jsou v
[types.py](../fishao_market/types.py) (`TypedDict`, aliasy pro ceny, metadata,
obrázky a QML mapy). Produkční kód musí projít `mypy` bez chyb a bez explicitního
`Any`; na třetí strany a Qt se používají `Protocol`, `cast` a úzké
`# type: ignore[...]` s odůvodněním. Testy se vůči PySide6 stubům nekontrolují
plným `mypy`, ale jejich anotace vynucuje [test_typing.py](../tests/test_typing.py).
QML používá konkrétní typy všude, kde to jde; `property var` je povolen jen pro
`QVariantMap`, JavaScriptový objekt, polymorfní `QObject` nebo `modelData`
delegáta a vždy musí mít komentář `Qt boundary:` s důvodem. QML typy `Market`,
`Catalog`, `History` a `ShopHudService` se registrují přes
`qmlRegisterUncreatableType`, aby šly v komponentách použít jako
`required property` a QML si je nemohlo omylem vytvořit samo.

**Důsledky:** Nová funkce nebo změněný datový kontrakt musí mít anotaci a projít
`mypy` i `test_typing.py`. Přidání nového textu nebo pole grafu zůstává levné:
patří do existující mapy a nemusí kvůli tomu vznikat nová QML `Property`.
Přísné odstranění všech `property var` by znamenalo přepsat mapy a seznamy na
`QObject`/`QAbstractListModel`; to je samostatné architektonické rozhodnutí, ne
součást běžné typové údržby. `Any` se nesmí objevit ani jako zkratka pro
platformní ctypes nebo Qt stuby.

**Kód:** [types.py](../fishao_market/types.py), [pyproject.toml](../pyproject.toml),
[requirements-dev.txt](../requirements-dev.txt),
[test_typing.py](../tests/test_typing.py), [ui/app.py](../fishao_market/ui/app.py)
(`register_qml_types`), [docs/development.md](development.md).

## 15. Statistiky od data a skrytý výchozí odhad

**Kontext:** Po zásadní změně cen nesmí stará historie zkreslovat Pozorované
rozpětí a Typickou cenu. Zároveň je výchozí odhad užitečný jako referenční
vrstva, ale nemá zaplňovat tabulku a graf, pokud ho uživatel nechce vidět.

**Rozhodnutí:** `stats_start` je volitelný ISO den, od kterého se včetně počítají
Pozorované rozpětí a Typická cena. Omezuje jen statistiky a hodnoty z nich
odvozené (změna vs typická, ziskovost); počet záznamů a celá čára historie
zůstávají. V grafu se datum vyznačí svislou čarou. Chybějící nastavení použije
výchozí den z `price_defaults.json` (`stats_from`; `null` znamená celou
historii), prázdná uložená hodnota je vědomá volba celé historie. Kalendář
výchozí den zvýrazňuje a tlačítko **Výchozí den** ho nastaví jedním klikem.

`show_default_estimate` je ve výchozím stavu `0`. Řídí pouze zobrazení výchozího
odhadu v tabulce a grafu; výpočty výchozí odhad nepoužívají. Ziskovost a ostatní
cenové výpočty používají horní hranici vlastního odhadu, včetně násobků návnad
a výjimek. Výchozí odhad se proto nemaže, jen skrývá.

**Důsledky:** Statistiky a zobrazení se ukládají do settings a JSON zálohy.
Skrytí výchozího odhadu je vratné a nesmí změnit výsledky výpočtů. Kalendář musí
umožnit návrat k celé historii. Testy pokrývají filtr statistik, svislou čáru,
výchozí skrytí i použití vlastního odhadu v ziskovosti.

**Kód:** [store.py](../fishao_market/store.py) (`STATS_START_KEY`,
`SHOW_DEFAULT_ESTIMATE_KEY`, `Store.summaries`, `Store.stats_start`,
`Store.show_default_estimate`), [ui/history.py](../fishao_market/ui/history.py)
(`set_stats_start`, `set_default_estimate_visible`, `frame`),
[ui/controller.py](../fishao_market/ui/controller.py) (`statsStart`,
`showDefaultEstimate`, `setStatsStart`, `setShowDefaultEstimate`),
[ui/qml/DayField.qml](../fishao_market/ui/qml/DayField.qml) (instance `statsStartField` v `main.qml`),
[ui/qml/EstimateFormulaDialog.qml](../fishao_market/ui/qml/EstimateFormulaDialog.qml).

## 16. Dvouvrstvé souborové dialogy na KDE/Plasmě

**Kontext:** Přibalený PySide6-Essentials neumí načíst systémový KDE platform
plugin, takže výchozí Qt `FileDialog` na KDE/Plasmě vypadá cize a nerespektuje
barevné téma aplikace. Zároveň musí výběr souborů zůstat neblokující a plně
multiplatformní (Windows, Linux X11/Wayland, macOS) bez nových runtime
závislostí.

**Rozhodnutí:** Souborové dialogy mají dvě úrovně:

1. **Primární (KDE/Plasma):** Když běží KDE/Plasma session a je dostupný
   `kdialog`, `Market.pickFile` ho spustí asynchronně v `QProcess`. Dítě dostane
   `XDG_CONFIG_HOME` na per-theme config složku, jejíž `kdeglobals` vychází
   z uživatelova vlastního souboru (zachovává fonty, styl widgetů i historii
   dialogu) s `[Colors:*]` a `[General] ColorScheme` přepsanými z aktivního
   tématu aplikace. Sourozenecké konfigurační položky jsou best-effort
   symlinkované a `XDG_DATA_HOME` zůstává beze změny, takže fungují i záložky
   (`user-places.xbel`). Proměnná `KDE_COLOR_SCHEME_PATH` se vědomě nepoužívá,
   protože v Plasma 6 neřídí paletu `kdialogu`.
2. **Fallback (ostatní platformy a selhání startu):** Pokud `kdialog` není
   dostupný nebo selže při startu či havaruje, controller emituje
   `fileDialogFallbackRequested` a QML otevře standardní `FileDialog`. Na KDE
   je díky `_prefer_portal_file_dialogs` preferován `xdg-desktop-portal-kde`
   (explicitní `QT_QPA_PLATFORMTHEME` jiné než `kde` a headless platformy se
   nemění). Zrušení dialogu uživatelem fallback nespouští.

**Důsledky:** Adaptér [ui/kde_dialog.py](../fishao_market/ui/kde_dialog.py) je
čistě stdlib bez Qt a bez Linux-only importů — na Windows a macOS pouze hlásí
nedostupnost a aplikace běží přes Qt `FileDialog`. Sestavení příkazu pro
`kdialog` používá POSIX cesty (`posixpath.join`) a unit testy v
[tests/test_kde_dialog.py](../tests/test_kde_dialog.py) i
[tests/test_ui.py](../tests/test_ui.py) musí procházet na Linuxu i Windows.

**Kód:** [ui/kde_dialog.py](../fishao_market/ui/kde_dialog.py),
[ui/controller.py](../fishao_market/ui/controller.py) (`pickFile`,
`fileDialogFallbackRequested`, `restoreChosen`),
[ui/app.py](../fishao_market/ui/app.py) (`_prefer_portal_file_dialogs`),
[ui/qml/main.qml](../fishao_market/ui/qml/main.qml),
[tests/test_kde_dialog.py](../tests/test_kde_dialog.py),
[tests/test_ui.py](../tests/test_ui.py).

## 17. Centrální C++20 HTTPS sync server a volitelná synchronizace při startu

**Kontext:** Aby desktopová aplikace zvládla automaticky udržovat plnou historii
cen i pro velké množství uživatelů (100 000+ požadavků denně) bez zatěžování
veřejné wiki a bez zátěže hostující VM, potřebuje extrémně úsporný read-only
distribuční server. Zároveň musí zůstat zachován offline-first princip z
rozhodnutí č. 1: aplikace nikdy nečeká na síť, při výpadku serveru funguje bez
omezení nad lokální SQLite databází a automatické dotazy na server musí jít v
Nastavení vypnout.

**Rozhodnutí:** Server v [server/](../server/README.md) je napsaný v C++20
(SQLite WAL + libcurl + zlib + vícevláknový Linux `epoll` s `SO_REUSEPORT` a
`writev`). Kanonická data (katalog, metadata, odhady, `wiki_days`, historie cen)
se ukládají v SQLite s monotónní revizí (`revision`). Při každé změně dat se
přesestaví neměnný objekt `PublishedState` obsahující předserializované a
překompimované (gzip) odpovědi pro `/api/v1/ping`, plný `/api/v1/sync` a
posledních 30 inkrementálních delt (`/api/v1/sync?since=<rev>`). HTTP vlákna
na horké cestě vůbec nešahají do SQLite a při shodné revizi (`since` nebo
`If-None-Match`) vrací okamžité `304 Not Modified`. Denní UTC plánovač stahuje
ceny z wiki a katalog jednou denně (mimo neděli) a Tracker best-effort.

Klient po dokončení lokálního startu spustí na dedikovaném vláknu jediný
neblokující HTTPS požadavek `GET /api/v1/sync?since=<rev>` (výchozí cíl
`https://fishao.kvalitak.me`, přepsatelné přes `FISHAO_SYNC_URL` včetně `off`).
Automatická synchronizace při startu je ve výchozím stavu zapnutá
(`server_sync_auto = "1"`), ale uživatel ji může kdykoliv vypnout v Nastavení
(`SettingsDialog.qml`); po vypnutí se neposílá žádný automatický požadavek.
Klient posílá pouze číslo své revize (žádná osobní data), validuje celý payload
před zápisem, ignoruje starší revize než lokální, slučuje data transakčně
(`Store.apply_server_sync`) a zachovává všechna uživatelská nastavení, výjimky
i ruční ceny (`wiki` > `manual` > `tracker`). Při výpadku sítě nebo serveru
přejde automatická synchronizace tiše do stavu `offline`, nepřepisuje aktivní
uživatelské zprávy v UI a neblokuje ruční aktualizaci z wiki ani Trackeru.
`--check` běží vždy s `auto_sync=False`.

**Důsledky:** Paměťová stopa serveru je pod ~15 MB RAM a obsluha požadavků z
RAM bez zámků SQLite snadno zvládne řádově tisíce požadavků za sekundu. Klient
stahuje po prvotní synchronizaci už jen malé denní delty (nebo `304`). Služba
běží pod neprivilegovaným uživatelem `fishao-sync` lokálně na `127.0.0.1:8080`
s `--trust-proxy` (`CF-Connecting-IP` / `X-Forwarded-For` z loopbacku) za
Cloudflare Tunnelem, který zajišťuje HTTPS (TLS) na veřejné doméně bez nutnosti
otevírat porty na VM.

**Kód:** [server/src/http_server.cpp](../server/src/http_server.cpp),
[server/src/store.cpp](../server/src/store.cpp),
[server/src/upstream.cpp](../server/src/upstream.cpp),
[server/src/scheduler.cpp](../server/src/scheduler.cpp),
[fishao_market/sources.py](../fishao_market/sources.py) (`fetch_server_sync`, `parse_server_sync`, `resolve_sync_url`),
[fishao_market/store.py](../fishao_market/store.py) (`Store.apply_server_sync`, `Store.server_sync_auto`, `Store.set_server_sync_auto`),
[fishao_market/ui/controller.py](../fishao_market/ui/controller.py) (`_start_server_sync`, `syncServer`, `serverSyncAuto`, `setServerSyncAuto`),
[fishao_market/ui/qml/SettingsDialog.qml](../fishao_market/ui/qml/SettingsDialog.qml).

## 18. Omezený export cen a volitelná obnova sloučením

**Kontext:** Uživatel chce exportovat jen ceny za určité období (např. přenést
nedávnou historii na jiný počítač nebo sdílet konkrétní rozsah), ale zároveň
nesmí nechtěně smazat historii mimo zvolené období. Dnešní obnova zálohy
nahrazuje všechny tabulky, takže omezená záloha obnovená bez volby by data mimo
rozsah zničila.

**Rozhodnutí:** Dialog exportu cen nabízí dvě volitelná pole dne **Od** a **Do**
(společná komponenta `DayField`, stejný kalendář jako statistiky). Rozsah je
inkluzivní; prázdné pole je otevřená hranice a obě prázdná pole znamenají celou
historii. Export s rozsahem filtruje pouze `observations` a jejich `wiki_days`
(bez toho by neúplný wiki snímek neprošel validací) a zapíše klíč `range`;
katalog, odhady a nastavení zůstávají celé. `validate_backup` ověří meze i to,
že žádná datovaná řada neleží mimo rozsah. Import cen má ve výchozím stavu
zaškrtnutou volbu **Sloučit historii cen**: obnova pak upsertuje katalog, wiki
dny a ceny a nemění místní nastavení ani odhady; odškrtnutá volba zachovává
původní úplné nahrazení. Omezený rozsah se neobnovuje „slepě" jako plná záloha,
protože o volbě sloučení rozhoduje uživatel až při importu.

**Důsledky:** Omezený export neobsahuje ceny mimo zvolený rozsah. Sloučení
záměrně nic nemaže, takže ceny mimo zálohu (i záznamy, které v záloze nejsou)
zůstanou. První release čte jen aktuální formát 2. Kalendář musí umožnit návrat
k celé historii.
Testy pokrývají filtrovaný export, validaci mezí, sloučení i plnou náhradu.

**Kód:** [store.py](../fishao_market/store.py) (`Store.export`,
`Store.restore`, `Store._merge`, `Store._replace`, `validate_backup`,
`_outside_range`), [ui/controller.py](../fishao_market/ui/controller.py)
(`setExportRange`, `restoreBackup`, `fileAction`),
[ui/jobs.py](../fishao_market/ui/jobs.py) (`run_job`),
[ui/qml/DayField.qml](../fishao_market/ui/qml/DayField.qml),
[ui/qml/main.qml](../fishao_market/ui/qml/main.qml) (`exportChoice`,
`importChoice`, `confirmRestore`), [tests/test_market.py](../tests/test_market.py),
[tests/test_ui.py](../tests/test_ui.py).

## 19. Velikost ryb je statická metadata a příprava budoucího cenového modelu

**Kontext:** Wiki uvádí u každé ryby nejmenší, průměrnou a největší délku
v centimetrech. Průměr není vždy střed mezi mezemi, takže ho nelze dopočítat.
Hra může v budoucnu cenu ryby počítat i z její velikosti, ale skutečné pravidlo
zatím není potvrzené.

**Rozhodnutí:** Velikosti jsou přibalená metadata v `fish_sizes.json` (stejný
formát jako `fish_meta.json`, `fish_factors.json` a `fish_baits.json`) s override
mapou `fish_size_extra` v nastavení. Ukládají se všechny tři hodnoty a průměr se
nikdy neodvozuje z mezí. Ve výjimce jdou přepsat všechny tři hodnoty jako
samostatná pole (`size_min`, `size_avg`, `size_max`); platí stejné tři vrstvy jako
u ostatních polí a pořadí se validuje nad výslednou sloučenou trojicí. Výpočet
ceny se zatím nemění – pole jsou příprava pro budoucí pravidlo. Velikost ryby se
nemění s trhem, proto ji centrální C++ sync server v aktuálním sync formátu
nepřenáší; zůstává součástí klienta a JSON zálohy.

**Důsledky:** Detail ryby zobrazuje `nejmenší–největší cm (Ø průměr)`. Ryba,
která ve wiki datech chybí, velikost nemá a UI zobrazí `—`; žádná hodnota se
nevymýšlí. Export i import výjimek používají výhradně `format: 2`. Plná záloha
zůstává `format: 2`, protože velikosti jsou jen volitelné klíče v nastavení.
Až bude herní pravidlo známé,
doplní se do `estimate()` a přepočet se může opřít o už uložená data.

**Kód:** [fish_sizes.json](../fishao_market/fish_sizes.json),
[estimate.py](../fishao_market/estimate.py) (`SIZES_PATH`, `load_sizes`,
`validate_sizes`, `normalize_exception`), [store.py](../fishao_market/store.py)
(`FISH_SIZE_EXTRA_KEY`, `Store.fish_sizes`, `Store.add_catalog_fish`,
`Store.update_catalog_fish`), [sources.py](../fishao_market/sources.py)
(`fetch_catalog_details`), [ui/controller.py](../fishao_market/ui/controller.py)
(`EXCEPTION_FIELDS`, `detailSize`, `_merged_sizes`),
[ui/qml/DetailPane.qml](../fishao_market/ui/qml/DetailPane.qml),
[ui/qml/main.qml](../fishao_market/ui/qml/main.qml),
[scripts/capture_meta.py](../scripts/capture_meta.py).

## 20. Ziskovost bere vyšší z odhadu a pozorovaného maxima

**Kontext:** Cílová cena pro dnešní ziskovost se skládala z pozorovaného maxima
a horní hranice odhadu. Jakmile byl odhad vyšší než maximum, používal se jejich
průměr. Nedávné časté změny herních cen ale dělají historii málo spolehlivou,
takže odhadu je třeba věřit víc než dřívějším pozorováním.

**Rozhodnutí:** Horní hrana pásma je `max(pozorované maximum, horní hranice
odhadu)`; když jedna složka chybí, použije se druhá. Původní průměrování zůstává
v kódu zakomentované s vysvětlením, aby byl důvod změny dohledatelný.
Ziskovost je pak pozice nabídky v pásmu, ne podíl k horní hraně:
`100 × (nabídka − dolní) / (horní − dolní)`, oříznuto na 0–100. Dolní hrana je
`min(nejmenší pozorovaná cena, spodní hranice odhadu)`; nulové pásmo (obě hrany
stejné) dává `100 %` jen nabídce na hraně nebo nad ní. Zelená hranice zůstává
90 %. Týká se tabulky i herního HUDu, protože oba používají `Fish.sale_score`.

**Důsledky:** `0 %` teď znamená nejhorší známou cenu a `100 %` nejlepší, takže
nízká nabídka už nevypadá jako dobrá (dřív minimum pásma ukazovalo i 67–75 %).
Cena pod pásmem se zobrazí jako `0 %`, nad ním jako `100 %`. Zelená hranice 90 %
je nově „horních 10 % pásma“, takže je dosažitelná obtížněji než u poměru k cíli.
Pozorované rozpětí se počítá jen od `stats_start`, takže změna data posune
i pásmo ziskovosti. Změna nemění uložená data ani zálohy; sloupec `sale_target`
v materializovaných HUD datech dál nese horní hranu.

**Kód:** [store.py](../fishao_market/store.py) (`Fish.sale_observed_high`,
`Fish.sale_target_for`, `Fish.sale_floor_for`, `Fish.sale_score`),
[ui/catalog.py](../fishao_market/ui/catalog.py),
[ui/strings.py](../fishao_market/ui/strings.py) (`sale_score_text`,
`sale_score_tone`), [hud_rs/src/shop/db.rs](../hud_rs/src/shop/db.rs)
(`FishHudMetric.sale_score`, `sale_score_tone`). HUD zobrazuje předpočítané
skóre přímo z `fish_hud_metrics`; žádná čísla ze obrazovky nečte.

## 21. C++20 prototyp HUD capture (zrušeno před prvním release)

**Kontext:** Před Rust HUDem ověřoval platformní snímání obrazovky samostatný
C++20 prototyp v `hud_cpp/` (X11 XShm, Wayland PipeWire, Windows WGC/DXGI).

**Rozhodnutí:** Prototyp splnil svou ověřovací roli a byl nahrazen Rust crate
`hud_rs/` (rozhodnutí č. 22). Před prvním release byla složka `hud_cpp/`, její
CI job i všechny odkazy z dokumentace odstraněny.

**Důsledky:** V repozitáři zůstává jediná implementace herního HUDu v `hud_rs/`.

## 22. Rust základ pro nativní HUD capture (`hud_rs/`) bez OpenCV

**Kontext:** C++20 prototyp ověřil platformní přístupy na Linuxu i Windows, ale
ruční správa CMake, MSVC SDK hlaviček, WinRT ABI a PipeWire/GLib paměti
komplikuje build i další vývoj. Preferujeme snímání samotného okna hry FISHAO
(s čistým fallbackem na celý monitor) a udržení celého pipeline bez OpenCV.

**Rozhodnutí:** Herní HUD je od prvního release výhradně Rust crate
[hud_rs/](../hud_rs/README.md) se společným traitem `CaptureBackend`, paměťově bezpečnými typy `Frame` /
`FrameView` (normalizace BGRA/BGRX/RGBA → RGB24 s ohledem na stride) a nulovou
závislostí na OpenCV:

- **Režim snímání (`CaptureMode::Auto`):** výchozí režim preferuje snímání
  pouze okna FISHAO (`Window`) a při nedostupnosti čistě přepíná na `Monitor`.
  Oba režimy lze vybrat i explicitně.
- **Linux Wayland:** `ashpd` (XDG Desktop Portal `ScreenCast`) + `pipewire-rs`
  push stream s perzistencí `restore_token` a čistým ukončením přes kanál
  vlákna.
- **Linux X11:** čistý Rust `x11rb` + MIT-SHM + RandR + EWMH vyhledávání okna
  podle titulku i `WM_CLASS` (přepínač `FISHAO_HUD_LINUX_BACKEND=wayland|x11`).
- **Windows:** oficiální crate `windows` (Win32 + WinRT bez nutnosti C++
  kompilátoru). Režim `window` používá WGC + D3D11 s automatickým vypnutím
  žlutého rámečku na Win11 22H2+ (`IsBorderRequired = false`), upozorněním v
  `mode_warning()` pro starší Windows 10 a fallbackem na `PrintWindow`/GDI.
  Režim `monitor` používá DXGI Desktop Duplication s fallbackem na GDI `BitBlt`.
- **Offline testy:** `FileReplayBackend` podporuje PPM (P6) i PNG přes čistě
  rustovou crate `png`.

**Důsledky:** Sestavení i testování na Windows a Linuxu se zjednodušuje na
`cargo test` a `cargo build --release`. Build aplikace vyžaduje Rust toolchain a
chybějící binárka je fatální chyba buildu i `--check`.

**Kód:** [hud_rs/Cargo.toml](../hud_rs/Cargo.toml),
[hud_rs/src/capture/mod.rs](../hud_rs/src/capture/mod.rs),
[hud_rs/src/capture/types.rs](../hud_rs/src/capture/types.rs),
[hud_rs/src/capture/file_replay.rs](../hud_rs/src/capture/file_replay.rs),
[hud_rs/src/capture/linux.rs](../hud_rs/src/capture/linux.rs),
[hud_rs/src/capture/windows.rs](../hud_rs/src/capture/windows.rs),
[hud_rs/src/main.rs](../hud_rs/src/main.rs),
[hud_rs/tests/capture_integration.rs](../hud_rs/tests/capture_integration.rs).

## 23. Materializované metriky v SQLite a živé napojení Rust HUDu pod globální zkratku

**Kontext:** Aby Rust HUD ([hud_rs/](../hud_rs/README.md)) mohl sloužit přímo pod
globální zkratkou `Ctrl+Alt+H` a tlačítkem **Herní HUD**, nesmí duplikovat
Pythoní vzorce vlastního odhadu, výjimek, násobků návnad ani filtru `stats_start`.
Python zůstává jen jako tenký launcher a držitel platformní globální zkratky.

**Rozhodnutí:**

1. **Odvozená tabulka `fish_hud_metrics` v `fishao.sqlite3`:** ukládá pro každou
   rybu a variantu `(fish_id, shiny)` předpočítané hodnoty (`today_price`,
   `observed_low/high`, `typical_price`, `custom_low/high`, `sale_target`,
   `sale_score`, `sale_score_tone`, `updated_at`). Tabulka se **nepřidává do
   `TABLES`**, takže formát JSON zálohy v2 zůstává nedotčený. Přepočet
   (`Store.refresh_hud_metrics()` / interně `Store._write_hud_metrics()`) běží
   atomicky uvnitř stejné SQLite transakce při každé změně cen, katalogu,
   synchronizace, vlastního odhadu, `stats_start`, výjimek i obnovy zálohy a
   při startu aplikace (`jobs.prepare`). Prahy tónu (`>= 90` → `good`,
   `>= 65` → `mid`, `< 65` → `low`, `None` → `neutral`) počítá Python
   (`hud_score_tone` v `store.py`, shodně s `ui/strings.py`); Rust je jen čte
   z `fish_hud_metrics`.
2. **Read-only SQLite čtečka a `--hud-stream` v `hud_rs/`:** modul `shop/db.rs`
   (`rusqlite` s `bundled`) otevírá `fishao.sqlite3` jen pro čtení
   (`SQLITE_OPEN_READ_ONLY | SQLITE_OPEN_NO_MUTEX`, `busy_timeout=200ms`) a přes
   `PRAGMA data_version` + mtime automaticky hot-reloaduje změny z hlavní
   aplikace. Modul `shop/stream.rs` (`--hud-stream`) páruje ikony ryb (`FMD3`,
   viz rozhodnutí č. 26)
   a bere min/max/výhodnost přímo z `fish_hud_metrics`; čísla ze obrazovky
   nečte. Posílá kompaktní JSON-lines události (`status`, `frame`, `error`)
   s deduplikací snímků, podporuje deterministický `--replay` režim a čistě se
   ukončí při zavření `stdin` nebo na signál (`SIGINT`/`SIGTERM`).
3. **Python bridge (`fishao_market/hud/rust_bridge.py`):** `ShopHudService`
   spustí `fishao-hud-rs --hud-stream --native-overlay` při stisku globální
   zkratky (`Ctrl+Alt+H`); zkratku registruje platformní adaptér
   `fishao_market/hud/hotkey.py`. Binárka a `fish_icon_descriptors.bin` jsou
   povinné; při jejich absenci HUD zobrazí chybu a nespustí se. Výsledky jdou
   přímo do nativního Rust overlaye a v `diagnosticsText` se zobrazí prefix
   `Rust HUD ·`.

**Důsledky:** Rozpoznávání ryb a načítání metrik pro 615 ryb běží nativně v
Rustu bez OpenCV a bez duplikace cenové logiky; přepočet všech 1 230 řádků v
SQLite trvá ~20 ms. Zastavení snímání nebo zavření aplikace zavře `stdin`
podprocesu, takže nezůstávají žádné zombie procesy.

**Kód:** [fishao_market/store.py](../fishao_market/store.py)
(`FishHudMetric`, `hud_score_tone`, `Store.refresh_hud_metrics`,
`Store.hud_metrics`), [fishao_market/ui/jobs.py](../fishao_market/ui/jobs.py)
(`prepare`), [fishao_market/hud/rust_bridge.py](../fishao_market/hud/rust_bridge.py),
[fishao_market/hud/service.py](../fishao_market/hud/service.py)
(`ShopHudService`), [fishao_market/hud/hotkey.py](../fishao_market/hud/hotkey.py),
[fishao_market/ui/controller.py](../fishao_market/ui/controller.py)
(`Market`), [hud_rs/src/shop/db.rs](../hud_rs/src/shop/db.rs),
[hud_rs/src/shop/stream.rs](../hud_rs/src/shop/stream.rs),
[hud_rs/src/main.rs](../hud_rs/src/main.rs),
[hud_rs/tests/hud_stream_tests.rs](../hud_rs/tests/hud_stream_tests.rs),
[tests/test_rust_bridge.py](../tests/test_rust_bridge.py).

## 24. Nativní rustový modulární HUD overlay („1 kostička × N → 1 stabilní 7-slotový canvas“)

**Kontext:** Přestože snímání, segmentace 1–7 řádků a rozpoznávání ryb (`FMD2`)
už běžely v Rustu (rozhodnutí č. 23), samotné vykreslování overlaye stále šlo
přes JSON rouru do Pythonu, Qt `QPainter` / QML a jednorázové `wl_shm` buffery.
To způsobovalo zpoždění zejména u překryvových stylů (`inline_pills`,
`corner_gauge`), kompozitorové resize/unmap animace při změně počtu řádků a
dvojí zmenšování výšky při méně než 7 viditelných rybách (Pythoní `_body_height`
násobilo už oříznutý `list_box` z Rustu podruhé poměrem `N / 7`).

**Rozhodnutí:** Celé vykreslování i zobrazování overlaye se přesouvá do nativní
Rust binárky `fishao-hud-rs` (`--hud-stream --native-overlay`):

1. **Modulární 1-řádkový renderer (`hud_rs/src/overlay/render.rs`, `layout.rs`):**
   všech 4 stylů (`inline_pills`, `corner_gauge`, `floating_tabs`, `side_panel`)
   se skládá z jedné znovupoužitelné řádkové „kostičky“ podle přesných souřadnic
   `DetectedRow.rect` pro `1..7` viditelných ryb (referenční návrhy v
   `docs/images/hud-tiles/`). Pure-Rust premultiplied ARGB32 (`[B, G, R, A]`)
   rasterizace s `fontdue` bez OpenCV a bez Qt.
2. **Stabilní 7-slotový canvas bez animací:** nativní overlay drží stálou výšku
   pro 7 slotů (`7 × list_box.width × 0.0984`); nevyužité sloty `(N+1..7)` a
   stav zavřeného obchodu se pouze vymažou na `alpha = 0` (`0x00000000`).
   Kompozitor (KWin/Wayland, X11, Win32) tak při filtrování `7 → 2 → 1` ryb
   nikdy nespouští resize ani map/unmap animace.
3. **Nativní multiplatformní click-through backendy (`hud_rs/src/overlay/`):**
   - **Linux Wayland (`wayland.rs`):** čistý Rust `zwlr_layer_shell_v1` s
     double-buffered `wl_shm` ringem (2 recyklované `memfd` buffery), prázdným
     `wl_region` a nulovým znovuvytvářením surface.
   - **Linux X11 (`x11.rs`):** 32-bit ARGB override-redirect okno přes `x11rb` +
     prázdný `SHAPE` input region.
   - **Windows (`windows.rs`):** Win32 `WS_EX_LAYERED | WS_EX_TRANSPARENT |
     WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW`, recyklovaná 32bpp
     DIB sekce, `UpdateLayeredWindow(ULW_ALPHA)` a `WDA_EXCLUDEFROMCAPTURE`.
4. **Živé řízení přes `stdin`:** hlavní PySide6/QML aplikace neotevírá žádné
   QML HUD okno; změny stylu, průhlednosti a jazyka posílá živě JSON příkazy na
   `stdin` (`set_style`, `set_opacity`, `set_lang`). Pro režim `Monitor` maskuje
   `hash_rgb_grid` footprint překryvových stylů. Nativní overlay je jediná
   prezentace HUDu; Python QML renderer byl před prvním release odstraněn.

**Důsledky:** Překreslení všech 4 stylů probíhá v jednotkách milisekund přímo v
Rust procesu bez Python/Qt režie a bez animací při změně počtu řádků `1..7`.
Offline kontrola vizuálu je možná příkazem `--replay <png> --render-preview <out.png>`.

**Kód:** [hud_rs/src/overlay/mod.rs](../hud_rs/src/overlay/mod.rs),
[hud_rs/src/overlay/layout.rs](../hud_rs/src/overlay/layout.rs),
[hud_rs/src/overlay/render.rs](../hud_rs/src/overlay/render.rs),
[hud_rs/src/overlay/wayland.rs](../hud_rs/src/overlay/wayland.rs),
[hud_rs/src/overlay/x11.rs](../hud_rs/src/overlay/x11.rs),
[hud_rs/src/overlay/windows.rs](../hud_rs/src/overlay/windows.rs),
[hud_rs/src/shop/stream.rs](../hud_rs/src/shop/stream.rs),
[hud_rs/src/main.rs](../hud_rs/src/main.rs),
[fishao_market/hud/rust_bridge.py](../fishao_market/hud/rust_bridge.py),
[fishao_market/hud/service.py](../fishao_market/hud/service.py).

## 25. První release: Rust-only HUD, jediný formát dat a čistý repozitář

**Kontext:** Projekt dosud neměl release; kód obsahoval paralelní C++ prototyp,
Pythoní HUD engine s OCR a fallbacky, migrace starých databází a datové archivy
mimo provoz aplikace. To zbytečně zvětšovalo balík i riziko chyb při prvním
vydání.

**Rozhodnutí:** Před prvním release bylo odstraněno:
- `hud_cpp/` jako mrtvý prototyp, celý Pythoní HUD engine `fishao_market/shop/`
  (detekce, OCR, renderer, QML okno) i jeho závislosti; HUD engine je jen
  `hud_rs/` včetně nativního overlaye. HUD rozpoznává pouze rybu (`FMD3` ikona,
  viz rozhodnutí č. 26)
  a min/max/výhodnost bere z `fish_hud_metrics`; žádné rozpoznávání ceny ani
  počtu ze screenshotu neexistuje. Globální zkratka zůstává v tenkém Python
  adaptéru `fishao_market/hud/hotkey.py`,
- zpětné kompatibility: migrace DB v1→v2, přebírání `quick.sqlite3` a
  `market.sqlite3`, záloha/výjimky formátu 1, `monster_factor`, `market_start`,
  jednorázový příznak `rarity_prices_v1`, fallback čtení DB bez `fish_hud_metrics`
  a staré OCR/API varianty serveru,
- nepoužívané Cargo závislosti/features a starý `scripts/bench_shop.py`;
- staré archivy v `data/`; ponechána je jediná nová validní záloha `format: 2`.
  Server se seeduje z catalog-only `fishao_market/seed.json` a historii si
  doplňuje vlastním plánovačem.

**Důsledky:** Výsledkem je jeden datový a HUD kontrakt pro první release.
Budoucí změna formátu už bude vyžadovat skutečnou migraci a zvýšení `FORMAT`.
Build vyžaduje Rust toolchain a ověřuje přítomnost binárky v balíku.

## 26. FMD3: pevný rámeček, sdružený histogram a jádro pixelů při rozpoznávání ryb

**Kontext:** Původní `FMD2` matcher těsně ořízl největší komponentu ikony a
natáhl ji na pevnou mřížku, takže poměr stran nehrál roli; barevné rysy byly tři
marginální histogramy L/a*/b* a barvy se počítaly ze všech pixelů masky včetně
antialiasingu a stínu. U protáhlé ryby, jako je Jehlice modropruhá, proto mohla
v herním obchodě vyhrát tvarově i barevně odlišná ryba (Hlaváč), přestože její
správná shoda byla ve stage 1 první.

**Rozhodnutí:**
1. **Pevný rámeček místo tight-cropu.** Ikona se ořezává pevným rámečkem
   `ICON_FRAME_LEFT/RIGHT/TOP/BOTTOM` (`0.010..0.236 × 0.075..0.925` řádku),
   změřeným z herního fit-boxu (střed `cx≈0.123`, `cy≈0.50`, max šířka
   `0.226·rw`, max výška `~0.85·rh`). Reference i dotaz se mapují na stejnou
   mřížku 32×12 bez roztažení, takže délka a tloušťka ryby zůstanou porovnatelné.
2. **Jádro pixelů pro barvu.** Barevné rysy a histogram se počítají z masky
   erodované o 1 px, jejíž pixely mají `L1(pixel, row_bg) ≥ 80`; tím se potlačí
   okraje karty, stín a bílé odlesky. Tvar (occupancy) zůstává z celé masky.
3. **Sdružený histogram a*×b* (6×8) + L.** Nahrazuje tři nezávislé marginály,
   takže zůstane informace, které odstíny se vyskytují společně.
4. **Bez OCR názvu a bez confidence gate.** Sporné případy zůstávají věcí
   matcheru, ne přídavné kontroly; `confidence` se dál jen emituje.
5. **Formát `FMD3`** (záznam 1600 B) nahrazuje `FMD2`; starý soubor matcher
   odmítne s výzvou k regeneraci `scripts/capture_fish_icons.py`.
6. **Přenos dat HUD ↔ DB beze změny.** `FishHudDb`, `StreamRow` a protokol
   `--hud-stream` zůstávají stejné jako po PR #33; mění se jen to, jak matcher
   získá `fish_id`.
7. **Řádek nezávislý na pořadí ryby.** Rámeček ikony se kotví na teoretický
   pitch `std_row_h = list_width * 0.0984`, ne na výšku detekovaného řádkového
   slicu (ten je 60 px pro jediný filtrovaný řádek, 63 px uprostřed a 68 px na
   konci seznamu). Pozadí karty se odhaduje z celořádkového mediánu čistých
   řádků a přes řádky zakryté rybou se lineárně interpoluje; globální medián
   nestačí, protože vertikální gradient karty je od něj vzdálený víc než práh
   flood-fillu a u dlouhých ryb (žralok, jehlice, řasovník) se do masky
   přimíchaly krémové pásy.

**Důsledky:** Rozpoznávání je robustnější vůči extrémně protáhlým a tenkým
rybám a barvy nejsou zkreslené okraji karty; cena je opět pouze důsledek
správného `fish_id` z `fish_hud_metrics`. Vyžaduje přegenerovat
`fishao_market/fish_icon_descriptors.bin`.

**Kód:** [hud_rs/src/shop/icon_matcher.rs](../hud_rs/src/shop/icon_matcher.rs),
[hud_rs/src/shop/segment.rs](../hud_rs/src/shop/segment.rs),
[scripts/capture_fish_icons.py](../scripts/capture_fish_icons.py),
[fishao_market/fish_icon_descriptors.bin](../fishao_market/fish_icon_descriptors.bin),
[hud_rs/tests/shop_tests.rs](../hud_rs/tests/shop_tests.rs),
[tests/test_fish_icon_descriptors.py](../tests/test_fish_icon_descriptors.py).

## 27. Bundlované WebP miniatury ryb v katalogu a detailu

**Kontext:** Aplikace měla u názvů ryb jen text; wiki PNG zdroje (~20 MB)
zůstávaly v gitignored cache `local_data/fish_icons/` kvůli generování
deskriptorů ikon pro HUD, takže v aplikaci žádné obrázky nebyly.

**Rozhodnutí:** Do balíku se přidají statické WebP miniatury všech 615 ryb:
- šířka 160 px, kvalita 85, oříznuté na alfa-bbox, alfa kanál zachován,
  cesta `fishao_market/ui/assets/fish/{id}.webp` (celkem ~3,25 MB),
- generuje je `scripts/make_fish_thumbnails.py` z lokální PNG cache (volitelně
  `--download`); PNG ani skript se nespouští při buildu, assety jsou commitnuté,
  takže aplikace zůstává offline a `scripts/FishaoMarket.spec` je přibaluje
  automaticky přes celý adresář `ui/assets`,
- katalog (`CatalogPane.qml`) má nový první sloupec před jménem (`fishImage`,
  64×44 px, zdroj `"../assets/fish/" + fishId + ".webp"`), hlavička má
  odpovídající prázdný spacer; detail (`DetailPane.qml`) zobrazuje `detailFishImage`
  nalevo od jména a přepínače zářivá/běžná, vysoký přes oba řádky.

**Důsledky:** Uživatel vidí obrázek ryby bez sítě a bez změny datového modelu
(fishId už je role katalogu); aplikace roste jen o ~3 MB. Zářivá varianta používá
stejný sprite jako běžná.

**Kód:** [scripts/make_fish_thumbnails.py](../scripts/make_fish_thumbnails.py),
[fishao_market/ui/assets/fish/](../fishao_market/ui/assets/fish/),
[fishao_market/ui/qml/CatalogPane.qml](../fishao_market/ui/qml/CatalogPane.qml),
[fishao_market/ui/qml/DetailPane.qml](../fishao_market/ui/qml/DetailPane.qml),
[tests/test_fish_thumbnails.py](../tests/test_fish_thumbnails.py).

## 28. Verzování a vydávání: SemVer, jednotný zdroj verze a GitHub Releases

**Kontext:** Projekt míří k prvnímu veřejnému vydání (1.0.0). Bylo potřeba
sjednotit číslo verze mezi Pythonem, Rust HUDem a budoucími vydáními, aby
uživatel poznal verzi v UI a web mohl nabízet aktuální balíčky ke stažení.

**Rozhodnutí:**
- Aplikace používá **SemVer** `MAJOR.MINOR.PATCH`, tagy na GitHubu `vX.Y.Z`
  (anotované, po vydání se nepřesouvají). `MAJOR` znamená nekompatibilní změnu
  datového formátu (`FORMAT` zálohy) nebo synchronizačního protokolu; `MINOR`
  zpětně kompatibilní funkce; `PATCH` opravy. Verze aplikace a `FORMAT` zálohy
  jsou oddělené.
- Jediným zdrojem verze je `fishao_market.__version__`; stejnou hodnotu musí
  mít `hud_rs/Cargo.toml` (server má vlastní verzi v CMake) a sekce v
  `CHANGELOG.md`. Shodu hlídá `tests/test_version.py` a release workflow.
- Verze se zobrazuje v patičce hlavního okna (`appVersionLabel`) a předává se
  do `QGuiApplication.applicationVersion`.
- Vydání vzniká z tagu `vX.Y.Z` přes `.github/workflows/release.yml`: ověří
  verzi, sestaví Windows instalátor (Inno Setup) a Linux AppImage, spočítá
  SHA-256 a vytvoří draft GitHub Release s assety a vygenerovaným `latest.json`
  pro web `fishao.kvalitak.me`. Po kontrole se draft publikuje.
- Web načítá `downloads/latest.json` (verze, URL na GitHub assety, velikost,
  SHA-256, dvojjazyčný changelog); manifest generuje
  `scripts/make_release_manifest.py`.

**Důsledky:** Release vyžaduje shodu verzí, Rust toolchain a veřejný GitHub
repozitář (assety musí být veřejně dostupné). Instalátory nejsou podepsané
(SmartScreen varování), ale obsahují SHA-256 v manifestu.

**Kód:** [fishao_market/__init__.py](../fishao_market/__init__.py),
[hud_rs/Cargo.toml](../hud_rs/Cargo.toml),
[CHANGELOG.md](../CHANGELOG.md),
[.github/workflows/release.yml](../.github/workflows/release.yml),
[scripts/FishaoMarket.iss](../scripts/FishaoMarket.iss),
[scripts/make_appimage.sh](../scripts/make_appimage.sh),
[scripts/make_release_manifest.py](../scripts/make_release_manifest.py),
[tests/test_version.py](../tests/test_version.py).

## 29. Serverová vrstva výchozích hodnot výpočtu a systémových výjimek

**Kontext:** Při herních změnách výkupního vzorce (globální koeficient, základy
vzácností, rozmezí, násobky návnad nebo lokací) a systémových výjimek musel
uživatel dřív čekat na nový release aplikace, nebo hodnoty ručně přepisovat.
Zároveň musí zůstat zachována uživatelská konfigurace i uživatelské výjimky,
offline-first provoz při výpadku serveru a jediný zdroj pravdy pro výchozí data.

**Rozhodnutí:**
- Jediným zdrojem pravdy jsou přibalené soubory v `fishao_market/`:
  `defaults/price_defaults.json` (vzorec + `stats_from`),
  `defaults/bait_multipliers.json`, `defaults/location_multipliers.json`
  a `fish_exceptions.json` (systémové výjimky). Server nemá vlastní duplicitní
  kopii defaults; `install.sh` z těchto souborů pouze seeduje `--pricing-dir`
  (v produkci `/var/lib/fishao-sync/pricing`), pokud v něm ještě nejsou.
- C++20 server čtyři soubory validuje a skládá do jednoho dokumentu
  (`format: 1`, `kind: "fishao-market-pricing"`, sekce `price_defaults`,
  `bait_multipliers`, `location_multipliers`, `exceptions`) na
  `GET /api/v1/pricing` s `ETag`/`304`, gzipem a hot-reloadem (`PricingConfigStore`)
  bez restartu služby; chybná úprava na disku ponechá poslední platnou sekci.
- Klient stahuje celý dokument jedním požadavkem s `If-None-Match` (ETag v
  `server_pricing_etag`); odpověď `304` znamená žádný zápis. Neplatná odpověď
  nebo výpadek sítě nechá lokální data beze změny.
- Vrstvení: přibalené defaults (offline základ) → serverové override
  (`price_defaults_override`, `bait_multipliers_override`,
  `location_multipliers_override`, `system_exceptions_override`) → uživatelský
  `custom_estimate` a uživatelské `estimate_exceptions`, které mají vždy
  přednost. Server nikdy nepřepisuje uživatelskou konfiguraci ani uživatelské
  výjimky; **Obnovit výchozí** vrátí efektivní serverový default.
- Systémové výjimky ze serveru nahrazují přibalená pravidla jako systémová
  vrstva; uživatelská výjimka je stále přebíjí. Změna kteréhokoli overridu
  přepočítá `fish_hud_metrics`.
- Zpětná kompatibilita: sekce payloadu jsou volitelné, takže starší server bez
  `exceptions` nebo starší pricing adresář bez `fish_exceptions.json` funguje
  dál a chybějící sekce ponechá stávající override beze změny; uživatelské
  zálohy a nastavení z 1.0.0 zůstávají čitelné.
- V Nastavení je jediný přepínač `pricing_auto_sync` (výchozí `True`). Při startu
  se stahuje jen když je zapnutý i `server_sync_auto` a je nakonfigurovaná URL;
  ruční synchronizace stahuje vždy. `--check` ani offline režim server
  nekontaktují. Záloha validuje override klíče i `pricing_auto_sync`.

**Důsledky:** Správce dokáže zareagovat na vyvážení cen i systémové výjimky ve
hře úpravou souborů na serveru bez vydávání nové verze aplikace, zatímco
uživatelé nepřicházejí o vlastní úpravy. Přibalené soubory zůstávají základem
pro čerstvou instalaci, offline provoz a další build.

**Kód:** [fishao_market/defaults/price_defaults.json](../fishao_market/defaults/price_defaults.json),
[fishao_market/defaults/bait_multipliers.json](../fishao_market/defaults/bait_multipliers.json),
[fishao_market/defaults/location_multipliers.json](../fishao_market/defaults/location_multipliers.json),
[fishao_market/fish_exceptions.json](../fishao_market/fish_exceptions.json),
[server/src/pricing_config.hpp](../server/src/pricing_config.hpp),
[server/src/pricing_config.cpp](../server/src/pricing_config.cpp),
[server/src/http_server.cpp](../server/src/http_server.cpp),
[server/deploy/install.sh](../server/deploy/install.sh),
[fishao_market/estimate.py](../fishao_market/estimate.py),
[fishao_market/sources.py](../fishao_market/sources.py),
[fishao_market/store.py](../fishao_market/store.py),
[fishao_market/ui/jobs.py](../fishao_market/ui/jobs.py),
[fishao_market/ui/controller.py](../fishao_market/ui/controller.py),
[fishao_market/ui/qml/SettingsDialog.qml](../fishao_market/ui/qml/SettingsDialog.qml).

## 30. Ruční ceny se přidávají a mažou z detailu ryby, mazat lze jen vlastní

**Kontext:** Zadávání ceny ze hry přes nabídku Data a zálohy bylo matoucí:
uživatel nemusel vědět, které rybě (a které variantě běžná/zářivá) cenu
přidává, protože dialog bral rybu z výběru v tabulce a variantu z přepínače
katalogu, ne z otevřeného detailu. Chyběla také cesta, jak vlastní záznam
odstranit.

**Rozhodnutí:** Přidávání i mazání vlastní ceny žije v otevřeném detailu
ryby vpravo dole: tlačítka **Přidat cenu ze hry** a **Smazat vlastní cenu**
posílají do `main.qml` signál s explicitním `fishId` a variantou právě
zobrazenou v detailu a dialog si tento cíl ("snapshot") podrží po celou
dobu otevření. Slot `Market.manual(fish_id, variant, day, amount)`
a `Market.deleteManualPrice(fish_id, variant, day)` tak nemění svůj cíl
podle skrytého stavu výběru ani katalogového přepínače. Den se pro přidání
i mazání vybírá ze sdíleného kalendáře `DayField` (předvyplněný aktuálním
tržním dnem, neděle zablokovaná, prázdná hodnota nepřípustná); úložiště
datum dál validuje jako rezervní síť. Reload historie téže ryby (přidání či
smazání ceny, přepnutí varianty) zachovává scroll pozici grafu; otevření
jiné ryby začíná na konci (`History.preserveScroll`, nastavuje controller
před reloadem). Ruční zápis smí vzniknout jen do
prázdného dne nebo automatickým přepisem vlastního záznamu; den s cenou
z wiki nebo Trackeru je pro ruční zápis chráněný (žádné potvrzovací
zaškrtávací pole). Mazání smaže jen
záznam se zdrojem `manual` (`Store.remove_manual`); ceny z wiki a Trackeru
a odvozené zářivé ceny smazat nelze a wiki cena vlastní záznam při dalším
stažení dál napevno přepíše. Protože Tracker cenu nelze ručně přepsat ani
smazat, její opravu zajišťuje až pozdější wiki snímek. Editace jednotlivých bodů grafu se záměrně
nedělá — špatnou cenu uživatel smaže a zadá znovu. Formát zálohy se nemění.

**Důsledky:** Uživatel vždy vidí v hlavičce dialogu rybu a variantu, které
se změna týká. Smazaná vlastní cena může po merge obnově zálohy nebo dalším
syncu znovu přijít ze zálohy/zdroje, protože mazání je lokální a bez
tombstones; vrstvy wiki a Tracker zůstávají kanonické a úplnost wiki snímků
v záloze se nerozbíjí. Testy pokrývají snapshot varianty z detailu,
mazání jen vlastních cen a zachování wiki/Tracker cen.

**Kód:** [ui/qml/DetailPane.qml](../fishao_market/ui/qml/DetailPane.qml)
(`addManualPriceButton`, `removeManualPriceButton`),
[ui/qml/main.qml](../fishao_market/ui/qml/main.qml) (`manualDialog`, `manualDayField`),
[ui/qml/DayField.qml](../fishao_market/ui/qml/DayField.qml) (`allowClear`, `forbidSundays`, `fieldLabel`),
[ui/controller.py](../fishao_market/ui/controller.py) (`manual`,
`deleteManualPrice`, `_read`), [ui/history.py](../fishao_market/ui/history.py)
(`preserveScroll`), [ui/qml/HistoryChart.qml](../fishao_market/ui/qml/HistoryChart.qml),
[ui/jobs.py](../fishao_market/ui/jobs.py) (`run_job`),
[store.py](../fishao_market/store.py) (`Store.add_manual`,
`Store.remove_manual`), [text.py](../fishao_market/text.py),
[tests/test_market.py](../tests/test_market.py), [tests/test_ui.py](../tests/test_ui.py).

## 31. Licenční rozsah: MIT jen pro původní kód a assety, herní obsah patří GamoVation

**Aktualizováno rozhodnutím 32:** herní miniatury, FMD3 deskriptory i screenshoty byly z veřejného repa odstraněny a aplikace je načítá jen z volitelného externího asset packu.

**Kontext:** Repozitář používá MIT licenci, ale aplikace a release balíčky
obsahují i herní obsah FISHAO — odvozené WebP miniatury ryb, FMD3 deskriptory,
herní metadata a screenshoty. Herní artwork a ochranné známky vlastní
GamoVation B.V.; MIT licence na ně nemůže vztahovat. Podle zkušeností komunity
GamoVation na žádosti o souhlas nereaguje, takže nelze spoléhat na získání
písemného povolení.

**Rozhodnutí:**
- MIT licence v `LICENSE` se vztahuje výslovně jen na původní kód a původní
  assety projektu (QML, app icon, texty, build skripty). Herní obsah FISHAO,
  ochranné známky a odvozená data jsou z MIT vyloučeny.
- Kořenový `NOTICE` vyjmenovává přibalený obsah třetích stran, vlastníka práv,
  neoficiální status projektu a postup při žádosti držitele práv o odstranění.
  `LICENSE` a `NOTICE` jsou přibalené v PyInstaller balíčku, Windows instalátoru
  i Linux AppImage.
- Repozitář zůstává neoficiální komunitní projekt bez nároku na licenci herního
  obsahu. Veřejné vydání buildů s herními assety vyžaduje písemný souhlas
  držitele práv, nebo odstranění/nahrazení těchto souborů vlastními assety.
- Soukromý repozitář pro dva lidi snižuje praktickou expozici, ale nezakládá
  licenci k hernímu obsahu; i v soukromém režimu zůstává právní riziko nižší,
  nikoliv nulové. Při přechodu na veřejné vydání je nutné assety vyřešit.

**Důsledky:** Uživatelé a přispěvatelé už nebudou mít dojem, že se MIT vztahuje
na herní artwork. Pro osobní/soukromé použití zůstává aplikace funkční; pro
veřejnou distribuci je jasně oddělený kód od herního obsahu a známý krok
(odstranit/nahradit assety nebo získat souhlas).

**Kód:** [LICENSE](../LICENSE), [NOTICE](../NOTICE),
[README.md](../README.md), [README.cs.md](../README.cs.md),
[docs/contributing.md](contributing.md),
[scripts/FishaoMarket.spec](../scripts/FishaoMarket.spec),
[scripts/FishaoMarket.iss](../scripts/FishaoMarket.iss),
[scripts/make_appimage.sh](../scripts/make_appimage.sh),
[tests/test_license.py](../tests/test_license.py).

## 32. Externí asset pack: veřejný repozitář bez herního obsahu (verze 2.0.0)

**Kontext:** Herní artwork GamoVation nelze publikovat pod MIT a GamoVation na
žádosti o souhlas nereaguje. Aplikace přitom miniatury ryb a FMD3 deskriptory
pro HUD potřebuje pro pohodlné používání, ale jen pro osobní potřebu.

**Rozhodnutí:**
- Veřejný repozitář a veřejné buildy neobsahují `fishao_market/ui/assets/fish/`,
  `fish_icon_descriptors.bin` ani screenshoty v `docs/images/` s herním obsahem.
  UI používá původní neutrální `fish-placeholder.png`.
- Aplikace zároveň aktivně podporuje a využívá assety, které si uživatel sám
  dodá přes externí asset pack v preferované složce `assets/` (`fish_assets/<id>.webp`,
  `fish_assets/fish_icon_descriptors.bin`, volitelné `map_assets/<name>.webp|png`
  např. pro mapu zón Palm Islandu a volitelný `manifest.json`). Klient pack hledá
  v pořadí: cesta v Nastavení (`asset_pack_dir`), `FISHAO_ASSET_PACK`,
  `assets/` v kořeni repozitáře, zpětně kompatibilní `local_data/fish_assets/`,
  `assets/` (příp. `fish_assets/`) v datovém adresáři a vedle spustitelného souboru.
  Hodnota `off` v `FISHAO_ASSET_PACK` automatické hledání vypne.
- Pro uživatele bez asset packu má aplikace vždy plnohodnotný právně čistý
  fallback (placeholder pro obrázky, rozpoznávání názvů v HUDu a původní
  interaktivní vektorová mapa zón Palm Island A–H v `ZoneGuideDialog.qml`).
- V Nastavení je volba složky (`FolderDialog`) a stav počtu miniatur a HUD
  deskriptorů; změna se projeví bez restartu. Chybějící pack nebo deskriptory
  nespadnou: UI zobrazí placeholder, HUD ohlásí `hud_descriptors_missing` a
  `--check` projde s poznámkou.
- Pomocné skripty zapisují jen do ignorovaného `local_data/`:
  `scripts/build_asset_pack.py` sestaví kompletní pack z lokální PNG cache;
  `make_fish_thumbnails.py` už nemá `--download`.
- Při vydání 2.0.0 byla historie přepsána bez zmíněných cest, staré tagy a
  releases byly smazány; veřejné balíčky obsahují jen `LICENSE` a `NOTICE`.

**Důsledky:** Veřejný repozitář je právně čistší a MIT licence se vztahuje jen
na původní kód a assety. Uživatelé s vlastním packem získají plnou funkčnost
(miniatury i HUD), bez něj aplikace běží dál v omezeném režimu.

**Kód:** [fishao_market/assets.py](../fishao_market/assets.py),
[fishao_market/store.py](../fishao_market/store.py),
[fishao_market/ui/controller.py](../fishao_market/ui/controller.py),
[fishao_market/ui/jobs.py](../fishao_market/ui/jobs.py),
[fishao_market/hud/rust_bridge.py](../fishao_market/hud/rust_bridge.py),
[fishao_market/hud/service.py](../fishao_market/hud/service.py),
[fishao_market/ui/qml/CatalogPane.qml](../fishao_market/ui/qml/CatalogPane.qml),
[fishao_market/ui/qml/DetailPane.qml](../fishao_market/ui/qml/DetailPane.qml),
[fishao_market/ui/qml/SettingsDialog.qml](../fishao_market/ui/qml/SettingsDialog.qml),
[scripts/build_asset_pack.py](../scripts/build_asset_pack.py),
[scripts/FishaoMarket.spec](../scripts/FishaoMarket.spec),
[tests/test_assets.py](../tests/test_assets.py).

## 33. Datum platnosti výjimky (`effective_from`) omezuje statistiky a dělí pás v grafu

**Kontext:** Herní změna ceny se může týkat jen jedné ryby a nastat později než
globální datum `stats_start`. Bez vlastního data platnosti výjimky míchalo
pozorované rozpětí, typická cena i graf staré a nové ceny a zobrazovaly jen
nový pás odhadu přes celou historii. Naopak při budoucím globálním rebalancu
(novější `stats_start`) musí novější globální datum dál chránit statistiky,
aniž by rušilo samotnou výjimku ryby.

**Rozhodnutí:**
- `ExceptionRule` obsahuje nepovinné pole `effective_from` (`"YYYY-MM-DD"`,
  nebo `null` v uživatelské vrstvě pro explicitní zrušení systémového data).
  Formát výjimek i zálohy zůstává `format: 2`.
- Kalendář (`ExceptionDayField` nad `DayField`) nepovoluje budoucí datum a
  `Market.saveEstimateException()` ho odmítá i vůči aktuálnímu UTC dni;
  samotná `normalize_exception()` validuje jen přísný ISO formát bez závislosti
  na systémovém čase.
- Pro statistiky ryby se použije **pozdější z obou dat**:
  `max(globální stats_start, effective_from)` (pokud je jedno z nich prázdné,
  použije se druhé). Samotná výjimka (změna odhadu) zůstává platná i tehdy,
  když je globální `stats_start` novější než `effective_from`. Pravidlo platí
  jednotně pro `Store.summaries()`, tabulku katalogu, detail, graf, ziskovost
  i materializované `fish_hud_metrics`.
- V grafu (`History` + `HistoryChart.qml`) datum platnosti výjimky kreslí
  kontrastní svislou čáru `exceptionLine` na levé hraně dne (stejně jako
  `statsLine`) a **rozděluje pásy odhadu** na levou část (bez výjimky) a pravou
  část od tohoto dne včetně (s výjimkou), včetně Y škály a hoveru nad okraji
  obou úseků. Globální `statsLine` se zobrazí jen tehdy, když je `stats_start`
  přísně novější než `effective_from` (nebo výjimka nemá datum).
- Systémová výjimka `#184 Flying Fish` nese `effective_from: "2026-12-19"` a
  C++20 sync server (`server/src/pricing_config.cpp`) klíč `effective_from`
  přijímá a validuje jako ISO datum.

**Důsledky:** Staré ceny před datem výjimky už nezkreslují statistiky ryby a
graf přehledně ukazuje okamžik změny odhadu. Reset pole u systémové výjimky
s datem uloží uživatelské `effective_from: null`, zatímco celkové tlačítko
**Obnovit** smaže uživatelskou vrstvu a vrátí systémové datum (v souladu s
rozhodnutím č. 7). Před nasazením aktualizovaného `fish_exceptions.json` na
produkční sync server by měli být klienti aktualizováni, protože starší verze
neznámý klíč v `normalize_exception()` odmítají.

**Kód:** [fishao_market/types.py](../fishao_market/types.py),
[fishao_market/estimate.py](../fishao_market/estimate.py)
(`normalize_exception`, `effective_exception`, `exception_effective_from`),
[fishao_market/fish_exceptions.json](../fishao_market/fish_exceptions.json),
[fishao_market/store.py](../fishao_market/store.py)
(`Store.exception_stats_starts`, `Store.summaries`, `Store._write_hud_metrics`),
[fishao_market/ui/jobs.py](../fishao_market/ui/jobs.py),
[fishao_market/ui/history.py](../fishao_market/ui/history.py),
[fishao_market/ui/controller.py](../fishao_market/ui/controller.py),
[fishao_market/ui/qml/ExceptionDayField.qml](../fishao_market/ui/qml/ExceptionDayField.qml),
[fishao_market/ui/qml/HistoryChart.qml](../fishao_market/ui/qml/HistoryChart.qml),
[fishao_market/ui/qml/main.qml](../fishao_market/ui/qml/main.qml),
[server/src/pricing_config.cpp](../server/src/pricing_config.cpp).

## 34. Čistě rustové rozpoznávání ryb podle názvu (bez deskriptorů) a volba režimu v Nastavení

**Kontext:** Po odstranění externích deskriptorů `fish_icon_descriptors.bin`
z veřejného repozitáře (rozhodnutí č. 32) nebyl herní HUD funkční pro uživatele
bez vlastního asset packu. Zároveň bylo potřeba zachovat rychlost nativního
Rust enginu, offline provoz bez externích OCR nástrojů (Tesseract) či velkých
neuronových modelů a zajistit, aby se ryby nikdy nedetekovaly dvěma způsoby
najednou.

**Rozhodnutí:**
- **Pure-Rust `NameMatcher` (`hud_rs/src/shop/name_matcher.rs`):** čte žluté
  názvy ryb přímo z pevného rámečku `NAME_FRAME_*` (`x = 0.244..0.588 * rw`,
  `y = 0.040..0.530 * row_pitch` ukotvené na `std_row_h`) a páruje je proti
  uzavřenému slovníku CZ + EN názvů z `FishHudDb`. Používá již přítomný
  `fontdue` a přibalený neupravený open-source font **Carlito Bold**
  (`hud_rs/assets/Carlito-Bold.ttf`, SIL OFL 1.1) rasterizovaný do
  sloupcově bit-packovaných `u32` bitmap (`H = 20`) zarovnaných na skutečný
  `cap_top..baseline` s deduplikovanou tabulkou slov a celořádkovým fallbackem.
- **Odolnost vůči překryvu `InlinePills`:** v Linux Monitor módu, kde je
  overlay součástí snímku, předává `stream.rs` aktivní `overlay_footprint_rects`
  do `NameMatcher`; překrytý pravý konec dlouhých názvů se ořízne a poslední
  slovo přepne na prefixové párování.
- **Vždy jen jeden aktivní rozpoznávač (`FishRecognizer`):** `IconMatcher`
  (`icons`) nebo `NameMatcher` (`names`), nikdy oba najednou. V Nastavení
  (`hud_recognition`) si uživatel vybere režim; volba **Podle ikon ryb** je
  povolena pouze tehdy, když má aplikace platné `fish_icon_descriptors.bin`
  (jinak se automaticky použije `names`). Změna režimu i odebrání asset packu
  se projeví za běhu bez restartu.
- **Optimalizace streamu a příprava na zářivé ryby:** `stream.rs` drží lehkou
  per-row cache (16 posledních výřezů) a při price-only reloadu SQLite pouze
  aktualizuje metriky už rozpoznaných řádků bez opakovaného rozpoznávání obrazu.
  `detect_shiny_row` v `recognizer.rs` tvoří jednotné rozšiřovací místo pro
  budoucí detekci zářivých ryb.

**Důsledky:** Veřejná instalace má plně funkční offline HUD ihned po stažení
(CZ i EN klient hry), uživatelé s vlastním asset packem si mohou vybrat mezi
ikonami a názvy a veřejné CI testuje celý `--hud-stream --replay` i
`--render-preview` pipeline bez potřeby `fish_icon_descriptors.bin`.

**Kód:** [hud_rs/src/shop/name_matcher.rs](../hud_rs/src/shop/name_matcher.rs),
[hud_rs/src/shop/recognizer.rs](../hud_rs/src/shop/recognizer.rs),
[hud_rs/src/shop/segment.rs](../hud_rs/src/shop/segment.rs),
[hud_rs/src/shop/stream.rs](../hud_rs/src/shop/stream.rs),
[hud_rs/src/main.rs](../hud_rs/src/main.rs),
[hud_rs/assets/Carlito-Bold.ttf](../hud_rs/assets/Carlito-Bold.ttf),
[fishao_market/store.py](../fishao_market/store.py),
[fishao_market/hud/rust_bridge.py](../fishao_market/hud/rust_bridge.py),
[fishao_market/hud/service.py](../fishao_market/hud/service.py),
[fishao_market/ui/controller.py](../fishao_market/ui/controller.py),
[fishao_market/ui/qml/SettingsDialog.qml](../fishao_market/ui/qml/SettingsDialog.qml),
[NOTICE](../NOTICE).

## 35. Nastavitelná globální zkratka HUDu a jednotný práh zeleného zvýraznění

**Kontext:** Pevně zakódovaná zkratka `Ctrl+Alt+H` může kolidovat s jinými
nástroji a pevný 90% práh zelené zóny nevyhovuje hráčům, kteří chtějí prodávat
agresivněji nebo přísněji. Zároveň nesmí být porušen bezpečnostní invariant
z rozhodnutí č. 11 (žádný globální keyboard hook) ani jednota barev mezi
katalogem a herním HUDem (rozhodnutí č. 20 a 23).

**Rozhodnutí:**
- **Nastavitelná zkratka (`hud_hotkey`, výchozí `Ctrl+Alt+H`):**
  - `parse_hotkey()` a `normalize_hotkey()` v `hud/hotkey.py` validují
    platformně nezávislou reprezentaci `HotkeySpec` (modifikátory `Ctrl`,
    `Alt`, `Shift`; klávesy `A–Z`, `0–9`, `F1–F12`, `Insert`, `Pause`, `Home`,
    `End`, `PageUp`, `PageDown`). Písmena a číslice vyžadují `Ctrl` nebo `Alt`,
    zakázané kolize jako `Alt+F4` se odmítají.
  - Platformní backendy (`WindowsHotkeyBackend`, `X11HotkeyBackend`,
    `WaylandHotkeyBackend`) nadále registrují výhradně jedinou zvolenou
    kombinaci. Během zachytávání nové zkratky v `HotkeyCaptureField.qml` se
    globální grab na Windows/X11 dočasně uvolní. Při konfliktu (např. Win32
    chyba `1409` nebo X11 `BadAccess`) provede `ShopHudService.set_hud_hotkey()`
    automatický rollback na původní funkční zkratku a DB zůstane beze změny.
  - Na Waylandu vlastní finální zkratku kompozitor: uložená kombinace se
    posílá jako `preferred_trigger` pro novou relaci a `ConfigureShortcuts`
    (GlobalShortcuts v2) otevírá systémový dialog.
- **Jednotný práh zeleného zvýraznění (`sale_high_threshold`, výchozí `90 %`):**
  - Rozsah je `60–100 %` s krokem po `1 %`. Práh platí současně pro tabulku
    katalogu (`Catalog.set_sale_high_threshold`) i herní HUD
    (`Store.set_sale_high_threshold` přepočítá `fish_hud_metrics.sale_score_tone`
    v jedné transakci a běžící Rust HUD si změnu načte přes hot-reload bez
    zásahu do `hud_rs`).
  - `hud_score_tone()` vyhodnocuje `high_threshold` před `SALE_MID_THRESHOLD`
    (`65 %`), takže i při prahu `60–64 %` má pásmo `>= práh` vždy zelený tón
    `good` a pod ním `low`.
- Oba klíče jsou validovány v `validate_backup()` při zachování formátu zálohy
  `format: 2` (plná zpětná kompatibilita se staršími zálohami).

**Důsledky:** Uživatel si přizpůsobí zkratku i práh prodeje přímo v záložce
**HUD** v Nastavení bez rizika ztráty funkční zkratky a bez duplicitního
výpočtu v Rustu.

**Kód:** [fishao_market/hud/hotkey.py](../fishao_market/hud/hotkey.py),
[fishao_market/hud/service.py](../fishao_market/hud/service.py),
[fishao_market/store.py](../fishao_market/store.py),
[fishao_market/ui/jobs.py](../fishao_market/ui/jobs.py),
[fishao_market/ui/catalog.py](../fishao_market/ui/catalog.py),
[fishao_market/ui/controller.py](../fishao_market/ui/controller.py),
[fishao_market/ui/qml/HotkeyCaptureField.qml](../fishao_market/ui/qml/HotkeyCaptureField.qml),
[fishao_market/ui/qml/SettingsDialog.qml](../fishao_market/ui/qml/SettingsDialog.qml),
[fishao_market/ui/strings.py](../fishao_market/ui/strings.py).

## 36. Filtrování katalogu podle lokací a návnad

**Kontext:** V katalogu ryb bylo možné jen textově hledat a řadit sloupce.
Hráč při plánování lovu potřebuje rychle zúžit tabulku na ryby z jedné nebo
více lokací a na konkrétní návnady, aniž by modální dialog přerušoval pohled
na tabulku nebo řada štítků nafukovala lištu.

**Rozhodnutí:**
- Filtry lokací (`locationFilters`) a návnad (`baitFilters`) jsou session-only
  stav přímo na modelu `Catalog` (stejně jako textové vyhledávání a řazení);
  neukládají se do SQLite ani JSON zálohy.
- Platí **OR uvnitř jedné dimenze** (ryba se vyskytuje alespoň v jedné vybrané
  lokaci / bere alespoň na jednu vybranou návnadu) a **AND mezi dimenzemi**
  (`textové hledání AND lokace AND návnady`).
- V souladu s rozhodnutím č. 7 se filtruje výhradně podle **skutečných
  katalogových dat** (`fish_locations`, `baits`), nikdy podle výjimek odhadu.
- Výběr realizuje znovupoužitelná komponenta `FilterDropdown.qml`: nemodální
  `Popup` bez ztmavení pozadí, pevně přikotvený pod tlačítkem (nikdy se
  nepřesouvá podle místa kliknutí), s mřížkou (3 sloupce pro 24 lokací, 2
  sloupce pro 16 návnad) a živým multi-select přepínáním bez zavírání při
  vyjetí myší (zavírá se klikem mimo, opakovaným klikem na tlačítko nebo `Esc`).
- Lišta neobsahuje řadu štítků: vybraný stav shrnuje samotné tlačítko ve tvaru
  `Všechny lokace`, `Laketown` nebo `Laketown +2` (s tooltipem plného výčtu a
  inline tlačítkem `×` pro okamžité vymazání).

**Důsledky:** Uživatel vidí změnu tabulky okamžitě při klikání v přikotveném
seznamu, lišta si drží pevnou výšku bez ohledu na počet filtrů a formát zálohy
zůstává nedotčen.

**Kód:** [fishao_market/ui/catalog.py](../fishao_market/ui/catalog.py),
[fishao_market/ui/qml/FilterDropdown.qml](../fishao_market/ui/qml/FilterDropdown.qml),
[fishao_market/ui/qml/CatalogPane.qml](../fishao_market/ui/qml/CatalogPane.qml),
[fishao_market/ui/qml/main.qml](../fishao_market/ui/qml/main.qml),
[fishao_market/ui/strings.py](../fishao_market/ui/strings.py).

## 37. Hierarchické sub-lokace, kategorie lokací a modulární mapa zón Palm Islandu

**Kontext:** Některé lokace ve hře (Club area, Palm Island, Lost Valley,
Pinheira Beach, Cool Mountain, Seagull Harbor, Thombani Town) mají více distinct
míst/zón s odlišnou nabídkou ryb. Zároveň se nemá zahltit výchozí přehled 24
lokací, měnit `format: 2` zálohy ani porušit oddělení herního artworku od
veřejného repozitáře.

**Rozhodnutí:**
- **Stabilní `int` ID sub-lokací (`location_spots.json`, `fish_spots.json`):**
  každá sub-lokace má deterministické ID >= 1031 (`1000 + parent_id * 10 + i`),
  vazbu `parent_id`, kód, CZ/EN název a krátký orientační popis. Výjimky
  (`ExceptionRule.locations`), validace zálohy i sync server tak fungují beze
  změny `format: 2`.
- **Cenový model „přepis s děděním + `min`“:** přímý násobek sub-lokace
  (`location_factors[str(spot_id)]`) nahrazuje rodiče (nenásobí ho). Bez
  přímého přepisu sub-lokace dědí násobek rodičovské lokace (a případně její
  level fallback). U více lokací/sub-lokací platí nejnižší násobek (`min`).
  Ryby z turnaje (např. murény v `Moray tournament`, `locs: [204]`) si drží
  svůj turnajový `locs` pro cenu, zatímco `fish_spots` ukládá jejich zóny na
  Palm Islandu pro filtrování a zobrazení.
- **Kategorizace a inline rozbalování pod řádkem rodiče:** ve všech výběrech
  lokací (`FilterDropdown`, `BaitPickerDialog`, `LocationFactorsDialog`) se
  lokace dělí do 4 sekcí s malými nadpisy (*Běžné lokace*, *Speciální lokace*,
  *Turnaje*, *Klub a za domem*). Ve výchozím stavu je vidět jen 24 hlavních
  lokací; sub-lokace se rozbalují kompaktním podpanelem přímo pod řádkem dané
  lokace šipkou `▸`.
- **Modulární mapa zón Palm Island (`ZoneGuideDialog.qml`):** slouží čistě pro
  zóny `A–H` na Palm Islandu a funguje jednotně z filtru katalogu (přepínání
  filtru), z výběru lokací v editoru výjimek (přepínání výběru) i z detailu
  ryby (read-only zvýraznění). Bez asset packu kreslí původní vektorovou `13×13`
  schematickou mapu; s vlastním obrázkem v `<assets>/map_assets/palm_island.webp`
  vykreslí interaktivní klikací mřížku poloprůhledně přímo přes reálnou mapu
  (s přepínačem zpět na schematický pohled).
- **Druhové sbírky (`collections.json`):** sbírky napříč lokacemi leží v
  samostatném, ručně snadno upravitelném JSON (`format: 1`, záznamy `{id,
  name_cs, name_en, fish}`), takže novou sbírku lze doplnit bez úpravy kódu.
  V katalogu přibyl přikotvený multi-select filtr **Sbírky** (sémantika OR uvnitř
  filtru, AND vůči lokacím, návnadám, vzácnosti a hledání); v detailu ryby se
  příslušnost ke sbírce zobrazí až po rozkliknutí (jen u ryb, které do nějaké
  sbírky patří).
- **Další QoL úpravy:** vektorová lupa `SearchIcon.qml` + hint `Ctrl+F` ve
  vyhledávání (odlišující ho od filtrů bez zbytečného zaoblování rohů), filtr
  vzácnosti (`1★–5★`), odznak aktivní výjimky v tabulce a detailu + tlačítko
  **Upravit výjimku** dole vlevo pod grafem, tlačítko návratu `↺` u kalendáře
  `stats_start` (`clearResetsToDefault: true` v `DayField.qml`) a oprava
  0-indexovaného měsíce pro šedivé neděle v `MonthGrid`.

**Důsledky:** Uživatel má přehledný hierarchický filtr, druhové sbírky a
interaktivního průvodce zónami Palm Islandu zcela offline a bez jediného HTTP
požadavku navíc. Připravený helper `sources.parse_wiki_string_list()` usnadní
přidání `times`, `dates` a `fruitCombos` v dalším milníku (2.2.0).

**Kód:** [fishao_market/location_spots.json](../fishao_market/location_spots.json),
[fishao_market/fish_spots.json](../fishao_market/fish_spots.json),
[fishao_market/collections.json](../fishao_market/collections.json),
[fishao_market/estimate.py](../fishao_market/estimate.py),
[fishao_market/store.py](../fishao_market/store.py),
[fishao_market/assets.py](../fishao_market/assets.py),
[fishao_market/ui/catalog.py](../fishao_market/ui/catalog.py),
[fishao_market/ui/controller.py](../fishao_market/ui/controller.py),
[fishao_market/ui/qml/SearchIcon.qml](../fishao_market/ui/qml/SearchIcon.qml),
[fishao_market/ui/qml/ZoneGuideDialog.qml](../fishao_market/ui/qml/ZoneGuideDialog.qml),
[fishao_market/ui/qml/FilterDropdown.qml](../fishao_market/ui/qml/FilterDropdown.qml),
[fishao_market/ui/qml/DayField.qml](../fishao_market/ui/qml/DayField.qml),
[fishao_market/ui/qml/DetailPane.qml](../fishao_market/ui/qml/DetailPane.qml).
