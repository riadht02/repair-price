"""Async HTTP supplier connector with local B2B session cookie reuse & CSV catalog support."""

from __future__ import annotations

import asyncio
import html
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, quote_plus, unquote, urlencode, urlsplit

import urllib3

from backend import db
from backend.classifier import (
    ParsedQuery,
    classify_quality,
    is_plausible_part_price,
    normalize_text,
    screen_offer_title,
    title_matches_query,
)
from backend.suppliers.demo_data import DEMO_LATENCIES_MS, get_demo_products_for_supplier
from backend.suppliers.traffic import SupplierPool, SupplierPaused, retry_time, supplier_scope
from backend.suppliers.parsers import (
    RawProduct,
    detect_bot_challenge,
    detect_login_gate,
    detect_login_page,
    parse_doofinder_json,
    parse_foneday_json,
    parse_melectronique_html,
    parse_supplier_response,
    parse_tout_pour_phone_product_html,
    product_details,
)

# Shared keep-alive HTTP connection pool for minimal latency across concurrent requests
_HTTP_POOL = SupplierPool(
    num_pools=16,
    maxsize=16,
    retries=urllib3.Retry(total=2, connect=0, read=0, redirect=2, status=0, other=0,
                          respect_retry_after_header=False, raise_on_status=False),
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

TOUT_POUR_PHONE_DOOFINDER_URL = (
    "https://eu1-search.doofinder.com/6/68c56193f74e9e0cbe8e851e9021bd61/_search?query={query}&rpp=30&page=1"
)
TPP_HTML_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
    "Referer": "https://www.tout-pour-phone.com/",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Upgrade-Insecure-Requests": "1",
}
FONEDAY_MEILI_URL = "https://ms-67af32da8d0e-898.fra.meilisearch.io/indexes/articles/search"
FONEDAY_MEILI_KEY = "348c4b30a962c744aa9e4185c05fd4ab059f618d8fca1a373204ee898b83a06d"
FONEDAY_PRICE_URL = "https://foneday.shop/webshop/quick-search/fetch-article-price-info"
FONEDAY_STOCK_URL = "https://foneday.shop/webshop/quick-search/fetch-article-stock-info"
MELECTRONIQUE_AJAX_URL = "https://m-electronique.fr/globalflexit/ajax/modules/search/ajax_search.php"

# Published model categories surface exact iPad parts when Magento search fills its first page with accessories.
PIECES2MOBILE_IPAD_CATEGORIES = {
    "A1395": "ipad-2",
    "A1416": "ipad-3-nouvel-ipad",
    "A1458": "ipad-4",
    "A1822": "ipad-2017-9-7",
    "A1893": "ipad-2018-9-7-6e-gen-a1893-a1954",
    "A2197": "ipad-2019-10-2-7e-gen",
    "A2270": "ipad-2020-10-2-8eme-gen",
    "A2602": "ipad-2021-10-2-9e-gen",
    "A2696": "ipad-2022-10-9-10e-gen",
    "A3354": "ipad-2025-11-11e-gen",
    "A1474": "ipad-air-a1474-a1475",
    "A1566": "ipad-air-2-a1566-a1567",
    "A2152": "ipad-air-3-10-5-2019",
    "A2316": "ipad-air-4",
    "A2588": "ipad-air-5-2022",
    "A2902": "ipad-air-11-2024",
    "A2898": "ipad-air-13-2024",
    "A3266": "ipad-air-11-7eme-gen-2025-m3",
    "A3268": "ipad-air-13-7eme-gen-2025-m3",
    "A1432": "ipad-mini",
    "A1489": "ipad-mini-2-a1489-a1490",
    "A1599": "ipad-mini-3-a1599-a1600",
    "A1538": "ipad-mini-4-a1538-a1550",
    "A2133": "ipad-mini-5",
    "A2567": "ipad-mini-6-2021",
    "A1673": "ipad-pro-9-7-a1673-a1674-a1675",
    "A1701": "ipad-pro-10-5",
    "A2228": "ipad-pro-11-2eme-gen-2020",
    "A2377": "ipad-pro-11-3eme-gen-2021",
    "A2759": "ipad-pro-11-4eme-gen-2022",
    "A1584": "ipad-pro-12-9-a1584-a1652",
    "A1670": "ipad-pro-12-9-2eme-gen-a1670-a1671",
    "A1876": "ipad-pro-12-9-3eme-gen",
    "A2229": "ipad-pro-12-9-2020",
    "A2378": "ipad-pro-12-9-5eme-gen-2021",
    "A2436": "ipad-pro-12-9-6eme-gen",
    "A2925": "ipad-pro-13-2024",
}


@dataclass
class SupplierFetchResult:
    supplier_id: str
    supplier_name: str
    status: str  # "ok", "auth_required", "empty", "timeout", "blocked", "error"
    message: str
    latency_ms: int
    source: str  # "live", "catalog", "demo"
    offers: list[dict[str, Any]] = field(default_factory=list)


def _format_search_url(template: str, terms: str, model_only: str) -> str:
    return (
        template.replace("{query}", quote_plus(terms))
        .replace("{query_path}", quote(terms, safe=""))
        .replace("{model_only}", quote_plus(model_only))
    )


