import asyncio
import csv
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import db
from backend.classifier import parse_query
from backend.search_engine import stream_search_events
from backend.suppliers import connector, snapshots
from tools import audit_supplier_search as audit
from tools import catalog_listing
from tools.catalog_snapshots import capture


class CatalogSnapshots(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.multiple(db, DATA_DIR=self.root, DB_PATH=self.root / "isolated.db",
                                         SESSIONS_DIR=self.root / "sessions"))
        self.enterContext(patch.object(snapshots, "ROOT", self.root))
        db.init_db()
        self.source = self.root / "source.csv"
        self.sid = "lcd_phone"
        self.csv = self.root / "lcd_phone.csv"
        with self.source.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file, delimiter=";")
            writer.writerow(["product_title", "price_ht", "sku", "in_stock", "brand", "supplier_note"])
            for i in range(45):
                writer.writerow(["LCD Galaxy S24+", 26 + i, f"same-{i}", "0", "Samsung", "exact; raw"])
            writer.writerow(["Écran Galaxy S24", "25,45", "base", "oui", "Samsung", "A"])
            writer.writerow(["Screen protector for Galaxy S24", 10, "film", "oui", "Samsung", "B"])
        self.spec = {"source": self.source.name, "expected_rows": 47, "captured_at": 1700000000}

    def test_capture_is_byte_exact_idempotent_and_complete(self):
        with self.assertRaises(ValueError):
            capture(self.root, self.sid, dict(self.spec, expected_rows=999), self.root)
        self.assertFalse(self.csv.exists())
        capture(self.root, self.sid, self.spec, self.root)
        self.assertEqual(self.csv.read_bytes(), self.source.read_bytes())
        self.source.unlink()
        capture(self.root, self.sid, self.spec, self.root)
        self.csv.write_bytes(self.csv.read_bytes() + b"\n")
        with self.assertRaises(ValueError):
            snapshots.search_snapshot(self.root, self.sid, parse_query("écran Galaxy S24"))

    def test_interrupted_listing_resumes_after_last_complete_page(self):
        db.save_session_cookies(self.sid, cookie_header="merchant=sample")
        seed = "https://lcd-phone.com/fr/catalogue"
        def page(sku, link):
            return (200, "text/html", f"""
                <div id="js-product-list"><div class="js-product-miniature" data-id-product="{sku}" data-brand="Apple">
                <article><h5 class="product-name"><a href="/product/{sku}">LCD iPhone 15</a></h5>
                <span class="product-price">22,00 €</span>
                <div class="product-availability"><span class="available">Disponible</span></div></article></div></div>{link}
            """)
        spec = {"listing_urls": [seed], "expected_rows": 2}
        with patch.object(catalog_listing.time, "sleep"), patch.object(
            catalog_listing, "_sync_http_get", side_effect=[page(125, '<a rel="next" href="?page=2"></a>'),
                                                           (401, "text/html", "connexion")]
        ) as first:
            with self.assertRaises(ValueError):
                capture(self.root, self.sid, spec, self.root)
            self.assertEqual(first.call_count, 2)
        self.assertFalse(self.csv.exists())
        with patch.object(catalog_listing, "_sync_http_get", return_value=page(126, "")) as resume:
            capture(self.root, self.sid, spec, self.root)
            self.assertEqual([call.args[0] for call in resume.call_args_list], [seed + "?page=2"])
        with self.csv.open(encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual([r["sku"] for r in rows], ["125", "126"])
        self.assertEqual(json.loads(rows[0]["metadata"])["brand"], "Apple")

    def test_disconnected_stream_uses_historical_stock_even_for_empty_search(self):
        capture(self.root, self.sid, self.spec, self.root)
        shop = db.get_supplier(self.sid)
        async def collect(query):
            return {chunk.splitlines()[0][7:]: json.loads(chunk.splitlines()[1][6:])
                    async for chunk in stream_search_events(query)}
        with patch.object(db, "list_suppliers", return_value=[shop]), patch.object(
            connector, "_fetch_supplier_offers", side_effect=AssertionError("Live supplier called")
        ), patch.object(db, "record_price_history") as history:
            for query, n in [("écran GalaxyS24+", 45), ("écran Galaxy S24", 1), ("écran Galaxy S24 FE", 0)]:
                events = asyncio.run(collect(query))
                update = events["supplier_update"]
                self.assertEqual((update["status"], update["source"], update["offers_added"]),
                                 ("auth_required", "snapshot", n))
                self.assertEqual(update["snapshot_at"], self.spec["captured_at"])
                self.assertEqual(events["done"]["total_offers"], n)
                if n == 45:
                    offer = events["done"]["tiers"][0]["offers"][0]
                    self.assertFalse(offer["in_stock"])
                    self.assertEqual(offer["fetched_at"], self.spec["captured_at"])
            history.assert_not_called()
        self.assertEqual(db.get_cached_offers(parse_query("écran Galaxy S24").query_key), [])

    def test_refused_session_falls_back_but_live_empty_stays_empty(self):
        capture(self.root, self.sid, self.spec, self.root)
        shop = dict(db.get_supplier(self.sid), session_state="active")
        query = parse_query("écran Galaxy S24")
        for state, expected in [("auth_required", "snapshot"), ("empty", "live"), ("ok", "live"), ("blocked", "snapshot")]:
            response = connector.SupplierFetchResult(self.sid, "LCD-Phone", state, "", 1, "live")
            with patch.object(connector, "_fetch_supplier_offers", return_value=response):
                result = asyncio.run(connector.fetch_supplier_offers(shop, query))
            self.assertEqual(result.source, expected)
            self.assertEqual(result.status, state)

    def test_reference_is_independent_and_audit_records_discrepancies(self):
        capture(self.root, self.sid, self.spec, self.root)
        probe = [("écran Galaxy S24", "screen", "Galaxy S24"), ("écran Galaxy S24+", "screen", "Galaxy S24 Plus")]
        with patch.object(audit, "queries", return_value=probe), patch.object(
            socket.socket, "connect", side_effect=AssertionError("Network used in replay")
        ):
            result = audit.audit(self.root, [self.sid], self.root / "run", 1, "fixture")
        self.assertEqual((result["expected"], result["fn"], result["fp"]), (46, 0, 0))
        with patch.object(audit, "queries", return_value=probe), patch.object(
            db, "title_matches_query", return_value=True
        ):
            broken = audit.audit(self.root, [self.sid], self.root / "broken", 2, "broken matcher")
            self.assertGreater(broken["fp"], 0)
            self.assertFalse(broken["passed"])
