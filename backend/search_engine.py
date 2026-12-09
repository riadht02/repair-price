"""Non-blocking streaming search orchestrator: instant SQLite cache + progressive SSE updates."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, AsyncIterator

from backend import db
from backend.classifier import is_plausible_part_price, parse_query, title_matches_query
from backend.pricing import aggregate_tiers
from backend.suppliers.snapshots import has_snapshot
from backend.suppliers.connector import SupplierFetchResult, fetch_supplier_offers

logger = logging.getLogger("station_m.search")


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def resolve_demo_mode(requested_mode: str, suppliers: list[dict[str, Any]], setting_mode: str) -> bool:
    """Decide whether to run live B2B crawl or Demo Mode."""
    mode = (requested_mode or setting_mode or "auto").lower()
    if mode == "demo" or mode == "on":
        return True
    if mode == "live" or mode == "off":
        return False
    # "auto": use live if at least one enabled supplier has a saved B2B session or CSV catalog;
    # otherwise fall back to Demo Mode so first-run testing works immediately.
    has_any_live_source = any(
        s["enabled"] and (s["has_session"] or s["catalog_count"] > 0 or not s["requires_auth"]
                          or (s.get("id") and has_snapshot(s["id"])))
        for s in suppliers
    )
    return not has_any_live_source


async def stream_search_events(
    raw_query: str,
    *,
    force_refresh: bool = False,
    mode: str = "auto",
) -> AsyncIterator[str]:
    """Yield SSE events: init -> (optional cache_hit at ~5ms) -> supplier_update (as each lands) -> done."""
    t_start = time.perf_counter()
    parsed = parse_query(raw_query)
    settings = db.get_settings()
    tva_rate = float(settings.get("tva_rate", "20"))
    ttl_hours = float(settings.get("cache_ttl_hours", "24"))
    timeout_sec = float(settings.get("supplier_timeout_sec", "6"))
    shipping_fee_ht = float(settings.get("shipping_fee_ht", "5.0") or 0.0)
    warranty_reserve_pct = float(settings.get("warranty_reserve_pct", "5") or 0.0)
    rules = db.list_pricing_rules()
    price_trends = db.get_price_trends_30d(parsed.query_key, days=30)
    all_suppliers = db.list_suppliers()
    active_suppliers = [s for s in all_suppliers if s["enabled"] and not parsed.query_issue]
    use_demo = resolve_demo_mode(mode, active_suppliers, settings.get("demo_mode", "auto"))

    yield _sse(
        "init",
        {
            "raw_query": parsed.raw_query,
            "query_key": parsed.query_key,
            "part_category": parsed.part_category,
            "part_label": parsed.part_label,
            "device_model": parsed.device_model,
            "search_terms": parsed.search_terms,
            "query_issue": parsed.query_issue,
            "ipad_screen": {"separate": parsed.ipad_model.separate_display} if parsed.ipad_model else None,
            "mode": "demo" if use_demo else "live",
            "tva_rate": tva_rate,
            "suppliers": [
                {
                    "id": s["id"],
                    "name": s["name"],
                    "base_url": s["base_url"],
                    "has_session": s["has_session"],
                    "catalog_count": s["catalog_count"],
                    "status": "loading",
                }
                for s in active_suppliers
            ],
        },
    )

    if parsed.query_issue:
        yield _sse("done", {"query_key": parsed.query_key, "total_offers": 0, "tiers": [], "query_issue": parsed.query_issue})
        return

    # Step 1: Instant SQLite cache emission (< 5 ms) before live crawl completes
    offers_by_supplier: dict[str, list[dict[str, Any]]] = {}
    latest_tiers: list[dict[str, Any]] = []
    history_saved_draft = False
    history_saved_final = False
    tasks: list[asyncio.Task[SupplierFetchResult]] = []

    def _persist_history(*, final: bool) -> None:
        merged_now = [o for group in offers_by_supplier.values() for o in group]
        best_client = (
            min(float(t["client_price_ttc"]) for t in latest_tiers) if latest_tiers else None
        )
        try:
            db.record_search_history(
                raw_query=parsed.raw_query,
                query_key=parsed.query_key,
                part_category=parsed.part_category,
                device_model=parsed.device_model,
                offers_count=len(merged_now),
                best_client_price=best_client,
                record_event=final,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("record_search_history(%s) failed: %s", parsed.query_key, exc)

    try:
        cached_offers = [] if force_refresh else db.get_cached_offers(parsed.query_key, ttl_hours=ttl_hours)
        # Keep cache matching mode (don't mix demo cached offers into live mode)
        suppliers_by_id = {sup["id"]: sup for sup in active_suppliers}
        filtered_cache = [
            o for o in cached_offers
            if o["supplier_id"] in suppliers_by_id and (o.get("raw_source") == "demo") == use_demo
            and is_plausible_part_price(o["price_ht"], parsed.part_category)
            and title_matches_query(o["product_title"], parsed)
        ]
        if filtered_cache:
            for o in filtered_cache:
                offers_by_supplier.setdefault(o["supplier_id"], []).append(o)
            merged_cached = [o for group in offers_by_supplier.values() for o in group]
            cached_tiers = aggregate_tiers(
                merged_cached,
                parsed.part_category,
                rules,
                tva_rate=tva_rate,
                shipping_fee_ht=shipping_fee_ht,
                warranty_reserve_pct=warranty_reserve_pct,
                price_trends=price_trends,
            )
            latest_tiers = cached_tiers
            oldest_ts = min(float(o["fetched_at"]) for o in merged_cached)
            if latest_tiers and not history_saved_draft:
                _persist_history(final=False)
                history_saved_draft = True
            yield _sse(
                "cache_hit",
                {
                    "elapsed_ms": int((time.perf_counter() - t_start) * 1000),
                    "cached_at": oldest_ts,
                    "suppliers_cached": list(offers_by_supplier.keys()),
                    "total_offers": len(merged_cached),
                    "tiers": cached_tiers,
                },
            )

        # Step 2: Launch all enabled suppliers concurrently with a hard outer timeout per supplier
        # so no slow/stalled supplier can ever keep the stream spinning indefinitely.
        async def _bounded_fetch(sup: dict[str, Any]) -> SupplierFetchResult:
            t_sup = time.perf_counter()
            try:
                return await asyncio.wait_for(
                    fetch_supplier_offers(
                        sup,
                        parsed,
                        timeout_sec=timeout_sec,
                        demo_mode=use_demo,
                    ),
                    timeout=max(5.0, timeout_sec + 3.0),
                )
            except asyncio.TimeoutError:
                return SupplierFetchResult(
                    supplier_id=sup["id"],
                    supplier_name=sup["name"],
                    status="timeout",
                    message=f"Délai dépassé ({timeout_sec:.0f} s)",
                    latency_ms=int((time.perf_counter() - t_sup) * 1000),
                    source="live",
                )
            except Exception as exc:  # noqa: BLE001
                return SupplierFetchResult(
                    supplier_id=sup["id"],
                    supplier_name=sup["name"],
                    status="error",
                    message=f"Erreur ({type(exc).__name__})",
                    latency_ms=int((time.perf_counter() - t_sup) * 1000),
                    source="live",
                )

        tasks = [asyncio.create_task(_bounded_fetch(sup)) for sup in active_suppliers]

        completed_count = 0
        total_suppliers = len(tasks)
        first_result_ms: int | None = None

        for coro in asyncio.as_completed(tasks):
            res: SupplierFetchResult = await coro
            completed_count += 1
            elapsed_ms = int((time.perf_counter() - t_start) * 1000)

            # Never let Demo Mode or empty model searches corrupt real B2B session health!
            if not use_demo and res.source in {"live", "snapshot"}:
                supplier = suppliers_by_id[res.supplier_id]
                if res.status == "ok" and res.offers and res.supplier_id != "deshgsm":
                    db.update_supplier_runtime(
                        res.supplier_id,
                        "session_active",
                        res.latency_ms,
                        session_epoch=supplier["session_epoch"],
                        message=f"Actif en recherche ({len(res.offers)} offre(s) · {res.latency_ms} ms)",
                    )
                elif res.status == "auth_required" and supplier["requires_auth"] and supplier["has_session"]:
                    db.update_supplier_runtime(
                        res.supplier_id,
                        "session_expired",
                        res.latency_ms,
                        session_epoch=supplier["session_epoch"],
                        message=res.message or "Session expirée (connexion requise)",
                    )
                elif res.status == "blocked":
                    db.update_supplier_runtime(
                        res.supplier_id,
                        "blocked",
                        res.latency_ms,
                        session_epoch=supplier["session_epoch"],
                        message=res.message or "Requêtes en pause à la demande du fournisseur.",
                    )

            if res.source == "snapshot":
                offers_by_supplier[res.supplier_id] = res.offers
                if res.offers and first_result_ms is None:
                    first_result_ms = elapsed_ms
            elif res.status == "ok" and res.offers:
                if first_result_ms is None:
                    first_result_ms = elapsed_ms
                offers_by_supplier[res.supplier_id] = res.offers
                db.store_supplier_offers(parsed.query_key, res.supplier_id, res.offers)

            merged_offers = [o for group in offers_by_supplier.values() for o in group]
            latest_tiers = aggregate_tiers(
                merged_offers,
                parsed.part_category,
                rules,
                tva_rate=tva_rate,
                shipping_fee_ht=shipping_fee_ht,
                warranty_reserve_pct=warranty_reserve_pct,
                price_trends=price_trends,
            )

            if latest_tiers and not history_saved_draft:
                _persist_history(final=False)
                history_saved_draft = True

            yield _sse(
                "supplier_update",
                {
                    "supplier_id": res.supplier_id,
                    "supplier_name": res.supplier_name,
                    "status": res.status,
                    "message": res.message,
                    "latency_ms": res.latency_ms,
                    "source": res.source,
                    "snapshot_at": res.snapshot_at,
                    "offers_added": len(res.offers),
                    "completed_suppliers": completed_count,
                    "total_suppliers": total_suppliers,
                    "elapsed_ms": elapsed_ms,
                    "total_offers": len(merged_offers),
                    "tiers": latest_tiers,
                },
            )

        total_elapsed = int((time.perf_counter() - t_start) * 1000)
        merged_final = [o for group in offers_by_supplier.values() for o in group]

        # Persist real (non-demo) daily median snapshots into indexed price_history
        if not use_demo and latest_tiers and all(o.get("raw_source") != "snapshot" for o in merged_final):
            try:
                db.record_price_history(
                    query_key=parsed.query_key,
                    part_category=parsed.part_category,
                    device_model=parsed.device_model,
                    tiers=latest_tiers,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("record_price_history(%s) failed: %s", parsed.query_key, exc)

        # Automatic fallback: if live search yielded 0 offers, serve last known indexed median prices
        fallback_history = False
        fallback_recorded_at: float | None = None
        if not latest_tiers:
            from backend.classifier import get_quality_meta
            from backend.pricing import calculate_customer_price

            snapshots = db.get_last_known_price_snapshots(parsed.query_key)
            if snapshots:
                fallback_history = True
                fallback_recorded_at = max(float(s["recorded_at"]) for s in snapshots)
                rebuilt: list[dict[str, Any]] = []
                for s in snapshots:
                    tier_key = s["quality_tier"]
                    med_ht = float(s["median_ht"])
                    calc = calculate_customer_price(
                        supplier_ht=med_ht,
                        part_category=parsed.part_category,
                        quality_tier=tier_key,
                        rules=rules,
                        tva_rate=tva_rate,
                        shipping_fee_ht=shipping_fee_ht,
                        warranty_reserve_pct=warranty_reserve_pct,
                    )
                    meta = get_quality_meta(parsed.part_category, tier_key)
                    rebuilt.append(
                        {
                            "quality_tier": tier_key,
                            "label": meta["label"],
                            "short_label": meta["short"],
                            "badge": meta["badge"],
                            "description": meta["description"],
                            "rank": meta["rank"],
                            "median_supplier_ht": med_ht,
                            "min_supplier_ht": float(s["min_ht"]),
                            "max_supplier_ht": float(s["max_ht"]),
                            "cost_ttc": calc["cost_ttc"],
                            "client_price_ttc": calc["client_price_ttc"],
                            "margin_ttc": calc["margin_ttc"],
                            "shipping_ttc": calc["shipping_ttc"],
                            "warranty_reserve_eur": calc["warranty_reserve_eur"],
                            "warranty_reserve_pct": calc["warranty_reserve_pct"],
                            "net_margin_ttc": calc["net_margin_ttc"],
                            "net_margin_pct": calc["net_margin_pct"],
                            "price_trend": None,
                            "rule_label": calc["rule_label"],
                            "supplier_count": int(s["supplier_count"]),
                            "offer_count": int(s["offer_count"]),
                            "in_stock_count": 0,
                            "is_history_fallback": True,
                            "recorded_day": s["recorded_day"],
                            "recorded_at": float(s["recorded_at"]),
                            "offers": [],
                        }
                    )
                rebuilt.sort(key=lambda t: (int(t["rank"]), float(t["client_price_ttc"])))
                latest_tiers = rebuilt

        _persist_history(final=True)
        history_saved_final = True

        yield _sse(
            "done",
            {
                "elapsed_ms": total_elapsed,
                "first_result_ms": first_result_ms,
                "total_offers": len(merged_final),
                "tiers": latest_tiers,
                "mode": "demo" if use_demo else "live",
                "query_key": parsed.query_key,
                "fallback_history": fallback_history,
                "fallback_recorded_at": fallback_recorded_at,
            },
        )
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
        if not history_saved_final:
            _persist_history(final=True)
