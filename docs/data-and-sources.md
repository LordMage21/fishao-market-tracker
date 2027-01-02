# Data a zdroje

Tento dokument popisuje datový model, zálohy a práci s veřejnými zdroji.
Rozhodnutí a důvody jsou v [rozhodnutích](decisions.md); soubory a symboly
v [mapě kódu](code-map.md).

## Datová složka

| Platforma | Umístění |
|---|---|
| Windows | `%LOCALAPPDATA%\FishaoMarket` |
| Linux | `$XDG_DATA_HOME/FishaoMarket`, výchozí `~/.local/share/FishaoMarket` |

Databáze je `fishao.sqlite3`. První release zakládá jen aktuální schéma a
nepřebírá žádné starší databázové soubory.

Kód: [ui/app.py](../fishao_market/ui/app.py) (`_paths`),
[store.py](../fishao_market/store.py) (`data_dir`).

## SQLite schéma

| Tabulka | Význam |
|---|---|
| `catalog(id, name_cs, name_en)` | Názvy ryb. ID je herní ID, katalog se nikdy nemaže. |
| `estimates(fish_id, low, high)` | Poslední odhad Trackeru pro běžnou variantu. |
| `wiki_days(day, recorded_at)` | Dny, pro které existuje úplný wiki snímek. |
| `observations(fish_id, day, shiny, price, source, recorded_at)` | Jednotlivé ceny. Primární klíč je `(fish_id, day, shiny)`. |
| `settings(key, value)` | Jazyk, konfigurace, metadata a stav archivů. |
| `source_assets(url, body, fetched_at)` | Místní cache verzovaných wiki assetů. Není součástí JSON zálohy. |
| `fish_hud_metrics(fish_id, shiny, today_price, observed_low, observed_high, typical_price, custom_low, custom_high, sale_target, sale_score, sale_score_tone, updated_at)` | Odvozené, předpočítané metriky pro nativní Rust HUD (min/max a výhodnost). Není součástí JSON zálohy; přepočítává se při každé změně dat. |

`shiny` je `0` pro běžnou a `1` pro zářivou variantu. `source` je `wiki`,
`manual` nebo `tracker`. Cena musí být kladná a nejvýše `1_000_000_000`.

Kód: [store.py](../fishao_market/store.py) (`SCHEMA`, `TABLES`,
`Store._prepare_schema`).

### Význam settingů

| Klíč | Hodnota |
|---|---|
| `language` | `cs` nebo `en`. |
| `estimates_at` | UTC čas posledního úspěšného načtení odhadů Trackeru. |
| `custom_estimate` | JSON konfigurace výpočtu cen (dříve vlastního odhadu). |
| `stats_start` | ISO den, od kterého se počítají Pozorované rozpětí a Typická cena. Chybějící klíč = výchozí den z `price_defaults.json` (`stats_from`); prázdná hodnota = vědomě celá historie. |
| `show_default_estimate` | `1` zobrazuje výchozí odhad v tabulce a grafu; výchozí je `0`. |
| `estimate_exceptions` | JSON mapa `{fish_id: pravidlo}` pro uživatelské výjimky výpočtu ceny. Chybějící klíč znamená „použít systémovou nebo výchozí hodnotu“; hodnota rovná zděděné se neukládá jako pevná. |
| `price_defaults_override` | Serverová vrstva výchozích konstant vzorce a `stats_from`; přebíjí `defaults/price_defaults.json`, ale ne uživatelský `custom_estimate`. |
| `bait_multipliers_override` | Serverová vrstva výchozích násobků návnad; přebíjí `defaults/bait_multipliers.json`. |
| `location_multipliers_override` | Serverová vrstva výchozích násobků lokací; přebíjí `defaults/location_multipliers.json`. |
| `system_exceptions_override` | Serverová vrstva systémových výjimek; nahrazuje přibalený `fish_exceptions.json`, uživatelské `estimate_exceptions` mají přednost. |
| `pricing_auto_sync` | `1` (výchozí) stahuje při startu `/api/v1/pricing`; `0` vypne automatické stahování výchozích hodnot. |
| `server_pricing_etag` | ETag posledního úspěšně aplikovaného `/api/v1/pricing` pro `If-None-Match`/`304`. |
| `asset_pack_dir` | Volitelná absolutní cesta k externímu asset packu (miniatury ryb + FMD3 deskriptory); prázdná hodnota = automatické hledání. |
| `catalog_added` | JSON mapa `{fish_id: "YYYY-MM-DD"}` pro ryby přidané synchronizací. |
| `fish_meta_extra` | JSON mapa `{fish_id: [vzácnost, level]}` pro nové a aktualizované ryby. |
| `fish_factor_extra` | JSON mapa `{fish_id: factor}` pro změny faktoru vůči přibalenému `fish_factors.json`. `1` znamená běžnou rybu. |
| `fish_bait_extra` | JSON mapa `{fish_id: [klíče návnad]}` pro změny vůči přibalenému `fish_baits.json`. |
| `fish_size_extra` | JSON mapa `{fish_id: [nejmenší, průměrná, největší]}` délek v cm pro změny vůči přibalenému `fish_sizes.json`. |
| `fish_location_extra` | JSON mapa `{fish_id: [id lokací]}` pro změny vůči přibalenému `fish_locations.json`. |
| `fish_spot_extra` | JSON mapa `{fish_id: [id sub-lokací]}` pro změny vůči přibalenému `fish_spots.json`. |
| `location_extra` | JSON mapa `{location_id: [název, level]}` pro změny vůči přibalenému `locations.json`. |
| `tracker-month:YYYY-MM` | `1` znamená, že měsíc je uzavřený a znovu se nestahuje. |

