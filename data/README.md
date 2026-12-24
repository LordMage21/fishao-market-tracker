# Datové zálohy projektu

Soubor v tomto adresáři není součástí běžného provozu aplikace. Leží v
repozitáři proto, aby cenná data přežila výpadek zdrojů i ztrátu počítače.
Aplikace je sama nenačítá; obnovení je vždy ruční. Kontrakt datového modelu a
záloh je v [docs/data-and-sources.md](../docs/data-and-sources.md), důvody
rozhodnutí v [docs/decisions.md](../docs/decisions.md).

| Soubor | Význam |
|---|---|
| `fishao-market-2026-12-24.json` | Úplná ověřená záloha ve formátu 2 k **24. 12. 2026** včetně katalogu, odhadů, ceníkové historie a nastavení. Lze ji načíst přes **Data a zálohy → Obnovit ze zálohy…**. |

## Obnova úplné zálohy

1. Otevři **Data a zálohy → Obnovit ze zálohy…**.
2. Vyber `fishao-market-2026-12-24.json`.
3. Potvrď nahrazení současných dat.

Před obnovou se doporučuje exportovat aktuální stav, aby se předešlo ztrátě
novějších cen.

Server nepoužívá tento soubor jako seed; seeduje se catalog-only souborem
`fishao_market/seed.json` a historii si doplňuje vlastním plánovačem.
