"""Fast, dependency-free HTML & JSON parsers for French B2B phone part suppliers."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

from backend.classifier import ParsedQuery, normalize_text, title_matches_query
from backend.product_quality import third_party_fields


@dataclass
class RawProduct:
    title: str
    price_ht: float | None
    url: str = ""
    sku: str = ""
    in_stock: bool = True
    quality_badge: str = ""


LOGIN_GATE_MARKERS = (
    "s'identifier pour voir le prix",
    "connexion : voir le prix",
    "prix : veuillez vous connecter",
    "connectez-vous pour voir le prix",
    "connectez-vous pour voir",
    "prix après connexion",
    "prix apres connexion",
    "connexion pour voir",
    "log-to-see-price",
    "ax-login-price",
    "txt_prix_consult",
    "premium-product-card__guest",
    "prix reserves aux professionnels",
    "prix réservés aux professionnels",
    "prix et stock réservés aux professionnels",
    "login to see price",
    "veuillez vous connecter pour voir les tarifs",
)

_LOGIN_LAYOUT = re.compile(
    r'<(header|footer|nav|dialog|script|style|template|noscript)\b[^>]*>.*?</\1\s*>',
    re.IGNORECASE | re.DOTALL,
)

BOT_CHALLENGE_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "challenges.cloudflare.com",
    "verify you are human",
    "captcha",
    "access denied",
)

PRICE_RE = re.compile(
    r"(?<!\d)([-−]?\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?)\s*(?:€|&euro;|eur)",
    re.IGNORECASE,
)


def parse_euro_price(text: str) -> float | None:
    if not text:
        return None
    cleaned = html.unescape(text).replace("\u00a0", "").replace("\u202f", "").replace(" ", "").replace("−", "-")
    m = re.search(r"([-+]?\d+(?:[.,]\d+)*(?:[eE][-+]?\d+)?)", cleaned)
    if not m:
        return None
    try:
        val = float(m.group(1).replace(",", "."))
        if 0.5 <= val <= 2500.0:
            return round(val, 2)
    except ValueError:
        return None
    return None


def strip_tags(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def product_details(body: str, query: ParsedQuery) -> dict[str, str] | None:
    """Keep only product fields and a bounded description, never the signed-in page."""
    content = _LOGIN_LAYOUT.sub(" ", body)
    heading = re.search(r"<h1\b[^>]*>(.*?)</h1>", content, re.I | re.S)
    if not heading or not title_matches_query(strip_tags(heading[1]), query):
        return None
    details = re.split(
        r"""<(?:section|div|ul|aside|article|li)\b[^>]*\b(?:class|id)=["'][^"']*\b(?:related|upsell|crosssell|"""
        r"""accessories|product-miniature|product-item|recommendations|reviews(?!-summary|-actions)|similar)\b""",
        content[heading.end():], maxsplit=1, flags=re.I,
    )[0][:100000]
    # Utopya lists other grades and accessories before the selected product's specifications.
    # Read its own rows and prose only, not the neighbouring "Refurb" option.
    spec_rows = re.findall(
        r"""<div\b[^>]*class=["'][^"']*\buto-pp__specrow\b[^"']*["'][^>]*>\s*"""
        r"""<dt\b[^>]*>(.*?)</dt>\s*<dd\b[^>]*>(.*?)</dd>""", details, re.I | re.S,
    )
    specs = {normalize_text(strip_tags(key)): strip_tags(value) for key, value in spec_rows}
    description = re.search(
        r"""<(div|section|article|p)\b[^>]*class=["'][^"']*\buto-pp__prose\b[^"']*["'][^>]*>"""
        r"""(.*?)</\1\s*>""", details, re.I | re.S,
    ) or re.search(
        r"""<(div|section|article|p)\b[^>]*(?:itemprop|id|class)=["'][^"']*\bdescription\b[^"']*["'][^>]*>"""
        r"""(.*?)</\1\s*>""", details, re.I | re.S,
    )
    text = " ".join(f"{key} {value}" for key, value in specs.items()) if specs else strip_tags(details)
    sections = re.split(r"\bdescription(?: du produit)?\b", text, maxsplit=1, flags=re.I)
    before = sections[0]
    desc = strip_tags(description[2]) if description else sections[1] if len(sections) > 1 else ""
    desc = re.split(r"\b(?:produits similaires|vous aimerez|avis clients|dans la meme categorie|"
                    r"autres produits|questions frequentes|produits associés)\b", desc, maxsplit=1, flags=re.I)[0]
    # A specification table may follow the description.
    rows = "" if specs else " ".join(strip_tags(row) for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", details, re.I | re.S))
    fields = normalize_text(rows[:3500] + " " + before[:3500])
    data = {"description": desc.strip(" :")[:4000], "grade": _structured_grade(fields)}
    for key, pattern in (
        ("reference", r"\b(?:reference (?:fabricant|constructeur)|ref fabricant|mpn) ((?:gh\d{2}|661|eb) [a-z0-9]{4,14})\b"),
        ("quality", r"\b(?:qualite|gamme|type) (origine|originale?|service pack|compatible|reconditionne\w*|oem|soft oled|hard oled|incell)\b"),
        ("condition", r"\b(?:etat|piece d origine) (neuf|neuve|reconditionne\w*|pulled|demonte\w*|occasion|refurbished)\b"),
        ("technology", r"\b(?:technologie|type de dalle|type d ecran) ((?:soft |hard )?oled|amoled|incell|in cell|lcd|tft|ltps)\b"),
    ):
        match = re.search(pattern, fields)
        if match:
            data[key] = match[1].upper().replace(" ", "-") if key == "reference" else match[1]
    if specs.get("reference"):
        data["supplier_ref"] = specs["reference"][:64]
    data.update(third_party_fields(before[:3500] + " " + data["description"]))
    if "chassis compatible" in normalize_text(strip_tags(heading[1]) + " " + before):
        data["frame"] = "compatible"
    return data


def screen_detail_quality(body: str, query: ParsedQuery) -> str:
    return (product_details(body, query) or {}).get("grade", "")


def _structured_grade(text: str) -> str:
    origin = re.search(r"\b(?:type|qualite|gamme|fabrication) (?:origine|originale?|service pack)\b", text)
    if re.search(r"\b(?:etat|qualite|gamme|piece d origine) (?:origine |originale? )?(?:reconditionne\w*|refurbished|pulled|relife|demonte\w*)\b", text):
        return "Original reconditionné"
    if origin and re.search(r"\b(?:etat|piece d origine) (?:neuf|neuve)\b", text):
        return "Origine neuf"
    if re.search(r"\b(?:qualite|gamme|type) service pack\b", text):
        return "Service Pack"
    lcd = re.search(r"\b(?:qualite|technologie|type de dalle|type d ecran) (lcd|incell|in cell|tft|ltps)\b", text)
    if lcd and not origin:
        return lcd[1].upper()
    oled = re.search(r"\b(?:qualite|technologie|type de dalle|type d ecran) ((?:soft |hard )?oled)\b", text)
    if oled and not origin and (re.search(r"\b(?:qualite|gamme|type) compatible\b", text) or oled[1] != "oled"):
        return oled[1].upper() + " compatible"
    return ""


def _detect_in_stock(block: str) -> bool:
    """Accurately detect stock state from a single product card without footer/script false positives."""
    # Cut off any trailing page footer / pagination (the last split block can extend to </html>)
    trimmed = re.split(r"<(?:footer|nav)\b", block, maxsplit=1, flags=re.IGNORECASE)[0]
    cleaned = re.sub(
        r"<(script|style|template|noscript)\b[^>]*>.*?</\1>",
        " ",
        trimmed,
        flags=re.IGNORECASE | re.DOTALL,
    )
    low_html = cleaned.lower()

    # 1. Explicit Shopify / DeshGSM structured availability attribute
    if 'data-product-available="false"' in low_html or "premium-product-card__soldout" in low_html:
        return False
    if 'data-product-available="true"' in low_html:
        return True

    # 2. Explicit Magento 2 (Utopya, Pieces2Mobile, LCD-Phone) stock markers
    if re.search(r'class="[^"]*\bstock\s+unavailable\b[^"]*"', low_html):
        return False
    if re.search(r'class="[^"]*\bstock\s+available\b[^"]*"', low_html):
        return True
    # Active "Add to cart" button on Magento / PrestaShop / Shopify means the product IS purchasable
    tocart_m = re.search(r'<button\b[^>]*class="[^"]*\b(?:tocart|add-to-cart)\b[^"]*"[^>]*>', low_html)
    if tocart_m and "disabled" not in tocart_m.group(0):
        return True

    # 3. Inspect visible text only (never HTML attributes, CSS classes, or JS JSON)
    visible = strip_tags(cleaned).lower()
    if any(
        k in visible
        for k in (
            "rupture de stock",
            "en rupture",
            "épuisé",
            "epuise",
            "hors stock",
            "out of stock",
            "sold out",
            "indisponible",
        )
    ):
        # Ignore stock-alert helper prompts if "en stock" or "ajouter au panier" is explicitly present
        if "en stock" in visible or "ajouter au panier" in visible:
            return True
        return False

    return True


def detect_bot_challenge(body: str, status_code: int) -> bool:
    low = body.lower()
    if status_code in (403, 429, 503) and any(m in low for m in BOT_CHALLENGE_MARKERS):
        return True
    if "anubis_challenge" in low and "techaro" in low:
        return True
    return "just a moment..." in low and "cloudflare" in low


def detect_login_gate(body: str) -> bool:
    content = html.unescape(_LOGIN_LAYOUT.sub("", body)).lower().replace("\xa0", " ")
    return any(marker in content for marker in LOGIN_GATE_MARKERS)


def detect_login_page(body: str) -> bool:
    """Recognize a dedicated sign-in page even when it says nothing about prices."""
    password_input = r'''<input\b[^>]*\s+type\s*=\s*(?:"password"|'password'|password(?=[\s/>]))'''
    if not re.search(password_input, body, re.IGNORECASE):
        return False
    page = _LOGIN_LAYOUT.sub("", body)
    forms = re.findall(r'<form\b[^>]*>.*?</form\s*>', page, re.IGNORECASE | re.DOTALL)
    if not any(re.search(password_input, form, re.IGNORECASE) for form in forms):
        return False

    login_title = re.compile(
        r"^(?:connexion|authentification|identifiez[- ]vous|se connecter|"
        r"veuillez vous connecter|s['’]identifier|acc[eè]s [àa] (?:votre|mon) compte|sign[ -]?in|log[ -]?in)\b",
        re.IGNORECASE,
    )
    headings = re.findall(r'<h1\b[^>]*>(.*?)</h1\s*>', page, re.IGNORECASE | re.DOTALL)
    if headings:
        return bool(login_title.search(strip_tags(headings[0])))
    title = re.search(r'<title\b[^>]*>(.*?)</title\s*>', page, re.IGNORECASE | re.DOTALL)
    return bool(title and login_title.search(strip_tags(title.group(1))))


def _extract_block_sku(block: str) -> str:
    """Extract supplier SKU or product ID from common HTML data attributes."""
    for pat in (
        r'data-product-sku="([^"]{2,32})"',
        r'data-sku="([^"]{2,32})"',
        r'itemprop="sku"[^>]*content="([^"]{2,32})"',
        r'data-id-product="(\d{2,12})"',
        r'data-product-id="(\d{2,12})"',
        r'data-variant-id="(\d{4,16})"',
    ):
        m = re.search(pat, block, re.IGNORECASE)
        if m:
            return html.unescape(m.group(1)).strip()
    return ""


def _trim_card_block(block: str, close_tag: str = "") -> str:
    """Cut off any trailing page footer/nav or closing container so footer text never bleeds into the last card."""
    trimmed = re.split(r"<(?:footer|nav)\b", block, maxsplit=1, flags=re.IGNORECASE)[0]
    if close_tag:
        end_idx = trimmed.lower().find(f"</{close_tag.lower()}>")
        if end_idx != -1:
            trimmed = trimmed[: end_idx + len(close_tag) + 3]
    return trimmed


def _needs_auth_from_items(body: str, items: list[RawProduct]) -> bool:
    """Return True when a login gate is present and the vast majority of parsed items have no price."""
    if not detect_login_gate(body):
        return False
    if not items:
        return True
    priced = sum(1 for p in items if p.price_ht is not None)
    if priced == 0:
        return True
    # Guard against 1 stray badge/promo price out of 20+ gated cards (e.g. AxessPOP logged out)
    return len(items) >= 4 and (priced * 4 < len(items))


def parse_deshgsm_html(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse DeshGSM Shopify HTML (article.premium-product-card on /collections/... and /search?q=...)."""
    out: list[RawProduct] = []
    blocks = re.split(
        r'(?=<article[^>]*class="[^"]*premium-product-card[^"]*")',
        body,
        flags=re.IGNORECASE,
    )
    for raw_block in blocks[1:80]:
        block = _trim_card_block(raw_block, "article")
        # DeshGSM places href BEFORE class on <a href="/products/..." class="premium-product-card__link">
        link_m = re.search(
            r'<a\b[^>]*href="([^"]*/products/[^"]+)"',
            block,
            re.IGNORECASE,
        )
        if not link_m:
            link_m = re.search(
                r'<a\b[^>]*class="[^"]*premium-product-card__link[^"]*"[^>]*href="([^"]+)"',
                block,
                re.IGNORECASE,
            )
        if not link_m:
            handle_m = re.search(r'data-product-handle="([^"]+)"', block, re.IGNORECASE)
            href = urljoin(base_url, f"/products/{html.unescape(handle_m.group(1))}") if handle_m else base_url
        else:
            href = urljoin(base_url, html.unescape(link_m.group(1)))

        title_m = re.search(
            r'<h3[^>]*class="[^"]*premium-product-card__title[^"]*"[^>]*>(.*?)</h3>',
            block,
            re.IGNORECASE | re.DOTALL,
        )
        if not title_m:
            continue
        title = strip_tags(title_m.group(1))

        price_val: float | None = None
        if not detect_login_gate(block):
            pm = re.search(
                r'class="[^"]*price[^"]*"[^>]*>(.*?)<',
                block,
                re.IGNORECASE | re.DOTALL,
            )
            if pm:
                price_val = parse_euro_price(pm.group(1))
            if price_val is None:
                m_eur = PRICE_RE.search(strip_tags(block))
                if m_eur:
                    price_val = parse_euro_price(m_eur.group(1))

        in_stock = _detect_in_stock(block)
        sku = _extract_block_sku(block)
        out.append(RawProduct(title=title, price_ht=price_val, url=href, sku=sku, in_stock=in_stock))

    auth_needed = _needs_auth_from_items(body, out)
    return out, auth_needed


def parse_mobilax_html(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse Mobilax Next.js search results (/search/<query>/0/search-product)."""
    out: list[RawProduct] = []
    # Mobilax product cards contain an anchor with an <h2> title (line-clamp-2)
    blocks = re.split(
        r'(?=<div[^>]*class="[^"]*flex-col[^"]*transition-all[^"]*")',
        body,
        flags=re.IGNORECASE,
    )
    for block in blocks[1:60]:
        link_m = re.search(
            r'<a[^>]*href="([^"]+)"[^>]*>.*?<h2[^>]*>(.*?)</h2>',
            block,
            re.IGNORECASE | re.DOTALL,
        )
        if not link_m:
            continue
        href = urljoin(base_url, html.unescape(link_m.group(1)))
        title = strip_tags(link_m.group(2))
        if not title or len(title) < 6:
            continue

        price_val: float | None = None
        m_eur = PRICE_RE.search(strip_tags(block))
        if m_eur:
            price_val = parse_euro_price(m_eur.group(1))

        in_stock = _detect_in_stock(block)
        sku = _extract_block_sku(block)
        out.append(RawProduct(title=title, price_ht=price_val, url=href, sku=sku, in_stock=in_stock))

    content = _LOGIN_LAYOUT.sub("", body).lower()
    has_connexion_btn = ">connexion<" in content or 'href="/login"' in content
    auth_needed = (detect_login_gate(body) or has_connexion_btn) and (
        not out or all(p.price_ht is None for p in out)
    )
    return out, auth_needed


def parse_mobilax_json(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse Mobilax API JSON (apiv2.mobilax.fr/v1.0/catalogs/web/products)."""
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return [], False

    data = payload.get("data") if isinstance(payload, dict) else None
    products = (data.get("products") if isinstance(data, dict) else None) or []
    out: list[RawProduct] = []
    saw_any_price_key = False
    price_keys = ("price", "price_ht", "final_price", "customer_price", "unit_price", "price_tax_excl", "specific_price")

    for p in products:
        if not isinstance(p, dict):
            continue
        title = str(p.get("name") or p.get("french_name") or p.get("title_name") or "").strip()
        if not title:
            continue
        # Append explicit brand / quality metadata from Mobilax JSON if not already in the title
        title_low_m = title.lower()
        quality_badge = ""
        for meta_key in ("brand_name", "brand", "manufacturer_name", "manufacturer", "quality_name", "quality"):
            mv = p.get(meta_key)
            if isinstance(mv, dict):
                mv = mv.get("name") or mv.get("label") or ""
            mv_str = str(mv or "").strip()
            if meta_key.startswith("quality") and 2 <= len(mv_str) <= 32 and not mv_str.isnumeric():
                quality_badge = mv_str
            if (
                mv_str
                and 2 <= len(mv_str) <= 24
                and mv_str.lower() not in title_low_m
                and mv_str.lower() not in {"apple", "samsung", "xiaomi", "google", "honor", "huawei", "oppo", "motorola", "oneplus", "mobilax"}
            ):
                title = f"{title} ({mv_str})"
                title_low_m = title.lower()

        price_val = None
        for pk in price_keys:
            if pk not in p:
                continue
            saw_any_price_key = True
            candidate = p[pk]
            if isinstance(candidate, dict):
                candidate = next((candidate[k] for k in ("price", "value", "amount") if candidate.get(k) is not None), None)
            price_val = parse_euro_price(str(candidate)) if candidate is not None else None
            if price_val is not None:
                break

        slug = str(p.get("url") or "").lstrip("/")
        href = urljoin(base_url.rstrip("/") + "/", slug) if slug else base_url
        qty = p.get("quantity")
        in_stock = True if qty is None else (int(qty) > 0 if str(qty).lstrip("-").isdigit() else True)
        out.append(
            RawProduct(
                title=title,
                price_ht=price_val,
                url=href,
                sku=str(p.get("id") or p.get("ean13") or ""),
                in_stock=in_stock,
                quality_badge=quality_badge,
            )
        )

    # Anonymous Mobilax API responses omit all price keys completely; 0/null with a price key present is just an unpriced item.
    auth_needed = bool(out) and all(item.price_ht is None for item in out) and (not saw_any_price_key)
    return out, auth_needed


def parse_shopify_suggest(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse Shopify /search/suggest.json response."""
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return [], False

    if not isinstance(data, dict):
        return [], False
    resources = data.get("resources")
    results = resources.get("results") if isinstance(resources, dict) else None
    products = (results.get("products") if isinstance(results, dict) else None) or data.get("products")
    if not isinstance(products, list):
        return [], False
    out: list[RawProduct] = []
    saw_zero_or_hidden = False
    for p in products:
        if not isinstance(p, dict):
            continue
        title = html.unescape(str(p.get("title") or "")).strip()
        if not title:
            continue
        url = urljoin(base_url, str(p.get("url") or ""))
        raw_price = p.get("price") or p.get("price_min")
        price_val: float | None = None
        if raw_price is not None:
            try:
                num = float(str(raw_price).replace(",", "."))
                if num > 2500 and num.is_integer():
                    num = num / 100.0
                if 0.5 < num <= 2500:
                    price_val = round(num, 2)
                else:
                    saw_zero_or_hidden = True
            except ValueError:
                pass
        else:
            saw_zero_or_hidden = True

        in_stock = bool(p.get("available", True))
        out.append(
            RawProduct(
                title=title,
                price_ht=price_val,
                url=url,
                sku=str(p.get("sku") or p.get("id") or ""),
                in_stock=in_stock,
            )
        )
    auth_needed = bool(out) and all(item.price_ht is None for item in out) and saw_zero_or_hidden
    return out, auth_needed


def parse_doofinder_json(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse Doofinder v6 Search JSON API response (`_search?query=...`)."""
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return [], False
    if not isinstance(data, dict):
        return [], False

    results = data.get("results")
    if not isinstance(results, list):
        return [], False

    out: list[RawProduct] = []
    for p in results:
        if not isinstance(p, dict):
            continue
        title = html.unescape(str(p.get("title") or "")).strip()
        if not title:
            continue

        raw_price = p.get("best_price")
        if raw_price is None:
            raw_price = p.get("sale_price")
        if raw_price is None:
            raw_price = p.get("price")

        price_val: float | None = None
        if isinstance(raw_price, (int, float)) and not isinstance(raw_price, bool):
            num = float(raw_price)
            if 0.5 <= num <= 2500.0:
                price_val = round(num, 2)
        elif raw_price is not None:
            price_val = parse_euro_price(str(raw_price))

        url = urljoin(base_url, str(p.get("link") or p.get("url") or ""))
        sku = str(p.get("reference") or p.get("mpn") or p.get("id") or "").strip()

        avail = str(p.get("availability") or "").strip().lower()
        qty = p.get("stock_quantity")
        in_stock = True
        if any(k in avail for k in ("out of stock", "out_of_stock", "unavailable", "rupture")):
            in_stock = False
        elif any(k in avail for k in ("in stock", "in_stock", "en stock", "available")):
            in_stock = True
        elif qty is not None:
            try:
                in_stock = int(float(qty)) > 0
            except (ValueError, TypeError):
                pass

        out.append(
            RawProduct(
                title=title,
                price_ht=price_val,
                url=url,
                sku=sku,
                in_stock=in_stock,
            )
        )

    auth_needed = bool(out) and all(item.price_ht is None for item in out)
    return out, auth_needed


def parse_tout_pour_phone_product_html(
    body: str,
    public_ttc: float | None = None,
    tva_divisor: float = 1.2,
) -> dict[str, Any]:
    """Extract Pro HT price & stock from a Tout-Pour-Phone PrestaShop product page (`cdcDatalayer` + HTML)."""
    price_ht: float | None = None
    for pat in (
        r'"price_tax_exc"\s*:\s*"?(\d{1,4}(?:[.,]\d{1,6})?)"?',
        r'"ecomm_totalvalue_tax_exc"\s*:\s*"?(\d{1,4}(?:[.,]\d{1,6})?)"?',
        r'(\d{1,4}(?:[\s\u00a0.,]\d{2}))\s*(?:€|&euro;)\s*(?:<[^>]+>\s*)*HT\b',
    ):
        m = re.search(pat, body, re.IGNORECASE)
        if m:
            val = parse_euro_price(m.group(1))
            if val is not None:
                price_ht = val
                break

    if price_ht is None:
        cleaned = strip_tags(body)
        m_ht = re.search(r'(\d{1,4}(?:[.,]\d{2}))\s*(?:€|eur)\s*HT\b', cleaned, re.IGNORECASE)
        if m_ht:
            price_ht = parse_euro_price(m_ht.group(1))

    price_ttc: float | None = None
    m_ttc = re.search(r'"price_tax_inc"\s*:\s*"?(\d{1,4}(?:[.,]\d{1,6})?)"?', body, re.IGNORECASE)
    if m_ttc:
        price_ttc = parse_euro_price(m_ttc.group(1))

    public_price_ttc: float | None = None
    m_pub = re.search(
        r'prix\s+public\s*:\s*(?:<[^>]+>\s*)*(\d{1,4}(?:[\s\u00a0.,]\d{2})?)\s*(?:€|&euro;)',
        body,
        re.IGNORECASE,
    )
    if m_pub:
        public_price_ttc = parse_euro_price(m_pub.group(1))

    low = body.lower()
    sig_a = ("prix public" in low) or (public_price_ttc is not None)
    sig_b = any(
        mk in low
        for mk in (
            "mylogout",
            "déconnexion",
            "deconnexion",
            "ws-user-logged",
            '"is_logged":true',
            '"logged":true',
            '"customer_is_logged":true',
        )
    )
    sig_c = False
    if price_ht is not None and tva_divisor > 0:
        if public_ttc is not None and public_ttc > 0 and price_ht <= round(public_ttc / tva_divisor, 2) - 0.50:
            sig_c = True
        elif (
            public_price_ttc is not None
            and public_price_ttc > 0
            and price_ht <= round(public_price_ttc / tva_divisor, 2) - 0.50
        ):
            sig_c = True

    is_pro = price_ht is not None and (sig_a or sig_b or sig_c)

    in_stock: bool | None = None
    avail_m = re.search(
        r'id=["\']product-availability["\'][^>]*>(.*?)</',
        body,
        re.IGNORECASE | re.DOTALL,
    )
    if "schema.org/outofstock" in low:
        in_stock = False
    elif avail_m:
        avail_txt = strip_tags(avail_m.group(1)).lower()
        if any(w in avail_txt for w in ("rupture", "indisponible", "épuisé", "epuise")) and "ajouter au panier" not in low:
            in_stock = False
        elif any(w in avail_txt for w in ("en stock", "disponible")):
            in_stock = True

    if in_stock is None:
        if any(k in low for k in ("schema.org/instock", "addtocart", "ajouter au panier", "add-to-cart")):
            in_stock = True
        else:
            in_stock = _detect_in_stock(body)

    return {
        "price_ht": price_ht,
        "price_ttc": price_ttc,
        "public_price_ttc": public_price_ttc,
        "is_pro": is_pro,
        "in_stock": bool(in_stock),
    }


def parse_bricophone_json(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse Brico-Phone search JSON API response (`photos.bricophone.de/recherche/pub/search`)."""
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return [], False
    if not isinstance(data, dict):
        return [], False

    products = data.get("products")
    if not isinstance(products, list):
        return [], False

    out: list[RawProduct] = []
    for p in products:
        if not isinstance(p, dict):
            continue
        title = html.unescape(str(p.get("title") or "")).strip()
        if not title:
            continue

        raw_price = p.get("price")
        price_val: float | None = None
        if isinstance(raw_price, (int, float)) and not isinstance(raw_price, bool):
            num = float(raw_price)
            if 0.5 <= num <= 2500.0:
                price_val = round(num, 2)
        elif raw_price is not None:
            price_val = parse_euro_price(str(raw_price))

        url = urljoin(base_url, str(p.get("url") or ""))
        sku = str(p.get("sku") or p.get("ps_id") or "").strip()

        in_stock = True
        raw_stock = p.get("stock")
        stock_tone = str(p.get("stock_tone") or "").lower()
        if raw_stock is not None and not isinstance(raw_stock, bool):
            try:
                in_stock = int(float(raw_stock)) > 0
            except (ValueError, TypeError):
                if stock_tone in ("out", "err", "rupture", "danger"):
                    in_stock = False
        elif stock_tone in ("out", "err", "rupture", "danger"):
            in_stock = False

        out.append(
            RawProduct(
                title=title,
                price_ht=price_val,
                url=url,
                sku=sku,
                in_stock=in_stock,
            )
        )

    auth_needed = bool(out) and all(item.price_ht is None for item in out)
    return out, auth_needed


def parse_foneday_json(
    hits: list[dict[str, Any]],
    price_payload: dict[str, Any] | None,
    stock_payload: dict[str, Any] | None = None,
    base_url: str = "https://foneday.shop",
) -> tuple[list[RawProduct], bool]:
    """Combine Foneday Meilisearch article hits with authenticated price/stock maps."""
    if not isinstance(hits, list):
        return [], False

    price_map = (price_payload or {}).get("articlePriceInfos") if isinstance(price_payload, dict) else {}
    if not isinstance(price_map, dict):
        price_map = {}
    stock_map = (stock_payload or {}).get("articleStockInfos") if isinstance(stock_payload, dict) else {}
    if not isinstance(stock_map, dict):
        stock_map = {}

    out: list[RawProduct] = []
    saw_hidden_price = False
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        title = html.unescape(str(hit.get("title") or "")).strip()
        if not title:
            continue
        sku = str(hit.get("sku") or "").strip()
        slug = str(hit.get("slug") or "").strip()
        url = urljoin(base_url, f"/fr/article/{slug.lstrip('/')}") if slug else base_url

        price_val: float | None = None
        pinfo = price_map.get(sku) if sku else None
        if isinstance(pinfo, dict):
            for cand in (pinfo.get("discountprice"), pinfo.get("price")):
                if cand is None:
                    continue
                if isinstance(cand, str):
                    s = cand.strip()
                    if s == "?":
                        saw_hidden_price = True
                        continue
                    if not s:
                        continue
                    parsed_p = parse_euro_price(s)
                    if parsed_p is not None:
                        price_val = parsed_p
                        break
                elif isinstance(cand, (int, float)) and not isinstance(cand, bool):
                    num = float(cand)
                    if 0.5 <= num <= 2500.0:
                        price_val = round(num, 2)
                        break

        in_stock = True
        sinfo = stock_map.get(sku) if sku else None
        if isinstance(sinfo, dict):
            if "stock" in sinfo and sinfo["stock"] is not None and not isinstance(sinfo["stock"], bool):
                try:
                    in_stock = int(float(sinfo["stock"])) > 0
                except (ValueError, TypeError):
                    sd = str(sinfo.get("stockdisplay") or "").lower()
                    if "out" in sd or sd.strip() == "0":
                        in_stock = False
            elif "stockdisplay" in sinfo:
                sd = str(sinfo.get("stockdisplay") or "").lower()
                if "out" in sd or "rupture" in sd or sd.strip() == "0":
                    in_stock = False
        elif "instock" in hit and hit["instock"] is not None:
            in_stock = bool(hit["instock"])

        out.append(
            RawProduct(
                title=title,
                price_ht=price_val,
                url=url,
                sku=sku,
                in_stock=in_stock,
            )
        )

    auth_needed = bool(out) and all(item.price_ht is None for item in out) and saw_hidden_price
    return out, auth_needed


def _magento_badge_markup(block: str) -> str:
    """Keep the entire card, excluding scripts and any filters following the last item."""
    markup = _LOGIN_LAYOUT.sub(" ", block)
    tag = "li" if markup[:3].lower() == "<li" else "div"
    depth = 0
    for match in re.finditer(rf"<(/?){tag}\b[^>]*>", markup, re.I):
        depth += -1 if match[1] else 1
        if depth == 0:
            return markup[:match.end()]
    return markup


def parse_magento_html(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse Magento 2 search results (Utopya div.product-item, Pieces2Mobile & LCD-Phone li.product-item)."""
    out: list[RawProduct] = []
    # Use strict CSS class-token boundaries so `product-item-info` / `product-item-details` do NOT split a card!
    blocks = re.split(
        r'(?=<(?:li|div)[^>]*class="[^"]*(?<![a-z0-9_-])product-item(?![a-z0-9_-])[^"]*")',
        body,
        flags=re.IGNORECASE,
    )
    if len(blocks) <= 1:
        blocks = re.split(
            r'(?=<div[^>]*class="[^"]*product-item-info[^"]*")',
            body,
            flags=re.IGNORECASE,
        )

    for raw_block in blocks[1:65]:
        block = _trim_card_block(raw_block)
        link_m = re.search(
            r'<a[^>]*class="[^"]*product-item-link[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            block,
            re.IGNORECASE | re.DOTALL,
        )
        if not link_m:
            link_m = re.search(
                r'<a[^>]*href="([^"]+)"[^>]*class="[^"]*product-item-link[^"]*"[^>]*>(.*?)</a>',
                block,
                re.IGNORECASE | re.DOTALL,
            )
        if not link_m:
            continue

        href = urljoin(base_url, html.unescape(link_m.group(1)))
        title = strip_tags(link_m.group(2))
        if not title:
            continue

        # Utopya / Magento cards render brand & quality badges ("Service Pack", "ReLife", "ZY", "JK", "Soft OLED"...)
        # above the image outside <a class="product-item-link">; append missing brand/tech tags cleanly.
        card = _magento_badge_markup(block)
        listing_title = title
        # A quality label may be split across nodes or supplied as the alt text of a badge.
        badge_text = strip_tags(card)
        badge_attributes = re.findall(
            r"""\b(?:alt|title|aria-label|data-quality)\s*=\s*["']([^"']*)["']""", card, re.I,
        )
        service_pack = r"\bservice[\s-]*pack\b"
        if not re.search(service_pack, title, re.I) and (
            re.search(service_pack, badge_text, re.I)
            or any(re.fullmatch(service_pack, html.unescape(v).strip(), re.I) for v in badge_attributes)
        ):
            title += " (Service Pack)"
        title_low = title.lower()
        for badge_kw, badge_tag in (
            ("relife", "(ReLife)"),
            ("zy", "(ZY)"),
            ("jk", "(JK)"),
            ("gx", "(GX)"),
            ("rj", "(RJ)"),
            ("bolt", "(BOLT)"),
            ("kelai", "(KELAI)"),
            ("spark", "(SPARK)"),
            ("ibright", "(iBright)"),
            ("optimum", "(Optimum)"),
            ("moshi", "(Moshi)"),
            ("soft oled", "(Soft OLED)"),
            ("hard oled", "(Hard OLED)"),
            ("fhd incell", "(FHD Incell)"),
        ):
            if not re.search(rf"\b{re.escape(badge_kw)}\b", title_low):
                if re.search(rf">\s*{re.escape(badge_kw)}\s*<", card, re.IGNORECASE):
                    title = f"{title} {badge_tag}"
                    title_low = title.lower()
                    break

        price_val: float | None = None
        if not detect_login_gate(block):
            dp = re.search(r'data-price-amount="([0-9.,]+)"', block)
            if dp:
                price_val = parse_euro_price(dp.group(1))
            if price_val is None:
                pm = re.search(
                    r'class="[^"]*price[^"]*"[^>]*>(.*?)<',
                    block,
                    re.IGNORECASE | re.DOTALL,
                )
                if pm:
                    price_val = parse_euro_price(pm.group(1))
            if price_val is None:
                m_eur = PRICE_RE.search(strip_tags(block))
                if m_eur:
                    price_val = parse_euro_price(m_eur.group(1))

        in_stock = _detect_in_stock(block)
        sku = _extract_block_sku(block)
        out.append(RawProduct(title=title, price_ht=price_val, url=href, sku=sku, in_stock=in_stock,
                              quality_badge=title[len(listing_title):].strip()))

    auth_needed = _needs_auth_from_items(body, out)
    return out, auth_needed


def _parse_lcd_phone_cards(results: str, base_url: str) -> list[RawProduct]:
    products: list[RawProduct] = []
    cards = re.split(
        r'(?=<div\b[^>]*class="[^"<>]*\bjs-product-miniature\b[^"<>]*")',
        results, flags=re.IGNORECASE,
    )
    for raw_card in cards[1:50]:
        card = _trim_card_block(raw_card, "article")
        link = re.search(
            r'<h5\b[^>]*class="[^"<>]*\bproduct-name\b[^"<>]*"[^>]*>\s*<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            card, re.IGNORECASE | re.DOTALL,
        )
        if not link:
            continue
        title = strip_tags(link.group(2))
        if not title:
            continue
        # The catalogue price precedes the discounted professional price.
        price = re.search(
            r'<span\b[^>]*class="[^"<>]*(?<![\w-])product-price(?![\w-])[^"<>]*"[^>]*>(.*?)</span>',
            card, re.IGNORECASE | re.DOTALL,
        )
        availability = re.search(
            r'<div\b[^>]*class="[^"<>]*\bproduct-availability\b[^"<>]*"[^>]*>(.*?)</div>',
            card, re.IGNORECASE | re.DOTALL,
        )
        # The cart button is also present on out-of-stock cards, where it is hidden.
        available = availability and re.search(r'\b(?:available|last_remaining_items)\b', availability.group(1))
        products.append(RawProduct(
            title=title,
            price_ht=parse_euro_price(strip_tags(price.group(1))) if price else None,
            url=urljoin(base_url, html.unescape(link.group(1))),
            sku=_extract_block_sku(card),
            in_stock=bool(available),
        ))
    return products


def parse_prestashop_html(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse PrestaShop search results (Tout-Pour-Phone, France Access — scoped to #js-product-list if present)."""
    out: list[RawProduct] = []
    # Scope to #js-product-list when available so menu/homepage product widgets are ignored (e.g. France Access)
    scoped = body
    js_list_m = re.search(r'<div[^>]*id="js-product-list"[^>]*>(.*)', body, flags=re.IGNORECASE | re.DOTALL)
    if js_list_m:
        scoped = js_list_m.group(1)

    if urlsplit(base_url).hostname in ("lcd-phone.com", "www.lcd-phone.com"):
        out = _parse_lcd_phone_cards(scoped, base_url)
        if out:
            return out, _needs_auth_from_items(body, out)

    blocks = re.split(
        r'(?=<article[^>]*class="[^"]*product-miniature[^"]*")',
        scoped,
        flags=re.IGNORECASE,
    )
    if len(blocks) <= 1:
        blocks = re.split(
            r'(?=<div[^>]*class="[^"]*product-container[^"]*")',
            scoped,
            flags=re.IGNORECASE,
        )

    for raw_block in blocks[1:50]:
        block = _trim_card_block(raw_block, "article" if "<article" in raw_block[:30].lower() else "")
        link_m = re.search(
            r'<h[2345][^>]*class="[^"]*product-title[^"]*"[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            block,
            re.IGNORECASE | re.DOTALL,
        )
        if not link_m:
            link_m = re.search(
                r'<a[^>]*class="[^"]*product-name[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                block,
                re.IGNORECASE | re.DOTALL,
            )
        if not link_m:
            continue

        href = urljoin(base_url, html.unescape(link_m.group(1)))
        title = strip_tags(link_m.group(2))
        if not title:
            continue

        price_val: float | None = None
        if not detect_login_gate(block):
            meta_p = re.search(r'itemprop="price"[^>]*content="([0-9.,]+)"', block, re.IGNORECASE)
            if meta_p:
                price_val = parse_euro_price(meta_p.group(1))
            if price_val is None:
                pm = re.search(
                    r'class="[^"]*price[^"]*"[^>]*>(.*?)<',
                    block,
                    re.IGNORECASE | re.DOTALL,
                )
                if pm:
                    price_val = parse_euro_price(pm.group(1))
            if price_val is None:
                m_eur = PRICE_RE.search(strip_tags(block))
                if m_eur:
                    price_val = parse_euro_price(m_eur.group(1))

        in_stock = _detect_in_stock(block)
        sku = _extract_block_sku(block)
        out.append(RawProduct(title=title, price_ht=price_val, url=href, sku=sku, in_stock=in_stock))

    auth_needed = _needs_auth_from_items(body, out)
    return out, auth_needed


def parse_jensmobiles_html(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse Jen's Mobiles custom PHP search results (/dhtml/resultat_recherche.php)."""
    out: list[RawProduct] = []
    blocks = re.split(
        r'(?=<div[^>]*class="[^"]*boite_produit1[^"]*")',
        body,
        flags=re.IGNORECASE,
    )
    for raw_block in blocks[1:65]:
        block = _trim_card_block(raw_block)
        link_m = re.search(
            r'<h3[^>]*class="[^"]*bp_designation[^"]*"[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            block,
            re.IGNORECASE | re.DOTALL,
        )
        if not link_m:
            continue
        href = urljoin(base_url, html.unescape(link_m.group(1)))
        title = strip_tags(link_m.group(2))
        if not title:
            continue

        price_val: float | None = None
        if not detect_login_gate(block):
            pm = re.search(
                r'class="[^"]*bp_prix[^"]*"[^>]*>(.*?)</div>',
                block,
                re.IGNORECASE | re.DOTALL,
            )
            if pm:
                m_eur = PRICE_RE.search(strip_tags(pm.group(1)))
                if m_eur:
                    price_val = parse_euro_price(m_eur.group(1))
            if price_val is None:
                m_eur = PRICE_RE.search(strip_tags(block))
                if m_eur:
                    price_val = parse_euro_price(m_eur.group(1))

        in_stock = _detect_in_stock(block)
        sku = _extract_block_sku(block)
        out.append(RawProduct(title=title, price_ht=price_val, url=href, sku=sku, in_stock=in_stock))

    auth_needed = _needs_auth_from_items(body, out)
    return out, auth_needed


def parse_axesspop_html(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse AxessPOP custom PrestaShop results (ul.ax-products > li.ax-prod)."""
    out: list[RawProduct] = []
    blocks = re.split(
        r'(?=<li[^>]*class="[^"]*(?<![a-z0-9_-])ax-prod(?![a-z0-9_-])[^"]*")',
        body,
        flags=re.IGNORECASE,
    )
    for raw_block in blocks[1:75]:
        block = _trim_card_block(raw_block, "li")
        link_m = re.search(
            r'<a[^>]*class="[^"]*ax-prod__name[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            block,
            re.IGNORECASE | re.DOTALL,
        )
        if not link_m:
            link_m = re.search(
                r'<a[^>]*href="([^"]+)"[^>]*class="[^"]*ax-prod__name[^"]*"[^>]*>(.*?)</a>',
                block,
                re.IGNORECASE | re.DOTALL,
            )
        if not link_m:
            continue

        href = urljoin(base_url, html.unescape(link_m.group(1)))
        title = strip_tags(link_m.group(2))
        if not title:
            continue

        price_val: float | None = None
        if not detect_login_gate(block):
            pm = re.search(
                r'class="[^"]*ax-prod__price[^"]*"[^>]*>(.*?)</div>',
                block,
                re.IGNORECASE | re.DOTALL,
            )
            if pm:
                m_eur = PRICE_RE.search(strip_tags(pm.group(1)))
                if m_eur:
                    price_val = parse_euro_price(m_eur.group(1))
            if price_val is None:
                m_eur = PRICE_RE.search(strip_tags(block))
                if m_eur:
                    price_val = parse_euro_price(m_eur.group(1))

        in_stock = _detect_in_stock(block)
        sku = _extract_block_sku(block)
        out.append(RawProduct(title=title, price_ht=price_val, url=href, sku=sku, in_stock=in_stock))

    auth_needed = _needs_auth_from_items(body, out)
    return out, auth_needed


def parse_melectronique_html(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Parse M-Electronique (GlobalFlexit CMS) search AJAX HTML and model category pages."""
    if "session inactive" in body.lower():
        return [], True

    out: list[RawProduct] = []
    blocks = re.split(
        r'(?=<article[^>]*class="[^"]*\bmedia\b[^"]*")',
        body,
        flags=re.IGNORECASE,
    )
    for raw_block in blocks[1:65]:
        block = _trim_card_block(raw_block, "article")
        href = ""
        title = ""

        heading_m = re.search(
            r'<div[^>]*class="[^"]*media-heading[^"]*"[^>]*>.*?<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            block,
            re.IGNORECASE | re.DOTALL,
        )
        if heading_m:
            href = urljoin(base_url, html.unescape(heading_m.group(1)))
            title = strip_tags(heading_m.group(2))
        else:
            goto_m = re.search(r'data-goto-url="([^"]+)"', block, re.IGNORECASE)
            alt_m = re.search(r'<img[^>]*alt="([^"]+)"', block, re.IGNORECASE)
            if goto_m and alt_m:
                href = urljoin(base_url, html.unescape(goto_m.group(1)))
                title = strip_tags(alt_m.group(1))
            else:
                any_link_m = re.search(
                    r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                    block,
                    re.IGNORECASE | re.DOTALL,
                )
                if any_link_m:
                    href = urljoin(base_url, html.unescape(any_link_m.group(1)))
                    title = strip_tags(any_link_m.group(2))

        if not title:
            continue

        price_val: float | None = None
        if not detect_login_gate(block):
            pm = re.search(
                r'<(div|span)[^>]*class="[^"]*\bprice\b[^"]*"[^>]*>(.*?)</\1>',
                block,
                re.IGNORECASE | re.DOTALL,
            )
            if pm:
                price_text = strip_tags(pm.group(2))
                if price_text:
                    m_eur = PRICE_RE.search(price_text)
                    if m_eur:
                        price_val = parse_euro_price(m_eur.group(1))

        in_stock = _detect_in_stock(block)
        sku = _extract_block_sku(block)
        if not sku:
            id_m = re.search(r'<article[^>]*class="[^"]*\bmedia-(\d+)\b', block, re.IGNORECASE)
            if id_m:
                sku = id_m.group(1)

        out.append(RawProduct(title=title, price_ht=price_val, url=href, sku=sku, in_stock=in_stock))

    auth_needed = _needs_auth_from_items(body, out)
    return out, auth_needed


def parse_json_ld_products(body: str, base_url: str) -> list[RawProduct]:
    """Extract schema.org Product / ItemList entries from JSON-LD scripts."""
    out: list[RawProduct] = []
    for match in re.finditer(
        r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
        body,
        re.IGNORECASE | re.DOTALL,
    ):
        try:
            payload = json.loads(match.group(1).strip())
        except json.JSONDecodeError:
            continue

        nodes: list[Any] = payload if isinstance(payload, list) else [payload]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if node.get("@type") == "ItemList" and isinstance(node.get("itemListElement"), list):
                for el in node["itemListElement"]:
                    item = el.get("item") if isinstance(el, dict) else None
                    if isinstance(item, dict):
                        nodes.append(item)
            if node.get("@type") == "Product":
                title = str(node.get("name") or "").strip()
                offers = node.get("offers")
                if isinstance(offers, list) and offers:
                    offers = offers[0]
                price_val = None
                in_stock = True
                if isinstance(offers, dict):
                    price_val = parse_euro_price(str(offers.get("price") or ""))
                    avail = str(offers.get("availability") or "").lower()
                    if "outofstock" in avail:
                        in_stock = False
                if title:
                    out.append(
                        RawProduct(
                            title=html.unescape(title),
                            price_ht=price_val,
                            url=urljoin(base_url, str(node.get("url") or "")),
                            sku=str(node.get("sku") or ""),
                            in_stock=in_stock,
                        )
                    )
    return out


def parse_generic_html(body: str, base_url: str) -> tuple[list[RawProduct], bool]:
    """Generic fallback parser supporting JSON-LD, Magento, PrestaShop, and card heuristics."""
    ld_items = parse_json_ld_products(body, base_url)
    if ld_items and any(i.price_ht is not None for i in ld_items):
        return ld_items, False

    for fn in (parse_magento_html, parse_prestashop_html, parse_jensmobiles_html, parse_axesspop_html):
        items, auth = fn(body, base_url)
        if items:
            return items, auth

    # Heuristic card scan: look for anchors with descriptive titles near a Euro price
    out: list[RawProduct] = []
    seen_titles: set[str] = set()
    for m in re.finditer(
        r'<a[^>]*href="([^"]+)"[^>]*>([^<]{10,160})</a>(.{0,500})',
        body,
        re.IGNORECASE | re.DOTALL,
    ):
        href = urljoin(base_url, html.unescape(m.group(1)))
        title = strip_tags(m.group(2))
        if not title or title.lower() in seen_titles:
            continue
        window = strip_tags(m.group(3))
        pm = PRICE_RE.search(window)
        if not pm:
            continue
        price_val = parse_euro_price(pm.group(1))
        if price_val is None:
            continue
        seen_titles.add(title.lower())
        out.append(RawProduct(title=title, price_ht=price_val, url=href, in_stock=True))
        if len(out) >= 35:
            break

    auth_needed = detect_login_gate(body) and not out
    return out, auth_needed


def parse_supplier_response(
    platform: str,
    body: str,
    base_url: str,
    content_type: str = "",
) -> tuple[list[RawProduct], bool]:
    """Dispatch parsing based on supplier platform and response type."""
    if detect_login_page(body):
        return [], True
    if "json" in content_type.lower() or body.lstrip().startswith("{"):
        # PrestaShop 1.7/8 returns JSON {"rendered_products": "<html...>"} when Accept includes application/json
        if platform in ("prestashop", "axesspop", "generic"):
            try:
                ps_obj = json.loads(body)
                if isinstance(ps_obj, dict) and isinstance(ps_obj.get("rendered_products"), str):
                    unwrapped = ps_obj["rendered_products"]
                    if detect_login_page(unwrapped):
                        return [], True
                    if platform == "axesspop" or "axesspop" in base_url.lower():
                        items, auth = parse_axesspop_html(unwrapped, base_url)
                        if items or auth:
                            return items, auth
                    items, auth = parse_prestashop_html(unwrapped, base_url)
                    if items or auth:
                        return items, auth
            except json.JSONDecodeError:
                pass
        if platform == "mobilax" or "mobilax" in base_url.lower():
            items, auth = parse_mobilax_json(body, base_url)
            if items or auth:
                return items, auth
        if (
            platform == "bricophone"
            or "brico-phone" in base_url.lower()
            or ('"search_id"' in body and '"products"' in body)
        ):
            items, auth = parse_bricophone_json(body, base_url)
            if items or auth:
                return items, auth
        if (
            platform == "doofinder"
            or "tout-pour-phone" in base_url.lower()
            or '"dfid"' in body
            or '"results"' in body
        ):
            items, auth = parse_doofinder_json(body, base_url)
            if items or auth:
                return items, auth
        items, auth = parse_shopify_suggest(body, base_url)
        if items or auth:
            return items, auth

    if platform == "shopify" or "deshgsm" in base_url.lower():
        items, auth = parse_deshgsm_html(body, base_url)
        if items or auth:
            return items, auth
    elif platform == "mobilax" or "mobilax" in base_url.lower():
        items, auth = parse_mobilax_html(body, base_url)
        if items or auth:
            return items, auth
    elif platform == "melectronique" or "m-electronique" in base_url.lower():
        items, auth = parse_melectronique_html(body, base_url)
        if items or auth:
            return items, auth
    elif platform == "jensmobiles" or "jensmobiles" in base_url.lower():
        items, auth = parse_jensmobiles_html(body, base_url)
        if items or auth:
            return items, auth
    elif platform == "axesspop" or "axesspop" in base_url.lower():
        items, auth = parse_axesspop_html(body, base_url)
        if items or auth:
            return items, auth
    elif platform == "magento":
        items, auth = parse_magento_html(body, base_url)
        if items or auth:
            return items, auth
    elif platform == "prestashop":
        items, auth = parse_prestashop_html(body, base_url)
        if items or auth:
            return items, auth

    return parse_generic_html(body, base_url)
