# Data a zdroje

## Datová složka

| Platforma | Umístění |
|---|---|
| Windows | `%LOCALAPPDATA%\FishaoMarket` |
| Linux | `$XDG_DATA_HOME/FishaoMarket`, výchozí `~/.local/share/FishaoMarket` |

Hlavní databáze je `fishao.sqlite3`. Starší `quick.sqlite3` se při prvním
startu jednorázově převezme přes SQLite backup API a zůstane jako bezpečnostní
kopie. Databáze z původní Tk verze (`market.sqlite3`) se použije jen jako zdroj
při vytváření úplně první databáze a zůstává nedotčená.

## SQLite schéma

| Tabulka | Význam |
|---|---|
| `catalog(id, name_cs, name_en)` | Názvy ryb. ID je herní ID, katalog se nikdy nemaže. |
| `estimates(fish_id, low, high)` | Poslední odhad Trackeru pro běžnou variantu. |
| `wiki_days(day, recorded_at)` | Dny, pro které existuje úplný wiki snímek. |
| `observations(fish_id, day, shiny, price, source, recorded_at)` | Jednotlivé ceny. Primární klíč je `(fish_id, day, shiny)`. |
| `settings(key, value)` | Jazyk, konfigurace, metadata a stav archivů. |
| `source_assets(url, body, fetched_at)` | Místní cache verzovaných wiki assetů. Není součástí JSON zálohy. |

`shiny` je `0` pro běžnou a `1` pro zářivou variantu. `source` je `wiki`,
`manual` nebo `tracker`. Cena musí být kladná a nejvýše `1_000_000_000`.

### Význam settingů

| Klíč | Hodnota |
|---|---|
| `language` | `cs` nebo `en`. |
| `estimates_at` | UTC čas posledního úspěšného načtení odhadů Trackeru. |
| `custom_estimate` | JSON konfigurace vlastního odhadu. |
| `estimate_exceptions` | JSON mapa `{fish_id: pravidlo}` pro výjimky výpočtu ceny. Chybějící klíč znamená „použít výchozí hodnotu“; uložená hodnota je pevná, i když se rovná výchozí. |
| `catalog_added` | JSON mapa `{fish_id: "YYYY-MM-DD"}` pro ryby přidané synchronizací. |
| `fish_meta_extra` | JSON mapa `{fish_id: [vzácnost, level]}` pro nové a aktualizované ryby. |
| `fish_factor_extra` | JSON mapa `{fish_id: factor}` pro změny faktoru vůči přibalenému `fish_factors.json`. `1` znamená běžnou rybu. |
| `fish_bait_extra` | JSON mapa `{fish_id: [klíče návnad]}` pro změny vůči přibalenému `fish_baits.json`. |
| `rarity_prices_v1` | `1` znamená, že historie už byla jednorázově přepočítána na model vzácnosti v kategorii. |
| `tracker-month:YYYY-MM` | `1` znamená, že měsíc je uzavřený a znovu se nestahuje. |
| `market_start` | Volitelný starší údaj o začátku trhu; validuje se, pokud existuje. |

## Pravidla zápisu cen

- Jeden záznam na rybu, variantu a den.
- Import Trackeru **nepřepisuje** existující záznamy; konflikt se jen započítá.
- Ruční cena nejde zapsat na den, který už má wiki cenu; u ruční/Tracker ceny
  se nahrazení musí potvrdit.
- Wiki snímek má přednost. Opakovaná aktualizace ve stejný den nahradí dnešní
  snímek novějšími cenami.
- Neúplný nebo zastaralý wiki snímek se odmítne a historie zůstane beze změny.
- V neděli je trh zavřený; „aktuální tržní den“ se bere jako sobota.

### Přepočet historie na vzácnost v kategorii

FishMarket od **1. 12. 2026** oceňuje ryby i podle toho, jak jsou vzácné vůči
ostatním rybám stejné hvězdičkové kategorie. Aplikace proto při prvním otevření
starší databáze jednorázově vynásobí všechny ceny a odhady 47 dotčených ryb
přepočtem `round_half_up(cena / factor)`, ale jen pro dny **do 30. 11. 2026**
včetně. Ceny od 1. 12. 2026 jsou už v novém modelu a zůstanou beze změny.
Příznak `rarity_prices_v1` zaručí, že se přepočet nikdy nezopakuje; přenáší se
i v JSON záloze. Starší záloha bez příznaku se při obnovení přepočítá stejně
jako databáze.

