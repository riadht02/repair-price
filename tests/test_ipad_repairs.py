import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend import db
from backend.classifier import parse_query, title_matches_query
from backend.main import api_multi_part_stream
from backend.model_codes import resolve_model_code
from backend.pricing import calculate_customer_price, select_rule
from backend.search_engine import stream_search_events
from backend.suppliers.connector import build_candidate_urls


LCD_10_11 = "LCD iPad 10/11e Gen (2022/2025) (BOLT)"
TOUCH_10_11 = 'Vitre tactile iPad 10.9" (10e Gen.) 2022 / (11e Gen.) 2025 Origine'
AIR_ASSEMBLY = "Ecran Complet iPad Air 4/Air 5 (WiFi/Cellulaire)"


class IpadRepairTests(unittest.TestCase):
    def test_ipad_display_parts_do_not_mix(self):
        cases = [
            ("écran iPad 10 (2022)", "dalle_ipad", LCD_10_11, TOUCH_10_11),
            ("vitre tactile iPad A16", "vitre_tactile", TOUCH_10_11, LCD_10_11),
            ("écran iPad Air 5", "bloc_ipad", AIR_ASSEMBLY, "Vitre tactile iPad Air 5"),
            ("dalle LCD iPad 9", "dalle_ipad", 'Ecran iPad 10.2" (iPad 7e/8e/9e) LCD Afficheur', LCD_10_11),
            ("bloc écran complet iPad 10", "bloc_ipad", "Kit LCD + vitre tactile iPad 10", LCD_10_11),
        ]
        for query, part, matching, unrelated in cases:
            with self.subTest(query=query):
                parsed = parse_query(query)
                self.assertEqual(parsed.part_category, part)
                self.assertTrue(title_matches_query(matching, parsed))
                self.assertFalse(title_matches_query(unrelated, parsed))
                self.assertFalse(title_matches_query(f"Adhésif pour {matching}", parsed))

    def test_generation_size_and_cellular_variant_are_checked(self):
        pro = parse_query("écran iPad Pro 11 (2022)")
        self.assertTrue(title_matches_query("Écran complet iPad Pro 11 4e (2022)", pro))
        self.assertFalse(title_matches_query("Écran complet iPad Pro 12.9 (2022)", pro))
        self.assertFalse(title_matches_query("Écran complet iPad Pro 11 (M4)", pro))
        only_cellular = "Ecran Complet iPad Air 4/5 Gen (Cellular) (ReLife)"
        self.assertTrue(title_matches_query(only_cellular, parse_query("écran A2589")))
        self.assertFalse(title_matches_query(only_cellular, parse_query("écran A2588")))
        self.assertFalse(title_matches_query(only_cellular, parse_query("écran iPad Air 5")))
        with_codes = "Ecran iPad Air 4e / 5e Cellular (A2324 / A2325 / A2589 / A2591)"
        self.assertTrue(title_matches_query(with_codes, parse_query("écran A2589")))
        self.assertFalse(title_matches_query(with_codes, parse_query("écran iPad Air 5")))
        self.assertEqual(resolve_model_code("A3354").model, "iPad 11 (A16)")
        self.assertEqual(resolve_model_code("A2925").model, "iPad Pro 13 (M4)")

    def test_ambiguous_ipad_and_laminated_digitizer_require_clarification(self):
        for query in ("écran iPad Pro 11", "écran iPad Air M3", "vitre tactile iPad Air 5"):
            with self.subTest(query=query):
                parsed = parse_query(query)
                self.assertFalse(parsed.has_device_model)
                self.assertTrue(parsed.query_issue)
        self.assertEqual(parse_query("écran iPhone 13").part_category, "ecran")

    def test_ipad_search_and_pricing_use_distinct_categories(self):
        supplier = next(item for item in db.DEFAULT_SUPPLIERS if item["id"] == "lcd_phone")
        touch = parse_query("vitre tactile iPad 10 (2022)")
        lcd = parse_query("écran iPad 10 (2022)")
        self.assertNotEqual(touch.query_key, lcd.query_key)
        urls = build_candidate_urls(supplier, lcd)
        self.assertIn("s=lcd+iPad+10", urls[0])
        self.assertTrue(any("A2696" in url for url in urls))
        public_supplier = next(item for item in db.DEFAULT_SUPPLIERS if item["id"] == "pieces2mobile")
        self.assertTrue(build_candidate_urls(public_supplier, lcd)[0].endswith("/ipad-2022-10-9-10e-gen.html"))
        screen_rule = {"part_category": "ecran", "quality_tier": "all", "min_ht": 0, "max_ht": 500, "fixed_labor": 45}
        touch_rule = {**screen_rule, "part_category": "vitre_tactile", "fixed_labor": 55}
        self.assertEqual(select_rule([screen_rule, touch_rule], touch.part_category, "compatible", 18), touch_rule)
        self.assertEqual(select_rule([screen_rule, touch_rule], lcd.part_category, "compatible", 60), screen_rule)
        self.assertEqual(calculate_customer_price(18, touch.part_category, "compatible", [touch_rule],
                                                   warranty_reserve_pct=5)["warranty_reserve_pct"], 5)

    def test_live_quote_from_imported_catalog_filters_each_ipad_part(self):
        async def quote(query):
            async for event in stream_search_events(query, force_refresh=True, mode="live"):
                if event.startswith("event: done\n"):
                    return json.loads(event.split("\ndata: ", 1)[1])

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            with patch.multiple(db, DATA_DIR=path, SESSIONS_DIR=path / "sessions", DB_PATH=path / "shop.db"):
                db.init_db()
                with db.get_conn() as conn:
                    conn.execute("UPDATE suppliers SET enabled = id = 'lcd_phone'")
                db.replace_catalog_items("lcd_phone", [
                    {"product_title": LCD_10_11, "price_ht": 65, "in_stock": True},
                    {"product_title": TOUCH_10_11, "price_ht": 19, "in_stock": True},
                    {"product_title": AIR_ASSEMBLY, "price_ht": 95, "in_stock": True},
                ])
                for query, expected_ht in [("écran iPad A16", 65), ("vitre tactile iPad 10", 19), ("écran iPad Air 5", 95)]:
                    with self.subTest(query=query):
                        result = asyncio.run(quote(query))
                        self.assertEqual(result["total_offers"], 1)
                        self.assertEqual(result["tiers"][0]["median_supplier_ht"], expected_ht)
                        self.assertGreater(result["tiers"][0]["client_price_ttc"], expected_ht)

    def test_multipart_quote_lists_applicable_ipad_repairs(self):
        async def categories(model):
            response = await api_multi_part_stream(model, refresh=False, mode="demo")
            events = response.body_iterator
            try:
                data = json.loads((await anext(events)).split("\ndata: ", 1)[1])
                return [item["part_category"] for item in data["parts"]]
            finally:
                await events.aclose()

        self.assertEqual(asyncio.run(categories("A2696")), ["vitre_tactile", "dalle_ipad", "batterie", "connecteur"])
        self.assertEqual(asyncio.run(categories("iPad Air 5")), ["bloc_ipad", "batterie", "connecteur"])
        self.assertEqual(asyncio.run(categories("iPhone 13")), ["ecran", "batterie", "connecteur", "vitre_arriere"])
