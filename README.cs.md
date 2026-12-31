# FISHAO Market

[English](README.md) | **Čeština**

Offline-first přehled výkupních cen pro fanouškovský remake FISHAO. Aplikace se
okamžitě spouští nad lokální databází bez účtu a bez nutnosti internetu; když je
připojená, na pozadí při startu automaticky ověří centrální sync server a stáhne
nejnovější denní ceny i případné změny katalogu (bez internetu tiše funguje
offline s lokální historií). Katalog i detail zobrazují u každé ryby miniatury
z volitelného externího asset packu, nebo neutrální placeholder, pokud pack není
nastavený. Rozhraní je postavené na **PySide6 + Qt Quick (QML)**.

## Dokumentace

Dokumentace pro vývojáře, maintainery a další agenty je ve složce [`docs/`](docs/README.md):
trvalá rozhodnutí a směr projektu, mapa kódu, architektura, datový model a
zdroje, UI, vývoj a pravidla pro přispívání. Pro orientaci v souborech a
funkcích začni v [mapě kódu](docs/code-map.md), důvody rozhodnutí najdeš v
[dokumentu rozhodnutí](docs/decisions.md).

## Spuštění

Hotové balíčky (**Windows instalátor** `.exe` a **Linux AppImage**) pro nejnovější
verzi najdeš na [GitHub Releases](../../releases) a na
<https://fishao.kvalitak.me/>. Aktuální verze je `2.0.0`.

**Windows**

- **Bez Pythonu:** spusť `dist\windows\FishaoMarket\FishaoMarket.exe`.
  Přenosná je celá složka `FishaoMarket`, ne jediný soubor. Pokud běží stará
  verze, nejprve ji zavři.
- **Ze zdrojů:** s Pythonem 3.11+ a Rustem (`cargo`) nejdřív sestav nativní HUD
  binárku příkazem `cargo build --release --manifest-path hud_rs\Cargo.toml`,
  potom spusť `run.cmd`, nebo po instalaci závislostí
  `py -3 -m pip install -r requirements.txt` přímo `py -3 main.py`.

**Linux**

- **Binárka:** spusť `./dist/linux/FishaoMarket/FishaoMarket`. Pokud při
  kopírování zmizelo právo ke spuštění, nastav ho příkazem
  `chmod +x dist/linux/FishaoMarket/FishaoMarket`.
- **Ze zdrojů:** s Pythonem 3.11+ a Rustem (`cargo`) nejdřív sestav nativní HUD
  binárku příkazem `cargo build --release --manifest-path hud_rs/Cargo.toml`,
  potom spusť `sh run.sh`, nebo po instalaci závislostí
  `python3 -m pip install -r requirements.txt` přímo `python3 main.py`.

Data jsou v `$XDG_DATA_HOME/FishaoMarket` (výchozí je
`~/.local/share/FishaoMarket`), na Windows v `%LOCALAPPDATA%\FishaoMarket`.
Přenos historie mezi Windows a Linuxem funguje přes JSON zálohu.

## Jak aplikaci používat

- Vyhledávej podle českého či anglického názvu (i bez diakritiky) nebo ID ryby.
  Jazyk rozhraní i tabulky přepínáš vpravo nahoře. Běžné a zářivé ryby mají
  samostatnou historii. Zářivá cena se odvozuje z běžné ceny trojnásobkem;
  přesná zářivá cena z wiki má přednost. Výchozí i vlastní odhad se pro zářivou
  variantu násobí třemi, vlastní odhad volitelným násobkem (výchozí `3`).
- Vedle názvu ryby je sloupec **Vzácnost** s pěti hvězdami a lze podle něj
  řadit. Stejné hvězdy se zobrazují i v detailu nad grafem. Vedle nich je
  políčko **V kategorii**, které u vzácnějších ryb ukáže např. `100× vzácnější`;
  u běžné ryby jen `Běžná v kategorii`. Vedle je políčko **Návnady** s návnadami
  dané ryby, např. `Ryby, Hmyz`, a políčko **Délka** s rozsahem a průměrem,
  např. `24–58 cm (Ø 40)`; data jsou přibalená a fungují offline.
