"""Czech-to-English color translation for supplier exports.

The dictionary intentionally works offline on Render. It covers common colors,
shades, common synonyms and productive light/dark/pastel/neon/metallic forms.
Unknown values are preserved rather than silently discarded.
"""

import re
import unicodedata


def _normalize(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.casefold().strip()
    value = re.sub(r"\s+", " ", value)
    return value


# Canonical Czech names and frequently used variants -> English.
COLOR_TRANSLATIONS = {
    # neutrals
    "bila": "White", "bily": "White", "bile": "White", "bilou": "White", "snehove bila": "Snow White",
    "cerna": "Black", "cerny": "Black", "cerne": "Black", "cernou": "Black", "uhlikova": "Charcoal",
    "seda": "Gray", "sedy": "Gray", "sede": "Gray", "sedou": "Gray", "sedomodra": "Blue Gray",
    "svetle seda": "Light Gray", "tmave seda": "Dark Gray", "antracitova": "Anthracite", "antracit": "Anthracite",
    "grafitova": "Graphite", "grafit": "Graphite", "stribrna": "Silver", "stribrny": "Silver", "stribrne": "Silver",
    "ocelova": "Steel Gray", "olovena": "Lead Gray", "perletova": "Pearl", "perlova": "Pearl",
    "bezova": "Beige", "bezovy": "Beige", "bezove": "Beige", "kremove": "Cream", "kremova": "Cream",
    "slonova kost": "Ivory", "ivory": "Ivory", "piskova": "Sand", "piskove": "Sand", "taupe": "Taupe",
    "camel": "Camel", "karamelova": "Caramel", "karamelova hneda": "Caramel Brown", "hneda": "Brown",
    "hnedy": "Brown", "hnede": "Brown", "cokoladova": "Chocolate", "kavova": "Coffee", "kavove hneda": "Coffee Brown",
    "orechova": "Walnut", "oříšková": "Hazelnut", "liskovy orisek": "Hazelnut", "medova": "Honey",
    "bronzova": "Bronze", "medena": "Copper", "rezava": "Rust", "rezava hneda": "Rust Brown",
    # reds and pinks
    "cervena": "Red", "cerveny": "Red", "cervene": "Red", "tmave cervena": "Dark Red", "svetle cervena": "Light Red",
    "vínova": "Burgundy", "vinova": "Burgundy", "bordo": "Burgundy", "burgundska": "Burgundy", "marsala": "Marsala",
    "rubinova": "Ruby Red", "karmínova": "Crimson", "karminova": "Crimson", "sarlatova": "Scarlet", "cihlova": "Brick Red",
    "malinova": "Raspberry", "jahodova": "Strawberry Red", "trešnova": "Cherry Red", "tresnova": "Cherry Red",
    "ruzova": "Pink", "ruzovy": "Pink", "ruzove": "Pink", "staroruzova": "Dusty Pink", "pudrova": "Powder Pink",
    "pudrove ruzova": "Powder Pink", "baby pink": "Baby Pink", "lososova": "Salmon", "korálova": "Coral", "koralova": "Coral",
    "fuchsiova": "Fuchsia", "cyklamenova": "Cyclamen", "magenta": "Magenta", "neonove ruzova": "Neon Pink",
    "svetle ruzova": "Light Pink", "tmave ruzova": "Dark Pink", "staroruzova": "Dusty Pink",
    # oranges / yellows
    "oranzova": "Orange", "oranzovy": "Orange", "merunkova": "Apricot", "broskvova": "Peach", "mandarinkova": "Tangerine",
    "terakotova": "Terracotta", "terakota": "Terracotta", "okrova": "Ochre", "oker": "Ochre", "zluta": "Yellow",
    "zlatava": "Golden Yellow", "horcicova": "Mustard", "horcicna": "Mustard", "vanilkova": "Vanilla",
    "citronova": "Lemon Yellow", "kanarkova": "Canary Yellow", "neonove zluta": "Neon Yellow", "zlatá": "Gold", "zlata": "Gold",
    "zlaty": "Gold", "zlate": "Gold", "champagne": "Champagne", "sampan": "Champagne",
    # greens
    "zelena": "Green", "zeleny": "Green", "zelene": "Green", "olivova": "Olive", "olivove zelena": "Olive Green",
    "khaki": "Khaki", "army green": "Army Green", "vojenska zelena": "Army Green", "salvejova": "Sage Green",
    "sage": "Sage Green", "matova": "Mint", "mint": "Mint", "mentolova": "Mint", "pistaciova": "Pistachio",
    "smaragdova": "Emerald Green", "lahvove zelena": "Bottle Green", "lesni zelena": "Forest Green", "borovicova": "Pine Green",
    "machova": "Moss Green", "mechova zelena": "Moss Green", "limetkova": "Lime", "limetkove zelena": "Lime Green",
    "jablkova": "Apple Green", "travova": "Grass Green", "neonove zelena": "Neon Green", "tyrkysova": "Turquoise",
    "tyrkys": "Turquoise", "akvamarinova": "Aquamarine", "seafoam": "Seafoam Green", "morska pena": "Seafoam Green",
    # blues
    "modra": "Blue", "modry": "Blue", "modre": "Blue", "svetle modra": "Light Blue", "tmave modra": "Dark Blue",
    "namornicka": "Navy", "namornicka modra": "Navy", "navy": "Navy", "kralovska modra": "Royal Blue",
    "královska modra": "Royal Blue", "azurova": "Azure", "nebeska modra": "Sky Blue", "baby blue": "Baby Blue",
    "ledova modra": "Ice Blue", "petrolejova": "Petrol Blue", "petrolej": "Petrol Blue", "teal": "Teal",
    "safirova": "Sapphire Blue", "safirove modra": "Sapphire Blue", "kobaltova": "Cobalt Blue", "indigova": "Indigo",
    "dzinova": "Denim Blue", "riflova": "Denim Blue", "džínová": "Denim Blue", "ocelove modra": "Steel Blue",
    "pudrove modra": "Powder Blue", "tyrkysove modra": "Turquoise Blue", "cyan": "Cyan", "modrozelena": "Blue Green",
    # purples
    "fialova": "Purple", "fialovy": "Purple", "fialove": "Purple", "levandulova": "Lavender", "levandule": "Lavender",
    "lila": "Lilac", "sireikova": "Lilac", "svetle fialova": "Light Purple", "tmave fialova": "Dark Purple",
    "purpurova": "Purple", "ametystova": "Amethyst", "vijolova": "Violet", "violet": "Violet", "slivkova": "Plum",
    "ostruzina": "Blackberry", "ostruzinova": "Blackberry", "orchidejova": "Orchid", "mauve": "Mauve",
    # special / patterns / metallic
    "duhova": "Rainbow", "vicebarevna": "Multicolor", "vicebarevny": "Multicolor", "barevna": "Multicolor",
    "maskacova": "Camouflage", "maskac": "Camouflage", "transparentni": "Transparent", "pruhovana": "Striped",
    "metalicka": "Metallic", "metalicky": "Metallic", "matna": "Matte", "leskla": "Glossy", "trpytiva": "Glitter",
    "holograficka": "Holographic", "fluorescencni": "Fluorescent", "neonova": "Neon", "pastelova": "Pastel",
}

# Generate common shade combinations. This adds hundreds of useful offline
# dictionary entries without requiring a paid translation API at runtime.
_BASE_SHADE_COLORS = {
    "bila": "White", "cerna": "Black", "seda": "Gray", "bezova": "Beige", "hneda": "Brown",
    "cervena": "Red", "ruzova": "Pink", "oranzova": "Orange", "zluta": "Yellow", "zelena": "Green",
    "olivova": "Olive", "khaki": "Khaki", "matova": "Mint", "smaragdova": "Emerald Green",
    "modra": "Blue", "namornicka": "Navy", "tyrkysova": "Turquoise", "petrolejova": "Petrol Blue",
    "fialova": "Purple", "levandulova": "Lavender", "lila": "Lilac", "vinova": "Burgundy",
    "korálova": "Coral", "koralova": "Coral", "lososova": "Salmon", "merunkova": "Apricot",
    "piskova": "Sand", "karamelova": "Caramel", "horcicova": "Mustard", "stribrna": "Silver", "zlata": "Gold",
}
_SHADE_PREFIXES = {
    "svetle": "Light", "tmave": "Dark", "bledě": "Pale", "bede": "Pale", "sytě": "Vivid", "syte": "Vivid",
    "pastelova": "Pastel", "neonova": "Neon", "metalicka": "Metallic", "matna": "Matte",
}
for _prefix, _english_prefix in _SHADE_PREFIXES.items():
    for _czech, _english in _BASE_SHADE_COLORS.items():
        COLOR_TRANSLATIONS[f"{_prefix} {_czech}"] = f"{_english_prefix} {_english}"

# Normalize all dictionary keys once so accented Czech spellings and their
# unaccented equivalents resolve identically.
COLOR_TRANSLATIONS = {_normalize(key): value for key, value in COLOR_TRANSLATIONS.items()}


def translate_color(value):
    """Translate Czech color names; retain unknown text rather than losing data."""
    original = str(value or "").strip()
    if not original:
        return ""

    normalized = _normalize(original)
    if normalized in COLOR_TRANSLATIONS:
        return COLOR_TRANSLATIONS[normalized]

    # Handle compound selections such as "černá / bílá" or "modrá, zelená".
    parts = re.split(r"\s*(?:/|,|\+|&|\ba\b|\s+-\s+)\s*", normalized)
    if len(parts) > 1:
        translated = [COLOR_TRANSLATIONS.get(part.strip(), part.strip()) for part in parts if part.strip()]
        if translated:
            return " / ".join(translated)

    return original