Přepočet se týká běžné i zářivé varianty a zdrojů `wiki`, `manual` i `tracker`.
Surová přibalená data v `seed.json` zůstávají ve starém modelu a přepočet
proběhne až v lokální databázi. Pozdější změna faktoru při synchronizaci už
historii nepřepisuje; nový faktor se použije pro vlastní odhad a pro ceny
zapsané od 1. 12. 2026 dál.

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
- data přidaných ryb, jejich metadata, faktory a návnady,
- úplnost každého wiki snímku: dvě ceny pro každou rybu, která v daný den
  už byla v katalogu,
- odhady pouze pro existující ryby.

Obnova nejdřív všechno ověří a potom v jedné transakci nahradí tabulky i
nastavení. Maximální velikost zálohy je 128 MB.

Dlouhodobé datované zálohy jsou v [adresáři `data/`](../data/README.md). Leží
v repozitáři, aby přežily výpadek Trackeru nebo ztrátu počítače; aplikace je
automaticky nenačítá. Vedle úplné zálohy je tam i zdrojový archiv původních cen
Trackeru před přepočtem na vzácnost v kategorii.

## Katalogová synchronizace

Synchronizace je ruční akce z **Data a zálohy → Synchronizace…**. Dialog má dvě
nezávislé volby:

- **Přidat nové ryby z wiki** – zapíše jen ID, která v lokálním katalogu nejsou.
- **Aktualizovat stávající ryby** – u známých ID obnoví český/anglický název,
  vzácnost, nejnižší level, faktor vzácnosti a návnady. Historie se nemění.

Obě volby se provedou z jednoho stažení:

1. Vždy se čerstvě načte vstupní stránka `wiki/fish`. Verzované soubory
   (hlavní JS, data ryb, české překlady) se stáhnou, jen pokud jejich přesná
   URL ještě není v místní cache.
2. Porovná ID s lokálním katalogem.
3. Podle voleb přidá nové ryby a/nebo aktualizuje známé ryby. Nové ryby dostanou
   `catalog_added`, metadata, faktor a návnady; u známých se změny ukládají jako
   `fish_meta_extra`, `fish_factor_extra` a `fish_bait_extra`.
4. Pokud se přidávají nové ryby a dnes už existuje wiki snímek, zkusí doplnit
   i dnešní ceny; tím vznikne jeden požadavek navíc.
5. Když se dnešní ceny nepodaří stáhnout, nové ryby se přidají až od dalšího
   tržního dne, aby zůstal dnešní snímek úplný.

Cache neskracuje samotnou akci: při stejné verzi wiki se znovu použije stažený
obsah, ale zvolené přidání nebo aktualizace se provedou vždy. Po úspěšném
zpracování se v cache ponechají jen soubory aktuální verze; staré verze se
odstraní. Vstupní stránka se nikdy nekešuje, aby se zjistila právě platná verze.
Aktualizace cen z wiki tuto cache vůbec nepoužívá a vždy žádá aktuální trh.

Nové ryby nemusí mít odhad Trackeru. Tracker při aktualizaci dostane seznam
„volitelných“ ID, takže chybějící nové ryby neblokují aktualizaci ostatních.
Jejich cena se počítá z vlastního odhadu.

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

### Wiki trh

`fetch_market()` načte `https://www.fishao.net/wiki/market` a ověří:

- stav trhu (zavřeno/otevřeno),
- stáří odpovědi a datum serveru,
- úplnost vůči lokálnímu katalogu.

Výsledkem je `MarketSnapshot` s cenou pro běžnou i zářivou variantu.

### Wiki katalog

`fetch_catalog_details()` hledá data v assetech SvelteKit aplikace. Pořadí:

1. vždy čerstvá stránka `wiki/fish`,
2. hlavní JS soubor (z cache, pokud už je jeho URL známá),
3. data ryb (z cache, pokud už je jejich URL známá),
4. české překlady (z cache, pokud už je jejich URL známá).

Odkaz na data ryb se hledá podle známých tvarů importu v hlavním JS souboru.
Jako další vodítko slouží pořadí `modulepreload` odkazů: SvelteKit uvádí
závislosti route před jejím modulem. Nalezený kandidát se vždy ověří podle
obsahu (`fish:[` a `locations:`); bez ověření se nepoužije.

Data ryb obsahují názvy, vzácnost, lokace, levely, faktor vzácnosti v kategorii
(`factor`, výchozí `1`) a klíče návnad (`baits`). Level 100 (Lucky Raft) se pro
odhad bere jako level 0. Pokud se změní minifikace nebo struktura stránky a
čtečka odkazy jednoznačně neurčí, synchronizace skončí chybou po načtení
stránky a hlavního JS souboru. Nespouští žádné postupné prohledávání ostatních
chunků, takže počet požadavků zůstává omezený.