Kód: [store.py](../fishao_market/store.py) (`Store.setting`, `Store._set`,
`ESTIMATE_EXCEPTIONS_KEY`).

## Pravidla zápisu cen

- Jeden záznam na rybu, variantu a den.
- Import Trackeru **nepřepisuje** existující záznamy; konflikt se jen započítá.
- Ruční cena jde zapsat jen na den bez záznamu, nebo přepisem vlastního
  ručního záznamu (automaticky, bez potvrzení). Den s cenou z wiki nebo
  Trackeru je pro ruční zápis chráněný.
- Wiki snímek má přednost. Opakovaná aktualizace ve stejný den nahradí dnešní
  snímek novějšími cenami.
- Neúplný nebo zastaralý wiki snímek se odmítne a historie zůstane beze změny.
- V neděli je trh zavřený; „aktuální tržní den“ se bere jako sobota.

Kód: [store.py](../fishao_market/store.py) (`Store.add_market`,
`Store.add_manual`, `Store.add_tracker_history`, `market_day`).

### Přepočet cen na vzácnost v kategorii při importu

FISHAO Market od **1. 12. 2026** oceňuje ryby i podle toho, jak jsou vzácné vůči
ostatním rybám stejné hvězdičkové kategorie. Ceny a odhady 47 dotčených ryb,
které přijdou ze zdroje dat s datem **do 30. 11. 2026** včetně, se při importu
přepočítají `round_half_up(cena / factor)`; ceny od 1. 12. 2026 jsou už v novém
modelu. Přepočet se týká běžné i zářivé varianty a zdrojů `wiki`, `manual` i
`tracker`. Nejde o migraci starší databáze: nová databáze vzniká z catalog-only
seedu a starší databáze se nepřebírají. Pozdější změna faktoru při synchronizaci
historii nepřepisuje; nový faktor se použije pro vlastní odhad a ceny zapsané od
1. 12. 2026 dál.

Kód: [store.py](../fishao_market/store.py) (`RARITY_PRICE_START`, importní
cesty), [estimate.py](../fishao_market/estimate.py) (`scale_price`).

## Odvozené hodnoty v tabulce

`Store.summaries()` počítá pro každou variantu:

- **pozorované rozpětí**: min–max při alespoň 2 dnech,
- **typická cena**: medián ze všech zaznamenaných cen (už od prvního záznamu,
  včetně dnešní ceny, pokud existuje),
- **dnešní cena**: přesná cena aktuálního tržního dne,
- **předchozí cena**: poslední záznam před dnešním dnem,
- **změna**: `(dnešní − typická) / typická × 100`, pokud existují obě hodnoty.

Dnešní cena se barví podle předchozí ceny; změna podle znaménka. Chybějící
hodnoty se zobrazují jako `—`. Výpočty jsou čistě lokální a nevyžadují žádný
požadavek na síť.