- **Jedno kliknutí na rybu** otevře její detail s grafem jako stránku v hlavním
  okně. Křížek **×** nebo **Esc** vrátí seznam na stejnou pozici a ryba zůstane
  označená. Při změně řazení se seznam vrátí na začátek, takže neskáče za
  označenou rybou.
  Graf zobrazuje celou uloženou historii; delší historii posouváš vodorovně,
  bez přibližování.
  Nad grafem jsou čtyři karty: **Dnešní cena**, **Proti typické**, **Typická
  cena** a **Počet záznamů**.
  Najetím na bod zobrazíš datum ve formátu `DD-MM-YYYY`, cenu, zdroj a vodorovnou
  čáru s hodnotou; chybějící dny zůstávají mezerami. Modrý **Vlastní odhad**
  je v grafu vždy; fialový **Výchozí odhad** se zobrazí jen po zapnutí
  v **Výpočtu cen**. Hover na okraj pásu ukáže horní nebo spodní hranici odhadu.

- **Pozorované rozpětí** je minimum až maximum od dvou zaznamenaných tržních
  dnů. **Typická cena** je medián ze záznamů od data **Počítat od** (výchozí
  den je poslední změna cenového modelu, v kalendáři označený a nastavitelný
  tlačítkem **Výchozí den**; vymazáním jde přepnout na celou historii). Nejde
  o předpověď dnešní ceny ani o garantované hranice hry.
  V grafu se min., max. a medián zobrazují jako vodorovné čáry, zvolené datum
  jako svislá čára a odhad jako samostatný pás. Čára historie zůstává celá;
  statistiky se počítají jen od zvoleného dne a odhad se do nich nezapočítává.
  **Počet záznamů** zůstává celkový.
- **Dnešní cena** je cena aktuálního tržního dne pro zvolenou variantu; v neděli
  se drží sobota, protože trh je zavřený. Zeleně se šipkou nahoru se zobrazí,
  když je vyšší než poslední předchozí záznam, červeně se šipkou dolů, když je
  nižší. **Změna vs typická** počítá `(dnešní − typická) / typická × 100`
  a stejně se barví: zeleně při navýšení, červeně při snížení. Bez dnešní ceny
  nebo typické ceny je ve sloupci `—`. Nové sloupce jde řadit stejně jako
  ostatní a nevyžadují žádný další požadavek na síť.
- **Dnešní ziskovost** ukazuje, kde v pásmu možných cen dnešní nabídka leží:
  `0 %` je spodní hranice pásma, `100 %` horní. Spodní hranice je nižší hodnota
  ze spodní hranice vlastního odhadu a nejmenší pozorované ceny; horní hranice
  je vyšší z horního odhadu a pozorovaného maxima. Například při pozorovaném
  rozpětí 100–150 FB dostane nabídka 100 FB **0 %** a 150 FB **100 %**. Nižší
  odhad už dosažené maximum nesnižuje. Bez odhadu se používá pozorované rozpětí;
  bez srovnatelné historie jen odhad (značka `~`).
  Zářivé ryby používají odvozenou cenu z běžné historie, pokud pro ně nemáme
  přesný záznam. Samotný první dnešní záznam nestačí jako reference. Chybějící
  cena nebo cíl se zobrazí jako `—`. Hodnoty od 90 % se zvýrazní zeleně.
  Kliknutím na záhlaví se nabídky seřadí, najetím na hodnotu se zobrazí výpočet.
  **100 % znamená dosažení cíle**, nikoli jistotu, že příště nebude lepší nabídka.
