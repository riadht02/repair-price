"""French smartphone repair query parser, strict model matcher, and part quality classifier."""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from functools import cached_property, lru_cache
from urllib.parse import urlsplit

from backend.ipad import IPAD_DISPLAY_PARTS, IpadModel, identify_ipad, ipad_codes, ipad_title_matches


PART_LABELS_FR: dict[str, str] = {
    "ecran": "Écran",
    "batterie": "Batterie",
    "connecteur": "Connecteur de charge",
    "vitre_arriere": "Vitre arrière / Châssis",
    "camera": "Caméra",
    "autre": "Pièce détachée",
    **IPAD_DISPLAY_PARTS,
}

QUALITY_META: dict[str, dict[str, dict[str, str | int]]] = {
    "ecran": {
        "premier_prix": {
            "label": "Écran LCD / Incell — Premier prix",
            "short": "LCD Premier prix",
            "badge": "Éco",
            "description": "Compatible entrée de gamme (Incell / TFT / JK / ZY). Idéal budget serré.",
            "rank": 1,
        },
        "oled_compatible": {
            "label": "Écran OLED Compatible (Soft / Hard OLED)",
            "short": "OLED Compatible",
            "badge": "OLED",
            "description": "Qualité proche origine, noirs profonds et finesse d'écran (Soft OLED / KELAI / BOLT / DD).",
            "rank": 2,
        },
        "original_recond": {
            "label": "Écran Original Reconditionné (ReLife / Pulled)",
            "short": "Original Reconditionné",
            "badge": "Dalle origine",
            "description": "Dalle OLED d'origine constructeur avec vitre neuve (ReLife / Pulled / FOG).",
            "rank": 3,
        },
        "original": {
            "label": "Écran Original / Service Pack Constructeur",
            "short": "Original / Service Pack",
            "badge": "Officiel",
            "description": "Pièce officielle constructeur neuve (Apple / Samsung Service Pack).",
            "rank": 4,
        },
        "a_verifier": {
            "label": "Écran — Qualité à vérifier",
            "short": "Qualité à vérifier",
            "badge": "À vérifier",
            "description": "Vérifiez la technologie et l’état sur la fiche fournisseur avant de proposer ce tarif.",
            "rank": 5,
        },
    },
    "batterie": {
        "compatible": {
            "label": "Batterie Compatible Standard",
            "short": "Compatible Standard",
            "badge": "Éco",
            "description": "Batterie de remplacement compatible standard.",
            "rank": 1,
        },
        "sans_message": {
            "label": "Batterie Compatible Sans Message / Haute Capacité",
            "short": "Sans Message / +mAh",
            "badge": "Optimisée",
            "description": "Batterie optimisée (ECO Fix / Haute capacité / sans alerte pièce inconnue).",
            "rank": 2,
        },
        "original": {
            "label": "Batterie Origine / Service Pack",
            "short": "Origine / Service Pack",
            "badge": "Officiel",
            "description": "Batterie d'origine constructeur / OEM diagnostic.",
            "rank": 3,
        },
    },
    "default": {
        "compatible": {
            "label": "Pièce Compatible",
            "short": "Compatible",
            "badge": "Standard",
            "description": "Pièce de remplacement compatible qualité atelier.",
            "rank": 1,
        },
        "original": {
            "label": "Pièce Origine / Service Pack",
            "short": "Origine / Service Pack",
            "badge": "Officiel",
            "description": "Pièce d'origine constructeur (Service Pack / Pulled).",
            "rank": 2,
        },
    },
}

for _part, _label in IPAD_DISPLAY_PARTS.items():
    QUALITY_META[_part] = {
        "compatible": {"label": f"{_label} compatible", "short": "Compatible", "badge": "Standard",
                       "description": "Pièce de remplacement compatible iPad.", "rank": 1},
        "original_recond": {"label": f"{_label} — origine reconditionnée ou démontée", "short": "Origine reconditionnée",
                            "badge": "Origine", "description": "Pièce d’origine restaurée ou démontée.", "rank": 2},
        "original": {"label": f"{_label} d’origine", "short": "Origine", "badge": "Officiel",
                     "description": "Pièce d’origine ou Service Pack.", "rank": 3},
    }

# Variant tokens that must NEVER be mixed between distinct phone models
VARIANT_MODIFIERS = {
    "pro",
    "max",
    "plus",
    "mini",
    "ultra",
    "lite",
    "fe",
    "se",
    "air",
    "edge",
    "fold",
    "flip",
    "neo",
    "xl",
    "fusion",
    "core",
}

BRAND_ALIASES = {
    "apple": {"apple", "iphone", "ipad"},
    "samsung": {"samsung", "galaxy"},
    "xiaomi": {"xiaomi", "redmi", "poco", "mi"},
    "google": {"google", "pixel"},
    "huawei": {"huawei"},
    "honor": {"honor"},
    "oppo": {"oppo", "reno"},
    "oneplus": {"oneplus", "nord"},
    "motorola": {"motorola", "moto"},
    "realme": {"realme"},
}

OPTIONAL_MODEL_BRANDS = {"apple", "samsung", "galaxy", "xiaomi", "google", "motorola"}

# Keep model separators until compatibility has been read from the title.
_MODEL_LIST_SEPARATOR = re.compile(r"[/,&;|]|\b(?:et|and)\b", re.IGNORECASE)
_BRAND_WORDS = set().union(*BRAND_ALIASES.values())
_MODEL_BRANDS = "|".join(sorted(_BRAND_WORDS))
_MODEL_FAMILY = rf"(?:{_MODEL_BRANDS})(?: [a-z]+){{0,2}}"
_MODEL_NUMBER = r"(?:[a-z]{0,2}\d{1,3}[a-z]{0,2}|x[rs]?|se(?: ?[23]| 202[02])?)"
_MODEL_SUFFIX = rf"(?: (?:{'|'.join(sorted(VARIANT_MODIFIERS | {'4g', '5g'}))})\b)*"
# A bare number followed by units is often a warranty period or a spec after a slash.
_NOT_A_SPEC = r"(?! (?:\d+|ans?|mois|years?|months?|hz|mm|w|watts?|gb|go|mah|volts?|pcs|pieces|pouces?|inches)\b)"
_MODEL_LIST = re.compile(
    rf"\b(?:{_MODEL_FAMILY} {_MODEL_NUMBER}|[a-z]\d{{1,3}}[a-z]?)\b{_MODEL_SUFFIX}"
    rf"(?: / (?:(?:{_MODEL_FAMILY} )?{_MODEL_NUMBER}|[45]g)\b{_NOT_A_SPEC}{_MODEL_SUFFIX})+"
)
_LISTED_MODEL = re.compile(rf"(?:(?P<family>{_MODEL_FAMILY}) )?(?P<model>{_MODEL_NUMBER}{_MODEL_SUFFIX})")
_PAREN_MODEL_CODE = re.compile(r"\(\s*(?:sm-)?[a-z]\d{3}[a-z]?(?:\s*/\s*(?:sm-)?[a-z]\d{3}[a-z]?)*\s*\)", re.I)
# Parenthesized exclusions and trailing "sauf ..." describe unsupported models.
_EXCLUSION = re.compile(r"\b(?:sauf|except(?: for)?|non compatible(?: avec)?|not (?:compatible with|for)|incompatible (?:with|avec))\s+([^);.\n]+)", re.I)
_IPHONE_SE_ALIASES = {
    "iphone se2": "iphone se 2020",
    "iphone se 2": "iphone se 2020",
    "iphone se 2020 se2": "iphone se 2020",
    "iphone se3": "iphone se 2022",
    "iphone se 3": "iphone se 2022",
    "iphone se 2022 se3": "iphone se 2022",
}

