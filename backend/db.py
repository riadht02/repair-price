"""SQLite storage layer for STATION M Devis Rapide.

Stores suppliers, editable HT->TTC pricing rules, global settings,
cached supplier prices, and recent counter search history.
"""

from __future__ import annotations

from email.utils import parsedate_to_datetime
from http.cookies import CookieError, SimpleCookie
import json
import os
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

from backend import product_quality

from backend.classifier import (
    MIN_PART_PRICE_HT, ParsedQuery, QUALITY_META, is_plausible_part_price, screen_offer_title, title_matches_query,
)

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("REPAIR_PRICE_DATA_DIR", str(BASE_DIR / "data")))
SESSIONS_DIR = DATA_DIR / "sessions"
DB_PATH = DATA_DIR / "repair_price.db"

_WAL_LOCK = threading.Lock()
_WAL_CONFIGURED: set[str] = set()

TOUT_POUR_PHONE_DOOFINDER_URL = (
    "https://eu1-search.doofinder.com/6/68c56193f74e9e0cbe8e851e9021bd61/_search?query={query}&rpp=30&page=1"
)
TOUT_POUR_PHONE_NOTES = (
    "Recherche Doofinder v6 + tarifs Pro HT lus sur fiches produit (cdcDatalayer) avec votre session B2B connectée."
)


DEFAULT_SUPPLIERS: list[dict[str, Any]] = [
    {
        "id": "deshgsm",
        "name": "DeshGSM",
        "base_url": "https://deshgsm.com",
        "search_url": "https://deshgsm.com/search?q={query}",
        "login_url": "https://deshgsm.com/account/login",
        "platform": "shopify",
        "enabled": 1,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 1,
        "notes": "Shopify B2B — recherche directe /collections/<marque>/<modele> prioritaire + fallback /search?q=.",
    },
    {
        "id": "utopya",
        "name": "Utopya",
        "base_url": "https://www.utopya.fr",
        "search_url": "https://www.utopya.fr/catalogsearch/result/?q={query}",
        "login_url": "https://www.utopya.fr/customer/account/login/",
        "platform": "magento",
        "enabled": 1,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 2,
        "notes": "Magento 2 + Mirasvit — résultats très propres (ReLife, LTPS SPARK/Prime, Soft OLED BOLT, Service Pack).",
    },
    {
        "id": "tout_pour_phone",
        "name": "Tout-Pour-Phone",
        "base_url": "https://www.tout-pour-phone.com",
        "search_url": TOUT_POUR_PHONE_DOOFINDER_URL,
        "login_url": "https://www.tout-pour-phone.com/connexion",
        "platform": "doofinder",
        "enabled": 1,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 3,
        "notes": TOUT_POUR_PHONE_NOTES,
    },
    {
        "id": "mobilax",
        "name": "Mobilax",
        "base_url": "https://www.mobilax.fr",
        "search_url": "https://www.mobilax.fr/search/{query_path}/0/search-product",
        "login_url": "https://www.mobilax.fr/login",
        "platform": "mobilax",
        "enabled": 1,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 4,
        "notes": "Next.js B2B — recherche ciblée /search/<requete>/0/search-product (connexion pro requise).",
    },
    {
        "id": "lcd_phone",
        "name": "LCD-Phone",
        "base_url": "https://lcd-phone.com",
        "search_url": "https://lcd-phone.com/fr/recherche?controller=search&s={query}",
        "login_url": "https://lcd-phone.com/fr/connexion",
        "platform": "prestashop",
        "enabled": 1,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 5,
        "notes": "PrestaShop B2B — connexion pro requise (https://lcd-phone.com/fr/connexion).",
    },
    {
        "id": "pieces2mobile",
        "name": "Pieces2Mobile",
        "base_url": "https://www.pieces2mobile.com",
        "search_url": "https://www.pieces2mobile.com/catalogsearch/result/?q={query}",
        "login_url": "https://www.pieces2mobile.com/customer/account/login/",
        "platform": "magento",
        "enabled": 1,
        "requires_auth": 0,
        "price_tax_type": "TTC",
        "priority": 6,
        "notes": "Magento 2 — tarifs publics TTC convertis automatiquement en HT pour la médiane.",
    },
    {
        "id": "jensmobiles",
        "name": "Jen's Mobiles",
        "base_url": "https://www.jensmobiles.fr",
        "search_url": "https://www.jensmobiles.fr/dhtml/resultat_recherche.php?keywords={query}",
        "login_url": "https://www.jensmobiles.fr/dhtml/acces.php",
        "platform": "jensmobiles",
        "enabled": 1,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 7,
        "notes": "Grossiste B2B PHP (/dhtml/) — gammes Ori Reconditionné, Hard OLED, Incell FHD RJ, LTPS.",
    },
    {
        "id": "axesspop",
        "name": "AxessPOP",
        "base_url": "https://www.axesspop.com",
        "search_url": "https://www.axesspop.com/recherche?controller=search&orderby=position&orderway=desc&search_query={model_only}&submit_search=",
        "login_url": "https://www.axesspop.com/connexion?back=my-account",
        "platform": "axesspop",
        "enabled": 1,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 8,
        "notes": "PrestaShop B2B — recherche par modèle ({model_only}) car les écrans sont libellés « LCD + VITRE TACTILE ».",
    },
    {
        "id": "france_access",
        "name": "France Access",
        "base_url": "https://france-access.fr",
        "search_url": "https://france-access.fr/recherche?s={query}",
        "login_url": "https://france-access.fr/authentification?back=my-account",
        "platform": "prestashop",
        "enabled": 1,
        "requires_auth": 0,
        "price_tax_type": "HT",
        "priority": 9,
        "notes": "PrestaShop (Rubiktheme) — tarifs visibles directement, filtrage sur #js-product-list.",
    },
    {
        "id": "world_itech",
        "name": "World iTech",
        "base_url": "https://www.world-itech.com",
        "search_url": "https://eu1-search.doofinder.com/6/6ff8a3b30abd9f279a2f09a415dd1f67/_search?query={query}&rpp=30&page=1",
        "login_url": "https://www.world-itech.com/fr/connexion",
        "platform": "doofinder",
        "enabled": 0,
        "requires_auth": 0,
        "price_tax_type": "TTC",
        "priority": 10,
        "notes": "API Doofinder v6 — tarifs publics TTC détail (non prix de gros). Compte pro/client : world-itech.com/fr/connexion.",
    },
    {
        "id": "sosav",
        "name": "SOSav",
        "base_url": "https://www.sosav.fr",
        "search_url": "https://www.sosav.fr/store/recherche?controller=search&s={query}",
        "login_url": "https://www.sosav.fr/store/connexion",
        "platform": "prestashop",
        "enabled": 0,
        "requires_auth": 0,
        "price_tax_type": "TTC",
        "priority": 11,
        "notes": "PrestaShop FR — tarifs publics TTC détail (non prix de gros), convertis automatiquement en HT si activé.",
    },
    {
        "id": "brico_phone",
        "name": "Brico-Phone",
        "base_url": "https://www.brico-phone.com",
        "search_url": "https://photos.bricophone.de/recherche/pub/search?shop=brico-prod&q={query}&page=1",
        "login_url": "https://www.brico-phone.com/connexion",
        "platform": "bricophone",
        "enabled": 0,
        "requires_auth": 0,
        "price_tax_type": "TTC",
        "priority": 12,
        "notes": "API recherche JSON Brico-Phone (~115 ms) — tarifs publics TTC détail (non prix de gros).",
    },
    {
        "id": "m_electronique",
        "name": "M-Électronique",
        "base_url": "https://m-electronique.fr",
        "search_url": "https://m-electronique.fr/globalflexit/ajax/modules/search/ajax_search.php?q={query}",
        "login_url": "https://m-electronique.fr/fr/se-connecter.html",
        "platform": "melectronique",
        "enabled": 0,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 13,
        "notes": "Grossiste B2B HT — créez votre compte pro sur m-electronique.fr puis connectez votre session avant d'activer.",
    },
    {
        "id": "foneday",
        "name": "Foneday",
        "base_url": "https://foneday.shop",
        "search_url": "https://ms-67af32da8d0e-898.fra.meilisearch.io/indexes/articles/search?q={query}",
        "login_url": "https://foneday.shop/fr/login",
        "platform": "foneday",
        "enabled": 0,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 14,
        "notes": "Grossiste européen B2B HT (catalogue anglais Meilisearch + prix session). Créez un compte pro avant d'activer.",
    },
    {
        "id": "cpix",
        "name": "cPix",
        "base_url": "https://cpix.fr",
        "search_url": "https://cpix.fr/recherche?controller=search&s={query}",
        "login_url": "https://cpix.fr/connexion",
        "platform": "prestashop",
        "enabled": 0,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 15,
        "notes": "PrestaShop FR (Toulouse) — compte pro pour tarifs HT. Accès filtré géo hors France (à tester en boutique).",
    },
    {
        "id": "horepa",
        "name": "Horepa",
        "base_url": "https://horepa.fr",
        "search_url": "https://horepa.fr/fr/catalogsearch/result/?q={query}",
        "login_url": "https://horepa.fr/fr/customer/account/login/",
        "platform": "magento",
        "enabled": 0,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 16,
        "notes": "Magento 2 FR (HorePro B2B HT) — protégé Cloudflare : connectez-vous via « Ouvrir Chrome » / Connecter-Chrome-B2B.bat.",
    },
    {
        "id": "mypart",
        "name": "MyPart",
        "base_url": "https://www.mypart.fr",
        "search_url": "https://www.mypart.fr/recherche?controller=search&s={query}",
        "login_url": "https://www.mypart.fr/connexion",
        "platform": "prestashop",
        "enabled": 0,
        "requires_auth": 1,
        "price_tax_type": "HT",
        "priority": 17,
        "notes": "PrestaShop B2B HT — protégé Cloudflare : connectez-vous via « Ouvrir Chrome » / Connecter-Chrome-B2B.bat.",
    },
]