- **Výchozí odhad** je fialový sloupec a pás v grafu. Počítá se stejným
  vzorcem jako **Vlastní odhad**, ale vždy s výchozími konstantami aplikace.
  Ve výchozím stavu je skrytý; zapneš ho zaškrtávacím políčkem
  **Zobrazit výchozí odhad** ve **Výpočtu cen**. Skrytí nemění výpočty.
  **Vlastní odhad** je samostatný sloupec vedle něj:

  ```text
  raw  = 0,9 × základ[vzácnost] × (1 + nejnižší_level_lokace / 40)
  low  = round_half_up(0,8 × raw)
  high = round_half_up(1,3 × raw)
  nízká = round_half_up(low / factor)
  vysoká = round_half_up(high / factor)
  pokud má ryba nějaké návnady:
      bait = min(násobek[n] pro každou n v návnadách ryby, chybějící = 1)
      nízká  = round_half_up(bait × nízká)
      vysoká = round_half_up(bait × vysoká)
  shiny = round_half_up(shiny_factor × nízká/vysoká)
  ```

  Základy jsou `5, 15, 40, 120, 400` pro 1★–5★. Cena ryby se vždy losuje
  v rozmezí `0,8`–`1,3` násobku základu (aktuální herní rozsah od 14. 12. 2026). Vzácnost
  a nejnižší level lokace jsou přibalené z wiki, takže výpočet funguje offline.
  Ryba s lokacemi použije nejlevnější z nich (`location_factors`, jinak
  `1 + level lokace / 40`). `factor` je
  vzácnost v rámci hvězdičkové kategorie z wiki: `1` pro běžnou rybu, `0,01`
  pro stokrát vzácnější. Pro 47 takových ryb se obě hranice vynásobí
  `1 / factor`. Pro tři ryby s **návnadou Monstrum** (`#1000`–`#1002`) se od
  1. 12. 2026 navíc obě hranice násobí výchozím násobkem `2`, protože je
  Tracker sám nezahrnuje. Pro ostatní ryby výchozí vzorec reprodukuje odhady
  Trackeru. Tlačítko **Výpočet cen** otevře menu se dvěma volbami:
  **Vlastní odhad** mění globální koeficient (výchozí `0,9`), základy, krok
  levelu, násobek spodní a horní hranice (výchozí `0,8` a `1,3`) a násobek
  zářivé ceny (výchozí `3`);
  **Násobky návnad** mění násobek každé návnady (výchozí `1`, u Monstra `2`).
  **Násobky lokací** mění násobek každé lokace. Hodnoty pod `1` cenu snižují; u ryby s více návnadami
  nebo lokacemi se použije nejnižší násobek, včetně neupravených hodnot `1`. Každý poddialog má vlastní
  **Obnovit výchozí**, **Zrušit** a **Uložit**; menu samo má jen **Zavřít**.
  Nastavení se ukládá i do JSON zálohy. Výsledný sloupec se dál jmenuje
  **Vlastní odhad**. Výchozí hodnoty lze bez přeinstalace aktualizovat ze
  serveru (Nastavení → **Automaticky synchronizovat výchozí hodnoty výpočtu ze
  serveru při spuštění**); uložený vlastní výpočet má vždy přednost a **Obnovit
  výchozí** vrátí aktuální serverový default.