_SE_GENERATION = re.compile(r"\b(?:" + "|".join(sorted(_IPHONE_SE_ALIASES, key=len, reverse=True)) + r")\b")
_OTHER_FAMILY_MODEL = re.compile(r"\b(?:" + "|".join(sorted(set().union(*BRAND_ALIASES.values()) - BRAND_ALIASES["samsung"])) + r")\b")


STOP_WORDS = {
    "de",
    "du",
    "la",
    "le",
    "les",
    "pour",
    "for",
    "et",
    "avec",
    "complet",
    "complete",
    "piece",
    "pieces",
    "reparation",
    "remplacement",
    "noir",
    "blanc",
    "bleu",
    "rouge",
    "vert",
    "or",
    "argent",
    "gris",
    "titane",
    "black",
    "white",
}

PART_PATTERNS: list[tuple[str, list[str]]] = [
    ("vitre_arriere", ["vitre arriere", "cache batterie", "cache arriere", "back glass", "back cover", "battery cover", "coque arriere", "chassis arriere", "facade arriere"]),
    ("connecteur", ["connecteur de charge", "connecteur charge", "port de charge", "port charge", "dock charge", "nappe de charge", "charging port", "charge port", "connecteur"]),
    ("batterie", ["batterie", "battery", "accu"]),
    ("camera", ["module cameras", "module camera", "camera arriere", "camera avant", "lentille camera", "vitre camera", "cameras", "camera", "appareil photo"]),
    ("bloc_ipad", ["bloc ecran complet", "bloc ecran", "ecran complet", "display assembly", "lcd et tactile", "lcd vitre tactile"]),
    ("vitre_tactile", ["vitre tactile", "couche tactile", "digitizer", "numeriseur", "tactile"]),
    ("dalle_ipad", ["dalle lcd", "afficheur lcd", "dalle", "afficheur"]),
    ("ecran", ["ecran", "screen", "display", "lcd", "oled"]),
]

ACCESSORY_NOISE = {
    "ecran": [
        "screen protector",
        "tempered glass",
        "display adhesive",
        "screen adhesive",
        "display connector",
        "display flex cable",
        "verre trempe",
        "film hydrogel",
        "film de protection",
        "protection ecran",
        "protecteur",
        "joint etancheite",
        "joint d etancheite",
        "joint noir",
        "adhesif",
        "boite de ",
        "kit adhesif",
        "pack adhesif",
        "lot adhesif",
        "jeu adhesif",
        "bande adhesive",
        "autocollant",
        "joint d etancheite",
        "joint etancheite",
        "joint ecran",
        "double face",
        "sticker",
        "colle ",
        "film oca",
        " oca ",
        "polariseur",
        "cadre seul",
        "chassis seul",
        "bezel",
        "visserie",
        "grille ecouteur",
        "protection ecran",
        "film protecteur",
        "coque ",
        "etui ",
        "housse ",
        "tournevis",
        "kit outils seul",
        "jcid",
        "v1se",
        "qianli",
        "plaquette",
        "programmateur",
        "connecteur fpc",
        "connecteur ecran",
        "connecteur lcd",
        "nappe ecran",
        "nappe lcd",
        "nappe liaison",
        "fpc ",
        "lot de ",
        "boite de ",
        "nappes test",
        "pour testeur",
        "testeur ecran",
        "batterie",
        "connecteur de charge",
        "vitre arriere",
        "cache batterie",
        "nappe capteur",
        "nappe power",
        "nappe ecouteur",
        "tiroir sim",
        "vitre seule",
        "vitre avant seule",
        "vitre tactile seule",
        "lentille",
    ],
    "batterie": [
        "battery cover",
        "battery door",
        "battery adhesive",
        "battery connector",
        "battery tester",
        "kit adhesif",
        "bande adhesive",
        "adhesif",
        "adhesive",
        "boite de ",
        "lot de ",
        "sticker",
        "autocollant",
        "double face",
        "cache batterie",
        "vitre arriere",
        "connecteur batterie",
        "nappe batterie",
        "coque ",
        "testeur",
        "activateur",
        "booster",
        "jcid",
        "qianli",
        "ecran ",
        "afficheur",
        "connecteur de charge",
        "verre trempe",
    ],
    "connecteur": [
        "wall charger",
        "wireless charger",
        "wireless charging coil",
        "charging cable",
        "cable usb",
        "chargeur secteur",
        "adaptateur secteur",
        "ecran ",
        "batterie",
        "coque ",
        "verre trempe",
        "adhesif",
    ],
    "vitre_arriere": [
        "kit adhesif",
        "adhesif",
        "adhesive",
        "autocollant",
        "double face",
        "joint ",
        "verre trempe",
        "film ",
        "coque ",
        "ecran ",
        "batterie",
        "lentille seule",
    ],
    "camera": [
        "camera lens protector",
        "camera protector",
        "verre trempe",
        "protection camera",
        "vitre camera seule",
        "lentille seule",
        "adhesif",
        "ecran ",
        "batterie",
        "coque ",
    ],
    "autre": [
        "verre trempe",
        "coque ",
        "etui ",
        "housse ",
    ],
}

# Realistic wholesale HT floor price per part category (filters out 1-5 EUR gaskets, adhesives, glass-only, screws)
MIN_PART_PRICE_HT: dict[str, float] = {
    "ecran": 6.50,
    "vitre_tactile": 3.00,
    "dalle_ipad": 6.50,
    "bloc_ipad": 6.50,
    "batterie": 3.50,
    "vitre_arriere": 3.00,
    "camera": 3.50,
    "connecteur": 1.50,
    "autre": 0.50,
}


def is_plausible_part_price(price_ht: float | None, part_category: str) -> bool:
    if price_ht is None:
        return False
    floor = MIN_PART_PRICE_HT.get(part_category, 0.50)
    value = float(price_ht)
    return math.isfinite(value) and value >= floor

# Marketing phrases containing variant words ("plus", "pro", "max") that are NOT part of the phone model name
MARKETING_VARIANT_PHRASES = (
    "premium plus",
    "eco fix plus",
    "moshi plus",
    "plus durable",
    "plus outils",
    "qualite pro",
    "pour pro",
    "gamme pro",
    "edition pro",
    "capacite max",
)