def build_candidate_urls(supplier: dict[str, Any], parsed: ParsedQuery) -> list[str]:
    """Build prioritized URLs for a supplier: clean direct model collection first when known, plus '+' variants."""
    template = supplier["search_url"]
    if supplier["id"] == "tout_pour_phone" and "doofinder.com" not in template:
        template = TOUT_POUR_PHONE_DOOFINDER_URL
    search_url = _format_search_url(template, parsed.search_terms, parsed.supplier_model)

    if parsed.lookup_ref:
        ref = parsed.lookup_ref
        if supplier["id"] == "deshgsm":
            return [supplier["base_url"].rstrip("/") + "/search/suggest.json?q=" + quote_plus(ref)
                    + "&resources[type]=product&resources[limit]=10"]
        return [_format_search_url(template, ref, ref)]

    urls: list[str] = []

    def _add(u: str) -> None:
        if u and u not in urls:
            urls.append(u)

    model_slug = parsed.device_model.replace(" ", "-")
    base = supplier["base_url"].rstrip("/")
    if supplier["id"] == "pieces2mobile" and parsed.ipad_model:
        category = PIECES2MOBILE_IPAD_CATEGORIES.get(parsed.ipad_model.codes.split()[0])
        if category:
            _add(f"{base}/apple/ipad/{category}.html")
    has_plus = bool(re.search(r"\bplus\b", parsed.device_model))
    is_non_apple_plus = has_plus and not parsed.device_model.startswith(("iphone", "ipad"))

    # DeshGSM (Shopify): full /search HTML is 2.3-2.6 MB uncached when logged in (causing 6s+ timeouts).
    # Use Shopify's Predictive Search JSON API first (~13 KB, ~250 ms, exact B2B prices + stock!),
    # then lightweight section_id=main-search (~380 KB) as fallback if needed.
    if supplier["id"] == "deshgsm":
        q_enc = quote_plus(parsed.search_terms)
        _add(f"{base}/search/suggest.json?q={q_enc}&resources[type]=product&resources[limit]=10")
        model_terms = parsed.supplier_model if parsed.ipad_model else parsed.model_phrase
        if model_terms and model_terms != parsed.search_terms:
            m_enc = quote_plus(model_terms)
            _add(f"{base}/search/suggest.json?q={m_enc}&resources[type]=product&resources[limit]=10")
        _add(f"{base}/search?type=product&q={q_enc}&section_id=main-search")
        return urls

    # Many French wholesalers (especially Utopya) index Samsung/Xiaomi Plus models as "S24+" / "S25+" / "Pro+"
    # rather than "S24 Plus", so searching with "+" (and base model without "plus") finds them immediately!
    if is_non_apple_plus and ("{query}" in template or "{model_only}" in template):
        plus_terms = re.sub(r"\s+plus\b", "+", parsed.search_terms)
        plus_model = re.sub(r"\s+plus\b", "+", parsed.device_model)
        base_no_plus_terms = re.sub(r"\s+plus\b", "", parsed.search_terms).strip()
        base_no_plus_model = re.sub(r"\s+plus\b", "", parsed.device_model).strip()

        if supplier["id"] == "utopya":
            # Utopya titles them "Galaxy S24+ (S926B)": try "+" first, then base model ("ecran samsung galaxy s24")
            _add(_format_search_url(template, plus_terms, plus_model))
            _add(_format_search_url(template, base_no_plus_terms, base_no_plus_model))
            _add(search_url)
        else:
            _add(search_url)
            _add(_format_search_url(template, plus_terms, plus_model))
    else:
        _add(search_url)

    # Utopya's /apple/iphone/iphone-14-plus.html is also ultra-clean as fallback
    if supplier["id"] == "utopya" and parsed.device_model.startswith("iphone "):
        _add(f"{base}/apple/iphone/{model_slug}.html")

    # Broaden the supplier search only. The original model is still checked
    # against every product, even when the shop indexes a shorter name.
    if not parsed.ipad_model and not is_non_apple_plus:
        model = parsed.supplier_model
        shorter = re.sub(r" [45]g$", "", model)
        _add(_format_search_url(template, shorter, shorter))

    if parsed.ipad_model:
        _add(_format_search_url(template, parsed.supplier_model, parsed.supplier_model))
        code = parsed.ipad_code or parsed.ipad_model.codes.split()[0]
        _add(_format_search_url(template, code, code))

    return urls[:3]


def _sync_http_get(
    url: str,
    cookie_header: str,
    timeout_sec: float,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html, application/xhtml+xml;q=0.9, */*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
        "Cache-Control": "no-cache",
    }
    if cookie_header:
        headers["Cookie"] = cookie_header
    if extra_headers:
        headers.update(extra_headers)

    resp = _HTTP_POOL.request(
        "GET",
        url,
        headers=headers,
        timeout=urllib3.Timeout(
            connect=min(3.0, timeout_sec),
            read=timeout_sec,
            total=timeout_sec + 1.0,
        ),
    )
    content_type = resp.headers.get("Content-Type", "")
    # Jen's Mobiles serves Latin-1 pages, including accented quality labels.
    raw = resp.data or b""
    try:
        body = raw.decode("utf-8")
    except UnicodeDecodeError:
        charset = "cp1252" if re.search(r"iso-8859-1\b|windows-1252", content_type, re.I) else "utf-8"
        body = raw.decode(charset, errors="replace")
    return int(resp.status), content_type, body


def _sync_http_post(
    url: str,
    cookie_header: str,
    timeout_sec: float,
    *,
    form_data: dict[str, str] | None = None,
    json_body: Any | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html, application/xhtml+xml;q=0.9, */*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
        "Cache-Control": "no-cache",
    }
    if cookie_header:
        headers["Cookie"] = cookie_header
    raw_body: bytes = b""
    if json_body is not None:
        headers["Content-Type"] = "application/json"
        raw_body = json.dumps(json_body).encode("utf-8")
    elif form_data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        raw_body = urlencode(form_data).encode("utf-8")
    if extra_headers:
        headers.update(extra_headers)

    resp = _HTTP_POOL.request(
        "POST",
        url,
        body=raw_body,
        headers=headers,
        timeout=urllib3.Timeout(
            connect=min(3.0, timeout_sec),
            read=timeout_sec,
            total=timeout_sec + 1.0,
        ),
    )
    content_type = resp.headers.get("Content-Type", "")
    body = (resp.data or b"").decode("utf-8", errors="replace")
    return int(resp.status), content_type, body


def _extract_cookie_value(cookie_header: str, name: str) -> str:
    if not cookie_header or not name:
        return ""
    for part in cookie_header.split(";"):
        if "=" not in part:
            continue
        k, v = part.strip().split("=", 1)
        if k.strip() == name:
            return unquote(v.strip())
    return ""


def _merge_cookie_headers(base_cookie: str, set_cookies: list[str]) -> str:
    jar: dict[str, str] = {}
    for part in (base_cookie or "").split(";"):
        if "=" not in part:
            continue
        k, v = part.strip().split("=", 1)
        if k.strip():
            jar[k.strip()] = v.strip()
    for sc in set_cookies or []:
        first = str(sc or "").split(";", 1)[0].strip()
        if "=" in first:
            k, v = first.split("=", 1)
            if k.strip():
                jar[k.strip()] = v.strip()
    return "; ".join(f"{k}={v}" for k, v in jar.items())


