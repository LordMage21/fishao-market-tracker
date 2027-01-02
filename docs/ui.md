# Uživatelské rozhraní

UI je postavené na **Qt Quick/QML**. Python drží stav a data, QML pouze
vykresluje a posílá uživatelské akce zpět. Rozhodnutí o hranici mezi QML a
Pythonem je v [rozhodnutích](decisions.md); soubory a symboly v [mapě kódu](code-map.md).

## Komponenty

| Soubor | Role |
|---|---|
| [qml/main.qml](../fishao_market/ui/qml/main.qml) | Hlavní okno, hlavička, menu, dialogy (ruční cena, výpočet cen, výjimky, synchronizace, Tracker, export/import, CSV) a přepínání stránek. |
| [qml/CatalogPane.qml](../fishao_market/ui/qml/CatalogPane.qml) | Tabulka katalogu (včetně sloupce miniatur `fishImage`), hledání, řazení, tlačítka aktualizací a přepínač Běžné/Zářivé. |
| [qml/DetailPane.qml](../fishao_market/ui/qml/DetailPane.qml) | Detail ryby (včetně `detailFishImage`) s historií, statistikami a grafem. |
| [qml/HistoryChart.qml](../fishao_market/ui/qml/HistoryChart.qml) | Vykreslení grafu na `Canvas`, hover a tooltip; při reloadu téže ryby (`History.preserveScroll`) zachovává scroll pozici, nová ryba začíná na konci. |
| [qml/EstimateValueField.qml](../fishao_market/ui/qml/EstimateValueField.qml) | Číselné pole s výchozí hodnotou a tlačítkem pro návrat na ni; používá se v editoru výjimek. |
| [qml/BaitPickerField.qml](../fishao_market/ui/qml/BaitPickerField.qml) | Náhled vybraných návnad s resetem; kliknutím otevírá dialog výběru, ne textové pole. |
| [qml/BaitPickerDialog.qml](../fishao_market/ui/qml/BaitPickerDialog.qml) | Modální výběr návnad ve dvou sloupcích; potvrzuje se tlačítkem **Použít**. |
| [qml/BaitFactorsDialog.qml](../fishao_market/ui/qml/BaitFactorsDialog.qml) | Modální nastavení násobků všech návnad pro **Výpočet cen**. |
| [qml/EstimateFormulaDialog.qml](../fishao_market/ui/qml/EstimateFormulaDialog.qml) | Modální nastavení konstant vlastního odhadu. |
| [qml/DayField.qml](../fishao_market/ui/qml/DayField.qml) | Sdílené pole dne s kalendářem; používá se pro výběr dne, od kterého se počítají statistiky (instance `statsStartField`, `clearResetsToDefault: true` s tlačítkem návratu `↺`), pro rozsah exportu a v dialogu ruční ceny (`manualDayField`, `allowClear: false`, `forbidSundays: true`). |
| [qml/SearchIcon.qml](../fishao_market/ui/qml/SearchIcon.qml) | Vektorová ikonka lupy kreslená přes `Canvas` pro vyhledávací pole katalogu i editoru výjimek. |
| [qml/ZoneGuideDialog.qml](../fishao_market/ui/qml/ZoneGuideDialog.qml) | Modulární mapa zón Palm Islandu (`A–H`) s původní vektorovou `13×13` mřížkou a poloprůhledným překryvem přes volitelný obrázek `map_assets/palm_island.webp` z externího asset packu; funguje z filtru katalogu, výběru lokací ve výjimkách i detailu ryby. |
| [qml/FilterDropdown.qml](../fishao_market/ui/qml/FilterDropdown.qml) | Přikotvený nemodální multi-select filtr (lokace se 4 sekcemi kategorií a inline rozbalitelnými sub-lokacemi pod řádkem lokace, návnady, vzácnost, sbírky). |
| [qml/ExceptionDayField.qml](../fishao_market/ui/qml/ExceptionDayField.qml) | Pole data platnosti výjimky nad `DayField` bez křížku a bez tlačítka „Výchozí den“ v kalendáři; reset nastaví „Bez omezení“, zakazuje budoucí dny a zvýrazňuje zděděné systémové datum. |
| [qml/StateBadge.qml](../fishao_market/ui/qml/StateBadge.qml) | Jednotný štítek celkového stavu výjimky (`Systémová`, `Vlastní`, `Systémová · Vlastní`) s tooltipem. |
| [qml/ActionButton.qml](../fishao_market/ui/qml/ActionButton.qml) | Společný styl tlačítek (primární/sekundární, hint, tmavá hlavička). |
| [qml/VariantSwitch.qml](../fishao_market/ui/qml/VariantSwitch.qml) | Přepínač Běžné/Zářivé. |
| [qml/RarityStars.qml](../fishao_market/ui/qml/RarityStars.qml) | Pět hvězd pro vzácnost, plné zlaté a prázdné šedé. |
| [qml/Theme.qml](../fishao_market/ui/qml/Theme.qml) | Barevná paleta a základní vizuální konstanty. |
| [qml/SettingsDialog.qml](../fishao_market/ui/qml/SettingsDialog.qml) | Modální dialog Nastavení: vzhled, styl a průhlednost HUDu, automatické vyzbrojení HUDu, přepínače automatické synchronizace ze serveru (`serverSyncAuto`, `pricingAutoSync`) a volba složky externího asset packu (`assetPackFolderDialog`). |
| [qml/qmldir](../fishao_market/ui/qml/qmldir) | Registrace QML modulu. |