_COMBINING_MARKS = re.compile(r"[\u0300-\u036f]")
_COMPACT_FAMILY = re.compile(r"\b(iphone|ipad|pixel|redmi|poco|moto|honor|oppo)(?=\d)")
_COMPACT_VARIANT = re.compile(r"(\d)(pro(?:max)?|mini|plus|ultra)\b|\bpromax\b")
_NON_MODEL_CHARS = re.compile(r"[^a-z0-9]+")


def _split_variant(match: re.Match[str]) -> str:
    return (match[1] or "") + " " + (match[2] or "promax").replace("promax", "pro max")


@lru_cache(maxsize=4096)
def normalize_text(text: str) -> str:
    """Lowercase, strip accents, normalize punctuation and whitespace."""
    lowered = (text or "").lower()
    if not lowered.isascii():
        lowered = _COMBINING_MARKS.sub("", unicodedata.normalize("NFKD", lowered))
    if "+" in lowered:
        lowered = re.sub(r"\b(f?hd|qhd|uhd)\+", r"\1", lowered)
        lowered = re.sub(r"([a-z0-9])\+(?![a-z0-9])", r"\1 plus ", lowered)
    lowered = _COMPACT_FAMILY.sub(r"\1 ", lowered)
    lowered = _COMPACT_VARIANT.sub(_split_variant, lowered)
    return _NON_MODEL_CHARS.sub(" ", lowered).strip()


def _core_model_tokens(tokens: list[str]) -> list[str]:
    core = [t for t in tokens if t not in OPTIONAL_MODEL_BRANDS]
    # The brand distinguishes a numbered Xiaomi flagship from e.g. an iPhone 14.
    if len(core) >= 2 and core[0] == "mi" and core[1][0].isdigit():
        core[0] = "xiaomi"
    if "xiaomi" in tokens and core and core[0][0].isdigit():
        core.insert(0, "xiaomi")
    return core or tokens


@dataclass
class ParsedQuery:
    raw_query: str
    normalized: str
    query_key: str
    part_category: str
    part_label: str
    device_model: str
    model_tokens: list[str]
    model_phrase: str
    required_variants: set[str]
    forbidden_variants: set[str]
    search_terms: str
    ipad_model: IpadModel | None = None
    ipad_code: str = ""
    query_issue: str = ""
    lookup_ref: str = ""

    @property
    def supplier_model(self) -> str:
        return self.ipad_model.search_name if self.ipad_model else self.device_model

    @cached_property
    def has_device_model(self) -> bool:
        return not self.query_issue and any(token not in _BRAND_WORDS for token in self.model_tokens)


def parse_query(raw_query: str) -> ParsedQuery:
    norm = normalize_text(raw_query)

    # 1. Detect part category
    part_category = "autre"
    remaining = norm
    for cat, phrases in PART_PATTERNS:
        for phrase in phrases:
            if re.search(rf"(?:^|\s){re.escape(phrase)}(?:\s|$)", remaining):
                part_category = cat
                remaining = re.sub(
                    rf"(?:^|\s){re.escape(phrase)}(?:\s|$)", " ", remaining
                ).strip()
                break
        if part_category != "autre":
            break

    # 1b. Resolve raw hardware model codes (e.g. "ecran SM-S928B", "batterie A3106", "ecran iPhone16,2", "23117RA68G")
    # without altering normal commercial queries like "ecran samsung galaxy s24 plus".
    from backend.model_codes import resolve_model_code

    resolved_hw = resolve_model_code(raw_query, allow_fastboot_codename=False)
    if resolved_hw and resolved_hw.source in {
        "apple_product_type",
        "apple_hardware_model",
        "apple_recovery_cpid",
        "apple_a_number",
        "samsung_sm_code",
        "android_oem_code",
    }:
        remaining = normalize_text(resolved_hw.full_name)

    ipad_code_matches = ipad_codes(raw_query)
    tablet_query = bool(ipad_code_matches or re.search(r"\bipad\b", remaining))
    ipad = None
    ipad_code = ""
    query_issue = ""
    if tablet_query:
        ipad = identify_ipad(raw_query)
        if not ipad and resolved_hw and not ipad_code_matches:
            ipad = identify_ipad(resolved_hw.full_name)
        if not ipad:
            query_issue = "Précisez le modèle d’iPad, sa génération ou son numéro Axxxx."
        elif part_category == "ecran":
            part_category = "dalle_ipad" if ipad.separate_display else "bloc_ipad"
        elif not ipad.separate_display and part_category in {"vitre_tactile", "dalle_ipad"}:
            query_issue = "Écran laminé sur cet iPad. Sélectionnez Bloc écran complet pour le remplacement standard."
        if ipad:
            remaining = normalize_text(ipad.name)
            if len(set(ipad_code_matches)) == 1:
                ipad_code = ipad_code_matches[0]
    elif part_category in IPAD_DISPLAY_PARTS:
        part_category = "ecran"

    # 2. Extract model tokens
    tokens = [t for t in remaining.split() if t and t not in STOP_WORDS]

    # Remove redundant generic brand words from strict matching if model line is explicit
    # e.g., "samsung galaxy s22 ultra" -> keep "s22", "ultra" as core tokens (brand optional in supplier titles)
    core_tokens = _core_model_tokens(tokens)

    phrase = " ".join(core_tokens)
    present_variants = VARIANT_MODIFIERS.intersection(_IPHONE_SE_ALIASES.get(phrase, phrase).split())
    forbidden_variants = set(VARIANT_MODIFIERS) - present_variants
    if "pro" in present_variants and "max" not in present_variants:
        forbidden_variants.add("max")

    device_model = " ".join(tokens).strip() or norm
    if ipad:
        device_model = f"{ipad.name} {ipad_code}".rstrip()
    model_phrase = phrase or device_model
    cache_model = normalize_text(device_model)
    if cache_model.startswith("galaxy "):
        cache_model = "samsung " + cache_model
    elif cache_model.startswith("apple iphone "):
        cache_model = cache_model.removeprefix("apple ")
    query_key = f"{part_category}:{cache_model}"

    part_search_word = {
        "ecran": "ecran",
        "vitre_tactile": "tactile",
        "dalle_ipad": "lcd",
        "bloc_ipad": "ecran",
        "batterie": "batterie",
        "connecteur": "connecteur charge",
        "vitre_arriere": "vitre arriere",
        "camera": "camera",
        "autre": "",
    }[part_category]
    search_terms = f"{part_search_word} {ipad.search_name if ipad else device_model}".strip()

    return ParsedQuery(
        raw_query=raw_query.strip(),
        normalized=norm,
        query_key=query_key,
        part_category=part_category,
        part_label=PART_LABELS_FR[part_category],
        device_model=device_model,
        model_tokens=core_tokens,
        model_phrase=model_phrase,
        required_variants=present_variants,
        forbidden_variants=forbidden_variants,
        search_terms=search_terms,
        ipad_model=ipad,
        ipad_code=ipad_code,
        query_issue=query_issue,
    )


