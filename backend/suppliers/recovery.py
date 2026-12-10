"""Maintain verified B2B sessions independently of the counter's search deadlines."""

import asyncio
import logging
import time

from backend import db
from backend.suppliers import auth, credentials


log = logging.getLogger("station_m.sessions")


def _eligible(shop):
    return (shop and shop["enabled"] and shop["requires_auth"] and not shop["auto_login_paused"]
            and shop["session_state"] != "paused")


async def _recover(shop, account):
    """Return seconds until another attempt, or infinity if human sign-in is needed."""
    sid = shop["id"]
    if shop["session_state"] not in ("expired", "disconnected"):
        check = await asyncio.to_thread(auth._sync_verify_supplier_session, shop)
        if check["active"]:
            return 0
        if check["session_state"] not in ("expired", "disconnected"):
            return 120

    current = await asyncio.to_thread(db.get_supplier, sid)
    if (not _eligible(current) or current["session_epoch"] != shop["session_epoch"]
            or sid in auth._browser_logins or current["session_state"] == "active"):
        return 0
    manual = False
    try:
        result = await auth.launch_chrome_login(current, account=account)
        if result.get("active"):
            return 0
        manual = result.get("session_state") == "expired"
    except auth.ManualLoginRequired:
        manual = True
    except Exception:
        # Browser diagnostics can contain the form values. Never log the exception.
        pass
    if db.supplier_pause_until(sid) > time.time():
        return 0
    message = ("Connexion automatique à vérifier. Contrôlez le classeur ou terminez la connexion dans Chrome."
               if manual else "Reconnexion automatique indisponible. Nouvelle tentative dans cinq minutes.")
    db.update_supplier_runtime(sid, "session_expired" if current["has_session"] else "disconnected",
                               message=message, session_epoch=current["session_epoch"])
    return float("inf") if manual else 300


async def maintain_sessions(stop):
    retries = {}
    slots = asyncio.Semaphore(2)

    async def visit(shop, account, version):
        async with slots:
            if stop.is_set():
                return
            sid = shop["id"]
            key = (version, shop["session_epoch"])
            prior = retries.get(sid)
            if prior and prior[0] == key and prior[1] > time.monotonic():
                return
            if (shop["session_state"] == "active"
                    and time.time() - (shop["last_checked_at"] or 0) < 900):
                return
            try:
                delay = await _recover(shop, account)
                retries[sid] = (key, time.monotonic() + delay)
            except Exception as exc:
                log.warning("Vérification de %s indisponible (%s).", sid, type(exc).__name__)

    while not stop.is_set():
        try:
            path = credentials.workbook_path()
            if path.is_file() and db.get_settings().get("demo_mode") not in ("on", "demo"):
                version = path.stat().st_mtime_ns
                accounts = await asyncio.to_thread(credentials.read_accounts, path)
                await asyncio.gather(*(visit(s, accounts[s["id"]], version) for s in db.list_suppliers()
                                       if _eligible(s) and s["id"] in accounts))
        except Exception as exc:
            log.warning("Reconnexion B2B indisponible (%s).", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=30)
        except asyncio.TimeoutError:
            pass