Pro zářivou variantu se nejdřív použijí přesné uložené ceny. Dny, pro které
existuje jen běžná cena, se dopočítají jako `round(3 × běžná cena)` a v paměti
dostanou zdroj `derived`; do databáze se neukládají. Výchozí odhad se pro
zářivou variantu násobí třemi, vlastní odhad násobkem `shiny_factor`
z konfigurace (výchozí `3`). Přesná zářivá cena má vždy přednost před derivací.

Kód: [store.py](../fishao_market/store.py) (`price_stats`, `Fish`,
`Store.summaries`, `Store.fish_history`).

## Zálohy

Export vytváří JSON s `format: 2` a těmito částmi:

```json
{
  "format": 2,
  "catalog": [[14, "Piraňa", "Piranha"]],
  "estimates": [[14, 20, 80]],
  "wiki_days": [["2026-11-26", "2026-11-26T12:00:00+00:00"]],
  "observations": [[14, "2026-11-26", 0, 20, "wiki", "2026-11-26T12:00:00+00:00"]],
  "settings": {"language": "cs"}
}
```

Záloha se před obnovením validuje:

- formát a typy tabulek,
- neprázdný a unikátní katalog,
- platná ID, ceny, dny, časy a zdroje,
- jazyk a konfigurace vlastního odhadu,
- data přidaných ryb, jejich metadata, faktory, návnady a velikosti,
- úplnost každého wiki snímku: dvě ceny pro každou rybu, která v daný den
  už byla v katalogu,
- odhady pouze pro existující ryby.

Obnova nejdřív všechno ověří a potom v jedné transakci nahradí tabulky i
nastavení. Maximální velikost zálohy je 128 MB. Uživatelské výjimky jsou
součástí `settings`, ale jdou přenášet i samostatně.

Samostatný export výjimek vytváří malý JSON:

```json
{
  "format": 1,
  "kind": "fishao-market-exceptions",
  "exported_at": "2026-12-13T12:00:00+00:00",
  "exceptions": {
    "14": {"base": 9, "description": "vlastní úprava"}
  }
}
```

Export obsahuje jen uživatelské výjimky; systémová pravidla zůstávají součástí
aplikace. Import nejdřív soubor ověří, neznámé ryby přeskočí a nahlásí. Nové
výjimky přidá; pokud se u stejné ryby liší od stávající uživatelské výjimky,
zeptá se, zda konfliktní výjimky přepsat importem, nebo ponechat stávající.
Neplatný soubor se odmítne ještě před zápisem.

Kód: [store.py](../fishao_market/store.py) (`atomic_json`, `read_backup`,
`validate_backup`, `Store.export`, `Store.restore`, `Store._replace`,
`read_exception_export`, `Store.export_exceptions`, `Store.import_exceptions`),
[ui/jobs.py](../fishao_market/ui/jobs.py) (`run_job`),
[ui/controller.py](../fishao_market/ui/controller.py) (`fileAction`,
`importExceptions`, `resolveExceptionImport`).

Dlouhodobé datované zálohy jsou v [adresáři `data/`](../data/README.md). Leží
v repozitáři, aby přežily výpadek Trackeru nebo ztrátu počítače; aplikace je
automaticky nenačítá. Vedle úplné zálohy je tam i zdrojový archiv původních cen
Trackeru před přepočtem na vzácnost v kategorii.

## Katalogová synchronizace

Synchronizace je ruční akce z **Data a zálohy → Synchronizace…**. Dialog má dvě
nezávislé volby:

- **Přidat nové ryby z wiki** – zapíše jen ID, která v lokálním katalogu nejsou.
- **Aktualizovat stávající ryby** – u známých ID obnoví český/anglický název,
  vzácnost, nejnižší level, faktor vzácnosti, návnady, velikosti a lokace. Historie se nemění.

Obě volby se provedou z jednoho stažení katalogu. Verzované soubory se stáhnou,
jen pokud jejich přesná URL ještě není v místní cache; vstupní stránka se vždy
načte čerstvá. Po úspěšném zpracování zůstanou v cache jen soubory aktuální
verze. Cache neskracuje samotnou akci: při stejné verzi wiki se znovu použije
stažený obsah, ale zvolené přidání nebo aktualizace se provedou vždy.