def _shared_model_list_matches(title: str, model_phrase: str) -> bool:
    if "(" in title:
        title = _PAREN_MODEL_CODE.sub("", title)
    segments = _MODEL_LIST_SEPARATOR.split(title)
    if len(segments) < 2:
        return False

    requested = _IPHONE_SE_ALIASES.get(model_phrase, model_phrase)
    model_title = " / ".join(normalize_text(segment) for segment in segments)
    for phrase in MARKETING_VARIANT_PHRASES:
        model_title = model_title.replace(phrase, " ")
    model_title = " ".join(model_title.split())

    for group in _MODEL_LIST.finditer(model_title):
        family: list[str] = []
        previous_model = ""
        for entry in group[0].split(" / "):
            if entry in {"4g", "5g"}:
                # Galaxy A52 4G/5G abbreviates the second entry to its network suffix.
                if not previous_model.endswith((" 4g", " 5g")):
                    continue
                model = f"{previous_model.rsplit(' ', 1)[0]} {entry}"
            else:
                match = _LISTED_MODEL.fullmatch(entry)
                if match is None:
                    continue
                if match["family"]:
                    family = match["family"].split()
                model = match["model"]
            previous_model = model
            listed = " ".join(_core_model_tokens([*family, *model.split()]))
            if _IPHONE_SE_ALIASES.get(listed, listed) == requested:
                return True
    return False


_BUNDLED_SEAL = re.compile(
    r"\b(?:(?:avec|inclus|incluse|offert|offerte|fourni|fournie)\s+(?:un\s+|son\s+|le\s+)?"
    r"(?:adhesif|adhesive|joint|sticker)|(?:adhesif|adhesive|joint)\s+"
    r"(?:inclus|incluse|offert|offerte|fourni|fournie|pre\s*pose))\b"
)
_CONSUMABLE_START = re.compile(
    r"^(?:kit|pack|lot|jeu|boite|bande|film|verre|protection|adhesif|adhesive|joint|sticker|autocollant|"
    r"nappe|connecteur|visserie|cadre|chassis|grille)\b"
)


def _ipad_display_part(title: str, model: IpadModel) -> str:
    if re.search(r"^(?:nappe|flex|connecteur|vitre de protection|adhesif|autocollant)\b", title):
        return ""
    without_panel = re.search(r"\b(?:sans (?:lcd|dalle|afficheur)|lcd non inclus|lcd not included)\b", title)
    without_touch = re.search(r"\b(?:sans (?:vitre|tactile|digitizer)|vitre tactile non incluse|"
                              r"(?:lcd|oled|afficheur|dalle) seule?|lcd only)\b", title)
    if without_panel:
        return "vitre_tactile" if re.search(r"\b(?:tactile|digitizer|numeriseur)\b", title) else ""
    if without_touch:
        return "dalle_ipad" if re.search(r"\b(?:lcd|oled|ecran|afficheur|dalle)\b", title) else ""
    if re.search(r"\b(?:bloc ecran|ecran complet|display assembly|screen assembly|lamine)\b", title):
        return "bloc_ipad"
    if re.search(r"\b(?:vitre tactile|tactile|digitizer|numeriseur)\b", title):
        return "bloc_ipad" if re.search(r"\b(?:lcd|oled|afficheur|dalle)\b", title) else "vitre_tactile"
    if re.search(r"\b(?:lcd|dalle|afficheur)\b", title) and model.separate_display:
        return "dalle_ipad"
    if not model.separate_display and re.search(r"\b(?:ecran|screen|display)\b", title):
        return "bloc_ipad"
    return ""


# Only manufacturer part numbers can be shared across shops. Never send
# arbitrary SKUs, barcodes, supplier URLs or account-specific data.
_OEM_REF = re.compile(r"\b(GH\d{2}-[0-9A-Z]{4,8}|56[0-9]{5}[0-9A-Z]{4}[0-9]{2}|661-\d{4,6}|EB-[A-Z0-9]{6,12})\b", re.I)


def manufacturer_refs(title: str, sku: str = "") -> set[str]:
    codes = {code.upper() for code in _OEM_REF.findall(title)}
    if _OEM_REF.fullmatch(sku or ""):
        codes.add(sku.upper())
    return codes


def title_matches_query(title: str, parsed: ParsedQuery, *, matched_ref: str = "", sku: str = "") -> bool:
    """Verify the part category and match an exact model, including explicit compatibility lists."""
    norm_title = normalize_text(title)
    if not norm_title or not parsed.has_device_model:
        return False

    ref = matched_ref or parsed.lookup_ref
    if ref and ref not in manufacturer_refs(title, sku):
        return False

    # 1. Reject accessory / unrelated part noise
    # Adhesives/joints/stickers are ALWAYS rejected unless explicitly described as an included bonus
    # (e.g. "Ecran Complet OLED avec adhésif offert"), NEVER when the product itself is an adhesive kit!
    part_title = norm_title
    if parsed.part_category == "vitre_arriere":
        part_title = part_title.replace("cache batterie", "cache arriere")
    elif parsed.part_category == "ecran" or parsed.part_category in IPAD_DISPLAY_PARTS:
        part_title = part_title.replace("sans batterie", "").replace("without battery", "")
    noise_category = "ecran" if parsed.part_category in IPAD_DISPLAY_PARTS else parsed.part_category
    bundled_ipad_seal = parsed.part_category in IPAD_DISPLAY_PARTS and re.search(
        r"\+\s*(?:adh[eé]sif|autocollant|sticker|joint)\b", title, re.IGNORECASE,
    )
    for noise in ACCESSORY_NOISE.get(noise_category, []):
        if parsed.part_category == "vitre_tactile" and noise == "vitre tactile seule":
            continue
        if noise in part_title:
            seal = noise in ("adhesif", "adhesive", "sticker", "joint noir", "joint ")
            if (
                (seal or noise == "autocollant" and bundled_ipad_seal)
                and not _CONSUMABLE_START.match(norm_title)
                and (_BUNDLED_SEAL.search(norm_title) or bundled_ipad_seal)
            ):
                continue
            return False

    # 2. Check part category keyword presence
    if parsed.part_category in IPAD_DISPLAY_PARTS:
        if not parsed.ipad_model or _ipad_display_part(part_title, parsed.ipad_model) != parsed.part_category:
            return False
    elif parsed.part_category == "ecran":
        if re.match(r"^(?:nappe|flex cable|cable flex)\b", norm_title):
            return False
        if not any(
            k in norm_title
            for k in ("ecran", "afficheur", "vitre tactile", "lcd", "oled", "incell", "amoled", "screen", "display", "bloc avant")
        ):
            return False
    elif parsed.part_category == "batterie":
        if not any(k in norm_title for k in ("batterie", "battery", "accu")):
            return False
    elif parsed.part_category == "connecteur":
        if not any(
            k in norm_title
            for k in ("connecteur", "port de charge", "nappe de charge", "nappe charge", "charging port", "charge port", "dock charge", "dock de charge", "dock connector", "usb port", "port usb", "flex lightning")
        ):
            return False
    elif parsed.part_category == "vitre_arriere":
        if not any(
            k in norm_title
            for k in (
                "vitre arriere",
                "cache batterie",
                "cache arriere",
                "back glass",
                "backglass",
                "back cover",
                "rear glass",
                "battery cover",
                "chassis",
                "facade arriere",
            )
        ):
            return False
    elif parsed.part_category == "camera":
        if not any(k in norm_title for k in ("camera", "lentille", "photo")):
            return False

    requested = _IPHONE_SE_ALIASES.get(parsed.model_phrase, parsed.model_phrase)
    cleaned = norm_title
    if _EXCLUSION.search(title):
        for clause in _EXCLUSION.finditer(title):
            excluded = normalize_text(clause[1])
            if parsed.ipad_model and ipad_title_matches(clause[1], parsed.ipad_model, parsed.ipad_code):
                return False
            # A bare modifier in "sauf Pro" qualifies this model family.
            if requested.endswith(" " + excluded) or _shared_model_list_matches(clause[1], requested):
                return False
            if (f" {requested} " in f" {excluded} "
                    and parsed.forbidden_variants.isdisjoint(excluded.split())):
                return False
        title = _EXCLUSION.sub(" ", title)
        cleaned = normalize_text(title)
    for phrase in MARKETING_VARIANT_PHRASES:
        if phrase in cleaned:
            cleaned = " ".join(cleaned.replace(phrase, " ").split())

    if requested.startswith("iphone se") and "iphone se" in cleaned:
        cleaned = _SE_GENERATION.sub(lambda m: _IPHONE_SE_ALIASES[m[0]], cleaned)
    if requested.startswith("xiaomi ") and "mi " in cleaned:
        cleaned = re.sub(r"\bmi (?=\d)", "xiaomi ", cleaned)

    if parsed.ipad_model:
        return ipad_title_matches(title, parsed.ipad_model, parsed.ipad_code)

    if f" {requested} " in f" {cleaned} " and parsed.forbidden_variants.isdisjoint(cleaned.split()):
        # Some Galaxy and Oppo names overlap (e.g. A15). Bare Samsung codes
        # are common, but an explicitly named different family owns its model.
        if not (parsed.device_model.startswith(("galaxy ", "samsung ")) and _OTHER_FAMILY_MODEL.search(cleaned)):
            return True
        if re.search(rf"\b(?:samsung(?: galaxy)?|galaxy) {re.escape(requested)}\b", cleaned):
            return True
    if _shared_model_list_matches(title, requested):
        return True
    if not ref or _EXCLUSION.search(title) or not parsed.forbidden_variants.isdisjoint(cleaned.split()):
        return False
    # A confirmed MPN can fill in an omitted network suffix or a model-less
    # listing. A contradictory model, network or accessory is never rescued.
    short = re.sub(r" [45]g$", "", requested)
    if short != requested and not re.search(r"\b[45]g\b", cleaned) and f" {short} " in f" {cleaned} ":
        return True
    return not re.search(r"\d", _OEM_REF.sub("", title)) and not re.search(
        r"\b(?:iphone|galaxy|redmi|poco|ipad|pixel|samsung|xiaomi|huawei|oppo)\b", cleaned
    )