# Calibrated default rules for HT supplier prices -> TTC customer prices.
# Verified against the iPhone 14 Plus reference:
#   - LCD premier prix: 15€ HT * 1.20 = 18€ TTC + 22€ MO = 40€ client
#   - OLED compatible:  25€ HT * 1.20 = 30€ TTC + 40€ MO = 70€ client
#   - Original / SP:   100€ HT * 1.20 = 120€ TTC + 20€ MO = 140€ client
DEFAULT_PRICING_RULES: list[dict[str, Any]] = [
    {
        "part_category": "ecran",
        "quality_tier": "premier_prix",
        "label": "Écran — Premier prix (LCD / Incell)",
        "min_ht": 0.0,
        "max_ht": 40.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 22.0,
        "min_margin_eur": 20.0,
        "rounding_mode": "nearest_5",
        "sort_order": 10,
    },
    {
        "part_category": "ecran",
        "quality_tier": "oled_compatible",
        "label": "Écran — OLED Compatible (Soft / Hard OLED)",
        "min_ht": 0.0,
        "max_ht": 80.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 40.0,
        "min_margin_eur": 35.0,
        "rounding_mode": "nearest_5",
        "sort_order": 20,
    },
    {
        "part_category": "ecran",
        "quality_tier": "original_recond",
        "label": "Écran — Original Reconditionné (ReLife / Pulled)",
        "min_ht": 0.0,
        "max_ht": 160.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 30.0,
        "min_margin_eur": 25.0,
        "rounding_mode": "nearest_5",
        "sort_order": 30,
    },
    {
        "part_category": "ecran",
        "quality_tier": "original",
        "label": "Écran — Original / Service Pack (0 – 180 € HT)",
        "min_ht": 0.0,
        "max_ht": 180.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 20.0,
        "min_margin_eur": 20.0,
        "rounding_mode": "nearest_5",
        "sort_order": 40,
    },
    {
        "part_category": "ecran",
        "quality_tier": "all",
        "label": "Écran — Haut de gamme (> 180 € HT)",
        "min_ht": 180.01,
        "max_ht": 9999.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 45.0,
        "min_margin_eur": 40.0,
        "rounding_mode": "nearest_5",
        "sort_order": 50,
    },
    {
        "part_category": "ecran",
        "quality_tier": "all",
        "label": "Écran — Règle générique de secours",
        "min_ht": 0.0,
        "max_ht": 9999.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 35.0,
        "min_margin_eur": 25.0,
        "rounding_mode": "nearest_5",
        "sort_order": 60,
    },
    {
        "part_category": "batterie",
        "quality_tier": "compatible",
        "label": "Batterie — Compatible Standard",
        "min_ht": 0.0,
        "max_ht": 9999.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 25.0,
        "min_margin_eur": 22.0,
        "rounding_mode": "nearest_5",
        "sort_order": 70,
    },
    {
        "part_category": "batterie",
        "quality_tier": "sans_message",
        "label": "Batterie — Sans Message / Haute Capacité",
        "min_ht": 0.0,
        "max_ht": 9999.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 32.0,
        "min_margin_eur": 28.0,
        "rounding_mode": "nearest_5",
        "sort_order": 80,
    },
    {
        "part_category": "batterie",
        "quality_tier": "original",
        "label": "Batterie — Origine / Service Pack",
        "min_ht": 0.0,
        "max_ht": 9999.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 30.0,
        "min_margin_eur": 25.0,
        "rounding_mode": "nearest_5",
        "sort_order": 90,
    },
    {
        "part_category": "connecteur",
        "quality_tier": "all",
        "label": "Connecteur de charge — Toutes qualités",
        "min_ht": 0.0,
        "max_ht": 9999.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 35.0,
        "min_margin_eur": 30.0,
        "rounding_mode": "nearest_5",
        "sort_order": 100,
    },
    {
        "part_category": "vitre_arriere",
        "quality_tier": "all",
        "label": "Vitre arrière / Châssis — Toutes qualités",
        "min_ht": 0.0,
        "max_ht": 9999.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 40.0,
        "min_margin_eur": 35.0,
        "rounding_mode": "nearest_5",
        "sort_order": 110,
    },
    {
        "part_category": "camera",
        "quality_tier": "all",
        "label": "Caméra / Lentille — Toutes qualités",
        "min_ht": 0.0,
        "max_ht": 9999.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 30.0,
        "min_margin_eur": 25.0,
        "rounding_mode": "nearest_5",
        "sort_order": 120,
    },
    {
        "part_category": "autre",
        "quality_tier": "all",
        "label": "Autre pièce — Règle par défaut",
        "min_ht": 0.0,
        "max_ht": 9999.0,
        "apply_tva": 1,
        "multiplier": 1.0,
        "fixed_labor": 30.0,
        "min_margin_eur": 25.0,
        "rounding_mode": "nearest_5",
        "sort_order": 130,
    },
]

