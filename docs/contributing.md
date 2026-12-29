# Přispívání

Díky, že chceš pomoct. Projekt je malý a offline-first, takže si nejvíc ceníme
změn, které jdou snadno ověřit a nezhoršují chování při výpadku sítě.

## Než začneš

- Pro větší změnu (nový zdroj, změna schématu, nová obrazovka) nejdřív otevři
  issue nebo napiš, co plánuješ.
- Menší opravy a dokumentaci můžeš poslat rovnou jako pull request.
- Repozitář: <https://github.com/LordMage21/fishao-market-tracker>
- Licence: MIT pro původní kód a assety projektu; herní obsah FISHAO (artwork, názvy, data) patří GamoVation B.V. a pod MIT nepatří — viz [NOTICE](../NOTICE). Do repozitáře necommituj herní artwork, miniatury ani FMD3 deskriptory; patří jen do lokálního ignorovaného `local_data/`.
- Trvalá rozhodnutí a směr jsou v [rozhodnutích](decisions.md); pokud měníš
  některé z nich, uprav i dokument rozhodnutí.

## Vývojový postup

1. Vytvoř branch z `main`.
2. Nainstaluj závislosti a spusť testy podle [vývoje](development.md).
3. Udělej změnu v malých krocích.
4. Přidej nebo uprav testy.
5. Spusť testy na Windows i Linuxu, pokud je máš.
6. Aktualizuj dokumentaci a případně README.
7. Pošli pull request s popisem chování a způsobu ověření.

## Vhodné první příspěvky

- Oprava překlepů nebo nejasností v dokumentaci.
- Test pro okrajový případ v `store.py` nebo `sources.py`.
- Doplnění českého/anglického textu a přístupnosti v QML.
- Menší vizuální úprava tabulky či detailu.
- Návrh na lepší chybovou zprávu, když zdroj změní formát.

## Styl kódu

- Drž se existujícího stylu: krátké funkce, datové třídy, explicitní názvy.
- Každá funkce, metoda, modulová proměnná a datový kontrakt má úplné typové
  anotace. Používej `TypedDict`, `Protocol` a konkrétní kolekce z
  [types.py](../fishao_market/types.py); explicitní `Any` je zakázané.
- QML vlastnosti typuj konkrétně (`property int`, `property list<string>`, …).
  `property var` patří jen na Qt hranici a musí mít komentář `// Qt boundary:`.
- Používej standardní knihovnu; novou závislost přidej jen po domluvě.
- Čas ukládej v UTC, dny jako `YYYY-MM-DD`.
- Uživatelské texty patří do [text.py](../fishao_market/text.py) nebo
  [ui/strings.py](../fishao_market/ui/strings.py), oba jazyky.
- Chybové stavy nesmí zničit uložená data. Nová operace má být transakční.
- Nemíchej GUI a datovou logiku: QML mluví jen s `Market`, ne se SQLite.

## Testy

- Každá změna chování má mít test.
- Testy nesmí sahat na skutečný internet; mockuj `fishao_market.sources._get`
  nebo konkrétní `fetch_*` funkci.
- U parsování používej malé fixture řetězce, ne stažené gigabajty.
- U UI změn používej `QT_QPA_PLATFORM=offscreen` a `objectName`.
- Pokud měníš počet požadavků, přidej test, který počet ověří.

Podrobnosti a příkazy jsou ve [vývoji](development.md).

## Důležité zásady

- **Zdroje:** dodrž rozpočet požadavků, nedotazuj jednotlivé ryby, nezaváděj
  automatické opakování a při `429` přeskoč další archivní požadavky. Podrobnosti
  v [rozhodnutích](decisions.md) a [datech a zdrojích](data-and-sources.md).
- **Data a zálohy:** změny schématu musí projít `validate_backup`; při
  nekompatibilní změně po prvním release zvyš `FORMAT` a zachovej načtení
  starších záloh, pokud to jde (před prvním release platí jen aktuální formát,
  viz rozhodnutí č. 25). Ověř export, restore a neúplnou zálohu testem.
- **Katalog:** nové ryby dostanou `catalog_added`; staré wiki snímky musí zůstat
  validní. Metadata, faktory a návnady se ukládají jako override mapy.
- **UI:** vycházej z [Theme.qml](../fishao_market/ui/qml/Theme.qml), nastav
  `objectName`, `Accessible.name` a oba překlady. Barva nesmí být jediný nositel
  informace. Ověř šířku 900 px a 1180 px.
- **Screenshoty:** UI změnu doplň snímkem do popisu PR – vygeneruj ho
  [scripts/capture_screenshots.py](../scripts/capture_screenshots.py), nahraj do
  secret Gistu a vlož raw odkaz; PNG necommituj. Postup je ve
  [vývoji](development.md#screenshoty-do-pr).
- **Graf:** nepřidávej zoom; historie se posouvá vodorovně s pevným krokem dne.

## Dokumentace

- Trvalé rozhodnutí patří do [decisions.md](decisions.md).
- Kontrakty architektury, dat a UI patří do příslušných dokumentů.
- Příkazy a release postup patří do [development.md](development.md).
- Uživatelsky viditelné chování patří do [README](../README.md).
- Odkazy do kódu míří na soubory a symboly, ne na čísla řádků.

## Commity a pull requesty

- Commit měj krátký rozkazovací předmět, například `Add today's price column`.
- V popisu uveď, co se změnilo a jak jsi to ověřil.
- Necommituj `build/`, `dist/`, `.venv/`, databáze, logy ani osobní zálohy.
- Pull request by měl obsahovat testy a dokumentaci, pokud mění chování.
- U změn zdrojů přilož malý anonymizovaný vzorek odpovědi nebo popis formátu.

## Kontrolní seznam před odesláním

- [ ] Testy prošly na Windows i Linuxu (nebo alespoň na jednom a je to v PR).
- [ ] `main.py --check` prošel.
- [ ] `mypy` prošel a `tests.test_typing` je zelený.
- [ ] Změna je pokrytá testem.
- [ ] UI změna má screenshot v popisu PR (Gist, ne commitnuté PNG).
- [ ] Oba jazyky jsou aktualizované.
- [ ] Dokumentace odpovídá chování.
- [ ] Nejsou přidané build artefakty ani tajné údaje.

## Hlášení chyb

Uveď operační systém a verzi aplikace, co jsi dělal, co se stalo, zda šlo o
síťovou chybu nebo data, a případný `FISHAO_LOG` bez osobních údajů.

Bezpečnostní problém neposílej jako veřejné issue; nejdřív kontaktuj správce
projektu.
