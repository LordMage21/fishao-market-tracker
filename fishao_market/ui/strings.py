from ..text import TEXT

EXTRA = {
    "catalog": ("Katalog ryb", "Fish catalog"),
    "eyebrow": ("TRŽNÍ PŘEHLED", "MARKET OVERVIEW"),
    "detail_eyebrow": ("CENOVÁ HISTORIE", "PRICE HISTORY"),
    "search_hint": ("Český či anglický název, nebo #ID", "Czech or English name, or #ID"),
    "bundle": ("Doplnit přibalený archiv (offline)", "Import bundled archive (offline)"),
    "bundle_busy": ("Zpracovávám přibalený archiv…", "Importing the bundled archive…"),
    "work_busy": ("Zpracovávám data…", "Processing data…"),
    "startup": ("Otevírám lokální katalog…", "Opening your local catalog…"),
    "history_loading": ("Načítám historii…", "Loading history…"),
    "ready": ("Připraveno", "Ready"),
    "operation_error": ("Operace se nezdařila", "Operation failed"),
    "chart_hint": ("Najeď na bod pro datum, cenu a zdroj.",
                   "Hover over a point for its date, price and source."),
    "days_short": ("Počet záznamů", "Records"),
    "custom_estimate": ("Vlastní odhad", "Custom estimate"),
    "custom_estimate_title": ("Vlastní odhad", "Custom estimate"),
    "custom_factor": ("Globální koeficient", "Global coefficient"),
    "custom_base": ("Základ {stars}★", "{stars}★ base"),
    "custom_level_step": ("Krok levelu", "Level step"),
    "custom_range": ("Násobek horní hranice", "Upper range multiplier"),
    "custom_note": ("Výchozí hodnoty přesně odpovídají odhadu Trackeru. Po úpravě je můžeš kdykoli obnovit.",
                    "The defaults match the Tracker estimate exactly. You can restore them at any time."),
    "reset_default": ("Obnovit výchozí", "Reset to default"),
    "custom_saved": ("Vlastní odhad uložen.", "Custom estimate saved."),
    "custom_reset": ("Výchozí odhad obnoven.", "Default estimate restored."),
    "custom_restored": ("Výchozí hodnoty obnoveny.", "Default values restored."),
    "custom_invalid": ("Vlastní odhad nelze uložit.", "The custom estimate could not be saved."),
    "close": ("Zavřít detail", "Close details"),
    "clear": ("Vymazat hledání", "Clear search"),
    "manual_allow": ("Nahradit případný dřívější ruční záznam či cenu Trackeru", "Replace an existing manual or Tracker price"),
    "restore_title": ("Obnovit lokální kopii?", "Restore the local copy?"),
}


def strings(language):
    english = language == "en"
    return {key: pair[english] for key, pair in (TEXT | EXTRA).items()}


def price(value, lang):
    if value is None:
        return "—"
    if isinstance(value, tuple):
        return f"{value[0]}–{value[1]} FB"
    number = f"{value:g}"
    if isinstance(value, int) or value == int(value):
        number = str(int(value))
    else:
        number = f"{value:.1f}"
    return (number.replace(".", ",") if lang == "cs" else number) + " FB"