`Market` se do QML vkládá jako kontextová proměnná `market`. QML nesmí
importovat Python moduly ani přímo otevírat databázi. Vytvoření enginu a
kontextu je v [ui/app.py](../fishao_market/ui/app.py) (`_engine`).

## Model `Market`

`Market` z [ui/controller.py](../fishao_market/ui/controller.py) je jediné API
pro QML. Drží stav, fronty úloh a cooldowny; samotnou práci předává do
[ui/jobs.py](../fishao_market/ui/jobs.py).

### Vlastnosti

| Vlastnost | Význam |
|---|---|
| `words` | Mapa aktuálních překladů. |
| `language` | `cs` nebo `en`. |
| `ready`, `busy`, `failed` | Stav startu/úlohy/chyby. |
| `selectedId`, `variant` | Vybraná ryba a varianta tabulky. |
| `detailId`, `detailVariant` | Otevřený detail a jeho varianta. |
| `historyLoading` | Načítá se historie detailu. |
| `fishName`, `otherName` | Názvy otevřené ryby. |
| `detailRating` | Vzácnost otevřené ryby (1–5, `0` = neznámá). |
| `detailFactor` | Faktor vzácnosti v kategorii (`1` = běžná, `0,01` = 100× vzácnější). |
| `detailRarityNote` | Lokalizovaný text do políčka „V kategorii“, např. `100× vzácnější`. |
| `detailBaits` | Lokalizovaný seznam návnad otevřené ryby, např. `Ryby, Hmyz`; bez dat `—`. |
| `detailSize` | Velikost otevřené ryby ve tvaru `24–58 cm (Ø 40)`; bez dat `—`. |
| `detailCollections` | Lokalizovaný seznam druhových sbírek otevřené ryby; prázdný řetězec, pokud ryba do žádné sbírky nepatří (štítek je pak skrytý). |
| `collectionOptions` | Lokalizovaný seznam druhových sbírek z `collections.json` (`key`, `label`) pro filtr katalogu. |
| `customConfig`, `customDefaults`, `customModified` | Stav výpočtu cen, včetně mapy `bait_factors`. |
| `statsStart` | Den, od kterého se počítají Pozorované rozpětí a Typická cena; prázdný = celá historie. |
| `showDefaultEstimate` | Zda se má výchozí odhad zobrazovat v tabulce a grafu. |
| `estimateExceptions`, `exceptionFishOptions` | Řádky správce výjimek a nabídka ryb. |
| `baitOptions` | Lokalizovaný seznam všech známých typů návnad (`key`, `label`) pro dialog výběru. |
| `wikiCooldown`, `trackerCooldown`, `serverSyncCooldown` | Zbývající sekundy ochrany aktualizací. |
| `syncState`, `syncing`, `serverSyncAvailable`, `serverSyncAuto`, `pricingAutoSync` | Stav centrální synchronizace, probíhající běh, dostupnost URL a přepínače automatického startovního syncu cen a výchozích hodnot. |
| `assetPackDir`, `assetPackRoot`, `assetPackSource`, `assetPackFishCount`, `assetPackHasDescriptors`, `assetRevision` | Nastavená cesta k externímu asset packu, nalezený pack, počet miniatur, dostupnost HUD deskriptorů a verze pro překreslení obrázků; `fishImageSource(id, revision)` vrátí URL miniatury nebo placeholderu. |
| `customDefaults`, `statsDefaultDay`, `customModified` | Efektivní výchozí výpočet (přibalený + serverový override), výchozí statistický den a příznak vlastní úpravy vůči efektivnímu defaultu. |
| `status`, `sourceLine` | Textový stav a datum posledních zdrojů. |
| `shopHud` | Stav HUDu: `enabled`, `scanning`, `shopOpen`, `buttonText`, `hotkeyText`, `statusText`, `diagnosticsText`, `hudStyle`, `hudOpacity`, `captureResetAvailable`; akce `toggle()`, `toggleScanning()`, `setEnabled(bool)`, `set_hud_style`/`set_hud_opacity` a `resetCaptureSelection()`. |

