"""FastAPI server for STATION M — Devis Rapide."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import db

logger = logging.getLogger("station_m.api")
from backend.classifier import PART_LABELS_FR, QUALITY_META, parse_query
from backend.ipad import IPADS, IPAD_DISPLAY_PARTS
from backend.pricing import aggregate_tiers, calculate_customer_price
from backend.search_engine import record_session_issue, resolve_demo_mode, stream_search_events
from backend.suppliers.auth import (
    launch_chrome_login,
    onboard_session,
    verify_supplier_session,
)
from backend.suppliers.connector import fetch_supplier_offers
from backend.suppliers.parsers import parse_euro_price
from backend.suppliers.recovery import maintain_sessions

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    from backend.usb_detect import usb_manager

    db.init_db()
    usb_manager.start()
    stop_recovery = asyncio.Event()
    recovery = asyncio.create_task(maintain_sessions(stop_recovery))
    try:
        yield
    finally:
        stop_recovery.set()
        await usb_manager.stop()
        await recovery


app = FastAPI(
    title="STATION M — Devis Rapide",
    version="1.0.0",
    lifespan=lifespan,
)


# ─── Pydantic Models ──────────────────────────────────────────────────────────

class SupplierPayload(BaseModel):
    id: str | None = None
    name: str
    base_url: str
    search_url: str
    login_url: str = ""
    platform: str = "generic"
    enabled: bool = True
    requires_auth: bool = True
    price_tax_type: str = "HT"
    priority: int = 10
    notes: str = ""


class SupplierPatch(BaseModel):
    name: str | None = None
    base_url: str | None = None
    search_url: str | None = None
    login_url: str | None = None
    platform: str | None = None
    enabled: bool | None = None
    requires_auth: bool | None = None
    price_tax_type: str | None = None
    priority: int | None = None
    notes: str | None = None


class SessionPayload(BaseModel):
    cookie_header: str | None = None
    cookies_json: str | None = None


class CsvCatalogPayload(BaseModel):
    csv_text: str


class PricingRulePayload(BaseModel):
    id: int | None = None
    part_category: str = "ecran"
    quality_tier: str = "all"
    label: str
    min_ht: float = 0.0
    max_ht: float = 9999.0
    apply_tva: bool = True
    multiplier: float = 1.0
    fixed_labor: float = 30.0
    min_margin_eur: float = 20.0
    rounding_mode: str = "nearest_5"
    sort_order: int = 100


class SimulatePricePayload(BaseModel):
    supplier_ht: float = Field(gt=0)
    part_category: str = "ecran"
    quality_tier: str = "premier_prix"


class SettingsPatch(BaseModel):
    shop_name: str | None = None
    tva_rate: str | None = None
    cache_ttl_hours: str | None = None
    supplier_timeout_sec: str | None = None
    default_rounding_mode: str | None = None
    demo_mode: str | None = None
    shipping_fee_ht: str | None = None
    warranty_reserve_pct: str | None = None
    bundle_discount_eur: str | None = None
    usb_auto_search: str | None = None


# ─── Search & Streaming Endpoints ─────────────────────────────────────────────

@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "shop": db.get_settings().get("shop_name", "STATION M")}


@app.get("/api/meta")
async def get_meta() -> dict[str, Any]:
    return {
        "part_labels": PART_LABELS_FR,
        "quality_meta": QUALITY_META,
        "ipad_models": [{"brand": "Apple", "model": item.name,
                         "aliases": [*item.codes.split(), item.search_name, str(item.year), item.chip]}
                        for item in IPADS],
        "settings": db.get_settings(),
        "cache": db.get_cache_stats(),
    }


@app.get("/api/search/stream")
async def api_search_stream(
    q: str = Query(..., min_length=2),
    refresh: bool = Query(False),
    mode: str = Query("auto"),
) -> StreamingResponse:
    """Server-Sent Events endpoint streaming cache hit + live supplier updates as they arrive."""
    return StreamingResponse(
        stream_search_events(q, force_refresh=refresh, mode=mode),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/search")
async def api_search_snapshot(
    q: str = Query(..., min_length=2),
    mode: str = Query("auto"),
) -> dict[str, Any]:
    """Non-streaming JSON endpoint (useful for tests or quick API integrations)."""
    parsed = parse_query(q)
    settings = db.get_settings()
    tva_rate = float(settings.get("tva_rate", "20"))
    timeout_sec = float(settings.get("supplier_timeout_sec", "6"))
    rules = db.list_pricing_rules()
    active_suppliers = [s for s in db.list_suppliers() if s["enabled"] and not parsed.query_issue]
    use_demo = resolve_demo_mode(mode, active_suppliers, settings.get("demo_mode", "auto"))

    results = await asyncio.gather(
        *[
            fetch_supplier_offers(sup, parsed, timeout_sec=timeout_sec, demo_mode=use_demo)
            for sup in active_suppliers
        ]
    )
    all_offers: list[dict[str, Any]] = []
    statuses = []
    for supplier, r in zip(active_suppliers, results):
        if not use_demo:
            record_session_issue(supplier, r)
        statuses.append(
            {
                "supplier_id": r.supplier_id,
                "supplier_name": r.supplier_name,
                "status": r.status,
                "message": r.message,
                "latency_ms": r.latency_ms,
                "offers_count": len(r.offers),
            }
        )
        all_offers.extend(r.offers)

    tiers = aggregate_tiers(all_offers, parsed.part_category, rules, tva_rate=tva_rate)
    return {
        "query": parsed.raw_query,
        "part_category": parsed.part_category,
        "device_model": parsed.device_model,
        "query_issue": parsed.query_issue,
        "mode": "demo" if use_demo else "live",
        "suppliers": statuses,
        "tiers": tiers,
    }


# ─── Suppliers & B2B Sessions ─────────────────────────────────────────────────

@app.get("/api/suppliers")
async def api_list_suppliers() -> list[dict[str, Any]]:
    return db.list_suppliers()


@app.post("/api/suppliers")
async def api_create_supplier(payload: SupplierPayload) -> dict[str, Any]:
    data = payload.model_dump()
    if not data.get("id"):
        slug = re.sub(r"[^a-z0-9]+", "_", data["name"].lower()).strip("_")
        data["id"] = slug or "custom_supplier"
    return db.upsert_supplier(data)


@app.patch("/api/suppliers/{supplier_id}")
async def api_patch_supplier(supplier_id: str, payload: SupplierPatch) -> dict[str, Any]:
    existing = next((s for s in db.list_suppliers() if s["id"] == supplier_id), None)
    if not existing:
        raise HTTPException(status_code=404, detail="Fournisseur introuvable")
    merged = {**existing, **{k: v for k, v in payload.model_dump().items() if v is not None}}
    return db.upsert_supplier(merged)


@app.delete("/api/suppliers/{supplier_id}")
async def api_delete_supplier(supplier_id: str) -> dict[str, bool]:
    db.delete_supplier(supplier_id)
    return {"ok": True}


@app.post("/api/suppliers/{supplier_id}/session")
async def api_save_supplier_session(
    supplier_id: str,
    payload: SessionPayload,
) -> dict[str, Any]:
    existing = next((s for s in db.list_suppliers() if s["id"] == supplier_id), None)
    if not existing:
        raise HTTPException(status_code=404, detail="Fournisseur introuvable")

    try:
        if payload.cookies_json and payload.cookies_json.strip():
            cookies = json.loads(payload.cookies_json)
            if not isinstance(cookies, list):
                raise ValueError("Le JSON doit être une liste de cookies.")
            fields = {"cookies": cookies}
        elif payload.cookie_header and payload.cookie_header.strip():
            header = payload.cookie_header.strip()
            if header.lower().startswith("cookie:"):
                header = header.split(":", 1)[1].strip()
            fields = {"cookie_header": header}
        else:
            raise ValueError("Fournissez un en-tête Cookie ou un export JSON.")
        return await asyncio.to_thread(onboard_session, existing, **fields)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/suppliers/{supplier_id}/session")
async def api_clear_supplier_session(supplier_id: str) -> dict[str, Any]:
    supplier = db.get_supplier(supplier_id)
    if not supplier:
        raise HTTPException(status_code=404, detail="Fournisseur introuvable")
    db.disconnect_session(supplier["id"])
    return {"ok": True, "has_session": False, "session_state": "disconnected"}


@app.post("/api/suppliers/check-sessions")
async def api_check_all_sessions() -> list[dict[str, Any]]:
    """Check price access on demand for each enabled supplier."""
    suppliers = [s for s in db.list_suppliers() if s["enabled"]]
    timeout_sec = float(db.get_settings().get("supplier_timeout_sec", "6"))
    probe_timeout = min(8.0, max(6.0, timeout_sec))
    return list(
        await asyncio.gather(
            *[verify_supplier_session(s, timeout_sec=probe_timeout) for s in suppliers]
        )
    )


@app.post("/api/suppliers/{supplier_id}/check-session")
async def api_check_one_session(supplier_id: str) -> dict[str, Any]:
    existing = next((s for s in db.list_suppliers() if s["id"] == supplier_id), None)
    if not existing:
        raise HTTPException(status_code=404, detail="Fournisseur introuvable")
    timeout_sec = float(db.get_settings().get("supplier_timeout_sec", "6"))
    probe_timeout = min(8.0, max(6.0, timeout_sec))
    return await verify_supplier_session(existing, timeout_sec=probe_timeout)


@app.post("/api/suppliers/{supplier_id}/login-credentials")
async def api_login_credentials(supplier_id: str) -> None:
    raise HTTPException(status_code=410, detail="Ouvrez Chrome pour vous connecter directement chez le fournisseur.")


@app.post("/api/suppliers/{supplier_id}/browser-login")
async def api_browser_login(supplier_id: str) -> dict[str, Any]:
    """Open local Chrome/Edge/Chromium on the shop PC so the owner logs in once and saves cookies automatically."""
    existing = next((s for s in db.list_suppliers() if s["id"] == supplier_id), None)
    if not existing:
        raise HTTPException(status_code=404, detail="Fournisseur introuvable")

    try:
        return await launch_chrome_login(existing)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Erreur navigateur : {exc}") from exc

@app.post("/api/suppliers/{supplier_id}/catalog-csv")
async def api_import_catalog_csv(
    supplier_id: str,
    payload: CsvCatalogPayload,
) -> dict[str, Any]:
    """Import a supplier's CSV/TSV tariff sheet (title, price_ht, sku, url, stock) for instant local lookups."""
    existing = next((s for s in db.list_suppliers() if s["id"] == supplier_id), None)
    if not existing:
        raise HTTPException(status_code=404, detail="Fournisseur introuvable")

    text = payload.csv_text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Contenu CSV vide.")

    sample = text[:2048]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    if sample.count("\t") > max(sample.count(";"), sample.count(",")):
        delimiter = "\t"

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="En-têtes CSV introuvables.")

    def _pick(row: dict[str, Any], candidates: tuple[str, ...]) -> str:
        lowered = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        for cand in candidates:
            for k, v in lowered.items():
                if cand in k and v:
                    return v
        return ""

    items: list[dict[str, Any]] = []
    for row in reader:
        title = _pick(row, ("titre", "title", "designation", "désignation", "produit", "nom", "name", "libelle", "libellé"))
        price_str = _pick(row, ("prix_ht", "prix ht", "price_ht", "prix", "price", "tarif", "ht"))
        price_val = parse_euro_price(price_str)
        if not title or price_val is None:
            continue
        sku = _pick(row, ("sku", "ref", "réf", "reference", "référence", "code"))
        url = _pick(row, ("url", "lien", "link"))
        stock_raw = _pick(row, ("stock", "dispo", "disponible", "in_stock")).lower()
        in_stock = stock_raw not in ("0", "non", "false", "rupture", "epuise", "épuisé", "no")
        items.append(
            {
                "product_title": title,
                "price_ht": price_val,
                "sku": sku,
                "product_url": url,
                "in_stock": in_stock,
            }
        )

    if not items:
        raise HTTPException(
            status_code=400,
            detail="Aucune ligne valide détectée. Colonnes attendues : titre (ou designation), prix_ht (ou prix).",
        )

    count = db.replace_catalog_items(supplier_id, items)
    return {"ok": True, "imported": count}