Nové ryby nemusí mít odhad Trackeru. Tracker při aktualizaci dostane seznam
„volitelných“ ID, takže chybějící nové ryby neblokují aktualizaci ostatních.
Jejich cena se počítá z vlastního odhadu. Pokud se přidávají nové ryby a dnes
už existuje wiki snímek, aplikace zkusí doplnit i dnešní ceny; když to selže,
nové ryby začnou až dalším tržním dnem, aby zůstal dnešní snímek úplný.

Kód: [ui/jobs.py](../fishao_market/ui/jobs.py) (`sync_catalog`),
[sources.py](../fishao_market/sources.py) (`fetch_catalog_details`,
`CatalogAssetCache`), [store.py](../fishao_market/store.py)
(`Store.add_catalog_fish`, `Store.update_catalog_fish`).

## Veřejné zdroje a požadavky

| Akce | Požadavky | Poznámka |
|---|---:|---|
| Wiki – ceny | **1** | Celý trh v jednom HTML dokumentu. |
| Wiki – katalog | **4** při první nebo změněné verzi, **1** při opakování | Stránka se načítá vždy; tři verzované assety se berou z cache podle přesné URL. Jen ručně. |
| Wiki – doplnění dnešních cen při sync | **+1** | Jen když dnes už snímek existuje a přidávají se nové ryby. |
| Tracker – odhady | **2** | Stránka + jeden JS soubor. |
| Tracker – historie | **1 na neuzavřený měsíc** | Uzavřené měsíce se přeskakují. |

Zásady:

- Nikdy se nedotahují jednotlivé ryby.
- Žádné automatické opakování při chybě.
- Při `429` se další archivní požadavky v dané aktualizaci přeskočí.
- Odpověď je omezená na 4 MB, a to i po rozbalení gzipu.
- Wiki používá browser-like hlavičky, protože Cloudflare odmítá aplikací
  specifické User-Agent hodnoty. Nejde o obcházení přihlášení ani placeného
  obsahu, jen o čtení veřejných stránek.
- Verzované assety se neukládají do HTTP cache s plošným `Cache-Control:
  no-cache`; jejich opakované použití řídí místní cache podle přesné URL.
- Stažený JavaScript se nikdy nespouští; pouze se z něj parsují data.

Kód: [sources.py](../fishao_market/sources.py) (`_get`, `MAX_RESPONSE`,
`BROWSER_HEADERS`, `fetch_*`, `parse_*`).

### Wiki trh

`fetch_market()` načte `https://www.fishao.net/wiki/market` a ověří stav trhu,
stáří odpovědi a datum serveru a úplnost vůči lokálnímu katalogu. Výsledkem je
`MarketSnapshot` s cenou pro běžnou i zářivou variantu.

### Wiki katalog

`fetch_catalog_details()` hledá data v assetech SvelteKit aplikace. Vždy načte
čerstvou stránku `wiki/fish`, z ní najde hlavní JS soubor, data ryb a české
překlady; stažené soubory použije z místní cache, pokud už jejich přesná URL
existuje. Data obsahují názvy, vzácnost, lokace, levely, faktor vzácnosti
v kategorii, klíče návnad a délky (nejmenší / průměrná / největší v cm).
Level 100 (Lucky Raft) se pro odhad bere jako level 0. Velikosti se ukládají
jako přibalená metadata a v aktuálním sync formátu se nepřenášejí přes centrální
server.

Konkrétní tvary regexů a pořadí kandidátů jsou v kódu; při změně minifikace
wiki se upraví `fetch_catalog_details()` a jeho testy, ne dokumentace.

### Tracker

- Odhady: `window.FISHAO_ESTIMATED_PRICES` v JS assetu.
- Historie: veřejný Firestore endpoint `fishao_market_daily`, jeden dotaz na
  měsíc. Data začínají resetem **10. 11. 2026**.
- Obě části se stahují jen na základě voleb v dialogu **Načíst data
  z Trackeru…**; aplikace nic nedoplňuje z přibaleného archivu.
- Při konfliktu více cen pro stejnou rybu a den se mezi nimi nehádá; záznam se
  přeskočí a započítá jako konflikt.