HUD kreslí nativní Rust overlay (žádné QML okno) a zobrazuje až 7 řádků 1:1
s novým obchodem; pokud jednu rybu nerozpozná, zůstane na jejím místě prázdný
slot, aby se ostatní řádky neposunuly.

### Akce

| Slot | Význam |
|---|---|
| `start()` | První načtení databáze. |
| `updateFrom("wiki")` | Spustí aktualizaci cen z wiki. |
| `loadTracker(history, estimates)` | Načte z Trackeru zvolené části. |
| `syncCatalog(addNew, updateExisting)` | Ruční synchronizace katalogu. |
| `syncServer()`, `setServerSyncAuto(enabled)`, `setPricingAutoSync(enabled)` | Ruční synchronizace z centrálního HTTPS serveru (ceny i výchozí hodnoty/se systémovými výjimkami) a uložení přepínačů automatické synchronizace při startu. |
| `setAssetPackDir(path)`, `setAssetPackFolder(url)` | Uloží nebo vymaže cestu k lokálnímu externímu asset packu (miniatury + HUD deskriptory). |
| `saveEstimateException(fishId, draft)`, `deleteEstimateException(fishId)` | Uloží nebo odstraní uživatelskou výjimku. |
| `exceptionFor(fishId)`, `exceptionPreview(fishId, draft)` | Načte hodnoty editoru a náhled bez výjimky, aktuální stav a stav po úpravě. |
| `setVariant(0/1)` | Přepne Běžné/Zářivé ryby. |
| `selectFish(id)`, `openFish(id)`, `closeDetail()` | Práce s výběrem a detailem. |
| `setDetailVariant(0/1)` | Přepne variantu v otevřeném detailu. |
| `manual(fishId, variant, day, amount)` | Ruční cena pro explicitní rybu a variantu z detailu; vlastní záznam přepíše automaticky. |
| `deleteManualPrice(fishId, variant, day)` | Smaže vlastní ruční cenu pro explicitní rybu, variantu a den. |
| `saveCustomFormula(...)`, `saveBaitFactors(...)`, `resetCustomEstimate()` | Uloží části výpočtu cen nebo obnoví výchozí konfiguraci. |
| `setStatsStart(day)`, `setShowDefaultEstimate(visible)` | Nastaví počátek statistik a viditelnost výchozího odhadu. |
| `fileAction("export" / "export_exceptions" / "restore" / "csv", url)` | Práce se soubory. |
| `importExceptions(url)`, `resolveExceptionImport(overwrite)`, `cancelExceptionImport()` | Import uživatelských výjimek a volba u konfliktů. |
| `tradeDay()` | Aktuální tržní den (`YYYY-MM-DD`, v neděli sobota). |

## Tabulka katalogu

Model `Catalog` z [ui/catalog.py](../fishao_market/ui/catalog.py) je
`QAbstractListModel`. Role pokrývají identitu ryby, vzácnost, ceny, odhady,
dnešní cenu, změnu, ziskovost, počet záznamů a poslední den. Řazení podporuje
`name`, `rarity`, `typical`, `observed`, `estimate`, `custom`, `days`,
`latest`, `today`, `sale` a `change`; chybějící hodnoty jsou vždy na konci.

