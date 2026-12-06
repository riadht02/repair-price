"""B2B supplier authentication helpers: live session verification, in-memory form login, and local Chrome login."""

from __future__ import annotations

import asyncio
import html
import http.cookiejar
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import urllib3

from backend import db
from backend.suppliers.connector import (
    TPP_HTML_HEADERS,
    USER_AGENT,
    _HTTP_POOL,
    _sync_fetch_foneday,
    _sync_http_get,
)
from backend.suppliers.parsers import (
    detect_bot_challenge,
    detect_login_gate,
    parse_doofinder_json,
    parse_tout_pour_phone_product_html,
)

# Mobilax rotates its single-use refreshToken on every refresh call.
# Serialize all refreshes across concurrent search / multi-part / session-check threads
# so two workers never send the same refreshToken twice and invalidate it.
_MOBILAX_REFRESH_LOCK = threading.Lock()

CAPTCHA_MARKERS = (
    "g-recaptcha",
    "recaptcha/api",
    "h-captcha",
    "hcaptcha.com",
    "cf-turnstile",
    "challenges.cloudflare.com",
)

LOGIN_FAIL_MARKERS = (
    "identifiants invalides",
    "mot de passe incorrect",
    "email ou mot de passe",
    "invalid login",
    "incorrect email",
    "echec d'authentification",
    "échec d'authentification",
    "compte introuvable",
    "bad credentials",
    "login failed",
)


def _has_captcha(html_body: str) -> bool:
    low = html_body.lower()
    return any(m in low for m in CAPTCHA_MARKERS)


def _extract_login_form(html_body: str, page_url: str) -> tuple[str, dict[str, str], str, str]:
    """Find the login <form>, its action URL, hidden fields (CSRF), and email/password input names."""
    forms = re.findall(r"<form\b[^>]*>.*?</form>", html_body, flags=re.IGNORECASE | re.DOTALL)
    chosen = ""
    for f in forms:
        if re.search(r'type=["\']password["\']', f, re.IGNORECASE):
            chosen = f
            break
    if not chosen:
        return page_url, {}, "email", "password"

    action_m = re.search(r'action=["\']([^"\']*)["\']', chosen, re.IGNORECASE)
    action_url = urllib.parse.urljoin(page_url, html.unescape(action_m.group(1))) if action_m else page_url

    hidden_fields: dict[str, str] = {}
    email_field = "email"
    password_field = "password"

    for inp in re.finditer(r"<input\b[^>]*>", chosen, flags=re.IGNORECASE):
        tag = inp.group(0)
        name_m = re.search(r'name=["\']([^"\']+)["\']', tag, re.IGNORECASE)
        if not name_m:
            continue
        name = html.unescape(name_m.group(1))
        type_m = re.search(r'type=["\']([^"\']+)["\']', tag, re.IGNORECASE)
        itype = (type_m.group(1).lower() if type_m else "text")
        val_m = re.search(r'value=["\']([^"\']*)["\']', tag, re.IGNORECASE)
        val = html.unescape(val_m.group(1)) if val_m else ""

        if itype == "hidden":
            hidden_fields[name] = val
        elif itype == "password":
            password_field = name
        elif itype in ("email", "text") and any(
            k in name.lower() for k in ("email", "mail", "user", "login", "identifiant")
        ):
            email_field = name

    # Common platform hints
    if "submitLogin" not in hidden_fields and "prestashop" in html_body.lower():
        hidden_fields["submitLogin"] = "1"

    return action_url, hidden_fields, email_field, password_field