# ─── Pricing Rules & Simulator ────────────────────────────────────────────────

@app.get("/api/pricing/rules")
async def api_list_rules() -> list[dict[str, Any]]:
    return db.list_pricing_rules()


@app.post("/api/pricing/rules")
async def api_create_rule(payload: PricingRulePayload) -> dict[str, Any]:
    return db.save_pricing_rule(payload.model_dump())


@app.put("/api/pricing/rules/{rule_id}")
async def api_update_rule(rule_id: int, payload: PricingRulePayload) -> dict[str, Any]:
    data = payload.model_dump()
    data["id"] = rule_id
    return db.save_pricing_rule(data)


@app.delete("/api/pricing/rules/{rule_id}")
async def api_delete_rule(rule_id: int) -> dict[str, bool]:
    db.delete_pricing_rule(rule_id)
    return {"ok": True}


@app.post("/api/pricing/rules/reset")
async def api_reset_rules() -> list[dict[str, Any]]:
    return db.reset_default_pricing_rules()


@app.post("/api/pricing/simulate")
async def api_simulate_price(payload: SimulatePricePayload) -> dict[str, Any]:
    settings = db.get_settings()
    tva_rate = float(settings.get("tva_rate", "20"))
    shipping_fee_ht = float(settings.get("shipping_fee_ht", "5.0") or 0.0)
    warranty_reserve_pct = float(settings.get("warranty_reserve_pct", "5") or 0.0)
    rules = db.list_pricing_rules()
    return calculate_customer_price(
        supplier_ht=payload.supplier_ht,
        part_category=payload.part_category,
        quality_tier=payload.quality_tier,
        rules=rules,
        tva_rate=tva_rate,
        shipping_fee_ht=shipping_fee_ht,
        warranty_reserve_pct=warranty_reserve_pct,
    )