Viditelnost sloupců podle šířky pane je implementační detail v
[CatalogPane.qml](../fishao_market/ui/qml/CatalogPane.qml). Při změně tabulky
ověř minimum 900 px a výchozích 1180 px; testy hledají prvky přes `objectName`.

## Detail a graf

- Detail je stránka v hlavním okně, ne samostatné okno.
- Jedno kliknutí na řádek otevře detail; `×` nebo `Esc` zavře a ponechá výběr.
- V řádku nad grafem je přepínač varianty, vzácnost v pěti hvězdách, políčko
  **V kategorii** (např. `100× vzácnější`), políčka **Návnady**, **Lokace**,
  volitelně **Sbírky** (jen u ryb patřících do sbírky) a období.
- Pod tímto řádkem jsou čtyři karty: Dnešní cena, Proti typické, Typická cena a
  Počet záznamů.
- Graf zobrazuje celou historii s pevným krokem na den; delší historii posouváš
  vodorovně. Po otevření je zobrazený nejnovější konec. **Graf nemá zoom.**
- Osa X používá `DD-MM` pro každý den, hover ukazuje celé `DD-MM-YYYY`.
- Fialový pás je výchozí odhad, modrý vlastní odhad. Hover na okraj pásu ukáže
  horní nebo spodní hranici.
- Chybějící dny nejsou interpolované; čára se přeruší.

Geometrii a data grafu připravuje [ui/history.py](../fishao_market/ui/history.py)
(`frame`, `pick`), kreslení [HistoryChart.qml](../fishao_market/ui/qml/HistoryChart.qml).
Vzorkování pro velké množství bodů je v [timeline.py](../fishao_market/timeline.py).

## Výpočet cen

Tlačítko **Výpočet cen** otevře `customDialog`, který je pouze rozcestník:
obsahuje kalendář **Počítat od**, checkbox **Zobrazit výchozí odhad** a tlačítka
**Vlastní odhad**, **Násobky návnad**, **Násobky lokací** a **Zavřít**. Menu
samo neukládá ani neresetuje; obě hodnoty se mění okamžitě.

**Vlastní odhad** otevře `EstimateFormulaDialog` s globálním koeficientem,
základy, krokem levelu, spodním a horním násobkem a násobkem zářivé ceny. **Násobky
návnad** otevře `BaitFactorsDialog` se všemi známými návnadami; výchozí násobek
je `1`, u Monstra `2`, hodnoty pod `1` cenu snižují. **Násobky lokací** otevře
`LocationFactorsDialog`: dvousloupcový seznam všech lokací s polem násobku
a resetem. Prázdné pole znamená výchozí násobek podle levelu lokace; Thombani
Town a Marshville mají vlastní výchozí hodnotu. U ryby s více návnadami
platí nejnižší násobek a chybějící násobek se bere jako `1`. Každý poddialog má
vlastní **Obnovit výchozí**, **Zrušit** a **Uložit** a ukládá jen svou část;
menu zůstává otevřené. Výsledný sloupec se dál jmenuje **Vlastní odhad** a
ziskovost je pozice nabídky v pásmu od `min(nejmenší pozorovaná cena, spodní
odhad)` do `max(pozorované maximum, horní odhad)`. Konfigurace musí být
kompletní včetně `bait_factors` a `location_factors`.

Kalendář omezuje pouze Pozorované rozpětí a Typickou cenu (a navazující změnu
a ziskovost); čára historie zůstává celá a zvolené datum je v grafu vyznačené
svislou čarou. Prázdná hodnota znamená celou historii. Výchozí odhad je ve
výchozím stavu skrytý; checkbox ovládá jen zobrazení v tabulce a grafu, ne
výpočty.

## Editor výjimek

Editor výjimek je součást [main.qml](../fishao_market/ui/qml/main.qml)
(`exceptionsDialog`, `exceptionEditor`). Otevírá se tlačítkem
**Spravovat výjimky…** na hlavní stránce vedle **Výpočet cen**. Celkový stav
výjimky se zobrazuje jako **Systémová**, **Vlastní**, nebo
**Systémová · Vlastní**, když existují obě vrstvy. Jednotlivá pole nemají
vlastní stavové popisky.

