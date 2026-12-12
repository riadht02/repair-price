"""Regression cases for product evidence, sheet retention and technician decisions."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from backend import db
from backend.classifier import parse_query
from backend.main import QualityValidation, api_validate_quality
from backend.product_quality import DETAIL_TTL, REFERENCE_TTL
from backend.suppliers import connector
from backend.suppliers.parsers import product_details


class ProductQualityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.multiple(db, DATA_DIR=root, SESSIONS_DIR=root / "sessions",
                                         DB_PATH=root / "test.db"))
        db.init_db()
        self.shop = db.get_supplier("mobilax")
        self.query = parse_query("écran Samsung Galaxy S25 Ultra")
        self.title = "Écran Samsung Galaxy S25 Ultra OEM"
        self.heading = f"<h1>{self.title}</h1>"
        self.offer = dict(product_title=self.title, product_url=self.shop["base_url"] + "/ecran-123",
                          supplier_id="mobilax", supplier_name="Mobilax", price_ht=150, in_stock=True,
                          raw_source="live", sku="123")
        self.table = (
            "<table><tr><th>Référence fabricant</th><td>GH82-36387A</td></tr>"
            "<tr><th>Qualité</th><td>Original</td></tr>"
            "<tr><th>Pièce d’origine</th><td>neuve</td></tr></table>"
        )

    def save(self, data, **changes):
        offer = dict(self.offer, **changes)
        db.save_product_details(offer, "ecran", data)
        return offer

    def cached(self):
        return db.get_cached_offers(self.query.query_key)[0]

    async def validate(self, offer, tier):
        info = offer["quality_info"]
        payload = QualityValidation(query=self.query.raw_query, supplier_id="mobilax",
                                    product_id=info["product_id"], version=info["version"], tier=tier)
        with patch("backend.search_engine.fetch_supplier_offers") as fetch:
            result = await api_validate_quality(payload)
            fetch.assert_not_called()
        return result

    async def check(self, offer, body):
        with patch.object(connector, "_sync_http_get", return_value=(200, "text/html", body)) as get:
            await connector._check_ambiguous_offers(self.shop, self.query, [offer], time.perf_counter() + 5)
            return get.call_count

    def test_description_examples(self):
        examples = (
            ("Dalle Samsung originale sur châssis compatible", "original"),
            ("Dalle originale avec vitre remplacée", "original_recond"),
            ("Écran prélevé sur un appareil neuf", "original_recond"),
            ("Qualité identique à l’original", "a_verifier"),
            ("Compatible avec l'écran original", "a_verifier"),
            ("Technologie OLED flexible", "oled_compatible"),
            ("Technologie OLED rigide", "oled_compatible"),
            ("Dalle Incell", "premier_prix"),
            ("Pièce constructeur sous emballage scellé", "original"),
        )
        for phrase, tier in examples:
            with self.subTest(phrase=phrase):
                body = self.heading + f'<div itemprop="description"><p>{phrase}</p></div>'
                data = product_details(body, self.query)
                offer = self.save(data)
                self.assertEqual(offer["quality_tier"], tier)
                self.assertEqual(offer["quality_info"]["source"], "Description de la fiche")
                self.assertEqual(offer["product_title"], self.title)
                self.assertNotIn("description", offer["quality_info"])

    def test_priority_and_scope(self):
        body = self.heading + self.table + "<h2>Description</h2>Technologie OLED flexible"
        body += "<section class='related'>Pièce d’origine reconditionnée</section>"
        data = product_details(body, self.query)
        self.assertNotIn("reconditionnée", data["description"])
        self.assertIsNone(product_details(body, parse_query("écran Galaxy S25 Plus")))
        offer = self.save(data)
        self.assertEqual(offer["quality_tier"], "original")
        self.assertEqual(offer["part_ref"], "GH82-36387A")
        self.assertEqual(offer["quality_info"]["facts"]["condition"], "neuve")
        self.assertEqual(offer["quality_info"]["source"], "Caractéristiques de la fiche")
        self.assertEqual(self.save(data, product_title=self.title + " GH82-99999X")["quality_tier"], "a_verifier")
        other = self.save({"description": "Technologie OLED flexible"}, quality_badge="Service Pack",
                          product_title=self.title + " Service Pack")
        self.assertEqual(other["quality_tier"], "original")
        self.assertEqual(other["quality_info"]["source"], "Badge fournisseur")

    def test_rating_summary_does_not_hide_magento_fields(self):
        body = (self.heading + '<div class="product-reviews-summary"><div class="reviews-actions">'
                '1 Commentaire</div></div><div class="value" itemprop="description">'
                '<p><strong>Type :</strong><span>&nbsp;Origine</span>'
                '<strong>État :</strong><span>Reconditionné</span></p></div>'
                '<section id="reviews">État : neuf</section>')
        data = product_details(body, self.query)
        self.assertEqual(data["grade"], "Original reconditionné")
        self.assertNotIn("Commentaire", data["description"])
        self.assertEqual(self.save(data)["quality_tier"], "original_recond")

    async def test_no_extra_requests_for_clear_offers_and_no_price_heuristic(self):
        for price in (30, 200):
            offer = dict(self.offer, product_title=self.title + " Soft OLED", price_ht=price)
            self.assertEqual(await self.check(offer, self.heading + self.table), 0)
            self.assertEqual(offer["quality_tier"], "oled_compatible")
        conflict = dict(self.offer, product_title=self.title + " Service Pack Incell")
        self.assertEqual(await self.check(conflict, self.heading), 1)
        self.assertEqual(conflict["quality_tier"], "a_verifier")

    async def test_refresh_reuses_details_and_validates_changed_listing(self):
        body = self.heading + self.table
        first = self.offer.copy()
        self.assertEqual(await self.check(first, body), 1)
        db.clear_price_cache()
        second = dict(self.offer, price_ht=160)
        self.assertEqual(await self.check(second, body), 0)
        self.assertEqual(first["quality_info"], second["quality_info"])
        changed = dict(self.offer, product_title=self.title + " Noir")
        self.assertEqual(await self.check(changed, body), 1)
        with db.get_conn() as conn:
            conn.execute("UPDATE product_quality SET checked_at=checked_at-?", (DETAIL_TTL+1,))
        self.assertEqual(await self.check(changed, body), 1)

    def test_reference_outlives_details_and_never_crosses_suppliers(self):
        self.save(product_details(self.heading + self.table, self.query))
        with db.get_conn() as conn:
            conn.execute("UPDATE product_quality SET checked_at=checked_at-?", (DETAIL_TTL+1,))
        offer = self.offer.copy()
        other = dict(offer, supplier_id="utopya")
        db.apply_product_quality([offer, other], "ecran")
        self.assertEqual(offer["part_ref"], "GH82-36387A")
        self.assertIsNone(offer["quality_info"]["checked_at"])
        self.assertNotIn("part_ref", other)
        with db.get_conn() as conn:
            conn.execute("UPDATE product_quality SET reference_at=reference_at-?", (REFERENCE_TTL+1,))
        expired = self.offer.copy()
        db.apply_product_quality([expired], "ecran")
        self.assertNotIn("part_ref", expired)

    async def test_validation_reset_stale_version_and_changed_sheet(self):
        data = {"description": "Technologie OLED flexible"}
        offer = self.save(data)
        db.store_supplier_offers(self.query.query_key, "mobilax", [offer])
        with self.assertRaises(HTTPException):
            await self.validate(offer, "sans_message")
        result = await self.validate(offer, "original")
        self.assertEqual(result["tiers"][0]["quality_tier"], "original")
        self.assertTrue(self.cached()["quality_info"]["manual"])
        with self.assertRaises(HTTPException):
            await self.validate(offer, "premier_prix")
        await self.validate(self.cached(), "")
        self.assertEqual(self.cached()["quality_tier"], "oled_compatible")
        await self.validate(self.cached(), "original")
        self.assertTrue(self.save(data)["quality_info"]["manual"])
        self.assertFalse(self.save(data, price_ht=140, product_title=self.title + " Autre")["quality_info"]["manual"])
        self.save(data)
        await self.validate(self.cached(), "original")
        changed = self.save({"description": "Écran prélevé sur un appareil neuf"})
        self.assertEqual(changed["quality_tier"], "original_recond")
        self.assertFalse(changed["quality_info"]["manual"])