def _sync_fetch_foneday(
    device_model: str,
    part_category: str,
    cookie_header: str,
    timeout_sec: float,
    *,
    parsed: ParsedQuery | None = None,
) -> tuple[int, list[RawProduct], bool, str]:
    """Query Foneday Meilisearch index + authenticated XSRF price/stock endpoints."""
    en_part = {
        "ecran": "display",
        "vitre_tactile": "digitizer",
        "dalle_ipad": "lcd",
        "bloc_ipad": "display assembly",
        "batterie": "battery",
        "connecteur": "charging port",
        "vitre_arriere": "back cover",
        "camera": "camera",
    }.get(part_category, "")
    en_query = f"{device_model} {en_part}".strip()

    meili_headers = {
        "Authorization": f"Bearer {FONEDAY_MEILI_KEY}",
        "Accept": "application/json",
    }
    hits = []
    for terms in dict.fromkeys((en_query, device_model)):
        status, _, body = _sync_http_post(
            FONEDAY_MEILI_URL, "", min(4.0, timeout_sec),
            json_body={"q": terms, "filter": 'mainCategoryName = "Parts"', "limit": 25},
            extra_headers=meili_headers,
        )
        if status >= 400:
            return status, [], False, f"Erreur Meilisearch Foneday (HTTP {status})"
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return 502, [], False, "Réponse Meilisearch Foneday invalide"
        candidates = payload.get("hits") if isinstance(payload, dict) else None
        if isinstance(candidates, list):
            hits = [
                h for h in candidates if isinstance(h, dict) and h.get("sku")
                and (parsed is None or title_matches_query(html.unescape(str(h.get("title") or "")), parsed))
            ]
        if hits:
            break

    skus = list(dict.fromkeys(str(h["sku"]).strip() for h in hits))[:25]
    if not skus:
        return 200, [], False, ""

    effective_cookies = cookie_header
    xsrf = _extract_cookie_value(effective_cookies, "XSRF-TOKEN")
    if not xsrf and effective_cookies:
        try:
            home_resp = _HTTP_POOL.request(
                "GET",
                "https://foneday.shop/fr",
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
                    "Cookie": effective_cookies,
                },
                timeout=urllib3.Timeout(connect=3.0, read=min(3.5, timeout_sec), total=min(4.5, timeout_sec + 1.0)),
            )
            home_body = (home_resp.data or b"").decode("utf-8", errors="replace")
            if detect_bot_challenge(home_body, int(home_resp.status)):
                return 403, [], False, "cloudflare"
            if home_resp.status == 401 or detect_login_page(home_body):
                return 401, [], True, "Session Foneday expirée — reconnectez-vous."
            set_cookies = (
                home_resp.headers.getlist("Set-Cookie")
                if hasattr(home_resp.headers, "getlist")
                else ([home_resp.headers.get("Set-Cookie", "")] if home_resp.headers.get("Set-Cookie") else [])
            )
            effective_cookies = _merge_cookie_headers(effective_cookies, set_cookies)
            xsrf = _extract_cookie_value(effective_cookies, "XSRF-TOKEN")
            if not xsrf:
                meta_m = re.search(
                    r'<meta[^>]*name=["\']csrf-token["\'][^>]*content=["\']([^"\']+)["\']',
                    home_body,
                    re.IGNORECASE,
                )
                if meta_m:
                    xsrf = meta_m.group(1).strip()
        except Exception:
            pass

    price_headers: dict[str, str] = {
        "Accept": "application/json",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": "https://foneday.shop",
        "Referer": "https://foneday.shop/fr",
    }
    if xsrf:
        price_headers["X-XSRF-TOKEN"] = xsrf

    p_status, _, p_body = _sync_http_post(
        FONEDAY_PRICE_URL,
        effective_cookies,
        min(4.5, timeout_sec),
        json_body={"skus": skus},
        extra_headers=price_headers,
    )
    if p_status in (403, 429) or detect_bot_challenge(p_body, p_status):
        return 403, [], False, "cloudflare"
    if p_status == 401 or (p_status == 200 and (detect_login_page(p_body) or detect_login_gate(p_body))):
        return 401, [], True, "Session Foneday expirée ou CSRF invalide — reconnectez-vous."
    if p_status >= 400:
        return p_status, [], False, f"Erreur tarif Foneday (HTTP {p_status})"

    try:
        price_payload = json.loads(p_body)
    except json.JSONDecodeError:
        return 502, [], False, "Réponse tarif Foneday invalide"

    stock_payload: dict[str, Any] | None = None
    price_map = price_payload.get("articlePriceInfos") if isinstance(price_payload, dict) else {}
    has_real_price = isinstance(price_map, dict) and any(
        isinstance(info, dict)
        and str(info.get("discountprice") or info.get("price") or "").strip() not in ("", "?", "None")
        for info in price_map.values()
    )
    if has_real_price:
        try:
            s_status, _, s_body = _sync_http_post(
                FONEDAY_STOCK_URL,
                effective_cookies,
                min(3.0, timeout_sec),
                json_body={"skus": skus},
                extra_headers=price_headers,
            )
            if s_status == 200:
                parsed_stock = json.loads(s_body)
                if isinstance(parsed_stock, dict):
                    stock_payload = parsed_stock
        except Exception:
            pass

    items, auth_needed = parse_foneday_json(hits, price_payload, stock_payload, "https://foneday.shop")
    return 200, items, auth_needed, ""


def _apply_product_details(offer, body, parsed):
    data = product_details(body, parsed)
    if data is not None:
        db.save_product_details(offer, parsed.part_category, data)


