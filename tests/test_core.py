"""Automated verification suite for STATION M — Devis Rapide."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import urllib3
import uvicorn


class TestRepairPriceCore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        os.environ["REPAIR_PRICE_DATA_DIR"] = self._tmpdir.name
        # Re-bind db paths to isolated temp directory
        from backend import db

        db.DATA_DIR = Path(self._tmpdir.name)
        db.SESSIONS_DIR = db.DATA_DIR / "sessions"
        db.DB_PATH = db.DATA_DIR / "repair_price.db"
        db.init_db()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_query_parsing_and_strict_variant_matching(self) -> None:
        from backend.classifier import parse_query, title_matches_query

        q = parse_query("écran iphone 14 plus")
        self.assertEqual(q.part_category, "ecran")
        self.assertEqual(q.query_key, "ecran:iphone 14 plus")

        # Must match true iPhone 14 Plus screens
        self.assertTrue(title_matches_query("Ecran Complet iPhone 14 Plus - JK FHD INCELL", q))
        self.assertTrue(title_matches_query("Écran iPhone 14 Plus (OLED original) + outils", q))

        # Must REJECT wrong iPhone 14 variants & accessories
        self.assertFalse(title_matches_query("Ecran Complet iPhone 14 - DD SOFT OLED", q))
        self.assertFalse(title_matches_query("Ecran Complet iPhone 14 Pro - Soft OLED", q))
        self.assertFalse(title_matches_query("Ecran Complet iPhone 14 Pro Max - ReLife", q))
        self.assertFalse(title_matches_query("Verre trempé iPhone 14 Plus", q))
        self.assertFalse(title_matches_query("Joint d'étanchéité écran iPhone 14 Plus", q))

        # Samsung Galaxy alias matching
        q_bat = parse_query("batterie samsung s22 ultra")
        self.assertEqual(q_bat.part_category, "batterie")
        self.assertTrue(title_matches_query("Batterie Galaxy S22 Ultra (S908B) Service Pack", q_bat))
        self.assertFalse(title_matches_query("Batterie Galaxy S22 Plus (S906B)", q_bat))
        self.assertFalse(title_matches_query("Cache batterie Samsung Galaxy S22 Ultra", q_bat))

    def test_explicit_shared_supplier_model_lists(self) -> None:
        from backend.classifier import parse_query, title_matches_query

        cases = [
            ("Ecran Complet iPhone 12/12 Pro (ReLife)", "écran", ("iPhone 12", "iPhone 12 Pro"),
             ("iPhone 12 Mini", "iPhone 12 Pro Max")),
            ("Ecran Complete LCD iPhone 12, 12 Pro - ZY INCELL | APPLE", "écran",
             ("iPhone 12", "iPhone 12 Pro"), ("iPhone 13",)),
            ("Batterie iPhone 12 Pro / Apple iPhone 12 (Ti)", "batterie",
             ("iPhone 12", "iPhone 12 Pro"), ("iPhone 12 Mini",)),
            ("Batterie S20 FE/S20 FE 5G/A52/A52S 5G (G780F/G781F/A525F/A526B/A528B)", "batterie",
             ("Galaxy S20 FE", "Galaxy S20 FE 5G", "Galaxy A52", "Galaxy A52s 5G"),
             ("Galaxy S20", "Galaxy A52s 4G")),
            ("Ecran Complet Noir Galaxy A52 4G/5G (A525F/A526B)", "écran",
             ("Galaxy A52 4G", "Galaxy A52 5G"), ("Galaxy A52s 5G",)),
            ("Lentille Caméra iPhone 7/8/SE2/SE3", "caméra",
             ("iPhone 7", "iPhone 8", "iPhone SE 2020 (SE2)", "iPhone SE 2022 (SE3)"), ("iPhone 8 Plus",)),
            ("Écran iPhone 12 Pro / 12 mois de garantie", "écran", ("iPhone 12 Pro",), ("iPhone 12",)),
            ("Écran iPhone 12 / Pro Max", "écran", (), ("iPhone 12", "iPhone 12 Pro")),
            ("Adhésif écran iPhone 12/12 Pro", "écran", (), ("iPhone 12", "iPhone 12 Pro")),
            ("Batterie iPhone 12/12 Pro", "écran", (), ("iPhone 12", "iPhone 12 Pro")),
        ]
        for title, part, listed, excluded in cases:
            for model in (*listed, *excluded):
                with self.subTest(title=title, model=model):
                    self.assertEqual(title_matches_query(title, parse_query(f"{part} {model}")), model in listed)

    def test_supplier_search_returns_shared_screen_for_each_model(self) -> None:
        from unittest.mock import patch

        from backend import db
        from backend.classifier import parse_query
        from backend.suppliers import connector

        title = "Écran Complet iPhone 12/12 Pro Soft OLED"
        products = [
            {"title": title, "price": "29.90", "url": "/products/shared-screen"},
            {"title": "Écran Complet iPhone 12 Mini Soft OLED", "price": "29.90", "url": "/products/mini"},
        ]
        response = (200, "application/json", json.dumps({"products": products}))
        db.save_session_cookies("deshgsm", cookie_header="session=test")
        supplier = db.get_supplier("deshgsm")
        with patch.object(connector, "_sync_http_get", return_value=response):
            for model in ("iPhone 12", "iPhone 12 Pro"):
                with self.subTest(model=model):
                    result = asyncio.run(connector.fetch_supplier_offers(supplier, parse_query(f"écran {model}")))
                    self.assertEqual(result.status, "ok")
                    self.assertEqual([offer["product_title"] for offer in result.offers], [title])

    def test_supplier_search_model_and_part_boundaries(self) -> None:
        from backend.classifier import parse_query, title_matches_query

        cases = [
            ("écran Xiaomi 14", "Écran OLED iPhone 14", False),
            ("écran Xiaomi 14", "Écran Redmi Note 14", False),
            ("écran Xiaomi 14", "Écran Mi 14 Service Pack", True),
            ("écran Samsung Galaxy A15", "Écran Oppo A15", False),
            ("écran Samsung Galaxy A15", "Écran Galaxy A52 / Oppo A15", False),
            ("écran Samsung Galaxy A15", "Écran A15", True),
            ("écran Samsung Galaxy A05s", "Écran Galaxy A05/A05s", True),
            ("écran iPhone 12 Pro Max", "Écran Apple iPhone12ProMax", True),
            ("écran iPhone 12 Pro", "Écran Apple iPhone12ProMax", False),
            ("écran iPhone 12 Pro", "LCD IPHONE 12 / 12PRO FHD INCELL", True),
            ("écran iPhone SE 2020 (SE2)", "LCD iPhone SE2 noir", True),
            ("écran iPhone SE3", "LCD iPhone SE 2022", True),
            ("écran iPhone SE 2020 (SE2)", "LCD iPhone SE3 noir", False),
            ("batterie Galaxy A15 5G", "Batterie Samsung Galaxy A15 4G (A155F) / 5G (A156B)", True),
            ("batterie Galaxy A15 5G", "Batterie Galaxy A15 4G (A155F) / A16 5G", False),
            ("écran Redmi Note 13 Pro 5G", "Écran Redmi Note 13 Pro+ 5G", False),
            ("back cover for iPhone 12", "Cache batterie iPhone 12", True),
            ("batterie iPhone 12", "Battery Cover for iPhone 12", False),
            ("charging port for iPhone 12", "Charging Port Flex for iPhone 12", True),
            ("connecteur iPhone 12", "USB Charging Cable for iPhone 12", False),
            ("connecteur iPhone 12", "Wireless Charging Coil for iPhone 12", False),
            ("écran iPhone 12", "Tempered Glass Screen Protector for iPhone 12", False),
            ("écran iPhone 12", "Display Adhesive for iPhone 12", False),
            ("écran Galaxy A52", "Ecran Complet Galaxy A52 (Sans batterie)", True),
            ("écran iPhone 12", "Écran iPhone 12 Pro / 12 GB", False),
            ("écran iPhone 12 Pro", "Écran iPhone 12 (non compatible avec iPhone 12 Pro)", False),
            ("écran iPhone 12", "Écran iPhone 12 (non compatible avec iPhone 12 Pro)", True),
            ("écran iPhone 12 Pro", "Écran iPhone 12/12 Pro (sauf Pro)", False),
            ("écran iPhone 12 Pro", "Écran iPhone 12/12 Pro (sauf 12 Pro)", False),
            ("écran", "Écran Galaxy A52", False),
            ("écran Apple", "Écran Apple iPhone 12", False),
        ]
        for query, title, expected in cases:
            with self.subTest(query=query, title=title):
                self.assertEqual(title_matches_query(title, parse_query(query)), expected)

    def test_imported_catalog_filters_before_result_limit(self) -> None:
        from unittest.mock import patch

        from backend import db
        from backend.classifier import parse_query
        from backend.suppliers import connector

        noise = [{"product_title": f"Screen protector Galaxy S24+ {i}", "price_ht": 10} for i in range(60)]
        db.replace_catalog_items("utopya", noise + [
            {"product_title": "Écran Galaxy S24+", "price_ht": 2},
            {"product_title": "Écran Galaxy S24+", "price_ht": 45},
            {"product_title": "Écran iPhone 8 / SE2", "price_ht": 25},
        ])
        supplier = db.get_supplier("utopya")
        with patch.object(connector, "_sync_http_get") as http:
            for model, price in (("Galaxy S24 Plus", 45), ("iPhone SE 2020 (SE2)", 25)):
                result = asyncio.run(connector.fetch_supplier_offers(supplier, parse_query(f"écran {model}")))
                self.assertEqual(result.source, "catalog")
                self.assertEqual([offer["price_ht"] for offer in result.offers], [price])
            http.assert_not_called()

    def test_live_search_fallback_uses_eligible_net_price_and_first_success(self) -> None:
        from unittest.mock import patch

        from backend import db
        from backend.classifier import parse_query
        from backend.suppliers import connector

        supplier = db.get_supplier("world_itech")
        query = parse_query("écran iPhone 12 Pro")
        def page(price):
            product = {"title": "Écran iPhone 12/12 Pro", "link": "/shared", "price": price, "reference": "SCR"}
            return 200, "application/json", json.dumps({"results": [product, product]})

        for prices in ((24,), (7, 24)):
            with self.subTest(prices=prices), patch.object(connector, "_sync_http_get", side_effect=[page(p) for p in prices]) as http:
                result = asyncio.run(connector.fetch_supplier_offers(supplier, query))
                self.assertEqual(result.status, "ok")
                self.assertEqual([offer["price_ht"] for offer in result.offers], [20])
                self.assertEqual(http.call_count, len(prices))

    def test_foneday_shortlists_compatible_skus_before_price_and_stock(self) -> None:
        from unittest.mock import patch

        from backend.classifier import parse_query
        from backend.suppliers import connector

        calls = []
        def reply(url, cookie, timeout, *, json_body, extra_headers):
            calls.append(json_body)
            if url == connector.FONEDAY_MEILI_URL:
                hits = [{"sku": "film", "title": "Screen Protector iPhone 12 Pro"}]
                if json_body["q"] == "iphone 12 pro":
                    hits.append({"sku": "screen", "title": "Display iPhone 12/12 Pro"})
                data = {"hits": hits}
            elif url == connector.FONEDAY_PRICE_URL:
                data = {"articlePriceInfos": {"screen": {"price": 28}}}
            else:
                data = {"articleStockInfos": {"screen": {"stock": 2}}}
            return 200, "application/json", json.dumps(data)

        query = parse_query("écran iPhone 12 Pro")
        with patch.object(connector, "_sync_http_post", side_effect=reply):
            status, items, locked, _ = connector._sync_fetch_foneday(
                query.device_model, query.part_category, "XSRF-TOKEN=test", 3, parsed=query,
            )
        self.assertEqual(status, 200)
        self.assertFalse(locked)
        self.assertEqual([p.sku for p in items], ["screen"])
        self.assertEqual([c.get("q") for c in calls[:2]], ["iphone 12 pro display", "iphone 12 pro"])
        self.assertEqual(calls[2:], [{"skus": ["screen"]}, {"skus": ["screen"]}])

    def test_supplier_cache_rechecks_enabled_supplier_and_compatible_part(self) -> None:
        from backend import db
        from backend.search_engine import stream_search_events

        key = "ecran:xiaomi 14"
        for sid, titles in (("utopya", ["Écran Xiaomi 14", "Écran iPhone 14"]), ("sosav", ["Écran Xiaomi 14"])):
            db.store_supplier_offers(key, sid, [
                {"supplier_name": sid, "product_title": t, "price_ht": 30, "quality_tier": "original",
                 "quality_label": "Original", "raw_source": "live"} for t in titles
            ])

        async def first_cache():
            stream = stream_search_events("écran Xiaomi 14", mode="live")
            try:
                await anext(stream)
                event = await anext(stream)
                self.assertTrue(event.startswith("event: cache_hit"))
                return json.loads(event.split("data: ", 1)[1])
            finally:
                await stream.aclose()
        hit = asyncio.run(first_cache())
        self.assertEqual(hit["suppliers_cached"], ["utopya"])
        self.assertEqual(hit["total_offers"], 1)

    def test_configured_html_suppliers_accept_only_the_shared_screen(self) -> None:
        from unittest.mock import patch

        from backend import db
        from backend.classifier import parse_query
        from backend.suppliers import connector

        cards = {
            "magento": '<li class="product-item"><a class="product-item-link" href="/{i}">{title}</a>'
                       '<span class="price" data-price-amount="24">24,00 €</span></li>',
            "prestashop": '<article class="product-miniature"><h3 class="product-title"><a href="/{i}">{title}</a></h3>'
                          '<span class="price" itemprop="price" content="24">24,00 €</span></article>',
            "jensmobiles": '<div class="boite_produit1"><h3 class="bp_designation"><a href="/{i}">{title}</a></h3>'
                           '<div class="bp_prix">24,00 € HT</div></div>',
            "axesspop": '<li class="ax-prod"><a class="ax-prod__name" href="/{i}">{title}</a>'
                        '<div class="ax-prod__price">24,00 € HT</div></li>',
        }
        titles = ["Écran iPhone 12/12Pro", "Écran iPhone 12 Pro Max", "Adhésif écran iPhone 12 Pro"]
        for supplier in db.list_suppliers():
            card = cards.get(supplier["platform"])
            if card is None:
                continue
            with self.subTest(supplier=supplier["id"]):
                if supplier["requires_auth"]:
                    db.save_session_cookies(supplier["id"], cookie_header="session=test")
                page = '<div id="js-product-list">' + "".join(
                    card.format(title=title, i=i) for i, title in enumerate(titles)
                ) + "</div>"
                with patch.object(connector, "_sync_http_get", return_value=(200, "text/html", page)) as http:
                    result = asyncio.run(connector.fetch_supplier_offers(supplier, parse_query("écran iPhone 12 Pro")))
                self.assertEqual(result.status, "ok")
                self.assertEqual([o["product_title"] for o in result.offers], titles[:1])
                self.assertEqual(result.offers[0]["price_ht"], 20 if supplier["price_tax_type"] == "TTC" else 24)
                http.assert_called_once()

    def test_invalid_supplier_prices_do_not_hide_valid_products(self) -> None:
        from backend.suppliers.parsers import parse_euro_price, parse_mobilax_json, parse_shopify_suggest

        for value in ("−15,00 €", "10000", "1e9", "sur devis"):
            self.assertIsNone(parse_euro_price(value), value)
        self.assertEqual(parse_euro_price("1 200,50 € HT"), 1200.5)
        items, _ = parse_mobilax_json(json.dumps({"data": {"products": [
            {"name": "Ecran iPhone 12", "price": "0", "price_ht": "34,50"}
        ]}}), "https://example.test")
        self.assertEqual(items[0].price_ht, 34.5)

        body = {"products": [None, {"title": "Invalid", "price": "inf"}, {"title": "Valid", "price": 28}]}
        products, auth = parse_shopify_suggest(json.dumps(body), "https://example.test")
        self.assertFalse(auth)
        self.assertEqual([p.price_ht for p in products], [None, 28])
        self.assertEqual(parse_shopify_suggest("[]", "https://example.test"), ([], False))

    def test_quality_classification_real_french_supplier_titles(self) -> None:
        from backend.classifier import classify_quality

        cases = [
            ("Ecran Complet iPhone 14 Plus - JK FHD INCELL", "ecran", "premier_prix"),
            ("Ecran iPhone 14 Plus TFT (Prix Bas)", "ecran", "premier_prix"),
            ("Écran LCD iPhone 14 Plus + outils offert", "ecran", "premier_prix"),
            ("Ecran Complet iPhone 14 Plus - DD SOFT OLED", "ecran", "oled_compatible"),
            ("Ecran iPhone 14 Plus KELAI SOFT OLED", "ecran", "oled_compatible"),
            ("Ecran Complet iPhone 14 Plus Soft OLED (BOLT)", "ecran", "oled_compatible"),
            ("ECRAN COMPLET IPHONE 14 PLUS (Original Reconditionne)", "ecran", "original_recond"),
            ("Ecran Complet iPhone 14 Plus (ReLife)", "ecran", "original_recond"),
            ("Ecran Complet iPhone 14 Plus Pulled", "ecran", "original_recond"),
            ("Écran iPhone 14 Plus (OLED original) + outils", "ecran", "original"),
            ("Ecran iPhone 14 Plus Service Pack Apple Officiel", "ecran", "original"),
            ("Batterie Galaxy S22 Ultra ECO Ti Compatible", "batterie", "compatible"),
            ("Batterie iPhone 14 ECO Fix Sans Message", "batterie", "sans_message"),
            ("Batterie Samsung S22 Ultra Service Pack (GH82-27488A)", "batterie", "original"),
        ]
        for title, cat, expected_tier in cases:
            tier, _ = classify_quality(title, cat)
            self.assertEqual(tier, expected_tier, f"Failed for: {title}")

    def test_calibrated_default_pricing_rules(self) -> None:
        from backend import db
        from backend.pricing import calculate_customer_price

        rules = db.list_pricing_rules()

        # Exact iPhone 14 Plus calibration from user requirements:
        # 15€ HT LCD -> 40€ client, 25€ HT OLED -> 70€ client, 100€ HT Original -> 140€ client
        lcd = calculate_customer_price(15.0, "ecran", "premier_prix", rules, tva_rate=20.0)
        self.assertEqual(lcd["client_price_ttc"], 40.0)

        oled = calculate_customer_price(25.0, "ecran", "oled_compatible", rules, tva_rate=20.0)
        self.assertEqual(oled["client_price_ttc"], 70.0)

        orig = calculate_customer_price(100.0, "ecran", "original", rules, tva_rate=20.0)
        self.assertEqual(orig["client_price_ttc"], 140.0)

    def test_parsers_shopify_magento_prestashop(self) -> None:
        from backend.suppliers.parsers import parse_supplier_response

        # Shopify JSON
        shopify_json = json.dumps(
            {
                "resources": {
                    "results": {
                        "products": [
                            {
                                "title": "Ecran Complet iPhone 14 Plus - JK FHD INCELL",
                                "price": "14.50",
                                "url": "/products/jk-14-plus",
                                "available": True,
                            }
                        ]
                    }
                }
            }
        )
        items, auth = parse_supplier_response("shopify", shopify_json, "https://deshgsm.com", "application/json")
        self.assertFalse(auth)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].price_ht, 14.5)

        # Magento B2B login gate detection
        magento_locked = """
        <li class="product-item">
          <a class="product-item-link" href="/ecran-14-plus.html">Ecran Complet iPhone 14 Plus (ReLife)</a>
          <span>S'identifier pour voir le prix</span>
        </li>
        """
        items, auth = parse_supplier_response("magento", magento_locked, "https://www.utopya.fr", "text/html")
        self.assertTrue(auth)

        # PrestaShop HTML
        presta_html = """
        <article class="product-miniature">
          <h3 class="product-title"><a href="/16855-ecran.html">Écran LCD iPhone 14 Plus</a></h3>
          <span class="price" itemprop="price" content="16.20">16,20 €</span>
        </article>
        """
        items, auth = parse_supplier_response("prestashop", presta_html, "https://www.tout-pour-phone.com", "text/html")
        self.assertFalse(auth)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].price_ht, 16.2)

    def test_sse_streaming_and_cache_hit(self) -> None:
        from backend.main import app

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()

        http = urllib3.PoolManager()
        base = f"http://127.0.0.1:{port}"
        try:
            # Wait for server readiness
            for _ in range(40):
                try:
                    r = http.request("GET", f"{base}/api/health", timeout=1.0)
                    if r.status == 200:
                        break
                except Exception:
                    time.sleep(0.05)

            # Verify all 17 suppliers are seeded (9 active by default + 8 additional wholesalers disabled by default)
            sups = json.loads(http.request("GET", f"{base}/api/suppliers").data.decode())
            by_id = {s["id"]: s for s in sups}
            default_active = {
                "deshgsm",
                "utopya",
                "tout_pour_phone",
                "mobilax",
                "lcd_phone",
                "pieces2mobile",
                "jensmobiles",
                "axesspop",
                "france_access",
            }
            default_disabled = {
                "world_itech",
                "sosav",
                "brico_phone",
                "m_electronique",
                "foneday",
                "cpix",
                "horepa",
                "mypart",
            }
            self.assertEqual(set(by_id.keys()), default_active | default_disabled)
            for sid in default_active:
                self.assertTrue(bool(by_id[sid]["enabled"]), f"{sid} should be enabled by default")
            for sid in default_disabled:
                self.assertFalse(bool(by_id[sid]["enabled"]), f"{sid} should be disabled by default")

            # First streaming search (Demo Mode): verify progressive supplier_update events
            def read_sse(url: str) -> list[tuple[str, dict]]:
                resp = http.request("GET", url, preload_content=False, timeout=10.0)
                self.assertEqual(resp.status, 200)
                out: list[tuple[str, dict]] = []
                cur_event = None
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if line.startswith("event: "):
                        cur_event = line.split("event: ", 1)[1].strip()
                    elif line.startswith("data: ") and cur_event:
                        out.append((cur_event, json.loads(line.split("data: ", 1)[1])))
                        cur_event = None
                resp.release_conn()
                return out

            events = read_sse(f"{base}/api/search/stream?q=%C3%A9cran+iphone+14+plus&mode=demo")
            event_names = [e[0] for e in events]
            self.assertEqual(event_names[0], "init")
            self.assertEqual(event_names[-1], "done")
            updates = [e[1] for e in events if e[0] == "supplier_update"]
            self.assertEqual(len(updates), 9)
            # First update arrives with tiers BEFORE all 9 suppliers finish
            self.assertGreater(len(updates[0]["tiers"]), 0)
            self.assertEqual(updates[0]["completed_suppliers"], 1)

            final_tiers = {t["quality_tier"]: t for t in events[-1][1]["tiers"]}
            self.assertEqual(final_tiers["premier_prix"]["client_price_ttc"], 40.0)
            self.assertEqual(final_tiers["oled_compatible"]["client_price_ttc"], 70.0)
            self.assertEqual(final_tiers["original"]["client_price_ttc"], 140.0)

            # Cached responses still emit one status update per supplier for the UI.
            events2 = read_sse(f"{base}/api/search/stream?q=%C3%A9cran+iphone+14+plus&mode=demo")
            names2 = [e[0] for e in events2]
            self.assertIn("cache_hit", names2)
            self.assertLess(names2.index("cache_hit"), names2.index("supplier_update"))
            self.assertTrue(events2[-1][1]["from_cache"])
            self.assertTrue(all(d["from_cache"] for ev, d in events2 if ev == "supplier_update"))

            # CSV catalog import + instant catalog lookup
            csv_body = "titre;prix_ht;stock\nEcran Complet iPhone 14 Plus JK Incell;14.00;oui\n"
            res_csv = http.request(
                "POST",
                f"{base}/api/suppliers/deshgsm/catalog-csv",
                body=json.dumps({"csv_text": csv_body}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(res_csv.status, 200)
            self.assertEqual(json.loads(res_csv.data.decode())["imported"], 1)

            # Session status transitions (zero-lie live check): a refused first import leaves the supplier disconnected; accepted import connects it
            from unittest.mock import patch
            from backend.suppliers import auth

            sups_before = {
                s["id"]: s for s in json.loads(http.request("GET", f"{base}/api/suppliers").data.decode())
            }
            self.assertEqual(sups_before["utopya"]["session_state"], "disconnected")

            with patch.object(
                auth,
                "_sync_http_get",
                return_value=(401, "text/html", "<html>Connectez-vous pour voir les prix</html>"),
            ):
                save_bad = http.request(
                    "POST",
                    f"{base}/api/suppliers/utopya/session",
                    body=json.dumps({"cookie_header": "PHPSESSID=bad123; form_key=abc"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
            self.assertEqual(save_bad.status, 200)
            bad_json = json.loads(save_bad.data.decode())
            self.assertFalse(bad_json["active"])
            self.assertEqual(bad_json["session_state"], "expired")

            sups_bad = {
                s["id"]: s for s in json.loads(http.request("GET", f"{base}/api/suppliers").data.decode())
            }
            self.assertEqual(sups_bad["utopya"]["session_state"], "disconnected")
            self.assertFalse(bad_json["saved"])

            with patch.object(
                auth,
                "_sync_http_get",
                return_value=(
                    200,
                    "text/html",
                    '<li class="product-item"><a class="product-item-link" href="/ecran-iphone-14">Ecran iPhone 14</a><span class="price">42,50 €</span></li>',
                ),
            ):
                save_res = http.request(
                    "POST",
                    f"{base}/api/suppliers/utopya/session",
                    body=json.dumps({"cookie_header": "PHPSESSID=test123; form_key=abc"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
            self.assertEqual(save_res.status, 200)
            ok_json = json.loads(save_res.data.decode())
            self.assertTrue(ok_json["active"])
            self.assertEqual(ok_json["session_state"], "active")

            sups_after = {
                s["id"]: s for s in json.loads(http.request("GET", f"{base}/api/suppliers").data.decode())
            }
            self.assertEqual(sups_after["utopya"]["session_state"], "active")

            del_res = http.request("DELETE", f"{base}/api/suppliers/utopya/session")
            self.assertEqual(del_res.status, 200)
            self.assertEqual(json.loads(del_res.data.decode())["session_state"], "disconnected")
        finally:
            server.should_exit = True
            thread.join(timeout=3.0)

    def test_direct_password_login_is_retired(self) -> None:
        from backend.main import api_login_credentials
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as rejection:
            asyncio.run(api_login_credentials("utopya"))
        self.assertEqual(rejection.exception.status_code, 410)

    def test_new_suppliers_parsers_and_url_templates(self) -> None:
        from backend import db
        from backend.classifier import parse_query
        from backend.suppliers.connector import build_candidate_urls
        from backend.suppliers.parsers import parse_supplier_response

        # 1. Jen's Mobiles: login-gated HTML & authenticated HTML
        jens_locked = """
        <div class="boite_produit1">
          <h3 class="bp_designation"><a href="/dhtml/fiche_produit.php?id=12">Ecran iPhone 14 Plus HARD OLED</a></h3>
          <div class="bp_prix">Prix : Veuillez vous connecter</div>
        </div>
        """
        items, auth = parse_supplier_response("jensmobiles", jens_locked, "https://www.jensmobiles.fr", "text/html")
        self.assertTrue(auth)
        self.assertEqual(len(items), 1)
        self.assertIsNone(items[0].price_ht)

        jens_auth = """
        <div class="boite_produit1">
          <h3 class="bp_designation"><a href="/dhtml/fiche_produit.php?id=12">Ecran iPhone 14 Plus HARD OLED</a></h3>
          <div class="bp_prix">24,50 € HT</div>
        </div>
        """
        items, auth = parse_supplier_response("jensmobiles", jens_auth, "https://www.jensmobiles.fr", "text/html")
        self.assertFalse(auth)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].price_ht, 24.5)
        self.assertEqual(items[0].url, "https://www.jensmobiles.fr/dhtml/fiche_produit.php?id=12")

        # 2. AxessPOP: login-gated HTML, authenticated HTML & {model_only} URL template
        axess_locked = """
        <ul class="ax-products">
          <li class="ax-prod">
            <a class="ax-prod__name" href="/4522-iphone-14-plus/ecran-1.html">LCD + VITRE TACTILE IPHONE 14 PLUS INCELL</a>
            <div class="ax-prod__price">Connectez-vous pour voir le prix</div>
          </li>
        </ul>
        """
        items, auth = parse_supplier_response("axesspop", axess_locked, "https://www.axesspop.com", "text/html")
        self.assertTrue(auth)
        self.assertEqual(len(items), 1)
        self.assertIsNone(items[0].price_ht)

        axess_auth = """
        <ul class="ax-products">
          <li class="ax-prod">
            <a class="ax-prod__name" href="/4522-iphone-14-plus/ecran-1.html">LCD + VITRE TACTILE IPHONE 14 PLUS SOFT OLED</a>
            <div class="ax-prod__price">25,00 € HT</div>
          </li>
        </ul>
        """
        items, auth = parse_supplier_response("axesspop", axess_auth, "https://www.axesspop.com", "text/html")
        self.assertFalse(auth)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].price_ht, 25.0)

        axess_sup = next(s for s in db.list_suppliers() if s["id"] == "axesspop")
        q = parse_query("écran iphone 14 plus")
        urls = build_candidate_urls(axess_sup, q)
        self.assertIn("search_query=iphone+14+plus", urls[0])
        self.assertNotIn("ecran", urls[0])

        # 3. France Access (PrestaShop): must scope to #js-product-list and ignore mega-menu widgets
        france_html = """
        <header>
          <article class="product-miniature">
            <h3 class="product-title"><a href="/menu-promo.html">Promo Menu iPhone 14 Plus</a></h3>
            <span class="price">9,99 €</span>
          </article>
        </header>
        <div id="js-product-list">
          <article class="product-miniature">
            <h3 class="product-title"><a href="/ecran-14-plus-jk.html">LCD iPhone 14 plus Incell JK</a></h3>
            <span class="price" itemprop="price" content="23.28">23,28 €</span>
          </article>
        </div>
        """
        items, auth = parse_supplier_response("prestashop", france_html, "https://france-access.fr", "text/html")
        self.assertFalse(auth)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "LCD iPhone 14 plus Incell JK")
        self.assertEqual(items[0].price_ht, 23.28)

        # 4. Exact live DeshGSM HTML: href BEFORE class + data-product-available="false"
        desh_live_html = """
        <article class="premium-product-card" data-product-handle="ecran-iphone-11-jk-incell" data-product-available="false">
          <a href="/products/ecran-iphone-11-jk-incell" class="premium-product-card__link">
            <h3 class="premium-product-card__title">Ecran LCD iPhone 11 - JK FHD INCELL</h3>
          </a>
          <span class="price">10,00 €</span>
        </article>
        """
        items, auth = parse_supplier_response("shopify", desh_live_html, "https://deshgsm.com", "text/html")
        self.assertFalse(auth)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://deshgsm.com/products/ecran-iphone-11-jk-incell")
        self.assertEqual(items[0].price_ht, 10.0)
        self.assertFalse(items[0].in_stock)

        # 5. Exact live Pieces2Mobile HTML: nested product-item-info/photo/details must NOT split the card
        p2m_live_html = """
        <li class="item product product-item nth-child-2np1">
          <div class="product-item-info type13">
            <div class="product photo product-item-photo">
              <a href="https://www.pieces2mobile.com/ecran-iphone-11-incell-standard.html">img</a>
            </div>
            <div class="product details product-item-details">
              <strong class="product name product-item-name">
                <a class="product-item-link" href="https://www.pieces2mobile.com/ecran-iphone-11-incell-standard.html">Écran iPhone 11 (Incell) Standard</a>
              </strong>
              <span data-price-amount="12.000001" class="price-wrapper"><span class="price">12,00&nbsp;€</span></span>
              <span class="ttc-price"><span class="price">TTC</span></span>
            </div>
          </div>
        </li>
        """
        items, auth = parse_supplier_response("magento", p2m_live_html, "https://www.pieces2mobile.com", "text/html")
        self.assertFalse(auth)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Écran iPhone 11 (Incell) Standard")
        self.assertEqual(items[0].url, "https://www.pieces2mobile.com/ecran-iphone-11-incell-standard.html")
        self.assertEqual(items[0].price_ht, 12.0)

        # 6. Utopya/Magento stock regression: script/footer 'rupture' must NOT mark an available product out-of-stock
        utopya_stock_html = """
        <div class="product-item">
          <a class="product-item-link" href="/ecran-iphone-11-spark.html">Ecran Complet iPhone 11 (LTPS) (SPARK)</a>
          <span data-price-amount="11.94" class="price">11,94 €</span>
          <button type="submit" class="action tocart primary">Ajouter au panier</button>
          <script>var msg = {"outOfStock": "Rupture de stock"};</script>
        </div>
        <footer>En cas de rupture de stock, contactez le support.</footer>
        """
        items, auth = parse_supplier_response("magento", utopya_stock_html, "https://www.utopya.fr", "text/html")
        self.assertFalse(auth)
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].in_stock)

        utopya_oos_html = """
        <div class="product-item">
          <a class="product-item-link" href="/ecran-iphone-11-oos.html">Ecran Complet iPhone 11 (ReLife)</a>
          <span data-price-amount="17.25" class="price">17,25 €</span>
          <div class="stock unavailable"><span>Rupture de stock</span></div>
        </div>
        """
        items, auth = parse_supplier_response("magento", utopya_oos_html, "https://www.utopya.fr", "text/html")
        self.assertFalse(auth)
        self.assertEqual(len(items), 1)
        self.assertFalse(items[0].in_stock)

        # 7. Mobilax apiv2 JSON API parsing + JWT Bearer extraction (with synthetic test JWT)
        mobilax_json = json.dumps(
            {
                "data": {
                    "products": [
                        {
                            "id": 7881,
                            "name": "Ecran Tactile Incell FHD LTPS Apple iPhone 11 (IC Removable) Noir",
                            "price": "11.50",
                            "quantity": 42,
                            "url": "ecran-tactile-incell-fhd-ltps-apple-iphone-11-ic-removable-noir",
                        },
                        {
                            "id": 7882,
                            "name": "Ecran Tactile Soft Oled Apple iPhone 11 Noir",
                            "price": "19.99",
                            "quantity": 0,
                            "url": "ecran-tactile-soft-oled-apple-iphone-11-noir",
                        },
                    ]
                }
            }
        )
        items, auth = parse_supplier_response("mobilax", mobilax_json, "https://www.mobilax.fr", "application/json")
        self.assertFalse(auth)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].price_ht, 11.5)
        self.assertTrue(items[0].in_stock)
        self.assertEqual(
            items[0].url,
            "https://www.mobilax.fr/ecran-tactile-incell-fhd-ltps-apple-iphone-11-ic-removable-noir",
        )
        self.assertFalse(items[1].in_stock)

        import base64

        hdr = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
        pay = base64.urlsafe_b64encode(
            json.dumps({"id": 99999, "exp": int(time.time()) + 1800}).encode()
        ).decode().rstrip("=")
        fake_jwt = f"{hdr}.{pay}.testsignature123456"
        db.save_session_cookies("mobilax", cookie_header=f"Bearer {fake_jwt}")
        info = db.get_session_bearer_info("mobilax")
        self.assertEqual(info.get("customer_id"), 99999)
        self.assertFalse(info.get("expired"))
        self.assertTrue(db.has_saved_session("mobilax"))

    def test_real_live_captured_supplier_results(self) -> None:
        """Regression test using exact raw titles captured live across DeshGSM, Utopya, Mobilax & the 4 new suppliers."""
        from backend.classifier import classify_quality, parse_query, title_matches_query

        q = parse_query("écran iphone 14 plus")

        # 1. Exact first 10 raw results returned by DeshGSM /search?q=ecran+iphone+14+plus
        deshgsm_raw = [
            ("Ecran Complet iPhone 17 Pro (Original)  | APPLE", False, None),
            ("Ecran Complet iPhone 16 Plus | APPLE - (Original Reconditionne)", False, None),
            ("ECRAN COMPLET IPHONE 14 PLUS (Original Reconditionne)", True, "original_recond"),
            ("Ecran Complet iPhone 14 Plus - DD SOFT OLED | avec IC (FORMAT ORIGINAL)", True, "oled_compatible"),
            ("Ecran Complet iPhone 14 Plus - SOFT OLED | KELAI", True, "oled_compatible"),
            ("Ecran Complet iPhone 16 Plus - FHD INCELL | iBright", False, None),
            ("Vitre Arriere sans MagSafe - iPhone 14 Plus | ROUGE (Original Demonte) - Grade A", False, None),
            ("Ecran Complet iPhone 14 PRO MAX - JK FHD INCELL | APPLE", False, None),
            ("Ecran Complet iPhone 14 Plus - INCELL | DESH MARQUE", True, "premier_prix"),
            ("Ecran Complet iPhone 14 Pro Max - FHD INCELL | iBright", False, None),
        ]
        for title, should_match, expected_tier in deshgsm_raw:
            matched = title_matches_query(title, q)
            self.assertEqual(matched, should_match, f"DeshGSM match failed for: {title}")
            if should_match and expected_tier:
                tier, _ = classify_quality(title, q.part_category)
                self.assertEqual(tier, expected_tier, f"DeshGSM tier failed for: {title}")

        # 2. Exact all 9 raw results returned by Utopya /catalogsearch/result/?q=ecran+iphone+14+plus
        utopya_raw = [
            ("JCID V1SE Plaquette Ecran True Tone iPhone 12- 14 Plus", False, None),
            ("Adhésif Ecran iPhone 14 Plus (Boite de 50)", False, None),
            ("Ecran Complet iPhone 14 Plus (LTPS) (SPARK)", True, "premier_prix"),
            ("Ecran Complet iPhone 14 Plus (Soft OLED) (Prime)", True, "oled_compatible"),
            ("Ecran Complet iPhone 14 Plus (LTPS) (Prime)", True, "premier_prix"),
            ("Ecran Complet iPhone 14 Plus (Service Pack)", True, "original"),
            ("Ecran Complet iPhone 14 Plus (Alcalian)", True, "oled_compatible"),
            ("Ecran Complet iPhone 14 Plus (ReLife)", True, "original_recond"),
            ("Ecran Complet iPhone 14 Plus (Soft OLED) (BOLT)", True, "oled_compatible"),
        ]
        for title, should_match, expected_tier in utopya_raw:
            matched = title_matches_query(title, q)
            self.assertEqual(matched, should_match, f"Utopya match failed for: {title}")
            if should_match and expected_tier:
                tier, _ = classify_quality(title, q.part_category)
                self.assertEqual(tier, expected_tier, f"Utopya tier failed for: {title}")

        # 3. Exact first 10 raw results returned by Mobilax /search/ecran%20iphone%2014%20plus/0/search-product
        mobilax_raw = [
            ("Ecran Tactile Incell FHD LTPS Apple iPhone 14 Plus (COF IC Removable) Noir", True, "premier_prix"),
            ("Ecran Tactile Incell FHD LTPS Apple iPhone 14 Plus (JK IC Removable) Noir", True, "premier_prix"),
            ("Ecran Tactile Incell FHD LTPS Diagnostic Apple iPhone 14 Plus Noir", True, "premier_prix"),
            ("Ecran Tactile Incell HD+ Apple iPhone 14 Plus Noir", True, "premier_prix"),
            ("Ecran Tactile Original Refurb (PIEC) Apple iPhone 14 Plus Noir", True, "original_recond"),
            ("Ecran Tactile Premium Plus Incell FHD LTPS Apple iPhone 14 (COF IC Removable) *1 An de Garantie Toute Casse* Noir", False, None),
            ("Ecran Tactile Premium Plus Incell FHD LTPS Apple iPhone 14 Plus (COF IC Removable) *1 An de Garantie Toute Casse* Noir", True, "premier_prix"),
            ("Ecran Tactile Premium Plus Incell FHD LTPS Apple iPhone 14 Pro (COF IC Removable) *1 An de Garantie Toute Casse* Noir", False, None),
            ("Ecran Tactile Premium Plus Incell FHD LTPS Apple iPhone 14 Pro Max (COF IC Removable) *1 An de Garantie Toute Casse* Noir", False, None),
            ("Ecran Tactile Soft Oled Apple iPhone 14 Plus (IC Removable) Noir", True, "oled_compatible"),
        ]
        for title, should_match, expected_tier in mobilax_raw:
            matched = title_matches_query(title, q)
            self.assertEqual(matched, should_match, f"Mobilax match failed for: {title}")
            if should_match and expected_tier:
                tier, _ = classify_quality(title, q.part_category)
                self.assertEqual(tier, expected_tier, f"Mobilax tier failed for: {title}")

        # 4. Live-captured titles from Pieces2Mobile, Jen's Mobiles, AxessPOP & France Access
        new_suppliers_raw = [
            # Pieces2Mobile
            ("Lot de 10 nappes Test iPhone 14 Plus pour testeur ecran", False, None),
            ("Écran iPhone 14 Plus (Incell) Optimum", True, "premier_prix"),
            ("Écran iPhone 14 Plus (Soft OLED) 120Hz Optimum", True, "oled_compatible"),
            ("Écran iPhone 14 Plus Origine démonter", True, "original_recond"),
            # Jen's Mobiles
            ("Ecran iPhone 14 Plus Incell FHD RJ bordures d'origine", True, "premier_prix"),
            ("Ecran iPhone 14 Plus HARD OLED", True, "oled_compatible"),
            ("Ecran iPhone 14 Plus ori reconditionné", True, "original_recond"),
            # AxessPOP
            ("LCD + VITRE TACTILE IPHONE 14 PLUS INCELL", True, "premier_prix"),
            ("LCD + VITRE TACTILE IPHONE 14 PLUS SOFT OLED", True, "oled_compatible"),
            ("VITRE ARRIERE IPHONE 14 PLUS NOIR", False, None),
            # France Access
            ("LCD iPhone 14 plus Incell JK", True, "premier_prix"),
            ("LCD PREMIUM FHD APM IPHONE 14 PLUS", True, "premier_prix"),
        ]
        for title, should_match, expected_tier in new_suppliers_raw:
            matched = title_matches_query(title, q)
            self.assertEqual(matched, should_match, f"New supplier match failed for: {title}")
            if should_match and expected_tier:
                tier, _ = classify_quality(title, q.part_category)
                self.assertEqual(tier, expected_tier, f"New supplier tier failed for: {title}")

    def test_dynamic_quick_access_top5_90_days(self) -> None:
        from backend import db

        now = time.time()
        old_100d = now - (100 * 86400)

        # Old searches (> 90 days) must be ignored
        for _ in range(5):
            db.record_search_history(
                "écran iphone 11", "ecran:iphone 11", "ecran", "iphone 11", 4, 50.0, searched_at=old_100d
            )

        # Recent searches within last 90 days
        for _ in range(3):
            db.record_search_history(
                "batterie galaxy s24 ultra", "batterie:samsung galaxy s24 ultra", "batterie", "samsung galaxy s24 ultra", 5, 60.0, searched_at=now - 3600
            )
        for _ in range(2):
            db.record_search_history(
                "écran iphone 16 pro", "ecran:iphone 16 pro", "ecran", "iphone 16 pro", 6, 120.0, searched_at=now - 1800
            )
        db.record_search_history(
            "vitre arrière iphone 15", "vitre_arriere:iphone 15", "vitre_arriere", "iphone 15", 3, 70.0, searched_at=now - 600
        )

        top = db.list_top_searches(days=90, limit=5)
        self.assertEqual(len(top), 5)
        # Ranked by frequency over 90 days; >90d iphone 11 must NOT appear
        self.assertEqual(top[0]["query_key"], "batterie:samsung galaxy s24 ultra")
        self.assertEqual(top[0]["search_count"], 3)
        self.assertFalse(top[0]["is_default"])
        self.assertEqual(top[1]["query_key"], "ecran:iphone 16 pro")
        self.assertEqual(top[1]["search_count"], 2)
        self.assertEqual(top[2]["query_key"], "vitre_arriere:iphone 15")
        self.assertEqual(top[2]["search_count"], 1)
        self.assertNotIn("ecran:iphone 11", [t["query_key"] for t in top])
        # Remaining 2 slots backfilled with defaults
        self.assertTrue(top[3]["is_default"])
        self.assertTrue(top[4]["is_default"])

    def test_launcher_auto_skips_occupied_port(self) -> None:
        import run_local

        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]
        try:
            self.assertFalse(run_local.is_port_free(busy_port))
            picked = run_local.pick_free_port(preferred=busy_port)
            self.assertNotEqual(picked, busy_port)
            self.assertTrue(run_local.is_port_free(picked))
        finally:
            blocker.close()

    def test_windows_supervisor_auto_restarts_on_crash(self) -> None:
        from windows.supervisor import ServiceSupervisor, check_health

        stop_event = threading.Event()
        sup = ServiceSupervisor(
            stop_event=stop_event,
            data_dir=Path(self._tmpdir.name),
            preferred_port=18765,
            health_interval_sec=1.0,
            startup_grace_sec=1.0,
        )
        t = threading.Thread(target=sup.run_forever, daemon=True)
        t.start()
        try:
            # 1. Wait until supervised uvicorn answers /api/health
            ready = False
            for _ in range(40):
                if sup.active_port and check_health(sup.active_port, timeout=1.0):
                    ready = True
                    break
                time.sleep(0.15)
            self.assertTrue(ready, "Supervisor did not bring server up")
            self.assertTrue(sup.runtime_port_file.exists())
            self.assertEqual(sup.runtime_port_file.read_text(encoding="utf-8").strip(), str(sup.active_port))

            # 2. Simulate an unexpected crash by killing the child process
            first_pid = sup._proc.pid
            sup._proc.kill()

            # 3. Supervisor must detect the crash and automatically restart a healthy new server
            recovered = False
            for _ in range(50):
                if sup.restart_count >= 1 and sup._proc and sup._proc.pid != first_pid and sup.active_port:
                    if check_health(sup.active_port, timeout=1.0):
                        recovered = True
                        break
                time.sleep(0.2)
            self.assertTrue(recovered, "Supervisor did not auto-restart after child crash")
            self.assertTrue(sup.log_file.exists())
        finally:
            stop_event.set()
            t.join(timeout=10.0)
            self.assertFalse(t.is_alive())
            # On Windows the temporary directory cannot be removed while
            # the process-wide logger still holds its test log open.
            for handler in list(sup.logger.handlers):
                if getattr(handler, "baseFilename", None) == str(sup.log_file.absolute()):
                    sup.logger.removeHandler(handler)
                    handler.close()

    def test_part_brand_and_reference_extraction(self) -> None:
        from backend.classifier import extract_part_metadata
        from backend.pricing import aggregate_tiers
        from backend import db

        cases = [
            (
                "Ecran Tactile Incell FHD LTPS Apple iPhone 11 (JK IC Removable) Noir",
                "39294",
                "https://www.mobilax.fr/ecran-jk-39294",
                "JK",
                "39294",
            ),
            (
                "Ecran Complet iPhone 14 Plus - DD SOFT OLED | avec IC",
                "",
                "https://deshgsm.com/products/ecran-dd",
                "DD",
                "",
            ),
            (
                "Ecran Complet iPhone 14 Plus (Soft OLED) (BOLT)",
                "UTP-14P-BOLT",
                "https://www.utopya.fr/ecran-14-plus-bolt.html",
                "BOLT",
                "UTP-14P-BOLT",
            ),
            (
                "Ecran Complet Samsung Galaxy S22 Ultra Service Pack GH82-27485A Noir",
                "",
                "https://www.utopya.fr/s22-ultra.html",
                "Service Pack",
                "GH82-27485A",
            ),
            (
                "Ecran Complet iPhone 14 Plus (ReLife)",
                "",
                "https://www.utopya.fr/ecran-relife-17595.html",
                "ReLife",
                "17595",
            ),
            (
                "Ecran LCD iPhone 17 + outils",
                "",
                "https://www.tout-pour-phone.com/pieces-detachees-iphone-17/24109-ecran-lcd-iphone-17-outils-3663484236562.html",
                "",
                "3663484236562",
            ),
        ]
        for title, sku, url, exp_brand, exp_ref in cases:
            brand, ref = extract_part_metadata(title, sku, url)
            self.assertEqual(brand, exp_brand, f"Brand mismatch for: {title}")
            self.assertEqual(ref, exp_ref, f"Ref mismatch for: {title}")

        # Verify aggregate_tiers enriches every offer dict with part_brand & part_ref
        rules = db.list_pricing_rules()
        tiers = aggregate_tiers(
            [
                {
                    "supplier_id": "utopya",
                    "supplier_name": "Utopya",
                    "product_title": "Ecran Complet iPhone 14 Plus (LTPS) (SPARK)",
                    "sku": "SPK-14P-01",
                    "product_url": "https://www.utopya.fr/spark.html",
                    "price_ht": 14.5,
                    "in_stock": True,
                    "quality_tier": "premier_prix",
                }
            ],
            part_category="ecran",
            rules=rules,
            tva_rate=20.0,
        )
        self.assertEqual(len(tiers), 1)
        offer = tiers[0]["offers"][0]
        self.assertEqual(offer["part_brand"], "SPARK")
        self.assertTrue(offer["part_brand_known"])
        self.assertEqual(offer["part_ref"], "SPK-14P-01")
        self.assertEqual(tiers[0]["brands"][0]["name"], "SPARK")

        # Verify known vs unfamiliar vs unstated brand classification
        from backend.classifier import classify_part_brand

        self.assertEqual(classify_part_brand("Ecran Complet Violet Galaxy S24+ (S926B) (PA)"), ("Service Pack", True))
        self.assertEqual(classify_part_brand("Ecran Complet iPhone 14 Plus - INCELL | SUPERTECH"), ("SUPERTECH", False))
        self.assertEqual(classify_part_brand("Ecran Complet iPhone 14 Plus (FOOBRAND)"), ("FOOBRAND", False))
        self.assertEqual(classify_part_brand("Ecran Tactile Incell FHD Apple iPhone 11 Noir"), ("Non précisée", False))

    def test_price_history_indexing_and_ranges(self) -> None:
        import asyncio
        from backend import db
        from backend.main import api_price_history

        now = time.time()
        key = "ecran:iphone 14 plus"

        midnight = time.mktime((*time.localtime(now)[:3], 0, 0, 0, 0, 0, -1))
        # 200 days ago (only in 1Y), 60 days ago (in 3M & 1Y), 10 days ago (in 1M, 3M, 1Y), today (upsert twice)
        snapshots = [
            (now - 200 * 86400, 32.0, 80.0),
            (now - 60 * 86400, 28.0, 75.0),
            (now - 10 * 86400, 25.0, 70.0),
            (max(midnight, now - 300), 24.0, 70.0),
            (now, 22.0, 65.0),  # same day -> must upsert, not duplicate
        ]
        for ts, med_ht, client_ttc in snapshots:
            db.record_price_history(
                query_key=key,
                part_category="ecran",
                device_model="iphone 14 plus",
                tiers=[
                    {
                        "quality_tier": "oled_compatible",
                        "short_label": "OLED Compatible",
                        "median_supplier_ht": med_ht,
                        "min_supplier_ht": med_ht - 1.5,
                        "max_supplier_ht": med_ht + 2.0,
                        "client_price_ttc": client_ttc,
                        "supplier_count": 3,
                        "offer_count": 5,
                        "offers": [{"supplier_name": "Utopya"}],
                    }
                ],
                recorded_at=ts,
            )

        h_1m = db.get_price_history(key, days=30)
        h_3m = db.get_price_history(key, days=90)
        h_1y = db.get_price_history(key, days=365)

        self.assertEqual(len(h_1m["series"][0]["points"]), 2)  # 10d ago + today (upserted)
        self.assertEqual(len(h_3m["series"][0]["points"]), 3)  # 60d + 10d + today
        self.assertEqual(len(h_1y["series"][0]["points"]), 4)  # 200d + 60d + 10d + today

        # Delta over 1Y: 22.0 - 32.0 = -10.0 HT, 65.0 - 80.0 = -15.0 Client
        s_1y = h_1y["series"][0]
        self.assertEqual(s_1y["latest_ht"], 22.0)
        self.assertEqual(s_1y["delta_ht"], -10.0)
        self.assertEqual(s_1y["delta_client"], -15.0)

        # Endpoint handler check + cache stats count
        body = asyncio.run(api_price_history(q="", query_key=key, range_code="3M"))
        self.assertEqual(body["total_points"], 3)

        stats = db.get_cache_stats()
        self.assertEqual(stats["price_history_points"], 4)
        self.assertEqual(stats["price_history_parts"], 1)

    def test_zero_result_fallback_serves_last_known_median(self) -> None:
        import asyncio
        from backend import db
        from backend.search_engine import stream_search_events

        # Seed a past indexed price snapshot (15 days ago) for a part
        past_ts = time.time() - 15 * 86400
        db.record_price_history(
            query_key="ecran:iphone 15 pro",
            part_category="ecran",
            device_model="iphone 15 pro",
            tiers=[
                {
                    "quality_tier": "oled_compatible",
                    "short_label": "OLED Compatible",
                    "median_supplier_ht": 25.0,
                    "min_supplier_ht": 23.0,
                    "max_supplier_ht": 28.0,
                    "client_price_ttc": 70.0,
                    "supplier_count": 2,
                    "offer_count": 3,
                    "offers": [{"supplier_name": "DeshGSM"}],
                }
            ],
            recorded_at=past_ts,
        )

        # Disable all suppliers so live search returns 0 offers
        for s in db.list_suppliers():
            db.upsert_supplier({**s, "enabled": False})

        async def _collect() -> list[str]:
            chunks: list[str] = []
            async for chunk in stream_search_events(
                "écran iphone 15 pro", force_refresh=True, mode="off"
            ):
                chunks.append(chunk)
            return chunks

        raw = "".join(asyncio.run(_collect()))
        done_payload = None
        for block in raw.split("\n\n"):
            if block.startswith("event: done"):
                for line in block.splitlines():
                    if line.startswith("data: "):
                        done_payload = json.loads(line[6:])
        self.assertIsNotNone(done_payload)
        self.assertTrue(done_payload["fallback_history"])
        self.assertIsNotNone(done_payload["fallback_recorded_at"])
        self.assertEqual(done_payload["total_offers"], 0)
        self.assertEqual(len(done_payload["tiers"]), 1)
        self.assertTrue(done_payload["tiers"][0]["is_history_fallback"])
        self.assertEqual(done_payload["tiers"][0]["median_supplier_ht"], 25.0)
        self.assertEqual(done_payload["tiers"][0]["client_price_ttc"], 70.0)

    def test_device_visual_upload_cache_and_security(self) -> None:
        import asyncio
        from fastapi import HTTPException
        from backend.main import (
            DevicePhotoUpload,
            api_device_visual,
            api_device_visual_file,
            api_device_visual_upload,
        )
        from backend.device_visuals import get_cached_image_path

        # Minimal valid 1x1 PNG encoded in base64
        tiny_png_b64 = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
            "/w8AAwMCAO+a8XQAAAAASUVORK5CYII="
        )
        data_url = f"data:image/png;base64,{tiny_png_b64}"

        body_f = asyncio.run(
            api_device_visual_upload(
                DevicePhotoUpload(model="iPhone 14 Plus", side="front", image_data_url=data_url)
            )
        )
        self.assertTrue(body_f["found"])
        self.assertIn("/api/device-visual/file/", body_f["front_url"])

        body_b = asyncio.run(
            api_device_visual_upload(
                DevicePhotoUpload(model="iPhone 14 Plus", side="back", image_data_url=data_url)
            )
        )
        self.assertTrue(body_b["front_url"])
        self.assertTrue(body_b["back_url"])
        self.assertFalse(body_b["combined"])

        # Cached GET must return immediately from local DB/disk without network
        cached = asyncio.run(api_device_visual(model="iPhone 14 Plus", refresh=0))
        self.assertTrue(cached["cached"])
        self.assertEqual(cached["front_url"], body_b["front_url"])
        self.assertEqual(cached["back_url"], body_b["back_url"])

        # Serve cached file directly
        fname = body_b["front_url"].rsplit("/", 1)[-1]
        file_resp = asyncio.run(api_device_visual_file(fname))
        self.assertTrue(Path(file_resp.path).read_bytes().startswith(b"\x89PNG"))

        # Path traversal must be rejected
        self.assertIsNone(get_cached_image_path("../secrets.txt"))
        self.assertIsNone(get_cached_image_path("..\\secrets.png"))
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(api_device_visual_file("nonexistent.png"))
        self.assertEqual(ctx.exception.status_code, 404)

        # Verify GSMArena CDN candidate generator resolves S25 Plus / S25+ -> sm-s936 & iPhone 14 Plus
        from backend.device_visuals import _build_gsmarena_candidates

        brand, stems = _build_gsmarena_candidates("Samsung Galaxy S25 Plus")
        self.assertEqual(brand, "samsung")
        self.assertIn("samsung-galaxy-s25-plus-sm-s936", stems)

        brand2, stems2 = _build_gsmarena_candidates("Galaxy S25+")
        self.assertEqual(brand2, "samsung")
        self.assertIn("samsung-galaxy-s25-plus-sm-s936", stems2)

        brand3, stems3 = _build_gsmarena_candidates("iPhone 14 Plus")
        self.assertEqual(brand3, "apple")
        self.assertIn("apple-iphone-14-plus", stems3)

    def test_utopya_plus_sign_deshgsm_samsung_and_mobilax_refresh(self) -> None:
        import base64
        from backend import db
        from backend.classifier import parse_query, title_matches_query
        from backend.suppliers.connector import build_candidate_urls

        q_s24p = parse_query("écran samsung galaxy s24 plus")

        # 1. Exact titles from Utopya screenshot (image_2.png)
        utopya_titles = [
            ("Ecran Complet Galaxy S24+ (S926B) (Sans châssis)", True),
            ("Ecran Complet Violet Galaxy S24+ (S926B) (PA)", True),
            ("Ecran Complet Or Galaxy S24+ (S926B) (PA)", True),
            ("Ecran Complet Galaxy S24+(S926B)", True),
            ("Adhésif Ecran Galaxy S24+ (S926B)", False),
            ("Ecran Complet Or Galaxy S24 (S921B) (PA)", False),
            ("Ecran Complet Galaxy S24 FE (S721B) (Sans châssis)", False),
            ("Ecran Complet Titane Jaune Galaxy S24 Ultra (S928B)", False),
        ]
        for title, expected in utopya_titles:
            self.assertEqual(title_matches_query(title, q_s24p), expected, f"Failed for: {title}")

        # Incell HD+ must NOT falsely become "plus"
        q_i11 = parse_query("écran iphone 11")
        self.assertTrue(title_matches_query("Ecran Tactile Incell HD+ Apple iPhone 11 Noir", q_i11))

        # Utopya candidate URLs for S24 Plus must try s24+ first, then base s24
        utopya = db.get_supplier("utopya")
        u_urls = build_candidate_urls(utopya, q_s24p)
        self.assertIn("s24%2B", u_urls[0])
        self.assertIn("ecran+samsung+galaxy+s24", u_urls[1])

        # 2. DeshGSM must use fast Shopify suggest.json (~13KB) primary + model-only suggest.json + section_id=main-search fallback
        desh = db.get_supplier("deshgsm")
        d_urls = build_candidate_urls(desh, q_s24p)
        self.assertIn("/search/suggest.json?", d_urls[0])
        self.assertIn("/search/suggest.json?q=s24+plus", d_urls[1])
        self.assertIn("section_id=main-search", d_urls[2])
        self.assertFalse(any("/collections/samsung/" in u for u in d_urls))

        # 3. Mobilax refresh_token persistence + merge_existing preserves cookies & refresh_token
        hdr = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
        old_pay = base64.urlsafe_b64encode(
            json.dumps({"id": 12968, "exp": int(time.time()) - 600}).encode()
        ).decode().rstrip("=")
        new_pay = base64.urlsafe_b64encode(
            json.dumps({"id": 12968, "exp": int(time.time()) + 1800}).encode()
        ).decode().rstrip("=")
        db.save_session_cookies(
            "mobilax",
            cookies=[{"name": "next-auth.session-token", "value": "abc"}],
            bearer_token=f"{hdr}.{old_pay}.sig1234567890",
            refresh_token="rt_long_lived_secret",
        )
        info_old = db.get_session_bearer_info("mobilax")
        self.assertTrue(info_old["expired"])
        self.assertTrue(info_old["has_refresh"])
        self.assertEqual(info_old["refresh_token"], "rt_long_lived_secret")

        db.save_session_cookies(
            "mobilax",
            bearer_token=f"{hdr}.{new_pay}.sig9876543210",
            merge_existing=True,
        )
        info_new = db.get_session_bearer_info("mobilax")
        self.assertFalse(info_new["expired"])
        self.assertEqual(info_new["refresh_token"], "rt_long_lived_secret")
        self.assertIn("next-auth.session-token=abc", db.get_session_cookie_header("mobilax"))

    def test_rejects_adhesive_kits_low_price_outliers_and_detects_utopya_service_pack(self) -> None:
        from backend import db
        from backend.classifier import classify_quality, parse_query, title_matches_query
        from backend.pricing import aggregate_tiers
        from backend.suppliers.parsers import parse_supplier_response

        q = parse_query("écran samsung galaxy s24 ultra")

        # 1. Exact false positives that must NEVER match as a screen
        false_positives = [
            "Kit Adhésif Ecran Galaxy S24 Ultra (S928B)",
            "Pack Adhésif Ecran Galaxy S24 Ultra",
            "Joint d'étanchéité Ecran Galaxy S24 Ultra",
            "Bande Adhésive Ecran Galaxy S24 Ultra",
            "Nappe Ecran LCD Galaxy S24 Ultra",
            "Connecteur Ecran FPC Galaxy S24 Ultra",
            "Vitre Tactile Seule Galaxy S24 Ultra",
            "Film OCA Ecran Galaxy S24 Ultra",
        ]
        for bad in false_positives:
            self.assertFalse(title_matches_query(bad, q), f"False positive slipped through: {bad}")

        # Real screen that explicitly bundles a free adhesive must STILL be accepted
        self.assertTrue(
            title_matches_query("Ecran Complet Galaxy S24 Ultra Soft OLED avec adhésif offert", q)
        )

        # 2. Floor price (< 6.50 EUR) + statistical outlier (< 28% of 130 EUR median) must be dropped in aggregate_tiers
        rules = db.list_pricing_rules()
        tiers = aggregate_tiers(
            [
                {
                    "supplier_id": "utopya",
                    "supplier_name": "Utopya",
                    "product_title": "Article bizarre 4.38 EUR",
                    "price_ht": 4.38,
                    "in_stock": True,
                    "quality_tier": "original",
                },
                {
                    "supplier_id": "axesspop",
                    "supplier_name": "AxessPOP",
                    "product_title": "Accessoire bizarre 12 EUR",
                    "price_ht": 12.00,
                    "in_stock": True,
                    "quality_tier": "original",
                },
                {
                    "supplier_id": "utopya",
                    "supplier_name": "Utopya",
                    "product_title": "Ecran Complet Galaxy S24 Ultra (Service Pack)",
                    "price_ht": 119.03,
                    "in_stock": True,
                    "quality_tier": "original",
                },
                {
                    "supplier_id": "deshgsm",
                    "supplier_name": "DeshGSM",
                    "product_title": "Ecran Complet S24 Ultra Service Pack",
                    "price_ht": 153.24,
                    "in_stock": True,
                    "quality_tier": "original",
                },
                {
                    "supplier_id": "mobilax",
                    "supplier_name": "Mobilax",
                    "product_title": "Ecran Samsung Galaxy S24 Ultra Service Pack",
                    "price_ht": 145.00,
                    "in_stock": True,
                    "quality_tier": "original",
                },
            ],
            part_category="ecran",
            rules=rules,
            tva_rate=20.0,
        )
        self.assertEqual(len(tiers), 1)
        self.assertEqual(tiers[0]["offer_count"], 3)
        self.assertGreaterEqual(tiers[0]["median_supplier_ht"], 119.0)

        # 3. Utopya Magento card with external "Service Pack" badge must classify as "original"
        utopya_sp_html = """
        <div class="product-item">
          <div class="badge-quality"><span>Service Pack</span></div>
          <a class="product-item-link" href="/ecran-complet-galaxy-s24-s926b.html">Ecran Complet Violet Galaxy S24+ (S926B) (PA)</a>
          <span data-price-amount="113.60" class="price">113,60 €</span>
          <button type="submit" class="action tocart primary">Ajouter</button>
        </div>
        """
        items, _ = parse_supplier_response("magento", utopya_sp_html, "https://www.utopya.fr", "text/html")
        self.assertEqual(len(items), 1)
        self.assertIn("Service Pack", items[0].title)
        tier, _ = classify_quality(items[0].title, "ecran")
        self.assertEqual(tier, "original")

    def test_utopya_s26_ultra_service_packs_live_and_cached(self) -> None:
        from unittest.mock import patch
        from backend import db
        from backend.classifier import parse_query, title_matches_query
        from backend.pricing import aggregate_tiers
        from backend.suppliers import connector

        query = parse_query("écran samsung galaxy s26 ultra")
        base = "https://www.utopya.fr"
        products = [
            ("Ecran complet Galaxy S26 Ultra (S948B) (Sans Châssis)",
             "/ecran-complet-galaxy-s26-ultra-s948-sans-chassis.html", 147.50),
            ("Ecran Complet Violet Galaxy S26 Ultra (S948B) (PA)", "/violet.html", 178.90),
            ("Ecran Complet Noir Galaxy S26 Ultra (S948B) (PA)", "/noir.html", 181.54),
            ("Ecran Complet Blanc Galaxy S26 Ultra (S948B) (PA)", "/blanc.html", 189.65),
        ]
        html = "".join(
            f'<div class="product-item"><a class="product-item-link" href="{path}">{title}</a>'
            f'<span data-price-amount="{price}"></span></div>' for title, path, price in products
        )
        db.save_session_cookies("utopya", cookie_header="sid=test")
        with patch.object(connector, "_sync_http_get", return_value=(200, "text/html", html)):
            live = asyncio.run(connector.fetch_supplier_offers(db.get_supplier("utopya"), query))
        old = [
            dict(supplier_name="Utopya", product_title=title, product_url=base + path, price_ht=price,
                 quality_tier="premier_prix", quality_label="LCD Premier prix")
            for title, path, price in products
        ]
        db.store_supplier_offers(query.query_key, "utopya", old)
        for offers in (live.offers, db.get_cached_offers(query.query_key)):
            tiers = aggregate_tiers(offers, "ecran", db.list_pricing_rules())
            self.assertEqual([(t["quality_tier"], t["offer_count"]) for t in tiers], [("original", 4)])
            self.assertEqual(tiers[0]["brands"], [{"name": "Service Pack", "known": True, "count": 4}])
            self.assertEqual(tiers[0]["offers"][0]["part_ref"], "GH82-38875A")
        self.assertFalse(title_matches_query("Nappe flex carte mère vers écran Samsung Galaxy S26 Ultra", query))
        self.assertFalse(title_matches_query(products[0][0], parse_query("écran galaxy s26")))

    def test_magento_service_pack_badge_is_scoped_to_its_card(self) -> None:
        from backend.classifier import classify_quality
        from backend.suppliers.parsers import parse_magento_html

        html = f"""
        <div class="product-item"><div>{' ' * 3000}</div>
          <a class="product-item-link" href="/a">Ecran Galaxy S25</a>
          <span>Service&nbsp;<b>Pack</b></span>
        </div>
        <div class="product-item"><img alt="Service Pack">
          <a class="product-item-link" href="/b">Ecran Galaxy S25 (Sans Châssis)</a>
        </div>
        <div class="product-item">
          <a class="product-item-link" href="/c">Ecran Galaxy S25 Incell (Sans Châssis)</a>
          <script>const text = "Service Pack";</script>
        </div>
        <div class="filter">Service Pack</div>
        """
        products, _ = parse_magento_html(html, "https://www.utopya.fr")
        self.assertEqual([classify_quality(p.title, "ecran")[0] for p in products],
                         ["original", "original", "premier_prix"])

    def test_enriched_device_specs_and_real_net_margin_alerts(self) -> None:
        import asyncio
        from backend import db
        from backend.device_specs import get_device_specs
        from backend.main import SettingsPatch, api_patch_settings, api_simulate_price, SimulatePricePayload
        from backend.pricing import aggregate_tiers, calculate_customer_price

        # 1. Enriched offline device specs
        s_i14p = get_device_specs("iPhone 14 Plus")
        self.assertIsNotNone(s_i14p)
        self.assertEqual(s_i14p["port"], "Lightning")
        self.assertIn("6,7", s_i14p["screen"])
        self.assertIn("160,8", s_i14p["dimensions"])
        self.assertTrue(len(s_i14p["quick_cues"]) >= 2)

        s_s25p = get_device_specs("Samsung Galaxy S25+")
        self.assertIsNotNone(s_s25p)
        self.assertEqual(s_s25p["port"], "USB-C")
        self.assertIn("6,7", s_s25p["screen"])
        self.assertTrue(any("S936" in c for c in s_s25p["quick_cues"]))

        s_s24u = get_device_specs("Galaxy S24 Ultra")
        self.assertIsNotNone(s_s24u)
        self.assertTrue(any("S-Pen" in c for c in s_s24u["quick_cues"]))

        # Smart fallback for unlisted newer model
        s_future = get_device_specs("iPhone 19 Pro")
        self.assertIsNotNone(s_future)
        self.assertEqual(s_future["port"], "USB-C")
        self.assertFalse(s_future["exact"])

        # 2. Real net margin math (shipping + breakage/SAV reserve)
        rules = db.list_pricing_rules()
        calc_screen = calculate_customer_price(
            supplier_ht=25.0,
            part_category="ecran",
            quality_tier="oled_compatible",
            rules=rules,
            tva_rate=20.0,
            shipping_fee_ht=5.0,
            warranty_reserve_pct=5.0,
        )
        # cost_ttc=30, client=70, gross=40, shipping_ttc=6.00, sav=5% of 30 = 1.50 -> net=32.50
        self.assertEqual(calc_screen["client_price_ttc"], 70.0)
        self.assertEqual(calc_screen["margin_ttc"], 40.0)
        self.assertEqual(calc_screen["shipping_ttc"], 6.0)
        self.assertEqual(calc_screen["warranty_reserve_eur"], 1.5)
        self.assertEqual(calc_screen["net_margin_ttc"], 32.5)

        # Batteries get half SAV reserve % (2.5% instead of 5%)
        calc_bat = calculate_customer_price(
            supplier_ht=10.0,
            part_category="batterie",
            quality_tier="compatible",
            rules=rules,
            tva_rate=20.0,
            shipping_fee_ht=5.0,
            warranty_reserve_pct=5.0,
        )
        self.assertEqual(calc_bat["warranty_reserve_pct"], 2.5)
        self.assertEqual(calc_bat["warranty_reserve_eur"], 0.3)

        # 3. 30-day price variation alerts (down, up, flat)
        key = "ecran:iphone 14 plus"
        ten_days_ago = time.time() - 10 * 86400
        db.record_price_history(
            query_key=key,
            part_category="ecran",
            device_model="iphone 14 plus",
            tiers=[
                {
                    "quality_tier": "premier_prix",
                    "short_label": "LCD / Incell",
                    "median_supplier_ht": 15.0,
                    "min_supplier_ht": 14.0,
                    "max_supplier_ht": 16.0,
                    "client_price_ttc": 40.0,
                    "supplier_count": 2,
                    "offer_count": 2,
                    "offers": [],
                },
                {
                    "quality_tier": "oled_compatible",
                    "short_label": "OLED Compatible",
                    "median_supplier_ht": 35.0,
                    "min_supplier_ht": 33.0,
                    "max_supplier_ht": 37.0,
                    "client_price_ttc": 80.0,
                    "supplier_count": 2,
                    "offer_count": 2,
                    "offers": [],
                },
                {
                    "quality_tier": "original",
                    "short_label": "Original",
                    "median_supplier_ht": 80.0,
                    "min_supplier_ht": 78.0,
                    "max_supplier_ht": 82.0,
                    "client_price_ttc": 120.0,
                    "supplier_count": 2,
                    "offer_count": 2,
                    "offers": [],
                },
            ],
            recorded_at=ten_days_ago,
        )
        trends = db.get_price_trends_30d(key, days=30)
        tiers = aggregate_tiers(
            [
                {"supplier_id": "utopya", "supplier_name": "Utopya", "product_title": "Ecran iPhone 14 Plus JK Incell", "price_ht": 15.2, "in_stock": True, "quality_tier": "premier_prix"},
                {"supplier_id": "utopya", "supplier_name": "Utopya", "product_title": "Ecran iPhone 14 Plus Soft OLED BOLT", "price_ht": 25.0, "in_stock": True, "quality_tier": "oled_compatible"},
                {"supplier_id": "utopya", "supplier_name": "Utopya", "product_title": "Ecran iPhone 14 Plus Service Pack", "price_ht": 100.0, "in_stock": True, "quality_tier": "original"},
            ],
            part_category="ecran",
            rules=rules,
            tva_rate=20.0,
            shipping_fee_ht=5.0,
            warranty_reserve_pct=5.0,
            price_trends=trends,
        )
        by_tier = {t["quality_tier"]: t for t in tiers}
        self.assertEqual(by_tier["premier_prix"]["price_trend"]["direction"], "flat")
        self.assertFalse(by_tier["premier_prix"]["price_trend"]["alert"])
        self.assertEqual(by_tier["oled_compatible"]["price_trend"]["direction"], "down")
        self.assertTrue(by_tier["oled_compatible"]["price_trend"]["alert"])
        self.assertEqual(by_tier["original"]["price_trend"]["direction"], "up")
        self.assertTrue(by_tier["original"]["price_trend"]["alert"])

        # 4. Settings persistence + simulator integration
        patched = asyncio.run(
            api_patch_settings(
                SettingsPatch(shipping_fee_ht="4.0", warranty_reserve_pct="6", bundle_discount_eur="20")
            )
        )
        self.assertEqual(patched["shipping_fee_ht"], "4.0")
        self.assertEqual(patched["warranty_reserve_pct"], "6")
        self.assertEqual(patched["bundle_discount_eur"], "20")

        sim = asyncio.run(
            api_simulate_price(
                SimulatePricePayload(supplier_ht=25.0, part_category="ecran", quality_tier="oled_compatible")
            )
        )
        self.assertEqual(sim["shipping_ttc"], 4.8)
        self.assertEqual(sim["warranty_reserve_eur"], 1.8)
        self.assertEqual(sim["net_margin_ttc"], 33.4)

    def test_brand_and_specs_accuracy_against_real_deshgsm_titles(self) -> None:
        from backend.classifier import classify_part_brand, extract_part_metadata, extract_part_specs
        from backend.suppliers.parsers import parse_magento_html

        # User's exact DeshGSM example: ZY brand + FHD Incell 120 Hz specs
        zy_title = "ECRAN COMPLET LCD IPHONE 17 PRO - FHD INCELL FHD1080P - 120HZ | ZY"
        self.assertEqual(classify_part_brand(zy_title), ("ZY", True))
        self.assertEqual(extract_part_specs(zy_title), "FHD Incell · 120 Hz")

        # Moshi Plus (JK Factory), TI IC, (Rnw), Original Diagnostic, Xiaomi Original
        self.assertEqual(
            classify_part_brand("ECRAN IPHONE 14 PRO MAX | FHD INCELL | MOSHI PLUS (JK FACTORY)"),
            ("Moshi Plus (JK)", True),
        )
        self.assertEqual(
            classify_part_brand("BATTERIE IPHONE 15 (TI IC) 3349mAh Original Capacity"),
            ("TI", True),
        )
        self.assertEqual(
            classify_part_brand("Ecran Complet Galaxy Z Flip 3 5G F711B | ORIGINAL | VIOLET | SAMSUNG (Rnw)"),
            ("Origine Recond.", True),
        )
        self.assertEqual(
            classify_part_brand("Ecran complet iPhone 17 Pro Max (Original Digonasible) Neuf sans Pop-up"),
            ("Apple Origine", True),
        )
        self.assertEqual(
            classify_part_brand("Ecran Redmi Note 13 Pro 5G | POCO X6 sans Chassis - ORIGINAL | XIAOMI"),
            ("Xiaomi Origine", True),
        )

        # Must NEVER misclassify colors, model codes, years, regions, or battery refs as brands
        for tricky in [
            "Ecran Complet LCD A15 4G/5G (A155F, A156B) avec Chassis - OLED | SAMSUNG",
            "Ecran Complet S24 Ultra 5G S928B AVEC CHASSIS - GRAY | SAMSUNG | SOFT OLED",
            "ECRAN COMPLET Xiaomi Poco X8 Pro Max 5G (2026) SANS CHASSIS",
            "Batterie Xiaomi Redmi Note 13 Pro 5G | BM5V",
            "Ecran Complet LCD A52 4G/5G (A525F, A526B) avec Chassis (GRAND) | VIOLET - OLED | SAMSUNG",
        ]:
            b, known = classify_part_brand(tricky)
            self.assertEqual((b, known), ("Non précisée", False), f"False brand on: {tricky}")

        # Battery ref code BM5V should be extracted as part_ref, not brand
        _, ref_bm5v = extract_part_metadata("Batterie Xiaomi Redmi Note 13 Pro 5G | BM5V")
        self.assertEqual(ref_bm5v, "BM5V")

        # Aftermarket "format original" must NOT override DD brand or trigger Apple Origine
        self.assertEqual(
            classify_part_brand("Ecran Complet iPhone 17 Pro Max -DD SOFT OLED | avec IC (FORMAT ORIGINAL)"),
            ("DD", True),
        )
        self.assertEqual(
            extract_part_specs("Ecran Complet iPhone 17 Pro Max -DD SOFT OLED | avec IC (FORMAT ORIGINAL)"),
            "Soft OLED · Avec IC",
        )

        # Magento/Utopya card brand badge captured even when "Incell" is already in title
        mag_html = """
        <li class="item product product-item">
          <div class="product-item-info">
            <span class="badge">ZY</span>
            <a class="product-item-link" href="/ecran-iphone-15-incell.html">Écran iPhone 15 FHD Incell</a>
            <span data-price-amount="22.50">22,50 €</span>
          </div>
        </li>
        """
        prods, _ = parse_magento_html(mag_html, "https://www.utopya.fr")
        self.assertEqual(len(prods), 1)
        self.assertEqual(classify_part_brand(prods[0].title), ("ZY", True))

    def test_model_code_resolver_all_brands_and_classifier_integration(self) -> None:
        from backend.classifier import parse_query
        from backend.model_codes import resolve_apple_recovery, resolve_model_code

        # Apple ProductType, HardwareModel, A-number, Recovery CPID+BDID
        self.assertEqual(resolve_model_code("iPhone16,2").full_name, "iPhone 15 Pro Max")
        self.assertEqual(resolve_model_code("iPhone18,1").full_name, "iPhone 17 Pro")
        self.assertEqual(resolve_model_code("D93AP").full_name, "iPhone 16 Pro")
        self.assertEqual(resolve_model_code("A3106").full_name, "iPhone 15 Pro Max")
        rec = resolve_apple_recovery(
            r"USB\VID_05AC&PID_1281\CPID:8130_CPRV:11_CPFM:03_SCEP:01_BDID:0E_ECID:00001234"
        )
        self.assertIsNotNone(rec)
        self.assertEqual(rec.full_name, "iPhone 15 Pro Max")

        # Samsung, Xiaomi, Pixel, OnePlus, Fastboot codenames
        self.assertEqual(resolve_model_code("SM-S928B").full_name, "Samsung Galaxy S24 Ultra")
        self.assertEqual(resolve_model_code("A556B").full_name, "Samsung Galaxy A55 5G")
        self.assertEqual(resolve_model_code("23117RA68G").full_name, "Redmi Note 13 Pro 4G")
        self.assertEqual(resolve_model_code("CPH2581").full_name, "OnePlus 12")
        self.assertEqual(resolve_model_code("garnet").full_name, "Redmi Note 13 Pro 5G")
        self.assertEqual(resolve_model_code("shiba").full_name, "Pixel 8")

        # Classifier parse_query transparently resolves manual hardware codes
        pq1 = parse_query("écran SM-S928B")
        self.assertEqual(pq1.query_key, "ecran:samsung galaxy s24 ultra")
        pq2 = parse_query("batterie A3106")
        self.assertEqual(pq2.query_key, "batterie:iphone 15 pro max")
        pq3 = parse_query("ecran iPhone18,1")
        self.assertEqual(pq3.query_key, "ecran:iphone 17 pro")

    def test_usb_apple_usbmuxd_lockdownd_wire_protocol(self) -> None:
        import plistlib
        import socket
        import struct
        import threading
        from backend.usb_detect import _LOCKDOWN_PORT_NET, probe_apple_usbmuxd

        # Spin up an authentic loopback usbmuxd + unauthenticated lockdownd mock server
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.listen(4)
        observed_ports: list[int] = []

        def _recv_exact(conn: socket.socket, n: int) -> bytes:
            buf = bytearray()
            while len(buf) < n:
                chunk = conn.recv(n - len(buf))
                if not chunk:
                    raise EOFError
                buf.extend(chunk)
            return bytes(buf)

        def _send_mux(conn: socket.socket, payload: dict, tag: int) -> None:
            body = plistlib.dumps(payload, fmt=plistlib.FMT_XML)
            conn.sendall(struct.pack("<IIII", 16 + len(body), 1, 8, tag) + body)

        def _serve() -> None:
            for _ in range(2):
                conn, _ = srv.accept()
                try:
                    hdr = _recv_exact(conn, 16)
                    length, _v, _m, tag = struct.unpack("<IIII", hdr)
                    req = plistlib.loads(_recv_exact(conn, length - 16))
                    mtype = req.get("MessageType")
                    if mtype == "ListDevices":
                        _send_mux(
                            conn,
                            {
                                "DeviceList": [
                                    {
                                        "DeviceID": 42,
                                        "MessageType": "Attached",
                                        "Properties": {
                                            "ConnectionType": "USB",
                                            "DeviceID": 42,
                                            "ProductID": 0x12A8,
                                            "SerialNumber": "00008140-0011223344556677",
                                        },
                                    }
                                ]
                            },
                            tag,
                        )
                    elif mtype == "Connect":
                        observed_ports.append(int(req.get("PortNumber", 0)))
                        _send_mux(conn, {"MessageType": "Result", "Number": 0}, tag)
                        # Upgraded to lockdownd: receive 4-byte BE length + GetValue plist
                        (llen,) = struct.unpack(">I", _recv_exact(conn, 4))
                        lreq = plistlib.loads(_recv_exact(conn, llen))
                        self.assertEqual(lreq.get("Request"), "GetValue")
                        lresp = plistlib.dumps(
                            {
                                "Request": "GetValue",
                                "Value": {
                                    "ProductType": "iPhone17,1",
                                    "HardwareModel": "D93AP",
                                    "ProductVersion": "18.3",
                                    "DeviceClass": "iPhone",
                                },
                            },
                            fmt=plistlib.FMT_XML,
                        )
                        conn.sendall(struct.pack(">I", len(lresp)) + lresp)
                finally:
                    conn.close()
            srv.close()

        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        devices, reachable = probe_apple_usbmuxd(address=("127.0.0.1", port), timeout=1.5)
        t.join(timeout=2.0)

        self.assertTrue(reachable)
        self.assertEqual(observed_ports, [_LOCKDOWN_PORT_NET])
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["product_type"], "iPhone17,1")
        self.assertEqual(devices[0]["product_version"], "18.3")

    def test_usb_samsung_at_parser_and_recovery_mode_parsing(self) -> None:
        from backend.usb_detect import parse_samsung_at_response

        at_raw = (
            "AT+DEVCONINFO\r\r\n"
            "+DEVCONINFO:MN(SM-S928B);BASE(SM-S928B);VER(S928BXXU4AYB1);HIDVER(S928BXXU4AYB1);"
            "MNC(01);MCC(208);PRD(SM-S928BZKDEUB);AID(EUX);CC(FR);\r\nOK\r\n"
        )
        parsed = parse_samsung_at_response(at_raw)
        self.assertEqual(parsed["model_code"], "SM-S928B")
        self.assertEqual(parsed["firmware"], "S928BXXU4AYB1")

        cgmm = parse_samsung_at_response("AT+CGMM\r\nSM-A556B\r\nOK\r\n")
        self.assertEqual(cgmm["model_code"], "SM-A556B")

    def test_usb_device_manager_caching_escalation_and_multipart_stream(self) -> None:
        import asyncio
        import json
        from backend.main import api_multi_part_stream, api_resolve_model
        from backend.usb_detect import RawUsbNode, UsbDeviceManager

        # Simulated USB state: Step 1 Samsung via AT modem, Step 2 stable (must NOT re-probe COM!),
        # Step 3 locked Xiaomi -> unlocked MTP Xiaomi -> detach
        current_nodes: list[RawUsbNode] = [
            RawUsbNode(
                instance_id=r"USB\VID_04E8&PID_6860\R5CT12345",
                vid="04E8",
                pid="6860",
                serial="R5CT12345",
                friendly_name="SAMSUNG Mobile USB Modem",
                device_desc="SAMSUNG Mobile USB Modem",
                com_port="COM7",
                device_class="Modem",
            )
        ]
        at_calls: list[str] = []

        def fake_at(port: str) -> dict[str, str]:
            at_calls.append(port)
            return {"model_code": "SM-S928B", "firmware": "S928BXXU4"}

        mgr = UsbDeviceManager(
            scanner_fn=lambda: list(current_nodes),
            apple_probe_fn=lambda: ([], True),
            samsung_at_fn=fake_at,
            debounce_sec=0.0,
            escalation_delays=(0.05, 0.05),
        )

        async def _exercise() -> None:
            q = mgr.subscribe()
            # 1. First scan resolves Samsung S24 Ultra via AT COM7
            snap1 = await mgr.scan_once(force=False, allow_debounce=False)
            self.assertEqual(len(snap1["devices"]), 1)
            self.assertEqual(snap1["devices"][0]["model"], "Samsung Galaxy S24 Ultra")
            self.assertEqual(snap1["devices"][0]["connection_method"], "samsung_at_modem")
            self.assertEqual(len(at_calls), 1)
            ev1 = q.get_nowait()
            self.assertEqual(ev1["change"], "attached")

            # 2. Second scan with identical topology MUST hit cache (0 additional COM opens!)
            snap2 = await mgr.scan_once(force=False, allow_debounce=False)
            self.assertEqual(snap2["change"], "unchanged")
            self.assertEqual(len(at_calls), 1)

            # 3. Swap to locked Xiaomi (Charge only -> brand_only), then unlock to MTP -> exact upgrade!
            current_nodes[:] = [
                RawUsbNode(
                    instance_id=r"USB\VID_2717&PID_FF40\XIAOMI123",
                    vid="2717",
                    pid="FF40",
                    serial="XIAOMI123",
                    friendly_name="USB Composite Device",
                    device_desc="USB Composite Device",
                    bus_reported_desc="",
                    device_class="USB",
                )
            ]
            snap3 = await mgr.scan_once(force=False, allow_debounce=False)
            self.assertEqual(snap3["devices"][0]["confidence"], "brand_only")
            self.assertEqual(snap3["devices"][0]["brand"], "Xiaomi")

            # Client taps "Transfert de fichiers" -> Windows mounts WPD BusReportedDeviceDesc
            current_nodes[0] = RawUsbNode(
                instance_id=r"USB\VID_2717&PID_FF48\XIAOMI123",
                vid="2717",
                pid="FF48",
                serial="XIAOMI123",
                friendly_name="Redmi Note 13 Pro 5G",
                device_desc="MTP USB Device",
                bus_reported_desc="2312DRA50G",
                device_class="WPD",
            )
            snap4 = await mgr.scan_once(force=False, allow_debounce=False)
            self.assertEqual(snap4["devices"][0]["confidence"], "exact")
            self.assertEqual(snap4["devices"][0]["model"], "Redmi Note 13 Pro 5G")
            self.assertEqual(snap4["devices"][0]["connection_method"], "windows_wpd_mtp")

            # 4. Unplug -> cache cleared & detached broadcast
            current_nodes.clear()
            snap5 = await mgr.scan_once(force=False, allow_debounce=False)
            self.assertEqual(snap5["devices"], [])
            self.assertEqual(snap5["change"], "detached")
            mgr.unsubscribe(q)

            # 5. Verify /api/resolve-model and /api/search/multi-part/stream (4 parts with ALL tiers)
            rm = await api_resolve_model(q="SM-S928B")
            self.assertTrue(rm["resolved"])
            self.assertEqual(rm["full_name"], "Samsung Galaxy S24 Ultra")

            resp = await api_multi_part_stream(model="iPhone16,2", refresh=True, mode="demo")
            part_updates: dict[str, dict] = {}
            async for chunk in resp.body_iterator:
                txt = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
                for block in txt.split("\n\n"):
                    if "event: part_update" in block:
                        for line in block.splitlines():
                            if line.startswith("data: "):
                                payload = json.loads(line[6:])
                                part_updates[payload["part_category"]] = payload
            self.assertEqual(set(part_updates.keys()), {"ecran", "batterie", "connecteur", "vitre_arriere"})
            # Screen must expose multiple quality tiers (Premier prix / OLED / Recond / Original)
            self.assertGreaterEqual(len(part_updates["ecran"]["tiers"]), 3)
            self.assertTrue(all(p["done"] for p in part_updates.values()))

        asyncio.run(_exercise())

    def test_samsung_2026_s26_ultra_end_to_end(self) -> None:
        from backend.classifier import parse_query
        from backend.device_specs import get_device_specs
        from backend.model_codes import resolve_model_code
        from backend.suppliers.connector import build_candidate_urls
        from backend.usb_detect import _extract_vid_pid_serial

        # 1. Model code resolution for 2026 Samsung lineup
        r_s26u = resolve_model_code("SM-S948B")
        self.assertIsNotNone(r_s26u)
        self.assertEqual(r_s26u.full_name, "Samsung Galaxy S26 Ultra")

        r_s26p = resolve_model_code("SM-S947B")
        self.assertIsNotNone(r_s26p)
        self.assertEqual(r_s26p.full_name, "Samsung Galaxy S26 Plus")

        r_flip7 = resolve_model_code("SM-F766B")
        self.assertIsNotNone(r_flip7)
        self.assertEqual(r_flip7.full_name, "Samsung Galaxy Z Flip 7")

        # 2. Query parser maps raw SM-S948B to commercial name automatically
        pq = parse_query("écran SM-S948B")
        self.assertEqual(pq.part_category, "ecran")
        self.assertIn("s26 ultra", pq.device_model)

        # 3. Offline specs resolve both commercial name AND raw code SM-S948B
        specs_raw = get_device_specs("SM-S948B")
        self.assertIsNotNone(specs_raw)
        self.assertTrue(specs_raw["exact"])
        self.assertEqual(specs_raw["year"], "2026")
        self.assertIn("6,9", specs_raw["screen"])

        # 4. DeshGSM candidate URLs include model-only suggest.json fallback (finds S26 Ultra screens)
        deshgsm = {"id": "deshgsm", "base_url": "https://deshgsm.com", "search_url": "https://deshgsm.com/search?q={query}"}
        urls = build_candidate_urls(deshgsm, pq)
        self.assertGreaterEqual(len(urls), 2)
        self.assertIn("/search/suggest.json?q=", urls[0])
        self.assertIn("/search/suggest.json?q=", urls[1])
        self.assertNotEqual(urls[0], urls[1])

        # 5. Windows WPD instance ID with '#' separator extracts VID/PID/serial cleanly
        vid, pid, serial = _extract_vid_pid_serial(r"SWD\WPDBUSENUM\_??_USB#VID_04E8&PID_6860#R5CT99999#{guid}")
        self.assertEqual((vid, pid, serial), ("04E8", "6860", "R5CT99999"))

    def test_mobilax_concurrent_refresh_lock_and_401_retry(self) -> None:
        import base64
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        from unittest.mock import patch

        from backend import db
        from backend.suppliers import auth

        def _make_jwt(exp_ts: int, cid: int = 42) -> str:
            hdr = base64.urlsafe_b64encode(json.dumps({"alg": "HS256"}).encode()).decode().rstrip("=")
            body = base64.urlsafe_b64encode(json.dumps({"id": cid, "exp": exp_ts}).encode()).decode().rstrip("=")
            return f"{hdr}.{body}.sig1234567890"

        expired_jwt = _make_jwt(int(time.time()) - 300)
        fresh_jwt = _make_jwt(int(time.time()) + 3600)
        db.save_session_cookies("mobilax", bearer_token=expired_jwt, refresh_token="rt_single_use_1")

        refresh_calls: list[str] = []

        def fake_pool_request(method: str, url: str, body: bytes | None = None, **_kwargs):
            if "refresh-token" in url:
                payload = json.loads((body or b"{}").decode("utf-8"))
                refresh_calls.append(payload.get("refreshToken", ""))
                time.sleep(0.08)  # Hold lock briefly so sibling threads queue behind us
                return SimpleNamespace(
                    status=200,
                    data=json.dumps({"data": {"token": fresh_jwt, "refreshToken": "rt_single_use_2"}}).encode("utf-8"),
                )
            return SimpleNamespace(status=404, data=b"{}")

        # 4 parallel threads (as in 4-part "Tout chiffrer") MUST fire only ONE refresh POST!
        with patch.object(auth._HTTP_POOL, "request", side_effect=fake_pool_request):
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: auth._sync_refresh_mobilax_token(timeout_sec=3.0), range(4)))

        self.assertEqual(len(refresh_calls), 1, f"Expected exactly 1 refresh call, got {refresh_calls}")
        self.assertEqual(refresh_calls[0], "rt_single_use_1")
        for r in results:
            self.assertEqual(r["token"], fresh_jwt)
            self.assertEqual(r["refresh_token"], "rt_single_use_2")
            self.assertFalse(r["expired"])

        # Now verify verify_supplier_session auto-refreshes & retries once on HTTP 401
        rotated_jwt = _make_jwt(int(time.time()) + 7200)
        probe_calls: list[str] = []

        def fake_http_get(url: str, cookie_header: str, timeout_sec: float, extra_headers=None):
            tok = (extra_headers or {}).get("Authorization", "")
            probe_calls.append(tok)
            if len(probe_calls) == 1:
                return 401, "application/json", '{"error":"Unauthorized"}'
            return 200, "application/json", json.dumps({"data": {"products": [{"name": "Ecran iPhone", "price": 19.9}]}})

        def fake_pool_request_2(method: str, url: str, body: bytes | None = None, **_kwargs):
            return SimpleNamespace(
                status=200,
                data=json.dumps({"data": {"token": rotated_jwt, "refreshToken": "rt_single_use_3"}}).encode("utf-8"),
            )

        mobilax_sup = next(s for s in db.list_suppliers() if s["id"] == "mobilax")
        with (
            patch.object(auth, "_sync_http_get", side_effect=fake_http_get),
            patch.object(auth._HTTP_POOL, "request", side_effect=fake_pool_request_2),
        ):
            chk = asyncio.run(auth.verify_supplier_session(mobilax_sup, timeout_sec=3.0))

        self.assertTrue(chk["active"])
        self.assertEqual(chk["session_state"], "active")
        self.assertEqual(len(probe_calls), 2)
        self.assertIn(fresh_jwt, probe_calls[0])
        self.assertIn(rotated_jwt, probe_calls[1])

    def test_session_zero_lie_contract(self) -> None:
        import base64
        from unittest.mock import patch

        from backend import db
        from backend.classifier import parse_query
        from backend.search_engine import stream_search_events
        from backend.suppliers import auth
        from backend.suppliers.connector import fetch_supplier_offers
        from backend.suppliers.parsers import parse_supplier_response

        def _by_id() -> dict[str, dict]:
            return {s["id"]: s for s in db.list_suppliers()}

        # 1. Initial DB mapping: disconnected (requires_auth + no session), unverified (public/idle)
        initial = _by_id()
        self.assertEqual(initial["deshgsm"]["session_state"], "disconnected")
        self.assertEqual(initial["pieces2mobile"]["session_state"], "unverified")

        # Saved cookie with last_status="idle" must start "unverified", NEVER blindly green
        db.save_session_cookies("utopya", cookie_header="PHPSESSID=freshcookie")
        self.assertEqual(_by_id()["utopya"]["session_state"], "unverified")

        # Active only when runtime status confirms session_active
        db.update_supplier_runtime("utopya", "session_active", 120, message="Session vérifiée")
        self.assertEqual(_by_id()["utopya"]["session_state"], "active")

        # Only affirmative authentication failures require a new sign-in.
        for err_st in ("session_expired", "auth_required", "blocked", "session_error", "timeout", "error"):
            db.update_supplier_runtime("utopya", err_st, 200, message=f"Err {err_st}")
            expected = "expired" if err_st in ("session_expired", "auth_required") else "unverified"
            self.assertEqual(_by_id()["utopya"]["session_state"], expected)

        # Mobilax with expired JWT and no refresh token must be "expired" even if last_status="session_active"
        hdr = base64.urlsafe_b64encode(b'{"alg":"HS256"}').decode().rstrip("=")
        exp_payload = base64.urlsafe_b64encode(
            json.dumps({"id": 7, "exp": int(time.time()) - 600}).encode()
        ).decode().rstrip("=")
        expired_jwt = f"{hdr}.{exp_payload}.sig1234567890"
        db.save_session_cookies("mobilax", bearer_token=expired_jwt)
        db.update_supplier_runtime("mobilax", "session_active", 50)
        self.assertEqual(_by_id()["mobilax"]["session_state"], "expired")

        # 2. DeshGSM probe uses section_id=main-search (NOT suggest.json) & logged-out HTML -> expired
        deshgsm = _by_id()["deshgsm"]
        probe_url = auth._build_verify_probe_url(deshgsm)
        self.assertIn("section_id=main-search", probe_url)
        self.assertNotIn("suggest.json", probe_url)
        db.save_session_cookies("deshgsm", cookie_header="cart_sig=stale")
        deshgsm = _by_id()["deshgsm"]
        deshgsm_logged_out = """
        <article class="premium-product-card">
          <a href="/products/ecran-iphone-14" class="premium-product-card__link">
            <h3 class="premium-product-card__title">Ecran iPhone 14</h3>
          </a>
          <span>Connectez-vous pour voir le prix</span>
        </article>
        """
        with patch.object(auth, "_sync_http_get", return_value=(200, "text/html", deshgsm_logged_out)):
            res_desh = auth._sync_verify_supplier_session(deshgsm, timeout_sec=3.0)
        self.assertFalse(res_desh["active"])
        self.assertEqual(res_desh["session_state"], "expired")

        # 3. AxessPOP: >=4 gated cards + 1 stray promo price still triggers auth_needed -> expired
        axess_cards = "".join(
            f'<li class="ax-prod"><a class="ax-prod__name" href="/p{i}">Piece {i}</a>'
            + ('<div class="ax-prod__price">5,00 €</div>' if i == 0 else "<span>Connectez-vous pour voir les prix</span>")
            + "</li>"
            for i in range(5)
        )
        items_ax, auth_ax = parse_supplier_response("axesspop", axess_cards, "https://www.axesspop.com", "text/html")
        self.assertEqual(len(items_ax), 5)
        self.assertTrue(auth_ax)
        db.save_session_cookies("axesspop", cookie_header="PrestaShop-abc=stale")
        axess_sup = _by_id()["axesspop"]
        with patch.object(auth, "_sync_http_get", return_value=(200, "text/html", axess_cards)):
            res_ax = auth._sync_verify_supplier_session(axess_sup, timeout_sec=3.0)
        self.assertFalse(res_ax["active"])
        self.assertEqual(res_ax["session_state"], "expired")

        # 4. France Access JSON unwrap (rendered_products) -> active with real priced_count
        fa_html = (
            '<div id="js-product-list"><article class="product-miniature">'
            '<h2 class="product-title"><a href="/p1">Ecran iPhone 14 OLED</a></h2>'
            '<span itemprop="price" content="39.90">39,90 €</span>'
            "</article></div>"
        )
        fa_json = json.dumps({"rendered_products": fa_html})
        fa_items, fa_auth = parse_supplier_response("prestashop", fa_json, "https://www.franceaccess.fr", "application/json")
        self.assertFalse(fa_auth)
        self.assertEqual(len(fa_items), 1)
        self.assertAlmostEqual(fa_items[0].price_ht or 0.0, 39.90, places=2)
        fa_sup = _by_id()["france_access"]
        with patch.object(auth, "_sync_http_get", return_value=(200, "application/json", fa_json)):
            res_fa = auth._sync_verify_supplier_session(fa_sup, timeout_sec=3.0)
        self.assertTrue(res_fa["active"])
        self.assertEqual(res_fa["session_state"], "active")
        self.assertEqual(res_fa["priced_count"], 1)

        # 5. A timeout preserves the session and records the verification issue.
        with patch.object(auth, "_sync_http_get", side_effect=urllib3.exceptions.TimeoutError("timed out")):
            res_to = auth._sync_verify_supplier_session(fa_sup, timeout_sec=3.0)
        self.assertFalse(res_to["active"])
        self.assertEqual(res_to["session_state"], "unverified")
        fa_after_to = _by_id()["france_access"]
        self.assertEqual(fa_after_to["session_state"], "unverified")
        self.assertTrue(fa_after_to["last_message"])

        # 6. Connector guard: requires_auth supplier without cookie in live mode returns auth_required immediately
        db.clear_session_cookies("deshgsm")
        deshgsm_nocookie = _by_id()["deshgsm"]
        live_res = asyncio.run(
            fetch_supplier_offers(
                deshgsm_nocookie,
                parse_query("ecran iphone 14"),
                timeout_sec=3.0,
                demo_mode=False,
            )
        )
        self.assertEqual(live_res.status, "auth_required")

        # 7. Demo mode must NEVER overwrite real B2B session states in SQLite
        db.update_supplier_runtime("utopya", "session_expired", 250, message="Expired sentinel")
        db.update_supplier_runtime("france_access", "session_active", 90, message="Real sentinel")

        async def _drain_demo() -> None:
            async for _ev in stream_search_events("ecran iphone 14", mode="demo"):
                pass

        asyncio.run(_drain_demo())
        after_demo = _by_id()
        self.assertEqual(after_demo["utopya"]["last_status"], "session_expired")
        self.assertEqual(after_demo["utopya"]["session_state"], "expired")
        self.assertEqual(after_demo["france_access"]["last_status"], "session_active")
        self.assertEqual(after_demo["france_access"]["session_state"], "active")

    def test_device_visual_timeout_fallback(self) -> None:
        from unittest.mock import patch

        from backend import device_visuals

        with patch.object(device_visuals, "_sync_resolve_device_visual", side_effect=TimeoutError("CDN timeout")):
            res = asyncio.run(device_visuals.resolve_device_visual("Samsung Galaxy S26 Ultra"))

        self.assertFalse(res["found"])
        self.assertTrue(res.get("timeout"))
        self.assertIsInstance(res.get("specs"), dict)
        self.assertIn("6,9", res["specs"].get("screen", ""))

    def test_tout_pour_phone_doofinder_api_and_migration(self) -> None:
        from unittest.mock import patch

        from backend import db
        from backend.classifier import parse_query
        from backend.suppliers import auth, connector
        from backend.suppliers.parsers import (
            parse_supplier_response,
            parse_tout_pour_phone_product_html,
        )

        sample_payload = {
            "count": 4,
            "total": 4,
            "results": [
                {
                    "title": "Écran OLED iPhone 14 + outils",
                    "best_price": 69.9,
                    "price": 69.9,
                    "link": "https://www.tout-pour-phone.com/pieces-detachees-iphone-14/21160-ecran-oled-iphone-14-outils.html",
                    "reference": "3000000226919/3701569346048",
                    "availability": "in stock",
                    "stock_quantity": 5,
                    "dfid": "68c56193f74e9e0cbe8e851e9021bd61@product@1",
                },
                {
                    "title": "Ecran OLED iPhone Xs + outils",
                    "best_price": 59.9,
                    "price": 59.9,
                    "link": "https://www.tout-pour-phone.com/pieces-detachees-iphone-xs/11645-ecran-iphone-xs-3663484116451.html",
                    "reference": "3000000029756/3701344053338",
                    "availability": "in stock",
                    "stock_quantity": 0,
                    "dfid": "68c56193f74e9e0cbe8e851e9021bd61@product@2",
                },
                {
                    "title": "Adhésif écran Samsung Galaxy S26 Ultra",
                    "price": 4.899998,
                    "link": "https://www.tout-pour-phone.com/adh-s26u.html",
                    "reference": "107182199646",
                    "availability": "out of stock",
                    "stock_quantity": 2,
                    "dfid": "68c56193f74e9e0cbe8e851e9021bd61@product@3",
                },
                {
                    "title": "Batterie iPhone Xs",
                    "price": 17.9,
                    "link": "https://www.tout-pour-phone.com/bat-xs.html",
                    "reference": "107082000001",
                    "availability": "",
                    "stock_quantity": 0,
                    "dfid": "68c56193f74e9e0cbe8e851e9021bd61@product@4",
                },
            ],
        }
        sample_json = json.dumps(sample_payload)

        # 1. Direct parser checks: pricing, rounding, SKU, and availability-first stock rules
        items, auth_needed = parse_supplier_response(
            "doofinder",
            sample_json,
            "https://www.tout-pour-phone.com",
            "application/json",
        )
        self.assertFalse(auth_needed)
        self.assertEqual(len(items), 4)
        self.assertEqual(items[0].price_ht, 69.9)
        self.assertEqual(items[0].sku, "3000000226919/3701569346048")
        self.assertTrue(items[0].in_stock)
        self.assertTrue(items[1].in_stock)  # availability == "in stock" overrides stock_quantity == 0 (item 11645)
        self.assertAlmostEqual(items[2].price_ht or 0.0, 4.9, places=2)  # 4.899998 -> 4.9
        self.assertFalse(items[2].in_stock)  # availability == "out of stock"
        self.assertFalse(items[3].in_stock)  # empty availability + stock_quantity == 0 -> False

        # 2. Product page Pro HT (cdcDatalayer) vs Guest HTML parser checks
        pro_product_html = """
        <html><head><script>
        let cdcDatalayer = {
            "pageCategory": "product",
            "event": "view_item",
            "ecommerce": {
                "currency": "EUR",
                "items": [{
                    "item_name": "Ecran OLED iPhone Xs + outils",
                    "item_id": "11645",
                    "price": "39.48",
                    "price_tax_exc": "32.9",
                    "price_tax_inc": "39.48"
                }]
            },
            "google_tag_params": { "ecomm_totalvalue_tax_exc": 32.9 }
        };
        </script></head><body>
        <h1>Ecran OLED iPhone Xs + outils</h1>
        <div class="current-price"><span>32,90 € HT</span></div>
        <div>Prix public : 59,90 € TTC</div>
        <a href="https://www.tout-pour-phone.com/pieces-detachees-iphone-xs/11645-ecran-iphone-xs-3663484116451.html#ce-action=addToCart{}">Ajouter au panier</a>
        </body></html>
        """
        guest_product_html = """
        <html><head><script>
        let cdcDatalayer = {
            "ecommerce": {
                "items": [{
                    "item_name": "Ecran OLED iPhone Xs + outils",
                    "price_tax_exc": "49.92",
                    "price_tax_inc": "59.90"
                }]
            }
        };
        </script></head><body><h1>Ecran OLED iPhone Xs + outils</h1><div>59,90 € TTC</div></body></html>
        """
        pro_info = parse_tout_pour_phone_product_html(pro_product_html, public_ttc=59.9, tva_divisor=1.2)
        self.assertTrue(pro_info["is_pro"])
        self.assertEqual(pro_info["price_ht"], 32.9)
        self.assertTrue(pro_info["in_stock"])

        guest_info = parse_tout_pour_phone_product_html(guest_product_html, public_ttc=59.9, tva_divisor=1.2)
        self.assertFalse(guest_info["is_pro"])
        self.assertEqual(guest_info["price_ht"], 49.92)

        # 3. DB auto-migration upgrades both legacy PrestaShop AND prior Doofinder TTC -> Pro HT mode
        for old_url, old_plat, old_req, old_tax in (
            ("https://www.tout-pour-phone.com/recherche?s={query}", "prestashop", 1, "HT"),
            (db.TOUT_POUR_PHONE_DOOFINDER_URL, "doofinder", 0, "TTC"),
        ):
            with db.get_conn() as conn:
                conn.execute(
                    """
                    UPDATE suppliers
                    SET search_url = ?, platform = ?, requires_auth = ?, price_tax_type = ?, notes = 'old'
                    WHERE id = 'tout_pour_phone'
                    """,
                    (old_url, old_plat, old_req, old_tax),
                )
            db.init_db()
            tpp = db.get_supplier("tout_pour_phone")
            self.assertIsNotNone(tpp)
            self.assertEqual(tpp["platform"], "doofinder")
            self.assertEqual(int(tpp["requires_auth"]), 1)
            self.assertEqual(tpp["price_tax_type"], "HT")
            self.assertIn("eu1-search.doofinder.com/6/68c56193f74e9e0cbe8e851e9021bd61/_search", tpp["search_url"])

        # 4. Zero-lie session verification: disconnected -> expired (guest HTML) -> active (Pro HT HTML)
        tpp = db.get_supplier("tout_pour_phone")
        db.clear_session_cookies("tout_pour_phone")
        chk_disc = auth._sync_verify_supplier_session(tpp, timeout_sec=3.0)
        self.assertFalse(chk_disc["active"])
        self.assertEqual(chk_disc["session_state"], "disconnected")

        guest_i14_html = """
        <html><head><script>
        let cdcDatalayer = {
            "ecommerce": {
                "items": [{
                    "item_name": "Écran OLED iPhone 14 + outils",
                    "price_tax_exc": "58.25",
                    "price_tax_inc": "69.90"
                }]
            }
        };
        </script></head><body><h1>Écran OLED iPhone 14 + outils</h1><div>69,90 € TTC</div></body></html>
        """
        db.save_session_cookies("tout_pour_phone", cookie_header="PHPSESSID=secret_pro_sess; ws-User-Logged=1")
        with patch.object(
            auth,
            "_sync_http_get",
            side_effect=[
                (200, "application/json; charset=utf-8", sample_json),
                (200, "text/html; charset=utf-8", guest_i14_html),
            ],
        ):
            chk_exp = auth._sync_verify_supplier_session(tpp, timeout_sec=3.0)
        self.assertFalse(chk_exp["active"])
        self.assertEqual(chk_exp["session_state"], "expired")

        captured_auth_calls: list[tuple[str, str, dict | None]] = []

        def fake_auth_get(url: str, cookie_header: str, timeout_sec: float, extra_headers=None):
            captured_auth_calls.append((url, cookie_header, extra_headers))
            if "doofinder.com" in url:
                return 200, "application/json; charset=utf-8", sample_json
            return 200, "text/html; charset=utf-8", pro_product_html

        with patch.object(auth, "_sync_http_get", side_effect=fake_auth_get):
            chk = auth._sync_verify_supplier_session(tpp, timeout_sec=3.0)

        self.assertTrue(chk["active"])
        self.assertEqual(chk["session_state"], "active")
        self.assertEqual(chk["priced_count"], 1)
        self.assertEqual(len(captured_auth_calls), 2)
        df_url, df_cookie, df_hdrs = captured_auth_calls[0]
        html_url, html_cookie, html_hdrs = captured_auth_calls[1]
        self.assertIn("eu1-search.doofinder.com/6/68c56193f74e9e0cbe8e851e9021bd61/_search", df_url)
        self.assertEqual(df_cookie, "")  # NEVER leak PrestaShop cookies to Doofinder
        self.assertEqual((df_hdrs or {}).get("Origin"), "https://www.tout-pour-phone.com")
        self.assertIn("tout-pour-phone.com", html_url)
        self.assertEqual(html_cookie, "PHPSESSID=secret_pro_sess; ws-User-Logged=1")
        self.assertIn("text/html", (html_hdrs or {}).get("Accept", ""))

        # 5. Hybrid connector fetch: Doofinder finds product 11645 + HTML yields exact 32.90 € HT & in_stock=True
        captured_conn_calls: list[tuple[str, str, dict | None]] = []

        def fake_conn_get(url: str, cookie_header: str, timeout_sec: float, extra_headers=None):
            captured_conn_calls.append((url, cookie_header, extra_headers))
            if "doofinder.com" in url:
                return 200, "application/json; charset=utf-8", sample_json
            return 200, "text/html; charset=utf-8", pro_product_html

        with patch.object(connector, "_sync_http_get", side_effect=fake_conn_get):
            res = asyncio.run(
                connector.fetch_supplier_offers(
                    tpp,
                    parse_query("écran iphone xs"),
                    timeout_sec=3.0,
                    demo_mode=False,
                )
            )

        self.assertEqual(res.status, "ok")
        self.assertEqual(len(res.offers), 1)
        self.assertEqual(res.offers[0]["product_title"], "Ecran OLED iPhone Xs + outils")
        self.assertAlmostEqual(res.offers[0]["price_ht"], 32.9, places=2)
        self.assertTrue(res.offers[0]["in_stock"])
        self.assertEqual(len(captured_conn_calls), 2)
        self.assertEqual(captured_conn_calls[0][1], "")
        self.assertEqual(captured_conn_calls[1][1], "PHPSESSID=secret_pro_sess; ws-User-Logged=1")

        # Expired session (guest HTML only) must fail strictly with auth_required and leak 0 public offers
        with patch.object(
            connector,
            "_sync_http_get",
            side_effect=[
                (200, "application/json; charset=utf-8", sample_json),
                (200, "text/html; charset=utf-8", guest_product_html),
            ],
        ):
            res_exp = asyncio.run(
                connector.fetch_supplier_offers(
                    tpp,
                    parse_query("écran iphone xs"),
                    timeout_sec=3.0,
                    demo_mode=False,
                )
            )
        self.assertEqual(res_exp.status, "auth_required")
        self.assertEqual(res_exp.offers, [])

    def test_mobilax_empty_search_never_flips_red_and_cache_arriere(self) -> None:
        import base64
        from unittest.mock import patch

        from backend import db
        from backend.classifier import parse_query, title_matches_query
        from backend.search_engine import stream_search_events
        from backend.suppliers import connector
        from backend.suppliers.parsers import parse_mobilax_json

        def _make_jwt(payload_obj: dict) -> str:
            hdr = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
            body = base64.urlsafe_b64encode(json.dumps(payload_obj).encode()).decode().rstrip("=")
            return f"{hdr}.{body}.sig1234567890"

        valid_jwt = _make_jwt({"id": 54321, "exp": int(time.time()) + 3600})
        db.save_session_cookies("mobilax", bearer_token=valid_jwt, refresh_token="rt_ok", customer_id=54321)
        db.update_supplier_runtime("mobilax", "session_active", 80, message="Session vérifiée")

        mobilax_sup = db.get_supplier("mobilax")
        pq_va = parse_query("vitre arrière samsung galaxy s26 ultra")

        # 1. Authenticated Mobilax response with 0 matching parts MUST return "empty" (NEVER "auth_required")
        unrelated_json = json.dumps(
            {
                "data": {
                    "products": [
                        {"id": 1, "name": "Autre Produit", "price": 12.0, "quantity": 5, "url": "autre-produit"}
                    ]
                }
            }
        )
        with patch.object(connector, "_sync_http_get", return_value=(200, "application/json", unrelated_json)):
            res_empty = asyncio.run(
                connector.fetch_supplier_offers(mobilax_sup, pq_va, timeout_sec=3.0, demo_mode=False)
            )
        self.assertEqual(res_empty.status, "empty")

        # Running live SSE stream where Mobilax yields 0 matching offers must keep Mobilax GREEN!
        with db.get_conn() as conn:
            conn.execute("UPDATE suppliers SET enabled = CASE WHEN id = 'mobilax' THEN 1 ELSE 0 END")

        async def _drain_live() -> None:
            async for _ev in stream_search_events(
                "vitre arrière samsung galaxy s26 ultra", force_refresh=True, mode="live"
            ):
                pass

        with patch.object(connector, "_sync_http_get", return_value=(200, "application/json", unrelated_json)):
            asyncio.run(_drain_live())

        self.assertEqual(db.get_supplier("mobilax")["session_state"], "active")

        # 2. parse_mobilax_json: anonymous (no price keys) vs authenticated unpriced (price=0/null) vs price_ht
        anon_json = json.dumps({"data": {"products": [{"id": 10, "name": "Ecran iPhone 14", "url": "e-14"}]}})
        items_anon, auth_anon = parse_mobilax_json(anon_json, "https://www.mobilax.fr")
        self.assertTrue(auth_anon)
        self.assertEqual(len(items_anon), 1)

        unpriced_auth_json = json.dumps(
            {
                "data": {
                    "products": [
                        {"id": 11, "name": "Produit à venir A", "price": 0, "url": "p-a"},
                        {"id": 12, "name": "Produit à venir B", "price": None, "url": "p-b"},
                    ]
                }
            }
        )
        items_unp, auth_unp = parse_mobilax_json(unpriced_auth_json, "https://www.mobilax.fr")
        self.assertFalse(auth_unp)
        self.assertEqual(len(items_unp), 2)

        alt_key_json = json.dumps(
            {"data": {"products": [{"id": 13, "name": "Ecran OLED", "price_ht": 25.5, "url": "oled"}]}}
        )
        items_alt, auth_alt = parse_mobilax_json(alt_key_json, "https://www.mobilax.fr")
        self.assertFalse(auth_alt)
        self.assertEqual(items_alt[0].price_ht, 25.5)

        # 3. Cache Arrière matching & Mobilax vitre_arriere search fallback
        cache_title = "Cache Arrière Original Samsung Galaxy S26 Ultra S948 GH82-38884A Noir"
        self.assertTrue(title_matches_query(cache_title, pq_va))

        called_urls: list[str] = []
        cache_hit_json = json.dumps(
            {
                "data": {
                    "products": [
                        {
                            "id": 49901,
                            "name": cache_title,
                            "price": 29.9,
                            "quantity": 4,
                            "url": "cache-arriere-original-samsung-galaxy-s26-ultra",
                        }
                    ]
                }
            }
        )

        def fake_mobilax_get(url: str, cookie_header: str, timeout_sec: float, extra_headers=None):
            called_urls.append(url)
            if "cache%20arriere%20samsung%20galaxy%20s26%20ultra" in url:
                return 200, "application/json", cache_hit_json
            return 200, "application/json", json.dumps({"data": {"products": []}})

        with patch.object(connector, "_sync_http_get", side_effect=fake_mobilax_get):
            res_cache = asyncio.run(
                connector.fetch_supplier_offers(mobilax_sup, pq_va, timeout_sec=3.0, demo_mode=False)
            )

        self.assertTrue(
            any("cache%20arriere%20samsung%20galaxy%20s26%20ultra" in u for u in called_urls),
            f"Expected cache arriere query in {called_urls}",
        )
        self.assertEqual(res_cache.status, "ok")
        self.assertEqual(len(res_cache.offers), 1)
        self.assertEqual(res_cache.offers[0]["product_title"], cache_title)
        self.assertAlmostEqual(res_cache.offers[0]["price_ht"], 29.9, places=2)

        # 4. customer_id persistence even when JWT payload has no numeric id, preserved on merge_existing=True
        jwt_no_id_1 = _make_jwt({"email": "shop@station-m.fr", "exp": int(time.time()) + 3600})
        jwt_no_id_2 = _make_jwt({"email": "shop@station-m.fr", "exp": int(time.time()) + 7200})
        db.clear_session_cookies("mobilax")
        db.save_session_cookies("mobilax", bearer_token=jwt_no_id_1, refresh_token="rt_1", customer_id=77889)
        self.assertEqual(db.get_session_bearer_info("mobilax").get("customer_id"), 77889)
        db.save_session_cookies("mobilax", bearer_token=jwt_no_id_2, refresh_token="rt_2", merge_existing=True)
        info_after_merge = db.get_session_bearer_info("mobilax")
        self.assertEqual(info_after_merge.get("customer_id"), 77889)
        self.assertEqual(info_after_merge.get("token"), jwt_no_id_2)

    def test_world_mobile_removed_and_lcd_phone_migrated(self) -> None:
        from backend import db

        # Simulate an older shop SQLite database with dead world_mobile and outdated lcd_phone URLs
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO suppliers (id, name, base_url, search_url, login_url, platform, enabled, requires_auth, price_tax_type, priority, notes)
                VALUES ('world_mobile', 'World-Mobile', 'https://world-mobile.fr', 'https://world-mobile.fr/recherche?s={query}', 'https://world-mobile.fr/connexion', 'generic', 1, 1, 'HT', 6, 'old')
                """
            )
            conn.execute(
                """
                UPDATE suppliers
                SET login_url = 'https://lcd-phone.com/fr/customer/account/login/',
                    search_url = 'https://lcd-phone.com/fr/catalogsearch/result/?q={query}',
                    platform = 'magento'
                WHERE id = 'lcd_phone'
                """
            )

        db.init_db()

        self.assertIsNone(db.get_supplier("world_mobile"))
        lcd = db.get_supplier("lcd_phone")
        self.assertIsNotNone(lcd)
        self.assertEqual(lcd["login_url"], "https://lcd-phone.com/fr/connexion")
        self.assertEqual(lcd["search_url"], "https://lcd-phone.com/fr/recherche?controller=search&s={query}")
        self.assertEqual(lcd["platform"], "prestashop")

    def test_eight_new_wholesalers_config_parsers_and_sessions(self) -> None:
        from unittest.mock import patch

        from backend import db
        from backend.classifier import parse_query, title_matches_query
        from backend.suppliers import auth
        from backend.suppliers.parsers import (
            RawProduct,
            parse_bricophone_json,
            parse_doofinder_json,
            parse_foneday_json,
            parse_melectronique_html,
            parse_supplier_response,
        )

        # 1. All 8 new wholesalers are seeded disabled by default with non-empty login_url & search_url
        new_ids = (
            "world_itech",
            "sosav",
            "brico_phone",
            "m_electronique",
            "foneday",
            "cpix",
            "horepa",
            "mypart",
        )
        all_sups = {s["id"]: s for s in db.list_suppliers()}
        for sid in new_ids:
            self.assertIn(sid, all_sups)
            sup = all_sups[sid]
            self.assertEqual(int(sup["enabled"]), 0, f"{sid} must default to disabled")
            self.assertTrue(sup["login_url"].startswith("https://"), f"{sid} login_url invalid")
            self.assertTrue(sup["search_url"].startswith("https://"), f"{sid} search_url invalid")

        # 2. Brico-Phone JSON parser + strict filter (excludes gaskets)
        brico_json = json.dumps(
            {
                "ok": True,
                "search_id": "srch_abc",
                "products": [
                    {
                        "sku": "IP_14_70_N",
                        "ps_id": 24315,
                        "title": "Ecran ITC Incell pour iPhone 14 - Premier Prix",
                        "url": "https://www.brico-phone.com/24315-ecran-itc-incell-pour-iphone-14-premier-prix.html",
                        "price": 34.9,
                        "stock": 12,
                        "stock_tone": "ok",
                    },
                    {
                        "sku": "IP_14_STICKAV",
                        "ps_id": 23974,
                        "title": "Joint d'étanchéité pour écran d'iPhone 14, 16e et 17e",
                        "url": "https://www.brico-phone.com/23974-joint-d-etancheite-pour-ecran-d-iphone-14.html",
                        "price": 4.9,
                        "stock": 0,
                        "stock_tone": "out",
                    },
                ],
            }
        )
        items, auth_req = parse_supplier_response("bricophone", brico_json, "https://www.brico-phone.com", "application/json")
        self.assertFalse(auth_req)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].price_ht, 34.9)
        self.assertTrue(items[0].in_stock)
        self.assertFalse(items[1].in_stock)
        q14 = parse_query("écran iphone 14")
        self.assertTrue(title_matches_query(items[0].title, q14))
        self.assertFalse(title_matches_query(items[1].title, q14))

        # 3. M-Electronique HTML parser: unauth empty price, SESSION INACTIVE, and authenticated HT prices
        melec_empty = """
        <article class="media media-8265">
          <div class="media-heading"><a href="/fr/iphone-14/ecran-service-pack-iphone-14_-b.html">ECRAN SERVICE PACK IPHONE 14</a></div>
          <div class="media-body"><div class="price">  </div></div>
        </article>
        """
        items, auth_req = parse_melectronique_html(melec_empty, "https://m-electronique.fr")
        self.assertFalse(auth_req)
        self.assertEqual(len(items), 1)
        self.assertIsNone(items[0].price_ht)
        self.assertEqual(items[0].sku, "8265")

        items_inact, auth_inact = parse_melectronique_html('<div class="error">SESSION INACTIVE !</div>', "https://m-electronique.fr")
        self.assertTrue(auth_inact)
        self.assertEqual(items_inact, [])

        melec_auth = """
        <article class="media media-4547">
          <div class="media-heading"><a href="/fr/iphone-14/ecran-refurb-iphone-14_-b.html">ECRAN REFURB IPHONE 14</a></div>
          <div class="media-body"><div class="price">24,50 € HT</div></div>
        </article>
        """
        items, auth_req = parse_supplier_response("melectronique", melec_auth, "https://m-electronique.fr", "text/html")
        self.assertFalse(auth_req)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].price_ht, 24.5)
        self.assertEqual(items[0].url, "https://m-electronique.fr/fr/iphone-14/ecran-refurb-iphone-14_-b.html")

        # 4. Foneday parser & English part category matching
        foneday_hits = [
            {"id": 12956, "sku": "0101800735B", "title": "FDX Elite Display For iPhone 14 | In-Cell | Black", "slug": "fdx-elite-display-for-iphone-14-in-cell-black"},
            {"id": 12957, "sku": "0101800999B", "title": "FDX Battery For iPhone 14", "slug": "fdx-battery-for-iphone-14"},
        ]
        items_fd_locked, auth_fd_locked = parse_foneday_json(
            foneday_hits,
            {"articlePriceInfos": {"0101800735B": {"price": "?", "discountprice": "?"}, "0101800999B": {"price": "?"}}},
        )
        self.assertTrue(auth_fd_locked)
        self.assertEqual(len(items_fd_locked), 2)
        self.assertIsNone(items_fd_locked[0].price_ht)

        items_fd_ok, auth_fd_ok = parse_foneday_json(
            foneday_hits,
            {"articlePriceInfos": {"0101800735B": {"price": "19.90", "discountprice": "16.50"}, "0101800999B": {"price": "11.20", "discountprice": ""}}},
            {"articleStockInfos": {"0101800735B": {"stock": 24, "stockdisplay": "24"}, "0101800999B": {"stock": 0, "stockdisplay": "Out"}}},
        )
        self.assertFalse(auth_fd_ok)
        self.assertEqual(items_fd_ok[0].price_ht, 16.5)
        self.assertEqual(items_fd_ok[0].url, "https://foneday.shop/fr/article/fdx-elite-display-for-iphone-14-in-cell-black")
        self.assertTrue(items_fd_ok[0].in_stock)
        self.assertEqual(items_fd_ok[1].price_ht, 11.2)
        self.assertFalse(items_fd_ok[1].in_stock)

        self.assertTrue(title_matches_query("Charging Port Flex For iPhone 14", parse_query("connecteur charge iphone 14")))
        self.assertTrue(title_matches_query("Back Cover For iPhone 14 Midnight", parse_query("vitre arriere iphone 14")))
        self.assertTrue(title_matches_query("FDX Battery For iPhone 14", parse_query("batterie iphone 14")))
        self.assertTrue(title_matches_query("FDX Elite Display For iPhone 14 | In-Cell | Black", q14))

        # 5. World iTech Doofinder v6 response parsing
        wi_json = json.dumps(
            {
                "total": 2,
                "results": [
                    {
                        "title": "Écran iPhone 14 Incell + outils",
                        "best_price": 34.9,
                        "link": "https://www.world-itech.com/fr/123-ecran-iphone-14.html",
                        "availability": "in stock",
                        "reference": "WI-14-LCD",
                    }
                ],
            }
        )
        items_wi, auth_wi = parse_doofinder_json(wi_json, "https://www.world-itech.com")
        self.assertFalse(auth_wi)
        self.assertEqual(len(items_wi), 1)
        self.assertEqual(items_wi[0].price_ht, 34.9)

        # 6. Zero-lie session verification contract on Foneday & M-Electronique
        foneday_sup = db.get_supplier("foneday")
        res_disc = auth._sync_verify_supplier_session(foneday_sup)
        self.assertEqual(res_disc["session_state"], "disconnected")
        self.assertFalse(res_disc["active"])

        db.save_session_cookies("foneday", cookie_header="foneday_session=bad; XSRF-TOKEN=badtok")
        with patch.object(
            auth,
            "_sync_fetch_foneday",
            return_value=(200, [RawProduct("FDX Display For iPhone 14", None, "https://foneday.shop/fr/a")], True, ""),
        ):
            res_exp = auth._sync_verify_supplier_session(foneday_sup)
            self.assertEqual(res_exp["session_state"], "expired")
            self.assertFalse(res_exp["active"])

        with patch.object(
            auth,
            "_sync_fetch_foneday",
            return_value=(200, [RawProduct("FDX Display For iPhone 14", 16.5, "https://foneday.shop/fr/a")], False, ""),
        ):
            res_act = auth._sync_verify_supplier_session(foneday_sup)
            self.assertEqual(res_act["session_state"], "active")
            self.assertTrue(res_act["active"])
            self.assertEqual(res_act["priced_count"], 1)

        melec_sup = db.get_supplier("m_electronique")
        db.save_session_cookies("m_electronique", cookie_header="PHPSESSID=testmelec")
        with patch.object(auth, "_sync_http_get", return_value=(200, "text/html", melec_empty)):
            res_m_exp = auth._sync_verify_supplier_session(melec_sup)
            self.assertEqual(res_m_exp["session_state"], "unverified")
            self.assertFalse(res_m_exp["active"])
        with patch.object(auth, "_sync_http_get", return_value=(200, "text/html", melec_auth)):
            res_m_act = auth._sync_verify_supplier_session(melec_sup)
            self.assertEqual(res_m_act["session_state"], "active")
            self.assertTrue(res_m_act["active"])
            self.assertEqual(res_m_act["priced_count"], 1)

        # 7. Auto-migration of existing shop SQLite database without the 8 new wholesalers
        with db.get_conn() as conn:
            conn.executemany("DELETE FROM suppliers WHERE id = ?", [(sid,) for sid in new_ids])
            conn.execute("UPDATE suppliers SET notes = 'custom shop note' WHERE id = 'deshgsm'")
        db.init_db()
        migrated = {s["id"]: s for s in db.list_suppliers()}
        for sid in new_ids:
            self.assertIn(sid, migrated)
            self.assertEqual(int(migrated[sid]["enabled"]), 0)
        self.assertEqual(migrated["deshgsm"]["notes"], "custom shop note")

    def test_quote_warranty_rules_and_single_page_print_layout(self) -> None:
        import shutil
        import subprocess

        root = Path(__file__).resolve().parent.parent
        html_text = (root / "frontend" / "index.html").read_text(encoding="utf-8")
        css_text = (root / "frontend" / "styles.css").read_text(encoding="utf-8")
        js_text = (root / "frontend" / "app.js").read_text(encoding="utf-8")

        # 1. Dedicated A4 print sheet & isolation CSS checks
        self.assertIn('id="printQuoteSheet"', html_text)
        self.assertIn("size: A4 portrait", css_text)
        self.assertIn("body > *:not(#printQuoteSheet)", css_text)
        self.assertNotIn("<img", js_text[js_text.index("function renderPrintQuoteSheet") : js_text.index("function printCartQuote")])

        # 2. Live JS verification via Node (original vs mixed vs compatible warranty + print HTML output)
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required for frontend verification")
        node_script = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const printSheet = { innerHTML: '' };