Editor výjimky má nahoře řádek **Velikost** se třemi poli (nejmenší, průměrná
a největší délka), pod nímž následuje **Vzácnost**, **Základ ceny** a **Vzácnost
v kategorii**. Další řádek tvoří **Vlastní násobek lokace**, **Lokace**
a **Návnady**, poslední **Spodní násobek**, **Horní násobek** a **Násobek zářivé ceny**.
Pod nimi je vlevo kalendář **Platí od** (`ExceptionDayField`, bez budoucích
dnů) vedle pole **Popis**. Průměrná délka se zadává samostatně a nikdy se
nedopočítává z mezí.

Uživatel může u pole změnit hodnotu nebo ji vrátit tlačítkem pro reset na
skutečnou výchozí hodnotu ryby. Hodnota, která se rovná zděděné, zůstane šedá
a nepovažuje se za změnu. Po resetu se tlačítko vypne; nedochází k přepínání
mezi systémovou a výchozí hodnotou. U pole **Platí od** reset nastaví „Bez
omezení“ (u systémové výjimky s datem ho uloží jako `null` a tím systémové
datum přebije). Celkové tlačítko **Obnovit** u výjimky odstraní uživatelskou úpravu a vrátí
systémovou hodnotu. Má-li ryba aktivní `effective_from`, v grafu se na levé
hraně dne kreslí svislá čára **Výjimka od …** (stejně jako **Statistiky od …**)
a pásy odhadu se v tomto dni rozdělí na předchozí (bez výjimky) a nový
(s výjimkou); čára globálních statistik se zobrazí jen tehdy, pokud je novější
než datum výjimky. Náhled ukazuje odhad
bez výjimky, aktuální stav a stav po úpravě. Konkrétní hodnoty dodává
[ui/controller.py](../fishao_market/ui/controller.py) (`exceptionFor`,
`exceptionPreview`), ukládání [store.py](../fishao_market/store.py)
(`Store.set_estimate_exception`).

Pole **Návnady** a **Lokace** jsou náhledy lokalizovaných názvů. Kliknutí na
ně otevře `BaitPickerDialog` (sdílený pro oba výběry): u návnad se nabídnou
známé typy, u lokací všechny lokace katalogu, i ty, které ryba ve výchozím
stavu nemá; tlačítko přepíná mezi **Označit vše** a **Odznačit vše**. **Obnovit**
vrátí zaškrtnutí na výchozí hodnoty ryby a dialog přitom zůstane otevřený.
**Použít** propíše výběr do formuláře, **Zrušit** ho zahodí. Ukládají se nadále
klíče/ID, takže export a import zůstávají kompatibilní; neznámé hodnoty
z importovaných výjimek se v dialogu nabídnou jako doplňkové položky. Cenu
ovlivňují násobky návnad a lokací z **Výpočtu cen**; u ryby s více návnadami
platí nejnižší násobek a u lokací nejlevnější z nich.

Formulář editoru má šířku 920 px a používá pevné šířky sloupců, aby se zachoval
asymetrický vzhled z návrhu a pole se neroztahovala podle délky hodnot.

## Export a import

Menu **Data a zálohy → Exportovat…** otevře dialog s volbou:

- **Ceny a nastavení** – stávající úplná JSON záloha,
- **Výjimky odhadu** – jen uživatelské výjimky.

Menu **Data a zálohy → Importovat…** otevře stejně koncipovaný dialog:

- **Ceny a nastavení** – obnovení úplné zálohy s potvrzením,
- **Výjimky odhadu** – import samostatného souboru s výjimkami.

Popisek každé volby je v dialogu **nad příslušným tlačítkem**. U importu
výjimek se dialog s volbou `Přepsat importem` / `Ponechat stávající` otevře jen
tehdy, když import obsahuje výjimku pro rybu, která už má jinou uživatelskou
výjimku. Neznámé ryby se přeskočí a nahlásí. Systémová pravidla se neexportují.
Controller při konfliktu emituje `exceptionImportReady(count)` a QML podle něj
otevře dialog.