async def _check_ambiguous_offers(supplier, parsed, offers, deadline):
    # Reuse the supplier's request limits. Supplementary lookups must never lose a priced listing.
    base = urlsplit(supplier["base_url"])
    pending = {}
    for offer in db.apply_product_quality(offers, parsed.part_category, fresh_listing=True):
        url = offer["product_url"]
        try:
            target = urlsplit(url or "")
        except ValueError:
            continue
        if (target.scheme == "https" and target.netloc == base.netloc
                and re.search(r"ecran|display|screen|lcd|oled|batterie|battery|connecteur|vitre|camera|coque|cache-arriere",
                              unquote(target.path), re.I)):
            pending.setdefault(url, []).append(offer)
    cookies = db.get_session_cookie_header(supplier["id"]) if pending else ""
    # Spend the two lookups on distinct listings before checking frame variants of the same model.
    # Each result still applies only to its own URL.
    first, variants = {}, []
    for url, group in pending.items():
        family = re.sub(r"\b(?:avec|sans) chassis\b", "", normalize_text(group[0]["product_title"])).strip()
        if family in first:
            variants.append((url, group))
        else:
            first[family] = (url, group)
    for url, group in (list(first.values()) + variants)[:2]:
        remaining = min(3.0, deadline - time.perf_counter())
        if remaining < 0.5:
            break
        try:
            code, _, body = await asyncio.wait_for(
                asyncio.to_thread(_sync_http_get, url, cookies, remaining), timeout=remaining,
            )
            if code == 200 and not detect_login_page(body) and not detect_bot_challenge(body, code):
                for offer in group:
                    _apply_product_details(offer, body, parsed)
            elif code in (401, 403, 429):
                break
        except (SupplierPaused, asyncio.TimeoutError, urllib3.exceptions.HTTPError, OSError):
            break


async def fetch_supplier_offers(
    supplier: dict[str, Any],
    parsed: ParsedQuery,
    *,
    timeout_sec: float = 6.0,
    demo_mode: bool = False,
) -> SupplierFetchResult:
    deadline = time.perf_counter() + timeout_sec + 1.5
    with supplier_scope(
        supplier["id"], supplier["base_url"], timeout_sec + 3, supplier.get("session_epoch", 0),
        login_url=supplier.get("login_url", "") if supplier.get("requires_auth") else "",
    ):
        try:
            result = await _fetch_supplier_offers(supplier, parsed, timeout_sec=timeout_sec, demo_mode=demo_mode)
            if result.offers:
                if parsed.lookup_ref:
                    for offer in result.offers:
                        offer["matched_ref"] = parsed.lookup_ref
                if result.source == "live" and supplier["id"] != "tout_pour_phone":
                    await _check_ambiguous_offers(supplier, parsed, result.offers, deadline)
                else:
                    db.apply_product_quality(result.offers, parsed.part_category, fresh_listing=True)
            if result.source != "live" or (result.status == "ok" and result.offers):
                return result
            if db.supplier_pause_until(supplier["id"]) <= time.time():
                if result.status != "blocked":
                    return result
                db.pause_supplier(supplier["id"], retry_time(None, time.time()))
        except SupplierPaused:
            pass
        return SupplierFetchResult(supplier["id"], supplier["name"], "blocked",
                                   "Requêtes en pause à la demande du fournisseur.", 0, "live")