DEFAULT_SETTINGS: dict[str, str] = {
    "shop_name": "STATION M",
    "tva_rate": "20",
    "cache_ttl_hours": "1",
    "supplier_timeout_sec": "6",
    "default_rounding_mode": "nearest_5",
    "demo_mode": "off",  # "off" (Live B2B par défaut), "on" (Mode Démo explicite), ou "auto"
    "shipping_fee_ht": "5.0",  # Quote-part frais de port HT par pièce / commande
    "warranty_reserve_pct": "5",  # Provision casse / SAV (%) sur le coût d'achat TTC
    "bundle_discount_eur": "15",  # Remise pack multi-pièces TTC dès la 2e pièce
    "usb_auto_search": "off",  # "off" (Option A bandeau 1 clic) ou "on" (auto-lancement au branchement)
}


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(SESSIONS_DIR, 0o700)
    except OSError:
        pass


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    ensure_dirs()
    path = db_path or DB_PATH
    resolved_key = str(path.resolve())
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    if resolved_key not in _WAL_CONFIGURED:
        with _WAL_LOCK:
            if resolved_key not in _WAL_CONFIGURED:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                _WAL_CONFIGURED.add(resolved_key)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(db_path: Path | None = None) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS suppliers (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                base_url TEXT NOT NULL,
                search_url TEXT NOT NULL,
                login_url TEXT NOT NULL DEFAULT '',
                platform TEXT NOT NULL DEFAULT 'generic',
                enabled INTEGER NOT NULL DEFAULT 1,
                requires_auth INTEGER NOT NULL DEFAULT 1,
                price_tax_type TEXT NOT NULL DEFAULT 'HT',
                priority INTEGER NOT NULL DEFAULT 10,
                notes TEXT NOT NULL DEFAULT '',
                last_latency_ms INTEGER,
                last_status TEXT NOT NULL DEFAULT 'idle',
                last_checked_at REAL,
                last_message TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS pricing_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                part_category TEXT NOT NULL,
                quality_tier TEXT NOT NULL DEFAULT 'all',
                label TEXT NOT NULL,
                min_ht REAL NOT NULL DEFAULT 0.0,
                max_ht REAL NOT NULL DEFAULT 9999.0,
                apply_tva INTEGER NOT NULL DEFAULT 1,
                multiplier REAL NOT NULL DEFAULT 1.0,
                fixed_labor REAL NOT NULL DEFAULT 30.0,
                min_margin_eur REAL NOT NULL DEFAULT 20.0,
                rounding_mode TEXT NOT NULL DEFAULT 'nearest_5',
                sort_order INTEGER NOT NULL DEFAULT 100
            );

            CREATE TABLE IF NOT EXISTS price_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                query_key TEXT NOT NULL,
                supplier_id TEXT NOT NULL,
                supplier_name TEXT NOT NULL,
                product_title TEXT NOT NULL,
                product_url TEXT NOT NULL DEFAULT '',
                sku TEXT NOT NULL DEFAULT '',
                price_ht REAL NOT NULL,
                in_stock INTEGER NOT NULL DEFAULT 1,
                quality_tier TEXT NOT NULL,
                quality_label TEXT NOT NULL,
                raw_source TEXT NOT NULL DEFAULT 'live',
                fetched_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_price_cache_query
                ON price_cache (query_key, supplier_id);

            CREATE TABLE IF NOT EXISTS product_quality (
                product_id TEXT PRIMARY KEY,
                supplier_id TEXT NOT NULL,
                signature TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                checked_at REAL NOT NULL DEFAULT 0,
                reference TEXT NOT NULL DEFAULT '',
                reference_at REAL NOT NULL DEFAULT 0,
                manual_tier TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS search_misses (
                query_key TEXT NOT NULL,
                supplier_id TEXT NOT NULL,
                demo INTEGER NOT NULL,
                status TEXT NOT NULL,
                checked_at REAL NOT NULL,
                session_epoch INTEGER NOT NULL,
                PRIMARY KEY (query_key, supplier_id, demo)
            );

            CREATE TABLE IF NOT EXISTS catalog_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                supplier_id TEXT NOT NULL,
                product_title TEXT NOT NULL,
                sku TEXT NOT NULL DEFAULT '',
                product_url TEXT NOT NULL DEFAULT '',
                price_ht REAL NOT NULL,
                in_stock INTEGER NOT NULL DEFAULT 1,
                updated_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_catalog_supplier_price
                ON catalog_items (supplier_id, price_ht);

            CREATE TABLE IF NOT EXISTS search_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                raw_query TEXT NOT NULL,
                query_key TEXT NOT NULL,
                part_category TEXT NOT NULL,
                device_model TEXT NOT NULL,
                offers_count INTEGER NOT NULL DEFAULT 0,
                best_client_price REAL,
                searched_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS search_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                raw_query TEXT NOT NULL,
                query_key TEXT NOT NULL,
                part_category TEXT NOT NULL,
                device_model TEXT NOT NULL,
                searched_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_search_events_time
                ON search_events (searched_at DESC);

            CREATE INDEX IF NOT EXISTS idx_search_events_key
                ON search_events (query_key, searched_at DESC);

            CREATE TABLE IF NOT EXISTS price_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                query_key TEXT NOT NULL,
                part_category TEXT NOT NULL,
                device_model TEXT NOT NULL,
                quality_tier TEXT NOT NULL,
                quality_label TEXT NOT NULL,
                recorded_day TEXT NOT NULL,
                recorded_at REAL NOT NULL,
                median_ht REAL NOT NULL,
                min_ht REAL NOT NULL,
                max_ht REAL NOT NULL,
                client_price_ttc REAL NOT NULL,
                supplier_count INTEGER NOT NULL DEFAULT 1,
                offer_count INTEGER NOT NULL DEFAULT 1,
                best_supplier TEXT NOT NULL DEFAULT '',
                UNIQUE(query_key, quality_tier, recorded_day)
            );

            CREATE INDEX IF NOT EXISTS idx_price_history_query_day
                ON price_history (query_key, quality_tier, recorded_day DESC);

            CREATE INDEX IF NOT EXISTS idx_price_history_model_day
                ON price_history (device_model, part_category, recorded_day DESC);

            CREATE TABLE IF NOT EXISTS device_visuals (
                model_key TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                front_file TEXT NOT NULL DEFAULT '',
                back_file TEXT NOT NULL DEFAULT '',
                combined INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT '',
                source_url TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL
            );
            """
        )

        # Safe incremental column migration for existing shop SQLite databases
        history_columns = {r[1] for r in conn.execute("PRAGMA table_info(price_history)")}
        for name in ("median_ttc", "min_ttc", "max_ttc"):
            if name not in history_columns:
                conn.execute(f"ALTER TABLE price_history ADD COLUMN {name} REAL")
        columns = {r[1] for r in conn.execute("PRAGMA table_info(price_cache)")}
        if "price_ttc" not in columns:
            conn.execute("ALTER TABLE price_cache ADD COLUMN price_ttc REAL")
        if "matched_ref" not in columns:
            conn.execute("ALTER TABLE price_cache ADD COLUMN matched_ref TEXT")
        if "quality_badge" not in columns:
            conn.execute("ALTER TABLE price_cache ADD COLUMN quality_badge TEXT NOT NULL DEFAULT ''")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(suppliers)").fetchall()}
        if "pause_until" not in cols:
            conn.execute("ALTER TABLE suppliers ADD COLUMN pause_until REAL NOT NULL DEFAULT 0")
        if "session_epoch" not in cols:
            conn.execute("ALTER TABLE suppliers ADD COLUMN session_epoch INTEGER NOT NULL DEFAULT 0")
        if "last_message" not in cols:
            conn.execute("ALTER TABLE suppliers ADD COLUMN last_message TEXT NOT NULL DEFAULT ''")
        if "auto_login_paused" not in cols:
            conn.execute("ALTER TABLE suppliers ADD COLUMN auto_login_paused INTEGER NOT NULL DEFAULT 0")
            conn.execute("UPDATE suppliers SET auto_login_paused=1 WHERE last_message='Session déconnectée'")

        # Seed settings
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (k, v),
            )

        # Migrate the former preview-only cache default once. Preserve custom durations.
        if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
            conn.execute("UPDATE settings SET value='1' WHERE key='cache_ttl_hours' AND value='24'")
            conn.execute("PRAGMA user_version=1")

        # Seed default suppliers
        for sup in DEFAULT_SUPPLIERS:
            conn.execute(
                """
                INSERT OR IGNORE INTO suppliers
                    (id, name, base_url, search_url, login_url, platform, enabled,
                     requires_auth, price_tax_type, priority, notes)
                VALUES
                    (:id, :name, :base_url, :search_url, :login_url, :platform, :enabled,
                     :requires_auth, :price_tax_type, :priority, :notes)
                """,
                sup,
            )

        # Auto-migrate existing shop databases for Tout-Pour-Phone -> hybrid Doofinder discovery + Pro HT product page pricing
        conn.execute(
            """
            UPDATE suppliers
            SET search_url = ?, platform = 'doofinder', requires_auth = 1, price_tax_type = 'HT', notes = ?
            WHERE id = 'tout_pour_phone'
              AND (
                  search_url LIKE '%tout-pour-phone.com/recherche%'
                  OR platform = 'prestashop'
                  OR requires_auth = 0
                  OR price_tax_type = 'TTC'
              )
            """,
            (TOUT_POUR_PHONE_DOOFINDER_URL, TOUT_POUR_PHONE_NOTES),
        )

        # Auto-remove dead world_mobile (world-mobile.fr NXDOMAIN) on existing shop databases
        cur_wm = conn.execute(
            "DELETE FROM suppliers WHERE id = 'world_mobile' AND base_url LIKE '%world-mobile.fr%'"
        )
        if cur_wm.rowcount:
            conn.execute("DELETE FROM price_cache WHERE supplier_id = 'world_mobile'")
            conn.execute("DELETE FROM catalog_items WHERE supplier_id = 'world_mobile'")
            clear_session_cookies("world_mobile")

        # Auto-migrate LCD-Phone from wrong Magento URLs to PrestaShop (/fr/connexion & /fr/recherche)
        conn.execute(
            """
            UPDATE suppliers
            SET login_url = 'https://lcd-phone.com/fr/connexion',
                search_url = 'https://lcd-phone.com/fr/recherche?controller=search&s={query}',
                platform = 'prestashop',
                notes = 'PrestaShop B2B — connexion pro requise (https://lcd-phone.com/fr/connexion).'
            WHERE id = 'lcd_phone'
              AND (login_url LIKE '%customer/account/login%' OR search_url LIKE '%catalogsearch%' OR platform = 'magento')
            """
        )

        # Seed default pricing rules if empty
        count = conn.execute("SELECT COUNT(*) FROM pricing_rules").fetchone()[0]
        if count == 0:
            for rule in DEFAULT_PRICING_RULES:
                conn.execute(
                    """
                    INSERT INTO pricing_rules
                        (part_category, quality_tier, label, min_ht, max_ht, apply_tva,
                         multiplier, fixed_labor, min_margin_eur, rounding_mode, sort_order)
                    VALUES
                        (:part_category, :quality_tier, :label, :min_ht, :max_ht, :apply_tva,
                         :multiplier, :fixed_labor, :min_margin_eur, :rounding_mode, :sort_order)
                    """,
                    rule,
                )


def get_settings(db_path: Path | None = None) -> dict[str, str]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        result = dict(DEFAULT_SETTINGS)
        for row in rows:
            result[row["key"]] = row["value"]
        return result


def update_settings(updates: dict[str, Any], db_path: Path | None = None) -> dict[str, str]:
    with get_conn(db_path) as conn:
        for k, v in updates.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(k), str(v)),
            )
    return get_settings(db_path)


_candidate_session: ContextVar[tuple[str, Path] | None] = ContextVar("candidate_session", default=None)


@contextmanager
def candidate_session(supplier_id: str) -> Iterator[Path]:
    """Isolate an onboarding attempt from concurrent searches and the installed session."""
    ensure_dirs()
    with tempfile.TemporaryDirectory(dir=SESSIONS_DIR) as directory:
        path = Path(directory) / "candidate.json"
        token = _candidate_session.set((supplier_id, path))
        try:
            yield path
        finally:
            _candidate_session.reset(token)


def install_session(supplier_id: str, candidate: Path, epoch: int, status: str, message: str) -> bool:
    with get_conn() as conn:
        changed = conn.execute(
            "UPDATE suppliers SET session_epoch=session_epoch+1, auto_login_paused=0, last_status=?, last_message=?, last_checked_at=? "
            "WHERE id=? AND session_epoch=?",
            (status, message, time.time(), supplier_id, epoch),
        ).rowcount
        if changed:
            os.replace(candidate, _installed_session_file(supplier_id))
    return bool(changed)


def disconnect_session(supplier_id: str) -> None:
    with get_conn() as conn:
        _invalidate_supplier_cache(conn, supplier_id)
        conn.execute("UPDATE suppliers SET session_epoch=session_epoch+1, auto_login_paused=1, last_status='disconnected', "
                     "last_message='Session déconnectée', last_checked_at=? WHERE id=?", (time.time(), supplier_id))
        clear_session_cookies(supplier_id)


def supplier_traffic_state(supplier_id: str) -> tuple[float, int]:
    with get_conn() as conn:
        row = conn.execute("SELECT pause_until, session_epoch FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
    return (row[0], row[1]) if row else (0.0, -1)


def supplier_pause_until(supplier_id: str) -> float:
    return supplier_traffic_state(supplier_id)[0]


def pause_supplier(supplier_id: str, until: float) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE suppliers SET pause_until=MAX(pause_until, ?) WHERE id=?", (until, supplier_id))


def session_file_for(supplier_id: str) -> Path:
    candidate = _candidate_session.get()
    if candidate and candidate[0] == supplier_id:
        return candidate[1]
    return _installed_session_file(supplier_id)


def _installed_session_file(supplier_id: str) -> Path:
    safe = "".join(c for c in supplier_id if c.isalnum() or c in ("_", "-"))
    return SESSIONS_DIR / f"{safe}.json"


def has_saved_session(supplier_id: str) -> bool:
    sf = session_file_for(supplier_id)
    if not sf.exists():
        return False
    try:
        data = json.loads(sf.read_text(encoding="utf-8"))
        return bool(data.get("cookie_header") or data.get("cookies") or data.get("bearer_token") or data.get("refresh_token"))
    except (OSError, json.JSONDecodeError):
        return False


def _session_cookies(data: dict[str, Any]) -> list[dict[str, Any]]:
    if data.get("cookie_header"):
        pairs = (part.strip().partition("=") for part in data["cookie_header"].split(";"))
        return [{"name": name, "value": value} for name, sep, value in pairs if sep and name]
    cookies = data.get("cookies") or []
    return [c for c in cookies if isinstance(c, dict) and isinstance(c.get("name"), str)
            and c["name"] and isinstance(c.get("value"), str)]


def _cookie_matches(cookie, target, now):
    try:
        expiry = float(cookie.get("expires", cookie.get("expirationDate", -1)))
    except (ValueError, TypeError):
        return False
    if 0 <= expiry <= now:
        return False
    if target is None:
        return True
    domain = str(cookie.get("domain") or "").lower().lstrip(".")
    host = target.hostname or ""
    if domain and host != domain and (cookie.get("hostOnly") or not host.endswith("." + domain)):
        return False
    path = cookie.get("path") or "/"
    if not isinstance(path, str):
        return False
    request_path = target.path or "/"
    return (not cookie.get("secure") or target.scheme == "https") and (
        request_path == path or request_path.startswith(path.rstrip("/") + "/")
    )


def get_session_cookie_header(supplier_id: str, url: str | None = None) -> str:
    try:
        data = json.loads(session_file_for(supplier_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    target = urlsplit(url) if url else None
    now = time.time()
    cookies = [c for c in _session_cookies(data) if _cookie_matches(c, target, now)]
    cookies.sort(key=lambda c: len(c.get("path") or "/"), reverse=True)
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies)


def apply_cookie_renewals(supplier_id, url, sent, set_cookies, epoch):
    """Apply supplier-issued replacements to the matching cookies used on this request."""
    target = urlsplit(url)
    sent_pairs = {part.strip() for part in sent.split(";")}
    updates = []
    for line in set_cookies:
        try:
            jar = SimpleCookie()
            jar.load(line)
            for name, morsel in jar.items():
                domain = morsel["domain"].lower().lstrip(".")
                if domain and domain not in (target.hostname, (target.hostname or "").removeprefix("www.")):
                    continue
                expires = -1
                if morsel["max-age"]:
                    expires = max(0, time.time() + int(morsel["max-age"]))
                elif morsel["expires"]:
                    expires = parsedate_to_datetime(morsel["expires"]).timestamp()
                path = morsel["path"] or target.path.rpartition("/")[0] or "/"
                updates.append((name, morsel.value, path, expires, bool(morsel["secure"])))
        except (CookieError, ValueError, TypeError, OverflowError):
            continue
    if not updates:
        return
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT session_epoch FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
        if not row or row[0] != epoch:
            return
        path = session_file_for(supplier_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        cookies = _session_cookies(data)
        changed = False
        for name, value, scope, expires, secure in updates:
            for cookie in cookies:
                if (cookie["name"] != name or f"{name}={cookie['value']}" not in sent_pairs
                        or (cookie.get("path") or "/") != scope or not _cookie_matches(cookie, target, time.time())):
                    continue
                cookie.update(value=value, expires=expires, secure=secure)
                changed = True
        if changed:
            data.pop("cookie_header", None)
            data["cookies"] = cookies
            _write_session_file(path, data)


def _decode_jwt_payload(token: str) -> dict[str, Any]:
    import base64

    parts = token.split(".")
    if len(parts) != 3:
        return {}
    b64 = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        raw = base64.urlsafe_b64decode(b64.encode("ascii"))
        obj = json.loads(raw.decode("utf-8", errors="replace"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _parse_positive_int_id(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val if val > 0 else None
    s = str(val).strip()
    if s.isdigit():
        num = int(s)
        return num if num > 0 else None
    return None


def _extract_customer_id_from_obj(obj: Any) -> int | None:
    if not isinstance(obj, dict):
        return None
    data_sub = obj.get("data") if isinstance(obj.get("data"), dict) else {}
    candidates = (
        obj,
        data_sub,
        obj.get("user") if isinstance(obj.get("user"), dict) else {},
        obj.get("customer") if isinstance(obj.get("customer"), dict) else {},
        data_sub.get("user") if isinstance(data_sub.get("user"), dict) else {},
        data_sub.get("customer") if isinstance(data_sub.get("customer"), dict) else {},
    )
    for src in candidates:
        for k in ("id_customer", "customer_id", "customerId", "id", "user_id", "userId", "sub"):
            cid = _parse_positive_int_id(src.get(k))
            if cid is not None:
                return cid
    return None


def _find_jwt_in_text(text: str) -> str:
    import re
    import urllib.parse

    if not text:
        return ""
    for candidate in (text, urllib.parse.unquote(text)):
        m = re.search(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,}", candidate)
        if m:
            return m.group(0)
    return ""


def get_session_bearer_info(supplier_id: str) -> dict[str, Any]:
    """Extract a JWT Bearer token, refresh_token, and decoded metadata (customer_id, exp) from a supplier session file."""
    sf = session_file_for(supplier_id)
    if not sf.exists():
        return {}
    try:
        data = json.loads(sf.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    token = ""
    if data.get("bearer_token"):
        token = _find_jwt_in_text(str(data["bearer_token"]))
    if not token and data.get("cookies"):
        for c in data["cookies"]:
            if isinstance(c, dict) and c.get("value") and _cookie_matches(c, None, time.time()):
                found = _find_jwt_in_text(str(c["value"]))
                if found:
                    token = found
                    break
    if not token and data.get("cookie_header"):
        token = _find_jwt_in_text(str(data["cookie_header"]))

    refresh_token = str(data.get("refresh_token") or "").strip()
    has_cookies = any(_cookie_matches(c, None, time.time()) for c in _session_cookies(data))

    if not token and not refresh_token and not has_cookies:
        return {}

    payload = _decode_jwt_payload(token) if token else {}
    exp = payload.get("exp")
    expired = (not token) or (isinstance(exp, (int, float)) and float(exp) < (time.time() + 45))
    customer_id = _parse_positive_int_id(data.get("customer_id")) or _extract_customer_id_from_obj(payload)
    return {
        "token": token,
        "refresh_token": refresh_token,
        "has_refresh": bool(refresh_token or has_cookies),
        "customer_id": customer_id,
        "exp": exp,
        "expired": expired,
    }


def save_session_cookies(
    supplier_id: str,
    *,
    cookie_header: str | None = None,
    cookies: list[dict[str, Any]] | None = None,
    bearer_token: str | None = None,
    refresh_token: str | None = None,
    customer_id: int | str | None = None,
    merge_existing: bool = False,
    expected_epoch: int | None = None,
) -> None:
    ensure_dirs()
    sf = session_file_for(supplier_id)
    payload: dict[str, Any] = {}
    payload["saved_at"] = time.time()
    if cookie_header:
        stripped = cookie_header.strip()
        # Allow pasting "Bearer eyJ..." or raw JWT directly in the session box (e.g. for Mobilax)
        if stripped.lower().startswith("bearer ") or (
            stripped.startswith("eyJ") and stripped.count(".") == 2 and ";" not in stripped and "=" not in stripped
        ):
            jwt_val = _find_jwt_in_text(stripped)
            if jwt_val:
                payload["bearer_token"] = jwt_val
        else:
            payload["cookie_header"] = stripped
    if cookies:
        payload["cookies"] = cookies
    if bearer_token:
        jwt_val = _find_jwt_in_text(bearer_token)
        if jwt_val:
            payload["bearer_token"] = jwt_val
    if refresh_token:
        clean_rt = str(refresh_token).strip()
        if clean_rt:
            payload["refresh_token"] = clean_rt
    parsed_cid = _parse_positive_int_id(customer_id)
    if parsed_cid is not None:
        payload["customer_id"] = parsed_cid
    def write():
        values = {}
        if merge_existing and sf.exists():
            try:
                values = json.loads(sf.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        values.update(payload)
        _write_session_file(sf, values)

    if expected_epoch is None or _candidate_session.get() is not None:
        write()
    else:
        with get_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT session_epoch FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
            if row and row[0] == expected_epoch:
                write()


def _write_session_file(path: Path, payload: dict[str, Any]) -> None:
    tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with tmp:
            json.dump(payload, tmp)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def clear_session_cookies(supplier_id: str) -> None:
    sf = session_file_for(supplier_id)
    if sf.exists():
        sf.unlink()


def list_suppliers(db_path: Path | None = None) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM suppliers ORDER BY priority ASC, name ASC"
        ).fetchall()
        catalog_counts = {
            r["supplier_id"]: r["cnt"]
            for r in conn.execute(
                "SELECT supplier_id, COUNT(*) AS cnt FROM catalog_items GROUP BY supplier_id"
            ).fetchall()
        }
        items = []
        for r in rows:
            d = dict(r)
            d["enabled"] = bool(d["enabled"])
            d["requires_auth"] = bool(d["requires_auth"])
            d["has_session"] = has_saved_session(d["id"])
            d["catalog_count"] = catalog_counts.get(d["id"], 0)
            d["last_message"] = str(d.get("last_message") or "")
            last_st = str(d.get("last_status") or "")

            if d["pause_until"] > time.time():
                d["session_state"] = "paused"
            elif d["requires_auth"] and not d["has_session"]:
                d["session_state"] = "disconnected"
            elif d["requires_auth"] and d["id"] != "mobilax" and not get_session_cookie_header(d["id"]):
                d["session_state"] = "expired"
            elif last_st in ("session_active", "ok"):
                if d["id"] == "mobilax":
                    b = get_session_bearer_info("mobilax")
                    if not b or (b.get("expired") and not b.get("has_refresh")):
                        d["session_state"] = "expired"
                    else:
                        d["session_state"] = "active"
                else:
                    d["session_state"] = "active"
            elif d["requires_auth"] and last_st in ("session_expired", "auth_required"):
                d["session_state"] = "expired"
            else:
                # Never live-verified yet (e.g. freshly saved cookies or public supplier before startup probe)
                d["session_state"] = "unverified"
            items.append(d)
        return items


def get_supplier(supplier_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    sid = (supplier_id or "").strip().lower()
    for sup in list_suppliers(db_path):
        if sup["id"] == sid:
            return sup
    return None


def upsert_supplier(data: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _invalidate_supplier_cache(conn, data["id"])
        old = conn.execute("SELECT base_url FROM suppliers WHERE id=?", (data["id"],)).fetchone()
        if old:
            old_url, new_url = urlsplit(old[0]), urlsplit(data["base_url"])
            if (old_url.scheme, old_url.netloc.lower()) != (new_url.scheme, new_url.netloc.lower()):
                conn.execute("UPDATE suppliers SET session_epoch=session_epoch+1, last_status='disconnected', "
                             "last_message='', last_checked_at=NULL WHERE id=?", (data["id"],))
                clear_session_cookies(data["id"])
        conn.execute(
            """
            INSERT INTO suppliers
                (id, name, base_url, search_url, login_url, platform, enabled,
                 requires_auth, price_tax_type, priority, notes)
            VALUES
                (:id, :name, :base_url, :search_url, :login_url, :platform, :enabled,
                 :requires_auth, :price_tax_type, :priority, :notes)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                base_url = excluded.base_url,
                search_url = excluded.search_url,
                login_url = excluded.login_url,
                platform = excluded.platform,
                enabled = excluded.enabled,
                requires_auth = excluded.requires_auth,
                price_tax_type = excluded.price_tax_type,
                priority = excluded.priority,
                notes = excluded.notes
            """,
            {
                "id": data["id"],
                "name": data["name"],
                "base_url": data["base_url"].rstrip("/"),
                "search_url": data["search_url"],
                "login_url": data.get("login_url", ""),
                "platform": data.get("platform", "generic"),
                "enabled": 1 if data.get("enabled", True) else 0,
                "requires_auth": 1 if data.get("requires_auth", True) else 0,
                "price_tax_type": data.get("price_tax_type", "HT"),
                "priority": int(data.get("priority", 10)),
                "notes": data.get("notes", ""),
            },
        )
    for sup in list_suppliers(db_path):
        if sup["id"] == data["id"]:
            return sup
    raise ValueError("Supplier not found after upsert")


def update_supplier_runtime(
    supplier_id: str,
    status: str,
    latency_ms: int | None = None,
    message: str | None = None,
    db_path: Path | None = None,
    *,
    session_epoch: int | None = None,
) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE suppliers SET last_status=?, last_latency_ms=COALESCE(?,last_latency_ms), "
            "last_checked_at=?, last_message=COALESCE(?,last_message) "
            "WHERE id=? AND (? IS NULL OR session_epoch=?)",
            (status, latency_ms, time.time(), message, supplier_id, session_epoch, session_epoch),
        )


def delete_supplier(supplier_id: str, db_path: Path | None = None) -> None:
    clear_session_cookies(supplier_id)
    with get_conn(db_path) as conn:
        _invalidate_supplier_cache(conn, supplier_id)
        conn.execute("DELETE FROM product_quality WHERE supplier_id=?", (supplier_id,))
        conn.execute("DELETE FROM suppliers WHERE id = ?", (supplier_id,))
        conn.execute("DELETE FROM catalog_items WHERE supplier_id = ?", (supplier_id,))


def list_pricing_rules(db_path: Path | None = None) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM pricing_rules ORDER BY sort_order ASC, id ASC"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["apply_tva"] = bool(d["apply_tva"])
            out.append(d)
        return out


def save_pricing_rule(rule: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        if rule.get("id"):
            conn.execute(
                """
                UPDATE pricing_rules
                SET part_category = ?, quality_tier = ?, label = ?, min_ht = ?, max_ht = ?,
                    apply_tva = ?, multiplier = ?, fixed_labor = ?, min_margin_eur = ?,
                    rounding_mode = ?, sort_order = ?
                WHERE id = ?
                """,
                (
                    rule["part_category"],
                    rule.get("quality_tier", "all"),
                    rule["label"],
                    float(rule.get("min_ht", 0.0)),
                    float(rule.get("max_ht", 9999.0)),
                    1 if rule.get("apply_tva", True) else 0,
                    float(rule.get("multiplier", 1.0)),
                    float(rule.get("fixed_labor", 30.0)),
                    float(rule.get("min_margin_eur", 20.0)),
                    rule.get("rounding_mode", "nearest_5"),
                    int(rule.get("sort_order", 100)),
                    int(rule["id"]),
                ),
            )
            rid = int(rule["id"])
        else:
            cur = conn.execute(
                """
                INSERT INTO pricing_rules
                    (part_category, quality_tier, label, min_ht, max_ht, apply_tva,
                     multiplier, fixed_labor, min_margin_eur, rounding_mode, sort_order)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule["part_category"],
                    rule.get("quality_tier", "all"),
                    rule["label"],
                    float(rule.get("min_ht", 0.0)),
                    float(rule.get("max_ht", 9999.0)),
                    1 if rule.get("apply_tva", True) else 0,
                    float(rule.get("multiplier", 1.0)),
                    float(rule.get("fixed_labor", 30.0)),
                    float(rule.get("min_margin_eur", 20.0)),
                    rule.get("rounding_mode", "nearest_5"),
                    int(rule.get("sort_order", 100)),
                ),
            )
            rid = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM pricing_rules WHERE id = ?", (rid,)).fetchone()
        d = dict(row)
        d["apply_tva"] = bool(d["apply_tva"])
        return d