def _sync_login_with_credentials(
    supplier: dict[str, Any],
    email: str,
    password: str,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    """Perform an in-memory HTTP form login (never writes email/password to disk). Saves only session cookies."""
    login_url = supplier.get("login_url") or supplier["base_url"]
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [
        ("User-Agent", USER_AGENT),
        ("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"),
        ("Accept-Language", "fr-FR,fr;q=0.9"),
    ]

    try:
        with opener.open(login_url, timeout=timeout_sec) as resp:
            page_url = resp.geturl()
            body = resp.read().decode("utf-8", errors="replace")
            status = getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        if detect_bot_challenge(body, exc.code):
            return {
                "ok": False,
                "needs_browser": True,
                "message": "Protection anti-robot détectée : cliquez sur « Ouvrir Chrome » pour vous connecter en 5 secondes.",
            }
        return {
            "ok": False,
            "needs_browser": True,
            "message": f"Page de connexion inaccessible (HTTP {exc.code}). Utilisez « Ouvrir Chrome ».",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "needs_browser": True,
            "message": f"Impossible de joindre le site ({type(exc).__name__}).",
        }

    if detect_bot_challenge(body, status) or _has_captcha(body):
        return {
            "ok": False,
            "needs_browser": True,
            "message": "CAPTCHA / vérification détectée sur ce site : utilisez « Ouvrir Chrome » pour vous connecter manuellement.",
        }

    action_url, fields, email_field, password_field = _extract_login_form(body, page_url)
    fields[email_field] = email
    fields[password_field] = password

    encoded = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        action_url,
        data=encoded,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": page_url,
        },
        method="POST",
    )

    try:
        with opener.open(req, timeout=timeout_sec) as post_resp:
            final_url = post_resp.geturl()
            post_body = post_resp.read().decode("utf-8", errors="replace")
            post_status = getattr(post_resp, "status", 200)
    except urllib.error.HTTPError as exc:
        post_body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return {
            "ok": False,
            "needs_browser": True,
            "message": f"Connexion refusée (HTTP {exc.code}). Vérifiez vos identifiants ou utilisez « Ouvrir Chrome ».",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "needs_browser": True,
            "message": f"Erreur lors de l'envoi du formulaire ({type(exc).__name__}).",
        }

    # Wipe credentials from local dict immediately
    fields.clear()

    if detect_bot_challenge(post_body, post_status) or _has_captcha(post_body):
        return {
            "ok": False,
            "needs_browser": True,
            "message": "Vérification supplémentaire demandée : utilisez « Ouvrir Chrome » pour terminer la connexion.",
        }

    low_body = post_body.lower()
    if any(m in low_body for m in LOGIN_FAIL_MARKERS):
        return {
            "ok": False,
            "needs_browser": False,
            "message": "Email ou mot de passe refusé par le fournisseur.",
        }

    cookies = [
        {
            "name": c.name,
            "value": c.value,
            "domain": c.domain,
            "path": c.path,
        }
        for c in jar
    ]

    # Check if we left the login URL or got authenticated cookies
    still_on_login = (
        urllib.parse.urlparse(final_url).path.rstrip("/")
        == urllib.parse.urlparse(login_url).path.rstrip("/")
        and re.search(r'type=["\']password["\']', post_body, re.IGNORECASE) is not None
    )

    if not cookies or still_on_login:
        return {
            "ok": False,
            "needs_browser": True,
            "message": "Ce site nécessite une connexion via navigateur (JS/2FA) : cliquez sur « Ouvrir Chrome ».",
        }

    db.save_session_cookies(supplier["id"], cookies=cookies)
    chk = _sync_verify_supplier_session(supplier, timeout_sec=6.0)
    if chk.get("active"):
        return {
            "ok": True,
            "status": "active",
            "session_state": "active",
            "cookies_saved": len(cookies),
            "message": f"Connecté à {supplier['name']} — {chk.get('message')}",
        }
    return {
        "ok": False,
        "needs_browser": True,
        "status": "expired",
        "session_state": "expired",
        "cookies_saved": len(cookies),
        "message": f"Cookies enregistrés mais prix non accessibles ({chk.get('message')}). Utilisez « Ouvrir Chrome ».",
    }