QML objekty pro testy: `exportChoice`, `exportPricesNote`,
`exportPricesChoice`, `exportExceptionsNote`, `exportExceptionsChoice`,
`importChoice`, `importPricesNote`, `importPricesChoice`, `importExceptionsNote`,
`importExceptionsChoice`, `exceptionsExportDialog`, `exceptionsImportDialog`,
`exceptionImportConflictDialog`, `exceptionImportOverwrite`, `exceptionImportKeep`.

Kód: [main.qml](../fishao_market/ui/qml/main.qml),
[ui/controller.py](../fishao_market/ui/controller.py) (`importExceptions`,
`resolveExceptionImport`), [store.py](../fishao_market/store.py)
(`Store.export_exceptions`, `Store.import_exceptions`).

## Cooldown aktualizací

- Po odeslání wiki/Tracker požadavku běží 60 s ochrana.
- Wiki tlačítko a Synchronizace sdílejí `wikiCooldown`.
- Načítání z Trackeru má vlastní `trackerCooldown`.
- Wiki tlačítko je během ochrany disabled a zobrazuje např. `Wiki za 42 s`.
- Dialogy Synchronizace a Tracker zobrazí odpočet a nepovolí start.
- Controller kontroluje limit i při přímém volání slotu, takže jej nelze obejít
  jen z QML.
- Timer je pouze v paměti a po restartu se resetuje.

Kód: [ui/controller.py](../fishao_market/ui/controller.py) (`_remaining`,
`_start_cooldown`, `_tick_cooldowns`).

## Překlady a formátování

- Všechny viditelné texty patří do [text.py](../fishao_market/text.py) nebo
  [ui/strings.py](../fishao_market/ui/strings.py).
- `strings(language)` vrací mapu `words`; QML k ní přistupuje přes `market.words`.
- Jazykový `ComboBox` řadí aktuálně vybraný jazyk na první místo; přepnutí je
  proto vždy na indexu `1`.
- Ceny formátuje `price()`, procenta `percent()`; česká varianta používá
  desetinnou čárku a znaménko `−`.
- Nové texty musí mít českou i anglickou variantu.

## Typování QML

- Preferuj konkrétní typy: `property int`, `property string`, `property bool`,
  `property real`, `required property Market market`, `property list<string>`.
- `Market`, `Catalog`, `History` a `ShopHudService` jsou registrované jako QML
  typy v modulu `FishaoMarket` ([ui/app.py](../fishao_market/ui/app.py),
  `register_qml_types`). Komponenty je mohou používat přes `required property`.
- `property var` je povolen jen pro `QVariantMap`, JavaScriptový objekt,
  polymorfní `QObject` (např. `ShopHudService` vs. fallback) nebo `modelData`
  delegáta. Na stejném či předchozím řádku musí být komentář
  `// Qt boundary: <důvod>`; hlídá to
  [test_typing.py](../tests/test_typing.py).
- Seznamy řetězců používej jako `property list<string>`, ne `var`.
- `objectName` a `Accessible.name` zůstávají i u typovaných komponent.

## Tipy pro QML

- Používá se `QQuickStyle Fusion`, protože nativní styl ignoruje vlastní pozadí.
- `ListView` používá `reuseItems`; delegáti musí deklarovat všechny používané
  role jako `required property`.
- Qt `Canvas` neumí `roundRect`; používej ručně skládanou cestu.
- Pro testovatelné prvky přidej `objectName` (např. `wikiAction`,
  `catalogSearch`, `syncStart`). Testy je hledají přes `findChild`.
- Nepřidávej zoom grafu; historie se posouvá vodorovně s pevným krokem dne.
- Barva nesmí být jediný nositel informace: u dnešní ceny je šipka, u změny
  znaménko.
- UI testy běží headless s `QT_QPA_PLATFORM=offscreen`.

## Úpravy vzhledu

Paleta je v [Theme.qml](../fishao_market/ui/qml/Theme.qml) (`ocean`, `ink`,
`teal`, `mint`, `blue`, `violet`, `up`, `down`, …). Pro nové prvky používej
existující barvy, aby zůstal vzhled konzistentní. Větší změny je dobré ověřit
při šířce 900 px (minimum) i 1180 px (výchozí).