- **Spravovat výjimky…** na hlavní stránce vedle **Výpočet cen** umožní pro
  jednu rybu změnit jen vybrané složky výpočtu: hvězdičky a základ, vzácnost
  v kategorii, návnady, lokace, vlastní násobek lokace, spodní a horní násobek
  a násobek zářivé ceny.
  Velikost ryby má samostatný řádek se třemi poli (nejmenší, průměrná a největší
  délka); průměr se nedopočítává z mezí.
  U každé položky lze ponechat zděděnou hodnotu, nebo zadat pevnou hodnotu.
  Hodnota, která se rovná zděděné, se nepovažuje za změnu a neukládá se.
  Návnady se nevyplňují ručně: políčko zobrazuje jejich názvy a kliknutím
  otevře zaškrtávací seznam všech známých typů; **Obnovit** v dialogu vrátí
  výchozí návnady ryby a výběr se propíše do výjimky až po potvrzení a uloží
  se spolu s ní.
  Systémová pravidla jsou v `fishao_market/fish_exceptions.json` (offline
  základ; server je může aktualizovat stejnou synchronizací výchozích hodnot)
  a používají stejný JSON formát jako export uživatelských výjimek. Uživatelské
  výjimky mají vždy přednost před systémovou vrstvou. Vestavěná výjimka
  `#184 Flying Fish` dává rybě vlastní násobek lokace `2,0×` podle pravidla
  z 19. 12. 2026 (dříve `1,0×`); přebije násobek lokace Seagull Harbor (`2,5×`),
  platí pro Výchozí i Vlastní odhad a uživatelská výjimka ji může přepsat.
  Vlastní násobek lokace `1` znamená „žádný vlastní násobek“ a použijí se
  lokace ryby; jiná hodnota je přebije. Editor zobrazuje celkový stav
  **Systémová**, **Vlastní**, nebo **Systémová · Vlastní**. Reset u jednotlivé
  veličiny vrátí její skutečnou výchozí hodnotu (`1`) a potom se vypne; žádné
  přepínání mezi `2,0` a `1`. Celkové tlačítko **Obnovit** odstraní
  uživatelskou úpravu a vrátí systémovou hodnotu (`2,0`). Výjimky mění jen výpočet, ne katalog ani historii.
- **Herní HUD (Fishmarket):** tlačítko **Herní HUD** v horní liště HUD připraví,
  ale obrazovku ještě nesnímá. Snímání spustíš a zastavíš globální zkratkou
  **`Ctrl+Alt+H`**: přijdeš k Johnovi, stiskneš zkratku a jakmile otevřeš obchod
  (`NAŠE DNEŠNÍ CENY` / `OUR TODAY'S PRICES`), objeví se napravo kompaktní
  click-through panel se sedmi řádky: **obrázek ryby → jméno → minimum →
  výhodnost → maximum**. Minimum, maximum i výhodnost se berou přímo z místních
  metrik aplikace (výhodnost od 90 % se zvýrazní zeleně; chybějící hodnoty
  ukážou `—`); HUD ceny ze obrazovky nečte. Po zavření obchodu panel zmizí,
  snímání ale běží dál; druhé
  stisknutí zkratky ho zastaví. Na Windows a X11 se snímání pauzne, když hra
  ztratí fokus nebo se minimalizuje; po ukončení hry se samo zastaví a HUD
  zůstane připravený. Wayland neumí portabilně zjistit aktivní okno, takže tam
  snímání zastaví až zkratka nebo ukončení hry.

  - Zkratka je registrovaná nativně (`RegisterHotKey` na Windows, `XGrabKey` na
    X11, `GlobalShortcuts` portál na Waylandu). Aplikace **neinstaluje globální
    keyboard hook** a nedostává ostatní klávesy, jen oznámení o této zkratce.
  - Funguje 100 % pasivně ze snímku okna (nezasahuje do hry, paměti ani sítě).
    HUD engine je přibalená nativní Rust binárka `fishao-hud-rs`: offline
    rozpoznává ryby buď podle českého/anglického názvu přímo v řádcích obchodu
    (funguje i bez externího asset packu), nebo podle ikon (`FMD3`), pokud máš
    připojený externí asset pack (přepínatelné v **Nastavení**, nikdy obojí
    najednou). Minimum, maximum i výhodnost načítá read-only z místních
    metrik v SQLite databázi. Žádná čísla ze obrazovky nečte. Nepotřebuje Python
    OCR, OpenCV ani GStreamer.
  - **Windows:** automaticky najde okno `FISHAO - Reborn` a zobrazí nativní
    průhledný click-through overlay. Souřadnice se přepočítávají podle DPI
    monitoru (125 %, 150 %, … se nepomíchají) a HUD je vyloučený ze snímání
    obrazovky (`WDA_EXCLUDEFROMCAPTURE`), takže se detektor nevidí sám.
  - **Linux (Wayland / X11):** na Waylandu Rust engine používá nativní
    `xdg-desktop-portal` ScreenCast (jednorázový výběr monitoru/okna hry +
    PipeWire stream) a `zwlr_layer_shell_v1` overlay; na X11 používá nativní X11
    snímání a override-redirect ARGB overlay. Globální zkratka na Waylandu jde
    přes `org.freedesktop.portal.GlobalShortcuts` (při spuštění mimo sandbox si
    aplikace zaregistruje `app_id` `net.fishao.Market` přes
    `org.freedesktop.host.portal.Registry` a skrytý `.desktop` záznam); pokud ji
    portál nebo kompozitor nepodporuje, aplikace to oznámí a HUD nepustí.
    - Wayland overlay vyžaduje kompozitor s `zwlr_layer_shell_v1` (KDE Plasma,
      Hyprland, Sway, …); bez něj HUD nahlásí chybu.
    - Na X11 běží snímání i overlay nativně přes `x11rb`; pomocný `xdotool`
      není potřeba. Backend lze vynutit přes
      `FISHAO_HUD_LINUX_BACKEND=wayland|x11`.