async def login_with_credentials(
    supplier: dict[str, Any],
    email: str,
    password: str,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    return await asyncio.to_thread(_sync_login_with_credentials, supplier, email, password, timeout_sec)


def _extract_mobilax_customer_id(payload: Any) -> int | None:
    return db._extract_customer_id_from_obj(payload)


def _extract_mobilax_tokens_from_payload(payload: Any) -> tuple[str, str]:
    """Extract (access_jwt, refresh_token) from any Mobilax JSON response shape."""
    if not isinstance(payload, dict):
        return "", ""
    data_obj = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    user_obj = payload.get("user") if isinstance(payload.get("user"), dict) else {}
    customer_obj = payload.get("customer") if isinstance(payload.get("customer"), dict) else {}
    sources = (data_obj, user_obj, customer_obj, payload)
    new_token = ""
    for src in sources:
        for k in ("token", "accessToken", "access_token", "jwt"):
            v = src.get(k)
            if isinstance(v, str) and v.strip():
                jwt_val = db._find_jwt_in_text(v)
                if jwt_val:
                    new_token = jwt_val
                    break
        if new_token:
            break
    new_refresh = ""
    for src in sources:
        for k in ("refreshToken", "refresh_token"):
            v = src.get(k)
            if isinstance(v, str) and v.strip():
                new_refresh = v.strip()
                break
        if new_refresh:
            break
    return new_token, new_refresh


def _sync_refresh_mobilax_token(
    timeout_sec: float = 5.0,
    failed_token: str = "",
) -> dict[str, Any]:
    """Silently refresh Mobilax's short-lived (30 min) access JWT using stored refresh_token or NextAuth cookies.

    Serialized via _MOBILAX_REFRESH_LOCK because Mobilax rotates its single-use refreshToken
    on every exchange; double-checked locking ensures concurrent threads reuse the fresh JWT.
    """
    with _MOBILAX_REFRESH_LOCK:
        bearer = db.get_session_bearer_info("mobilax")
        current_tok = str(bearer.get("token") or "").strip()
        # Double-check: a sibling thread may have already refreshed & saved a fresh token while we waited
        if current_tok and not bearer.get("expired") and (not failed_token or current_tok != failed_token):
            return bearer

        refresh_tok = str(bearer.get("refresh_token") or "").strip()
        cookie_header = db.get_session_cookie_header("mobilax")

        def _exchange_refresh(rt: str) -> dict[str, Any] | None:
            if not rt:
                return None
            try:
                resp = _HTTP_POOL.request(
                    "POST",
                    "https://apiv2.mobilax.fr/v1.0/user/refresh-token",
                    body=json.dumps({"refreshToken": rt}).encode("utf-8"),
                    headers={
                        "User-Agent": USER_AGENT,
                        "Content-Type": "application/json",
                        "Accept": "application/json, text/plain, */*",
                        "Origin": "https://www.mobilax.fr",
                        "Referer": "https://www.mobilax.fr/",
                    },
                    timeout=urllib3.Timeout(connect=3.0, read=timeout_sec, total=timeout_sec + 1.0),
                )
                if resp.status == 200:
                    payload = json.loads(resp.data.decode("utf-8", errors="replace"))
                    new_token, new_refresh = _extract_mobilax_tokens_from_payload(payload)
                    cid = _extract_mobilax_customer_id(payload)
                    if new_token:
                        db.save_session_cookies(
                            "mobilax",
                            bearer_token=str(new_token),
                            refresh_token=str(new_refresh or rt),
                            customer_id=cid,
                            merge_existing=True,
                        )
                        return db.get_session_bearer_info("mobilax")
            except Exception:
                pass
            return None

        # 1. If we have a saved refresh token, exchange it via Mobilax's official refresh endpoint
        exchanged = _exchange_refresh(refresh_tok)
        if exchanged and exchanged.get("token") and not exchanged.get("expired"):
            return exchanged

        # 2. Fallback: ask NextAuth /api/auth/session using saved www.mobilax.fr cookies
        if cookie_header:
            try:
                resp = _HTTP_POOL.request(
                    "GET",
                    "https://www.mobilax.fr/api/auth/session",
                    headers={
                        "User-Agent": USER_AGENT,
                        "Accept": "application/json",
                        "Cookie": cookie_header,
                        "Referer": "https://www.mobilax.fr/",
                    },
                    timeout=urllib3.Timeout(connect=3.0, read=timeout_sec, total=timeout_sec + 1.0),
                )
                if resp.status == 200:
                    sess = json.loads(resp.data.decode("utf-8", errors="replace"))
                    new_tok, new_rt = _extract_mobilax_tokens_from_payload(sess)
                    cid = _extract_mobilax_customer_id(sess)
                    if new_tok or new_rt or cid is not None:
                        db.save_session_cookies(
                            "mobilax",
                            bearer_token=new_tok or None,
                            refresh_token=new_rt or None,
                            customer_id=cid,
                            merge_existing=True,
                        )
                        refreshed = db.get_session_bearer_info("mobilax")
                        if refreshed.get("token") and not refreshed.get("expired"):
                            return refreshed
                        # If NextAuth gave us a newer refreshToken with an expired access token, exchange it now
                        if new_rt and new_rt != refresh_tok:
                            exchanged2 = _exchange_refresh(new_rt)
                            if exchanged2 and exchanged2.get("token") and not exchanged2.get("expired"):
                                return exchanged2
            except Exception:
                pass

        return db.get_session_bearer_info("mobilax")


async def refresh_mobilax_token(
    timeout_sec: float = 5.0,
    failed_token: str = "",
) -> dict[str, Any]:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_sync_refresh_mobilax_token, timeout_sec, failed_token),
            timeout=timeout_sec + 3.0,
        )
    except Exception:
        return db.get_session_bearer_info("mobilax")


def _build_verify_probe_url(supplier: dict[str, Any]) -> str:
    """Choose a fast, honest probe URL guaranteed to return priced products when functional and 0 prices when logged out."""
    sid = supplier["id"]
    base = supplier["base_url"].rstrip("/")
    if sid == "deshgsm":
        # Shopify suggest.json leaks catalog prices even when logged out; main-search enforces the customer session cookie!
        return f"{base}/search?type=product&q=ecran+iphone+14&section_id=main-search"
    if sid == "tout_pour_phone" or supplier.get("platform") == "doofinder":
        tmpl = str(supplier.get("search_url") or "")
        if "doofinder.com" in tmpl:
            probe = (
                tmpl.replace("{query}", "ecran+iphone+14")
                .replace("{query_path}", "ecran%20iphone%2014")
                .replace("{model_only}", "iphone+14")
            )
            return re.sub(r"([?&]rpp=)\d+", r"\g<1>5", probe)
        return "https://eu1-search.doofinder.com/6/68c56193f74e9e0cbe8e851e9021bd61/_search?query=ecran+iphone+14&rpp=5&page=1"
    if sid == "france_access":
        return f"{base}/recherche?s=iphone+14"
    if sid == "m_electronique" or supplier.get("platform") == "melectronique":
        return f"{base}/fr/iphone-14.html"
    return (
        supplier["search_url"]
        .replace("{query}", "ecran+iphone+14")
        .replace("{query_path}", "ecran%20iphone%2014")
        .replace("{model_only}", "iphone+14")
    )