def _samsung_pa(title: str, normalized: str) -> bool:
    """Samsung Post Assembled screens carry the (PA) suffix at Utopya."""
    return bool(re.search(r"\(\s*PA\s*\)", title, re.I) and re.search(r"\b(?:galaxy|samsung)\b", normalized))


def screen_offer_title(title: str, url: str, sku: str) -> str:
    """Recover official screen references omitted from listing titles."""
    try:
        product = urlsplit(url or "")
    except ValueError:
        product = urlsplit("")
    # Verified manufacturer reference from the product sheet, also for old listings without a SKU.
    reference = re.fullmatch(r"(GH82-[A-Z0-9]{4,8})(?:-PA)?", str(sku or "").strip(), re.I)
    if reference and not re.search(
        r"\b(?:compatible|incell|in cell|tft|ltps|copie|soft oled|hard oled|relife|recond\w*|pulled|refurb\w*)\b",
        normalize_text(title),
    ):
        ref = reference[1].upper()
    elif (product.hostname in ("www.utopya.fr", "utopya.fr")
          and product.path == "/ecran-complet-galaxy-s26-ultra-s948-sans-chassis.html"):
        ref = "GH82-38875A"
    else:
        return title
    if ref not in title.upper():
        title += f" {ref}"
    if not re.search(r"\bservice[\s-]*pack\b", title, re.I):
        title += " (Service Pack)"
    return title


def _panel_description(norm: str) -> str:
    """Keep 'compatible' on the frame separate from the grade of an explicitly original panel."""
    if "chassis compatible" in norm and re.search(
        r"\b(?:original assembled|original assemble|origine neuf|dalle d origine|ecran (?:tactile )?original)\b", norm,
    ):
        return re.sub(r"\bchassis compatible\b", "chassis", norm)
    return norm


def marketing_comparison(norm: str) -> bool:
    """A claim of equivalence or compatibility does not certify the part's origin."""
    return bool(re.search(
        r"\b(?:identique|similaire|equivalente?|comparable|proche|compatible) (?:a |de |avec )?"
        r"(?:(?:l |la |un |une )?(?:ecran |dalle |piece )?(?:d )?)?(?:originale?|origine)\b|"
        r"\b(?:comme l original|qualite originale? equivalent\w*|non originale?|non d origine)\b", norm,
    ))


