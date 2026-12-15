# Datové zálohy projektu

Tyto soubory nejsou součástí běžného provozu aplikace. Leží v repozitáři proto,
aby cenná data přežila výpadek Trackeru, ztrátu počítače i zrušení vzdálených
zdrojů. Aplikace je sama nenačítá; obnovení je vždy ruční. Kontrakt datového
modelu a záloh je v [docs/data-and-sources.md](../docs/data-and-sources.md),
důvody rozhodnutí v [docs/decisions.md](../docs/decisions.md).

| Soubor | Význam |
|---|---|
| `fishao-market-2026-12-02.json` | Úplná záloha databáze k **2. 12. 2026** včetně přepočítaných cen, odhadů, katalogu a nastavení. Lze ji načíst přes **Data a zálohy → Obnovit ze zálohy…**. |
| `tracker-2026-11-26-original.json` | Původní ceny Trackeru z **10.–26. 11. 2026** před přepočtem na model vzácnosti v kategorii. Zachovává všech 6 881 řádků CSV, včetně 61 kombinací ryby a dne, kde Tracker uváděl více různých cen. |

## Obnova úplné zálohy

1. Otevři **Data a zálohy → Obnovit ze zálohy…**.
2. Vyber `fishao-market-2026-12-02.json`.
3. Potvrď nahrazení současných dat.

Před obnovou se doporučuje exportovat aktuální stav, aby se předešlo ztrátě
novějších cen.

## Původní archiv

`tracker-2026-11-26-original.json` je zdrojový archiv, ne záloha pro běžné
obnovení. Obsahuje i rozporné řádky, které by aplikace při importu přes CSV
záměrně přeskočila. Slouží k dohledání původních hodnot a k případnému
přepočtu historie.

Formát:

```json
{
  "format": 1,
  "source": "fishao_market/tracker-2026-11-26.csv",
  "captured": "2026-11-26",
  "columns": ["date", "fish_id", "price"],
  "rows": [["2026-11-10", 14, 18]]
}
```

Řádky jsou v původním pořadí CSV a nejsou nijak seskupené ani přepočítané.
