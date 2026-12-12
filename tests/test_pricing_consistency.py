import unittest

from backend import db
from backend.pricing import aggregate_tiers, calculate_customer_price, finalize_tiers


class PricingConsistencyTests(unittest.TestCase):
    def quote(self, *items, rules=None, shipping=5):
        offers = [
            dict(supplier_id=str(i), supplier_name=str(i), product_title="Écran Redmi 13C",
                 quality_tier=item[0], price_ht=item[1], in_stock=item[2] if len(item) > 2 else True)
            for i, item in enumerate(items)
        ]
        return aggregate_tiers(offers, "ecran", rules or db.DEFAULT_PRICING_RULES,
                               shipping_fee_ht=shipping, warranty_reserve_pct=5)

    def test_redmi_13c_preserves_medians_and_recalculates_all_margins(self):
        tiers = self.quote(("original", 14.50), ("original", 15), ("original_recond", 8.70),
                           ("oled_compatible", 7.94), ("premier_prix", 7.70), ("a_verifier", 95))
        self.assertEqual([t["median_supplier_ht"] for t in tiers[:4]], [7.70, 7.94, 8.70, 14.75])
        self.assertEqual([t["rule_price_ttc"] for t in tiers[:4]], [30, 50, 40, 40])
        self.assertEqual([t["client_price_ttc"] for t in tiers[:4]], [40, 45, 50, 55])
        self.assertEqual([t["net_margin_ttc"] for t in tiers[:4]], [24.30, 28.99, 33.04, 30.41])
        self.assertEqual([t["margin_ttc"] for t in tiers[:4]], [30.76, 35.47, 39.56, 37.30])
        self.assertEqual([t["quality_tier"] for t in tiers if t.get("recommended")], ["original"])
        for tier in tiers[:4]:
            self.assertGreaterEqual(tier["client_price_ttc"], tier["minimum_price_ttc"])
            self.assertEqual(tier["net_margin_pct"], round(tier["net_margin_ttc"] / tier["client_price_ttc"] * 100, 1))

    def test_recommendation_varies_and_ignores_out_of_stock_or_loss(self):
        for entry, oled, original, stock, expected in [
            (7.70, 7.94, 15, True, "original"), (18, 10, 100, True, "oled_compatible"),
            (7.70, 7.94, 100, True, "premier_prix"), (7.70, 15, 100, False, "premier_prix"),
            # A sold-out original no longer discounts the OLED to enforce a price gap.
            (7.70, 7.94, 15, False, "premier_prix"),
        ]:
            with self.subTest(entry=entry, oled=oled, original=original, stock=stock):
                tiers = self.quote(("premier_prix", entry), ("oled_compatible", oled), ("original", original, stock))
                self.assertEqual([t["quality_tier"] for t in tiers if t["badge"] == "Recommandé"], [expected])
        for tiers in (self.quote(("oled_compatible", 7.94)),
                      self.quote(("premier_prix", 7.7), ("oled_compatible", 8), shipping=100)):
            self.assertFalse(any(t["recommended"] for t in tiers))

    def test_stock_only_ttc_and_no_price_for_sold_out_tiers(self):
        offers = [dict(supplier_id=shop, product_title="Écran Redmi Note 17 Pro 5G", price_ht=price, in_stock=stock, quality_tier="original")
                  for shop, price, stock in [("A", 48.99, True), ("A", 59.99, True), ("B", 54.31, False),
                                             ("C", 58.90, True), ("D", 80, True)]]
        offers.append(dict(supplier_id="E", price_ht=200, in_stock=False, quality_tier="premier_prix"))
        sold, current = aggregate_tiers(offers, "ecran", db.DEFAULT_PRICING_RULES)
        self.assertEqual((sold["offer_count"], sold["median_supplier_ttc"], sold["client_price_ttc"]), (1, None, None))
        self.assertFalse(sold["recommended"])
        self.assertEqual((current["supplier_count"], current["in_stock_supplier_count"]), (4, 3))
        self.assertEqual((current["median_supplier_ttc"], current["client_price_ttc"]), (70.68, 95))
        self.assertEqual((current["min_supplier_ttc"], current["max_supplier_ttc"]), (58.79, 96))
        self.assertEqual(current["cost_ttc"], 70.68)
        self.assertEqual(current["offer_count"], 5)

    def test_use_original_ttc_without_round_trip_or_double_tax(self):
        offers = [dict(supplier_id="A", product_title="Écran A", price_ht=20.03, price_ttc=24.03, quality_tier="original"),
                  dict(supplier_id="B", product_title="Écran B", price_ht=20.10, quality_tier="original")]
        t, = aggregate_tiers(offers, "ecran", db.DEFAULT_PRICING_RULES)
        self.assertEqual([o["price_ttc"] for o in t["offers"]], [24.03, 24.12])
        self.assertEqual(t["cost_ttc"], 24.08)

    def test_history_is_coherent_without_recommendation(self):
        tiers = self.quote(("oled_compatible", 7.94), ("original", 14.75))
        for tier in tiers:
            tier.update(is_history_fallback=True, in_stock_count=0, client_price_ttc=tier["rule_price_ttc"],
                        badge=tier["base_badge"])
        finalize_tiers(tiers)
        self.assertEqual([t["client_price_ttc"] for t in tiers], [45, 50])
        self.assertFalse(any(t["recommended"] for t in tiers))

    def test_minimum_and_margin_survive_rounding(self):
        for category in ("ecran", "batterie", "connecteur", "vitre_arriere"):
            result = calculate_customer_price(5, category, "compatible", db.DEFAULT_PRICING_RULES)
            self.assertGreaterEqual(result["client_price_ttc"], 40)
        for mode, expected in [("none", 41.20), ("nearest_5", 45), ("ceil_5", 45), ("end_9", 49)]:
            rule = dict(db.DEFAULT_PRICING_RULES[1], rounding_mode=mode, fixed_labor=0, min_margin_eur=20)
            result = calculate_customer_price(21.20, "ecran", "oled_compatible", [rule], tva_rate=0)
            self.assertEqual(result["client_price_ttc"], expected)
            self.assertGreaterEqual(result["margin_ttc"], 20)

    def test_mixed_rounding_and_missing_grades(self):
        rules = [dict(db.DEFAULT_PRICING_RULES[0], rounding_mode="end_9"),
                 dict(db.DEFAULT_PRICING_RULES[3], rounding_mode="none")]
        tiers = self.quote(("premier_prix", 10), ("original", 15), rules=rules)
        self.assertEqual([t["client_price_ttc"] for t in tiers], [49, 54])
        normal = self.quote(("premier_prix", 15), ("oled_compatible", 25), ("original", 100))
        self.assertEqual([t["client_price_ttc"] for t in normal], [40, 70, 140])
