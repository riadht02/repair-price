"""Realistic French B2B wholesale catalog simulation for Demo Mode & progressive SSE testing.

Latencies are intentionally staggered across the 9 suppliers (140ms -> 1060ms)
so you can verify non-blocking progressive pricing right away before connecting B2B sessions.
"""

from __future__ import annotations

import hashlib
from typing import Any

from backend.classifier import ParsedQuery

# Realistic staggered response times per supplier (milliseconds)
DEMO_LATENCIES_MS: dict[str, int] = {
    "deshgsm": 140,
    "tout_pour_phone": 260,
    "france_access": 340,
    "pieces2mobile": 430,
    "lcd_phone": 540,
    "jensmobiles": 660,
    "utopya": 780,
    "axesspop": 920,
    "mobilax": 1060,
}

# Curated realistic French B2B HT prices for popular counter repairs
DEMO_CATALOG: dict[str, dict[str, list[dict[str, Any]]]] = {
    "ecran:iphone 14 plus": {
        "deshgsm": [
            {"title": "Ecran Complet iPhone 14 Plus - JK FHD INCELL", "price_ht": 14.50, "in_stock": True, "url": "https://deshgsm.com/collections/apple/iphone-14-plus"},
            {"title": "Ecran Complet iPhone 14 Plus - DD SOFT OLED", "price_ht": 24.90, "in_stock": True, "url": "https://deshgsm.com/collections/apple/iphone-14-plus"},
            {"title": "Ecran Complet iPhone 14 Plus (Original Reconditionné ReLife)", "price_ht": 64.00, "in_stock": True, "url": "https://deshgsm.com/collections/apple/iphone-14-plus"},
        ],
        "tout_pour_phone": [
            {"title": "Écran LCD iPhone 14 Plus Compatible + outils", "price_ht": 16.20, "in_stock": True, "url": "https://www.tout-pour-phone.com/recherche?s=ecran+iphone+14+plus"},
            {"title": "Écran iPhone 14 Plus (OLED original) Service Pack", "price_ht": 102.00, "in_stock": True, "url": "https://www.tout-pour-phone.com/recherche?s=ecran+iphone+14+plus"},
        ],
        "france_access": [
            {"title": "LCD iPhone 14 plus Incell JK", "price_ht": 19.40, "in_stock": True, "url": "https://france-access.fr/recherche?s=ecran+iphone+14+plus"},
            {"title": "LCD PREMIUM FHD APM IPHONE 14 PLUS", "price_ht": 32.70, "in_stock": False, "url": "https://france-access.fr/recherche?s=ecran+iphone+14+plus"},
        ],
        "pieces2mobile": [
            {"title": "Écran iPhone 14 Plus (Incell) Optimum", "price_ht": 22.90, "in_stock": True, "url": "https://www.pieces2mobile.com/catalogsearch/result/?q=ecran+iphone+14+plus"},
            {"title": "Écran iPhone 14 Plus (Soft OLED) 120Hz Optimum", "price_ht": 40.30, "in_stock": True, "url": "https://www.pieces2mobile.com/catalogsearch/result/?q=ecran+iphone+14+plus"},
            {"title": "Écran iPhone 14 Plus Reconditionné (PIEC)", "price_ht": 120.00, "in_stock": True, "url": "https://www.pieces2mobile.com/catalogsearch/result/?q=ecran+iphone+14+plus"},
        ],
        "lcd_phone": [
            {"title": "Ecran iPhone 14 Plus TFT Incell (Prix Bas)", "price_ht": 13.80, "in_stock": True, "url": "https://lcd-phone.com/fr/recherche?controller=search&s=ecran+iphone+14+plus"},
            {"title": "Ecran iPhone 14 Plus KELAI SOFT OLED", "price_ht": 25.00, "in_stock": True, "url": "https://lcd-phone.com/fr/recherche?controller=search&s=ecran+iphone+14+plus"},
            {"title": "Ecran iPhone 14 Plus ORIGINAL Service Pack Apple", "price_ht": 98.50, "in_stock": True, "url": "https://lcd-phone.com/fr/recherche?controller=search&s=ecran+iphone+14+plus"},
        ],
        "jensmobiles": [
            {"title": "Ecran iPhone 14 Plus Incell FHD RJ bordures d'origine", "price_ht": 14.90, "in_stock": True, "url": "https://www.jensmobiles.fr/dhtml/resultat_recherche.php?keywords=ecran+iphone+14+plus"},
            {"title": "Ecran iPhone 14 Plus HARD OLED", "price_ht": 24.50, "in_stock": True, "url": "https://www.jensmobiles.fr/dhtml/resultat_recherche.php?keywords=ecran+iphone+14+plus"},
            {"title": "Ecran iPhone 14 Plus ori reconditionné", "price_ht": 65.00, "in_stock": True, "url": "https://www.jensmobiles.fr/dhtml/resultat_recherche.php?keywords=ecran+iphone+14+plus"},
        ],
        "utopya": [
            {"title": "Ecran Complet iPhone 14 Plus (LTPS) (SPARK)", "price_ht": 15.50, "in_stock": True, "url": "https://www.utopya.fr/catalogsearch/result/?q=ecran+iphone+14+plus"},
            {"title": "Ecran Complet iPhone 14 Plus (Soft OLED) (BOLT)", "price_ht": 26.40, "in_stock": True, "url": "https://www.utopya.fr/catalogsearch/result/?q=ecran+iphone+14+plus"},
            {"title": "Ecran Complet iPhone 14 Plus (ReLife)", "price_ht": 66.50, "in_stock": True, "url": "https://www.utopya.fr/catalogsearch/result/?q=ecran+iphone+14+plus"},
            {"title": "Ecran Complet iPhone 14 Plus (Service Pack)", "price_ht": 100.00, "in_stock": True, "url": "https://www.utopya.fr/catalogsearch/result/?q=ecran+iphone+14+plus"},
        ],
        "axesspop": [
            {"title": "LCD + VITRE TACTILE IPHONE 14 PLUS INCELL", "price_ht": 15.10, "in_stock": True, "url": "https://www.axesspop.com/recherche?controller=search&orderby=position&orderway=desc&search_query=iphone+14+plus&submit_search="},
            {"title": "LCD + VITRE TACTILE IPHONE 14 PLUS SOFT OLED", "price_ht": 25.00, "in_stock": True, "url": "https://www.axesspop.com/recherche?controller=search&orderby=position&orderway=desc&search_query=iphone+14+plus&submit_search="},
        ],
        "mobilax": [
            {"title": "Ecran Tactile Incell FHD LTPS Apple iPhone 14 Plus (JK IC Removable)", "price_ht": 15.00, "in_stock": True, "url": "https://www.mobilax.fr/search/ecran%20iphone%2014%20plus/0/search-product"},
            {"title": "Ecran Tactile Soft Oled Apple iPhone 14 Plus (IC Removable)", "price_ht": 24.50, "in_stock": True, "url": "https://www.mobilax.fr/search/ecran%20iphone%2014%20plus/0/search-product"},
            {"title": "Ecran Tactile Original Refurb (PIEC) Apple iPhone 14 Plus", "price_ht": 68.00, "in_stock": False, "url": "https://www.mobilax.fr/search/ecran%20iphone%2014%20plus/0/search-product"},
        ],
    },
    "batterie:samsung s22 ultra": {
        "deshgsm": [
            {"title": "Batterie Samsung Galaxy S22 Ultra (S908B) Compatible", "price_ht": 9.80, "in_stock": True, "url": "https://deshgsm.com/products/batterie-s22-ultra"},
            {"title": "Batterie Samsung Galaxy S22 Ultra (EB-BS908ABY) Service Pack Original", "price_ht": 19.50, "in_stock": True, "url": "https://deshgsm.com/products/batterie-s22-ultra-sp"},
        ],
        "tout_pour_phone": [
            {"title": "Batterie Samsung Galaxy S22 Ultra Compatible", "price_ht": 11.40, "in_stock": True, "url": "https://www.tout-pour-phone.com/batterie-s22-ultra"},
            {"title": "Batterie Samsung Galaxy S22 Ultra Origine (GH82-27488A)", "price_ht": 21.00, "in_stock": True, "url": "https://www.tout-pour-phone.com/batterie-s22-ultra-origine"},
        ],
        "lcd_phone": [
            {"title": "Batterie Galaxy S22 Ultra (S908B) ECO Ti Compatible", "price_ht": 9.20, "in_stock": True, "url": "https://lcd-phone.com/fr/batterie-s22-ultra-eco"},
            {"title": "Batterie Galaxy S22 Ultra Haute Capacité Sans Message", "price_ht": 14.50, "in_stock": True, "url": "https://lcd-phone.com/fr/batterie-s22-ultra-hc"},
            {"title": "Batterie Galaxy S22 Ultra Service Pack Samsung Original", "price_ht": 18.90, "in_stock": True, "url": "https://lcd-phone.com/fr/batterie-s22-ultra-original"},
        ],
        "utopya": [
            {"title": "Batterie Samsung Galaxy S22 Ultra Service Pack Officiel (GH82-27488A)", "price_ht": 20.20, "in_stock": True, "url": "https://www.utopya.fr/batterie-s22-ultra-sp.html"},
            {"title": "Batterie Samsung Galaxy S22 Ultra Haute Capacité", "price_ht": 13.90, "in_stock": True, "url": "https://www.utopya.fr/batterie-s22-ultra-hc.html"},
        ],
        "mobilax": [
            {"title": "Batterie Compatible Samsung Galaxy S22 Ultra 5000mAh", "price_ht": 10.50, "in_stock": True, "url": "https://www.mobilax.fr/batterie-s22-ultra-comp"},
            {"title": "Batterie Origine Samsung Galaxy S22 Ultra Service Pack", "price_ht": 19.90, "in_stock": True, "url": "https://www.mobilax.fr/batterie-s22-ultra-sp"},
        ],
    },
    "ecran:iphone 13": {
        "deshgsm": [
            {"title": "Ecran Complet iPhone 13 - JK FHD INCELL", "price_ht": 12.90, "in_stock": True, "url": "https://deshgsm.com/products/ecran-iphone-13-incell"},
            {"title": "Ecran Complet iPhone 13 - DD SOFT OLED", "price_ht": 22.50, "in_stock": True, "url": "https://deshgsm.com/products/ecran-iphone-13-soft-oled"},
            {"title": "Ecran Complet iPhone 13 (Original Reconditionné ReLife)", "price_ht": 58.00, "in_stock": True, "url": "https://deshgsm.com/products/ecran-iphone-13-relife"},
        ],
        "tout_pour_phone": [
            {"title": "Écran LCD Incell iPhone 13 Compatible", "price_ht": 14.50, "in_stock": True, "url": "https://www.tout-pour-phone.com/ecran-iphone-13-lcd"},
            {"title": "Écran Soft OLED iPhone 13", "price_ht": 24.00, "in_stock": True, "url": "https://www.tout-pour-phone.com/ecran-iphone-13-oled"},
        ],
        "lcd_phone": [
            {"title": "Ecran iPhone 13 TFT Incell Prix Bas", "price_ht": 12.20, "in_stock": True, "url": "https://lcd-phone.com/fr/ecran-iphone-13-tft"},
            {"title": "Ecran iPhone 13 KELAI SOFT OLED", "price_ht": 23.00, "in_stock": True, "url": "https://lcd-phone.com/fr/ecran-iphone-13-kelai"},
            {"title": "Ecran iPhone 13 ORIGINAL Service Pack Apple", "price_ht": 89.00, "in_stock": True, "url": "https://lcd-phone.com/fr/ecran-iphone-13-original"},
        ],
        "utopya": [
            {"title": "Ecran Complet iPhone 13 Soft OLED (BOLT)", "price_ht": 24.80, "in_stock": True, "url": "https://www.utopya.fr/ecran-iphone-13-bolt.html"},
            {"title": "Ecran Complet iPhone 13 (ReLife)", "price_ht": 61.00, "in_stock": True, "url": "https://www.utopya.fr/ecran-iphone-13-relife.html"},
            {"title": "Ecran Complet iPhone 13 Service Pack Apple", "price_ht": 92.00, "in_stock": True, "url": "https://www.utopya.fr/ecran-iphone-13-sp.html"},
        ],
        "mobilax": [
            {"title": "Écran LCD Incell iPhone 13", "price_ht": 13.50, "in_stock": True, "url": "https://www.mobilax.fr/ecran-iphone-13-incell"},
            {"title": "Écran Soft OLED iPhone 13", "price_ht": 23.40, "in_stock": True, "url": "https://www.mobilax.fr/ecran-iphone-13-oled"},
        ],
    },
    "ecran:samsung s22 ultra": {
        "deshgsm": [
            {"title": "Ecran Complet Samsung Galaxy S22 Ultra (S908B) TFT Incell", "price_ht": 42.00, "in_stock": True, "url": "https://deshgsm.com/products/s22-ultra-tft"},
            {"title": "Ecran Complet Samsung Galaxy S22 Ultra (S908B) Soft OLED Compatible", "price_ht": 95.00, "in_stock": True, "url": "https://deshgsm.com/products/s22-ultra-oled"},
            {"title": "Ecran Complet Samsung Galaxy S22 Ultra (GH82-27485A) Service Pack Original + Châssis", "price_ht": 172.00, "in_stock": True, "url": "https://deshgsm.com/products/s22-ultra-sp"},
        ],
        "tout_pour_phone": [
            {"title": "Écran Samsung Galaxy S22 Ultra Service Pack Officiel + Châssis", "price_ht": 178.00, "in_stock": True, "url": "https://www.tout-pour-phone.com/ecran-s22-ultra-sp"},
        ],
        "lcd_phone": [
            {"title": "Ecran Samsung Galaxy S22 Ultra OLED Compatible", "price_ht": 92.00, "in_stock": True, "url": "https://lcd-phone.com/fr/ecran-s22-ultra-oled"},
            {"title": "Ecran Samsung Galaxy S22 Ultra Service Pack Original", "price_ht": 169.00, "in_stock": True, "url": "https://lcd-phone.com/fr/ecran-s22-ultra-sp"},
        ],
        "utopya": [
            {"title": "Ecran Complet + Châssis Samsung Galaxy S22 Ultra Noir (Service Pack) (GH82-27485A)", "price_ht": 174.50, "in_stock": True, "url": "https://www.utopya.fr/ecran-s22-ultra-sp.html"},
            {"title": "Ecran Complet Samsung Galaxy S22 Ultra (ReLife Original Reconditionné)", "price_ht": 138.00, "in_stock": True, "url": "https://www.utopya.fr/ecran-s22-ultra-relife.html"},
        ],
        "mobilax": [
            {"title": "Écran Compatible OLED Samsung Galaxy S22 Ultra", "price_ht": 98.00, "in_stock": True, "url": "https://www.mobilax.fr/ecran-s22-ultra-oled"},
            {"title": "Écran Service Pack Original Samsung Galaxy S22 Ultra", "price_ht": 175.00, "in_stock": True, "url": "https://www.mobilax.fr/ecran-s22-ultra-sp"},
        ],
    },
    "ecran:iphone 15 pro": {
        "deshgsm": [
            {"title": "Ecran Complet iPhone 15 Pro - JK FHD INCELL", "price_ht": 24.00, "in_stock": True, "url": "https://deshgsm.com/products/ecran-iphone-15-pro-incell"},
            {"title": "Ecran Complet iPhone 15 Pro - Soft OLED 120Hz", "price_ht": 59.00, "in_stock": True, "url": "https://deshgsm.com/products/ecran-iphone-15-pro-oled"},
            {"title": "Ecran Complet iPhone 15 Pro (Original Reconditionné ReLife)", "price_ht": 135.00, "in_stock": True, "url": "https://deshgsm.com/products/ecran-iphone-15-pro-relife"},
        ],
        "tout_pour_phone": [
            {"title": "Écran LCD Incell iPhone 15 Pro Compatible", "price_ht": 26.50, "in_stock": True, "url": "https://www.tout-pour-phone.com/ecran-iphone-15-pro-lcd"},
            {"title": "Écran iPhone 15 Pro Service Pack Apple Original", "price_ht": 215.00, "in_stock": True, "url": "https://www.tout-pour-phone.com/ecran-iphone-15-pro-sp"},
        ],
        "lcd_phone": [
            {"title": "Ecran iPhone 15 Pro TFT Incell Prix Bas", "price_ht": 22.90, "in_stock": True, "url": "https://lcd-phone.com/fr/ecran-iphone-15-pro-tft"},
            {"title": "Ecran iPhone 15 Pro KELAI SOFT OLED 120Hz", "price_ht": 56.00, "in_stock": True, "url": "https://lcd-phone.com/fr/ecran-iphone-15-pro-kelai"},
            {"title": "Ecran iPhone 15 Pro ORIGINAL Service Pack Apple", "price_ht": 209.00, "in_stock": True, "url": "https://lcd-phone.com/fr/ecran-iphone-15-pro-original"},
        ],
        "utopya": [
            {"title": "Ecran Complet iPhone 15 Pro 120Hz Soft OLED (BOLT)", "price_ht": 62.00, "in_stock": True, "url": "https://www.utopya.fr/ecran-iphone-15-pro-bolt.html"},
            {"title": "Ecran Complet iPhone 15 Pro (ReLife)", "price_ht": 142.00, "in_stock": True, "url": "https://www.utopya.fr/ecran-iphone-15-pro-relife.html"},
            {"title": "Ecran Complet iPhone 15 Pro Service Pack Apple", "price_ht": 212.00, "in_stock": True, "url": "https://www.utopya.fr/ecran-iphone-15-pro-sp.html"},
        ],
        "mobilax": [
            {"title": "Écran Soft OLED 120Hz Compatible iPhone 15 Pro", "price_ht": 58.50, "in_stock": True, "url": "https://www.mobilax.fr/ecran-iphone-15-pro-oled"},
            {"title": "Écran Original Reconditionné iPhone 15 Pro", "price_ht": 139.00, "in_stock": True, "url": "https://www.mobilax.fr/ecran-iphone-15-pro-recond"},
        ],
    },
}


