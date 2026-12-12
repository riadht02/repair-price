"""Pricing calculation engine: median TTC aggregation -> TTC customer quote with editable rules."""

from __future__ import annotations

import math
import statistics
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from backend.classifier import get_quality_meta
from backend.ipad import IPAD_DISPLAY_PARTS
from backend.product_quality import COMPATIBLE_ENTRY

MIN_REPAIR_TTC = 40.0
TIER_GAP_TTC = 5.0
QUALITY_STEP = 0.20


def money(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def purchase_ttc(ht: float, tva_rate: float) -> float:
    return money(Decimal(str(ht)) * (1 + Decimal(str(tva_rate)) / 100))


def _price_bound(amount: float, mode: str, *, up: bool) -> float:
    """First allowed price at or above a floor, or last price below a ceiling."""
    cents = round(amount * 100)
    if mode == "none":
        return cents / 100
    step = {"nearest_5": 500, "ceil_5": 500, "end_9": 1000}.get(mode, 100)
    offset = 900 if mode == "end_9" else 0
    units = (cents - offset + (step - 1 if up else 0)) // step
    return (units * step + offset) / 100


def _set_price(item: dict[str, Any], price: float) -> None:
    gross = round(price - item["cost_ttc"], 2)
    net = round(gross - item["shipping_ttc"] - item["warranty_reserve_eur"], 2)
    item.update(client_price_ttc=price, margin_ttc=gross, net_margin_ttc=net,
                net_margin_pct=round(net / price * 100, 1) if price else 0.0)


def finalize_tiers(tiers: list[dict[str, Any]]) -> None:
    """Reconcile sorted quotes, preserving purchase medians, margin floors and rounding."""
    priced = [t for t in tiers if t["quality_tier"] != "a_verifier" and not t.get("unavailable")]
    # First use any room above the cheaper grade's minimum. Only then raise the
    # next grade if the gap still cannot be met. No supplier price is changed.
    for i in range(len(priced) - 2, -1, -1):
        tier = priced[i]
        limit = priced[i + 1]["client_price_ttc"] - TIER_GAP_TTC
        if tier["client_price_ttc"] > limit:
            target = _price_bound(limit, tier["rounding_mode"], up=False)
            _set_price(tier, max(tier["minimum_price_ttc"], target))
    for i, tier in enumerate(priced):
        if i:
            floor = priced[i - 1]["client_price_ttc"] + TIER_GAP_TTC
            if tier["client_price_ttc"] < floor:
                _set_price(tier, _price_bound(floor, tier["rounding_mode"], up=True))
        tier["price_adjustment_ttc"] = round(tier["client_price_ttc"] - tier["rule_price_ttc"], 2)
        tier["tier_gap_ttc"] = TIER_GAP_TTC
        tier["quality_weight"] = round(1 + QUALITY_STEP * (tier["rank"] - 1), 2)
        tier["base_badge"] = tier["badge"]
        tier["recommended"] = False

    eligible = [t for t in priced if t["in_stock_count"] > 0 and not t.get("is_history_fallback")
                and t["net_margin_ttc"] >= 0]
    if len(eligible) >= 2:
        # Lowest TTC per weighted quality unit wins. Prefer the better grade on a tie.
        winner = min(eligible, key=lambda t: (round(t["client_price_ttc"] / t["quality_weight"], 6), -t["rank"]))
        winner.update(recommended=True, badge="Recommandé")


def apply_rounding(amount: float, mode: str) -> float:
    """Apply retail shop rounding to a customer TTC price."""
    if mode == "none":
        return round(amount, 2)
    if mode == "nearest_5":
        return float(max(5, int(round(amount / 5.0) * 5)))
    if mode == "ceil_5":
        return float(max(5, int(math.ceil(amount / 5.0) * 5)))
    if mode == "end_9":
        # Round to nearest 10 then subtract 1 (e.g., 42 -> 39, 46 -> 49, 68 -> 69)
        tens = max(1, int(round((amount + 1.0) / 10.0)))
        return float(tens * 10 - 1)
    return float(round(amount))


def select_rule(
    rules: list[dict[str, Any]],
    part_category: str,
    quality_tier: str,
    median_ttc: float,
    tva_rate: float = 20.0,
) -> dict[str, Any]:
    """Convert existing HT brackets to TTC without changing configured margins."""
    ordered = sorted(rules, key=lambda r: (r.get("sort_order", 100), r.get("id", 0)))

    categories = [
        (part_category, quality_tier),
        (part_category, "all"),
    ]
    if part_category in IPAD_DISPLAY_PARTS:
        screen_quality = "premier_prix" if quality_tier == "compatible" else quality_tier
        categories.extend([("ecran", screen_quality), ("ecran", "all")])
    categories.append(("autre", "all"))
    for want_cat, want_qual in categories:
        for rule in ordered:
            if rule["part_category"] == want_cat and rule["quality_tier"] == want_qual:
                if purchase_ttc(rule["min_ht"], tva_rate) <= median_ttc <= purchase_ttc(rule["max_ht"], tva_rate):
                    return rule

    return {
        "id": None,
        "label": "Règle par défaut",
        "part_category": part_category,
        "quality_tier": "all",
        "apply_tva": True,
        "multiplier": 1.0,
        "fixed_labor": 30.0,
        "min_margin_eur": 20.0,
        "rounding_mode": "nearest_5",
    }


def calculate_customer_price(
    supplier_ht: float,
    part_category: str,
    quality_tier: str,
    rules: list[dict[str, Any]],
    tva_rate: float = 20.0,
    shipping_fee_ht: float = 0.0,
    warranty_reserve_pct: float = 0.0,
    *, supplier_ttc: float | None = None,
) -> dict[str, Any]:
    """Compute customer TTC price, gross margin, and real net margin (after shipping & SAV reserve)."""
    cost_ttc = money(supplier_ttc) if supplier_ttc is not None else purchase_ttc(supplier_ht, tva_rate)
    rule = select_rule(rules, part_category, quality_tier, cost_ttc, tva_rate)

    raw_client = cost_ttc * float(rule.get("multiplier", 1.0)) + float(
        rule.get("fixed_labor", 30.0)
    )
    min_floor = cost_ttc + float(rule.get("min_margin_eur", 0.0))
    pre_round = max(raw_client, min_floor)

    mode = str(rule.get("rounding_mode", "nearest_5"))
    rule_price = apply_rounding(pre_round, mode)
    minimum_price = _price_bound(max(MIN_REPAIR_TTC, min_floor), mode, up=True)
    client_price = max(rule_price, minimum_price)

    ship_ht = max(0.0, float(shipping_fee_ht or 0.0))
    shipping_ttc = round(ship_ht * (1.0 + tva_rate / 100.0), 2) if ship_ht > 0 else 0.0
    # Fragile screens carry full warranty/breakage reserve %; smaller parts carry half reserve %
    raw_pct = max(0.0, float(warranty_reserve_pct or 0.0))
    eff_reserve_pct = raw_pct if part_category == "ecran" or part_category in IPAD_DISPLAY_PARTS else round(raw_pct * 0.5, 2)
    warranty_reserve_eur = round(cost_ttc * (eff_reserve_pct / 100.0), 2) if eff_reserve_pct > 0 else 0.0

    result = {
        "supplier_ht": round(supplier_ht, 2),
        "cost_ttc": cost_ttc,
        "rule_price_ttc": rule_price,
        "minimum_price_ttc": minimum_price,
        "shipping_ttc": shipping_ttc,
        "warranty_reserve_eur": warranty_reserve_eur,
        "warranty_reserve_pct": eff_reserve_pct,
        "tva_rate": tva_rate,
        "rule_id": rule.get("id"),
        "rule_label": rule.get("label", "Règle par défaut"),
        "rounding_mode": mode,
    }
    _set_price(result, client_price)
    return result


def compute_price_trend(
    current_median_ht: float,
    baseline: dict[str, Any] | None,
    current_ttc: float | None = None,
    tva_rate: float = 20.0,
) -> dict[str, Any] | None:
    """Compare current median TTC against 30-day historical baseline to produce a price variation alert."""
    if not baseline:
        return None
    base_ht = float(baseline.get("baseline_ht") or 0.0)
    if base_ht <= 0:
        return None
    delta_ht = round(current_median_ht - base_ht, 2)
    base_ttc = baseline.get("baseline_ttc") or purchase_ttc(base_ht, tva_rate)
    delta_ttc = money((current_ttc or purchase_ttc(current_median_ht, tva_rate)) - base_ttc)
    delta_pct = round(delta_ttc / base_ttc * 100.0, 1)

    if delta_pct <= -5.0 and abs(delta_ttc) >= purchase_ttc(0.8, tva_rate):
        direction = "down"
        alert = True
    elif delta_pct >= 5.0 and abs(delta_ttc) >= purchase_ttc(0.8, tva_rate):
        direction = "up"
        alert = True
    else:
        direction = "flat"
        alert = False

    return {
        "baseline_ttc": base_ttc,
        "delta_ttc": delta_ttc,
        "baseline_ht": round(base_ht, 2),
        "baseline_day": str(baseline.get("baseline_day") or ""),
        "delta_ht": delta_ht,
        "delta_pct": delta_pct,
        "direction": direction,
        "alert": alert,
        "days": int(baseline.get("days") or 30),
    }


def aggregate_tiers(
    offers: list[dict[str, Any]],
    part_category: str,
    rules: list[dict[str, Any]],
    tva_rate: float = 20.0,
    shipping_fee_ht: float = 0.0,
    warranty_reserve_pct: float = 0.0,
    price_trends: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Group raw supplier offers by quality tier, compute median HT, real net margin, and price alerts."""
    from backend.classifier import (
        classify_part_brand,
        extract_part_metadata,
        extract_part_specs,
        has_compatible_frame,
        is_plausible_part_price,
    )

    grouped: dict[str, list[dict[str, Any]]] = {}
    for offer in offers:
        if not is_plausible_part_price(offer.get("price_ht"), part_category):
            continue
        title_str = str(offer.get("product_title") or "")
        brand_label, brand_known = classify_part_brand(title_str)
        _b, p_ref = extract_part_metadata(
            title_str,
            str(offer.get("sku") or ""),
            str(offer.get("product_url") or ""),
        )
        p_specs = extract_part_specs(title_str)
        frame = offer.get("quality_info", {}).get("facts", {}).get("frame") == "compatible"
        if frame and not has_compatible_frame(title_str):
            p_specs = " · ".join(filter(None, (p_specs, "Châssis compatible")))
        if part_category == "ecran" and offer["quality_tier"] == "original" and (frame or has_compatible_frame(title_str)):
            brand_label, brand_known = "Dalle d’origine", True
        offer = {
            **offer,
            "price_ttc": money(offer["price_ttc"]) if offer.get("price_ttc") is not None
                         else purchase_ttc(offer["price_ht"], tva_rate),
            "part_brand": brand_label,
            "part_brand_known": brand_known,
            "part_specs": p_specs,
            "part_ref": offer.get("part_ref") or p_ref,
        }
        tier = offer["quality_tier"]
        grouped.setdefault(tier, []).append(offer)

    tiers_out: list[dict[str, Any]] = []
    for tier_key, tier_offers in grouped.items():
        sorted_offers = sorted(tier_offers, key=lambda o: o["price_ttc"])
        stocked = [o for o in sorted_offers if o.get("in_stock", True)]
        # Out-of-stock listings cannot move the outlier threshold or a quote.
        if len(stocked) >= 3:
            raw_med = statistics.median(o["price_ttc"] for o in stocked)
            if raw_med >= purchase_ttc(25.0, tva_rate):
                sorted_offers = [o for o in sorted_offers
                                 if not o.get("in_stock", True) or o["price_ttc"] >= raw_med * 0.28]

        per_supplier_best = {}
        for o in sorted_offers:
            if o.get("in_stock", True):
                per_supplier_best.setdefault(o["supplier_id"], o)

        reps = list(per_supplier_best.values())
        values = [o["price_ttc"] for o in reps]
        median_ttc = money(statistics.median(round(x * 100) for x in values) / 100) if reps else None
        # Retain HT fields for older API consumers and the historical data.
        ht_values = [float(o["price_ht"]) for o in reps]
        median_ht = money(statistics.median(ht_values)) if reps else None
        calc = calculate_customer_price(
            supplier_ht=median_ht,
            supplier_ttc=median_ttc,
            part_category=part_category,
            quality_tier=tier_key,
            rules=rules,
            tva_rate=tva_rate,
            shipping_fee_ht=shipping_fee_ht,
            warranty_reserve_pct=warranty_reserve_pct,
        ) if reps else {}
        meta = get_quality_meta(part_category, tier_key)
        if part_category == "ecran" and tier_key == "premier_prix" and any(
            o.get("quality_info", {}).get("unspecified_panel") for o in sorted_offers
        ):
            meta = {**meta, **COMPATIBLE_ENTRY}
        if part_category == "ecran" and tier_key == "original" and any(
            has_compatible_frame(o["product_title"]) or o.get("quality_info", {}).get("facts", {}).get("frame") == "compatible"
            for o in sorted_offers
        ):
            meta = {
                **meta,
                "label": "Écran avec dalle d’origine neuve",
                "short": "Dalle d’origine neuve",
                "badge": "Dalle d’origine",
                "description": "Dalle d’origine neuve. Certaines offres incluent un châssis compatible.",
            }
        in_stock_count = sum(1 for o in sorted_offers if o.get("in_stock", True))

        # Build deduplicated brand summary for quick display directly on the tier card
        brand_counts: dict[str, dict[str, Any]] = {}
        for o in sorted_offers:
            b_name = str(o.get("part_brand") or "Non précisée")
            b_known = bool(o.get("part_brand_known", False))
            if b_name not in brand_counts:
                brand_counts[b_name] = {"name": b_name, "known": b_known, "count": 0}
            brand_counts[b_name]["count"] += 1
        brands_summary = sorted(
            brand_counts.values(),
            key=lambda x: (not x["known"], -x["count"], x["name"]),
        )

        trend = compute_price_trend(median_ht, (price_trends or {}).get(tier_key), median_ttc, tva_rate) if reps else None

        tiers_out.append(
            {
                "quality_tier": tier_key,
                "label": meta["label"],
                "short_label": meta["short"],
                "badge": meta["badge"],
                "description": meta["description"],
                "rank": meta["rank"],
                "median_supplier_ht": median_ht,
                "min_supplier_ht": min(ht_values, default=None),
                "max_supplier_ht": max(ht_values, default=None),
                "median_supplier_ttc": median_ttc,
                "min_supplier_ttc": min(values, default=None),
                "max_supplier_ttc": max(values, default=None),
                "unavailable": not reps,
                "recommended": False,
                "client_price_ttc": None,
                "cost_ttc": None,
                **calc,
                "price_trend": trend,
                "supplier_count": len({o["supplier_id"] for o in sorted_offers}),
                "in_stock_supplier_count": len(reps),
                "offer_count": len(sorted_offers),
                "in_stock_count": in_stock_count,
                "brands": brands_summary,
                "offers": sorted_offers,
            }
        )

    tiers_out.sort(key=lambda t: (int(t["rank"]), float(t["client_price_ttc"] or 0)))
    finalize_tiers(tiers_out)
    return tiers_out