Kód: [sources.py](../fishao_market/sources.py) (`fetch_estimates`,
`fetch_tracker_history`, `parse_tracker_month`, `read_tracker_csv`),
[ui/jobs.py](../fishao_market/ui/jobs.py) (`tracker`),
[store.py](../fishao_market/store.py) (`Store.add_tracker_history`).

## Výpočet cen a vlastní odhad

Nastavení **Výpočet cen** (dříve Vlastní odhad) je menu se dvěma poddialogy:
**Vlastní odhad** (konstanty) a **Násobky návnad**. Výsledný sloupec se jmenuje
**Vlastní odhad**. Výchozí konfigurace:

```text
global       = 0.9
base         = [5, 15, 40, 120, 400] # 1★–5★
level_step   = 40
range_low    = 0.8
range_high   = 1.3
shiny_factor = 3                     # násobek zářivé ceny
bait_factors = {monster: 2}           # výchozí násobek; 1 = bez vlivu
location_factors = {9: 2.7, 10: 3.7}  # Thombani Town, Marshville
```

Výchozí hodnoty nejsou v kódu, ale ve třech přibalených JSON souborech
v `fishao_market/defaults/`: `price_defaults.json` (vzorec),
`bait_multipliers.json` (násobky návnad) a `location_multipliers.json`
(plný seznam 24 lokací v pořadí mapy).
Správce je při updatu marketu upraví a commitne; aplikace je načítá při startu.
Násobky lokací a návnad se negenerují z wiki (na rozdíl od metadat přes
`capture_meta`) – jde o balanční údaje z oznámení vývojářů.

Pro už nainstalovanou aplikaci se výchozí hodnoty a systémové výjimky dají
změnit bez nového buildu přes serverový `/api/v1/pricing` (viz rozhodnutí 29):
server je skládá ze stejných souborů v `fishao_market/` a klient je ukládá do
override vrstev v `settings`. Pořadí platí: přibalené defaults < serverový
override < uživatelský `custom_estimate` / `estimate_exceptions`. Server tedy
nikdy nepřepíše vlastní výpočet ani uživatelské výjimky; **Obnovit výchozí**
vrátí efektivní serverový default.

Výpočet:

```text
raw   = global × base[rating] × (1 + level / level_step)
low   = round_half_up(range_low × raw)
high  = round_half_up(range_high × raw)
low  *= 1 / factor
high *= 1 / factor
pokud baits není prázdné:
    bait = min(bait_factors.get(key, 1) pro key v baits)
    low  = round_half_up(bait × low)
    high = round_half_up(bait × high)
shiny = round_half_up(shiny_factor × low/high)
```

`raw` je očekávaná cena ryby; hra z ní losuje uniformně mezi `range_low` a
`range_high`. Od 14. 12. 2026 se používá rozsah `0.8–1.3`; uživatel si obě
hranice může ve **Výpočtu cen** změnit (např. zpět na širší `0.6`–`1.5`).

U ryby s lokacemi se místo levelu použije násobek nejlevnější lokace:
`location_factors[id]`, jinak `1 + level_lokace / level_step` (Lucky Raft
se počítá jako level 0). Násobek je „před slevou“, takže se na něj dál
aplikuje `global`. Chybějící lokace u ryby vrátí výpočet na level vzorec.

Metadata vzácnosti a nejnižšího levelu jsou v `fish_meta.json`; faktory
vzácných ryb v `fish_factors.json`, návnady v `fish_baits.json`, velikosti
v `fish_sizes.json`, lokace v `locations.json` a `fish_locations.json`
a systémová pravidla výpočtu v `fish_exceptions.json`. Výchozí
hodnoty reprodukují odhady Trackeru u všech ryb kromě tří s návnadou Monstrum,
kde Tracker změnu z 1. 12. 2026 nezahrnuje. Uživatel může konfiguraci změnit;
ukládá se do databáze i do zálohy a kdykoli ji může obnovit. Násobky jsou kladná
čísla, výchozí `1`; hodnota pod `1` cenu snižuje. U ryby s více návnadami platí
nejnižší násobek a chybějící násobek se bere jako `1`. Konfigurace musí být
kompletní včetně `bait_factors` a `location_factors`.