# ─── Settings, History & Cache ────────────────────────────────────────────────

@app.get("/api/settings")
async def api_get_settings() -> dict[str, str]:
    return db.get_settings()


@app.patch("/api/settings")
async def api_patch_settings(payload: SettingsPatch) -> dict[str, str]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    return db.update_settings(updates)


@app.get("/api/history")
async def api_history(limit: int = Query(25, ge=1, le=100)) -> list[dict[str, Any]]:
    return await asyncio.to_thread(db.list_search_history, limit)


@app.get("/api/quick-access")
async def api_quick_access(
    days: int = Query(90, ge=1, le=365),
    limit: int = Query(5, ge=1, le=12),
) -> list[dict[str, Any]]:
    return db.list_top_searches(days=days, limit=limit)


@app.get("/api/price-history")
async def api_price_history(
    q: str = Query("", description="Requête brute (ex: écran iphone 14 plus)"),
    query_key: str = Query("", description="Clé normalisée (ex: ecran:iphone 14 plus)"),
    range_code: str = Query("3M", alias="range", description="1M, 3M ou 1Y"),
) -> dict[str, Any]:
    from backend.classifier import parse_query

    key = query_key.strip()
    if not key and q.strip():
        key = parse_query(q.strip()).query_key
    if not key:
        raise HTTPException(status_code=400, detail="Paramètre q ou query_key requis.")

    days_map = {"1M": 30, "3M": 90, "1Y": 365, "1AN": 365}
    days = days_map.get(range_code.strip().upper(), 90)
    return db.get_price_history(key, days=days)