### Tracker

- Odhady: `window.FISHAO_ESTIMATED_PRICES` v JS assetu.
- Historie: veřejný Firestore endpoint `fishao_market_daily`, jeden dotaz na
  měsíc. Data začínají resetem **10. 11. 2026**.
- Obě části se stahují jen na základě voleb v dialogu **Načíst data
  z Trackeru…**; aplikace nic nedoplňuje z přibaleného archivu.

## Vlastní odhad

Výchozí konfigurace:

```text
global       = 0.9
base         = [3, 9, 24, 72, 240]   # 1★–5★
level_step   = 40
range        = 2.5
shiny_factor = 3                     # násobek zářivé ceny
monster_factor = 2                   # násobek pro ryby s Monster Baitem
```

Výpočet:

```text
raw   = global × base[rating] × (1 + level / level_step)
low   = round_half_up(raw)
high  = round_half_up(range × raw)
low  *= 1 / factor
high *= 1 / factor
pokud baits obsahují „monster“:
    low  = round_half_up(monster_factor × low)
    high = round_half_up(monster_factor × high)
shiny = round_half_up(shiny_factor × low/high)
```

Metadata vzácnosti a nejnižšího levelu jsou v `fish_meta.json`; faktory
vzácných ryb v `fish_factors.json` a návnady v `fish_baits.json`. Výchozí
hodnoty reprodukují odhady Trackeru u všech ryb kromě tří s Monster Baitem,
kde Tracker změnu z 1. 12. 2026 nezahrnuje. Uživatel může konfiguraci změnit;
ukládá se do databáze i do zálohy a kdykoli ji může obnovit.

Při zobrazení se **Výchozí odhad** počítá vždy z výchozí konfigurace, zatímco
**Vlastní odhad** používá uloženou uživatelskou konfiguraci. Uložené odhady
Trackeru zůstávají surové; Monster Bait se aplikuje až při výpočtu zobrazeného
výchozího odhadu. Změna `monster_factor` se tak projeví bez přepisu databáze.

## Výjimky odhadu

**Vlastní odhad → Spravovat výjimky…** umožňuje pro jednu rybu změnit jen
vybrané složky výpočtu: hvězdičky a základ, vzácnost v kategorii, nejnižší
level, návnady, horní násobek a násobek zářivé ceny. U každé položky lze zvolit
**Výchozí (aktuální hodnota)**, která se mění spolu s Vlastním odhadem, nebo
pevnou hodnotu. Pevná hodnota se uloží i tehdy, když se právě rovná výchozí.

Vestavěná výjimka `#184 Flying Fish` vynechává příplatek za level lokace
(`level: 0`) podle pravidla z 3. 12. 2026. Platí pro Výchozí i Vlastní odhad.
Uživatelská výjimka ji může přepsat nebo vypnout nastavením skutečného levelu.
U systémové výjimky s uživatelskou úpravou se tlačítko `Obnovit` vrací
k vestavěnému pravidlu; samotné pravidlo zůstává zachované. Výjimky mění pouze
výpočet, nikoli katalog ani historii. Ukládají se do `estimate_exceptions`
a jsou součástí JSON zálohy.

Editor výjimky vybírá rybu přímo v horním poli; nabídka se otevírá přes
formulář. Každá číselná položka zobrazuje zděděnou hodnotu a tlačítko
s kruhovou šipkou ji vrátí na výchozí. Ruční přepsání se automaticky uloží
jako pevná hodnota `Vlastní`. Když je základ ceny vlastní, všechny hvězdičky
zmodrají; kliknutím na hvězdičku se základ znovu naváže na zvolenou vzácnost.

Odhady Trackeru se ukládají už s aplikovaným faktorem, protože je Tracker sám
započítává. Jednorázový přepočet historie se týká pouze uložených pozorování
a starých odhadů z doby před 1. 12. 2026.

## Údržbové skripty

```powershell
py -3 -m scripts.capture_seed   # obnoví seed.json z wiki + Trackeru
py -3 -m scripts.capture_meta   # obnoví fish_meta.json, fish_factors.json a fish_baits.json z wiki
```

Skripty mění pouze přibalené soubory v repozitáři, ne uživatelskou databázi.
Před commitem je zkontroluj a spusť testy.