const ctx = vm.createContext({
  Date, Math, Number, String, Array, Set, JSON, encodeURIComponent,
  document: {
    addEventListener() {},
    querySelector(sel) { return sel === '#printQuoteSheet' ? printSheet : null; },
    querySelectorAll() { return []; },
  },
  window: { addEventListener() {}, open() {}, print() {} },
  localStorage: { getItem() { return null; }, setItem() {} },
  navigator: { clipboard: { writeText: async () => {} } },
});

const code = fs.readFileSync('frontend/app.js', 'utf8').split(/\r?\n\(async function init\(\)/)[0];
const quoteApi = vm.runInContext(
  code + '\n;({ state, isOriginalQualityTier, buildWarrantyNoticeText, buildCartQuoteText, renderPrintQuoteSheet, computeCartSummary, refreshRecommendation, tierBounds });',
  ctx
);

quoteApi.state.settings = { shop_name: 'STATION M', tva_rate: '20' };
quoteApi.state.cartBundleEnabled = true;
quoteApi.state.cartBundleDiscount = 15;

// A. All original parts (user S26 Ultra exact scenario: 215 + 60 + 75 - 30 = 320)
quoteApi.state.cart = [
  { part_label: 'Écran', device_model: 'samsung galaxy s26 ultra', quality_tier: 'original', quality_label: 'Original / Service Pack', client_price_ttc: 215 },
  { part_label: 'Batterie', device_model: 'samsung galaxy s26 ultra', quality_tier: 'original', quality_label: 'Origine / Service Pack', client_price_ttc: 60 },
  { part_label: 'Vitre arrière', device_model: 'samsung galaxy s26 ultra', quality_tier: 'original', quality_label: 'Origine / Service Pack', client_price_ttc: 75 },
];
const txtOrig = quoteApi.buildCartQuoteText();
assert(txtOrig.includes('TOTAL CLIENT TTC (pose comprise) : 320 €'));
assert(txtOrig.includes("remplacement par pièce d'origine uniquement"));
assert(txtOrig.includes('47 Rue du Maréchal Foch, 78250 Meulan-en-Yvelines'));

// Check A4 print HTML for all-original cart: NO <img> smartphone photo, includes 'Incluse (origine)'
quoteApi.renderPrintQuoteSheet();
assert(!printSheet.innerHTML.includes('<img'), 'Print quote must NOT contain any smartphone image');
assert(printSheet.innerHTML.includes('DEVIS DE RÉPARATION'));
assert(printSheet.innerHTML.includes('Incluse (origine)'));
assert(!printSheet.innerHTML.includes('Non incluse'));
assert(printSheet.innerHTML.includes('320,00 €'));

// B. Mixed cart (1 original + 1 compatible OLED)
quoteApi.state.cart = [
  { part_label: 'Écran', device_model: 'iphone 14', quality_tier: 'oled_compatible', quality_label: 'OLED Compatible', client_price_ttc: 70 },
  { part_label: 'Batterie', device_model: 'iphone 14', quality_tier: 'original', quality_label: 'Origine / Service Pack', client_price_ttc: 65 },
];
const txtMix = quoteApi.buildCartQuoteText();
assert(txtMix.includes("uniquement sur la/les pièce(s) d'origine (hors pièces compatibles)"));
quoteApi.renderPrintQuoteSheet();
assert(printSheet.innerHTML.includes('Incluse (origine)'));
assert(printSheet.innerHTML.includes('Non incluse'));

// C. Compatible-only cart -> MUST NOT promise warranty included
quoteApi.state.cart = [
  { part_label: 'Écran', device_model: 'iphone 14', quality_tier: 'premier_prix', quality_label: 'LCD Premier prix', client_price_ttc: 40 },
];
const txtComp = quoteApi.buildCartQuoteText();
assert(!txtComp.includes('Garantie atelier Station M incluse'));
assert(txtComp.includes('non incluse sur pièce compatible'));
quoteApi.renderPrintQuoteSheet();
assert(!printSheet.innerHTML.includes('Incluse (origine)'));
assert(printSheet.innerHTML.includes('Non incluse'));

// D. A pack and a manual discount share the same per-repair floor.
quoteApi.state.cartManualDiscount = 50;
assert.strictEqual(quoteApi.computeCartSummary().totalTtc, 40);
quoteApi.state.cart.push({client_price_ttc: 55, minimum_price_ttc: 45});
const summary = quoteApi.computeCartSummary();
assert.strictEqual(summary.totalTtc, 85);
assert.strictEqual(summary.bundleDiscount, 10);
assert.strictEqual(summary.manualDiscount, 0);
assert(summary.discountLimited);

// E. Changing the original's price on the Redmi 13C moves the recommendation.
const tiers = [40,45,50,55].map((price,i) => ({
  client_price_ttc:price, rank:i+1, in_stock_count:1, net_margin_ttc:20,
  quality_weight:1+i*0.2, base_badge:'Gamme', quality_tier:String(i)
}));
quoteApi.state.currentTiers=tiers;
assert.deepStrictEqual(Array.from(quoteApi.tierBounds(tiers[1])), [45,45]);
quoteApi.refreshRecommendation(tiers);
assert(tiers[3].recommended);
tiers[3].client_price_ttc=60;
quoteApi.refreshRecommendation(tiers);
assert(tiers[2].recommended && !tiers[3].recommended);
assert.strictEqual(tiers[3].badge, 'Gamme');
"""
        proc = subprocess.run(
            [node_bin, "-e", node_script],
            cwd=str(root),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Node quote check failed: {proc.stderr or proc.stdout}")

    def test_history_recording_and_multi_part_usb_persistence(self) -> None:
        from unittest.mock import patch
        from backend import db, main
        from backend.search_engine import stream_search_events

        root = Path(__file__).resolve().parent.parent

        # 1. api_multi_part_stream (mode="demo") persists all 4 parts in search_history
        #    and exactly 1 search_events row per part (no duplicates from draft saves).
        async def _run_multi():
            resp = await main.api_multi_part_stream(
                model="Samsung Galaxy S26 Ultra",
                refresh=False,
                mode="demo",
            )
            chunks = []
            async for chunk in resp.body_iterator:
                chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
            return "".join(chunks)

        multi_out = asyncio.run(_run_multi())
        self.assertIn("event: multi_done", multi_out)

        hist = asyncio.run(main.api_history(limit=30))
        self.assertEqual(len(hist), 4)
        self.assertEqual(
            {h["part_category"] for h in hist},
            {"ecran", "batterie", "connecteur", "vitre_arriere"},
        )
        for h in hist:
            self.assertGreater(h["offers_count"], 0)
            self.assertIsNotNone(h["best_client_price"])

        with db.get_conn() as conn:
            ev_rows = conn.execute(
                "SELECT query_key, COUNT(*) AS cnt FROM search_events GROUP BY query_key"
            ).fetchall()
        self.assertEqual(len(ev_rows), 4)
        for row in ev_rows:
            self.assertEqual(row["cnt"], 1, f"Duplicate search_events for {row['query_key']}")

        # 2. Early generator cancellation (right after first supplier_update / cache_hit)
        #    still persists search_history via finally without raising.
        async def _run_early_close():
            gen = stream_search_events("écran iphone 16 pro max", force_refresh=True, mode="demo")
            try:
                seen = 0
                async for ev_chunk in gen:
                    if "event: supplier_update" in ev_chunk or "event: cache_hit" in ev_chunk:
                        seen += 1
                        if seen >= 2:
                            break
            finally:
                await gen.aclose()

        asyncio.run(_run_early_close())
        hist_after_cancel = db.list_search_history(limit=30)
        self.assertIn("ecran:iphone 16 pro max", {h["query_key"] for h in hist_after_cancel})

        # 3. An exception in db.record_price_history does not block record_search_history or done
        async def _run_broken_price_history():
            gen = stream_search_events("batterie iphone 15 pro", force_refresh=True, mode="live")
            out = []
            async for ev_chunk in gen:
                out.append(ev_chunk)
            return "".join(out)

        with patch.object(db, "record_price_history", side_effect=RuntimeError("disk glitch")):
            broken_out = asyncio.run(_run_broken_price_history())
        self.assertIn("event: done", broken_out)
        self.assertIn("batterie:iphone 15 pro", {h["query_key"] for h in db.list_search_history(limit=30)})

        # 4. Concurrent SQLite stress test (18 threads) with zero OperationalError
        errors: list[tuple[int, str, str]] = []

        def _worker(idx: int) -> None:
            try:
                for step in range(12):
                    db.update_supplier_runtime("deshgsm", "session_active", 90 + step, message=f"ok {idx}-{step}")
                    db.record_search_history(
                        f"écran s26 {idx}",
                        f"ecran:s26_{idx}",
                        "ecran",
                        f"s26_{idx}",
                        4,
                        215.0,
                        record_event=(step == 0),
                    )
                    db.get_cache_stats()
                    db.list_search_history(30)
            except Exception as exc:  # noqa: BLE001
                errors.append((idx, type(exc).__name__, str(exc)))

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(18)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [], f"Concurrent SQLite errors encountered: {errors}")

        # 5. Static frontend checks for resilient history loading & single-leader USB SSE sync
        app_js = (root / "frontend" / "app.js").read_text(encoding="utf-8")
        index_html = (root / "frontend" / "index.html").read_text(encoding="utf-8")
        for token in (
            "Promise.allSettled",
            "BroadcastChannel",
            "navigator.locks",
            "visibilitychange",
            "pagehide",
            "retryHistoryBtn",
            "refreshHistoryBtn",
            "HISTORY_PART_LABELS",
            'cache: fetchOpts.cache || "no-store"',
        ):
            self.assertIn(token, app_js, f"Missing '{token}' in frontend/app.js")
        self.assertIn("?v=3.13", index_html)
        self.assertIn('id="refreshHistoryBtn"', index_html)

    def test_compact_counter_ux_above_the_fold_controls(self) -> None:
        root = Path(__file__).resolve().parent.parent
        html_text = (root / "frontend" / "index.html").read_text(encoding="utf-8")
        css_text = (root / "frontend" / "styles.css").read_text(encoding="utf-8")
        js_text = (root / "frontend" / "app.js").read_text(encoding="utf-8")

        for html_id in (
            "sessionsToggleBtn",
            "toggleFiltersBtn",
            "filtersDrawer",
            "toggleSupplierPillsBtn",
            "toggleCartDrawerBtn",
            "cartDockTotal",
            "toggleVisualAsideBtn",
            "?v=3.13",
        ):
            self.assertIn(html_id, html_text, f"Missing '{html_id}' in frontend/index.html")

        for js_sym in (
            "setFiltersOpen",
            "setSessionsDrawerOpen",
            "setSupplierPillsOpen",
            "setCartExpanded",
            "setHasSearchResults",
        ):
            self.assertIn(js_sym, js_text, f"Missing '{js_sym}' in frontend/app.js")

        # Results workspace must precede repair cart panel so prices sit directly below the command strip
        self.assertLess(html_text.index('id="resultsWorkspace"'), html_text.index('id="repairCartPanel"'))
        self.assertIn("position: fixed;", css_text[css_text.index(".repair-cart-panel") : css_text.index(".repair-cart-panel") + 280])
        self.assertIn(".sessions-bar.is-collapsed", css_text)
        self.assertIn(".supplier-pills.is-collapsed", css_text)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr))", css_text)


if __name__ == "__main__":
    unittest.main()