- **Aktualizovat ceny z wiki** načte celý trh jedním požadavkem a uloží ceny
  za aktuální tržní den v UTC. Opakované kliknutí ve stejný den dnešní snímek
  nahradí novějšími cenami. Zavřený trh, chybějící ryby a stará odpověď historii
  nezmění. Pokud wiki přidá novou rybu, cenová aktualizace se zastaví a nabídne
  **Synchronizaci**.
- **Data a zálohy → Načíst data z Trackeru…** otevře dialog, kde lze nezávisle
  vybrat **Chybějící ceny z historie** a **Odhady cen ryb**. Historie doplní
  dostupné datované ceny od resetu **10. 11. 2026** a existující záznamy
  nepřepisuje. Živý archiv čte po měsících: jeden dotaz načítá celý měsíc pro
  všechny ryby. Úspěšně načtené uzavřené měsíce nemusí při další aktualizaci
  stahovat znovu. Při limitu `429` se další požadavky na archiv v dané
  aktualizaci přeskočí. Odhady se stahují jen při zaškrtnuté volbě a nahradí
  tabulku odhadů Trackeru.
- **Aktualizovat ceny z wiki** má po odeslání požadavku 60sekundovou ochranu
  proti opakovanému klikání. Načítání z Trackeru má vlastní limit. Po dobu
  ochrany je tlačítko neaktivní a dialog ukazuje odpočet; stav se po restartu
  aplikace resetuje.
- Aplikace nepřibaluje archiv Trackeru. Všechna stažená data zůstávají v místní
  databázi a pro dlouhodobé uchování slouží JSON záloha; datované exporty jsou
  v [adresáři `data/`](data/README.md).
- Jedna ryba a varianta může mít za den jen jednu cenu. Pokud pro tentýž den
  Tracker uvádí více různých cen, aplikace mezi nimi nehádá. Import Trackeru
  nepřepisuje existující záznamy. Záznam z wiki má přednost a při pozdějším
  stažení záznam Trackeru pro stejný den nahradí.
- Pokud Tracker vyčerpá limit nebo přestane odpovídat, pořád můžeš ceny přidat
  ručně v otevřeném detailu ryby přes **Přidat cenu ze hry** (vpravo dole,
  vedle **Smazat vlastní cenu** pro jejich odstranění; den s cenou z wiki
  nebo Trackeru ručně zadat nelze, vlastní dřívější záznam pro stejný den
  se přepíše automaticky), nebo použít
  **Data a zálohy → Importovat historii z CSV**. Soubor musí být v UTF-8 a
  obsahovat datum tržního dne, herní ID a cenu v FB:

  ```csv
  date,fish_id,price
  2026-11-25,310,14
  ```

