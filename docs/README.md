# Dokumentace FISHAO Market

Tato složka obsahuje dokumentaci pro vývojáře, maintainery a přispěvatele.
Uživatelská příručka je v [hlavním README](../README.md); tady jde spíš o to,
jak aplikace funguje uvnitř a jak bezpečně měnit její části.

## Kde začít

| Chci… | Dokument |
|---|---|
| Pochopit, jak jsou části aplikace propojené | [Architektura](architecture.md) |
| Pracovat s databází, zálohami, zdroji nebo odhady | [Data a zdroje](data-and-sources.md) |
| Měnit tabulku, detail, graf nebo QML | [Uživatelské rozhraní](ui.md) |
| Spustit projekt, testy a build | [Vývoj](development.md) |
| Poslat změnu do repozitáře | [Přispívání](contributing.md) |

## Rychlý přehled

- Desktopová aplikace v **Pythonu 3.11+**, **PySide6** a **Qt Quick/QML**.
- Funguje offline; data se ukládají do lokální SQLite a přenášejí se přes JSON
  zálohy.
- Veřejné zdroje se čtou pouze po ruční akci uživatele, nikdy na pozadí.
- Aplikace nikdy nedotazuje jednotlivé ryby. Wiki trh se stahuje jedním
  požadavkem, katalog synchronizace několika málo assety.
- Uživatelské rozhraní je dvojjazyčné (čeština a angličtina).

## Nejčastější příkazy

```powershell
# Windows – ze zdrojů
.\run.cmd
py -3 -m unittest discover -s tests
py -3 main.py --check
.\build.cmd
```

```sh
# Linux – ze zdrojů
sh run.sh
python3 -m unittest discover -s tests
sh run.sh --check
sh build.sh
```

Podrobnosti k prostředí, testům a balíčkům jsou ve [vývoji](development.md).

## Struktura repozitáře

```text
main.py                     vstupní bod aplikace
fishao_market/
  store.py                  SQLite, zálohy, výpočty pro tabulku
  sources.py                HTTP klienti a parsery veřejných zdrojů
  estimate.py               vzorec vlastního odhadu a metadata
  timeline.py               vzorkování dat pro graf
  seed.json                 přibalený offline katalog a snímek trhu
  fish_meta.json            přibalená vzácnost a levely lokací
  fish_factors.json         přibalená vzácnost v rámci hvězdiček
  fish_baits.json           přibalené návnady jednotlivých ryb
  ui/
    app.py                  start aplikace, cesty, --check, logování
    controller.py           stav UI, fronty úloh, cooldowny
    jobs.py                 jednotlivé úlohy (wiki, Tracker, synchronizace…)
    catalog.py              model tabulky
    history.py              geometrie a data grafu
    qml/                    komponenty Qt Quick
    strings.py, text.py     překlady a formátování
scripts/                    pomocné údržbové skripty
tests/                      unit a headless UI testy
data/                       dlouhodobé JSON zálohy a původní archiv Trackeru
```

## Poznámka k dokumentaci

Dokumentace popisuje aktuální stav. Pokud měníš chování aplikace, uprav prosím
i příslušný dokument a testy. Uživatelsky viditelné změny patří také do
[README](../README.md).
