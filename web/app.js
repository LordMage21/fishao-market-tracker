(() => {
  "use strict";

  const ICONS = {
    windows: `<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><path d="M2 3.5L10.8 2.3V11.2H2V3.5ZM11.8 2.1L22 0.7V11.2H11.8V2.1ZM2 12.2H10.8V21.1L2 19.9V12.2ZM11.8 12.2H22V22.7L11.8 21.3V12.2Z"/></svg>`,
    linux: `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3c-2.6 0-4.2 1.9-4.2 4.8 0 1.4.2 2.4-.7 3.7-1 1.4-2.1 2.9-2.1 5 0 2 1.3 3.5 3.3 3.5 1.1 0 2-.4 3.7-.4s2.6.4 3.7.4c2 0 3.3-1.5 3.3-3.5 0-2.1-1.1-3.6-2.1-5-.9-1.3-.7-2.3-.7-3.7C16.2 4.9 14.6 3 12 3z"/><circle cx="10.4" cy="7.3" r=".7" fill="currentColor"/><circle cx="13.6" cy="7.3" r=".7" fill="currentColor"/><path d="M10.6 9.6c.9.6 1.9.6 2.8 0"/></svg>`
  };

  const DEFAULT_RELEASE = {
  "version": "1.1.0",
  "released_at": "2026-12-28",
  "platforms": {
    "windows": {
      "label": "Windows",
      "format": ".exe",
      "arch": "64-bit",
      "filename": "FishaoMarket-Setup-1.1.0.exe",
      "url": "https://github.com/LordMage21/fishao-market-tracker/releases/download/v1.1.0/FishaoMarket-Setup-1.1.0.exe",
      "size": "45 MB",
      "sha256": "8779725a4f1805173cc128b04d901d1877b5f134d465194487d128a6b74d48f8",
      "available": true,
      "hint_cs": "Klasický 64-bit instalátor (.exe) pro Windows 10/11",
      "hint_en": "Standard 64-bit installer (.exe) for Windows 10/11"
    },
    "linux": {
      "label": "Linux",
      "format": ".AppImage",
      "arch": "x86_64",
      "filename": "FishaoMarket-1.1.0-x86_64.AppImage",
      "url": "https://github.com/LordMage21/fishao-market-tracker/releases/download/v1.1.0/FishaoMarket-1.1.0-x86_64.AppImage",
      "size": "95 MB",
      "sha256": "55dca6275dca4db9b31126cb587ce3d6a0334636aafd988c3632cfcd607140d2",
      "available": true,
      "hint_cs": "Jediný spustitelný soubor (.AppImage) · X11 & Wayland",
      "hint_en": "Single executable bundle (.AppImage) · X11 & Wayland"
    }
  },
  "changelog": [
    {
      "version": "1.1.0",
      "date": "2026-12-28",
      "items_cs": [
        "Výchozí hodnoty výpočtu cen, násobky návnad a lokací a systémové výjimky se synchronizují z centrálního serveru, takže herní změny dorazí bez nového vydání aplikace; uživatelské úpravy mají dál přednost.",
        "Ceny ze hry se nově přidávají z otevřeného detailu ryby (**Přidat cenu ze hry** vpravo dole) místo nabídky Data a zálohy, vždy pro přesně tu rybu a variantu, která je v detailu zobrazená. Den se vybírá z kalendáře (předvyplněný aktuálním tržním dnem, neděle zablokované).",
        "Vlastní ruční ceny lze v detailu ryby opět odstranit tlačítkem **Smazat vlastní cenu**; ceny z wiki a Trackeru smazat ani ručně přepsat nelze, zatímco opakované zadání dne s vlastním dřívějším záznamem ho přepíše automaticky.",
        "Graf historie cen si po přidání nebo smazání ceny téže ryby drží scroll pozici."
      ],
      "items_en": [
        "Pricing defaults, bait and location multipliers and system exceptions are synced from the central server, so game changes arrive without a new app release; user overrides still take precedence.",
        "Manual in-game prices are now added from the open fish detail (**Add in-game price**, bottom right) instead of the Data & backups menu, always targeting the exact fish and variant shown there. The day is picked from a calendar (preset to the current market day, Sundays blocked).",
        "Own manual prices can be removed again via **Delete own price** in the fish detail; wiki and Tracker prices cannot be deleted or replaced manually, while re-adding a day with your own earlier entry replaces it automatically.",
        "The price history chart keeps its scroll position after adding or deleting a price for the same fish."
      ]
    },
    {
      "version": "1.0.0",
      "date": "2026-12-27",
      "items_cs": [
        "První veřejné vydání FISHAO Market pro Windows a Linux.",
        "Offline katalog všech 615 ryb s přibalenými miniaturami, vzácností, návnadami, lokacemi a velikostmi.",
        "Denní historie cen, pozorované rozpětí, typická cena a ziskovost s nastavitelným odhadem a výjimkami.",
        "Nativní Rust HUD overlay (Ctrl+Alt+H) s FMD3 párováním ikon a místními SQLite metrikami; žádné OCR ceny z obrazovky.",
        "Centrální C++20 sync server s inkrementálními aktualizacemi, JSON zálohy a sdílení výjimek.",
        "Windows instalátor a samostatný Linux AppImage."
      ],
      "items_en": [
        "First public release of FISHAO Market for Windows and Linux.",
        "Offline catalog of all 615 fish with bundled thumbnails, rarity, baits, locations and sizes.",
        "Daily price history, observed range, typical price and profitability with configurable estimates and exceptions.",
        "Native Rust in-game HUD overlay (Ctrl+Alt+H) using FMD3 icon matching and local SQLite metrics; no screen price OCR.",
        "Central C++20 sync server with incremental updates, plus JSON backup export/import and standalone exception sharing.",
        "Windows installer and self-contained Linux AppImage."
      ]
    }
  ]
};

  const COPY = {
    cs: {
      pageTitle: "FISHAO Market — Přehled cen a herní overlay pro FISHAO",
      "nav.overview": "Ukázka",
      "nav.catalog": "Katalog",
      "nav.hud": "Herní HUD",
      "nav.status": "Aktualizace",
      "nav.opensource": "Open-source",
      "nav.faq": "FAQ",
      "hero.accent": "Přesný",
      "hero.line1Rest": "přehled cen",
      "hero.line2": "přímo u stánku Johna",
      "hero.subtitle": "Přehled výkupních cen všech 615 ryb, denní historie, vlastní cenové odhady a chytrý overlay přímo u Johna — zdarma a bez registrace.",
      "hero.githubCta": "GitHub",
      "hero.releaseNotes": "Poznámky k vydání",
      "download.btnPrefix": "Stáhnout pro",
      "download.chooseOs": "Vyberte operační systém",
      "download.detected": "Váš systém",
      "download.allReleases": "Všechna vydání na GitHubu ↗",
      "download.shaCopied": "SHA-256 zkopírováno do schránky.",
      "download.notUploaded": (f) => `Instalační soubor ${f} zatím není nahrán.`,
      "tabs.app": "Aplikace",
      "tabs.corner": "Rohové štítky",
      "tabs.inline": "Inline štítky",
      "tabs.floating": "Plovoucí ouška",
      "tabs.side": "Boční panel",
      chapters: [
        {
          title: "FISHAO Market — Katalog 615 ryb",
          badge: "Desktop",
          caption: "Přehled všech 615 ryb s dnešní cenou, výhodností, typickou cenou a vlastním odhadem v FB."
        },
        {
          title: "Herní overlay — Rohové štítky (Corner Gauge)",
          badge: "Overlay 1/4",
          caption: "Kompaktní procentuální štítky v rohu každé ryby a jemný barevný ukazatel výhodnosti pod řádkem."
        },
        {
          title: "Herní overlay — Inline štítky (Inline Pills)",
          badge: "Overlay 2/4",
          caption: "Přehledné barevné pilulky s procentem ziskovosti a cenovým rozpětím přímo vedle názvu ryby."
        },
        {
          title: "Herní overlay — Plovoucí ouška (Floating Tabs)",
          badge: "Overlay 3/4",
          caption: "Čistá ouška přichycená k pravému okraji okna Johna — žádný prvek nepřekrývá samotný obchod."
        },
        {
          title: "Herní overlay — Boční panel (Side Panel)",
          badge: "Overlay 4/4",
          caption: "Kompletní boční tabulka vedle stánku Johna s min/max cenou a přesnou výhodností v procentech."
        }
      ],
      "story1.title": "Celý trh v jednom okně.<br>Až do posledního detailu.",
      "story1.p1": "FISHAO Market přehledně sdružuje všech 615 ryb včetně jejich obrázků, vzácnosti, návnad, lokací i rozměrů. U každé ryby hned vidíš dnešní výkupní cenu, běžné rozpětí a na kolik procent se dnes vyplatí prodat.",
      "story1.p2": "Jedním kliknutím otevřeš detail ryby s přehledným grafem vývoje cen pro běžnou i zářivou variantu — rychle, přímo na tvém počítači a bez zdlouhavého hledání po webech.",
      "story2.title": "Čtyři podoby overlaye.<br>Nulový zásah do hry.",
      "story2.p1": "Stiskni <kbd>Ctrl+Alt+H</kbd> u stánku Johna a přímo nad hrou se ukáže výhodnost nabídky i cenové rozpětí u každé ryby. Vyber si ze čtyř stylů, který ti sedne nejlíp: rohové štítky, inline štítky, plovoucí ouška nebo přehledný boční panel.",
      "story2.p2": "Overlay do hry nijak nezasahuje a nebrání klikání. Jen se pasivně podívá na otevřený obchod, pozná ryby podle jejich obrázků a zobrazí ti uložené ceny. Funguje na Windows i na Linuxu.",
      "story2.plateTitle": "4 styly herního overlaye",
      "story2.plateHint": "Kliknutím na kterýkoli styl jej zobrazíš v hlavní ukázce nahoře.",
      "story3.title": "Vlastní odhady.<br>Přizpůsobené hře.",
      "story3.p1": "Kromě historie cen dokáže aplikace spočítat i odhad podle vzácnosti, lokace a použité návnady. Přehledné skóre 0–100 % ti hned ukáže, jestli je dnešní nabídka blízko maxima, nebo se vyplatí počkat.",
      "story3.p2": "Když se některá ryba ve hře chová jinak, můžeš si pro ni snadno upravit vlastní pravidlo — bez ovlivnění uložené historie. Své zálohy i vlastní nastavení navíc kdykoliv snadno uložíš do souboru a přeneseš na jiný počítač.",
      "diag.s1Title": "Katalog, lokace & návnady",
      "diag.s1Sub": "Vzácnost, nejlevnější lokace a návnada ryby",
      "diag.s1Chip": "Odhad",
      "diag.s2Title": "Vlastní výjimky",
      "diag.s2Sub": "Výchozí pravidla hry + tvoje vlastní úpravy",
      "diag.s2Chip": "Volitelné",
      "diag.s3Title": "Skóre ziskovosti v tabulce i u Johna",
      "diag.s3Sub": "Hned poznáš, kdy se vyplatí rybu prodat",
      "story4.title": "Funguje i bez internetu.<br>Ceny si drží aktuální samo.",
      "story4.p1": "Všechna tvoje historie cen, nastavení i výjimky zůstávají uložené přímo u tebe v počítači. Aplikace nevyžaduje žádný účet, přihlášení ani sledování — a spolehlivě funguje i úplně offline.",
      "story4.p2": "Když jsi online, umí si při spuštění potichu stáhnout nové denní ceny z našeho serveru <code>fishao.kvalitak.me</code>. A pokud chceš vše jen ručně, automatické stahování vypneš jedním přepínačem v Nastavení.",
      "status.checking": "Ověřuji…",
      "status.online": "Online",
      "status.local": "Lokální náhled",
      "status.offline": "Offline",
      "status.updated": "Poslední aktualizace cen",
      "status.catalog": "Počet ryb v katalogu",
      "status.storage": "Soukromí",
      "status.storageVal": "Data u tebe v PC · Bez účtu",
      "status.platforms": "Podporované systémy",
      "status.openFaq": "Zálohy a časté dotazy →",
      fishCount: (n) => `${n} ryb`,
      "story5.title": "Open-source projekt.<br>Vytvářený s komunitou.",
      "story5.p1": "FISHAO Market je kompletně zdarma a otevřený všem. Celý zdrojový kód najdeš na GitHubu — kdykoliv se můžeš podívat, jak aplikace funguje, nahlásit chybu nebo navrhnout vylepšení.",
      "story5.p2": "Jsme otevření jakýmkoliv kontribucím! Ať už chceš přidat novou funkci, opravit překlad, navrhnout lepší vzhled nebo pomoct s testováním, stačí na GitHubu otevřít issue nebo poslat Pull Request.",
      "story5.plateTitle": "Zapoj se na GitHubu",
      "story5.plateSub": "Veškeré technické detaily, dokumentace i návod pro vývojáře jsou přímo v repozitáři.",
      "story5.linkRepo": "Zdrojový kód & dokumentace",
      "story5.linkIssues": "Nahlásit chybu nebo poslat nápad",
      "story5.linkPr": "Přispět Pull Requestem",
      "footer.note": "Neoficiální open-source fanouškovský projekt pro komunitu FISHAO. A pokud chceš zůstat čistě offline, automatickou aktualizaci vypneš jedním klikem v Nastavení.",
      "footer.linksHeading": "Odkazy",
      "footer.changelog": "Historie verzí",
      "footer.backups": "Časté dotazy (FAQ)",
      "footer.reportBug": "Nahlásit chybu ↗",
      "footer.signature": "Připraven dřív než John.",
      langName: "Čeština",
      "faq.title": "Časté dotazy (FAQ)",
      "changelog.title": "Historie verzí (Changelog)",
      faqItems: [
        {
          q: "Je herní overlay bezpečný? Zasahuje nějak do hry?",
          a: "Overlay je 100 % pasivní. Zapne se až po stisku zkratky <code>Ctrl+Alt+H</code>, podívá se pouze na obrázek otevřeného okna obchodu, rozpozná ryby a zobrazí ti uložené ceny. Do hry nijak nezasahuje ani za tebe nekliká."
        },
        {
          q: "Jak spustit aplikaci na Linuxu?",
          a: "Stažený soubor <code>.AppImage</code> už v sobě obsahuje vše potřebné (nemusíš nic instalovat ani rozbalovat). Stačí mu ve vlastnostech povolit spuštění jako program — nebo spustit <code>chmod +x FishaoMarket-*.AppImage</code> — a dvojklikem otevřít."
        },
        {
          q: "Proč Windows při instalaci hlásí neznámého vydavatele?",
          a: "Jde o bezplatný komunitní open-source projekt bez placeného podpisu od Microsoftu. V okně SmartScreen stačí kliknout na <strong>Další informace → Přesto spustit</strong>. Celý zdrojový kód je veřejně ke kontrole na GitHubu."
        },
        {
          q: "Kde jsou uložená moje data a jak si je zazálohuju?",
          a: "Všechna data jsou uložená jen u tebe v počítači a nikam se neodesílají. Zálohu všech cen nebo vlastních výjimek kdykoliv snadno uložíš i obnovíš přímo v aplikaci přes <strong>Data a zálohy → Export / Import</strong>."
        }
      ]
    },
    en: {
      pageTitle: "FISHAO Market — Fish market prices & in-game overlay for FISHAO",
      "nav.overview": "Showcase",
      "nav.catalog": "Catalog",
      "nav.hud": "Game HUD",
      "nav.status": "Updates",
      "nav.opensource": "Open Source",
      "nav.faq": "FAQ",
      "hero.accent": "Crafted",
      "hero.line1Rest": "market insight",
      "hero.line2": "right at John's shop",
      "hero.subtitle": "Buyback prices for all 615 fish, daily history, custom estimates, and a clean overlay right at John's shop — free, with no account.",
      "hero.githubCta": "GitHub",
      "hero.releaseNotes": "Release Notes",
      "download.btnPrefix": "Download for",
      "download.chooseOs": "Choose operating system",
      "download.detected": "Detected",
      "download.allReleases": "All releases on GitHub ↗",
      "download.shaCopied": "SHA-256 copied to clipboard.",
      "download.notUploaded": (f) => `Installer ${f} is not uploaded yet.`,
      "tabs.app": "App",
      "tabs.corner": "Corner Gauge",
      "tabs.inline": "Inline Pills",
      "tabs.floating": "Floating Tabs",
      "tabs.side": "Side Panel",
      chapters: [
        {
          title: "FISHAO Market — 615 Fish Catalog",
          badge: "Desktop",
          caption: "Browse all 615 fish with today's price, profitability score, typical price, and custom estimate in FB."
        },
        {
          title: "In-Game Overlay — Corner Gauge",
          badge: "Overlay 1/4",
          caption: "Compact percentage badges in the corner of each fish icon paired with a subtle row gauge bar."
        },
        {
          title: "In-Game Overlay — Inline Pills",
          badge: "Overlay 2/4",
          caption: "Crisp color-coded pills displaying profitability and price range right beside each fish name."
        },
        {
          title: "In-Game Overlay — Floating Tabs",
          badge: "Overlay 3/4",
          caption: "Clean rounded tabs docked along the right edge of John's window — zero overlap over shop controls."
        },
        {
          title: "In-Game Overlay — Side Panel",
          badge: "Overlay 4/4",
          caption: "A full structured side table next to John's shop with min/max range and exact profitability percentage."
        }
      ],
      "story1.title": "The entire market.<br>Down to every fish.",
      "story1.p1": "FISHAO Market brings together all 615 fish with pictures, rarity, baits, locations, and sizes. At a glance, you see today's buyback price, typical range, and how good today's deal is in percent.",
      "story1.p2": "Click any fish to open its price history chart for both regular and shiny variants — fast, right on your computer, without digging through web pages.",
      "story2.title": "Four overlay styles.<br>Zero game intrusion.",
      "story2.p1": "Press <kbd>Ctrl+Alt+H</kbd> at John's shop and a clean overlay instantly shows profitability and price ranges right beside every fish. Pick the layout you like best: Corner Gauge, Inline Pills, Floating Tabs, or Side Panel.",
      "story2.p2": "The overlay never interferes with the game and lets every click pass straight through. It simply looks at the open shop, recognizes each fish visually, and shows your saved prices. Works on Windows and Linux.",
      "story2.plateTitle": "4 selectable overlay layouts",
      "story2.plateHint": "Click any style to inspect it full-size in the showcase above.",
      "story3.title": "Smart estimates.<br>Tailored to the game.",
      "story3.p1": "Beyond past prices, the app also calculates price estimates based on rarity, location, and bait. A clear 0–100% score immediately tells you whether today's bid is near the top or worth waiting on.",
      "story3.p2": "If a specific fish behaves differently in-game, you can tweak a custom rule for it without touching your price history. You can also save your backups and custom rules to a file anytime and move them to another PC.",
      "diag.s1Title": "Catalog, locations & baits",
      "diag.s1Sub": "Rarity, cheapest location, and bait for each fish",
      "diag.s1Chip": "Estimate",
      "diag.s2Title": "Custom exceptions",
      "diag.s2Sub": "Default game rules + your personal tweaks",
      "diag.s2Chip": "Optional",
      "diag.s3Title": "Profitability score everywhere",
      "diag.s3Sub": "Know at a glance when it's a great time to sell",
      "story4.title": "Works offline.<br>Keeps prices fresh automatically.",
      "story4.p1": "All your price history, estimates, and preferences stay right on your own computer. No account, no sign-in, no tracking — and everything works smoothly even without an internet connection.",
      "story4.p2": "When you're online, the app can quietly fetch new daily prices on startup from <code>fishao.kvalitak.me</code>. Prefer doing everything manually? One switch in Settings turns auto-updates right off.",
      "status.checking": "Checking…",
      "status.online": "Online",
      "status.local": "Local Preview",
      "status.offline": "Offline",
      "status.updated": "Latest price update",
      "status.catalog": "Fish in catalog",
      "status.storage": "Privacy",
      "status.storageVal": "Stored on your PC · No account",
      "status.platforms": "Supported systems",
      "status.openFaq": "Backups & FAQ →",
      fishCount: (n) => `${n} fish`,
      "story5.title": "Open source at heart.<br>Built with the community.",
      "story5.p1": "FISHAO Market is completely free and open source. The entire codebase lives on GitHub — feel free to look around, report a bug, or suggest an improvement anytime.",
      "story5.p2": "We warmly welcome contributions of all kinds! Whether you want to add a feature, improve translations, share design ideas, or help test, just open an issue or send a Pull Request on GitHub.",
      "story5.plateTitle": "Join in on GitHub",
      "story5.plateSub": "All technical details, architecture notes, and contributor guides live in the repository.",
      "story5.linkRepo": "Source code & documentation",
      "story5.linkIssues": "Report a bug or suggest an idea",
      "story5.linkPr": "Contribute via Pull Request",
      "footer.note": "Unofficial open-source fan project for the FISHAO community. Prefer staying strictly offline? One switch in Settings turns off automatic updates completely.",
      "footer.linksHeading": "Links",
      "footer.changelog": "Release Notes",
      "footer.backups": "Backups & FAQ",
      "footer.reportBug": "Report a bug ↗",
      "footer.signature": "Ready before John is.",
      langName: "English",
      "faq.title": "Frequently Asked Questions",
      "changelog.title": "Release Notes (Changelog)",
      faqItems: [
        {
          q: "Is the in-game overlay safe? Does it modify the game?",
          a: "The overlay is 100% passive. It only turns on when you press <code>Ctrl+Alt+H</code>, looks at the open shop window visually to recognize each fish, and shows your saved prices. It never modifies the game or sends inputs."
        },
        {
          q: "How do I run the app on Linux?",
          a: "The downloaded <code>.AppImage</code> already includes everything needed (no installation required). Simply mark it executable in your file manager — or run <code>chmod +x FishaoMarket-*.AppImage</code> — and double-click to launch."
        },
        {
          q: "Why does Windows show an unknown publisher warning?",
          a: "This is a free community open-source project without a paid Microsoft signing certificate. In the SmartScreen prompt, click <strong>More info → Run anyway</strong>. The full source code is publicly available on GitHub."
        },
        {
          q: "Where is my data stored and how do I back it up?",
          a: "All of your data stays strictly on your own computer and is never uploaded anywhere. You can back up or restore your price history and custom rules anytime inside the app under <strong>Data &amp; backups → Export / Import</strong>."
        }
      ]
    }
  };

  function detectOs() {
    const ua = (navigator.userAgent || "").toLowerCase();
    const plat = ((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || "").toLowerCase();
    if (plat.includes("linux") || (ua.includes("linux") && !ua.includes("android"))) {
      return "linux";
    }
    return "windows";
  }

  function detectLang() {
    const saved = localStorage.getItem("fishao_web_lang");
    if (saved === "cs" || saved === "en") return saved;
    const navLang = (navigator.language || "cs").toLowerCase();
    return navLang.startsWith("cs") || navLang.startsWith("sk") ? "cs" : "en";
  }

  function detectTheme() {
    const saved = localStorage.getItem("fishao_web_theme_v2");
    if (saved === "dark" || saved === "light") return saved;
    return "dark"; // Dark by default per design spec
  }

  const detectedOs = detectOs();
  const state = {
    lang: detectLang(),
    theme: detectTheme(),
    selectedOs: detectedOs,
    chapter: 0,
    activeImgSlot: "A",
    release: DEFAULT_RELEASE,
    serverStatus: {
      mode: "checking",
      lastWikiDay: null,
      fishCount: 615
    },
    autoPaused: false
  };

  const els = {
    themeMeta: document.querySelector('meta[name="theme-color"]'),
    themeToggle: document.getElementById("themeToggle"),
    langToggle: document.getElementById("langToggle"),
    footerLangToggle: document.getElementById("footerLangToggle"),
    footerLangLabel: document.getElementById("footerLangLabel"),
    primaryBtn: document.getElementById("primaryDownloadBtn"),
    primaryOsIcon: document.getElementById("primaryOsIcon"),
    primaryLabel: document.getElementById("primaryDownloadLabel"),
    primarySub: document.getElementById("primaryDownloadSub"),
    footerDownloadBtn: document.getElementById("footerDownloadBtn"),
    footerOsIcon: document.getElementById("footerOsIcon"),
    footerDownloadLabel: document.getElementById("footerDownloadLabel"),
    menuToggle: document.getElementById("downloadMenuToggle"),
    menu: document.getElementById("downloadMenu"),
    menuItems: document.getElementById("downloadMenuItems"),
    downloadWrap: document.getElementById("downloadWrap"),
    versionMeta: document.getElementById("versionMeta"),
    toast: document.getElementById("toast"),
    journey: document.getElementById("showcaseJourney"),
    stageFrame: document.getElementById("stageFrame"),
    stageChromeTitle: document.getElementById("stageChromeTitle"),
    stageChromeBadge: document.getElementById("stageChromeBadge"),
    stageImgA: document.getElementById("stageImgA"),
    stageImgB: document.getElementById("stageImgB"),
    chapterDock: document.getElementById("chapterDock"),
    chapterCaption: document.getElementById("chapterCaption"),
    chapterSegs: Array.from(document.querySelectorAll(".chapter-seg")),
    detailPlateImg: document.getElementById("detailPlateImg"),
    navStatusDot: document.getElementById("navStatusDot"),
    navStatusText: document.getElementById("navStatusText"),
    cardStatusDot: document.getElementById("cardStatusDot"),
    cardStatusValue: document.getElementById("cardStatusValue"),
    cardLastUpdate: document.getElementById("cardLastUpdate"),
    cardCatalogCount: document.getElementById("cardCatalogCount"),
    faqBody: document.getElementById("faqBody"),
    changelogBody: document.getElementById("changelogBody")
  };

  function t(key) {
    return COPY[state.lang][key];
  }

  let toastTimer = null;
  function showToast(msg) {
    els.toast.textContent = msg;
    els.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      els.toast.hidden = true;
    }, 3200);
  }

  function getChapterSrc(idx) {
    if (idx === 0) {
      return state.theme === "dark"
        ? `assets/catalog-dark-${state.lang}.png?v=2`
        : `assets/catalog-${state.lang}.png?v=2`;
    }
    const overlaySources = [
      "",
      "assets/overlay-corner-gauge.webp?v=2",
      "assets/overlay-inline-pills.webp?v=2",
      "assets/overlay-floating-tabs.webp?v=2",
      "assets/overlay-side-panel.webp?v=2"
    ];
    return overlaySources[idx] || overlaySources[1];
  }

  function updateDetailPlateImage() {
    if (!els.detailPlateImg) return;
    els.detailPlateImg.src = state.theme === "dark"
      ? `assets/detail-dark-${state.lang}.png?v=2`
      : `assets/detail-${state.lang}.png?v=2`;
  }

  function renderChapter(idx, immediate = false) {
    const safeIdx = Math.max(0, Math.min(4, Number(idx) || 0));
    state.chapter = safeIdx;

    const meta = COPY[state.lang].chapters[safeIdx];
    els.stageChromeTitle.textContent = meta.title;
    els.stageChromeBadge.textContent = meta.badge;
    els.chapterCaption.textContent = meta.caption;

    els.chapterSegs.forEach((btn, i) => {
      const active = i === safeIdx;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });

    const nextSrc = getChapterSrc(safeIdx);
    const activeImg = state.activeImgSlot === "A" ? els.stageImgA : els.stageImgB;
    const idleImg = state.activeImgSlot === "A" ? els.stageImgB : els.stageImgA;

    if (activeImg.getAttribute("src") === nextSrc) {
      return;
    }

    if (immediate) {
      activeImg.src = nextSrc;
      activeImg.alt = meta.title;
      return;
    }

    idleImg.src = nextSrc;
    idleImg.alt = meta.title;
    idleImg.removeAttribute("aria-hidden");
    activeImg.setAttribute("aria-hidden", "true");

    requestAnimationFrame(() => {
      idleImg.classList.add("is-visible");
      activeImg.classList.remove("is-visible");
      state.activeImgSlot = state.activeImgSlot === "A" ? "B" : "A";
    });
  }

  function applyTheme() {
    document.documentElement.setAttribute("data-theme", state.theme);
    if (els.themeMeta) {
      els.themeMeta.setAttribute("content", state.theme === "dark" ? "#000000" : "#ffffff");
    }
    localStorage.setItem("fishao_web_theme_v2", state.theme);
    updateDetailPlateImage();
    if (state.chapter === 0) {
      renderChapter(0, true);
    }
  }

  function renderDownloadControls() {
    const plat = state.release.platforms[state.selectedOs] || state.release.platforms.windows;
    const iconSvg = ICONS[state.selectedOs] || ICONS.windows;
    const labelText = `${t("download.btnPrefix")} ${plat.label}`;
    const subParts = [`v${state.release.version}`, plat.format];
    if (plat.size) subParts.push(plat.size);

    els.primaryOsIcon.innerHTML = iconSvg;
    els.primaryLabel.textContent = labelText;
    els.primarySub.textContent = subParts.join(" · ");
    els.primaryBtn.href = plat.available ? plat.url : "#download";

    els.footerOsIcon.innerHTML = iconSvg;
    els.footerDownloadLabel.textContent = labelText;
    els.footerDownloadBtn.href = plat.available ? plat.url : "#top";

    els.versionMeta.textContent = `v${state.release.version} · Windows & Linux`;
  }

  function renderDownloadMenu() {
    const entries = ["windows", "linux"].filter((k) => state.release.platforms[k]);
    els.menuItems.innerHTML = entries
      .map((key) => {
        const p = state.release.platforms[key];
        const isSelected = key === state.selectedOs;
        const isDetected = key === detectedOs;
        const hint = state.lang === "cs" ? p.hint_cs : p.hint_en;
        const shaShort = p.sha256 ? `${p.sha256.slice(0, 14)}…` : "";

        return `
          <div class="menu-item ${isSelected ? "is-selected" : ""}" role="none">
            <div class="menu-item-top">
              <a class="menu-item-link" role="menuitem" href="${p.available ? p.url : "#download"}" data-os-pick="${key}">
                <span class="os-icon">${ICONS[key] || ""}</span>
                <div>
                  <div class="menu-item-name">
                    <span>${p.label} (${p.format})</span>
                    ${isDetected ? `<span class="detected-pill">${t("download.detected")}</span>` : ""}
                  </div>
                  <div class="menu-item-hint">${hint}</div>
                </div>
              </a>
              <span class="menu-item-size">${p.size || ""}</span>
            </div>
            ${p.sha256 ? `
              <div class="menu-sha-row">
                <span class="sha-preview" title="SHA-256: ${p.sha256}">SHA-256: ${shaShort}</span>
                <button type="button" class="sha-copy-btn" data-copy-sha="${p.sha256}">Copy SHA</button>
              </div>
            ` : ""}
          </div>
        `;
      })
      .join("");

    els.menuItems.querySelectorAll("[data-os-pick]").forEach((link) => {
      link.addEventListener("click", (ev) => {
        const key = link.getAttribute("data-os-pick");
        state.selectedOs = key;
        renderDownloadControls();
        renderDownloadMenu();
        closeMenu();
        const plat = state.release.platforms[key];
        if (plat && !plat.available) {
          ev.preventDefault();
          showToast(t("download.notUploaded")(plat.filename));
        }
      });
    });

    els.menuItems.querySelectorAll("[data-copy-sha]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const sha = btn.getAttribute("data-copy-sha");
        try {
          await navigator.clipboard.writeText(sha);
          showToast(t("download.shaCopied"));
        } catch {
          showToast(`SHA-256: ${sha.slice(0, 20)}…`);
        }
      });
    });
  }

  function renderStatus() {
    const { mode, lastWikiDay, fishCount } = state.serverStatus;
    const dotClass =
      mode === "online" ? "is-online" :
      mode === "local" ? "is-local" :
      mode === "offline" ? "is-offline" : "";

    const label =
      mode === "online" ? t("status.online") :
      mode === "local" ? t("status.local") :
      mode === "offline" ? t("status.offline") : t("status.checking");

    [els.navStatusDot, els.cardStatusDot].forEach((dot) => {
      dot.classList.remove("is-online", "is-local", "is-offline");
      if (dotClass) dot.classList.add(dotClass);
    });

    els.navStatusText.textContent = label;
    els.cardStatusValue.textContent = label;
    els.cardLastUpdate.textContent = lastWikiDay ? `${lastWikiDay} UTC` : "—";
    els.cardCatalogCount.textContent = COPY[state.lang].fishCount(fishCount);
  }

  function renderModals() {
    els.faqBody.innerHTML = COPY[state.lang].faqItems
      .map(
        (item) => `
          <div class="faq-item">
            <h3>${item.q}</h3>
            <p>${item.a}</p>
          </div>
        `
      )
      .join("");

    const entries = state.release.changelog || [];
    const renderItem = (line) => line.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    els.changelogBody.innerHTML = entries
      .map((entry) => {
        const items = state.lang === "cs" ? entry.items_cs : entry.items_en;
        return `
          <div class="changelog-entry">
            <div class="changelog-meta">
              <span class="changelog-ver">v${entry.version}</span>
              <span class="changelog-date">${entry.date}</span>
            </div>
            <ul class="changelog-list">
              ${(items || []).map((line) => `<li>${renderItem(line)}</li>`).join("")}
            </ul>
          </div>
        `;
      })
      .join("");
  }

  function applyLanguage() {
    document.documentElement.lang = state.lang;
    document.title = COPY[state.lang].pageTitle;
    localStorage.setItem("fishao_web_lang", state.lang);

    document.querySelectorAll("[data-i18n]").forEach((node) => {
      const key = node.getAttribute("data-i18n");
      const val = COPY[state.lang][key];
      if (typeof val === "string") {
        node.innerHTML = val;
      }
    });

    document.querySelectorAll(".lang-opt").forEach((opt) => {
      opt.classList.toggle("is-active", opt.dataset.lang === state.lang);
    });

    if (els.footerLangLabel) {
      els.footerLangLabel.textContent = COPY[state.lang].langName;
    }

    renderDownloadControls();
    renderDownloadMenu();
    renderStatus();
    renderModals();
    updateDetailPlateImage();
    renderChapter(state.chapter, true);
  }

  function openMenu() {
    els.menu.hidden = false;
    els.menuToggle.setAttribute("aria-expanded", "true");
  }

  function closeMenu() {
    els.menu.hidden = true;
    els.menuToggle.setAttribute("aria-expanded", "false");
  }

  /* ========================================================================
     3D Perspective Tilt -> Scroll-Straighten Controller
     ======================================================================== */

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const mobileMedia = window.matchMedia("(max-width: 720px)");
  let scrollRaf = 0;

  function updateShowcaseTransform() {
    scrollRaf = 0;
    if (reducedMotion.matches || mobileMedia.matches || !els.journey || !els.stageFrame) {
      els.stageFrame.style.transform = "";
      els.stageFrame.style.setProperty("--hero-soft", "0");
      els.stageFrame.setAttribute("data-in-perspective", "false");
      els.chapterDock.style.setProperty("--hero-soft", "0");
      return;
    }

    // Straighten smoothly right from scrollY = 0 through the pinned stage entry
    const endScroll = Math.max(320, els.journey.offsetTop - 70 + 180);
    const raw = Math.min(1, Math.max(0, window.scrollY / endScroll));
    const eased = 1 - Math.pow(1 - raw, 2.2);
    const soft = 1 - eased;

    const rotateX = 32 * soft;
    const scale = 0.92 + 0.08 * eased;
    const translateY = 20 * soft;

    els.stageFrame.style.transform =
      `perspective(1600px) translate3d(0, ${translateY.toFixed(1)}px, 0) rotateX(${rotateX.toFixed(2)}deg) scale(${scale.toFixed(4)})`;
    els.stageFrame.style.setProperty("--hero-soft", soft.toFixed(3));
    els.stageFrame.setAttribute("data-in-perspective", soft > 0.25 ? "true" : "false");
    els.chapterDock.style.setProperty("--hero-soft", soft.toFixed(3));
  }

  function requestShowcaseUpdate() {
    if (!scrollRaf) {
      scrollRaf = requestAnimationFrame(updateShowcaseTransform);
    }
  }

  window.addEventListener("scroll", requestShowcaseUpdate, { passive: true });
  window.addEventListener("resize", requestShowcaseUpdate, { passive: true });

  /* ========================================================================
     Gentle Auto-Cycle Through the 5 Chapters (pauses on click)
     ======================================================================== */

  const AUTO_DURATION_MS = 5600;
  let cycleStart = performance.now();

  function tickAutoCycle(now) {
    if (!reducedMotion.matches && !state.autoPaused) {
      const elapsed = now - cycleStart;
      const progress = Math.min(1, elapsed / AUTO_DURATION_MS);
      els.chapterSegs.forEach((seg, i) => {
        const bar = seg.querySelector(".chapter-progress");
        if (bar) {
          bar.style.transform = i === state.chapter ? `scaleX(${progress.toFixed(3)})` : "scaleX(0)";
        }
      });
      if (elapsed >= AUTO_DURATION_MS) {
        cycleStart = now;
        renderChapter((state.chapter + 1) % 5);
      }
    } else {
      els.chapterSegs.forEach((seg) => {
        const bar = seg.querySelector(".chapter-progress");
        if (bar) bar.style.transform = "scaleX(0)";
      });
    }
    requestAnimationFrame(tickAutoCycle);
  }

  function pauseAutoCycle() {
    state.autoPaused = true;
  }

  function scrollToStraightShowcase() {
    if (!els.journey) return;
    const targetY = Math.max(340, els.journey.offsetTop - 70 + 180);
    window.scrollTo({ top: targetY, behavior: "smooth" });
  }

  /* ========================================================================
     Mouse-Tracking Radial Spotlight on .btn-glass Controls
     ======================================================================== */

  document.querySelectorAll(".btn-glass").forEach((el) => {
    el.addEventListener("pointermove", (ev) => {
      const rect = el.getBoundingClientRect();
      el.style.setProperty("--mx", `${ev.clientX - rect.left}px`);
      el.style.setProperty("--my", `${ev.clientY - rect.top}px`);
    });
  });

  /* ========================================================================
     Network: Load Release Manifest & Probe Sync Server
     ======================================================================== */

  async function loadReleaseManifest() {
    try {
      const res = await fetch("downloads/latest.json", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (data && data.platforms) {
        state.release = data;
        applyLanguage();
      }
    } catch {
      // Keep bundled default release metadata when previewed locally.
    }
  }

  async function probeSyncServer() {
    const isLocalHost = ["localhost", "127.0.0.1", ""].includes(window.location.hostname);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 3500);

    try {
      let res = await fetch("/api/v1/ping", { signal: controller.signal, cache: "no-store" });
      if (!res.ok) {
        res = await fetch("/health", { signal: controller.signal, cache: "no-store" });
      }
      clearTimeout(timer);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const payload = await res.json();
      if (payload && payload.ok) {
        const count =
          typeof payload.catalog_count === "number"
            ? payload.catalog_count
            : typeof payload.fish_count === "number"
              ? payload.fish_count
              : 615;
        state.serverStatus = {
          mode: "online",
          lastWikiDay: payload.last_wiki_day || null,
          fishCount: count
        };
        renderStatus();
        return;
      }
      throw new Error("Unexpected payload");
    } catch {
      clearTimeout(timer);
      state.serverStatus = {
        mode: isLocalHost ? "local" : "offline",
        lastWikiDay: null,
        fishCount: 615
      };
      renderStatus();
    }
  }

  /* ========================================================================
     Event Wiring
     ======================================================================== */

  els.primaryBtn.addEventListener("click", (ev) => {
    const plat = state.release.platforms[state.selectedOs];
    if (plat && !plat.available) {
      ev.preventDefault();
      showToast(t("download.notUploaded")(plat.filename));
    }
  });

  els.menuToggle.addEventListener("click", (ev) => {
    ev.stopPropagation();
    if (els.menu.hidden) openMenu();
    else closeMenu();
  });

  document.addEventListener("click", (ev) => {
    if (!els.menu.hidden && !els.downloadWrap.contains(ev.target)) {
      closeMenu();
    }
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && !els.menu.hidden) {
      closeMenu();
      els.menuToggle.focus();
    }
  });

  els.chapterSegs.forEach((btn) => {
    btn.addEventListener("click", () => {
      pauseAutoCycle();
      renderChapter(Number(btn.dataset.chapter));
    });
  });

  document.querySelectorAll("[data-jump-chapter]").forEach((card) => {
    card.addEventListener("click", () => {
      pauseAutoCycle();
      renderChapter(Number(card.dataset.jumpChapter));
      scrollToStraightShowcase();
    });
  });

  const toggleLang = () => {
    state.lang = state.lang === "cs" ? "en" : "cs";
    applyLanguage();
  };
  els.langToggle.addEventListener("click", toggleLang);
  els.footerLangToggle.addEventListener("click", toggleLang);

  els.themeToggle.addEventListener("click", () => {
    state.theme = state.theme === "dark" ? "light" : "dark";
    applyTheme();
  });

  document.querySelectorAll("[data-open-modal]").forEach((trigger) => {
    trigger.addEventListener("click", () => {
      const dialog = document.getElementById(trigger.dataset.openModal);
      if (dialog && typeof dialog.showModal === "function") {
        dialog.showModal();
      }
    });
  });

  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      btn.closest("dialog")?.close();
    });
  });

  document.querySelectorAll("dialog.modal").forEach((dialog) => {
    dialog.addEventListener("click", (ev) => {
      if (ev.target === dialog) dialog.close();
    });
  });

  // Init
  applyTheme();
  applyLanguage();
  updateShowcaseTransform();
  requestAnimationFrame(tickAutoCycle);
  loadReleaseManifest();
  probeSyncServer();
})();