- **Data a zálohy → Synchronizace…** otevře dialog pro ruční obnovu katalogu.
  Volba **Přidat nové ryby z wiki** zapíše jen dosud neznámá ID. Volba
  **Aktualizovat stávající ryby** obnoví u známých ID český i anglický název,
  hvězdičky, vzácnost v kategorii, návnady, lokace a nejnižší level lokace. Obě volby
  jdou kombinovat a katalog se přitom stáhne jen jednou. Historie cen zůstane
  zachována. Pokud dnes existuje wiki snímek a přidávají se nové ryby,
  synchronizace rovnou doplní i dnešní ceny, aby snímek zůstal úplný. Ryby,
  které Tracker ještě nezná, dostanou vlastní odhad a neblokují aktualizaci
  odhadů Trackeru. Verzované soubory katalogu se ukládají podle přesné URL:
  první synchronizace nebo změna verze wiki znamená čtyři požadavky, opakování
  při stejné verzi jen jeden (vstupní stránka). Uložená verze nikdy nevynechá
  zvolenou akci, jen se znovu nepřenáší její obsah.
- **Data a zálohy → Exportovat…** otevře volbu, co uložit. **Ceny a nastavení**
  uloží celý katalog, odhady, jednotlivé denní ceny i nastavení do JSON;
  volitelná pole **Od** a **Do** omezí exportované ceny na zvolené období
  (prázdná pole znamenají celou historii). **Výjimky odhadu** uloží jen
  uživatelské výjimky; systémová pravidla zůstávají součástí aplikace. Stejný
  verzovaný JSON formát používá `fishao_market/fish_exceptions.json`, takže
  soubor vytvořený správcem lze použít jako systémová pravidla i importovat
  jako uživatelské výjimky.
  **Importovat…** otevře volbu, co načíst. **Ceny a
  nastavení** obnoví zálohu až po potvrzení a ověření; zaškrtnutá volba
  **Sloučit historii cen** sloučí ceny ze zálohy do stávající historie a
  ponechá místní nastavení a odhady, odškrtnutá všechna data nahradí.
  **Výjimky odhadu** načtou samostatný soubor s výjimkami: nové výjimky
  přidají, neznámé ryby přeskočí a u konfliktu se zeptají, zda přepsat
  stávající výjimky importovanými, nebo je ponechat. Databáze se jmenuje
  `fishao.sqlite3`; první release zakládá jen aktuální schéma a starší
  databázové soubory nepřebírá.

