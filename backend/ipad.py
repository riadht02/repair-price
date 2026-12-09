"""iPad model identification and workshop display-part compatibility."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from unicodedata import normalize


@dataclass(frozen=True)
class IpadModel:
    family: str
    generation: int
    year: int
    size: str
    codes: str
    chip: str = ""

    @property
    def separate_display(self) -> bool:
        return (not self.family or self.family == "air" and self.generation == 1
                or self.family == "mini" and self.generation <= 3)

    @property
    def search_name(self) -> str:
        prefix = f"iPad {self.family.capitalize()}" if self.family else "iPad"
        if self.family == "pro" or self.family == "air" and self.generation >= 6:
            return f"{prefix} {self.size} {self.chip.upper() if self.year >= 2024 else self.year}"
        return f"{prefix} {self.generation}"

    @property
    def name(self) -> str:
        if self.family == "pro" or self.family == "air" and self.generation >= 6:
            revision = self.chip.upper() if self.year >= 2024 else self.year
            return f"iPad {self.family.capitalize()} {self.size} ({revision})"
        if not self.family:
            return f"iPad {self.generation} (A16)" if self.chip else f"iPad {self.generation} ({self.year})"
        return self.search_name


# Model numbers and years: https://support.apple.com/en-us/108043
# The first A-number in each group is the Wi-Fi model.
IPADS = (
    IpadModel("", 11, 2025, "10.9", "A3354 A3355 A3356", "a16"),
    IpadModel("", 10, 2022, "10.9", "A2696 A2757 A2777 A3162"),
    IpadModel("", 9, 2021, "10.2", "A2602 A2604 A2603 A2605"),
    IpadModel("", 8, 2020, "10.2", "A2270 A2428 A2429 A2430"),
    IpadModel("", 7, 2019, "10.2", "A2197 A2200 A2198"),
    IpadModel("", 6, 2018, "9.7", "A1893 A1954"),
    IpadModel("", 5, 2017, "9.7", "A1822 A1823"),
    IpadModel("", 4, 2012, "9.7", "A1458 A1459 A1460"),
    IpadModel("", 3, 2012, "9.7", "A1416 A1430 A1403"),
    IpadModel("", 2, 2011, "9.7", "A1395 A1396 A1397"),
    IpadModel("", 1, 2010, "9.7", "A1219 A1337"),
    IpadModel("air", 8, 2026, "11", "A3459 A3460 A3463", "m4"),
    IpadModel("air", 8, 2026, "13", "A3461 A3462 A3464", "m4"),
    IpadModel("air", 7, 2025, "11", "A3266 A3267 A3270", "m3"),
    IpadModel("air", 7, 2025, "13", "A3268 A3269 A3271", "m3"),
    IpadModel("air", 6, 2024, "11", "A2902 A2903 A2904", "m2"),
    IpadModel("air", 6, 2024, "13", "A2898 A2899 A2900", "m2"),
    IpadModel("air", 5, 2022, "10.9", "A2588 A2589 A2591", "m1"),
    IpadModel("air", 4, 2020, "10.9", "A2316 A2324 A2325 A2072"),
    IpadModel("air", 3, 2019, "10.5", "A2152 A2123 A2153 A2154"),
    IpadModel("air", 2, 2014, "9.7", "A1566 A1567"),
    IpadModel("air", 1, 2013, "9.7", "A1474 A1475 A1476"),
    IpadModel("mini", 8, 2026, "8.5", "A3595 A3596 A3597", "a20 pro"),
    IpadModel("mini", 7, 2024, "8.3", "A2993 A2995 A2996", "a17 pro"),
    IpadModel("mini", 6, 2021, "8.3", "A2567 A2568 A2569"),
    IpadModel("mini", 5, 2019, "7.9", "A2133 A2124 A2126 A2125"),
    IpadModel("mini", 4, 2015, "7.9", "A1538 A1550"),
    IpadModel("mini", 3, 2014, "7.9", "A1599 A1600"),
    IpadModel("mini", 2, 2013, "7.9", "A1489 A1490 A1491"),
    IpadModel("mini", 1, 2012, "7.9", "A1432 A1454 A1455"),
    IpadModel("pro", 6, 2025, "11", "A3357 A3358 A3359", "m5"),
    IpadModel("pro", 2, 2025, "13", "A3360 A3361 A3362", "m5"),
    IpadModel("pro", 5, 2024, "11", "A2836 A2837 A3006", "m4"),
    IpadModel("pro", 1, 2024, "13", "A2925 A2926 A3007", "m4"),
    IpadModel("pro", 4, 2022, "11", "A2759 A2761 A2435 A2762", "m2"),
    IpadModel("pro", 6, 2022, "12.9", "A2436 A2437 A2764 A2766", "m2"),
    IpadModel("pro", 3, 2021, "11", "A2377 A2459 A2301 A2460", "m1"),
    IpadModel("pro", 5, 2021, "12.9", "A2378 A2461 A2379 A2462", "m1"),
    IpadModel("pro", 2, 2020, "11", "A2228 A2068 A2230 A2231"),
    IpadModel("pro", 4, 2020, "12.9", "A2229 A2069 A2232 A2233"),
    IpadModel("pro", 1, 2018, "11", "A1980 A2013 A1934 A1979"),
    IpadModel("pro", 3, 2018, "12.9", "A1876 A2014 A1895 A1983"),
    IpadModel("pro", 2, 2017, "12.9", "A1670 A1671 A1821"),
    IpadModel("pro", 1, 2017, "10.5", "A1701 A1709 A1852"),
    IpadModel("pro", 1, 2016, "9.7", "A1673 A1674 A1675"),
    IpadModel("pro", 1, 2015, "12.9", "A1584 A1652"),
)
IPADS_BY_CODE = {code: model for model in IPADS for code in model.codes.split()}
IPAD_DISPLAY_PARTS = {"vitre_tactile": "Vitre tactile", "dalle_ipad": "Dalle LCD", "bloc_ipad": "Bloc écran complet"}

_A_NUMBER = re.compile(r"\bA\d{4}\b", re.I)
_IPAD = re.compile(r"\bipad\b\s*(?:(air|mini|pro)\b)?")
_YEAR = re.compile(r"\b(20[12]\d)\b")
_SIZE = re.compile(r"\b(\d{1,2}p\d|11|13)\b")
_ORDINAL = r"(?:eme|ere|er|e|th|nd|rd|st)"
_LEADING_GENERATIONS = re.compile(rf"^((?:\d{{1,2}}{_ORDINAL}?\s*/\s*)*\d{{1,2}}{_ORDINAL}?)\b")
_GENERATION = re.compile(rf"\b(\d{{1,2}}){_ORDINAL}\b|\bgen\s+(\d{{1,2}})\b")
_CHIP = re.compile(r"\b(m[1-9]|a16|a17 pro|a20 pro)\b")


def ipad_codes(text: str) -> list[str]:
    return [code for match in _A_NUMBER.finditer(text) if (code := match[0].upper()) in IPADS_BY_CODE]


def _ipad_text(text: str) -> str:
    text = normalize("NFKD", text.lower())
    text = re.sub(r"[\u0300-\u036f]", "", text)
    text = re.sub(r"\bipad(?=\d)|\b(air|mini|pro)(?=\d)", r"\g<0> ", text)
    text = re.sub(r"(?<=/)\s*(air|mini|pro)\b", r" ipad \1", text)
    text = re.sub(r"(?<!\d)(\d{1,2})[.,](\d)\b", r"\1p\2", text)
    return re.sub(r"[^a-z0-9/]+", " ", text).strip()


@lru_cache(maxsize=2048)
def named_ipads(text: str) -> frozenset[IpadModel]:
    """Resolve names and explicit variants in listings such as 'iPad 10/11e Gen'."""
    text = _ipad_text(text)
    found = set()
    names = list(_IPAD.finditer(text))
    for index, name in enumerate(names):
        family = name[1] or ""
        end = names[index + 1].start() if index + 1 < len(names) else len(text)
        tail = text[name.end():end].strip()
        years = {int(year) for year in _YEAR.findall(tail)}
        sizes = {size.replace("p", ".") for size in _SIZE.findall(tail)}
        chips = set(_CHIP.findall(tail))
        generations = {int(first or second) for first, second in _GENERATION.findall(tail)}
        if family != "pro" and not (family == "air" and sizes & {"11", "13"}) and (leading := _LEADING_GENERATIONS.match(tail)):
            generations.update(int(number) for number in re.findall(r"\d+", leading[1]))
        if family in {"", "mini"} or family == "air" and not (sizes & {"11", "13"}):
            sizes.clear()
        candidates = [
            model for model in IPADS if model.family == family
            and (not sizes or model.size in sizes)
            and (not years or model.year in years)
            and (not chips or model.chip in chips)
            and (not generations or model.generation in generations or family == "pro" and bool(years or chips))
        ]
        if family == "air" and not sizes:
            candidates = [model for model in candidates if model.generation < 6]
        if family == "pro" and not sizes and len(candidates) != 1:
            continue
        if generations or years or chips or sizes and len(candidates) == 1:
            found.update(candidates)
    return frozenset(found)


def identify_ipad(text: str) -> IpadModel | None:
    codes = ipad_codes(text)
    models = {IPADS_BY_CODE[code] for code in codes} if codes else named_ipads(text)
    return next(iter(models)) if len(models) == 1 else None


def ipad_title_matches(title: str, model: IpadModel, requested_code: str = "") -> bool:
    codes = ipad_codes(title)
    # Some assemblies are sold separately for Wi-Fi and Cellular versions.
    normalized = _ipad_text(title)
    wifi = bool(re.search(r"\b(?:wifi|wi fi)\b", normalized))
    cellular = bool(re.search(r"\b(?:cellular|cellulaire)\b", normalized))
    if wifi != cellular and (not requested_code or wifi != (requested_code == model.codes.split()[0])):
        return False
    if codes:
        return requested_code in codes if requested_code else any(IPADS_BY_CODE[code] == model for code in codes)
    return model in named_ipads(title)