async def _fetch_supplier_offers(supplier, parsed, *, timeout_sec, demo_mode) -> SupplierFetchResult:
    """Query a single supplier concurrently, preferring imported CSV catalog or fast HTTP with B2B cookies."""
    sid = supplier["id"]
    sname = supplier["name"]
    t0 = time.perf_counter()

    if not parsed.has_device_model:
        return SupplierFetchResult(sid, sname, "empty", parsed.query_issue or "Précisez le modèle de l’appareil",
                                   0, "demo" if demo_mode else "live")

    # 1. Check imported local CSV price list for this supplier (ultra-fast <5ms)
    if supplier.get("catalog_count", 0) > 0:
        rows = await asyncio.to_thread(db.search_catalog_items, sid, parsed.model_tokens, parsed=parsed)
        offers: list[dict[str, Any]] = []
        now = time.time()
        for row in rows:
            title = row["product_title"]
            if parsed.part_category == "ecran":
                title = screen_offer_title(title, row.get("product_url"), row.get("sku"))
            tier, label = classify_quality(title, parsed.part_category)
            offers.append(
                {
                    "supplier_id": sid,
                    "supplier_name": sname,
                    "product_title": title,
                    "product_url": row.get("product_url", ""),
                    "sku": row.get("sku", ""),
                    "price_ht": round(float(row["price_ht"]), 2),
                    "in_stock": bool(row.get("in_stock", True)),
                    "quality_tier": tier,
                    "quality_label": label,
                    "raw_source": "catalog",
                    "fetched_at": now,
                }
            )
        elapsed = int((time.perf_counter() - t0) * 1000)
        if offers:
            return SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="ok",
                message=f"{len(offers)} offre(s) catalogue CSV",
                latency_ms=elapsed,
                source="catalog",
                offers=offers,
            )

    # 2. Demo Mode simulation (staggered latencies to experience non-blocking streaming immediately)
    if demo_mode:
        delay_ms = DEMO_LATENCIES_MS.get(sid, 450)
        await asyncio.sleep(delay_ms / 1000.0)
        demo_items = get_demo_products_for_supplier(sid, supplier["base_url"], parsed)
        now = time.time()
        offers = []
        for item in demo_items:
            if not title_matches_query(item["title"], parsed):
                continue
            tier, label = classify_quality(item["title"], parsed.part_category)
            offers.append(
                {
                    "supplier_id": sid,
                    "supplier_name": sname,
                    "product_title": item["title"],
                    "product_url": item.get("url", ""),
                    "sku": item.get("sku", ""),
                    "price_ht": round(float(item["price_ht"]), 2),
                    "in_stock": bool(item.get("in_stock", True)),
                    "quality_tier": tier,
                    "quality_label": label,
                    "raw_source": "demo",
                    "fetched_at": now,
                }
            )
        elapsed = int((time.perf_counter() - t0) * 1000)
        return SupplierFetchResult(
            supplier_id=sid,
            supplier_name=sname,
            status="ok" if offers else "empty",
            message=f"{len(offers)} offre(s) (démo)" if offers else "Aucune offre (démo)",
            latency_ms=elapsed,
            source="demo",
            offers=offers,
        )

    # 3. Live B2B HTTP fetch (tries clean model collection URL first when supported, then search URL)
    if db.supplier_pause_until(sid) > time.time():
        raise SupplierPaused()
    if supplier.get("session_state") == "expired" and supplier.get("last_status") == "session_expired":
        return SupplierFetchResult(sid, sname, "auth_required", "Session expirée. Connectez votre compte.", 0, "live")
    saved_cookie_header = db.get_session_cookie_header(sid)
    cookie_header = saved_cookie_header
    extra_headers: dict[str, str] | None = None
    candidate_urls = build_candidate_urls(supplier, parsed)

    # Tout-Pour-Phone hybrid Pro flow: Doofinder v6 returns matching URLs fast (~50ms) with public TTC prices,
    # then we fetch each matched product page with the Pro session cookies to extract exact `price_tax_exc` HT from cdcDatalayer.
    if sid == "tout_pour_phone":
        if supplier.get("requires_auth") and not saved_cookie_header:
            elapsed = int((time.perf_counter() - t0) * 1000)
            return SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="auth_required",
                message="Session Pro Tout-Pour-Phone non connectée",
                latency_ms=elapsed,
                source="live",
            )

        base_origin = supplier["base_url"].rstrip("/")
        df_headers = {
            "Accept": "application/json, text/plain, */*",
            "Origin": base_origin,
            "Referer": f"{base_origin}/",
        }
        matched_prods: list[RawProduct] = []
        seen_urls: set[str] = set()
        df_error: SupplierFetchResult | None = None
        deadline = time.perf_counter() + max(5.0, timeout_sec + 2.0)

        for target_url in candidate_urls:
            remaining = deadline - time.perf_counter()
            if remaining <= 0.4:
                if not matched_prods and df_error is None:
                    df_error = SupplierFetchResult(
                        supplier_id=sid,
                        supplier_name=sname,
                        status="timeout",
                        message=f"Délai dépassé ({timeout_sec:.0f} s)",
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        source="live",
                    )
                break
            req_timeout = min(timeout_sec, max(1.5, remaining))
            try:
                st_code, _, df_body = await asyncio.wait_for(
                    asyncio.to_thread(_sync_http_get, target_url, "", req_timeout, df_headers),
                    timeout=req_timeout + 1.0,
                )
            except (asyncio.TimeoutError, urllib3.exceptions.TimeoutError):
                df_error = SupplierFetchResult(
                    supplier_id=sid,
                    supplier_name=sname,
                    status="timeout",
                    message=f"Délai dépassé ({timeout_sec:.0f} s)",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    source="live",
                )
                continue
            except Exception as exc:  # noqa: BLE001
                df_error = SupplierFetchResult(
                    supplier_id=sid,
                    supplier_name=sname,
                    status="error",
                    message=f"Inaccessible ({type(exc).__name__})",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    source="live",
                )
                continue

            if st_code in (403, 429) or detect_bot_challenge(df_body, st_code):
                return SupplierFetchResult(sid, sname, "blocked", "Requêtes en pause", 0, "live")
            if st_code >= 500:
                return SupplierFetchResult(sid, sname, "error", f"HTTP {st_code}", 0, "live")
            if st_code < 400:
                df_items, _ = parse_doofinder_json(df_body, supplier["base_url"])
                for p in df_items:
                    if not p.url or p.url in seen_urls:
                        continue
                    if not title_matches_query(p.title, parsed, sku=p.sku):
                        continue
                    seen_urls.add(p.url)
                    matched_prods.append(p)
                    if len(matched_prods) >= 8:
                        break
                if matched_prods:
                    break

        if not matched_prods:
            if df_error is not None:
                return df_error
            return SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="empty",
                message="Aucune pièce correspondante",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                source="live",
            )

        tva_divisor = 1.0 + float(db.get_settings().get("tva_rate", "20")) / 100.0

        async def _fetch_tpp_page(prod: RawProduct) -> tuple[RawProduct, str, int, str]:
            rem = max(1.8, deadline - time.perf_counter())
            page_timeout = min(4.0, rem)
            try:
                st_p, _, html_p = await asyncio.wait_for(
                    asyncio.to_thread(
                        _sync_http_get,
                        prod.url,
                        saved_cookie_header,
                        page_timeout,
                        TPP_HTML_HEADERS,
                    ),
                    timeout=page_timeout + 1.0,
                )
                return prod, "ok", st_p, html_p
            except (asyncio.TimeoutError, urllib3.exceptions.TimeoutError):
                return prod, "timeout", 0, ""
            except Exception:
                return prod, "error", 0, ""

        page_results = await asyncio.gather(*[_fetch_tpp_page(p) for p in matched_prods[:8]])
        now = time.time()
        offers: list[dict[str, Any]] = []
        blocked_count = 0
        auth_error_count = 0
        guest_price_count = 0
        timeout_count = 0

        for prod, fetch_state, st_p, html_p in page_results:
            if fetch_state == "timeout":
                timeout_count += 1
                continue
            if fetch_state != "ok":
                continue
            if st_p in (403, 429) or detect_bot_challenge(html_p, st_p):
                blocked_count += 1
                continue
            if st_p == 401 or (st_p == 200 and detect_login_page(html_p)):
                auth_error_count += 1
                continue
            if st_p == 200:
                info = parse_tout_pour_phone_product_html(
                    html_p,
                    public_ttc=prod.price_ht,
                    tva_divisor=tva_divisor,
                )
                if info["is_pro"] and info["price_ht"] is not None:
                    price_ht = round(float(info["price_ht"]), 2)
                    if not is_plausible_part_price(price_ht, parsed.part_category):
                        continue
                    title = prod.title
                    if parsed.part_category == "ecran":
                        title = screen_offer_title(title, prod.url, prod.sku)
                    tier, label = classify_quality(title, parsed.part_category)
                    offers.append(
                        {
                            "supplier_id": sid,
                            "supplier_name": sname,
                            "product_title": title,
                            "product_url": prod.url,
                            "sku": prod.sku,
                            "price_ht": price_ht,
                            "in_stock": bool(info["in_stock"]),
                            "quality_tier": tier,
                            "quality_label": label,
                            "raw_source": "live",
                            "fetched_at": now,
                        }
                    )
                    _apply_product_details(offers[-1], html_p, parsed)
                elif info["price_ht"] is not None and not info["is_pro"]:
                    guest_price_count += 1
                elif detect_login_gate(html_p):
                    auth_error_count += 1

        elapsed = int((time.perf_counter() - t0) * 1000)
        if offers:
            return SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="ok",
                message=f"{len(offers)} offre(s) Pro HT",
                latency_ms=elapsed,
                source="live",
                offers=offers,
            )
        if blocked_count > 0:
            return SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="blocked",
                message="Consultation des fiches en pause à la demande du fournisseur.",
                latency_ms=elapsed,
                source="live",
            )
        if guest_price_count > 0 or auth_error_count > 0:
            return SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="auth_required",
                message="Session Pro Tout-Pour-Phone refusée — reconnectez votre compte Pro.",
                latency_ms=elapsed,
                source="live",
            )
        if timeout_count > 0:
            return SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="timeout",
                message=f"Délai dépassé ({timeout_sec:.0f} s)",
                latency_ms=elapsed,
                source="live",
            )
        return SupplierFetchResult(
            supplier_id=sid,
            supplier_name=sname,
            status="empty",
            message="Aucune pièce correspondante",
            latency_ms=elapsed,
            source="live",
        )

    is_doofinder = (
        supplier.get("platform") == "doofinder"
        or any("doofinder.com" in u for u in candidate_urls)
    )
    if is_doofinder:
        base_origin = supplier["base_url"].rstrip("/")
        cookie_header = ""
        extra_headers = {
            "Accept": "application/json, text/plain, */*",
            "Origin": base_origin,
            "Referer": f"{base_origin}/",
        }

    is_bricophone = (
        sid == "brico_phone"
        or supplier.get("platform") == "bricophone"
        or any("bricophone.de" in u for u in candidate_urls)
    )
    if is_bricophone:
        base_origin = supplier["base_url"].rstrip("/")
        cookie_header = ""
        extra_headers = {
            "Accept": "application/json, text/plain, */*",
            "Origin": base_origin,
            "Referer": f"{base_origin}/",
        }

    if sid != "mobilax" and supplier.get("requires_auth") and not cookie_header:
        elapsed = int((time.perf_counter() - t0) * 1000)
        return SupplierFetchResult(
            supplier_id=sid,
            supplier_name=sname,
            status="auth_required",
            message="Session B2B non connectée",
            latency_ms=elapsed,
            source="live",
        )

    # Mobilax uses Next.js App Router + JSON API apiv2.mobilax.fr with Authorization: Bearer <jwt>
    # and auto-refreshes its 30-min access JWT transparently via web_mobi_refresh_token / NextAuth cookies.
    mobilax_refreshed = False
    if sid == "mobilax":
        from backend.suppliers.auth import refresh_mobilax_token

        bearer = db.get_session_bearer_info(sid)
        if not bearer:
            elapsed = int((time.perf_counter() - t0) * 1000)
            return SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="auth_required",
                message="Session Mobilax requise — utilisez Connecter-Chrome-B2B.bat",
                latency_ms=elapsed,
                source="live",
            )
        if (not bearer.get("token") or bearer.get("expired")) and bearer.get("has_refresh"):
            bearer = await refresh_mobilax_token(timeout_sec=min(4.5, timeout_sec))
            mobilax_refreshed = True

        token = bearer.get("token")
        if not token or bearer.get("expired"):
            elapsed = int((time.perf_counter() - t0) * 1000)
            return SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="error" if bearer.get("has_refresh") and not bearer.get("renewal_rejected") else "auth_required",
                message="Renouvellement de session indisponible" if bearer.get("has_refresh") and not bearer.get("renewal_rejected") else "Session Mobilax expirée — reconnectez-vous via Connecter-Chrome-B2B.bat",
                latency_ms=elapsed,
                source="live",
            )
        cid = bearer.get("customer_id")
        mobilax_cid = cid
        cid_param = f"&id_customer={cid}" if cid else ""
        mobilax_queries: list[str] = [parsed.search_terms]
        if parsed.part_category == "vitre_arriere":
            mobilax_queries.append(f"cache arriere {parsed.device_model}")
        if re.search(r"\bplus\b", parsed.device_model) and not parsed.device_model.startswith(("iphone", "ipad")):
            mobilax_queries.append(re.sub(r"\s+plus\b", "+", parsed.search_terms))
        if parsed.device_model not in mobilax_queries:
            mobilax_queries.append(parsed.device_model)
        if parsed.lookup_ref:
            mobilax_queries = [parsed.lookup_ref]
        candidate_urls = [
            f"https://apiv2.mobilax.fr/v1.0/catalogs/web/products?search={quote(q_str, safe='')}&id_lang=1{cid_param}&no_log=true&limit=40"
            for q_str in mobilax_queries[:3]
        ]
        extra_headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://www.mobilax.fr",
            "Referer": "https://www.mobilax.fr/",
        }
        cookie_header = ""
    else:
        mobilax_cid = None

    # Use the same HT threshold to stop a fallback search and to publish offers.
    # An unpriced hit on the first page must not mask a priced hit on the next.
    is_ttc = str(supplier.get("price_tax_type", "HT")).upper() == "TTC"
    divisor = 1.0 + float(db.get_settings().get("tva_rate", "20")) / 100.0 if is_ttc else 1.0
    matches: dict[tuple[str, str, str], tuple[RawProduct, float]] = {}
    saw_products = False

    def collect(products: list[RawProduct]) -> None:
        nonlocal saw_products
        saw_products = saw_products or bool(products)
        for product in products:
            if product.price_ht is None:
                continue
            price_ht = round(product.price_ht / divisor, 2) if is_ttc else product.price_ht
            if not is_plausible_part_price(price_ht, parsed.part_category):
                continue
            key = (product.sku, product.title, product.url)
            if key not in matches and title_matches_query(product.title, parsed, sku=product.sku):
                matches[key] = (product, price_ht)

    auth_needed = False
    last_error: SupplierFetchResult | None = None
    deadline = time.perf_counter() + max(4.0, timeout_sec + 1.5)

    if sid == "foneday" or supplier.get("platform") == "foneday":
        try:
            f_status, f_items, f_auth, f_err = await asyncio.wait_for(
                asyncio.to_thread(
                    _sync_fetch_foneday,
                    parsed.supplier_model,
                    parsed.part_category,
                    cookie_header,
                    timeout_sec,
                    parsed=parsed,
                ),
                timeout=timeout_sec + 2.5,
            )
            if f_status in (403, 429) or f_err == "cloudflare":
                return SupplierFetchResult(
                    supplier_id=sid,
                    supplier_name=sname,
                    status="blocked",
                    message="Requêtes en pause à la demande du fournisseur.",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    source="live",
                )
            collect(f_items)
            auth_needed = f_auth
            if f_err and not f_items and not f_auth:
                last_error = SupplierFetchResult(
                    supplier_id=sid,
                    supplier_name=sname,
                    status="error" if f_status >= 400 else "empty",
                    message=f_err,
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    source="live",
                )
        except (asyncio.TimeoutError, urllib3.exceptions.TimeoutError):
            last_error = SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="timeout",
                message=f"Délai dépassé ({timeout_sec:.0f} s)",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                source="live",
            )
        except Exception as exc:  # noqa: BLE001
            last_error = SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="error",
                message=f"Inaccessible ({type(exc).__name__})",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                source="live",
            )
    elif sid == "m_electronique" or supplier.get("platform") == "melectronique":
        base_m = supplier["base_url"].rstrip("/")
        ajax_headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Origin": base_m,
            "Referer": f"{base_m}/fr/",
        }
        post_saw_auth_hint = False
        try:
            req_timeout = min(timeout_sec, max(1.5, deadline - time.perf_counter()))
            p_status, _, p_body = await asyncio.wait_for(
                asyncio.to_thread(
                    _sync_http_post,
                    MELECTRONIQUE_AJAX_URL,
                    cookie_header,
                    req_timeout,
                    form_data={"filter[all][recherche]": parsed.search_terms, "version_search": "2"},
                    extra_headers=ajax_headers,
                ),
                timeout=req_timeout + 1.0,
            )
            if p_status in (403, 429) or detect_bot_challenge(p_body, p_status):
                return SupplierFetchResult(
                    supplier_id=sid,
                    supplier_name=sname,
                    status="blocked",
                    message="Requêtes en pause à la demande du fournisseur.",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    source="live",
                )
            if p_status == 401 or (p_status == 200 and detect_login_page(p_body)):
                return SupplierFetchResult(
                    supplier_id=sid,
                    supplier_name=sname,
                    status="auth_required",
                    message="Connexion B2B requise",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    source="live",
                )
            if p_status < 400:
                parsed_prods, url_auth_needed = parse_melectronique_html(p_body, base_m)
                if url_auth_needed:
                    post_saw_auth_hint = True
                collect(parsed_prods)
        except (asyncio.TimeoutError, urllib3.exceptions.TimeoutError):
            last_error = SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="timeout",
                message=f"Délai dépassé ({timeout_sec:.0f} s)",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                source="live",
            )
        except Exception as exc:  # noqa: BLE001
            last_error = SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="error",
                message=f"Inaccessible ({type(exc).__name__})",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                source="live",
            )

        if not matches:
            slug_candidates: list[str] = []
            for slug_src in (parsed.device_model, parsed.model_phrase):
                s_val = slug_src.strip().replace(" ", "-")
                if s_val and s_val not in slug_candidates:
                    slug_candidates.append(s_val)
            for slug in slug_candidates:
                remaining = deadline - time.perf_counter()
                if remaining <= 0.4:
                    break
                req_timeout = min(timeout_sec, max(1.5, remaining))
                get_url = f"{base_m}/fr/{slug}.html"
                try:
                    g_status, _, g_body = await asyncio.wait_for(
                        asyncio.to_thread(_sync_http_get, get_url, cookie_header, req_timeout, None),
                        timeout=req_timeout + 1.0,
                    )
                except (asyncio.TimeoutError, urllib3.exceptions.TimeoutError):
                    continue
                except Exception:
                    continue
                if g_status in (404, 410):
                    continue
                if g_status in (403, 429) or detect_bot_challenge(g_body, g_status):
                    return SupplierFetchResult(
                        supplier_id=sid,
                        supplier_name=sname,
                        status="blocked",
                        message="Requêtes en pause à la demande du fournisseur.",
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        source="live",
                    )
                if g_status == 401 or (g_status == 200 and detect_login_page(g_body)):
                    return SupplierFetchResult(
                        supplier_id=sid,
                        supplier_name=sname,
                        status="auth_required",
                        message="Connexion B2B requise",
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        source="live",
                    )
                parsed_prods, url_auth_needed = parse_melectronique_html(g_body, base_m)
                collect(parsed_prods)
                if url_auth_needed:
                    auth_needed = True
                    break
                if matches:
                    break
            if not saw_products and post_saw_auth_hint:
                auth_needed = True
    else:
        for target_url in candidate_urls:
            remaining = deadline - time.perf_counter()
            if remaining <= 0.4:
                if not saw_products and last_error is None:
                    last_error = SupplierFetchResult(
                        supplier_id=sid,
                        supplier_name=sname,
                        status="timeout",
                        message=f"Délai dépassé ({timeout_sec:.0f} s)",
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        source="live",
                    )
                break

            req_timeout = min(timeout_sec, max(1.5, remaining))
            try:
                status_code, content_type, body = await asyncio.wait_for(
                    asyncio.to_thread(
                        _sync_http_get, target_url, cookie_header, req_timeout, extra_headers
                    ),
                    timeout=req_timeout + 1.0,
                )
            except (asyncio.TimeoutError, urllib3.exceptions.TimeoutError):
                elapsed = int((time.perf_counter() - t0) * 1000)
                last_error = SupplierFetchResult(
                    supplier_id=sid,
                    supplier_name=sname,
                    status="timeout",
                    message=f"Délai dépassé ({timeout_sec:.0f} s)",
                    latency_ms=elapsed,
                    source="live",
                )
                continue
            except Exception as exc:  # noqa: BLE001
                elapsed = int((time.perf_counter() - t0) * 1000)
                last_error = SupplierFetchResult(
                    supplier_id=sid,
                    supplier_name=sname,
                    status="error",
                    message=f"Inaccessible ({type(exc).__name__})",
                    latency_ms=elapsed,
                    source="live",
                )
                continue

            # If Mobilax rejected the access token with 401, silently refresh once and retry immediately
            if sid == "mobilax" and status_code == 401 and not mobilax_refreshed:
                from backend.suppliers.auth import refresh_mobilax_token

                mobilax_refreshed = True
                failed_tok = str((extra_headers or {}).get("Authorization", "")).replace("Bearer ", "").strip()
                new_b = await refresh_mobilax_token(timeout_sec=min(4.0, timeout_sec), failed_token=failed_tok)
                if new_b.get("customer_id"):
                    mobilax_cid = new_b["customer_id"]
                    if "id_customer=" not in target_url:
                        target_url = f"{target_url}&id_customer={mobilax_cid}"
                if new_b.get("has_refresh") and new_b.get("token") == failed_tok and not new_b.get("renewal_rejected"):
                    return SupplierFetchResult(sid, sname, "error", "Renouvellement Mobilax indisponible.", 0, "live")
                if new_b.get("token") and new_b["token"] != failed_tok and not new_b.get("expired"):
                    extra_headers = {
                        **(extra_headers or {}),
                        "Authorization": f"Bearer {new_b['token']}",
                    }
                    try:
                        status_code, content_type, body = await asyncio.wait_for(
                            asyncio.to_thread(
                                _sync_http_get, target_url, cookie_header, req_timeout, extra_headers
                            ),
                            timeout=req_timeout + 1.0,
                        )
                    except Exception:
                        return SupplierFetchResult(sid, sname, "error", "Vérification du renouvellement indisponible.", 0, "live")

            elapsed = int((time.perf_counter() - t0) * 1000)

            if status_code >= 500:
                return SupplierFetchResult(sid, sname, "error", f"HTTP {status_code}", elapsed, "live")
            if status_code == 404 or status_code == 410:
                # Direct collection slug didn't exist for this model — fall through to search URL
                continue

            if status_code == 401 and not detect_bot_challenge(body, status_code):
                msg = (
                    f"Session Mobilax refusée (HTTP {status_code}) — reconnectez-vous"
                    if sid == "mobilax"
                    else "Connexion B2B requise"
                )
                return SupplierFetchResult(
                    supplier_id=sid,
                    supplier_name=sname,
                    status="auth_required",
                    message=msg,
                    latency_ms=elapsed,
                    source="live",
                )

            if status_code in (403, 429) or detect_bot_challenge(body, status_code):
                return SupplierFetchResult(
                    supplier_id=sid,
                    supplier_name=sname,
                    status="blocked",
                    message="Requêtes en pause à la demande du fournisseur.",
                    latency_ms=elapsed,
                    source="live",
                )

            parsed_prods, url_auth_needed = parse_supplier_response(
                supplier.get("platform", "generic"),
                body,
                supplier["base_url"],
                content_type,
            )
            if sid == "mobilax" and url_auth_needed and not mobilax_refreshed:
                from backend.suppliers.auth import refresh_mobilax_token

                mobilax_refreshed = True
                failed_tok = str((extra_headers or {}).get("Authorization", "")).replace("Bearer ", "").strip()
                new_b = await refresh_mobilax_token(timeout_sec=min(4.0, timeout_sec), failed_token=failed_tok)
                if new_b.get("customer_id"):
                    mobilax_cid = new_b["customer_id"]
                    if "id_customer=" not in target_url:
                        target_url = f"{target_url}&id_customer={mobilax_cid}"
                if new_b.get("has_refresh") and new_b.get("token") == failed_tok and not new_b.get("renewal_rejected"):
                    return SupplierFetchResult(sid, sname, "error", "Renouvellement Mobilax indisponible.", 0, "live")
                if new_b.get("token") and new_b["token"] != failed_tok and not new_b.get("expired"):
                    extra_headers = {
                        **(extra_headers or {}),
                        "Authorization": f"Bearer {new_b['token']}",
                    }
                    try:
                        status_code, content_type, body = await asyncio.wait_for(
                            asyncio.to_thread(
                                _sync_http_get, target_url, cookie_header, req_timeout, extra_headers
                            ),
                            timeout=req_timeout + 1.0,
                        )
                        if status_code < 400 and not detect_bot_challenge(body, status_code):
                            parsed_prods, url_auth_needed = parse_supplier_response(
                                supplier.get("platform", "generic"),
                                body,
                                supplier["base_url"],
                                content_type,
                            )
                    except Exception:
                        pass

            collect(parsed_prods)
            if url_auth_needed:
                if sid == "deshgsm" and "/suggest.json" in target_url:
                    continue
                auth_needed = True
                break
            if matches:
                break

    elapsed = int((time.perf_counter() - t0) * 1000)
    if not saw_products and not auth_needed and last_error is not None:
        return last_error

    if auth_needed and not supplier.get("requires_auth"):
        return SupplierFetchResult(sid, sname, "empty", "Aucun prix public disponible.", elapsed, "live")
    if auth_needed:
        msg = (
            f"Prix masqués sur Mobilax (id_customer={'OK' if mobilax_cid else 'absent'}) — reconnectez votre compte pro B2B"
            if sid == "mobilax"
            else "Prix masqués — connectez votre compte pro B2B"
        )
        return SupplierFetchResult(
            supplier_id=sid,
            supplier_name=sname,
            status="auth_required",
            message=msg,
            latency_ms=elapsed,
            source="live",
        )

    now = time.time()
    offers = []
    for prod, normalized_ht in matches.values():
        title = prod.title
        if parsed.part_category == "ecran":
            title = screen_offer_title(title, prod.url, prod.sku)
        tier, label = classify_quality(title, parsed.part_category)
        offers.append(
            {
                "supplier_id": sid,
                "supplier_name": sname,
                "product_title": title,
                "product_url": prod.url,
                "sku": prod.sku,
                "price_ht": normalized_ht,
                "price_ttc": prod.price_ht if is_ttc else None,
                "quality_badge": prod.quality_badge,
                "in_stock": prod.in_stock,
                "quality_tier": tier,
                "quality_label": label,
                "raw_source": "live",
                "fetched_at": now,
            }
        )

    if not offers:
        if sid != "mobilax" and supplier.get("requires_auth") and not cookie_header:
            return SupplierFetchResult(
                supplier_id=sid,
                supplier_name=sname,
                status="auth_required",
                message="Session B2B non connectée",
                latency_ms=elapsed,
                source="live",
            )
        return SupplierFetchResult(
            supplier_id=sid,
            supplier_name=sname,
            status="empty",
            message="Aucune pièce correspondante",
            latency_ms=elapsed,
            source="live",
        )

    return SupplierFetchResult(
        supplier_id=sid,
        supplier_name=sname,
        status="ok",
        message=f"{len(offers)} offre(s)",
        latency_ms=elapsed,
        source="live",
        offers=offers,
    )