def delete_pricing_rule(rule_id: int, db_path: Path | None = None) -> None:
    with get_conn(db_path) as conn:
        conn.execute("DELETE FROM pricing_rules WHERE id = ?", (rule_id,))


def reset_default_pricing_rules(db_path: Path | None = None) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        conn.execute("DELETE FROM pricing_rules")
        for rule in DEFAULT_PRICING_RULES:
            conn.execute(
                """
                INSERT INTO pricing_rules
                    (part_category, quality_tier, label, min_ht, max_ht, apply_tva,
                     multiplier, fixed_labor, min_margin_eur, rounding_mode, sort_order)
                VALUES
                    (:part_category, :quality_tier, :label, :min_ht, :max_ht, :apply_tva,
                     :multiplier, :fixed_labor, :min_margin_eur, :rounding_mode, :sort_order)
                """,
                rule,
            )
    return list_pricing_rules(db_path)


def _invalidate_supplier_cache(conn: sqlite3.Connection, supplier_id: str) -> None:
    conn.execute("DELETE FROM price_cache WHERE supplier_id=?", (supplier_id,))
    conn.execute("DELETE FROM search_misses WHERE supplier_id=?", (supplier_id,))


def get_cached_misses(query_key: str, ttl_hours: float, demo: bool) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT * FROM search_misses
               WHERE query_key=? AND demo=? AND checked_at > ?""",
            (query_key, demo, time.time() - ttl_hours * 3600),
        )
        # Never extend a missed search on a cache hit. Supplier pauses are
        # enforced separately by the connector even after a technical error expires.
        now = time.time()
        return [dict(row) for row in rows
                if now - row["checked_at"] < (900 if row["status"] == "empty" else 120)]


def apply_product_quality(offers, category, conn=None, *, fresh_listing=False):
    """Read all relevant sheets in one query, including on an ordinary price cache hit."""
    if not offers:
        return []
    if conn is None:
        with get_conn() as connection:
            return apply_product_quality(offers, category, connection, fresh_listing=fresh_listing)
    keys = [product_quality.product_id(o, category) for o in offers]
    saved = {}
    for start in range(0, len(keys), 500):
        batch = keys[start:start + 500]
        marks = ",".join("?" for _ in batch)
        for row in conn.execute(f"SELECT * FROM product_quality WHERE product_id IN ({marks})", batch):
            saved[row["product_id"]] = row
    now = time.time()
    pending = []
    for key, offer in zip(keys, offers):
        record = saved.get(key)
        if fresh_listing and record and record["signature"] != product_quality.listing_signature(offer):
            conn.execute("DELETE FROM product_quality WHERE product_id=? AND signature=?", (key, record["signature"]))
            record = None
        if product_quality.explain(offer, category, record, now):
            pending.append(offer)
    return pending


def save_product_details(offer, category, data):
    key = product_quality.product_id(offer, category)
    signature = product_quality.listing_signature(offer)
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False)
    now = time.time()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute("SELECT * FROM product_quality WHERE product_id=?", (key,)).fetchone()
        same = previous and previous["signature"] == signature
        manual = previous["manual_tier"] if same and previous["details"] in ("", encoded) else ""
        reference = data.get("reference", "")
        reference_at = now if reference else 0
        if not reference and same and previous["reference_at"] > now - product_quality.REFERENCE_TTL:
            reference, reference_at = previous["reference"], previous["reference_at"]
        conn.execute(
            """INSERT OR REPLACE INTO product_quality
               (product_id, supplier_id, signature, details, checked_at, reference, reference_at, manual_tier)
               VALUES (?,?,?,?,?,?,?,?)""",
            (key, offer["supplier_id"], signature, encoded, now, reference, reference_at, manual),
        )
        apply_product_quality([offer], category, conn)


def validate_offer_quality(query_key, supplier_id, product_id, version, tier):
    """Only allow updates to a real, current price listing the technician actually viewed."""
    category = query_key.partition(":")[0]
    allowed = QUALITY_META.get(category, QUALITY_META["default"])
    if tier and tier not in allowed:
        raise ValueError("Gamme invalide pour cette pièce.")
    cutoff = time.time() - float(get_settings()["cache_ttl_hours"]) * 3600
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("""SELECT * FROM price_cache WHERE supplier_id=? AND query_key=?
                               AND raw_source!='demo' AND fetched_at>?""", (supplier_id, query_key, cutoff))
        for row in rows:
            offer = dict(row)
            if category == "ecran":
                offer["product_title"] = screen_offer_title(offer["product_title"], offer["product_url"], offer["sku"])
            if product_quality.product_id(offer, category) != product_id:
                continue
            apply_product_quality([offer], category, conn)
            if version != offer["quality_info"]["version"]:
                break
            signature = product_quality.listing_signature(offer)
            conn.execute("DELETE FROM product_quality WHERE product_id=? AND signature!=?", (product_id, signature))
            conn.execute("""INSERT INTO product_quality (product_id, supplier_id, signature, manual_tier)
                            VALUES (?,?,?,?) ON CONFLICT(product_id) DO UPDATE SET manual_tier=excluded.manual_tier""",
                         (product_id, supplier_id, signature, tier))
            return
    raise ValueError("Cette offre a changé ou a expiré. Relancez la recherche avant de la valider.")


def get_cached_offers(
    query_key: str,
    ttl_hours: float = 1.0,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    cutoff = time.time() - ttl_hours * 3600.0
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM price_cache
            WHERE query_key = ? AND fetched_at > ?
            ORDER BY price_ht ASC
            """,
            (query_key, cutoff),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["in_stock"] = bool(d["in_stock"])
            if query_key.startswith("ecran:"):
                d["product_title"] = screen_offer_title(d["product_title"], d["product_url"], d["sku"])
            out.append(d)
        apply_product_quality(out, query_key.partition(":")[0], conn)
        return out