def get_demo_products_for_supplier(
    supplier_id: str,
    base_url: str,
    parsed: ParsedQuery,
) -> list[dict[str, Any]]:
    """Return curated or deterministically generated French B2B demo products."""
    # Check exact curated catalog first
    if parsed.query_key in DEMO_CATALOG and supplier_id in DEMO_CATALOG[parsed.query_key]:
        return DEMO_CATALOG[parsed.query_key][supplier_id]

    # Check alias without "galaxy" (e.g. "batterie:samsung galaxy s22 ultra" -> "batterie:samsung s22 ultra")
    alt_key = parsed.query_key.replace(" galaxy ", " ")
    if alt_key in DEMO_CATALOG and supplier_id in DEMO_CATALOG[alt_key]:
        return DEMO_CATALOG[alt_key][supplier_id]

    # Deterministic realistic synthesis for any arbitrary model entered in Demo Mode
    seed = int(hashlib.md5(f"{parsed.query_key}:{supplier_id}".encode()).hexdigest()[:8], 16)
    jitter = ((seed % 15) - 7) / 100.0  # -7% .. +7%
    model_title = parsed.device_model.title()
    clean_base = base_url.rstrip("/")

    if parsed.part_category == "ecran":
        is_pro_or_ultra = any(k in parsed.device_model for k in ("pro", "ultra", "fold", "flip"))
        base_lcd = 22.0 if is_pro_or_ultra else 14.0
        base_oled = 55.0 if is_pro_or_ultra else 28.0
        base_recond = 110.0 if is_pro_or_ultra else 62.0
        base_orig = 175.0 if is_pro_or_ultra else 96.0

        items = [
            {
                "title": f"Écran Complet {model_title} — Compatible LCD Incell",
                "price_ht": round(base_lcd * (1.0 + jitter), 2),
                "in_stock": True,
                "url": f"{clean_base}/recherche?q={parsed.search_terms.replace(' ', '+')}",
            },
            {
                "title": f"Écran Complet {model_title} — Soft OLED Compatible",
                "price_ht": round(base_oled * (1.0 + jitter), 2),
                "in_stock": True,
                "url": f"{clean_base}/recherche?q={parsed.search_terms.replace(' ', '+')}",
            },
        ]
        if supplier_id in ("utopya", "deshgsm", "mobilax"):
            items.append(
                {
                    "title": f"Écran Complet {model_title} — Original Reconditionné (ReLife)",
                    "price_ht": round(base_recond * (1.0 + jitter), 2),
                    "in_stock": True,
                    "url": f"{clean_base}/recherche?q={parsed.search_terms.replace(' ', '+')}",
                }
            )
        if supplier_id in ("utopya", "lcd_phone", "tout_pour_phone"):
            items.append(
                {
                    "title": f"Écran Complet {model_title} — Service Pack Original Officiel",
                    "price_ht": round(base_orig * (1.0 + jitter), 2),
                    "in_stock": (seed % 5 != 0),
                    "url": f"{clean_base}/recherche?q={parsed.search_terms.replace(' ', '+')}",
                }
            )
        return items

    if parsed.part_category == "batterie":
        items = [
            {
                "title": f"Batterie {model_title} — Compatible Standard",
                "price_ht": round(9.50 * (1.0 + jitter), 2),
                "in_stock": True,
                "url": f"{clean_base}/recherche?q={parsed.search_terms.replace(' ', '+')}",
            },
            {
                "title": f"Batterie {model_title} — Haute Capacité Sans Message (ECO Fix)",
                "price_ht": round(14.50 * (1.0 + jitter), 2),
                "in_stock": True,
                "url": f"{clean_base}/recherche?q={parsed.search_terms.replace(' ', '+')}",
            },
        ]
        if supplier_id in ("utopya", "lcd_phone", "deshgsm", "mobilax"):
            items.append(
                {
                    "title": f"Batterie {model_title} — Service Pack Origine Constructeur",
                    "price_ht": round(21.00 * (1.0 + jitter), 2),
                    "in_stock": True,
                    "url": f"{clean_base}/recherche?q={parsed.search_terms.replace(' ', '+')}",
                }
            )
        return items

    # Connecteur / Vitre arrière / Caméra / Autre
    base_comp = {"connecteur": 6.50, "vitre_arriere": 11.00, "camera": 18.00}.get(
        parsed.part_category, 12.00
    )
    base_orig = {"connecteur": 15.00, "vitre_arriere": 29.00, "camera": 42.00}.get(
        parsed.part_category, 26.00
    )
    return [
        {
            "title": f"{parsed.part_label} {model_title} — Compatible",
            "price_ht": round(base_comp * (1.0 + jitter), 2),
            "in_stock": True,
            "url": f"{clean_base}/recherche?q={parsed.search_terms.replace(' ', '+')}",
        },
        {
            "title": f"{parsed.part_label} {model_title} — Origine / Service Pack",
            "price_ht": round(base_orig * (1.0 + jitter), 2),
            "in_stock": True,
            "url": f"{clean_base}/recherche?q={parsed.search_terms.replace(' ', '+')}",
        },
    ]
