"""Non-blocking streaming search orchestrator: instant SQLite cache + progressive SSE updates."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import aclosing
from dataclasses import replace
from typing import Any, AsyncIterator

from backend import db
from backend.classifier import QUALITY_META, is_plausible_part_price, manufacturer_refs, parse_query, title_matches_query
from backend.pricing import aggregate_tiers, finalize_tiers
from backend.suppliers.connector import SupplierFetchResult, fetch_supplier_offers

logger = logging.getLogger("station_m.search")


def record_session_issue(supplier, result):
    if result.source != "live" or not supplier["requires_auth"] or not supplier["has_session"]:
        return
    status = {"auth_required": "session_expired", "timeout": "session_error", "error": "session_error"}.get(result.status)
    if status:
        db.update_supplier_runtime(supplier["id"], status, result.latency_ms, result.message,
                                   session_epoch=supplier["session_epoch"])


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
        s["enabled"] and (s["has_session"] or s["catalog_count"] > 0 or not s["requires_auth"])
        for s in suppliers
    )
    return not has_any_live_source


def _cached_results(parsed, suppliers, use_demo, ttl_hours):
    results = {}
    timestamps = []
    for offer in db.get_cached_offers(parsed.query_key, ttl_hours):
        sid = offer["supplier_id"]
        source = offer["raw_source"]
        if sid not in suppliers or (source != "catalog" and (source == "demo") != use_demo):
            continue
        if not is_plausible_part_price(offer["price_ht"], parsed.part_category):
            continue
        if not title_matches_query(offer["product_title"], parsed,
                                   matched_ref=offer.get("matched_ref"), sku=offer.get("sku")):
            continue
        if sid not in results:
            results[sid] = SupplierFetchResult(sid, suppliers[sid]["name"], "ok", "Offres en cache", 0, source)
        offer["from_cache"] = True
        results[sid].offers.append(offer)
        timestamps.append(offer["fetched_at"])
    for row in db.get_cached_misses(parsed.query_key, ttl_hours, use_demo):
        sid = row["supplier_id"]
        if sid not in suppliers or sid in results:
            continue
        if row["status"] != "empty" and row["session_epoch"] != suppliers[sid]["session_epoch"]:
            continue  # A new login may have resolved the error.
        results[sid] = SupplierFetchResult(sid, suppliers[sid]["name"], row["status"],
                                           "Dernière réponse en cache", 0, "demo" if use_demo else "live")
        timestamps.append(row["checked_at"])
    return results, min(timestamps, default=None)


class _ReferencePool:
    """Share only verified manufacturer codes within this model/part search."""

    def __init__(self, pending, cached):
        self.pending = set(pending)
        self.ready = asyncio.Event()
        self.sources = {}
        self.black = set()
        for result in cached.values():
            self.record(result)

    def record(self, result):
        self.pending.discard(result.supplier_id)
        for offer in result.offers:
            if offer.get("quality_tier") != "original" or offer.get("matched_ref"):
                continue
            title = offer["product_title"]
            refs = manufacturer_refs(title, offer.get("sku"))
            if len(refs) != 1:
                continue
            ref, = refs
            self.sources.setdefault(ref, set()).add(result.supplier_id)
            if "noir" in title.lower() or "black" in title.lower():
                self.black.add(ref)
        if not self.pending:
            self.ready.set()

    async def best(self, budget):
        # Wait briefly for slower shops, without extending the supplier deadline.
        if self.pending and budget > 0:
            try:
                await asyncio.wait_for(self.ready.wait(), min(1.5, budget))
            except asyncio.TimeoutError:
                pass
        return min(self.sources, key=lambda r: (-len(self.sources[r]), r not in self.black, r), default=None)


async def _fetch_and_store(sup, parsed, timeout_sec, use_demo, refs):
    t_sup = time.perf_counter()
    try:
        res = await asyncio.wait_for(
            fetch_supplier_offers(
                sup,
                parsed,
                timeout_sec=timeout_sec,
                demo_mode=use_demo,
            ),
            timeout=max(5.0, timeout_sec + 3.0),
        )
    except asyncio.TimeoutError:
        res = SupplierFetchResult(
            supplier_id=sup["id"],
            supplier_name=sup["name"],
            status="timeout",
            message=f"Délai dépassé ({timeout_sec:.0f} s)",
            latency_ms=int((time.perf_counter() - t_sup) * 1000),
            source="live",
        )
    except Exception as exc:  # noqa: BLE001
        res = SupplierFetchResult(
            supplier_id=sup["id"],
            supplier_name=sup["name"],
            status="error",
            message=f"Erreur ({type(exc).__name__})",
            latency_ms=int((time.perf_counter() - t_sup) * 1000),
            source="live",
        )

    refs.record(res)
    if (res.status == "empty" and res.source == "live" and not use_demo and not parsed.ipad_model
            and not sup.get("catalog_count") and sup.get("platform") not in {"foneday", "melectronique"}
            and parsed.part_category in {"ecran", "batterie", "connecteur", "vitre_arriere", "camera"}):
        deadline = t_sup + timeout_sec + 1.5
        ref = await refs.best(deadline - time.perf_counter() - 1)
        remaining = deadline - time.perf_counter()
        if ref and remaining >= 1:
            # One extra search at most, never retry a blocked or failed shop.
            try:
                res = await asyncio.wait_for(
                    fetch_supplier_offers(sup, replace(parsed, lookup_ref=ref),
                                          timeout_sec=min(timeout_sec, remaining), demo_mode=False),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                res.status, res.message = "timeout", "Délai dépassé pour la référence"
            except Exception as exc:
                res.status, res.message = "error", f"Erreur ({type(exc).__name__})"
            res.latency_ms = int((time.perf_counter() - t_sup) * 1000)

    # Never let Demo Mode or empty model searches corrupt real B2B session health!
    if not use_demo and res.source == "live":
        if res.status == "ok" and res.offers and res.supplier_id != "deshgsm":
            db.update_supplier_runtime(
                res.supplier_id,
                "session_active",
                res.latency_ms,
                session_epoch=sup["session_epoch"],
                message=f"Actif en recherche ({len(res.offers)} offre(s) · {res.latency_ms} ms)",
            )
        elif res.status == "blocked":
            db.update_supplier_runtime(
                res.supplier_id,
                "blocked",
                res.latency_ms,
                session_epoch=sup["session_epoch"],
                message=res.message or "Requêtes en pause à la demande du fournisseur.",
            )
        else:
            record_session_issue(sup, res)

    db.store_supplier_offers(parsed.query_key, sup["id"], res.offers, demo=use_demo,
                             status=res.status, session_epoch=sup["session_epoch"])
    return res


# One worker per supplier/query even when several tabs request the same prices.
_inflight: dict[tuple, asyncio.Task] = {}
_refreshes: set[tuple] = set()


def _start_fetches(suppliers, parsed, timeout_sec, use_demo, key, refresh, cached):
    refs = _ReferencePool([s["id"] for s in suppliers if (*key, s["id"], s["session_epoch"]) not in _inflight],
                          cached)
    loop = asyncio.get_running_loop()
    tasks = []
    for sup in suppliers:
        worker_key = (*key, sup["id"], sup["session_epoch"])
        task = _inflight.get(worker_key)
        if task is None:
            task = loop.create_task(_fetch_and_store(sup, parsed, timeout_sec, use_demo, refs))
            _inflight[worker_key] = task
            task.add_done_callback(lambda _, k=worker_key: _inflight.pop(k, None))
        tasks.append(task)
    if refresh and tasks:
        _refreshes.add(key)
        # Keep the guard through completion, including after a browser disconnect.
        asyncio.gather(*tasks, return_exceptions=True).add_done_callback(
            lambda _: loop.call_later(5, _refreshes.discard, key)
        )
    return [asyncio.shield(task) for task in tasks]


async def stream_search_events(raw_query: str, *, force_refresh: bool = False, mode: str = "auto") -> AsyncIterator[str]:
    async with aclosing(search_events(raw_query, force_refresh=force_refresh, mode=mode)) as events:
        async for event, payload in events:
            yield f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def search_events(raw_query: str, *, force_refresh: bool = False, mode: str = "auto",
                        snapshot: bool = False, cache_only: bool = False) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    t_start = time.perf_counter()
    parsed = parse_query(raw_query)
    settings = db.get_settings()
    tva_rate = float(settings.get("tva_rate", "20"))
    ttl_hours = float(settings.get("cache_ttl_hours", "1"))
    timeout_sec = float(settings.get("supplier_timeout_sec", "6"))
    shipping_fee_ht = float(settings.get("shipping_fee_ht", "5.0") or 0.0)
    warranty_reserve_pct = float(settings.get("warranty_reserve_pct", "5") or 0.0)
    rules = db.list_pricing_rules()
    price_trends = db.get_price_trends_30d(parsed.query_key, days=30)
    all_suppliers = db.list_suppliers()
    active_suppliers = [s for s in all_suppliers if s["enabled"] and not parsed.query_issue]
    use_demo = resolve_demo_mode(mode, active_suppliers, settings.get("demo_mode", "auto"))

    yield (
        "init",
        {
            "raw_query": parsed.raw_query,
            "query_key": parsed.query_key,
            "part_category": parsed.part_category,
            "part_label": parsed.part_label,
            "quality_options": {k: v["short"] for k, v in
                                QUALITY_META.get(parsed.part_category, QUALITY_META["default"]).items()},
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
        yield ("done", {"query_key": parsed.query_key, "total_offers": 0, "tiers": [], "query_issue": parsed.query_issue})
        return

    offers_by_supplier: dict[str, list[dict[str, Any]]] = {}
    latest_tiers: list[dict[str, Any]] = []
    history_saved_draft = False
    history_saved_final = False
    tasks: list[asyncio.Future[SupplierFetchResult]] = []

    def _offer_count() -> int:
        # Match the inspector after price outliers have been removed.
        return sum(len(tier["offers"]) for tier in latest_tiers)

    def _persist_history(*, final: bool) -> None:
        if snapshot:
            return
        best_client = (
            min((float(t["client_price_ttc"]) for t in latest_tiers if t["quality_tier"] != "a_verifier" and not t.get("unavailable")), default=None)
        )
        try:
            db.record_search_history(
                raw_query=parsed.raw_query,
                query_key=parsed.query_key,
                part_category=parsed.part_category,
                device_model=parsed.device_model,
                offers_count=_offer_count(),
                best_client_price=best_client,
                record_event=final,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("record_search_history(%s) failed: %s", parsed.query_key, exc)

    try:
        suppliers_by_id = {sup["id"]: sup for sup in active_suppliers}
        key = (asyncio.get_running_loop(), db.DB_PATH, parsed.query_key, use_demo)
        # A second tab must not restart suppliers that have already replied to a running search.
        running = any(worker_key[:-2] == key for worker_key in _inflight)
        refresh = force_refresh and key not in _refreshes and not running
        cached, oldest_ts = ({}, None) if refresh else _cached_results(parsed, suppliers_by_id, use_demo, ttl_hours)
        pending = [] if cache_only else [sup for sup in active_suppliers if sup["id"] not in cached]
        cache_info = {
            "from_cache": bool(cached) and not pending,
            "cached_at": oldest_ts,
            "suppliers_cached": list(cached),
            "total_suppliers": len(active_suppliers),
            "mode": "demo" if use_demo else "live",
        }
        if cached:
            offers_by_supplier.update({sid: res.offers for sid, res in cached.items()})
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
            if latest_tiers and pending and not history_saved_draft:
                _persist_history(final=False)
                history_saved_draft = True
            yield (
                "cache_hit",
                {
                    "elapsed_ms": int((time.perf_counter() - t_start) * 1000),
                    **cache_info,
                    "total_offers": _offer_count(),
                    "tiers": cached_tiers,
                },
            )

        first_result_ms = int((time.perf_counter() - t_start) * 1000) if latest_tiers else None
        tasks = _start_fetches(pending, parsed, timeout_sec, use_demo, key, refresh, cached)

        def supplier_update(res, count, from_cache):
            return {
                "supplier_id": res.supplier_id,
                "supplier_name": res.supplier_name,
                "status": res.status,
                "message": res.message,
                "latency_ms": res.latency_ms,
                "source": res.source,
                "from_cache": from_cache,
                "offers_added": len(res.offers),
                "completed_suppliers": count,
                "total_suppliers": len(active_suppliers),
                "elapsed_ms": int((time.perf_counter() - t_start) * 1000),
                "total_offers": _offer_count(),
            }

        for count, res in enumerate(cached.values(), 1):
            # Tiers were already emitted once in cache_hit.
            yield "supplier_update", supplier_update(res, count, True)

        for count, coro in enumerate(asyncio.as_completed(tasks), len(cached) + 1):
            res = await coro
            if res.status == "ok" and res.offers:
                if first_result_ms is None:
                    first_result_ms = int((time.perf_counter() - t_start) * 1000)
                offers_by_supplier[res.supplier_id] = res.offers
                latest_tiers = aggregate_tiers(
                    [o for group in offers_by_supplier.values() for o in group],
                    parsed.part_category, rules, tva_rate=tva_rate,
                    shipping_fee_ht=shipping_fee_ht, warranty_reserve_pct=warranty_reserve_pct,
                    price_trends=price_trends,
                )
                if latest_tiers and not history_saved_draft:
                    _persist_history(final=False)
                    history_saved_draft = True
            yield "supplier_update", {**supplier_update(res, count, False), "tiers": latest_tiers}

        total_elapsed = int((time.perf_counter() - t_start) * 1000)

        # Persist real (non-demo) daily median snapshots into indexed price_history
        verified = [t for t in latest_tiers if t["quality_tier"] != "a_verifier" and not t.get("unavailable")]
        if not snapshot and not use_demo and verified and pending:
            try:
                db.record_price_history(
                    query_key=parsed.query_key,
                    part_category=parsed.part_category,
                    device_model=parsed.device_model,
                    tiers=verified,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("record_price_history(%s) failed: %s", parsed.query_key, exc)

        # Automatic fallback: if live search yielded 0 offers, serve last known indexed median prices
        fallback_history = False
        fallback_recorded_at: float | None = None
        if not latest_tiers and not snapshot and not use_demo:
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
                        supplier_ttc=s.get("median_ttc"),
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
                            "median_supplier_ttc": calc["cost_ttc"],
                            "min_supplier_ttc": s.get("min_ttc") or round(float(s["min_ht"]) * (1 + tva_rate / 100), 2),
                            "max_supplier_ttc": s.get("max_ttc") or round(float(s["max_ht"]) * (1 + tva_rate / 100), 2),
                            "median_supplier_ht": med_ht,
                            "min_supplier_ht": float(s["min_ht"]),
                            "max_supplier_ht": float(s["max_ht"]),
                            "cost_ttc": calc["cost_ttc"],
                            "minimum_price_ttc": calc["minimum_price_ttc"],
                            "rounding_mode": calc["rounding_mode"],
                            "rule_price_ttc": calc["rule_price_ttc"],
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
                finalize_tiers(rebuilt)
                latest_tiers = rebuilt

        _persist_history(final=True)
        history_saved_final = True

        yield (
            "done",
            {
                "elapsed_ms": total_elapsed,
                "first_result_ms": first_result_ms,
                "total_offers": _offer_count(),
                "tiers": latest_tiers,
                **cache_info,
                "completed_suppliers": len(active_suppliers),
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