class DevicePhotoUpload(BaseModel):
    model: str
    side: str = "front"
    image_data_url: str


@app.get("/api/device-visual")
async def api_device_visual(
    model: str = Query(..., min_length=2),
    refresh: int = Query(0),
) -> dict[str, Any]:
    from backend.device_visuals import resolve_device_visual

    return await resolve_device_visual(model.strip(), force_refresh=bool(refresh))


@app.post("/api/device-visual/upload")
async def api_device_visual_upload(payload: DevicePhotoUpload) -> dict[str, Any]:
    from backend.device_visuals import save_custom_device_photo

    try:
        return save_custom_device_photo(payload.model, payload.side, payload.image_data_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/device-visual/file/{filename}")
async def api_device_visual_file(filename: str) -> FileResponse:
    from backend.device_visuals import get_cached_image_path

    p = get_cached_image_path(filename)
    if not p:
        raise HTTPException(status_code=404, detail="Image introuvable")
    return FileResponse(str(p), headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/usb/devices")
async def api_usb_devices() -> dict[str, Any]:
    """Return instant cached snapshot of USB-connected smartphones + Windows driver diagnostics."""
    from backend.usb_detect import usb_manager

    return usb_manager.get_snapshot(change="snapshot")


@app.post("/api/usb/scan")
async def api_usb_scan() -> dict[str, Any]:
    """Force an immediate USB rescan (refreshes locked/brand-only phones and driver status)."""
    from backend.usb_detect import usb_manager

    return await usb_manager.scan_once(force=True, allow_debounce=False)


@app.get("/api/usb/stream")
async def api_usb_stream() -> StreamingResponse:
    """Server-Sent Events stream pushing USB phone attach/update/detach events instantaneously."""
    from backend.usb_detect import usb_manager

    async def _gen():
        q = usb_manager.subscribe()
        try:
            initial = usb_manager.get_snapshot(change="snapshot")
            yield f"event: usb_devices\ndata: {json.dumps(initial, ensure_ascii=False)}\n\n"
            while True:
                try:
                    payload = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"event: usb_devices\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            usb_manager.unsubscribe(q)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/resolve-model")
async def api_resolve_model(q: str = Query(..., min_length=2)) -> dict[str, Any]:
    """Resolve a raw hardware code (SM-S928B, A3106, iPhone16,2, 23117RA68G, garnet...) offline in <1ms."""
    from backend.model_codes import resolve_model_code

    res = resolve_model_code(q.strip(), allow_fastboot_codename=True)
    if not res:
        return {"resolved": False, "query": q.strip()}
    return {
        "resolved": True,
        "brand": res.brand,
        "model": res.model,
        "full_name": res.full_name,
        "matched_code": res.matched_code,
        "source": res.source,
    }


@app.get("/api/search/multi-part/stream")
async def api_multi_part_stream(
    model: str = Query(..., min_length=2),
    refresh: bool = Query(False),
    mode: str = Query("auto"),
) -> StreamingResponse:
    """Stream a repair overview with quality tiers for each applicable part."""
    from backend.model_codes import resolve_model_code

    raw_model = model.strip()
    resolved = resolve_model_code(raw_model, allow_fastboot_codename=False)
    clean_model = (
        resolved.full_name
        if resolved and resolved.source in {
            "apple_product_type", "apple_hardware_model", "apple_recovery_cpid",
            "apple_a_number", "samsung_sm_code", "android_oem_code",
        }
        else raw_model
    )

    parts_spec = [
        ("ecran", "Écran", f"écran {clean_model}"),
        ("batterie", "Batterie", f"batterie {clean_model}"),
        ("connecteur", "Connecteur de charge", f"connecteur de charge {clean_model}"),
        ("vitre_arriere", "Vitre arrière", f"vitre arrière {clean_model}"),
    ]
    ipad_query = parse_query(f"écran {raw_model}")
    if ipad_query.query_issue:
        parts_spec = []
    elif ipad_query.ipad_model:
        clean_model = ipad_query.device_model
        display_parts = ("vitre_tactile", "dalle_ipad") if ipad_query.ipad_model.separate_display else ("bloc_ipad",)
        parts_spec = [(part, IPAD_DISPLAY_PARTS[part], f"{IPAD_DISPLAY_PARTS[part]} {clean_model}") for part in display_parts]
        parts_spec += [(part, label, f"{label} {clean_model}") for part, label in (
            ("batterie", "Batterie"), ("connecteur", "Connecteur de charge"),
        )]

    async def _gen():
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        sem = asyncio.Semaphore(2)  # Max 2 parts querying suppliers concurrently to stay fast & polite

        yield (
            f"event: multi_meta\ndata: {json.dumps({'model': clean_model, 'query_issue': ipad_query.query_issue, 'parts': [{'part_category': c, 'part_label': l, 'query': q} for c, l, q in parts_spec]}, ensure_ascii=False)}\n\n"
        )

        async def _run_part(cat: str, label: str, query_str: str) -> None:
            async with sem:
                parsed = parse_query(query_str)
                last_tiers: list[dict[str, Any]] = []
                is_fallback = False
                async for chunk in stream_search_events(
                    query_str, force_refresh=refresh, mode=mode
                ):
                    for block in chunk.split("\n\n"):
                        if not block.strip():
                            continue
                        ev_name = ""
                        ev_data = ""
                        for line in block.splitlines():
                            if line.startswith("event: "):
                                ev_name = line[7:].strip()
                            elif line.startswith("data: "):
                                ev_data = line[6:].strip()
                        if not ev_data:
                            continue
                        try:
                            data = json.loads(ev_data)
                        except json.JSONDecodeError:
                            continue
                        if ev_name in ("cache_hit", "supplier_update", "done") and isinstance(data.get("tiers"), list):
                            last_tiers = data["tiers"]
                            is_fallback = bool(
                                data.get("fallback_history") or data.get("fallback_from_history")
                            )
                            await queue.put(
                                (
                                    "part_update",
                                    {
                                        "part_category": cat,
                                        "part_label": label,
                                        "query": query_str,
                                        "query_key": parsed.query_key,
                                        "device_model": parsed.device_model,
                                        "tiers": last_tiers,
                                        "completed_suppliers": int(data.get("completed_suppliers", 0)),
                                        "total_suppliers": int(data.get("total_suppliers", 0)),
                                        "from_cache": ev_name == "cache_hit",
                                        "fallback_from_history": is_fallback,
                                        "done": ev_name == "done",
                                    },
                                )
                            )

        tasks = [asyncio.create_task(_run_part(c, l, q)) for c, l, q in parts_spec]

        async def _wait_all():
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for idx, r in enumerate(results):
                if isinstance(r, BaseException) and not isinstance(r, asyncio.CancelledError):
                    part_cat = parts_spec[idx][0] if idx < len(parts_spec) else "?"
                    logger.warning("multi_part sub-task %s failed: %s", part_cat, r)
            await queue.put(None)

        waiter = asyncio.create_task(_wait_all())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                ev, payload = item
                yield f"event: {ev}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
            yield f"event: multi_done\ndata: {json.dumps({'model': clean_model}, ensure_ascii=False)}\n\n"
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()
            if not waiter.done():
                waiter.cancel()

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/cache/stats")
async def api_cache_stats() -> dict[str, Any]:
    return await asyncio.to_thread(db.get_cache_stats)


@app.delete("/api/cache")
async def api_clear_cache() -> dict[str, Any]:
    removed = db.clear_price_cache()
    return {"ok": True, "removed": removed}


# ─── Static Frontend Serving ──────────────────────────────────────────────────

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse(
        str(FRONTEND_DIR / "index.html"),
        headers={"Cache-Control": "no-store, must-revalidate"},
    )