def _sync_verify_supplier_session(
    supplier: dict[str, Any],
    timeout_sec: float = 6.0,
) -> dict[str, Any]:
    """Actively prove whether a supplier returns real numeric prices right now.

    Zero-lie contract:
      - GREEN (active=True, session_state='active') ONLY if HTTP 200, no bot challenge,
        no login gate, AND >= 1 real numeric product price was parsed from the live response.
      - RED (active=False, session_state='disconnected'|'expired') on missing auth, timeout,
        network error, HTTP != 200, Cloudflare block, login gate, or 0 priced products.
    """
    from backend.suppliers.parsers import parse_supplier_response

    sid = supplier["id"]
    sname = supplier["name"]
    requires_auth = bool(supplier.get("requires_auth", True))
    cookie_header = db.get_session_cookie_header(sid)
    extra_headers: dict[str, str] | None = None
    mobilax_token = ""
    mobilax_refreshed = False

    if sid == "mobilax":
        bearer = db.get_session_bearer_info(sid)
        if not bearer:
            msg = "Non connecté (utilisez Connecter-Chrome-B2B.bat)"
            db.update_supplier_runtime(sid, "disconnected", message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "disconnected",
                "message": msg,
                "latency_ms": 0,
                "priced_count": 0,
            }
        if (not bearer.get("token") or bearer.get("expired")) and bearer.get("has_refresh"):
            bearer = _sync_refresh_mobilax_token(timeout_sec=min(5.0, timeout_sec))
            mobilax_refreshed = True

        token = str(bearer.get("token") or "")
        mobilax_token = token
        if not token or bearer.get("expired"):
            msg = "Session Mobilax expirée — reconnectez-vous via Connecter-Chrome-B2B.bat"
            db.update_supplier_runtime(sid, "session_expired", message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "expired",
                "message": msg,
                "latency_ms": 0,
                "priced_count": 0,
            }
        cid = bearer.get("customer_id")
        cid_param = f"&id_customer={cid}" if cid else ""
        probe_url = f"https://apiv2.mobilax.fr/v1.0/catalogs/web/products?search=iphone&id_lang=1{cid_param}&no_log=true&limit=3"
        cookie_header = ""
        extra_headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://www.mobilax.fr",
            "Referer": "https://www.mobilax.fr/",
        }
    elif sid == "foneday" or supplier.get("platform") == "foneday":
        if requires_auth and not cookie_header:
            msg = "Non connecté"
            db.update_supplier_runtime(sid, "disconnected", message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "disconnected",
                "message": msg,
                "latency_ms": 0,
                "priced_count": 0,
            }
        t0 = time.perf_counter()
        try:
            _, f_items, f_auth, f_err = _sync_fetch_foneday("iphone 14", "ecran", cookie_header, timeout_sec)
        except urllib3.exceptions.TimeoutError:
            elapsed = int((time.perf_counter() - t0) * 1000)
            msg = f"Délai dépassé ({int(timeout_sec)} s) — site trop lent ou bloqué"
            db.update_supplier_runtime(sid, "session_error", elapsed, message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "expired",
                "message": msg,
                "latency_ms": elapsed,
                "priced_count": 0,
            }
        except Exception as exc:  # noqa: BLE001
            elapsed = int((time.perf_counter() - t0) * 1000)
            msg = f"Site injoignable ({type(exc).__name__})"
            db.update_supplier_runtime(sid, "session_error", elapsed, message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "expired",
                "message": msg,
                "latency_ms": elapsed,
                "priced_count": 0,
            }

        elapsed = int((time.perf_counter() - t0) * 1000)
        if f_err == "cloudflare":
            msg = "Bloqué Cloudflare / anti-robot (utilisez Chrome B2B ou import CSV)"
            db.update_supplier_runtime(sid, "blocked", elapsed, message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "expired",
                "message": msg,
                "latency_ms": elapsed,
                "priced_count": 0,
            }
        priced_items = [p for p in f_items if p.price_ht is not None]
        if f_auth or not priced_items:
            msg = f_err or "Session expirée (prix masqués sur Foneday — reconnectez-vous)"
            db.update_supplier_runtime(sid, "session_expired", elapsed, message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "expired",
                "message": msg,
                "latency_ms": elapsed,
                "priced_count": 0,
            }
        msg = f"Session vérifiée · {len(priced_items)} prix lus ({elapsed} ms)"
        db.update_supplier_runtime(sid, "session_active", elapsed, message=msg)
        return {
            "supplier_id": sid,
            "supplier_name": sname,
            "active": True,
            "session_state": "active",
            "message": msg,
            "latency_ms": elapsed,
            "priced_count": len(priced_items),
        }
    elif sid == "tout_pour_phone":
        if requires_auth and not cookie_header:
            msg = "Non connecté (compte Pro Tout-Pour-Phone requis)"
            db.update_supplier_runtime(sid, "disconnected", message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "disconnected",
                "message": msg,
                "latency_ms": 0,
                "priced_count": 0,
            }
        t0 = time.perf_counter()
        product_url = "https://www.tout-pour-phone.com/pieces-detachees-iphone-xs/11645-ecran-iphone-xs-3663484116451.html"
        public_ttc: float | None = 59.9
        base_origin = supplier["base_url"].rstrip("/")
        df_probe_url = re.sub(r"([?&]rpp=)\d+", r"\g<1>3", _build_verify_probe_url(supplier))
        try:
            df_st, _, df_body = _sync_http_get(
                df_probe_url,
                "",
                min(timeout_sec, 4.0),
                {
                    "Accept": "application/json, text/plain, */*",
                    "Origin": base_origin,
                    "Referer": f"{base_origin}/",
                },
            )
            if df_st < 400 and not detect_bot_challenge(df_body, df_st):
                df_items, _ = parse_doofinder_json(df_body, supplier["base_url"])
                for it in df_items:
                    if it.url:
                        product_url = it.url
                        public_ttc = it.price_ht
                        break
        except Exception:
            pass

        try:
            status_code, _, body = _sync_http_get(
                product_url,
                cookie_header,
                min(timeout_sec, 5.0),
                TPP_HTML_HEADERS,
            )
        except urllib3.exceptions.TimeoutError:
            elapsed = int((time.perf_counter() - t0) * 1000)
            msg = f"Délai dépassé ({int(timeout_sec)} s) — fiche produit lente ou bloquée"
            db.update_supplier_runtime(sid, "session_error", elapsed, message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "expired",
                "message": msg,
                "latency_ms": elapsed,
                "priced_count": 0,
            }
        except Exception as exc:  # noqa: BLE001
            elapsed = int((time.perf_counter() - t0) * 1000)
            msg = f"Site injoignable ({type(exc).__name__})"
            db.update_supplier_runtime(sid, "session_error", elapsed, message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "expired",
                "message": msg,
                "latency_ms": elapsed,
                "priced_count": 0,
            }

        elapsed = int((time.perf_counter() - t0) * 1000)
        if detect_bot_challenge(body, status_code):
            msg = "Bloqué Cloudflare sur les fiches Pro — reconnectez via Connecter-Chrome-B2B.bat"
            db.update_supplier_runtime(sid, "blocked", elapsed, message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "expired",
                "message": msg,
                "latency_ms": elapsed,
                "priced_count": 0,
            }
        if status_code >= 400:
            msg = f"Accès refusé / erreur fiche produit (HTTP {status_code})"
            db.update_supplier_runtime(sid, "session_expired", elapsed, message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "expired",
                "message": msg,
                "latency_ms": elapsed,
                "priced_count": 0,
            }

        tva_divisor = 1.0 + float(db.get_settings().get("tva_rate", "20")) / 100.0
        info = parse_tout_pour_phone_product_html(body, public_ttc=public_ttc, tva_divisor=tva_divisor)
        if info["is_pro"] and info["price_ht"] is not None:
            msg = f"Session Pro HT vérifiée · {info['price_ht']:.2f} € HT ({elapsed} ms)"
            db.update_supplier_runtime(sid, "session_active", elapsed, message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": True,
                "session_state": "active",
                "message": msg,
                "latency_ms": elapsed,
                "priced_count": 1,
            }
        msg = "Session Pro expirée (tarif public affiché au lieu du tarif Pro HT) — reconnectez-vous"
        db.update_supplier_runtime(sid, "session_expired", elapsed, message=msg)
        return {
            "supplier_id": sid,
            "supplier_name": sname,
            "active": False,
            "session_state": "expired",
            "message": msg,
            "latency_ms": elapsed,
            "priced_count": 0,
        }
    else:
        if requires_auth and not cookie_header:
            msg = "Non connecté"
            db.update_supplier_runtime(sid, "disconnected", message=msg)
            return {
                "supplier_id": sid,
                "supplier_name": sname,
                "active": False,
                "session_state": "disconnected",
                "message": msg,
                "latency_ms": 0,
                "priced_count": 0,
            }
        probe_url = _build_verify_probe_url(supplier)
        if supplier.get("platform") == "doofinder" or "doofinder.com" in probe_url:
            base_origin = supplier["base_url"].rstrip("/")
            cookie_header = ""
            extra_headers = {
                "Accept": "application/json, text/plain, */*",
                "Origin": base_origin,
                "Referer": f"{base_origin}/",
            }
        elif sid == "brico_phone" or supplier.get("platform") == "bricophone" or "bricophone.de" in probe_url:
            base_origin = supplier["base_url"].rstrip("/")
            cookie_header = ""
            extra_headers = {
                "Accept": "application/json, text/plain, */*",
                "Origin": base_origin,
                "Referer": f"{base_origin}/",
            }

    t0 = time.perf_counter()
    try:
        status_code, ct, body = _sync_http_get(probe_url, cookie_header, timeout_sec, extra_headers)
    except urllib3.exceptions.TimeoutError:
        elapsed = int((time.perf_counter() - t0) * 1000)
        msg = f"Délai dépassé ({int(timeout_sec)} s) — site trop lent ou bloqué"
        db.update_supplier_runtime(sid, "session_error", elapsed, message=msg)
        return {
            "supplier_id": sid,
            "supplier_name": sname,
            "active": False,
            "session_state": "expired",
            "message": msg,
            "latency_ms": elapsed,
            "priced_count": 0,
        }
    except Exception as exc:  # noqa: BLE001
        elapsed = int((time.perf_counter() - t0) * 1000)
        msg = f"Site injoignable ({type(exc).__name__})"
        db.update_supplier_runtime(sid, "session_error", elapsed, message=msg)
        return {
            "supplier_id": sid,
            "supplier_name": sname,
            "active": False,
            "session_state": "expired",
            "message": msg,
            "latency_ms": elapsed,
            "priced_count": 0,
        }

    # If Mobilax rejected the probe with HTTP 401, silently refresh the JWT once and retry
    if sid == "mobilax" and status_code == 401 and not mobilax_refreshed:
        mobilax_refreshed = True
        new_b = _sync_refresh_mobilax_token(
            timeout_sec=min(5.0, timeout_sec),
            failed_token=mobilax_token,
        )
        new_tok = str(new_b.get("token") or "")
        if new_tok and not new_b.get("expired") and new_tok != mobilax_token:
            extra_headers = {
                **(extra_headers or {}),
                "Authorization": f"Bearer {new_tok}",
            }
            try:
                status_code, ct, body = _sync_http_get(probe_url, cookie_header, timeout_sec, extra_headers)
            except Exception:
                pass

    elapsed = int((time.perf_counter() - t0) * 1000)

    if detect_bot_challenge(body, status_code):
        msg = "Bloqué Cloudflare / anti-robot (utilisez Chrome B2B ou import CSV)"
        db.update_supplier_runtime(sid, "blocked", elapsed, message=msg)
        return {
            "supplier_id": sid,
            "supplier_name": sname,
            "active": False,
            "session_state": "expired",
            "message": msg,
            "latency_ms": elapsed,
            "priced_count": 0,
        }

    if status_code in (401, 403):
        msg = f"Accès refusé (HTTP {status_code}) — reconnectez-vous"
        db.update_supplier_runtime(sid, "session_expired", elapsed, message=msg)
        return {
            "supplier_id": sid,
            "supplier_name": sname,
            "active": False,
            "session_state": "expired",
            "message": msg,
            "latency_ms": elapsed,
            "priced_count": 0,
        }

    if status_code >= 400:
        msg = f"Erreur serveur fournisseur (HTTP {status_code})"
        db.update_supplier_runtime(sid, "session_error", elapsed, message=msg)
        return {
            "supplier_id": sid,
            "supplier_name": sname,
            "active": False,
            "session_state": "expired",
            "message": msg,
            "latency_ms": elapsed,
            "priced_count": 0,
        }

    items, auth_needed = parse_supplier_response(
        supplier.get("platform", "generic"),
        body,
        supplier["base_url"],
        ct or "text/html",
    )
    priced_items = [p for p in items if p.price_ht is not None]

    if auth_needed or not priced_items:
        if auth_needed or detect_login_gate(body):
            msg = "Session expirée (prix masqués — connexion requise)"
        else:
            msg = "Session invalide (0 prix retourné sur le test live)"
        db.update_supplier_runtime(sid, "session_expired", elapsed, message=msg)
        return {
            "supplier_id": sid,
            "supplier_name": sname,
            "active": False,
            "session_state": "expired",
            "message": msg,
            "latency_ms": elapsed,
            "priced_count": 0,
        }

    is_public_only = (not requires_auth) and (not cookie_header)
    label = "Prix publics vérifiés" if is_public_only else "Session vérifiée"
    msg = f"{label} · {len(priced_items)} prix lus ({elapsed} ms)"
    db.update_supplier_runtime(sid, "session_active", elapsed, message=msg)
    return {
        "supplier_id": sid,
        "supplier_name": sname,
        "active": True,
        "session_state": "active",
        "message": msg,
        "latency_ms": elapsed,
        "priced_count": len(priced_items),
    }