def store_supplier_offers(
    query_key: str,
    supplier_id: str,
    offers: list[dict[str, Any]],
    db_path: Path | None = None,
    *,
    demo: bool = False,
    status: str = "empty",
    session_epoch: int | None = None,
) -> None:
    now = time.time()
    if offers:
        demo = offers[0].get("raw_source") == "demo"
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if session_epoch is not None:
            row = conn.execute("SELECT session_epoch FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
            if not row or row[0] != session_epoch:
                return
        conn.execute(
            "DELETE FROM price_cache WHERE query_key=? AND supplier_id=? AND (raw_source='demo')=?",
            (query_key, supplier_id, demo),
        )
        conn.execute("DELETE FROM search_misses WHERE query_key=? AND supplier_id=? AND demo=?",
                     (query_key, supplier_id, demo))
        if not offers:
            conn.execute("INSERT INTO search_misses VALUES (?, ?, ?, ?, ?, ?)",
                         (query_key, supplier_id, demo, status, now, session_epoch or 0))
        for o in offers:
            conn.execute(
                """
                INSERT INTO price_cache
                    (query_key, supplier_id, supplier_name, product_title, product_url,
                     sku, price_ht, in_stock, quality_tier, quality_label, raw_source, fetched_at, quality_badge, price_ttc, matched_ref)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    query_key,
                    supplier_id,
                    o["supplier_name"],
                    o["product_title"],
                    o.get("product_url", ""),
                    o.get("sku", ""),
                    float(o["price_ht"]),
                    1 if o.get("in_stock", True) else 0,
                    o["quality_tier"],
                    o["quality_label"],
                    o.get("raw_source", "live"),
                    float(o.get("fetched_at", now)),
                    o.get("quality_badge", ""),
                    o.get("price_ttc"),
                    o.get("matched_ref"),
                ),
            )


def clear_price_cache(db_path: Path | None = None) -> int:
    with get_conn(db_path) as conn:
        conn.execute("DELETE FROM search_misses")
        cur = conn.execute("DELETE FROM price_cache")
        return cur.rowcount


DEFAULT_QUICK_ACCESS: list[dict[str, Any]] = [
    {"query_key": "ecran:iphone 14 plus", "part_category": "ecran", "part_value": "écran", "brand": "Apple", "device_model": "iPhone 14 Plus", "label": "Écran iPhone 14 Plus", "raw_query": "écran iPhone 14 Plus", "search_count": 0, "is_default": True},
    {"query_key": "batterie:samsung galaxy s22 ultra", "part_category": "batterie", "part_value": "batterie", "brand": "Samsung", "device_model": "Galaxy S22 Ultra", "label": "Batterie Galaxy S22 Ultra", "raw_query": "batterie Samsung Galaxy S22 Ultra", "search_count": 0, "is_default": True},
    {"query_key": "ecran:iphone 15 pro", "part_category": "ecran", "part_value": "écran", "brand": "Apple", "device_model": "iPhone 15 Pro", "label": "Écran iPhone 15 Pro", "raw_query": "écran iPhone 15 Pro", "search_count": 0, "is_default": True},
    {"query_key": "ecran:samsung galaxy s22 ultra", "part_category": "ecran", "part_value": "écran", "brand": "Samsung", "device_model": "Galaxy S22 Ultra", "label": "Écran Galaxy S22 Ultra", "raw_query": "écran Samsung Galaxy S22 Ultra", "search_count": 0, "is_default": True},
    {"query_key": "ecran:iphone 13", "part_category": "ecran", "part_value": "écran", "brand": "Apple", "device_model": "iPhone 13", "label": "Écran iPhone 13", "raw_query": "écran iPhone 13", "search_count": 0, "is_default": True},
]

_PART_CAT_META: dict[str, tuple[str, str]] = {
    "ecran": ("écran", "Écran"),
    "vitre_tactile": ("vitre tactile", "Vitre tactile"),
    "dalle_ipad": ("dalle LCD", "Dalle LCD"),
    "bloc_ipad": ("bloc écran complet", "Bloc écran complet"),
    "vitre_arriere": ("vitre arrière", "Vitre arrière"),
    "batterie": ("batterie", "Batterie"),
    "camera": ("module caméras", "Module caméras"),
    "connecteur": ("connecteur de charge", "Connecteur"),
}


def _infer_brand(device_model: str) -> str:
    low = device_model.lower()
    if "iphone" in low or "ipad" in low or "apple" in low:
        return "Apple"
    if "samsung" in low or "galaxy" in low or low.startswith(("s2", "a1", "a2", "a3", "a5", "z flip", "z fold")):
        return "Samsung"
    if "xiaomi" in low or "redmi" in low or "poco" in low:
        return "Xiaomi"
    if "pixel" in low or "google" in low:
        return "Google"
    if "honor" in low:
        return "Honor"
    if "huawei" in low:
        return "Huawei"
    if "oppo" in low or "reno" in low:
        return "Oppo"
    if "moto" in low or "motorola" in low:
        return "Motorola"
    if "oneplus" in low:
        return "OnePlus"
    return ""


def _format_model_title(device_model: str) -> str:
    tokens = device_model.strip().split()
    out: list[str] = []
    for tok in tokens:
        low = tok.lower()
        if low == "iphone":
            out.append("iPhone")
        elif low == "ipad":
            out.append("iPad")
        elif low == "oneplus":
            out.append("OnePlus")
        elif low in ("se", "xr", "xs", "5g", "4g", "fe"):
            out.append(tok.upper())
        else:
            out.append(tok.capitalize())
    return " ".join(out)


def record_search_history(
    raw_query: str,
    query_key: str,
    part_category: str,
    device_model: str,
    offers_count: int,
    best_client_price: float | None,
    db_path: Path | None = None,
    searched_at: float | None = None,
    record_event: bool = True,
) -> None:
    now = searched_at if searched_at is not None else time.time()
    clean_raw = raw_query.strip()
    with get_conn(db_path) as conn:
        conn.execute(
            "DELETE FROM search_history WHERE query_key = ?",
            (query_key,),
        )
        conn.execute(
            """
            INSERT INTO search_history
                (raw_query, query_key, part_category, device_model, offers_count, best_client_price, searched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean_raw,
                query_key,
                part_category,
                device_model,
                offers_count,
                best_client_price,
                now,
            ),
        )
        if record_event:
            conn.execute(
                """
                INSERT INTO search_events
                    (raw_query, query_key, part_category, device_model, searched_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    clean_raw,
                    query_key,
                    part_category,
                    device_model,
                    now,
                ),
            )


def list_search_history(limit: int = 30, db_path: Path | None = None) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM search_history ORDER BY searched_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def list_top_searches(
    days: int = 90,
    limit: int = 5,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Return the Top-N most searched part+model combinations over the last `days` days."""
    cutoff = time.time() - (days * 86400)
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                e.query_key,
                e.part_category,
                e.device_model,
                COUNT(*) AS search_count,
                MAX(e.searched_at) AS last_searched_at,
                (
                    SELECT e2.raw_query
                    FROM search_events e2
                    WHERE e2.query_key = e.query_key
                    ORDER BY e2.searched_at DESC
                    LIMIT 1
                ) AS latest_raw_query
            FROM search_events e
            WHERE e.searched_at >= ?
            GROUP BY e.query_key
            ORDER BY search_count DESC, last_searched_at DESC
            LIMIT ?
            """,
            (cutoff, limit),
        ).fetchall()

    results: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for r in rows:
        qkey = r["query_key"]
        seen_keys.add(qkey)
        seen_keys.add(qkey.replace(" galaxy ", " "))
        pcat = r["part_category"]
        pval, plabel = _PART_CAT_META.get(pcat, ("autre", "Pièce"))
        pretty_model = _format_model_title(r["device_model"])
        results.append(
            {
                "query_key": qkey,
                "part_category": pcat,
                "part_value": pval,
                "brand": _infer_brand(r["device_model"]),
                "device_model": pretty_model,
                "label": f"{plabel} {pretty_model}".strip(),
                "raw_query": r["latest_raw_query"] or f"{pval} {pretty_model}",
                "search_count": int(r["search_count"]),
                "last_searched_at": float(r["last_searched_at"]),
                "is_default": False,
            }
        )

    # Backfill with sensible counter starters only until the shop accumulates 5 distinct searches
    if len(results) < limit:
        for d in DEFAULT_QUICK_ACCESS:
            dkey = d["query_key"]
            if dkey in seen_keys or dkey.replace(" galaxy ", " ") in seen_keys:
                continue
            results.append(dict(d))
            seen_keys.add(dkey)
            if len(results) >= limit:
                break

    return results[:limit]


def get_cache_stats(db_path: Path | None = None) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        total_offers = conn.execute("SELECT COUNT(*) FROM price_cache").fetchone()[0]
        distinct_queries = conn.execute(
            "SELECT COUNT(DISTINCT query_key) FROM price_cache"
        ).fetchone()[0]
        catalog_total = conn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0]
        newest = conn.execute("SELECT MAX(fetched_at) FROM price_cache").fetchone()[0]
        try:
            hist_points = conn.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]
            hist_parts = conn.execute(
                "SELECT COUNT(DISTINCT query_key) FROM price_history"
            ).fetchone()[0]
        except sqlite3.OperationalError:
            hist_points = 0
            hist_parts = 0
        return {
            "total_cached_offers": total_offers,
            "distinct_queries": distinct_queries,
            "catalog_items_total": catalog_total,
            "last_cached_at": newest,
            "price_history_points": hist_points,
            "price_history_parts": hist_parts,
        }


def _day_str(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def record_price_history(
    query_key: str,
    part_category: str,
    device_model: str,
    tiers: list[dict[str, Any]],
    *,
    recorded_at: float | None = None,
    db_path: Path | None = None,
) -> int:
    """Upsert daily consolidated median/min/max/client prices per quality tier into price_history."""
    if not tiers:
        return 0
    ts = recorded_at if recorded_at is not None else time.time()
    day = _day_str(ts)
    saved = 0
    with get_conn(db_path) as conn:
        for t in tiers:
            best_sup = ""
            offers = t.get("offers") or []
            if t.get("unavailable"):
                continue
            best = next((o for o in offers if isinstance(o, dict) and o.get("in_stock", True)), {})
            best_sup = str(best.get("supplier_name") or "")
            conn.execute(
                """
                INSERT INTO price_history (
                    query_key, part_category, device_model, quality_tier, quality_label,
                    recorded_day, recorded_at, median_ht, min_ht, max_ht,
                    client_price_ttc, supplier_count, offer_count, best_supplier, median_ttc, min_ttc, max_ttc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(query_key, quality_tier, recorded_day) DO UPDATE SET
                    quality_label = excluded.quality_label,
                    recorded_at = excluded.recorded_at,
                    median_ttc = excluded.median_ttc,
                    min_ttc = excluded.min_ttc,
                    max_ttc = excluded.max_ttc,
                    median_ht = excluded.median_ht,
                    min_ht = excluded.min_ht,
                    max_ht = excluded.max_ht,
                    client_price_ttc = excluded.client_price_ttc,
                    supplier_count = excluded.supplier_count,
                    offer_count = excluded.offer_count,
                    best_supplier = excluded.best_supplier
                """,
                (
                    query_key,
                    part_category,
                    device_model,
                    str(t["quality_tier"]),
                    str(t.get("short_label") or t.get("label") or t["quality_tier"]),
                    day,
                    ts,
                    round(float(t["median_supplier_ht"]), 2),
                    round(float(t["min_supplier_ht"]), 2),
                    round(float(t["max_supplier_ht"]), 2),
                    round(float(t["client_price_ttc"]), 2),
                    int(t.get("supplier_count") or 1),
                    int(t.get("offer_count") or 1),
                    best_sup,
                    t.get("median_supplier_ttc"), t.get("min_supplier_ttc"), t.get("max_supplier_ttc"),
                ),
            )
            saved += 1
    return saved


def _query_key_variants(query_key: str) -> list[str]:
    keys = [query_key]
    no_gal = query_key.replace(" galaxy ", " ")
    if no_gal not in keys:
        keys.append(no_gal)
    return keys


def get_price_history(
    query_key: str,
    *,
    days: int = 90,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Return time-series evolution grouped by quality_tier over the last `days` days."""
    cutoff_ts = time.time() - (days * 86400)
    cutoff_day = _day_str(cutoff_ts)
    keys = _query_key_variants(query_key)
    placeholders = ",".join("?" for _ in keys)

    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT * FROM price_history
            WHERE query_key IN ({placeholders}) AND recorded_day >= ?
            ORDER BY recorded_day ASC, recorded_at ASC
            """,
            (*keys, cutoff_day),
        ).fetchall()

    from backend.pricing import purchase_ttc
    rate = float(get_settings(db_path)["tva_rate"])
    grouped: dict[str, list[dict[str, Any]]] = {}
    labels: dict[str, str] = {}
    for r in rows:
        tier = r["quality_tier"]
        labels[tier] = r["quality_label"]
        grouped.setdefault(tier, []).append(
            {
                "day": r["recorded_day"],
                "recorded_at": float(r["recorded_at"]),
                "median_ttc": r["median_ttc"] or purchase_ttc(r["median_ht"], rate),
                "min_ttc": r["min_ttc"] or purchase_ttc(r["min_ht"], rate),
                "max_ttc": r["max_ttc"] or purchase_ttc(r["max_ht"], rate),
                "median_ht": float(r["median_ht"]),
                "min_ht": float(r["min_ht"]),
                "max_ht": float(r["max_ht"]),
                "client_price_ttc": float(r["client_price_ttc"]),
                "supplier_count": int(r["supplier_count"]),
                "offer_count": int(r["offer_count"]),
                "best_supplier": r["best_supplier"],
            }
        )

    series: list[dict[str, Any]] = []
    for tier, pts in grouped.items():
        first_ttc, latest_ttc = pts[0]["median_ttc"], pts[-1]["median_ttc"]
        delta_ttc = round(latest_ttc - first_ttc, 2)
        first_ht = pts[0]["median_ht"]
        latest_ht = pts[-1]["median_ht"]
        delta_ht = round(latest_ht - first_ht, 2)
        delta_pct = round((delta_ht / first_ht) * 100.0, 1) if first_ht > 0 else 0.0

        first_client = pts[0]["client_price_ttc"]
        latest_client = pts[-1]["client_price_ttc"]
        delta_client = round(latest_client - first_client, 2)
        delta_client_pct = round((delta_client / first_client) * 100.0, 1) if first_client > 0 else 0.0

        series.append(
            {
                "quality_tier": tier,
                "label": labels.get(tier, tier),
                "points": pts,
                "latest_ttc": latest_ttc,
                "delta_ttc": delta_ttc,
                "delta_ttc_pct": round(delta_ttc / first_ttc * 100, 1) if first_ttc else 0,
                "first_ht": first_ht,
                "latest_ht": latest_ht,
                "delta_ht": delta_ht,
                "delta_pct": delta_pct,
                "first_client": first_client,
                "latest_client": latest_client,
                "delta_client": delta_client,
                "delta_client_pct": delta_client_pct,
                "period_min_ht": min(p["median_ht"] for p in pts),
                "period_max_ht": max(p["median_ht"] for p in pts),
            }
        )

    return {
        "query_key": query_key,
        "days": days,
        "total_points": sum(len(s["points"]) for s in series),
        "series": series,
    }


def get_price_trends_30d(
    query_key: str,
    *,
    days: int = 30,
    db_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Return earliest recorded median HT per quality_tier over the last `days` days (excluding today if earlier points exist)."""
    today = _day_str(time.time())
    cutoff_day = _day_str(time.time() - (days * 86400))
    keys = _query_key_variants(query_key)
    placeholders = ",".join("?" for _ in keys)

    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT quality_tier, recorded_day, median_ht, median_ttc
            FROM price_history
            WHERE query_key IN ({placeholders})
              AND recorded_day >= ?
              AND recorded_day < ?
            ORDER BY recorded_day ASC, recorded_at ASC
            """,
            (*keys, cutoff_day, today),
        ).fetchall()

    baselines: dict[str, dict[str, Any]] = {}
    for r in rows:
        tier = r["quality_tier"]
        if tier not in baselines:
            baselines[tier] = {
                "baseline_ht": float(r["median_ht"]),
                "baseline_ttc": r["median_ttc"],
                "baseline_day": str(r["recorded_day"]),
                "days": days,
            }
    return baselines


def get_last_known_price_snapshots(
    query_key: str,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Return the most recent recorded median snapshot per quality_tier (no TTL expiry)."""
    keys = _query_key_variants(query_key)
    placeholders = ",".join("?" for _ in keys)
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT ph.*
            FROM price_history ph
            INNER JOIN (
                SELECT quality_tier, MAX(recorded_at) AS max_ts
                FROM price_history
                WHERE query_key IN ({placeholders})
                GROUP BY quality_tier
            ) latest
              ON ph.quality_tier = latest.quality_tier
             AND ph.recorded_at = latest.max_ts
            WHERE ph.query_key IN ({placeholders})
            ORDER BY ph.median_ht ASC
            """,
            (*keys, *keys),
        ).fetchall()
        # Deduplicate in case two keys had same timestamp
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for r in rows:
            if r["quality_tier"] in seen:
                continue
            seen.add(r["quality_tier"])
            out.append(dict(r))
        return out


def get_device_visual(model_key: str, db_path: Path | None = None) -> dict[str, Any] | None:
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM device_visuals WHERE model_key = ?",
            (model_key,),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["combined"] = bool(d["combined"])
        return d


def save_device_visual(
    model_key: str,
    display_name: str,
    *,
    front_file: str = "",
    back_file: str = "",
    combined: bool = False,
    source: str = "",
    source_url: str = "",
    db_path: Path | None = None,
) -> dict[str, Any]:
    now = time.time()
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO device_visuals
                (model_key, display_name, front_file, back_file, combined, source, source_url, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(model_key) DO UPDATE SET
                display_name = excluded.display_name,
                front_file = excluded.front_file,
                back_file = excluded.back_file,
                combined = excluded.combined,
                source = excluded.source,
                source_url = excluded.source_url,
                updated_at = excluded.updated_at
            """,
            (
                model_key,
                display_name,
                front_file,
                back_file,
                1 if combined else 0,
                source,
                source_url,
                now,
            ),
        )
    return {
        "model_key": model_key,
        "display_name": display_name,
        "front_file": front_file,
        "back_file": back_file,
        "combined": combined,
        "source": source,
        "source_url": source_url,
        "updated_at": now,
    }


def replace_catalog_items(
    supplier_id: str,
    items: list[dict[str, Any]],
    db_path: Path | None = None,
) -> int:
    now = time.time()
    with get_conn(db_path) as conn:
        _invalidate_supplier_cache(conn, supplier_id)
        conn.execute("DELETE FROM catalog_items WHERE supplier_id = ?", (supplier_id,))
        for item in items:
            conn.execute(
                """
                INSERT INTO catalog_items
                    (supplier_id, product_title, sku, product_url, price_ht, in_stock, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    supplier_id,
                    item["product_title"],
                    item.get("sku", ""),
                    item.get("product_url", ""),
                    float(item["price_ht"]),
                    1 if item.get("in_stock", True) else 0,
                    now,
                ),
            )
    return len(items)


def search_catalog_items(
    supplier_id: str,
    tokens: list[str],
    limit: int = 40,
    db_path: Path | None = None,
    *,
    parsed: ParsedQuery | None = None,
) -> list[dict[str, Any]]:
    if not tokens or limit == 0:
        return []
    # Raw SQL terms are only a shortlist. A literal "plus" would miss "S24+",
    # and the frontend's "iPhone SE 2020 (SE2)" can appear as just "iPhone SE2".
    if parsed:
        if parsed.ipad_model:
            tokens = []
        elif parsed.model_phrase.startswith("iphone se"):
            tokens = ["iphone", "se"]
        else:
            tokens = [t for t in tokens if t not in {"plus", "xiaomi"}]
    clauses = ["supplier_id = ?"]
    params: list[Any] = [supplier_id]
    if parsed:
        clauses.append("price_ht >= ?")
        params.append(MIN_PART_PRICE_HT[parsed.part_category])
        if parsed.ipad_model:
            ipad_terms = ["ipad", *parsed.ipad_model.codes.split()]
            clauses.append("(" + " OR ".join("product_title LIKE ?" for _ in ipad_terms) + ")")
            params.extend(f"%{term}%" for term in ipad_terms)
    for token in tokens:
        clauses.append("product_title LIKE ?")
        params.append(f"%{token}%")
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM catalog_items WHERE {' AND '.join(clauses)} ORDER BY price_ht, id",
            params,
        )
        out = []
        for row in rows:
            if parsed and not (
                is_plausible_part_price(row["price_ht"], parsed.part_category)
                and title_matches_query(row["product_title"], parsed)
            ):
                continue
            item = dict(row)
            item["in_stock"] = bool(item["in_stock"])
            out.append(item)
            if len(out) == limit:
                break
        return out