Při zobrazení se **Výchozí odhad** počítá vždy z výchozí konfigurace, zatímco
**Vlastní odhad** používá uloženou uživatelskou konfiguraci. Ziskovost a ostatní
výpočty ceny používají **Vlastní odhad**, ne výchozí: ziskovost je pozice nabídky
v pásmu od `min(nejmenší pozorovaná cena, spodní odhad)` do
`max(pozorované maximum, horní odhad)`.
Uložené odhady Trackeru zůstávají surové; změna `bait_factors` se projeví bez
přepisu databáze. Zobrazení výchozího odhadu se řídí `show_default_estimate`;
skrytí nemění výpočty.

Pozorované rozpětí a Typická cena se počítají od `stats_start` (včetně).
Počet záznamů a čára historie v grafu zůstávají celé; zvolené datum se v grafu
vyznačí svislou čarou. Bez uloženého nastavení se použije výchozí den
z `defaults/price_defaults.json` (`stats_from`, právě `2026-12-14`; `null`
znamená celou historii); prázdná uložená hodnota je volba celé historie.
V kalendáři je výchozí den označený barvou a lze ho nastavit tlačítkem
**Výchozí den**.

Kód: [estimate.py](../fishao_market/estimate.py) (`DEFAULT_CONFIG`,
`normalize_config`, `estimate`, `shiny_estimate`), [store.py](../fishao_market/store.py)
(`Store.custom_estimate_config`, `Store.set_custom_estimate`).

Herní metadata a názvy v přibalených JSON souborech obsahují obsah FISHAO,
který vlastní GamoVation B.V. a **není** součástí MIT licence — viz
[NOTICE](../NOTICE). Miniatury ryb a FMD3 deskriptory se do repozitáře
nepřibalují; uživatel si je může připojit jako volitelný externí asset pack
(`fish/*.webp`, `fish_icon_descriptors.bin`) v Nastavení. Bez packu aplikace
zobrazuje původní placeholder a HUD rozpoznávání je vypnuté.

## Výjimky odhadu

**Spravovat výjimky…** na hlavní stránce vedle **Výpočet cen** umožňuje pro
jednu rybu změnit jen vybrané složky výpočtu: hvězdičky a základ, vzácnost
v kategorii, návnady, lokace, násobek lokace, spodní a horní násobek, násobek
zářivé ceny a datum platnosti výjimky (`effective_from`).
U velikosti jde zvlášť přepsat nejmenší, průměrnou a největší délku; průměr se
nikdy nedopočítává. U každé položky lze ponechat zděděnou hodnotu, nebo zadat
pevnou hodnotu.
Hodnota, která se rovná zděděné, se nepovažuje za změnu a neukládá se.

Datum `effective_from` určuje den (`YYYY-MM-DD`, nejvýše dnešní UTC den), od
kterého výjimka platí. Pro statistiky ryby (v tabulce, detailu, grafu,
ziskovosti i `fish_hud_metrics`) se bere **pozdější z obou dat**
`max(stats_start, effective_from)` (při prázdném `stats_start` platí
`effective_from`); samotná výjimka odhadu zůstává platná i při novějším
`stats_start`. V uživatelské vrstvě může `effective_from: null` explicitně
zrušit systémové datum; celkové tlačítko **Obnovit** uživatelskou vrstvu
odstraní a vrátí systémové datum.

Platí tři vrstvy:

1. **Default ryby** – katalog a konfigurace. U Flying Fish je to level `60`.
2. **Systémová výjimka** – pravidlo hry v
   [fish_exceptions.json](../fishao_market/fish_exceptions.json), případně
   přebité serverovou vrstvou `system_exceptions_override` ze synchronizace.
   U Flying Fish je v přibaleném souboru `location_factor: 2.0`.
3. **Uživatelská výjimka** – volitelná pevná hodnota, která má přednost.

Systémová pravidla jsou data, ne kód. `fish_exceptions.json` používá stejný
verzovaný formát jako export uživatelských výjimek (`format`, `kind`,
`exceptions`). Při startu ho načítá `load_builtin_exceptions()`; stejný
validátor `load_exception_document()` používá i import uživatelských výjimek.
Novou herní výjimku tedy stačí přidat do JSON, ne do Pythonu nebo QML. Soubor
vytvořený správcem lze použít jako systémová pravidla i importovat jako
uživatelské výjimky.