def classify_quality(title: str, part_category: str) -> tuple[str, str]:
    """Classify a supplier product title into a normalized (quality_tier, quality_label)."""
    t = normalize_text(title)
    meta_group = QUALITY_META.get(part_category, QUALITY_META["default"])

    if part_category in IPAD_DISPLAY_PARTS:
        if re.search(r"\b(?:relife|new life|reconditionne|pulled|demonte|refurb)\b", t):
            tier = "original_recond"
        elif re.search(r"\b(?:origine|original|service pack|officiel)\b", t) and not re.search(
            r"\b(?:compatible|format original|bolt)\b", t
        ):
            tier = "original"
        else:
            tier = "compatible"
        return tier, str(meta_group[tier]["label"])

    if part_category == "ecran":
        if marketing_comparison(t):
            if re.search(r"\b(?:soft oled|hard oled|oled flexible|oled rigide)\b", t):
                tier = "oled_compatible"
            elif re.search(r"\b(?:in cell|incell|tft|ltps)\b", t):
                tier = "premier_prix"
            else:
                tier = "a_verifier"
            return tier, str(meta_group[tier]["label"])
        # 1. Original reconditioned / ReLife / Pulled / Refurb / PIEC (check BEFORE Service Pack!)
        if re.search(r"\b(?:piec|fog|rnw)\b", t) or any(
            k in t
            for k in (
                "relife",
                "reconditionne",
                "recondition",
                "recond",
                "pulled",
                "demonte",
                "demonter",
                "refurb",
                "vitre changee",
            )
        ):
            tier = "original_recond"
            return tier, str(meta_group[tier]["label"])

        # 2. Official Service Pack / Manufacturer Original
        manufacturer_ref = re.search(r"\bgh82 [a-z0-9]{4,8}\b", t) and not re.search(
            r"\b(?:compatible|incell|in cell|tft|ltps|copie|soft oled|hard oled)\b", t,
        )
        if manufacturer_ref or _samsung_pa(title, t) or re.search(r"\bservice\s*pack\b", t) or any(
            k in t
            for k in (
                "officiel",
                "apple original",
                "original apple",
                "samsung original",
                "original samsung",
                "origine constructeur",
                "origine officielle",
                "genuine",
            )
        ):
            tier = "original"
            return tier, str(meta_group[tier]["label"])

        # 3. Entry-level LCD / Incell / TFT / LTPS (check BEFORE "prime" or "format original"!)
        if any(
            k in t
            for k in (
                "incell",
                "in cell",
                "tft",
                "ltps",
                "spark",
                "ibright",
                "desh marque",
                "hd+",
                "fhd incell",
                "cof incell",
                "premier prix",
                "eco lcd",
                "jk fhd",
                "jk incell",
                "zy incell",
                "rj incell",
            )
        ):
            tier = "premier_prix"
            return tier, str(meta_group[tier]["label"])

        # 4. Pure "OLED Original" without compatible/soft/hard/format original markers
        t_clean_orig = _panel_description(
            t.replace("format original", "").replace("same as original", "").replace("comme original", "")
        )
        has_compatible_oled_brand = any(
            k in t_clean_orig
            for k in (
                "soft oled",
                "hard oled",
                "dd oled",
                "kelai",
                "bolt",
                "alcalian",
                "gx",
                "hx",
                "zy oled",
                "jk oled",
                "prime",
                "compatible",
                "aftermarket",
                "copie",
                "generique",
            )
        )
        if ("original" in t_clean_orig or "origine" in t_clean_orig) and not has_compatible_oled_brand:
            tier = "original"
            return tier, str(meta_group[tier]["label"])

        # 5. Compatible OLED (Soft / Hard OLED / AMOLED / DD / KELAI / BOLT / Alcalian / GX / HX)
        if any(
            k in t
            for k in (
                "soft oled",
                "hard oled",
                "oled",
                "amoled",
                "kelai",
                "bolt",
                "alcalian",
                "dd oled",
                "gx",
                "hx",
            )
        ):
            tier = "oled_compatible"
            return tier, str(meta_group[tier]["label"])

        # OEM, Premium and an unqualified screen title do not establish LCD technology.
        tier = "premier_prix" if re.search(r"\blcd\b", t) and "oem" not in t else "a_verifier"
        return tier, str(meta_group[tier]["label"])

    if part_category == "batterie":
        if any(
            k in t
            for k in (
                "service pack",
                "officiel",
                "gh82",
                "gh43",
                "original",
                "origine",
                "oem",
                "diagnostic",
            )
        ) and "original capacity" not in t:
            tier = "original"
            return tier, str(meta_group[tier]["label"])

        if any(
            k in t
            for k in (
                "eco fix",
                "sans message",
                "aucun pop up",
                "no pop",
                "haute capacite",
                "high capacity",
                "high mah",
                "130",
                "zero cycle",
                "ti chip",
                "bms",
            )
        ):
            tier = "sans_message"
            return tier, str(meta_group[tier]["label"])

        tier = "compatible"
        return tier, str(meta_group[tier]["label"])

    # Default for connecteur / vitre_arriere / camera / autre
    if any(
        k in t
        for k in ("service pack", "original", "origine", "officiel", "pulled", "gh82", "gh96", "oem")
    ):
        tier = "original"
    else:
        tier = "compatible"
    return tier, str(meta_group[tier]["label"])


def get_quality_meta(part_category: str, quality_tier: str) -> dict[str, str | int]:
    group = QUALITY_META.get(part_category, QUALITY_META["default"])
    if quality_tier in group:
        return group[quality_tier]
    fallback_group = QUALITY_META["default"]
    return fallback_group.get(
        quality_tier,
        {
            "label": quality_tier.replace("_", " ").title(),
            "short": quality_tier.replace("_", " ").title(),
            "badge": "Standard",
            "description": "",
            "rank": 99,
        },
    )


# Wholesale screen & spare-part manufacturer/line markers (checked in priority order)
_PART_BRAND_PATTERNS: list[tuple[str, str]] = [
    (r"\bservice\s*pack\b", "Service Pack"),
    (r"\brelife\b", "ReLife"),
    (r"\bkelai\b", "KELAI"),
    (r"\bbolt\b", "BOLT"),
    (r"\bspark\b", "SPARK"),
    (r"\balcalian\b", "Alcalian"),
    (r"\bibright\b", "iBright"),
    (r"\boptimum\b", "Optimum"),
    (r"\bdesh\s*marque\b", "DESH"),
    (r"\beco\s*fix\b", "ECO Fix"),
    (r"\beco\s*ti\b", "ECO Ti"),
    (r"\bmoshi\s*plus\b.*\bjk\b|\bmoshi\b.*\bjk\b", "Moshi Plus (JK)"),
    (r"\bmoshi\s*plus\b", "Moshi Plus"),
    (r"\bmoshi\b", "Moshi"),
    (r"\bjk\b", "JK"),
    (r"\bzy\b", "ZY"),
    (r"\bgx\b", "GX"),
    (r"\brj\b", "RJ"),
    (r"\bdd\b", "DD"),
    (r"\bhex\b", "HEX"),
    (r"\bfog\b", "FOG"),
    (r"\bapm\b", "APM"),
    (r"\bboe\b", "BOE"),
    (r"\btianma\b", "Tianma"),
    (r"\bjdi\b", "JDI"),
    (r"\bsharp\b", "Sharp"),
    (r"\blg\s+display\b|\blgd\b", "LG Display"),
    (r"\bauo\b", "AUO"),
    (r"\bcsot\b", "CSOT"),
    (r"\bvisionox\b", "Visionox"),
    (r"\bnohon\b", "Nohon"),
    (r"\bdeji\b", "Deji"),
    (r"\bpisen\b", "Pisen"),
    (r"\bmobilife\b", "Mobilife"),
    (r"\bampsentrix\b", "AmpSentrix"),
    (r"\baq7\b", "AQ7"),
    (r"\bfx5\b", "FX5"),
    (r"\bfx7\b", "FX7"),
    (r"\byq\b", "YQ"),
    (r"\bek\b", "EK"),
    (r"\bti\s*(?:ic|chip)\b|\(\s*ti\s*\)", "TI"),
    (r"\bprime\b", "Prime"),
    (r"\bpiec\b", "PIEC"),
    (r"\bpulled\b", "Origine Pulled"),
    (r"\bcof\b", "COF"),
    (r"\boem\b", "OEM"),
    (r"\bapple\s+officiel\b|\boriginal\s+apple\b|\bapple\s+original\b", "Apple Origine"),
    (r"\bsamsung\s+original\b|\boriginal\s+samsung\b", "Samsung Origine"),
]