Základ aplikace obsahuje jen katalog: 615 názvů z [wiki remaku](https://www.fishao.net/wiki/fish)
a přibalená metadata vzácnosti a lokací pro vlastní odhad včetně 47 faktorů
vzácnějších ryb. Nová databáze začíná bez historie cen i odhadů z Trackeru;
ty přijdou s první synchronizací a do té doby se odhady počítají z přibalených
výchozích hodnot. Ceny a odhady těchto 47 ryb do 30. 11. 2026 včetně se při
importu ze zdrojů přepočítají na model vzácnosti; od 1. 12. 2026 už trh používá
nový model a uložené ceny se dál nemění. Úplná historie se buduje místně;
minulá data se nedopočítávají
ze změny v procentech. Pokud některý web změní formát nebo katalog, uložená data
zůstávají dostupná, ale čtečku může být potřeba upravit.

## Požadavky na veřejné zdroje

| Akce | Počet požadavků |
|---|---:|
| Automatická / ruční synchronizace ze serveru | **2** – ceny a výchozí hodnoty výpočtu/se systémovými výjimkami (`304 Not Modified` u každého, když jsi aktuální; výchozí hodnoty lze vypnout v Nastavení, případně komprimovaná delta nebo snímek z [C++20 sync serveru](server/README.md)) |
| Aktualizovat ceny z wiki | **1** (celý trh) |
| Synchronizace katalogu | **4** assety, **1** při nezměněné verzi wiki (+1 pro dnešní ceny, pokud dnes už snímek existuje), jen ručně |
| Tracker – odhady | **2** (stránka + jeden soubor) |
| Tracker – historie | **1 na neuzavřený měsíc** |

Aplikace nikdy nedotazuje jednotlivé ryby. Verzované assety katalogu se znovu
nestahují, dokud se nezmění jejich přesná URL. Uzavřené měsíce Trackeru se dál
nestahují a selhání se automaticky neopakuje. Wiki odpovědi se přenášejí
komprimované (gzip); limit 4 MB platí i po rozbalení.

## Externí asset pack ryb

Veřejný repozitář **neobsahuje žádný herní artwork FISHAO ani HUD deskriptory**.
Pokud máš vlastní kompatibilní lokální asset pack, vyber jeho složku v
**Nastavení → Externí assety ryb** (případně ho aplikace sama najde v
`local_data/fish_assets/` při běhu ze zdrojů). Očekávaný obsah:

```text
fish_assets/
  fish/<fish_id>.webp            # 160px miniatury, jedna pro každé ID ryby
  fish_icon_descriptors.bin      # volitelné FMD3 deskriptory pro HUD rozpoznávání
  manifest.json                  # volitelné
```

Bez packu katalog i detail zobrazí původní neutrální placeholder, ale **herní
HUD funguje ihned po stažení** pomocí rozpoznávání českých i anglických názvů
ryb v řádcích obchodu. Po připojení packu s `fish_icon_descriptors.bin` si můžeš
v **Nastavení** zvolit mezi rozpoznáváním podle názvu a podle ikon. Cesta z Nastavení se projeví bez restartu. Veřejný balíček
tyto soubory neobsahuje; za práva k jejich použití odpovídá uživatel.

### Vytvoření packu z vlastních PNG obrázků

Pokud máš vlastní PNG obrázky ryb, můžeš z nich vytvořit kompatibilní pack.
Pomocný skript je součástí zdrojového repozitáře (ne instalované aplikace), takže
si nejdřív naklonuj nebo stáhni repozitář; sám nic nestahuje a pracuje jen
s obrázky, které mu dáš.

1. **Pojmenuj obrázky podle ID ryby.** Každé ID ryby z
   `fishao_market/seed.json` (aktuálně 615 ryb) potřebuje odpovídající PNG:
   `17.png` pro rybu `#17`, `184.png` pro rybu `#184` atd. Chybějící soubory
   build zastaví a skript vypíše jejich ID.
2. **Použij RGBA PNG s průhledným pozadím.** Skript ořízne obrázek na viditelnou
   (neprůhlednou) část, zmenší ho na 160 px šířky, převede na WebP a z téhož
   obrázku spočítá FMD3 deskriptory pro HUD. Neprůhledné bílé nebo jiné pozadí
   zůstane v miniatuře vidět.
3. **Nainstaluj vývojové závislosti** (jediný potřebný balíček navíc je Pillow).
   Ze složky repozitáře:

   Windows (PowerShell):
   ```powershell
   py -3 -m pip install -r requirements-dev.txt
   ```
   Linux:
   ```sh
   python3 -m pip install -r requirements-dev.txt
   ```
   Pokud Linux blokuje instalaci přes systémový pip, vytvoř si virtuální
   prostředí (`python3 -m venv .venv`, potom `. .venv/bin/activate`) a příkaz
   spusť v něm.
4. **Sestav pack.** Spusť ze složky repozitáře:
   ```powershell
   py -3 scripts\build_asset_pack.py --cache-dir C:\cesta\k\png --output-dir C:\cesta\k\fish_assets
   ```
   ```sh
   python3 scripts/build_asset_pack.py --cache-dir /cesta/k/png --output-dir /cesta/k/fish_assets
   ```
   Bez voleb skript čte `local_data/fish_icons/` a zapisuje do
   `local_data/fish_assets/`. Výstup obsahuje `fish/<id>.webp`,
   `fish_icon_descriptors.bin` a `manifest.json`.
5. **Připoj pack v aplikaci.** Otevři **Nastavení → Externí assety ryb**, klikni
   na **Vybrat složku…** a vyber složku `fish_assets`. Stav by měl ukázat počet
   miniatur a `HUD deskriptory: ano`; změna platí bez restartu. Při běhu ze
   zdrojů aplikace `local_data/fish_assets/` najde i sama.
6. **Když něco nefunguje:** hláška „Vybraná složka není platný fish asset pack“
   znamená, že složka nemá podsložku `fish/` s WebP soubory ani
   `fish_icon_descriptors.bin`; chyba buildu vypíše chybějící ID PNG nebo
   chybějící vstupní složku. Zkontroluj, že PNG nejsou celé průhledné a jsou
   pojmenované číselným ID ryby.

## Licence a obsah třetích stran

Zdrojový kód a původní assety vytvořené pro FISHAO Market jsou pod
[MIT licencí](LICENSE). **Ta se nevztahuje na herní obsah FISHAO**: FISHAO je
registrovaná ochranná známka společnosti GamoVation B.V. a rybí artwork, názvy,
herní data i volitelné uživatelské asset packy zůstávají majetkem GamoVation
B.V. nebo jejich vlastníků. FISHAO Market je neoficiální nekomerční
fanouškovský projekt a není přidružený k GamoVation B.V., sponzorovaný,
podporovaný ani schválený.

Přesný rozsah je v [NOTICE](NOTICE). Release balíčky přibalují `LICENSE` a
`NOTICE` vedle aplikace.

## Vývoj

Build se dělá vždy jen pro platformu, na které aplikaci používáš nebo vydáváš.
Není nutné sestavovat Windows i Linux současně; linuxový build je určený pro
linuxové uživatele.

```powershell
py -3 -m unittest discover -s tests
py -3 main.py --check
.\build.cmd
dist\windows\FishaoMarket\FishaoMarket.exe --check
```

`build.cmd` používá PyInstaller v lokálním `.venv` a vytvoří přenosnou složku
`dist\windows\FishaoMarket\`. Na Linuxu:

```sh
python3 -m unittest discover -s tests
sh run.sh --check
sh build.sh
dist/linux/FishaoMarket/FishaoMarket --check
```

`build.sh` potřebuje dostupný modul `venv` (na Debianu a Ubuntu balíček
`python3-venv`) a vytvoří `dist/linux/FishaoMarket/` pro danou architekturu a
distribuci; pro jiné distribuce doporučujeme spuštění ze zdrojů. Při sestavování
pod WSL lze nastavit `FISHAO_BUILD_VENV` na cestu k virtuálnímu prostředí na
linuxovém disku.

Podrobnější vývojářský průvodce, architektura, datový model a pravidla pro
přispívání jsou v [`docs/`](docs/README.md). Rozhodnutí a směr projektu shrnuje
[dokument rozhodnutí](docs/decisions.md), orientaci v souborech a funkcích dává
[mapa kódu](docs/code-map.md).

Zdrojové soubory rozhraní jsou v `fishao_market/ui/`; QML komponenty v
`fishao_market/ui/qml/`. Testy rozhraní (`tests/test_ui.py`) běží bez displeje
a přeskočí se, když PySide6 není nainstalovaný.

Pro diagnostiku startu nastav proměnnou prostředí `FISHAO_LOG=<soubor>`.
Aplikace do něj zapíše každý krok startu, Qt zprávy i výjimky.

Udržovací příkaz `py -3 -m scripts.capture_seed` načte výchozí data z obou
veřejných zdrojů (pouze pokud je trh otevřený) a aktualizuje zabalený
`seed.json`. `py -3 -m scripts.capture_meta` obnoví přibalená metadata
vzácnosti a lokací z wiki. Existující uživatelské databáze tím nepřepíše.