async def verify_supplier_session(
    supplier: dict[str, Any],
    timeout_sec: float = 6.0,
) -> dict[str, Any]:
    """Async wrapper around strict live supplier session verification."""
    sid = supplier["id"]
    sname = supplier["name"]
    t0 = time.perf_counter()
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_sync_verify_supplier_session, supplier, timeout_sec),
            timeout=timeout_sec + 4.0,
        )
    except asyncio.TimeoutError:
        elapsed = int((time.perf_counter() - t0) * 1000)
        msg = f"Délai dépassé ({int(timeout_sec)} s) — site trop lent ou bloqué"
        db.update_supplier_runtime(sid, "session_error", elapsed, message=msg)
        return {
            "supplier_id": sid,
            "supplier_name": sname,
            "active": False,
            "session_state": "expired",
            "message": msg,
            "latency_ms": elapsed,
            "priced_count": 0,
        }


def _root_domain(url: str) -> str:
    host = (urllib.parse.urlparse(url).hostname or "").lower().strip(".")
    parts = host.split(".")
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host


def _filter_supplier_cookies(cookies: list[dict[str, Any]], base_url: str) -> list[dict[str, Any]]:
    root = _root_domain(base_url)
    if not root:
        return cookies
    kept = [
        c
        for c in cookies
        if (str(c.get("domain") or "").lower().lstrip(".").endswith(root))
    ]
    return kept or cookies