# Tokens inside (...) or after "|" that are specs/colors/models/regions — NOT a part manufacturer brand
_NON_BRAND_TOKENS: set[str] = {
    # Colors (FR & EN)
    "noir", "noire", "black", "blanc", "blanche", "white", "bleu", "bleue", "blue",
    "vert", "verte", "green", "rouge", "red", "gris", "gray", "grey", "argent", "silver",
    "or", "gold", "violet", "purple", "jaune", "yellow", "rose", "pink", "orange",
    "titane", "titanium", "lavender", "lavande", "cream", "creme", "graphite", "beige",
    "mint", "menthe", "lime", "coral", "corail", "navy", "cyan", "phantom", "mystic",
    "obsidian", "obsidienne", "snow", "neige", "hazel", "porcelain", "porcelaine",
    "cobalt", "amber", "ambre", "midnight", "minuit", "starlight", "sierra", "alpine",
    "natural", "naturel", "desert", "bronze", "burgundy", "bordeaux", "icy", "ice",
    "indigo", "turquoise", "olive", "marron", "brown", "champagne", "cuivre", "copper",
    # Phone / tablet OEMs (already represented by the device itself, not a third-party screen brand)
    "apple", "samsung", "galaxy", "xiaomi", "redmi", "poco", "google", "pixel",
    "honor", "huawei", "oppo", "motorola", "moto", "oneplus", "sony", "nokia",
    "realme", "vivo", "lenovo", "infinix", "tecno", "itel", "asus", "nothing", "wiko",
    "macbook", "ipad", "iphone", "watch", "tab",
    # Technical specs / grades / connectors / regions
    "incell", "fhd", "fhd incell", "fhd1080p", "hd", "ltps", "oled", "soft oled",
    "hard oled", "amoled", "lcd", "tft", "ips", "ic", "ic removable", "sans ic",
    "avec ic", "sans chassis", "avec chassis", "assembled", "small flex", "big flex",
    "5g", "4g", "wifi", "wi fi", "120hz", "90hz", "60hz", "outils", "grade a", "grade b",
    "format original", "diagnostic", "pa", "desh gsm", "ecran", "complet", "tactile",
    "batterie", "original", "origine", "compatible", "neuf", "promo", "standard",
    "eu", "eu version", "us version", "cn version", "global", "global version",
    "international", "version eu", "version globale", "ce", "grand", "petit", "big", "small",
}

# Official manufacturer / supplier part-number regexes (Samsung GH82-..., EB-..., Xiaomi BN/BM/BP..., Desh DS..., Apple APN, EAN-13)
_PART_REF_REGEXES: list[re.Pattern[str]] = [
    _OEM_REF,
    re.compile(r"\b(HB\d{6}[A-Z0-9]{2,4})\b", re.IGNORECASE),
    re.compile(r"\b(B[MNPT][0-9][A-Z0-9]{1,3})\b"),  # Xiaomi battery codes: BN5H, BM5V, BP5E, BT-RN15
    re.compile(r"\b(SM-[A-Z]\d{3}[A-Z0-9]?)\b", re.IGNORECASE),
    re.compile(r"\b(DS\d{4,7})\b", re.IGNORECASE),
    re.compile(r"\b(A\d{4})\b"),
    re.compile(r"\b(3\d{12})\b"),  # French EAN-13 barcode (e.g. Tout-Pour-Phone)
]

# Detect OEM/device model codes inside parentheses or pipes so they are NEVER flagged as unfamiliar part brands
_MODEL_CODE_RE = re.compile(
    r"^(?:"
    r"\d{4}"                                                           # Year (2024, 2025, 2026)
    r"|\d{1,3}[a-z]{1,2}"                                              # 10S, 13C, 14T, 5G
    r"|[a-z0-9]{2,5}-[a-z0-9]{2,5}"                                    # HEY3-W00, GDI-W09, XT2601-2, BT-RN15
    r"|(?:sm[\s-]?)?[a-z]{1,4}\d{1,5}[a-z0-9]{0,5}(?:-[a-z0-9]{1,5})?"  # S926B, A155F, BN5H, BM5V, CPH2565, HB556794EIW
    r"|\d{4}[a-z0-9]{4,10}"                                            # 2405CRPFDC, 23117RA68G
    r"|[a-z]{1,2}\d{1,3}\s*(?:pro|plus|max|ultra|power|lite|fe|air|mini|neo|5g|4g)"  # G17 POWER, S22 Plus
    r"|\d{2,4}\s*(?:pro|plus|max|ultra|lite|5g|4g)"                    # 600 PRO
    r")$",
    re.IGNORECASE,
)


def _looks_like_device_or_code(raw_segment: str) -> bool:
    """Return True if a candidate segment is a model code, device variant, color, or spec (not a part brand)."""
    # Strip invisible bidi/control marks (e.g. U+200E LRM found in DeshGSM titles like '‎ELN2-W29')
    cleaned = re.sub(r"[\u200e\u200f\u202a-\u202e\ufeff]", "", raw_segment or "").strip()
    cleaned = cleaned.strip("()[] ")
    norm_c = normalize_text(cleaned)
    if not norm_c or len(norm_c) < 2 or len(norm_c) > 22:
        return True
    if norm_c in _NON_BRAND_TOKENS:
        return True

    # Comma- or slash-separated lists of model codes, e.g. "(A155F, A156B)" or "(A1309, A1297)" or "4G/5G"
    parts = [p.strip() for p in re.split(r"[,/]", cleaned) if p.strip()]
    if len(parts) >= 2 and all(
        _MODEL_CODE_RE.match(p) or normalize_text(p) in _NON_BRAND_TOKENS for p in parts
    ):
        return True

    if _MODEL_CODE_RE.match(cleaned) or _MODEL_CODE_RE.match(norm_c):
        return True

    # Reject multi-word phrases, measurements, or device/spec keywords
    words = norm_c.split()
    if len(words) > 2:
        return True
    if all(w in _NON_BRAND_TOKENS for w in words):
        return True
    # Any phone brand prefix followed by a model (e.g. "OPPO F27", "POCO C65", "MOTO G17", "REDMI 15")
    if len(words) == 2 and words[0] in {
        "iphone", "ipad", "galaxy", "samsung", "xiaomi", "redmi", "poco",
        "oppo", "honor", "huawei", "moto", "motorola", "pixel", "google",
        "oneplus", "realme", "vivo", "nokia", "sony", "lenovo", "infinix",
    }:
        return True
    if re.search(r"\d+\s*(?:mah|hz|gb|go|mm|an|ans|w|pin|pouce|pouces|inch|p)$", norm_c):
        return True
    if any(
        skip in norm_c
        for skip in (
            "chassis", "removable", "garantie", "casse", "original", "origine",
            "recond", "incell", "oled", "ltps", "hd", "assembled", "grade",
            "titane", "noir", "blanc", "gris", "bleu", "vert", "violet", "argent",
            "sans ", "avec ", "pour ", "capacite", "message", "outils", "boite",
            "version", "pouce", "inch", "flex", "compatib", "digonas", "popup", "pop up",
        )
    ):
        return True
    return False


