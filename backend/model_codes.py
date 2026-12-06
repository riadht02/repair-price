"""Offline hardware model-code resolver for STATION M (Apple, Samsung, Xiaomi, Pixel, Honor, Oppo, Moto, OnePlus).

Maps raw hardware identifiers received over USB (iOS ProductType, Apple Recovery CPID+BDID,
Samsung SM-xxxx, Xiaomi 2311..., Fastboot codenames) or typed manually from SIM trays / back covers
(A3106, SM-S928B, etc.) to exact commercial model names matching STATION M's catalog.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ResolvedModel:
    brand: str
    model: str
    matched_code: str
    source: str

    @property
    def full_name(self) -> str:
        m_low = self.model.lower()
        b_low = self.brand.lower()
        if m_low.startswith(b_low) or m_low.startswith(("iphone", "ipad", "pixel", "redmi", "poco", "moto", "honor", "huawei", "oppo", "oneplus")):
            return self.model
        return f"{self.brand} {self.model}"


# ─── USB Vendor IDs (hex uppercase, 4 chars) ──────────────────────────────────

USB_VENDOR_IDS: dict[str, str] = {
    "05AC": "Apple",
    "04E8": "Samsung",
    "2717": "Xiaomi",
    "18D1": "Google",
    "12D1": "Honor / Huawei",
    "22D9": "Oppo / OnePlus / Realme",
    "2A70": "OnePlus",
    "22B8": "Motorola",
    "0FCE": "Sony",
    "17EF": "Lenovo",
    "2B4C": "Nothing",
    "29A9": "Realme",
    "2D95": "Vivo",
    "0489": "Nokia / HMD",
    "2E04": "Nokia / HMD",
    "0B05": "Asus",
    "0E8D": "Android (MediaTek)",
    "05C6": "Android (Qualcomm)",
    "1782": "Android (Unisoc)",
    "2B0E": "Tecno / Infinix",
    "19D2": "ZTE / Nubia",
    "1004": "LG",
    "0BB4": "HTC",
    "2A45": "Meizu",
}


# ─── Apple ProductType (lockdownd GetValue, zero Trust required) ──────────────

APPLE_PRODUCT_TYPES: dict[str, str] = {
    # iPhone 8 -> iPhone 17 / 18 series
    "iPhone10,1": "iPhone 8",
    "iPhone10,4": "iPhone 8",
    "iPhone10,2": "iPhone 8 Plus",
    "iPhone10,5": "iPhone 8 Plus",
    "iPhone10,3": "iPhone X",
    "iPhone10,6": "iPhone X",
    "iPhone11,2": "iPhone XS",
    "iPhone11,4": "iPhone XS Max",
    "iPhone11,6": "iPhone XS Max",
    "iPhone11,8": "iPhone XR",
    "iPhone12,1": "iPhone 11",
    "iPhone12,3": "iPhone 11 Pro",
    "iPhone12,5": "iPhone 11 Pro Max",
    "iPhone12,8": "iPhone SE 2020 (SE2)",
    "iPhone13,1": "iPhone 12 Mini",
    "iPhone13,2": "iPhone 12",
    "iPhone13,3": "iPhone 12 Pro",
    "iPhone13,4": "iPhone 12 Pro Max",
    "iPhone14,4": "iPhone 13 Mini",
    "iPhone14,5": "iPhone 13",
    "iPhone14,2": "iPhone 13 Pro",
    "iPhone14,3": "iPhone 13 Pro Max",
    "iPhone14,6": "iPhone SE 2022 (SE3)",
    "iPhone14,7": "iPhone 14",
    "iPhone14,8": "iPhone 14 Plus",
    "iPhone15,2": "iPhone 14 Pro",
    "iPhone15,3": "iPhone 14 Pro Max",
    "iPhone15,4": "iPhone 15",
    "iPhone15,5": "iPhone 15 Plus",
    "iPhone16,1": "iPhone 15 Pro",
    "iPhone16,2": "iPhone 15 Pro Max",
    "iPhone17,3": "iPhone 16",
    "iPhone17,4": "iPhone 16 Plus",
    "iPhone17,1": "iPhone 16 Pro",
    "iPhone17,2": "iPhone 16 Pro Max",
    "iPhone17,5": "iPhone 16e",
    "iPhone18,3": "iPhone 17",
    "iPhone18,4": "iPhone 17 Air",
    "iPhone18,1": "iPhone 17 Pro",
    "iPhone18,2": "iPhone 17 Pro Max",
    "iPhone18,5": "iPhone 17e",
    # Popular iPads repaired in shop
    "iPad12,1": "iPad 9 (2021)",
    "iPad12,2": "iPad 9 (2021)",
    "iPad13,18": "iPad 10 (2022)",
    "iPad13,19": "iPad 10 (2022)",
    "iPad13,16": "iPad Air 5",
    "iPad13,17": "iPad Air 5",
    "iPad14,3": "iPad Pro 11 (2022)",
    "iPad14,4": "iPad Pro 11 (2022)",
    "iPad14,1": "iPad Mini 6",
    "iPad14,2": "iPad Mini 6",
}


# ─── Apple HardwareModel board codes (lockdownd HardwareModel) ────────────────

APPLE_HARDWARE_MODELS: dict[str, str] = {
    "D20AP": "iPhone 8",
    "D201AP": "iPhone 8",
    "D21AP": "iPhone 8 Plus",
    "D211AP": "iPhone 8 Plus",
    "D22AP": "iPhone X",
    "D221AP": "iPhone X",
    "D321AP": "iPhone XS",
    "D331PAP": "iPhone XS Max",
    "N841AP": "iPhone XR",
    "N104AP": "iPhone 11",
    "D421AP": "iPhone 11 Pro",
    "D431AP": "iPhone 11 Pro Max",
    "D79AP": "iPhone SE 2020 (SE2)",
    "D52GAP": "iPhone 12 Mini",
    "D53GAP": "iPhone 12",
    "D53PAP": "iPhone 12 Pro",
    "D54PAP": "iPhone 12 Pro Max",
    "D16AP": "iPhone 13 Mini",
    "D17AP": "iPhone 13",
    "D63AP": "iPhone 13 Pro",
    "D64AP": "iPhone 13 Pro Max",
    "D49AP": "iPhone SE 2022 (SE3)",
    "D27AP": "iPhone 14",
    "D28AP": "iPhone 14 Plus",
    "D73AP": "iPhone 14 Pro",
    "D74AP": "iPhone 14 Pro Max",
    "D37AP": "iPhone 15",
    "D38AP": "iPhone 15 Plus",
    "D83AP": "iPhone 15 Pro",
    "D84AP": "iPhone 15 Pro Max",
    "D47AP": "iPhone 16",
    "D48AP": "iPhone 16 Plus",
    "D93AP": "iPhone 16 Pro",
    "D94AP": "iPhone 16 Pro Max",
    "V59AP": "iPhone 16e",
    "V57AP": "iPhone 17",
    "D23AP": "iPhone 17 Air",
    "V53AP": "iPhone 17 Pro",
    "V54AP": "iPhone 17 Pro Max",
}


# ─── Apple Recovery / DFU (CPID, BDID) hex pairs ──────────────────────────────
# Read directly from USB\VID_05AC&PID_1281\CPID:XXXX...BDID:XX even if locked >1h (USB Restricted Mode)

APPLE_CPID_BDID: dict[tuple[str, str], str] = {
    # A11 (8015)
    ("8015", "0A"): "iPhone 8",
    ("8015", "0E"): "iPhone 8",
    ("8015", "0C"): "iPhone 8 Plus",
    ("8015", "04"): "iPhone 8 Plus",
    ("8015", "06"): "iPhone X",
    ("8015", "08"): "iPhone X",
    # A12 (8020)
    ("8020", "0E"): "iPhone XS",
    ("8020", "0A"): "iPhone XS Max",
    ("8020", "1A"): "iPhone XS Max",
    ("8020", "0C"): "iPhone XR",
    # A13 (8030)
    ("8030", "04"): "iPhone 11",
    ("8030", "0E"): "iPhone 11 Pro",
    ("8030", "0A"): "iPhone 11 Pro Max",
    ("8030", "10"): "iPhone SE 2020 (SE2)",
    # A14 (8101)
    ("8101", "0A"): "iPhone 12 Mini",
    ("8101", "0C"): "iPhone 12",
    ("8101", "0E"): "iPhone 12 Pro",
    ("8101", "04"): "iPhone 12 Pro Max",
    # A15 (8110)
    ("8110", "04"): "iPhone 13 Mini",
    ("8110", "06"): "iPhone 13",
    ("8110", "0C"): "iPhone 13 Pro",
    ("8110", "0E"): "iPhone 13 Pro Max",
    ("8110", "10"): "iPhone SE 2022 (SE3)",
    ("8110", "18"): "iPhone 14",
    ("8110", "1A"): "iPhone 14 Plus",
    # A16 (8120)
    ("8120", "0C"): "iPhone 14 Pro",
    ("8120", "0E"): "iPhone 14 Pro Max",
    ("8120", "08"): "iPhone 15",
    ("8120", "0A"): "iPhone 15 Plus",
    # A17 Pro (8130)
    ("8130", "0C"): "iPhone 15 Pro",
    ("8130", "0E"): "iPhone 15 Pro Max",
    # A18 / A18 Pro (8140)
    ("8140", "08"): "iPhone 16",
    ("8140", "0A"): "iPhone 16 Plus",
    ("8140", "0C"): "iPhone 16 Pro",
    ("8140", "0E"): "iPhone 16 Pro Max",
    ("8140", "16"): "iPhone 16e",
}


# ─── Apple A-numbers (SIM tray / back cover / box, EU & Global) ───────────────

APPLE_A_NUMBERS: dict[str, str] = {
    # iPhone 8 / X / XR / XS
    "A1863": "iPhone 8", "A1905": "iPhone 8", "A1906": "iPhone 8",
    "A1864": "iPhone 8 Plus", "A1897": "iPhone 8 Plus", "A1898": "iPhone 8 Plus",
    "A1865": "iPhone X", "A1901": "iPhone X", "A1902": "iPhone X",
    "A1984": "iPhone XR", "A2105": "iPhone XR", "A2106": "iPhone XR",
    "A1920": "iPhone XS", "A2097": "iPhone XS", "A2098": "iPhone XS",
    "A1921": "iPhone XS Max", "A2101": "iPhone XS Max", "A2102": "iPhone XS Max",
    # iPhone 11 / SE2
    "A2111": "iPhone 11", "A2221": "iPhone 11", "A2223": "iPhone 11",
    "A2160": "iPhone 11 Pro", "A2215": "iPhone 11 Pro", "A2217": "iPhone 11 Pro",
    "A2161": "iPhone 11 Pro Max", "A2218": "iPhone 11 Pro Max", "A2220": "iPhone 11 Pro Max",
    "A2275": "iPhone SE 2020 (SE2)", "A2296": "iPhone SE 2020 (SE2)", "A2298": "iPhone SE 2020 (SE2)",
    # iPhone 12
    "A2176": "iPhone 12 Mini", "A2398": "iPhone 12 Mini", "A2399": "iPhone 12 Mini", "A2400": "iPhone 12 Mini",
    "A2172": "iPhone 12", "A2402": "iPhone 12", "A2403": "iPhone 12", "A2404": "iPhone 12",
    "A2341": "iPhone 12 Pro", "A2406": "iPhone 12 Pro", "A2407": "iPhone 12 Pro", "A2408": "iPhone 12 Pro",
    "A2342": "iPhone 12 Pro Max", "A2410": "iPhone 12 Pro Max", "A2411": "iPhone 12 Pro Max", "A2412": "iPhone 12 Pro Max",
    # iPhone 13 / SE3
    "A2481": "iPhone 13 Mini", "A2626": "iPhone 13 Mini", "A2628": "iPhone 13 Mini", "A2629": "iPhone 13 Mini", "A2630": "iPhone 13 Mini",
    "A2482": "iPhone 13", "A2631": "iPhone 13", "A2633": "iPhone 13", "A2634": "iPhone 13", "A2635": "iPhone 13",
    "A2483": "iPhone 13 Pro", "A2636": "iPhone 13 Pro", "A2638": "iPhone 13 Pro", "A2639": "iPhone 13 Pro", "A2640": "iPhone 13 Pro",
    "A2484": "iPhone 13 Pro Max", "A2641": "iPhone 13 Pro Max", "A2643": "iPhone 13 Pro Max", "A2644": "iPhone 13 Pro Max", "A2645": "iPhone 13 Pro Max",
    "A2595": "iPhone SE 2022 (SE3)", "A2782": "iPhone SE 2022 (SE3)", "A2783": "iPhone SE 2022 (SE3)", "A2784": "iPhone SE 2022 (SE3)",
    # iPhone 14
    "A2649": "iPhone 14", "A2881": "iPhone 14", "A2882": "iPhone 14", "A2883": "iPhone 14", "A2884": "iPhone 14",
    "A2632": "iPhone 14 Plus", "A2885": "iPhone 14 Plus", "A2886": "iPhone 14 Plus", "A2887": "iPhone 14 Plus", "A2888": "iPhone 14 Plus",
    "A2650": "iPhone 14 Pro", "A2889": "iPhone 14 Pro", "A2890": "iPhone 14 Pro", "A2891": "iPhone 14 Pro", "A2892": "iPhone 14 Pro",
    "A2651": "iPhone 14 Pro Max", "A2893": "iPhone 14 Pro Max", "A2894": "iPhone 14 Pro Max", "A2895": "iPhone 14 Pro Max", "A2896": "iPhone 14 Pro Max",
    # iPhone 15
    "A2846": "iPhone 15", "A3089": "iPhone 15", "A3090": "iPhone 15", "A3092": "iPhone 15",
    "A2847": "iPhone 15 Plus", "A3093": "iPhone 15 Plus", "A3094": "iPhone 15 Plus", "A3096": "iPhone 15 Plus",
    "A2848": "iPhone 15 Pro", "A3101": "iPhone 15 Pro", "A3102": "iPhone 15 Pro", "A3104": "iPhone 15 Pro",
    "A2849": "iPhone 15 Pro Max", "A3105": "iPhone 15 Pro Max", "A3106": "iPhone 15 Pro Max", "A3108": "iPhone 15 Pro Max",
    # iPhone 16
    "A3081": "iPhone 16", "A3286": "iPhone 16", "A3287": "iPhone 16", "A3288": "iPhone 16",
    "A3082": "iPhone 16 Plus", "A3289": "iPhone 16 Plus", "A3290": "iPhone 16 Plus", "A3291": "iPhone 16 Plus",
    "A3083": "iPhone 16 Pro", "A3292": "iPhone 16 Pro", "A3293": "iPhone 16 Pro", "A3294": "iPhone 16 Pro",
    "A3084": "iPhone 16 Pro Max", "A3295": "iPhone 16 Pro Max", "A3296": "iPhone 16 Pro Max", "A3297": "iPhone 16 Pro Max",
    "A3212": "iPhone 16e", "A3408": "iPhone 16e", "A3409": "iPhone 16e", "A3410": "iPhone 16e",
    # iPads
    "A2602": "iPad 9 (2021)", "A2603": "iPad 9 (2021)", "A2604": "iPad 9 (2021)",
    "A2696": "iPad 10 (2022)", "A2757": "iPad 10 (2022)", "A2777": "iPad 10 (2022)",
    "A2588": "iPad Air 5", "A2589": "iPad Air 5", "A2591": "iPad Air 5",
    "A2759": "iPad Pro 11 (2022)", "A2435": "iPad Pro 11 (2022)",
}


# ─── Samsung Model Codes (base 4-char prefix -> commercial name) ──────────────
# Works for SM-S928B, S928B, SM-S928B/DS, SM-S928U, S928N, etc.

SAMSUNG_PREFIX_CODES: dict[str, str] = {
    # Galaxy S series (S20 -> S26)
    "S948": "Samsung Galaxy S26 Ultra",
    "S947": "Samsung Galaxy S26 Plus",
    "S946": "Samsung Galaxy S26 Plus",
    "S942": "Samsung Galaxy S26",
    "S941": "Samsung Galaxy S26",
    "S938": "Samsung Galaxy S25 Ultra",
    "S937": "Samsung Galaxy S25 Edge",
    "S936": "Samsung Galaxy S25 Plus",
    "S931": "Samsung Galaxy S25",
    "S731": "Samsung Galaxy S25 FE",
    "S928": "Samsung Galaxy S24 Ultra",
    "S926": "Samsung Galaxy S24 Plus",
    "S921": "Samsung Galaxy S24",
    "S721": "Samsung Galaxy S24 FE",
    "S918": "Samsung Galaxy S23 Ultra",
    "S916": "Samsung Galaxy S23 Plus",
    "S911": "Samsung Galaxy S23",
    "S711": "Samsung Galaxy S23 FE",
    "S908": "Samsung Galaxy S22 Ultra",
    "S906": "Samsung Galaxy S22 Plus",
    "S901": "Samsung Galaxy S22",
    "G998": "Samsung Galaxy S21 Ultra",
    "G996": "Samsung Galaxy S21 Plus",
    "G991": "Samsung Galaxy S21",
    "G990": "Samsung Galaxy S21 FE",
    "G988": "Samsung Galaxy S20 Ultra",
    "G986": "Samsung Galaxy S20 Plus",
    "G985": "Samsung Galaxy S20 Plus",
    "G981": "Samsung Galaxy S20",
    "G980": "Samsung Galaxy S20",
    "G781": "Samsung Galaxy S20 FE",
    "G780": "Samsung Galaxy S20 FE",
    # Galaxy A series (A04 -> A57)
    "A576": "Samsung Galaxy A57 5G",
    "A566": "Samsung Galaxy A56 5G",
    "A556": "Samsung Galaxy A55 5G",
    "A546": "Samsung Galaxy A54 5G",
    "A536": "Samsung Galaxy A53 5G",
    "A528": "Samsung Galaxy A52s 5G",
    "A526": "Samsung Galaxy A52",
    "A525": "Samsung Galaxy A52",
    "A515": "Samsung Galaxy A51",
    "A516": "Samsung Galaxy A51 5G",
    "A376": "Samsung Galaxy A37 5G",
    "A366": "Samsung Galaxy A36 5G",
    "A356": "Samsung Galaxy A35 5G",
    "A346": "Samsung Galaxy A34 5G",
    "A336": "Samsung Galaxy A33 5G",
    "A326": "Samsung Galaxy A32 5G",
    "A325": "Samsung Galaxy A32 4G",
    "A276": "Samsung Galaxy A27 5G",
    "A266": "Samsung Galaxy A26 5G",
    "A256": "Samsung Galaxy A25 5G",
    "A245": "Samsung Galaxy A24 4G",
    "A236": "Samsung Galaxy A23 5G",
    "A235": "Samsung Galaxy A23 4G",
    "A176": "Samsung Galaxy A17 5G",
    "A175": "Samsung Galaxy A17 4G",
    "A166": "Samsung Galaxy A16 5G",
    "A165": "Samsung Galaxy A16 4G",
    "A156": "Samsung Galaxy A15 5G",
    "A155": "Samsung Galaxy A15 4G",
    "A146": "Samsung Galaxy A14 5G",
    "A145": "Samsung Galaxy A14 4G",
    "A137": "Samsung Galaxy A13 4G",
    "A136": "Samsung Galaxy A13 5G",
    "A135": "Samsung Galaxy A13 4G",
    "A127": "Samsung Galaxy A12",
    "A125": "Samsung Galaxy A12",
    "A085": "Samsung Galaxy A08 4G",
    "A075": "Samsung Galaxy A07 4G",
    "A065": "Samsung Galaxy A06",
    "A057": "Samsung Galaxy A05s",
    "A055": "Samsung Galaxy A05",
    "A047": "Samsung Galaxy A04s",
    "A045": "Samsung Galaxy A04",
    # Galaxy Z Flip / Fold & Note
    "F776": "Samsung Galaxy Z Flip 8",
    "F766": "Samsung Galaxy Z Flip 7",
    "F761": "Samsung Galaxy Z Flip 7 FE",
    "F741": "Samsung Galaxy Z Flip 6",
    "F731": "Samsung Galaxy Z Flip 5",
    "F721": "Samsung Galaxy Z Flip 4",
    "F711": "Samsung Galaxy Z Flip 3",
    "F976": "Samsung Galaxy Z Fold 8 Ultra",
    "F971": "Samsung Galaxy Z Fold 8",
    "F966": "Samsung Galaxy Z Fold 7",
    "F956": "Samsung Galaxy Z Fold 6",
    "F946": "Samsung Galaxy Z Fold 5",
    "F936": "Samsung Galaxy Z Fold 4",
    "F926": "Samsung Galaxy Z Fold 3",
    "N986": "Samsung Galaxy Note 20 Ultra",
    "N985": "Samsung Galaxy Note 20 Ultra",
    "N981": "Samsung Galaxy Note 20",
    "N980": "Samsung Galaxy Note 20",
}


# ─── Android OEM Model Codes (Xiaomi / Redmi / Poco / Pixel / Honor / Oppo / Moto / OnePlus)

ANDROID_MODEL_CODES: dict[str, tuple[str, str]] = {
    # Xiaomi / Redmi / Poco (hardware model codes printed on back & MTP/WPD)
    "24090RA29G": ("Xiaomi", "Redmi Note 14 Pro Plus 5G"),
    "24094RAD4G": ("Xiaomi", "Redmi Note 14 Pro 5G"),
    "24116RACCG": ("Xiaomi", "Redmi Note 14 Pro 4G"),
    "24094RAD4I": ("Xiaomi", "Redmi Note 14 Pro 5G"),
    "24090RA29E": ("Xiaomi", "Redmi Note 14 Pro Plus 5G"),
    "24094RAD4C": ("Xiaomi", "Redmi Note 14 Pro 5G"),
    "24117RN76G": ("Xiaomi", "Redmi Note 14 4G"),
    "24094RAD4Y": ("Xiaomi", "Redmi Note 14 5G"),
    "23090RA98G": ("Xiaomi", "Redmi Note 13 Pro Plus 5G"),
    "2312DRA50G": ("Xiaomi", "Redmi Note 13 Pro 5G"),
    "23117RA68G": ("Xiaomi", "Redmi Note 13 Pro 4G"),
    "2312DRAABG": ("Xiaomi", "Redmi Note 13 5G"),
    "23129RAA4G": ("Xiaomi", "Redmi Note 13 4G"),
    "23124RA7EO": ("Xiaomi", "Redmi Note 13 4G"),
    "22101316G": ("Xiaomi", "Redmi Note 12 Pro 5G"),
    "22101316UG": ("Xiaomi", "Redmi Note 12 Pro Plus 5G"),
    "23021RAAEG": ("Xiaomi", "Redmi Note 12 4G"),
    "23021RAA2Y": ("Xiaomi", "Redmi Note 12 4G"),
    "22111317G": ("Xiaomi", "Redmi Note 12 5G"),
    "2201116TG": ("Xiaomi", "Redmi Note 11 Pro"),
    "2201117TG": ("Xiaomi", "Redmi Note 11"),
    "2201117TY": ("Xiaomi", "Redmi Note 11"),
    "M2101K6G": ("Xiaomi", "Redmi Note 10 Pro"),
    "2409BRN2CG": ("Xiaomi", "Redmi 14C"),
    "23100RN82L": ("Xiaomi", "Redmi 13C"),
    "23106RN0DA": ("Xiaomi", "Redmi 13C"),
    "24040RN64Y": ("Xiaomi", "Redmi 13"),
    "23053RN02A": ("Xiaomi", "Redmi 12"),
    "23053RN02Y": ("Xiaomi", "Redmi 12"),
    "23129RN51X": ("Xiaomi", "Redmi A3"),
    "2407FPN8EG": ("Xiaomi", "Xiaomi 14T Pro"),
    "2406APNFAG": ("Xiaomi", "Xiaomi 14T"),
    "23127PN0CG": ("Xiaomi", "Xiaomi 14"),
    "23078PND5G": ("Xiaomi", "Xiaomi 13T Pro"),
    "2306EPN60G": ("Xiaomi", "Xiaomi 13T"),
    "24129PC95G": ("Xiaomi", "Poco X7 Pro"),
    "2311DRK48G": ("Xiaomi", "Poco X6 Pro"),
    "23113RKC6G": ("Xiaomi", "Poco F6 Pro"),
    "2312FPCA6G": ("Xiaomi", "Poco M6 Pro"),
    # Google Pixel model codes
    "GE2AE": ("Google", "Pixel 7 Pro"),
    "GVU6C": ("Google", "Pixel 7"),
    "GHL1X": ("Google", "Pixel 7a"),
    "GC3VE": ("Google", "Pixel 8 Pro"),
    "GKWS6": ("Google", "Pixel 8"),
    "G9BQD": ("Google", "Pixel 8"),
    "G6GPR": ("Google", "Pixel 8a"),
    "G2YBB": ("Google", "Pixel 9"),
    "GR83Y": ("Google", "Pixel 9 Pro"),
    "GGX8B": ("Google", "Pixel 9 Pro XL"),
    "GXQ96": ("Google", "Pixel 9a"),
    # Honor / Huawei model codes
    "PTP-N49": ("Honor", "Honor Magic 7 Pro"),
    "BRP-NX1": ("Honor", "Honor Magic 7 Lite"),
    "BVL-N49": ("Honor", "Honor Magic 6 Pro"),
    "ALI-NX1": ("Honor", "Honor Magic 6 Lite"),
    "RMO-NX1": ("Honor", "Honor Magic 5 Lite"),
    "ELP-NX9": ("Honor", "Honor 200 Pro"),
    "ELI-NX9": ("Honor", "Honor 200"),
    "LLY-NX1": ("Honor", "Honor 200 Lite"),
    "REA-NX9": ("Honor", "Honor 90"),
    "CRT-NX1": ("Honor", "Honor 90 Lite"),
    "FNE-NX9": ("Honor", "Honor 70"),
    "LLY-LX1": ("Honor", "Honor X8b"),
    "CLK-LX1": ("Honor", "Honor X7b"),
    "ELS-NX9": ("Huawei", "Huawei P40 Pro"),
    "JNY-LX1": ("Huawei", "Huawei P40 Lite"),
    "VOG-L29": ("Huawei", "Huawei P30 Pro"),
    "MAR-LX1A": ("Huawei", "Huawei P30 Lite"),
    "ELE-L29": ("Huawei", "Huawei P30"),
    # Oppo / OnePlus CPH codes
    "CPH2659": ("Oppo", "Oppo Find X8 Pro"),
    "CPH2305": ("Oppo", "Oppo Find X5 Pro"),
    "CPH2629": ("Oppo", "Oppo Reno 12 Pro 5G"),
    "CPH2625": ("Oppo", "Oppo Reno 12 5G"),
    "CPH2603": ("Oppo", "Oppo Reno 11F 5G"),
    "CPH2531": ("Oppo", "Oppo Reno 10 5G"),
    "CPH2359": ("Oppo", "Oppo Reno 8 5G"),
    "CPH2529": ("Oppo", "Oppo A98 5G"),
    "CPH2495": ("Oppo", "Oppo A78 5G"),
    "CPH2577": ("Oppo", "Oppo A58 4G"),
    "CPH2579": ("Oppo", "Oppo A38"),
    "CPH2591": ("Oppo", "Oppo A18"),
    "CPH2653": ("OnePlus", "OnePlus 13"),
    "CPH2581": ("OnePlus", "OnePlus 12"),
    "CPH2449": ("OnePlus", "OnePlus 11"),
    "CPH2663": ("OnePlus", "OnePlus Nord 4"),
    "CPH2493": ("OnePlus", "OnePlus Nord 3"),
    "CPH2621": ("OnePlus", "OnePlus Nord CE 4 Lite"),
    # Motorola XT codes
    "XT2403-2": ("Motorola", "Moto Edge 50 Pro"),
    "XT2429-2": ("Motorola", "Moto Edge 50 Fusion"),
    "XT2307-1": ("Motorola", "Moto Edge 40 Neo"),
    "XT2427-2": ("Motorola", "Moto G85 5G"),
    "XT2347-2": ("Motorola", "Moto G84 5G"),
    "XT2343-2": ("Motorola", "Moto G54 5G"),
    "XT2363-2": ("Motorola", "Moto G34 5G"),
    "XT2423-1": ("Motorola", "Moto G24"),
    "XT2341-2": ("Motorola", "Moto G14"),
}


# ─── Fastboot Board Codenames (getvar product, zero USB Debugging needed!) ───

FASTBOOT_CODENAMES: dict[str, tuple[str, str]] = {
    # Google Pixel
    "oriole": ("Google", "Pixel 6"),
    "raven": ("Google", "Pixel 6 Pro"),
    "bluejay": ("Google", "Pixel 6a"),
    "panther": ("Google", "Pixel 7"),
    "cheetah": ("Google", "Pixel 7 Pro"),
    "lynx": ("Google", "Pixel 7a"),
    "shiba": ("Google", "Pixel 8"),
    "husky": ("Google", "Pixel 8 Pro"),
    "akita": ("Google", "Pixel 8a"),
    "tokay": ("Google", "Pixel 9"),
    "caiman": ("Google", "Pixel 9 Pro"),
    "komodo": ("Google", "Pixel 9 Pro XL"),
    "tegu": ("Google", "Pixel 9a"),
    "frankel": ("Google", "Pixel 10"),
    "blazer": ("Google", "Pixel 10 Pro"),
    "mustang": ("Google", "Pixel 10 Pro XL"),
    # Xiaomi / Redmi / Poco
    "amethyst": ("Xiaomi", "Redmi Note 14 Pro Plus 5G"),
    "malachite": ("Xiaomi", "Redmi Note 14 Pro 5G"),
    "obsidian": ("Xiaomi", "Redmi Note 14 Pro 4G"),
    "beryl": ("Xiaomi", "Redmi Note 14 5G"),
    "tanzanite": ("Xiaomi", "Redmi Note 14 4G"),
    "zircon": ("Xiaomi", "Redmi Note 13 Pro Plus 5G"),
    "garnet": ("Xiaomi", "Redmi Note 13 Pro 5G"),
    "emerald": ("Xiaomi", "Redmi Note 13 Pro 4G"),
    "gold": ("Xiaomi", "Redmi Note 13 5G"),
    "sapphire": ("Xiaomi", "Redmi Note 13 4G"),
    "sapphiren": ("Xiaomi", "Redmi Note 13 4G"),
    "ruby": ("Xiaomi", "Redmi Note 12 Pro 5G"),
    "tapas": ("Xiaomi", "Redmi Note 12 4G"),
    "topaz": ("Xiaomi", "Redmi Note 12 4G"),
    "spes": ("Xiaomi", "Redmi Note 11"),
    "spesn": ("Xiaomi", "Redmi Note 11"),
    "sweet": ("Xiaomi", "Redmi Note 10 Pro"),
    "gale": ("Xiaomi", "Redmi 13C"),
    "gust": ("Xiaomi", "Redmi 13C"),
    "moon": ("Xiaomi", "Redmi 13"),
    "fire": ("Xiaomi", "Redmi 12"),
    "lake": ("Xiaomi", "Redmi 14C"),
    "houji": ("Xiaomi", "Xiaomi 14"),
    "degas": ("Xiaomi", "Xiaomi 14T"),
    "rothko": ("Xiaomi", "Xiaomi 14T Pro"),
    "aristotle": ("Xiaomi", "Xiaomi 13T"),
    "corot": ("Xiaomi", "Xiaomi 13T Pro"),
    "duchamp": ("Xiaomi", "Poco X6 Pro"),
    "rodin": ("Xiaomi", "Poco X7 Pro"),
    "vermeer": ("Xiaomi", "Poco F6 Pro"),
}


# ─── Regex extractors ─────────────────────────────────────────────────────────

_APPLE_PT_RE = re.compile(r"\b(i(?:Phone|Pad)\d{1,2},\d{1,2})\b", re.IGNORECASE)
_APPLE_A_RE = re.compile(r"\b(A[1-3]\d{3})\b", re.IGNORECASE)
_SAMSUNG_SM_RE = re.compile(r"\b(?:SM-)?([SAGFN]\d{3})([A-Z0-9]{1,2})(?:/[A-Z]{2})?\b", re.IGNORECASE)
_CPID_RE = re.compile(r"CPID[:=_]([0-9A-F]{4})", re.IGNORECASE)
_BDID_RE = re.compile(r"BDID[:=_]([0-9A-F]{2})", re.IGNORECASE)


# Pre-indexed uppercase lookups for O(1) resolution
_APPLE_PT_UPPER: dict[str, tuple[str, str]] = {k.upper(): (k, v) for k, v in APPLE_PRODUCT_TYPES.items()}
_APPLE_HW_UPPER: dict[str, str] = {k.upper(): v for k, v in APPLE_HARDWARE_MODELS.items()}
_ANDROID_CODE_UPPER: dict[str, tuple[str, str]] = {k.upper(): v for k, v in ANDROID_MODEL_CODES.items()}

# Known commercial name patterns in Windows WPD/MTP FriendlyName / BusReportedDeviceDesc
_COMMERCIAL_NAME_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(iPhone\s+(?:1[1-8]|SE|XR|XS|X|8)(?:\s+(?:Pro\s+Max|Pro|Plus|Mini|Max|Air|e|2020|2022))?)\b", re.IGNORECASE), "Apple"),
    (re.compile(r"\b(iPad(?:\s+(?:Pro|Air|Mini))?(?:\s+\d{1,2}(?:\.\d)?)?)\b", re.IGNORECASE), "Apple"),
    (re.compile(r"\b((?:Samsung\s+)?Galaxy\s+(?:S2[0-6]|A[0-7]\d|Z\s+Flip\s*[3-7]|Z\s+Fold\s*[3-7]|Note\s*20)(?:s)?(?:\s+(?:Ultra|Plus|FE|5G|4G))?)\b", re.IGNORECASE), "Samsung"),
    (re.compile(r"\b(Redmi\s+Note\s+\d{1,2}(?:\s+Pro)?(?:\s+Plus|\+)?(?:\s+(?:5G|4G))?)\b", re.IGNORECASE), "Xiaomi"),
    (re.compile(r"\b(Redmi\s+(?:1[2-5]C?|A[2-5]))\b", re.IGNORECASE), "Xiaomi"),
    (re.compile(r"\b(Xiaomi\s+1[2-6](?:T)?(?:\s+(?:Pro|Ultra))?)\b", re.IGNORECASE), "Xiaomi"),
    (re.compile(r"\b(Poco\s+[XFM]\d(?:\s+(?:Pro|GT))?)\b", re.IGNORECASE), "Xiaomi"),
    (re.compile(r"\b(Pixel\s+(?:10|[6-9])(?:a)?(?:\s+Pro(?:\s+XL)?)?)\b", re.IGNORECASE), "Google"),
    (re.compile(r"\b(Honor\s+(?:Magic\s*[4-8]\s*(?:Pro|Lite)|(?:70|90|200|400)(?:\s+(?:Pro|Lite))?|X[6-9][a-c]?))\b", re.IGNORECASE), "Honor"),
    (re.compile(r"\b(Huawei\s+(?:P[3-6]0|Mate\s*\d{2}|P\s+Smart\s+\d{4})(?:\s+(?:Pro|Lite))?)\b", re.IGNORECASE), "Huawei"),
    (re.compile(r"\b(Oppo\s+(?:Find\s+X\d(?:\s+Pro)?|Reno\s*\d{1,2}F?(?:\s+(?:Pro|5G))?|A\d{2}(?:\s+(?:5G|4G))?))\b", re.IGNORECASE), "Oppo"),
    (re.compile(r"\b(OnePlus\s+(?:1[0-4]|Nord(?:\s+CE\s*\d(?:\s+Lite)?)?(?:\s*\d)?))\b", re.IGNORECASE), "OnePlus"),
    (re.compile(r"\b(Moto(?:rola)?\s+(?:Edge\s*\d{2}(?:\s+(?:Pro|Fusion|Neo|Ultra))?|G\d{2}(?:\s+5G)?))\b", re.IGNORECASE), "Motorola"),
]


def resolve_usb_vendor(vid: str) -> str | None:
    """Return smartphone manufacturer brand for a 4-hex-digit USB Vendor ID."""
    clean = (vid or "").strip().upper().replace("0X", "")
    return USB_VENDOR_IDS.get(clean)


def resolve_apple_recovery(cpid_or_str: str, bdid: str = "") -> ResolvedModel | None:
    """Resolve an iPhone model from Apple Recovery/DFU CPID + BDID hex values or USB InstanceId."""
    cpid_val = ""
    bdid_val = ""
    if bdid:
        cpid_val = cpid_or_str.strip().upper().replace("0X", "").zfill(4)
        bdid_val = bdid.strip().upper().replace("0X", "").zfill(2)
    else:
        mc = _CPID_RE.search(cpid_or_str or "")
        mb = _BDID_RE.search(cpid_or_str or "")
        if mc and mb:
            cpid_val = mc.group(1).upper()
            bdid_val = mb.group(1).upper()

    if not cpid_val or not bdid_val:
        return None

    model = APPLE_CPID_BDID.get((cpid_val, bdid_val))
    if model:
        return ResolvedModel(
            brand="Apple",
            model=model,
            matched_code=f"CPID:{cpid_val} BDID:{bdid_val}",
            source="apple_recovery_cpid",
        )
    return None


def resolve_model_code(raw: str, *, allow_fastboot_codename: bool = True) -> ResolvedModel | None:
    """Resolve any hardware model code, USB descriptor, or friendly name into a canonical STATION M model."""
    text = (raw or "").strip()
    if not text:
        return None

    # 1. Apple Recovery CPID + BDID
    if "CPID" in text.upper() and "BDID" in text.upper():
        rec = resolve_apple_recovery(text)
        if rec:
            return rec

    # 2. Apple ProductType (iPhone16,2 / iPad13,18)
    m_pt = _APPLE_PT_RE.search(text)
    if m_pt:
        key = m_pt.group(1).upper()
        if key in _APPLE_PT_UPPER:
            orig_code, model = _APPLE_PT_UPPER[key]
            return ResolvedModel(brand="Apple", model=model, matched_code=orig_code, source="apple_product_type")

    # 3. Apple HardwareModel board ID (D84AP, V53AP...)
    for tok in re.findall(r"\b([A-Z]\d{2,3}[A-Z]{0,2}AP)\b", text.upper()):
        if tok in _APPLE_HW_UPPER:
            return ResolvedModel(brand="Apple", model=_APPLE_HW_UPPER[tok], matched_code=tok, source="apple_hardware_model")

    # 4. Exact Android OEM model codes (Xiaomi 23117RA68G, Oppo CPH2581, Moto XT2403-2, Honor ELP-NX9, Pixel GC3VE)
    for tok in re.findall(r"\b([A-Z0-9]{4,12}(?:-[A-Z0-9]{1,5})?)\b", text.upper()):
        if tok in _ANDROID_CODE_UPPER:
            brand, model = _ANDROID_CODE_UPPER[tok]
            return ResolvedModel(brand=brand, model=model, matched_code=tok, source="android_oem_code")

    # 5. Samsung SM-xxxx / short codes (SM-S928B, S928B, A556B, F741B...)
    for m_sm in _SAMSUNG_SM_RE.finditer(text):
        prefix = m_sm.group(1).upper()
        suffix = m_sm.group(2).upper()
        # Guard against matching Apple A-numbers (A2632, A3106) as Samsung A-codes:
        # Samsung model codes always end with a letter (B, F, U, W, N, E, M, G, 0, U1, B/DS).
        if prefix.startswith("A") and suffix.isdigit():
            continue
        if prefix in SAMSUNG_PREFIX_CODES:
            full_code = f"SM-{prefix}{suffix}"
            return ResolvedModel(
                brand="Samsung",
                model=SAMSUNG_PREFIX_CODES[prefix],
                matched_code=full_code,
                source="samsung_sm_code",
            )

    # 6. Apple A-numbers (A3106, A2632...)
    for m_a in _APPLE_A_RE.finditer(text):
        code = m_a.group(1).upper()
        if code in APPLE_A_NUMBERS:
            return ResolvedModel(brand="Apple", model=APPLE_A_NUMBERS[code], matched_code=code, source="apple_a_number")

    # 7. Direct commercial model name in MTP/WPD FriendlyName or BusReportedDeviceDesc
    for rx, brand in _COMMERCIAL_NAME_PATTERNS:
        m_com = rx.search(text)
        if m_com:
            clean_name = re.sub(r"\s+", " ", m_com.group(1)).strip()
            clean_name = re.sub(r"\+", " Plus", clean_name)
            if brand == "Samsung" and not clean_name.lower().startswith("samsung "):
                clean_name = f"Samsung {clean_name}"
            return ResolvedModel(brand=brand, model=clean_name, matched_code=clean_name, source="friendly_name")

    # 8. Fastboot board codenames (only when raw text is a short single token like 'garnet' or 'shiba')
    if allow_fastboot_codename:
        low = text.strip().lower()
        if low in FASTBOOT_CODENAMES:
            brand, model = FASTBOOT_CODENAMES[low]
            return ResolvedModel(brand=brand, model=model, matched_code=low, source="fastboot_codename")

    return None