def _sync_launch_chrome_login(supplier: dict[str, Any]) -> dict[str, Any]:
    """Launch the shop PC's existing Chrome/Edge (or Playwright Chromium) so the user logs in once easily."""
    if os.name == "nt" and os.environ.get("STATION_M_SERVICE") == "1":
        raise RuntimeError(
            "En mode Service Windows, lancez « Connecter-Chrome-B2B.bat » dans le dossier Station M "
            "pour ouvrir Chrome sur votre bureau (ou collez vos cookies via l'onglet « Session Chrome existante »)."
        )

    from playwright.sync_api import sync_playwright

    login_url = supplier.get("login_url") or supplier["base_url"]
    base_url = supplier["base_url"]
    cookies: list[dict[str, Any]] = []
    captured_bearer: str = ""
    captured_refresh: str = ""
    captured_customer_id: int | None = None

    with sync_playwright() as p:
        browser = None
        launch_errors: list[str] = []
        # Prefer system Chrome -> Edge -> bundled Playwright Chromium so no extra browser install is needed
        for channel in ("chrome", "msedge", None):
            try:
                kwargs: dict[str, Any] = {"headless": False}
                if channel:
                    kwargs["channel"] = channel
                browser = p.chromium.launch(**kwargs)
                break
            except Exception as exc:  # noqa: BLE001
                launch_errors.append(f"{channel or 'chromium'}: {exc}")

        if browser is None:
            raise RuntimeError(
                "Impossible d'ouvrir Chrome/Edge/Chromium. "
                "Installez Google Chrome ou lancez `playwright install chromium`. "
                f"Détails: {'; '.join(launch_errors)}"
            )

        context = browser.new_context(locale="fr-FR")
        page = context.new_page()

        # Capture any outgoing Authorization: Bearer <jwt> header and id_customer query param (e.g. Mobilax apiv2.mobilax.fr)
        def _on_request(req: Any) -> None:
            nonlocal captured_bearer, captured_customer_id
            try:
                req_url = str(req.url or "")
                if "apiv2.mobilax.fr" in req_url.lower():
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(req_url).query)
                    for qk in ("id_customer", "customer_id"):
                        vals = qs.get(qk)
                        if vals:
                            cid = db._parse_positive_int_id(vals[0])
                            if cid is not None:
                                captured_customer_id = cid
                auth_hdr = req.headers.get("authorization") or req.headers.get("Authorization") or ""
                if auth_hdr.lower().startswith("bearer "):
                    jwt_val = db._find_jwt_in_text(auth_hdr)
                    if jwt_val:
                        captured_bearer = jwt_val
            except Exception:
                pass

        # Capture token + refreshToken + customer_id directly from auth/refresh JSON responses (e.g. Mobilax login/NextAuth)
        def _on_response(resp: Any) -> None:
            nonlocal captured_bearer, captured_refresh, captured_customer_id
            try:
                url_low = str(resp.url or "").lower()
                if not any(k in url_low for k in ("apiv2.mobilax.fr", "/api/auth/", "refresh-token", "/login")):
                    return
                if int(resp.status or 0) != 200:
                    return
                ct = str(resp.headers.get("content-type") or "").lower()
                if "json" not in ct:
                    return
                payload = resp.json()
                tok, rt = _extract_mobilax_tokens_from_payload(payload)
                cid = _extract_mobilax_customer_id(payload)
                if tok:
                    captured_bearer = tok
                if rt:
                    captured_refresh = rt
                if cid is not None:
                    captured_customer_id = cid
            except Exception:
                pass

        page.on("request", _on_request)
        page.on("response", _on_response)
        page.goto(login_url, timeout=30000)

        def _capture() -> None:
            nonlocal cookies, captured_bearer, captured_refresh
            try:
                c = context.cookies()
                filtered = _filter_supplier_cookies(c, base_url)
                if filtered:
                    cookies = filtered
                    if not captured_refresh:
                        for ck in filtered:
                            cname = str(ck.get("name") or "").lower()
                            cval = str(ck.get("value") or "").strip()
                            if "refresh" in cname and len(cval) >= 12:
                                captured_refresh = cval
                                break
            except Exception:
                pass
            try:
                tok_data = page.evaluate(
                    """() => {
                        const ls = window.localStorage || {};
                        const ss = window.sessionStorage || {};
                        let extraRefresh = '';
                        for (const store of [ls, ss]) {
                            for (const k of Object.keys(store)) {
                                if (k.toLowerCase().includes('refresh') && store[k]) {
                                    extraRefresh = String(store[k]);
                                    break;
                                }
                            }
                            if (extraRefresh) break;
                        }
                        return {
                            mobi_token: ls.getItem ? (ls.getItem('web_mobi_token') || '') : '',
                            mobi_refresh: (ls.getItem ? (ls.getItem('web_mobi_refresh_token') || '') : '') || extraRefresh,
                            all_vals: [...Object.values(ls), ...Object.values(ss)].join(' ')
                        };
                    }"""
                )
                if isinstance(tok_data, dict):
                    mt = str(tok_data.get("mobi_token") or "").strip()
                    mr = str(tok_data.get("mobi_refresh") or "").strip()
                    if mt:
                        jwt_val = db._find_jwt_in_text(mt)
                        if jwt_val:
                            captured_bearer = jwt_val
                    if mr:
                        captured_refresh = mr
                    if not captured_bearer:
                        jwt_val = db._find_jwt_in_text(str(tok_data.get("all_vals") or ""))
                        if jwt_val:
                            captured_bearer = jwt_val
            except Exception:
                pass

        page.on("load", lambda _p: _capture())

        # Continuously capture cookies, Bearer JWTs & refresh tokens before window close
        deadline = time.monotonic() + 300.0
        try:
            while time.monotonic() < deadline:
                if page.is_closed() or not browser.is_connected():
                    break
                _capture()
                try:
                    page.wait_for_timeout(1200)
                except Exception:
                    break
        finally:
            _capture()
            try:
                browser.close()
            except Exception:
                pass

    if cookies or captured_bearer or captured_refresh:
        db.save_session_cookies(
            supplier["id"],
            cookies=cookies or None,
            bearer_token=captured_bearer or None,
            refresh_token=captured_refresh or None,
            customer_id=captured_customer_id,
        )
        extras = []
        if captured_bearer:
            extras.append("token JWT")
        if captured_refresh:
            extras.append("auto-refresh")
        if captured_customer_id is not None:
            extras.append(f"id_customer #{captured_customer_id}")
        extra_txt = (" + " + " + ".join(extras)) if extras else ""
        # Zéro mensonge : on ne passe au vert qu'après une recherche live qui renvoie de vrais prix.
        chk = _sync_verify_supplier_session(supplier, 8.0)
        if chk.get("active"):
            return {
                "ok": True,
                "cookies_saved": len(cookies),
                "session_state": "active",
                "message": (
                    f"Session {supplier['name']} vérifiée en live ({len(cookies)} cookies{extra_txt}) — "
                    f"{chk.get('message', 'prix reçus')}"
                ),
            }
        return {
            "ok": False,
            "cookies_saved": len(cookies),
            "session_state": chk.get("session_state", "expired"),
            "message": (
                f"Cookies {supplier['name']} enregistrés ({len(cookies)}{extra_txt}) mais la vérification live a échoué : "
                f"{chk.get('message', 'aucun prix renvoyé')}. Reconnectez-vous puis fermez la fenêtre une fois sur votre compte."
            ),
        }

    return {
        "ok": False,
        "cookies_saved": 0,
        "session_state": "disconnected",
        "message": "Aucun cookie récupéré — vérifiez que vous étiez bien connecté avant de fermer la fenêtre.",
    }


async def launch_chrome_login(supplier: dict[str, Any]) -> dict[str, Any]:
    if os.name != "nt" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return {
            "ok": False,
            "needs_cookie_paste": True,
            "message": (
                "Aucun écran graphique local détecté sur cette machine. "
                "Sur votre PC/Mac de boutique, ce bouton ouvre directement votre Chrome pour vous connecter ; "
                "sinon utilisez la connexion rapide ou collez vos cookies Chrome."
            ),
        }
    return await asyncio.to_thread(_sync_launch_chrome_login, supplier)