def _extract_unfamiliar_brand(title: str) -> str:
    """Detect an explicit but unrecognized brand name inside '(BRAND)' or '| BRAND' markers."""
    candidates: list[str] = []
    # Check pipe-separated trailing segments (e.g. "Ecran iPhone 14 - INCELL | XYZTECH")
    if "|" in title:
        for seg in title.split("|")[1:]:
            candidates.append(seg.strip())
    # Check parenthesized tags (e.g. "Ecran Complet iPhone 14 (XYZTECH)")
    for m in re.finditer(r"\(([^()]{2,26})\)", title):
        candidates.append(m.group(1).strip())

    for raw in candidates:
        cleaned = re.sub(r"[\u200e\u200f\u202a-\u202e\ufeff]", "", raw).strip()
        if _looks_like_device_or_code(cleaned):
            continue
        return cleaned
    return ""


def _detect_oem_origin_brand(norm: str) -> str:
    """Infer OEM brand label ('Apple Origine', 'Samsung Origine', ...) when title explicitly states Original/Origine."""
    if any(k in norm for k in ("iphone", "ipad", "apple", "macbook")):
        return "Apple Origine"
    if any(k in norm for k in ("samsung", "galaxy", "sm s", "sm a", "sm f", "sm g")):
        return "Samsung Origine"
    if any(k in norm for k in ("xiaomi", "redmi", "poco")):
        return "Xiaomi Origine"
    if any(k in norm for k in ("pixel", "google")):
        return "Google Origine"
    if "honor" in norm:
        return "Honor Origine"
    if "huawei" in norm:
        return "Huawei Origine"
    if any(k in norm for k in ("motorola", "moto ")):
        return "Motorola Origine"
    if "oppo" in norm:
        return "Oppo Origine"
    if "oneplus" in norm:
        return "OnePlus Origine"
    if "realme" in norm:
        return "Realme Origine"
    if "vivo" in norm:
        return "Vivo Origine"
    if "lenovo" in norm:
        return "Lenovo Origine"
    return "Origine Constructeur"


def classify_part_brand(title: str) -> tuple[str, bool]:
    """Return (brand_label, is_known_brand) for a supplier product title.

    - Known brands / official lines -> (e.g. 'ZY', 'JK', 'Service Pack', 'ReLife', 'BOLT'), True
    - Explicit but unrecognized brand -> (e.g. 'XYZTech'), False  (alerts technician to inspect!)
    - No brand stated -> ('Non précisée'), False
    """
    raw_title = re.sub(r"[\u200e\u200f\u202a-\u202e\ufeff]", "", title or "")
    norm = normalize_text(raw_title)
    for pat, label in _PART_BRAND_PATTERNS:
        if re.search(pat, norm):
            return label, True

    # Utopya marks Samsung Service Pack screens with "(PA)" + model code (S926B/S928B/A546B...)
    if _samsung_pa(raw_title, norm):
        return "Service Pack", True

    # Renew / refurbished / pulled originals (including "(Rnw)" on DeshGSM)
    if any(k in norm for k in ("recondition", "refurb", "demont", "demonter")) or re.search(r"\brnw\b|\brenew\b", norm):
        return "Origine Recond.", True
    if "officiel" in norm:
        return _detect_oem_origin_brand(norm), True

    # Explicit "Original" / "Origine" part (ONLY when not an aftermarket screen/battery using "format original" / "original capacity")
    is_aftermarket_phrase = any(
        k in norm
        for k in (
            "format original", "taille originale", "original capacit", "capacite original",
            "incell", "soft oled", "hard oled", "tft", "compatible", "copie", "generique",
        )
    )
    if not is_aftermarket_phrase and (
        re.search(r"\b(?:original|origine)\b", norm) or "digonas" in norm
    ):
        return _detect_oem_origin_brand(norm), True

    unfamiliar = _extract_unfamiliar_brand(raw_title)
    if unfamiliar:
        return unfamiliar, False

    return "Non précisée", False


def has_compatible_frame(title: str) -> bool:
    return "chassis compatible" in normalize_text(title)


def extract_part_specs(title: str) -> str:
    """Extract concise technical panel/part specs from a supplier title (e.g. 'FHD Incell · 120Hz', 'Soft OLED · Avec châssis')."""
    norm = normalize_text(title or "")
    specs: list[str] = []

    # 1. Screen technology / grade (most specific first)
    if re.search(r"\bfhd\s*incell\b|\bfhd1080p\b.*\bincell\b|\bincell\b.*\bfhd\b", norm):
        specs.append("FHD Incell")
    elif "incell" in norm:
        specs.append("Incell")
    elif "soft oled" in norm:
        specs.append("Soft OLED")
    elif "hard oled" in norm:
        specs.append("Hard OLED")
    elif "amoled" in norm:
        specs.append("AMOLED")
    elif "oled" in norm:
        specs.append("OLED")
    elif "ltps" in norm:
        specs.append("LTPS")
    elif "tft" in norm:
        specs.append("TFT")

    # 2. Refresh rate (120Hz / 90Hz)
    hz_m = re.search(r"\b(120|90|144)\s*hz\b", norm)
    if hz_m:
        specs.append(f"{hz_m.group(1)} Hz")

    # 3. Important assembly / IC cues (keep concise: max 3 pills combined)
    if len(specs) < 3:
        if has_compatible_frame(title):
            specs.append("Châssis compatible")
        elif "avec ic" in norm or "ic removable" in norm or "support ic" in norm:
            specs.append("Avec IC")
        elif "sans ic" in norm:
            specs.append("Sans IC")
        elif "avec chassis" in norm:
            specs.append("Avec châssis")
        elif "sans chassis" in norm:
            specs.append("Sans châssis")
        elif "diagnostic" in norm or "digonas" in norm:
            specs.append("Diagnostic")
        elif "sans pop" in norm or "sans message" in norm:
            specs.append("Sans pop-up")

    return " · ".join(specs[:3])


def extract_part_metadata(
    title: str,
    sku: str = "",
    url: str = "",
) -> tuple[str, str]:
    """Return (part_brand, part_ref) for a supplier product offer.

    - part_brand: known brand or detected unfamiliar brand ('' if unstated)
    - part_ref: official OEM part code (e.g. 'GH82-27485A', 'EB-BS908ABY', 'DS09323') or supplier SKU/ID
    """
    brand_label, _known = classify_part_brand(title)
    part_brand = "" if brand_label == "Non précisée" else brand_label

    # Extract explicit OEM part number from title first, then clean supplier SKU, then URL ID
    part_ref = ""
    for rx in _PART_REF_REGEXES:
        m = rx.search(title or "")
        if m:
            part_ref = m.group(1).upper()
            break

    clean_sku = (sku or "").strip()
    if not part_ref and clean_sku:
        part_ref = clean_sku[:24]

    if not part_ref and url:
        # Check EAN-13 or numeric product ID in URL (e.g. /24109-ecran-...-3663484236562.html or ?id=1234)
        ean_m = re.search(r"-(\d{13})\.html", url)
        if ean_m:
            part_ref = ean_m.group(1)
        else:
            id_m = re.search(r"(?:/|[?&]id=|-)(\d{4,10})(?:\.html|[-/&]|$)", url)
            if id_m:
                part_ref = id_m.group(1)

    return part_brand, part_ref


