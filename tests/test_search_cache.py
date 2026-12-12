import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import db
from backend.classifier import classify_quality, parse_query, screen_offer_title
from backend.main import api_search_snapshot
from backend.pricing import aggregate_tiers
from backend.search_engine import search_events
from backend.suppliers import connector
from backend.suppliers.parsers import screen_detail_quality


class SearchCacheTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.multiple(db, DATA_DIR=root, SESSIONS_DIR=root / "sessions",
                                         DB_PATH=root / "test.db"))
        db.init_db()
        with db.get_conn() as conn:
            conn.execute("UPDATE suppliers SET enabled=id IN ('utopya', 'pieces2mobile')")
        self.query = "écran Galaxy S26 Ultra"
        self.calls = []
        self.enterContext(patch("backend.search_engine.fetch_supplier_offers", self.fetch))

    async def fetch(self, supplier, parsed, *, demo_mode, timeout_sec):
        sid = supplier["id"]
        self.calls.append((sid, demo_mode))
        await asyncio.sleep(0.01)
        source = "demo" if demo_mode else "live"
        offers = []
        if sid == "utopya" and parsed.part_category == "ecran":
            offers.append(dict(supplier_id=sid, supplier_name=supplier["name"],
                               product_title="Écran Galaxy S26 Ultra Service Pack", price_ht=120 + len(self.calls),
                               quality_tier="original", quality_label="Original", raw_source=source, in_stock=True))
        return connector.SupplierFetchResult(sid, supplier["name"], "ok" if offers else "empty",
                                              "", 10, source, offers)

    async def run_query(self, query=None, refresh=False, mode="live"):
        events = [event async for event in search_events(query or self.query, mode=mode, force_refresh=refresh)]
        return events[-1][1]

    async def test_retention_and_manual_refresh_across_endpoints(self):
        self.assertEqual(db.get_settings()["cache_ttl_hours"], "1")
        first = await self.run_query()
        self.assertFalse(first["from_cache"])
        second = await api_search_snapshot("ECRAN SAMSUNG GALAXY S26 ULTRA", mode="live")
        self.assertTrue(second["from_cache"])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(first["tiers"][0]["median_supplier_ht"], second["tiers"][0]["median_supplier_ht"])
        self.assertTrue(all(s["from_cache"] for s in second["suppliers"]))
        fresh = await self.run_query(refresh=True)
        self.assertFalse(fresh["from_cache"])
        self.assertEqual(len(self.calls), 4)
        blocked = await api_search_snapshot(self.query, mode="live", refresh=True)
        self.assertTrue(blocked["from_cache"])
        self.assertEqual(blocked["tiers"][0]["median_supplier_ht"], fresh["tiers"][0]["median_supplier_ht"])
        self.assertEqual(len(self.calls), 4)

    async def test_expiry_per_supplier_no_sliding_and_mode_isolation(self):
        await self.run_query()
        await self.run_query(mode="demo")
        with db.get_conn() as conn:
            conn.execute("UPDATE price_cache SET fetched_at=? WHERE raw_source='live'", (time.time() - 3590,))
        self.assertTrue((await self.run_query())["from_cache"])
        self.assertEqual(len(self.calls), 4)
        with db.get_conn() as conn:
            conn.execute("UPDATE price_cache SET fetched_at=fetched_at-20 WHERE raw_source='live'")
        mixed = await self.run_query()
        self.assertEqual(mixed["suppliers_cached"], ["pieces2mobile"])
        self.assertEqual(self.calls[4:], [("utopya", False)])
        self.assertTrue((await self.run_query(mode="demo"))["from_cache"])
        db.clear_price_cache()
        self.assertFalse((await self.run_query())["from_cache"])
        self.assertEqual(len(self.calls), 7)

    async def test_concurrent_requests_and_empty_search(self):
        query = "batterie iPhone 15 Pro Max"
        await asyncio.gather(self.run_query(query), api_search_snapshot(query, mode="live"))
        self.assertEqual(len(self.calls), 2)
        result = await self.run_query(query)
        self.assertTrue(result["from_cache"])
        self.assertEqual(result["total_offers"], 0)
        self.assertEqual(len(self.calls), 2)
        db.replace_catalog_items("utopya", [])
        await self.run_query(query)
        self.assertEqual(self.calls[2:], [("utopya", False)])
        with db.get_conn() as conn:
            conn.execute("UPDATE search_misses SET checked_at=checked_at-3601")
        await self.run_query(query)
        self.assertEqual(len(self.calls), 5)

    async def test_negative_cache_per_source(self):
        await self.run_query()
        for status, ttl in [("error", 120), ("timeout", 120), ("empty", 900)]:
            for age, expected in [(ttl - 5, True), (ttl + 1, False)]:
                with db.get_conn() as conn:
                    conn.execute("UPDATE search_misses SET checked_at=?, status=?", (time.time() - age, status))
                calls = len(self.calls)
                self.assertEqual((await self.run_query())["from_cache"], expected)
                self.assertEqual(self.calls[calls:], [] if expected else [("pieces2mobile", False)])

    async def test_cross_supplier_reference_live_then_cache(self):
        calls = []
        ref = "5600140036600"
        query = "écran Redmi Note 17 Pro 5G"
        async def fake(shop, parsed, **kwargs):
            sid = shop["id"]
            calls.append((sid, parsed.lookup_ref))
            offers = []
            if sid == "utopya" or parsed.lookup_ref == ref:
                title = "Écran Original Redmi Note 17 Pro" + (" 5G " if sid == "utopya" else " ") + ref
                offers.append(dict(product_title=title, supplier_id=sid, supplier_name=shop["name"], price_ht=80,
                                   price_ttc=96, quality_tier="original", quality_label="Original",
                                   raw_source="live", matched_ref=parsed.lookup_ref))
            return connector.SupplierFetchResult(sid, shop["name"], "ok" if offers else "empty", "", 0, "live", offers)

        with patch("backend.search_engine.fetch_supplier_offers", fake):
            first, second = await asyncio.gather(self.run_query(query), self.run_query(query))
            self.assertEqual((first["total_offers"], second["total_offers"]), (2, 2))
            again = await self.run_query(query)
            self.assertTrue(again["from_cache"])
            self.assertEqual(again["total_offers"], 2)
            self.assertEqual(again["tiers"][0]["median_supplier_ttc"], 96)
            self.assertCountEqual(calls, [("utopya", ""), ("pieces2mobile", ""), ("pieces2mobile", ref)])

    def test_shorter_query_and_exact_reference_safeguards(self):
        from backend.classifier import title_matches_query
        p = parse_query("écran Redmi Note 17 Pro 5G")
        shop = db.get_supplier("pieces2mobile")
        full, short = connector.build_candidate_urls(shop, p)
        self.assertTrue(full.endswith("ecran+redmi+note+17+pro+5g"))
        self.assertTrue(short.endswith("redmi+note+17+pro"))
        ref = "5600140036600"
        self.assertFalse(title_matches_query("Écran Redmi Note 17 Pro " + ref, p))
        p.lookup_ref = ref
        self.assertEqual(connector.build_candidate_urls(shop, p), [full.split("=")[0] + "=" + ref])
        self.assertTrue(title_matches_query("Écran Redmi Note 17 Pro " + ref, p))
        for title in ("Écran Redmi Note 17 Pro Max 5G " + ref, "Écran Redmi Note 17 Pro 4G " + ref,
                      "Écran Redmi Note 17 Pro 5G 5600120036600", "Verre trempé Redmi Note 17 Pro 5G " + ref):
            self.assertFalse(title_matches_query(title, p), title)

    async def test_detail_budget_and_same_site_only(self):
        shop = db.get_supplier("pieces2mobile")
        parsed = parse_query("écran iPhone 15 Pro Max")
        title = "Écran iPhone 15 Pro Max OEM"
        offers = [dict(supplier_id=shop["id"], product_title=title, product_url=url, quality_tier="a_verifier")
                  for url in ["https://other.invalid/ecran"] +
                  [f"{shop['base_url']}/ecran-{i}.html" for i in [1, 1, 2, 3]]]
        body = f"<h1>{title}</h1>Type : Origine État : Reconditionné"
        with patch.object(connector, "_sync_http_get", return_value=(200, "text/html", body)) as get:
            await connector._check_ambiguous_offers(shop, parsed, offers, time.perf_counter() + 5)
        self.assertEqual(get.call_count, 2)
        self.assertEqual([o["quality_tier"] for o in offers],
                         ["a_verifier", "original_recond", "original_recond", "original_recond", "a_verifier"])

    def test_quality_requires_evidence_on_correct_product(self):
        title = "Écran iPhone 14 Pro Max OEM"
        parsed = parse_query("écran iPhone 14 Pro Max")
        page = (f"<h1><span>{title}</span></h1><strong>Type :</strong><span>&nbsp;Origine&nbsp;</span>"
                "<strong>État :</strong><span>Neuf</span><div class='related'>État : Reconditionné</div>")
        self.assertEqual(screen_detail_quality(page, parsed), "Origine neuf")
        self.assertEqual(screen_detail_quality(page, parse_query("écran iPhone 14 Pro")), "")
        self.assertEqual(classify_quality(title, "ecran")[0], "a_verifier")
        self.assertEqual(classify_quality("Écran Samsung Galaxy S26", "ecran")[0], "a_verifier")
        official = screen_offer_title("Écran Samsung Galaxy S26", "", "GH82-38875A")
        self.assertEqual(classify_quality(official, "ecran")[0], "original")
        self.assertEqual(classify_quality("Écran compatible Incell GH82-38875A", "ecran")[0], "premier_prix")

    def test_migration_runs_only_once(self):
        with db.get_conn() as conn:
            conn.execute("PRAGMA user_version=0")
            conn.execute("UPDATE settings SET value='24' WHERE key='cache_ttl_hours'")
        db.init_db()
        self.assertEqual(db.get_settings()["cache_ttl_hours"], "1")
        db.update_settings({"cache_ttl_hours": "24"})
        db.init_db()
        self.assertEqual(db.get_settings()["cache_ttl_hours"], "24")

    def test_mobilax_original_panel_compatible_frame(self):
        parsed = parse_query("écran Samsung Galaxy S25 Ultra")
        title = ("Ecran Tactile Original Assembled avec Châssis Compatible Samsung Galaxy "
                 "S25 Ultra S938 GH82-36387A Gris Titane")
        page = (f"<h1>{title}</h1><table>"
                "<tr><th>Référence fabricant</th><td>GH82-36387A</td></tr>"
                "<tr><th>Qualité</th><td>Original</td></tr>"
                "<tr><th>Pièce d&#39;origine</th><td>neuve</td></tr></table>")
        self.assertEqual(screen_detail_quality(page, parsed), "Origine neuf")
        self.assertEqual(screen_detail_quality(page.replace("neuve", "reconditionnée"), parsed),
                         "Original reconditionné")
        self.assertEqual(classify_quality(title, "ecran")[0], "original")
        self.assertEqual(classify_quality(title.replace("Original Assembled", "Original Pulled"),
                                          "ecran")[0], "original_recond")
        self.assertEqual(classify_quality(title.replace("Original Assembled", "Soft OLED"),
                                          "ecran")[0], "oled_compatible")
        self.assertEqual(classify_quality("Écran compatible Samsung S25 Ultra GH82-36387A",
                                          "ecran")[0], "a_verifier")
        ambiguous = dict(supplier_id="mobilax", product_title=title.replace("Original Assembled", "OEM"),
                         quality_tier="a_verifier")
        connector._apply_product_details(ambiguous, page, parsed)
        self.assertEqual(ambiguous["quality_tier"], "original")

        db.store_supplier_offers(parsed.query_key, "mobilax", [
            dict(product_title=title, supplier_name="Mobilax", sku="46701", price_ht=150,
                 quality_tier="a_verifier", quality_label="À vérifier")
        ])
        offers = db.get_cached_offers(parsed.query_key)
        tier, = aggregate_tiers(offers, "ecran", db.list_pricing_rules(), tva_rate=20)
        self.assertEqual(tier["quality_tier"], "original")
        self.assertNotIn("Service Pack", tier["label"])
        self.assertEqual(tier["offers"][0]["part_ref"], "GH82-36387A")
        self.assertEqual(tier["offers"][0]["part_specs"], "Châssis compatible")
