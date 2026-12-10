"""B2B supplier authentication helpers: supplier-owned browser sign-in and price verification."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from collections import defaultdict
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
    detect_login_page,
    parse_doofinder_json,
    parse_tout_pour_phone_product_html,
)
from backend.suppliers.traffic import SupplierPaused, retry_time, supplier_scope


# Mobilax rotates its single-use refreshToken on every refresh call.
# Serialize all refreshes across concurrent search / multi-part / session-check threads
# so two workers never send the same refreshToken twice and invalidate it.
_MOBILAX_REFRESH_LOCK = threading.Lock()
_last_failed_renewal = None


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
    global _last_failed_renewal
    epoch = db.supplier_traffic_state("mobilax")[1]
    with supplier_scope("mobilax", "https://www.mobilax.fr", timeout_sec + 3, epoch), _MOBILAX_REFRESH_LOCK:
        bearer = db.get_session_bearer_info("mobilax")
        current_tok = str(bearer.get("token") or "").strip()
        # Double-check: a sibling thread may have already refreshed & saved a fresh token while we waited
        if current_tok and not bearer.get("expired") and (not failed_token or current_tok != failed_token):
            return bearer

        refresh_tok = str(bearer.get("refresh_token") or "").strip()
        cookie_header = db.get_session_cookie_header("mobilax")

        key = (db.session_file_for("mobilax"), epoch)
        if _last_failed_renewal and _last_failed_renewal[0] == key and time.monotonic() < _last_failed_renewal[1]:
            return {**bearer, "renewal_rejected": _last_failed_renewal[2]}
        rejected = False

        def _exchange_refresh(rt: str) -> dict[str, Any] | None:
            nonlocal rejected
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
                if resp.status == 401:
                    rejected = True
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
                            merge_existing=True, expected_epoch=epoch,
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
                if resp.status == 401:
                    rejected = True
                if resp.status == 200:
                    sess = json.loads(resp.data.decode("utf-8", errors="replace"))
                    if sess in ({}, None):
                        rejected = True
                    new_tok, new_rt = _extract_mobilax_tokens_from_payload(sess)
                    cid = _extract_mobilax_customer_id(sess)
                    if new_tok or new_rt or cid is not None:
                        db.save_session_cookies(
                            "mobilax",
                            bearer_token=new_tok or None,
                            refresh_token=new_rt or None,
                            customer_id=cid,
                            merge_existing=True, expected_epoch=epoch,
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

        _last_failed_renewal = (key, time.monotonic() + 60, rejected)
        return {**db.get_session_bearer_info("mobilax"), "renewal_rejected": rejected}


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
    """Choose the supplier-specific endpoint used to verify price access."""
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


_CHECK_STATES = {"session_active": "active", "session_expired": "expired", "disconnected": "disconnected",
                 "blocked": "paused", "session_error": "unverified"}


def _http_status(code: int) -> str:
    if code in (403, 429):
        return "blocked"
    return "session_expired" if code == 401 else "session_error"


def _check_result(supplier, status, message, started, count=0):
    if status == "session_expired" and not supplier.get("requires_auth", True):
        status = "session_error"
    return {"supplier_id": supplier["id"], "supplier_name": supplier["name"], "status": status,
            "session_state": _CHECK_STATES[status], "active": status == "session_active",
            "message": message, "priced_count": count, "latency_ms": int((time.monotonic() - started) * 1000)}


def _probe_supplier(
    supplier: dict[str, Any],
    timeout_sec: float = 6.0,
) -> dict[str, Any]:
    """Read one supplier’s price evidence. The caller decides whether to persist it."""
    from backend.suppliers.parsers import parse_supplier_response

    sid = supplier["id"]
    started = time.monotonic()

    def result(status, message, count=0):
        return _check_result(supplier, status, message, started, count)

    requires_auth = bool(supplier.get("requires_auth", True))
    cookie_header = db.get_session_cookie_header(sid)
    extra_headers: dict[str, str] | None = None
    mobilax_token = ""
    mobilax_refreshed = False

    if requires_auth and not cookie_header and sid != "mobilax" and db.has_saved_session(sid):
        return result("session_expired", "Les cookies de cette session ont expiré.")
    if sid == "mobilax":
        bearer = db.get_session_bearer_info(sid)
        if not bearer:
            msg = "Non connecté (utilisez Connecter-Chrome-B2B.bat)"
            return result("disconnected", msg)
        if (not bearer.get("token") or bearer.get("expired")) and bearer.get("has_refresh"):
            bearer = _sync_refresh_mobilax_token(timeout_sec=min(5.0, timeout_sec))
            mobilax_refreshed = True

        token = str(bearer.get("token") or "")
        mobilax_token = token
        if not token or bearer.get("expired"):
            if bearer.get("has_refresh") and not bearer.get("renewal_rejected"):
                return result("session_error", "Renouvellement Mobilax indisponible. Session conservée.")
            msg = "Session Mobilax expirée. Connectez votre compte."
            return result("session_expired", msg)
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
            return result("disconnected", msg)
        t0 = time.perf_counter()
        try:
            f_status, f_items, f_auth, f_err = _sync_fetch_foneday("iphone 14", "ecran", cookie_header, timeout_sec)
        except urllib3.exceptions.TimeoutError:
            msg = f"Délai dépassé ({int(timeout_sec)} s) — site trop lent ou bloqué"
            return result("session_error", msg)
        except Exception as exc:  # noqa: BLE001
            msg = f"Site injoignable ({type(exc).__name__})"
            return result("session_error", msg)

        elapsed = int((time.perf_counter() - t0) * 1000)
        if f_status in (403, 429) or f_err == "cloudflare":
            msg = "Accès temporairement suspendu par le fournisseur."
            return result("blocked", msg)
        priced_items = [p for p in f_items if p.price_ht is not None]
        if not f_auth and not priced_items:
            return result("session_error", f_err or "Aucun prix disponible pour vérifier la session.")
        if f_auth:
            msg = f_err or "Session expirée (prix masqués sur Foneday — reconnectez-vous)"
            return result("session_expired", msg)
        msg = f"Session vérifiée · {len(priced_items)} prix lus ({elapsed} ms)"
        return result("session_active", msg, len(priced_items))
    elif sid == "tout_pour_phone":
        if requires_auth and not cookie_header:
            msg = "Non connecté (compte Pro Tout-Pour-Phone requis)"
            return result("disconnected", msg)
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
            if df_st in (403, 429) or detect_bot_challenge(df_body, df_st):
                return result("blocked", "Requêtes en pause à la demande du fournisseur.")
            if df_st < 400:
                df_items, _ = parse_doofinder_json(df_body, supplier["base_url"])
                for it in df_items:
                    if it.url:
                        product_url = it.url
                        public_ttc = it.price_ht
                        break
        except SupplierPaused:
            raise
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
            msg = f"Délai dépassé ({int(timeout_sec)} s) — fiche produit lente ou bloquée"
            return result("session_error", msg)
        except Exception as exc:  # noqa: BLE001
            msg = f"Site injoignable ({type(exc).__name__})"
            return result("session_error", msg)

        elapsed = int((time.perf_counter() - t0) * 1000)
        if detect_bot_challenge(body, status_code):
            msg = "Le fournisseur a suspendu les requêtes sur ses fiches Pro."
            return result("blocked", msg)
        if status_code >= 400:
            return result(_http_status(status_code), f"Vérification suspendue (HTTP {status_code}).")
        if detect_login_page(body):
            return result("session_expired", "Connexion au compte professionnel requise.")

        tva_divisor = 1.0 + float(db.get_settings().get("tva_rate", "20")) / 100.0
        info = parse_tout_pour_phone_product_html(body, public_ttc=public_ttc, tva_divisor=tva_divisor)
        if info["is_pro"] and info["price_ht"] is not None:
            msg = f"Session Pro HT vérifiée · {info['price_ht']:.2f} € HT ({elapsed} ms)"
            return result("session_active", msg, 1)
        if info["price_ht"] is None and not detect_login_gate(body):
            return result("session_error", "Aucun tarif lisible sur la fiche de vérification.")
        msg = "Tarif invité affiché. Connectez votre compte professionnel."
        return result("session_expired", msg)
    else:
        if requires_auth and not cookie_header:
            msg = "Non connecté"
            return result("disconnected", msg)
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
        msg = f"Délai dépassé ({int(timeout_sec)} s) — site trop lent ou bloqué"
        return result("session_error", msg)
    except Exception as exc:  # noqa: BLE001
        msg = f"Site injoignable ({type(exc).__name__})"
        return result("session_error", msg)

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
                return result("session_error", "Vérification du renouvellement indisponible.")
        elif new_b.get("has_refresh") and not new_b.get("renewal_rejected"):
            return result("session_error", "Renouvellement Mobilax indisponible.")

    elapsed = int((time.perf_counter() - t0) * 1000)

    if detect_bot_challenge(body, status_code):
        msg = "Accès temporairement suspendu par le fournisseur."
        return result("blocked", msg)

    if status_code in (401, 403, 429):
        msg = f"Vérification refusée par le fournisseur (HTTP {status_code})."
        return result(_http_status(status_code), msg)

    if status_code >= 400:
        msg = f"Erreur serveur fournisseur (HTTP {status_code})"
        return result("session_error", msg)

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
            return result("session_error", "Aucun prix disponible sur la page de vérification.")
        return result("session_expired", msg)

    is_public_only = not requires_auth
    label = "Prix publics vérifiés" if is_public_only else "Session vérifiée"
    msg = f"{label} · {len(priced_items)} prix lus ({elapsed} ms)"
    return result("session_active", msg, len(priced_items))


def _sync_verify_supplier_session(supplier, timeout_sec=6.0, *, persist=True):
    sid = supplier["id"]
    started = time.monotonic()
    with supplier_scope(
        sid, supplier["base_url"], timeout_sec + 3, supplier.get("session_epoch", 0),
        login_url=supplier.get("login_url", "") if supplier.get("requires_auth") else "",
    ):
        if db.supplier_pause_until(sid) > time.time():
            return _check_result(supplier, "blocked", "Requêtes en pause à la demande du fournisseur.", started)
        try:
            check = _probe_supplier(supplier, timeout_sec)
        except Exception:
            check = _check_result(supplier, "session_error", "Vérification temporairement indisponible.", started)
        if db.supplier_pause_until(sid) > time.time() or check["status"] == "blocked":
            if db.supplier_pause_until(sid) <= time.time():
                db.pause_supplier(sid, retry_time(None, time.time()))
            check = _check_result(supplier, "blocked", "Requêtes en pause à la demande du fournisseur.", started)
        if persist:
            db.update_supplier_runtime(sid, check["status"], check["latency_ms"], check["message"],
                                       session_epoch=supplier.get("session_epoch"))
        return check


# Manual checks from several tabs share the same probe. Cancelling one HTTP client
# leaves the shared worker running so another tab cannot start a second probe.
_checks = {}


async def verify_supplier_session(supplier, timeout_sec=6.0):
    sid = supplier["id"]
    key = (asyncio.get_running_loop(), sid, supplier.get("session_epoch", 0))
    if supplier.get("session_state") == "paused":
        return _check_result(supplier, "blocked", "Requêtes en pause à la demande du fournisseur.", time.monotonic())
    task = _checks.get(key)
    if task is None:
        if (time.time() - (supplier.get("last_checked_at") or 0) < 60
                and _CHECK_STATES.get(supplier.get("last_status")) == supplier.get("session_state")
                and supplier.get("last_status") in _CHECK_STATES):
            status = supplier["last_status"]
            result = _check_result(supplier, status, supplier["last_message"], time.monotonic())
            result.update(cached=True, priced_count=None)
            return result
        task = asyncio.create_task(asyncio.to_thread(_sync_verify_supplier_session, supplier, timeout_sec))
        _checks[key] = task
        task.add_done_callback(lambda _: _checks.pop(key, None))
    return await asyncio.shield(task)


_onboarding_locks = defaultdict(threading.Lock)
_recent_imports = {}


def onboard_session(supplier, *, verified_only=False, **fields):
    sid = supplier["id"]
    if db.supplier_pause_until(sid) > time.time():
        return {"ok": False, "active": False, "saved": False, "session_state": "paused",
                "message": "Connexion en pause à la demande du fournisseur."}
    lock = _onboarding_locks[sid]
    if not lock.acquire(blocking=False):
        return {"ok": False, "active": False, "saved": False,
                "message": "Une vérification de connexion est déjà en cours."}
    try:
        previous = db.has_saved_session(sid)
        if fields.get("cookies") is not None:
            fields["cookies"] = _filter_supplier_cookies(fields["cookies"], supplier["base_url"], allow_unscoped=True)
        if fields.get("cookie_header") is not None:
            header = fields["cookie_header"]
            if not header.isascii() or re.search(r"[\x00-\x1f\x7f]", header) or not (
                (sid == "mobilax" and db._find_jwt_in_text(header))
                or all(re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+=[^;]*", part.strip())
                       for part in header.split(";") if part.strip()) and "=" in header
            ):
                raise ValueError("En-tête Cookie invalide.")
        with db.candidate_session(sid) as candidate:
            db.save_session_cookies(sid, **fields)
            if not db.has_saved_session(sid):
                raise ValueError("Aucune donnée de session valide pour ce fournisseur.")
            signature = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).digest()
            key = (db.DB_PATH, sid, verified_only)
            recent = _recent_imports.get(key)
            if (recent and recent[:2] == (supplier["session_epoch"], signature) and time.monotonic() < recent[2]
                    and (not recent[3]["saved"] or recent[3]["session_state"] == supplier.get("session_state"))):
                return {**recent[3], "cached": True}
            check = _sync_verify_supplier_session(supplier, 6, persist=False)
            saved = False
            if check["active"] or (not verified_only and not previous and check["session_state"] in ("paused", "unverified")):
                saved = db.install_session(sid, candidate, supplier["session_epoch"], check["status"], check["message"])
                if not saved:
                    return {"ok": False, "active": False, "saved": False, "message": "Connexion annulée ou remplacée."}
            if not saved and previous:
                check["message"] += " La session déjà enregistrée est conservée."
            if saved and not check["active"]:
                check["message"] += " Session enregistrée pour une vérification ultérieure."
        response = {**check, "ok": saved and check["active"], "active": saved and check["active"],
                    "saved": saved, "has_session": db.has_saved_session(sid)}
        _recent_imports[key] = (supplier["session_epoch"] + int(saved), signature, time.monotonic() + 60, response)
        return response
    finally:
        lock.release()


def _filter_supplier_cookies(cookies, base_url, *, allow_unscoped=False):
    host = (urllib.parse.urlsplit(base_url).hostname or "").lower()
    kept = []
    for cookie in cookies:
        if not isinstance(cookie, dict):
            continue
        domain = str(cookie.get("domain") or "").lower().lstrip(".")
        if domain not in (host, host.removeprefix("www.")) and (domain or not allow_unscoped):
            continue
        name, value = cookie.get("name"), cookie.get("value")
        if (isinstance(name, str) and re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name)
                and isinstance(cookie.get("path", "/"), str) and isinstance(value, str) and (not value or value.isascii())
                and not re.search(r"[;\x00-\x1f\x7f]", value)):
            kept.append(cookie)
    return kept


class ManualLoginRequired(Exception):
    """The supplier needs the operator to finish signing in."""


def _official_origin(url, official_url):
    dest, official = urllib.parse.urlsplit(url), urllib.parse.urlsplit(official_url)
    host = official.netloc.lower().removeprefix("www.")
    return dest.scheme == "https" and dest.netloc.lower() in (host, "www." + host)


def _submit_saved_login(page, supplier, account):
    from playwright.sync_api import TimeoutError as BrowserTimeout

    base_url = supplier["base_url"]  # pinned to the built-in supplier before navigation
    if not _official_origin(page.url, base_url):
        raise ManualLoginRequired
    refuse = page.get_by_role("button", name=re.compile(r"^(tout refuser|continuer sans accepter)$", re.I)).first
    if refuse.is_visible():
        refuse.click(timeout=3000)
    password = page.locator('input[type="password"]:visible:not([autocomplete="new-password"])')
    form = page.locator("form:visible").filter(has=password).first
    try:
        form.wait_for(timeout=10000)
    except BrowserTimeout:
        raise ManualLoginRequired from None
    username = form.locator(
        'input:is([type="email"], [autocomplete="username"], [name*="email" i], '
        '[type="text"], [type="tel"], :not([type])):visible'
    ).first
    secret = form.locator('input[type="password"]:visible').first
    if not username.count() or not _official_origin(page.url, base_url):
        raise ManualLoginRequired
    # Check the resolved action (including <base> and submit button overrides).
    actions = form.evaluate("f => [f.action, ...Array.from(f.querySelectorAll('[formaction]'), b => b.formAction)]")
    if not all(_official_origin(url, base_url) for url in actions):
        raise ManualLoginRequired
    if page.locator('input[autocomplete="one-time-code"]:visible').count():
        raise ManualLoginRequired
    current = db.get_supplier(supplier["id"])
    if (not current or not current["enabled"] or not current["requires_auth"] or current["auto_login_paused"]
            or current["pause_until"] > time.time() or current["session_epoch"] != supplier["session_epoch"]):
        raise SupplierPaused
    username.fill(account[0], timeout=4000)
    secret.fill(account[1], timeout=4000)
    submit = form.locator('button[type="submit"]:visible, input[type="submit"]:visible').first
    if submit.count():
        submit.click(timeout=8000)
    else:
        secret.press("Enter", timeout=8000)
    try:
        secret.wait_for(state="hidden", timeout=12000)
    except BrowserTimeout:
        raise ManualLoginRequired from None
    if page.locator('input[autocomplete="one-time-code"]:visible').count():
        raise ManualLoginRequired


def _sync_launch_chrome_login(supplier: dict[str, Any], account: tuple[str, str] | None = None) -> dict[str, Any]:
    """Capture a verified session from an interactive or unattended supplier sign-in."""
    if db.supplier_pause_until(supplier["id"]) > time.time():
        return {"ok": False, "session_state": "paused", "message": "Connexion en pause à la demande du fournisseur."}
    if account is None and os.name == "nt" and os.environ.get("STATION_M_SERVICE") == "1":
        return {"ok": False, "message": "Sur le poste de la boutique, lancez Connecter-Chrome-B2B.bat "
                                        "ou utilisez « Session Chrome existante »."}

    from playwright.sync_api import sync_playwright

    login_url = supplier.get("login_url") or supplier["base_url"]
    base_url = supplier["base_url"]
    if account is not None:
        official = next((s for s in db.DEFAULT_SUPPLIERS if s["id"] == supplier["id"]), None)
        if not official or login_url != official["login_url"] or base_url.rstrip("/") != official["base_url"]:
            raise ManualLoginRequired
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
                kwargs: dict[str, Any] = {"headless": account is not None}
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

        # Only Mobilax uses API credentials in its existing connector.
        def _on_request(req: Any) -> None:
            nonlocal captured_bearer, captured_customer_id
            try:
                req_url = str(req.url or "")
                if urllib.parse.urlsplit(req_url).hostname != "apiv2.mobilax.fr":
                    return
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
                if urllib.parse.urlsplit(url_low).hostname not in ("www.mobilax.fr", "apiv2.mobilax.fr"):
                    return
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

        def check_navigation(response):
            if (response.request.is_navigation_request() and response.frame == page.main_frame
                    and _official_origin(response.url, base_url)):
                retry = response.headers.get("retry-after")
                if response.status in (403, 429) or (response.status == 503 and retry):
                    db.pause_supplier(supplier["id"], retry_time(retry, time.time()))

        if supplier["id"] == "mobilax":
            page.on("request", _on_request)
            page.on("response", _on_response)
        page.on("response", check_navigation)
        navigation = page.goto(login_url, wait_until="domcontentloaded" if account is not None else "commit", timeout=30000)
        if account is not None and navigation and navigation.status >= 500:
            raise RuntimeError("Le site fournisseur est temporairement indisponible.")
        if account is not None and detect_bot_challenge(page.content(), navigation.status if navigation else 200):
            db.pause_supplier(supplier["id"], retry_time(None, time.time()))
            raise SupplierPaused

        def _capture() -> None:
            nonlocal cookies
            try:
                c = context.cookies()
                filtered = _filter_supplier_cookies(c, base_url)
                if filtered:
                    cookies = filtered
            except Exception:
                pass

        page.on("load", lambda _p: _capture())

        # Read the local browser context while the user completes sign-in.
        deadline = time.monotonic() + 600.0
        try:
            if account is not None:
                _submit_saved_login(page, supplier, account)
                # Let post-login cookie and Mobilax API responses reach the context.
                page.wait_for_load_state("domcontentloaded", timeout=10000)
                if supplier["id"] == "mobilax" and not captured_bearer:
                    try:
                        page.wait_for_event("response", predicate=lambda _: bool(captured_bearer), timeout=5000)
                    except Exception:
                        pass
            while account is None and time.monotonic() < deadline:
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

    if time.monotonic() >= deadline:
        return {"ok": False, "saved": False, "message": "Délai de connexion écoulé. Vous pouvez rouvrir Chrome."}
    if cookies or captured_bearer or captured_refresh:
        result = onboard_session(supplier, verified_only=account is not None, cookies=cookies or None,
                                 bearer_token=captured_bearer or None, refresh_token=captured_refresh or None,
                                 customer_id=captured_customer_id)
        return {**result, "cookies_saved": len(cookies) if result.get("saved") else 0}

    return {
        "ok": False,
        "cookies_saved": 0,
        "session_state": "disconnected",
        "message": "Aucun cookie récupéré — vérifiez que vous étiez bien connecté avant de fermer la fenêtre.",
    }


_browser_logins = {}


async def launch_chrome_login(supplier: dict[str, Any], *, account: tuple[str, str] | None = None) -> dict[str, Any]:
    if db.supplier_pause_until(supplier["id"]) > time.time():
        return {"ok": False, "session_state": "paused", "message": "Connexion en pause à la demande du fournisseur."}
    if account is None and sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return {
            "ok": False,
            "needs_cookie_paste": True,
            "message": (
                "Aucun écran graphique local détecté sur cette machine. "
                "Sur votre PC/Mac de boutique, ce bouton ouvre directement votre Chrome pour vous connecter ; "
                "utilisez l’onglet « Session Chrome existante » pour importer votre session."
            ),
        }
    sid = supplier["id"]
    if sid in _browser_logins:
        return {"ok": False, "message": "Une fenêtre de connexion est déjà ouverte pour ce fournisseur."}
    args = (supplier,) if account is None else (supplier, account)
    task = asyncio.create_task(asyncio.to_thread(_sync_launch_chrome_login, *args))
    _browser_logins[sid] = task
    task.add_done_callback(lambda _: _browser_logins.pop(sid, None))
    return await asyncio.shield(task)
