# Uživatelské rozhraní

UI je postavené na **Qt Quick/QML**. Python část drží stav a data, QML pouze
vykresluje a posílá uživatelské akce zpět.

## Komponenty

| Soubor | Role |
|---|---|
| `qml/main.qml` | Hlavní okno, hlavička, menu, dialogy (ruční cena, vlastní odhad, synchronizace, Tracker, export/restore, CSV) a přepínání stránek. |
| `qml/CatalogPane.qml` | Tabulka katalogu, hledání, řazení, tlačítka aktualizací a přepínač Běžné/Zářivé. |
| `qml/DetailPane.qml` | Detail ryby s historií, statistikami a grafem. |
| `qml/HistoryChart.qml` | Vykreslení grafu na `Canvas`, hover a tooltip. |
| `qml/ActionButton.qml` | Společný styl tlačítek (primární/sekundární, hint, tmavá hlavička). |
| `qml/VariantSwitch.qml` | Přepínač Běžné/Zářivé. |
| `qml/RarityStars.qml` | Pět hvězd pro vzácnost, plné zlaté a prázdné šedé. |
| `qml/Theme.qml` | Barevná paleta a základní vizuální konstanty. |
| `qml/ShopHudWindow.qml` | Pasivní bezrámečkové click-through HUD okno v designu herního obchodu (Windows / X11). |
| `qml/qmldir` | Registrace QML modulu. |

`Market` se do QML vkládá jako kontextová proměnná `market`. QML nesmí
importovat Python moduly ani přímo otevírat databázi.

## Model `Market`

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
| `detailBaits` | Lokalizovaný seznam návnad otevřené ryby, např. `Ryba, Hmyz`; bez dat `—`. |
| `customConfig`, `customDefaults`, `customModified` | Stav vlastního odhadu. |
| `wikiCooldown`, `trackerCooldown` | Zbývající sekundy ochrany aktualizací. |
| `status`, `sourceLine` | Textový stav a datum posledních zdrojů. |
| `shopHud` | Stav HUDu: `enabled` (funkce zapnutá), `scanning` (snímání běží), `shopOpen`, `buttonText`, `hotkeyText` a `statusText`. |

HUD zobrazuje 7 řádků 1:1 s novým obchodem; pokud OCR jednu rybu nerozpozná,
zůstane na jejím místě prázdný slot, aby se ostatní řádky neposunuly.

### Akce

| Slot | Význam |
|---|---|
| `start()` | První načtení databáze. |
| `updateFrom("wiki")` | Spustí aktualizaci cen z wiki. |
| `loadTracker(history, estimates)` | Načte z Trackeru zvolené části: historii a/nebo odhady. |
| `syncCatalog(addNew, updateExisting)` | Ruční synchronizace katalogu s volbou přidání a aktualizace. |
| `saveEstimateException(fishId, draft)`, `deleteEstimateException(fishId)` | Uloží nebo odstraní výjimku výpočtu. |
| `exceptionFor(fishId)`, `exceptionPreview(fishId, draft)` | Načte hodnoty editoru a náhled před/po změně. |
| `setVariant(0/1)` | Přepne Běžné/Zářivé ryby. |
| `selectFish(id)`, `openFish(id)`, `closeDetail()` | Práce s výběrem a detailem. |
| `setDetailVariant(0/1)` | Přepne variantu v otevřeném detailu. |
| `manual(day, amount, replace)` | Ruční cena. |
| `saveCustomEstimate(...)`, `resetCustomEstimate()` | Konfigurace vlastního odhadu. |
| `fileAction("export" / "restore" / "csv", url)` | Práce se soubory. |
| `tradeDay()` | Aktuální tržní den (`YYYY-MM-DD`, v neděli sobota). |

## Hlavička katalogu

Pod titulkem je jeden ovládací řádek:

```text
[Běžné | Zářivé]  [ hledat… ]  [Aktualizovat ceny z wiki] [Vlastní odhad]
```

- Načítání z Trackeru je v menu **Data a zálohy → Načíst data z Trackeru…**,
  kde se volí historie a/nebo odhady cen.

- Přepínač variant je vlevo.
- Vyhledávání má šířku 140–200 px podle místa.
- Tlačítka aktualizací jsou hned za vyhledáváním s mezerou a zbytek řádku
  zabírá flexibilní prostor, takže skupina není nalepená na pravém okraji.
- Při minimální šířce 900 px se řádek vejde; vyhledávání se zkrátí.

## Tabulka katalogu

Model `Catalog` je `QAbstractListModel`. Role:

| Role | Význam |
|---|---|
| `fishId`, `fishName`, `otherName` | Identita a oba názvy. |
| `rarity` | Vzácnost 1–5 pro hvězdy a řazení; `0` znamená neznámou. |
| `typicalText`, `observedText` | Typická cena a rozpětí. |
| `estimateText` | Výchozí odhad (u zářivé varianty násobený trojkou, u Monster Baitu násobený `monster_factor`, včetně výjimek). |
| `customText` | Vlastní odhad (u zářivé varianty násobený `shiny_factor`, u vzácných ryb násobený vzácností v kategorii). |
| `todayText` | Dnešní cena včetně šipky pohybu. |
| `changeText` | Procentuální změna vs typická. |
| `saleText`, `saleHint`, `saleTone` | Skóre nabídky vůči cílové ceně, podklady pro tooltip a zelené zvýraznění od 90 %. |
| `todayTone`, `changeTone` | `up`, `down` nebo prázdné pro neutrální barvu. |
| `days`, `latest` | Počet záznamů a poslední den. |

Řazení podporuje `name`, `rarity`, `typical`, `observed`, `estimate`, `custom`,
`days`, `latest`, `today`, `sale` a `change`. Chybějící hodnoty jsou vždy na konci.

### Viditelnost sloupců

Tabulka se zmenšuje podle šířky pane; jde o orientační prahy v
`CatalogPane.qml`:

| Sloupec | Zobrazí se od |
|---|---:|
| Vzácnost | vždy |
| Dnešní ziskovost | vždy |
| Dnešní cena | 560 px |
| Změna vs typická | 660 px |
| Výchozí odhad | 820 px |
| Vlastní odhad | 920 px |
| Počet záznamů | 1260 px |
| Rozpětí | 1180 px |
| Poslední záznam | 1390 px |

Jméno je flexibilní. Vzácnost a typická cena zůstávají viditelné vždy.

## Detail a graf

- Detail je stránka v hlavním okně, ne samostatné okno.
- Jedno kliknutí na řádek otevře detail; `×` nebo `Esc` zavře a ponechá výběr.
- V řádku nad grafem je přepínač varianty, vzácnost v pěti hvězdách, políčko
  **V kategorii** (např. `100× vzácnější`, u běžné ryby jen `Běžná v kategorii`),
  políčko **Návnady** (např. `Ryba, Hmyz`) a období. Vzácnost v kategorii
  i návnady se týkají obou variant.
- Pod tímto řádkem jsou čtyři karty s názvem a hodnotou pod ním: Dnešní cena,
  Proti typické, Typická cena a Počet záznamů. Graf se kvůli nim automaticky
  zmenší.
- Graf zobrazuje celou historii s pevným krokem 68 px na den; delší historii
  posouváš vodorovně tažením nebo posuvníkem. Po otevření je zobrazený
  nejnovější konec. Graf nemá zoom.
- Osa X používá `DD-MM` pro každý den, hover ukazuje celé `DD-MM-YYYY`.
- Pravý pruh grafu je široký 190 px, aby se popisky a hover hodnota neořezávaly.
- Fialový pás je výchozí odhad, modrý vlastní odhad. Pásy nemají obrysy;
  hover na jejich okraj ukáže horní nebo spodní hranici s hodnotou.
- Hover vrací datum, cenu, zdroj a vodorovnou čáru.
- Chybějící dny nejsou interpolované; čára se přeruší.

Geometrii a data grafu připravuje `ui/history.py` (`frame`, `pick`), kreslení
`qml/HistoryChart.qml`. Vzorkování pro velké množství bodů je v `timeline.py`.

## Cooldown aktualizací

- Po odeslání wiki/Tracker požadavku běží 60 s ochrana.
- Wiki tlačítko a Synchronizace sdílejí `wikiCooldown`.
- Načítání z Trackeru má vlastní `trackerCooldown`.
- Wiki tlačítko je během ochrany disabled a zobrazuje např. `Wiki za 42 s`.
- Dialogy Synchronizace a Tracker zobrazí odpočet a nepovolí start.
- Controller kontroluje limit i při přímém volání slotu, takže jej nelze obejít
  jen z QML.
- Timer je pouze v paměti a po restartu se resetuje.

## Překlady a formátování

- Všechny viditelné texty patří do `ui/strings.py` nebo `text.py`.
- `strings(language)` vrací mapu `words`; QML k ní přistupuje přes `market.words`.
- Jazykový `ComboBox` řadí aktuálně vybraný jazyk na první místo; přepnutí je
  proto vždy na indexu `1`.
- Ceny formátuje `price()`, procenta `percent()`; česká varianta používá
  desetinnou čárku a znaménko `−`.
- Nové texty musí mít českou i anglickou variantu.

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

Paleta je v `Theme.qml` (`ocean`, `ink`, `teal`, `mint`, `blue`, `violet`,
`up`, `down`, …). Pro nové prvky používej existující barvy, aby zůstal vzhled
konzistentní. Větší změny je dobré ověřit při šířce 900 px (minimum) i 1180 px
(výchozí).
