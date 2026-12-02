# Přispívání

Díky, že chceš pomoct. Projekt je malý a offline-first, takže si nejvíc ceníme
změn, které jdou snadno ověřit a nezhoršují chování při výpadku sítě.

## Než začneš

- Pro větší změnu (nový zdroj, změna schématu, nová obrazovka) nejdřív otevři
  issue nebo napiš, co plánuješ. Ušetří to práci na špatném řešení.
- Menší opravy a dokumentaci můžeš poslat rovnou jako pull request.
- Repozitář: <https://github.com/LordMage21/fishao-market-tracker>
- Licence: MIT.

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

U prvního příspěvku se neboj zeptat; cílem je, aby změna byla malá,
pochopitelná a otestovaná.

## Styl kódu

- Drž se existujícího stylu: krátké funkce, datové třídy, explicitní názvy.
- Používej standardní knihovnu; novou závislost přidej jen po domluvě.
- Čas ukládej v UTC, dny jako `YYYY-MM-DD`.
- Uživatelské texty patří do `ui/strings.py` nebo `text.py`, oba jazyky.
- Chybové stavy nesmí zničit uložená data. Nová operace má být transakční.
- Pro síťové chyby používej `SourceError` nebo její podtřídu.
- Nemíchej GUI a datovou logiku: QML mluví jen s `Market`, ne se SQLite.

## Testy

- Každá změna chování má mít test.
- Preferuj `unittest` a stávající pomocné funkce v `tests/`.
- Testy nesmí sahat na skutečný internet. Mockuj `fishao_market.sources._get`
  nebo konkrétní `fetch_*` funkci.
- U parsování používej malé fixture řetězce, ne stažené gigabajty.
- U UI změn používej `QT_QPA_PLATFORM=offscreen` a `objectName`.
- Pokud měníš počet požadavků, přidej test, který počet ověří.
- Nikdy netestuj dotaz na jednotlivou rybu; aplikace takový požadavek nesmí
  dělat.

Spuštění:

```powershell
py -3 -m unittest discover -s tests
```

## Změny ve zdrojích a parserech

- Dodržuj požadavkový rozpočet: wiki trh 1 požadavek, katalog 4 assety,
  Tracker odhady 2, historie 1 na otevřený měsíc.
- Nedotazuj jednotlivé ryby.
- Nezaváděj automatické opakování při chybě; uživatel má možnost akci spustit
  znovu, ale aplikace nesmí sama bušit do cizího serveru.
- Při `429` se další archivní požadavky v dané aktualizaci přeskočí.
- Respektuj `MAX_RESPONSE` a timeouty.
- Nestahuj ani nespouštěj cizí JavaScript; pouze parsuj data.
- Při změně formátu zdroje zachovej chování „chyba = beze změny dat“.
- Pokud je potřeba nové HTTP hlavičky, vysvětli to v komentáři a testu.

## Změny datového modelu a záloh

- Schéma je v `store.py`; změny musí projít `validate_backup`.
- Pokud měníš formát zálohy nekompatibilně, zvyš `FORMAT` a zachovej načtení
  starších formátů, pokud to jde.
- Nové sloupce tabulky přidej do `Fish`, `summaries`, rolí `Catalog` a QML.
- U nových ryb z wiki synchronizace vždy nastav `catalog_added` a metadata.
  Metadata, faktory a návnady se ukládají jako override mapy v `settings`; při
  aktualizaci stávajících ryb měň jen předaná ID, ať zůstanou lokální hodnoty
  ostatních ryb.
- Staré wiki snímky musí zůstat validní; nepožaduj ceny pro ryby, které v daný
  den ještě v katalogu nebyly.
- Ověř export, restore a neúplnou zálohu testem.

## UI a QML

- Vycházej z `Theme.qml`; nové barvy přidávej opatrně.
- Nepřidávej zoom grafu; historie se posouvá vodorovně s pevným krokem dne.
- U nových ovládacích prvků nastav `objectName`, `Accessible.name` a oba
  překlady.
- Barva nesmí být jediný nositel informace (použij šipku, znaménko, text).
- Ověř vzhled při minimální šířce 900 px a výchozí 1180 px.
- Po změně QML zkontroluj, že testy nehlásí žádná `engine.warnings`.

## Commity a pull requesty

- Commit měj krátký rozkazovací předmět, například
  `Add today's price column`.
- V popisu uveď, co se změnilo a jak jsi to ověřil.
- Necommituj `build/`, `dist/`, `.venv/`, databáze, logy ani osobní zálohy.
- Pull request by měl obsahovat testy a dokumentaci, pokud mění chování.
- U změn zdrojů přilož malý anonymizovaný vzorek odpovědi nebo popis formátu.

## Kontrolní seznam před odesláním

- [ ] Testy prošly na Windows i Linuxu (nebo alespoň na jednom a je to v PR).
- [ ] `main.py --check` prošel.
- [ ] Změna je pokrytá testem.
- [ ] Oba jazyky jsou aktualizované.
- [ ] Dokumentace odpovídá chování.
- [ ] Nejsou přidané build artefakty ani tajné údaje.

## Hlášení chyb

Uveď:

- operační systém a verzi aplikace (nebo commit),
- co jsi dělal a co se stalo,
- zda šlo o síťovou chybu, nebo o data,
- případný `FISHAO_LOG` bez osobních údajů.

Bezpečnostní problém neposílej jako veřejné issue; nejdřív kontaktuj
správce projektu.
