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

`shiny` je `0` pro běžnou a `1` pro zářivou variantu. `source` je `wiki`,
`manual` nebo `tracker`. Cena musí být kladná a nejvýše `1_000_000_000`.

### Význam settingů

| Klíč | Hodnota |
|---|---|
| `language` | `cs` nebo `en`. |
| `estimates_at` | UTC čas posledního úspěšného načtení odhadů Trackeru. |
| `custom_estimate` | JSON konfigurace vlastního odhadu. |
| `catalog_added` | JSON mapa `{fish_id: "YYYY-MM-DD"}` pro ryby přidané synchronizací. |
| `fish_meta_extra` | JSON mapa `{fish_id: [vzácnost, level]}` pro nové ryby. |
| `tracker-month:YYYY-MM` | `1` znamená, že měsíc je uzavřený a znovu se nestahuje. |
| `tracker-bundle:…` | `1` znamená, že přibalený CSV archiv už byl importován. |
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
dostanou zdroj `derived`; do databáze se neukládají. Odhad Trackeru se pro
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
- data přidaných ryb a jejich metadata,
- úplnost každého wiki snímku: dvě ceny pro každou rybu, která v daný den
  už byla v katalogu,
- odhady pouze pro existující ryby.

Obnova nejdřív všechno ověří a potom v jedné transakci nahradí tabulky i
nastavení. Maximální velikost zálohy je 128 MB.

## Katalogová synchronizace

Synchronizace je ruční akce z **Data a zálohy → Synchronizace…**:

1. Stáhne aktuální katalogové assety (4 požadavky).
2. Porovná ID s lokálním katalogem.
3. Přidá nové ryby, jejich české/anglické názvy, vzácnost a nejnižší level.
4. Zapíše `catalog_added` a `fish_meta_extra`.
5. Pokud dnes už existuje wiki snímek, zkusí doplnit i dnešní ceny; tím vznikne
   jeden požadavek navíc.
6. Když se dnešní ceny nepodaří stáhnout, nové ryby se přidají až od dalšího
   tržního dne, aby zůstal dnešní snímek úplný.

Nové ryby nemusí mít odhad Trackeru. Tracker při aktualizaci dostane seznam
„volitelných“ ID, takže chybějící nové ryby neblokují aktualizaci ostatních.
Jejich cena se počítá z vlastního odhadu.

## Veřejné zdroje a požadavky

| Akce | Požadavky | Poznámka |
|---|---:|---|
| Wiki – ceny | **1** | Celý trh v jednom HTML dokumentu. |
| Wiki – katalog | **4** | Stránka, core asset, data ryb, české překlady. Jen ručně. |
| Wiki – doplnění dnešních cen při sync | **+1** | Jen když dnes už snímek existuje. |
| Tracker – odhady | **2** | Stránka + jeden JS soubor. |
| Tracker – historie | **1 na neuzavřený měsíc** | Uzavřené měsíce se přeskakují. |

Zásady:

- Nikdy se nedotahují jednotlivé ryby.
- Žádné automatické opakování při chybě.
- Při `429` se další archivní požadavky v dané aktualizaci přeskočí.
- Odpověď je omezená na 4 MB.
- Wiki používá browser-like hlavičky, protože Cloudflare odmítá aplikací
  specifické User-Agent hodnoty. Nejde o obcházení přihlášení ani placeného
  obsahu, jen o čtení veřejných stránek.
- Stažený JavaScript se nikdy nespouští; pouze se z něj parsují data.

### Wiki trh

`fetch_market()` načte `https://www.fishao.net/wiki/market` a ověří:

- stav trhu (zavřeno/otevřeno),
- stáří odpovědi a datum serveru,
- úplnost vůči lokálnímu katalogu.

Výsledkem je `MarketSnapshot` s cenou pro běžnou i zářivou variantu.

### Wiki katalog

`fetch_catalog_details()` hledá data v assetech SvelteKit aplikace. Pořadí:

1. stránka `wiki/fish`,
2. core node soubor,
3. chunk s daty ryb,
4. české překlady.

Data ryb obsahují názvy, vzácnost, lokace a levely. Level 100 (Lucky Raft) se
pro odhad bere jako level 0. Pokud se změní minifikace, existuje záložní
prohledání chunků, ale primární cesta se snaží stáhnout jen potřebné assety.

### Tracker

- Odhady: `window.FISHAO_ESTIMATED_PRICES` v JS assetu.
- Historie: veřejný Firestore endpoint `fishao_market_daily`, jeden dotaz na
  měsíc. Data začínají resetem **10. 11. 2026**.
- Přibalený archiv `tracker-2026-11-26.csv` slouží jako offline záloha.

## Vlastní odhad

Výchozí konfigurace:

```text
global       = 0.9
base         = [3, 9, 24, 72, 240]   # 1★–5★
level_step   = 40
range        = 2.5
shiny_factor = 3                     # násobek zářivé ceny
```

Výpočet:

```text
raw   = global × base[rating] × (1 + level / level_step)
low   = round_half_up(raw)
high  = round_half_up(range × raw)
shiny = round_half_up(shiny_factor × low/high)
```

Metadata vzácnosti a nejnižšího levelu jsou v `fish_meta.json`. Výchozí
hodnoty přesně reprodukují všech 615 odhadů Trackeru. Uživatel může konfiguraci
změnit; ukládá se do databáze i do zálohy a kdykoli ji může obnovit.

## Údržbové skripty

```powershell
py -3 -m scripts.capture_seed   # obnoví seed.json z wiki + Trackeru
py -3 -m scripts.capture_meta   # obnoví fish_meta.json z wiki
```

Skripty mění pouze přibalené soubory v repozitáři, ne uživatelskou databázi.
Před commitem je zkontroluj a spusť testy.