Vlastní násobek lokace má výchozí hodnotu `1`, což znamená „žádný vlastní
násobek“ a použije se násobek nejlevnější lokace ryby. Jiná hodnota než `1`
násobek lokace přebije. Vestavěná výjimka `#184 Flying Fish` nastavuje vlastní
násobek lokace `2,0×` (podle pravidla z 19. 12. 2026; dříve `1,0×`), takže
přebije Seagull Harbor (`2,5×`). Platí pro Výchozí i Vlastní odhad. Uživatelská
výjimka ji může přepsat nebo vypnout. Reset u pole vrátí skutečnou výchozí
hodnotu (`1`) a potom se vypne; nedochází k přepínání mezi systémovou a výchozí
hodnotou. Celkové tlačítko **Obnovit** u výjimky odstraní uživatelskou vrstvu
a vrátí systémovou hodnotu (`2,0`). Systémové pravidlo se přitom nemaže. Výjimky mění pouze výpočet, nikoli katalog ani historii. Uživatelské
výjimky se ukládají do `estimate_exceptions` a jsou součástí JSON zálohy.

Editor výjimky vybírá rybu přímo v horním poli; nabídka se otevírá přes
formulář. Celkový stav výjimky se zobrazuje jako **Systémová**, **Vlastní**,
nebo **Systémová · Vlastní**; jednotlivá pole mají jen název, hodnotu a reset.
Ruční přepsání na odlišnou hodnotu se automaticky uloží jako pevná hodnota
`Vlastní`. Když je základ ceny vlastní, všechny hvězdičky zmodrají; kliknutím na
hvězdičku se základ znovu naváže na zvolenou vzácnost.

Samostatný export/import uživatelských výjimek je popsaný výše. Systémová
pravidla se neexportují. Import se u konfliktů ptá, zda přepsat stávající
výjimky importovanými, nebo je ponechat; neznámé ryby přeskočí.

Odhady Trackeru se ukládají už s aplikovaným faktorem, protože je Tracker sám
započítává. Jednorázový přepočet historie se týká pouze uložených pozorování
a starých odhadů z doby před 1. 12. 2026.

Kód: [fishao_market/fish_exceptions.json](../fishao_market/fish_exceptions.json),
[estimate.py](../fishao_market/estimate.py) (`load_exception_document`,
`load_exception_file`, `load_builtin_exceptions`, `normalize_exception`,
`effective_exception`), [ui/controller.py](../fishao_market/ui/controller.py)
(`EXCEPTION_FIELDS`, `exceptionFor`, `exceptionPreview`),
[store.py](../fishao_market/store.py) (`read_exception_export`,
`Store.estimate_exceptions`), [ui/qml/main.qml](../fishao_market/ui/qml/main.qml),
[ui/qml/StateBadge.qml](../fishao_market/ui/qml/StateBadge.qml).

## Sbírky ryb

Druhové sbírky nesouvisející s jednou lokací jsou definované samostatně v
verzovaném JSON souboru [fishao_market/collections.json](../fishao_market/collections.json)
(`format: 1`, pole `collections` se záznamy `{id, name_cs, name_en, fish}`).
Novou sbírku lze přidat úpravou JSON bez zásahu do Pythonu nebo QML. Data slouží
čistě pro filtrování katalogu a zobrazení příslušnosti v detailu ryby; nemění
cenový výpočet ani zálohy.

Kód: [estimate.py](../fishao_market/estimate.py) (`load_collections`,
`fish_collection_map`), [ui/catalog.py](../fishao_market/ui/catalog.py),
[ui/controller.py](../fishao_market/ui/controller.py).

## Údržbové skripty

```powershell
py -3 -m scripts.capture_seed   # obnoví katalogový seed.json z wiki
py -3 -m scripts.capture_meta   # obnoví fish_meta.json, fish_factors.json, fish_baits.json, fish_sizes.json, locations.json a fish_locations.json z wiki
```

Skripty mění pouze přibalené soubory v repozitáři, ne uživatelskou databázi.
Před commitem je zkontroluj a spusť testy.

Kód: [scripts/capture_seed.py](../scripts/capture_seed.py),
[scripts/capture_meta.py](../scripts/capture_meta.py).
