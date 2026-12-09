"""Supplier session lifecycle and request limits, using local data and fake suppliers."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import urllib3

from backend import db
from backend.classifier import parse_query
from backend.search_engine import stream_search_events
from backend.suppliers import auth, connector
from backend.suppliers.traffic import SupplierPaused, SupplierPool, retry_time, supplier_scope


LOGIN_FORM = '<form action="/connexion"><input type="email"><input type="password"></form>'
LOGIN_PAGE = '<main><h1>Identifiez-vous</h1>' + LOGIN_FORM + '</main>'


class SupplierSessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        paths = patch.multiple(db, DATA_DIR=data, SESSIONS_DIR=data / "sessions", DB_PATH=data / "shop.db")
        paths.start()
        self.addCleanup(paths.stop)
        db.init_db()
        self.shop = db.get_supplier("utopya")

    def test_lcd_phone_guest_search_requires_pro_session(self):
        shop = db.get_supplier("lcd_phone")
        db.save_session_cookies(shop["id"], cookie_header="sid=stale")
        guest_page = """
        <main>
          <h1>Recherche : « iphone 13 »</h1>
          <span class="bt">Prix et stock réservés aux professionnels</span>
          <a href="/fr/connexion">Se connecter</a>
        </main>
        """
        response = (200, "text/html", guest_page)
        with patch.object(connector, "_sync_http_get", return_value=response):
            result = asyncio.run(connector.fetch_supplier_offers(shop, parse_query("écran iPhone 13")))
        self.assertEqual(result.status, "auth_required")
        self.assertEqual(result.offers, [])
        with patch.object(auth, "_sync_http_get", return_value=response):
            check = auth._sync_verify_supplier_session(shop)
        self.assertEqual(check["session_state"], "expired")

    def test_lcd_phone_live_search_reads_pro_prices_and_availability(self):
        shop = db.get_supplier("lcd_phone")
        db.save_session_cookies(shop["id"], cookie_header="sid=pro")
        page = """
        <div id="js-product-list">
          <div class="product-miniature js-product-miniature" data-id-product="11940">
            <article class="product-container product-style">
              <h5 class="product-name"><a href="/fr/pieces/zy.html">Ecran iPhone 13 (Incell) ZY</a></h5>
              <div class="product-availability"><span class="available">1459 En stock</span></div>
              <div class="product-price-and-shipping">
                <span>Prix catalogue 15,13&nbsp;€</span>
                <span class="price product-price" aria-label="Prix">11,50&nbsp;€</span>
              </div>
            </article>
          </div>
          <div class="product-miniature js-product-miniature" data-id-product="42888">
            <article class="product-container product-style">
              <h5 class="product-name"><a href="/fr/pieces/dd.html">Ecran iPhone 13 (Soft OLED) DD</a></h5>
              <div class="product-availability"><span class="lcd-reassort">Arrivage ≈ 12/2026</span></div>
              <div class="product-price-and-shipping">
                <span>Prix catalogue 36,45&nbsp;€</span>
                <span class="price product-price" aria-label="Prix">27,70&nbsp;€</span>
                <button class="add-to-cart" style="display: none">Ajouter au panier</button>
              </div>
            </article>
          </div>
        </div>
        """
        response = (200, "text/html", page)
        with patch.object(connector, "_sync_http_get", return_value=response) as request:
            result = asyncio.run(connector.fetch_supplier_offers(shop, parse_query("écran iPhone 13")))
        self.assertEqual(result.status, "ok")
        self.assertEqual(request.call_args.args[1], "sid=pro")
        self.assertEqual(
            [(offer["sku"], offer["price_ht"], offer["in_stock"]) for offer in result.offers],
            [("11940", 11.50, True), ("42888", 27.70, False)],
        )
        with patch.object(auth, "_sync_http_get", return_value=response):
            check = auth._sync_verify_supplier_session(shop)
        self.assertEqual(check["priced_count"], 2)

    def test_live_search_distinguishes_login_gate_from_empty_for_every_b2b_supplier(self):
        shops = [shop for shop in db.list_suppliers() if shop["requires_auth"]]
        with db.get_conn() as conn:
            conn.execute("UPDATE suppliers SET enabled = requires_auth")
        for shop in shops:
            if shop["id"] == "mobilax":
                payload = base64.urlsafe_b64encode(json.dumps({"id": 13, "exp": time.time() + 600}).encode())
                token = f'eyJhbGciOiJIUzI1NiJ9.{payload.decode().rstrip("=")}.testsignature'
                db.save_session_cookies(shop["id"], bearer_token=token, customer_id=13)
            else:
                db.save_session_cookies(shop["id"], cookie_header="sid=fixture; XSRF-TOKEN=fixture")

        empty_page = (
            '<header><span>Connectez-vous pour voir le prix</span>' + LOGIN_FORM + '</header>'
            '<main><h1>Résultats de la recherche</h1><p>Aucun produit.</p></main>'
        )

        async def search_statuses():
            statuses = {}
            async for event in stream_search_events("écran iPhone 13", force_refresh=True, mode="live"):
                if event.startswith("event: supplier_update\n"):
                    result = json.loads(event.split("\ndata: ", 1)[1])
                    statuses[result["supplier_id"]] = (result["status"], result["offers_added"])
            return statuses

        for case, response_status, page, expected in (
            ("empty", 200, empty_page, "empty"),
            ("password page", 200, LOGIN_PAGE, "auth_required"),
            ("hidden prices", 200, '<main>Connectez-vous pour voir le prix</main>', "auth_required"),
            ("unauthorized", 401, "", "auth_required"),
        ):
            def serve(_manager, _method, url, **_kwargs):
                payload = None
                if "doofinder.com" in url:
                    payload = {"results": [] if case == "empty" else [{
                        "title": "Ecran OLED iPhone 13", "link": "/pieces/ecran-iphone-13.html", "price": 54.0,
                    }]}
                elif url == connector.FONEDAY_MEILI_URL:
                    payload = {"hits": [] if case == "empty" else [{"sku": "S13", "title": "Ecran OLED iPhone 13"}]}
                elif "apiv2.mobilax.fr" in url and case == "empty":
                    payload = {"data": {"products": []}}
                if payload is not None:
                    return urllib3.HTTPResponse(status=200, headers={"Content-Type": "application/json"},
                                                body=json.dumps(payload).encode())
                return urllib3.HTTPResponse(status=response_status, headers={"Content-Type": "text/html"},
                                            body=page.encode())

            for shop in shops:
                db.update_supplier_runtime(shop["id"], "session_active")
            with self.subTest(case=case), patch.object(urllib3.PoolManager, "request", autospec=True, side_effect=serve):
                self.assertEqual(asyncio.run(search_statuses()), {shop["id"]: (expected, 0) for shop in shops})
                state = "active" if case == "empty" else "expired"
                self.assertEqual({shop["session_state"] for shop in db.list_suppliers() if shop["enabled"]}, {state})

    def test_login_redirects_and_forbidden_login_pages_do_not_pause_b2b(self):
        shop = db.get_supplier("utopya")
        db.save_session_cookies(shop["id"], cookie_header="sid=fixture")
        url = shop["base_url"] + "/catalogsearch/result/?q=iphone+13"
        with supplier_scope(shop["id"], shop["base_url"], 2, shop["session_epoch"], login_url=shop["login_url"]):
            for method in ("GET", "POST"):
                redirect = urllib3.HTTPResponse(status=302, headers={"Location": "/customer/account/login/?back=search"})
                with self.subTest(method=method), patch.object(urllib3.PoolManager, "request", return_value=redirect) as wire:
                    response = SupplierPool().request(method, url, headers={"Cookie": "sid=fixture"})
                    self.assertEqual(response.status, 401)
                    wire.assert_called_once()
            forbidden = urllib3.HTTPResponse(status=403, body=LOGIN_PAGE.encode())
            with patch.object(urllib3.PoolManager, "request", return_value=forbidden):
                response = SupplierPool().request("GET", url, headers={"Cookie": "sid=fixture"})
                self.assertEqual(response.status, 401)
        self.assertEqual(db.supplier_pause_until(shop["id"]), 0)

    def test_denial_pauses_search_verify_and_browser_but_keeps_local_prices(self):
        sid = self.shop["id"]
        db.save_session_cookies(sid, cookie_header="sid=old")
        parsed = parse_query("écran iPhone 12")
        limited = urllib3.HTTPResponse(status=429, headers={"Retry-After": "7200"}, body=b"")
        with patch.object(urllib3.PoolManager, "request", return_value=limited) as wire:
            check = auth._sync_verify_supplier_session(self.shop)
            self.assertEqual(check["session_state"], "paused")
            self.assertGreater(db.supplier_pause_until(sid), time.time() + 7190)
            db.init_db()
            self.assertEqual(db.get_supplier(sid)["session_state"], "paused")
            self.assertFalse(auth._sync_launch_chrome_login(self.shop)["ok"])
            self.assertFalse(auth.onboard_session(self.shop, cookie_header="sid=new")["saved"])
            result = asyncio.run(connector.fetch_supplier_offers(db.get_supplier(sid), parsed))
            self.assertEqual(result.status, "blocked")
            self.assertEqual(wire.call_count, 1)
            db.replace_catalog_items(sid, [{"product_title": "Écran iPhone 12/12 Pro OLED", "price_ht": 22.0}])
            result = asyncio.run(connector.fetch_supplier_offers(db.get_supplier(sid), parsed))
            self.assertEqual(result.source, "catalog")
            self.assertEqual(len(result.offers), 1)
            self.assertEqual(wire.call_count, 1)
            self.assertEqual(db.get_session_cookie_header(sid), "sid=old")
            wire.return_value = urllib3.HTTPResponse(status=200, body=b"")
            with supplier_scope("france_access", "https://france-access.fr", 2, 0):
                SupplierPool().request("GET", "https://france-access.fr/")
            self.assertEqual(wire.call_count, 2)

    def test_cooldown_response_types_and_expiry(self):
        now = time.time()
        self.assertAlmostEqual(retry_time(formatdate(now + 4400, usegmt=True), now), now + 4400, delta=1)
        for header in ("garbage", "-1", "5", None):
            self.assertEqual(retry_time(header, now), now + 900)
        cases = [(403, {}, b""), (503, {"Retry-After": "3600"}, b""),
                 (200, {}, b"<html>Just a moment... Cloudflare</html>"),
                 (200, {}, b'<html><script id="anubis_challenge"></script>Anubis by Techaro</html>')]
        for status, headers, body in cases:
            with self.subTest(status=status), supplier_scope("utopya", self.shop["base_url"], 2, 0):
                with db.get_conn() as conn:
                    conn.execute("UPDATE suppliers SET pause_until=0 WHERE id='utopya'")
                with patch.object(urllib3.PoolManager, "request",
                                  return_value=urllib3.HTTPResponse(status=status, headers=headers, body=body)) as wire:
                    for _ in range(2):
                        with self.assertRaises(SupplierPaused):
                            SupplierPool().request("GET", self.shop["base_url"])
                    self.assertEqual(wire.call_count, 1)
        with db.get_conn() as conn:
            conn.execute("UPDATE suppliers SET pause_until=? WHERE id='utopya'", (now - 1,))
        with supplier_scope("utopya", self.shop["base_url"], 2, 0):
            with patch.object(urllib3.PoolManager, "request", return_value=urllib3.HTTPResponse(status=503, body=b"")):
                self.assertEqual(SupplierPool().request("GET", self.shop["base_url"]).status, 503)

    def test_failed_replacement_preserves_verified_session_and_first_timeout_is_recoverable(self):
        with patch.object(auth, "_sync_http_get", side_effect=urllib3.exceptions.TimeoutError()):
            first = auth.onboard_session(self.shop, cookie_header="sid=first")
        self.assertTrue(first["saved"])
        self.assertFalse(first["active"])
        self.assertEqual(db.get_supplier("utopya")["session_state"], "unverified")
        db.update_supplier_runtime("utopya", "session_active")
        for code in (401, 500):
            shop = db.get_supplier("utopya")
            with patch.object(auth, "_sync_http_get", return_value=(code, "text/html", "")):
                replacement = auth.onboard_session(shop, cookie_header=f"sid=new{code}")
            self.assertFalse(replacement["saved"])
            self.assertEqual(db.get_supplier("utopya")["session_state"], "active")
            self.assertEqual(db.get_session_cookie_header("utopya"), "sid=first")

    def test_disconnect_wins_over_concurrent_onboarding_and_stale_health_writes(self):
        started = threading.Event()
        resume = threading.Event()
        def verify(supplier, *args, **kwargs):
            self.assertEqual(db.get_session_cookie_header("utopya"), "sid=new")
            started.set()
            self.assertTrue(resume.wait(3))
            return auth._check_result(supplier, "session_active", "OK", time.monotonic(), 1)

        db.save_session_cookies("utopya", cookie_header="sid=old")
        with patch.object(auth, "_sync_verify_supplier_session", side_effect=verify), ThreadPoolExecutor(1) as pool:
            result = pool.submit(auth.onboard_session, self.shop, cookie_header="sid=new")
            self.assertTrue(started.wait(3))
            self.assertEqual(db.get_session_cookie_header("utopya"), "sid=old")
            self.assertFalse(auth.onboard_session(self.shop, cookie_header="sid=another")["saved"])
            db.disconnect_session("utopya")
            resume.set()
            self.assertFalse(result.result()["saved"])
        db.update_supplier_runtime("utopya", "session_active", session_epoch=0)
        self.assertFalse(db.has_saved_session("utopya"))
        self.assertEqual(db.get_supplier("utopya")["last_status"], "disconnected")

    def test_simultaneous_and_recent_manual_checks_use_one_probe(self):
        db.save_session_cookies("utopya", cookie_header="sid=test")
        def respond(*args):
            time.sleep(0.06)
            return 500, "text/html", ""
        async def click_twice():
            return await asyncio.gather(auth.verify_supplier_session(self.shop), auth.verify_supplier_session(self.shop))
        with patch.object(auth, "_sync_http_get", side_effect=respond) as wire:
            results = asyncio.run(click_twice())
            self.assertTrue(all(r["session_state"] == "unverified" for r in results))
            result = asyncio.run(auth.verify_supplier_session(db.get_supplier("utopya")))
            self.assertTrue(result["cached"])
            self.assertEqual(wire.call_count, 1)

    def test_onboarding_rejects_foreign_cookies_and_invalid_headers_locally(self):
        shop = {**self.shop, "base_url": "https://www.parts.co.uk"}
        cookies = [{"name": "sid", "value": "test", "domain": domain}
                   for domain in (".parts.co.uk", "www.parts.co.uk", "co.uk", "otherparts.co.uk", "example.org")]
        self.assertEqual(auth._filter_supplier_cookies(cookies, shop["base_url"]), cookies[:2])
        with patch.object(auth, "_probe_supplier") as probe:
            with self.assertRaises(ValueError):
                auth.onboard_session(shop, cookies=cookies[2:])
            for header in ("sid=x\r\nAuthorization: other", "malformed"):
                with self.assertRaises(ValueError):
                    auth.onboard_session(shop, cookie_header=header)
            probe.assert_not_called()

    def test_cookie_rotation_honors_scope_deletion_and_concurrent_replacement(self):
        url = self.shop["base_url"] + "/catalog"
        db.save_session_cookies("utopya", cookies=[
            {"name": "sid", "value": "one", "domain": ".utopya.fr", "path": "/"},
            {"name": "admin", "value": "panel", "path": "/admin"},
            {"name": "stale", "value": "old", "expires": time.time() - 3},
        ])
        headers = urllib3.HTTPHeaderDict()
        headers.add("Set-Cookie", "sid=two; Path=/; Secure; HttpOnly")
        headers.add("Set-Cookie", "sid=foreign; Path=/; Domain=.invalid.test")
        with supplier_scope("utopya", self.shop["base_url"], 2, 0):
            with patch.object(urllib3.PoolManager, "request",
                              return_value=urllib3.HTTPResponse(status=200, headers=headers, body=b"ok")) as wire:
                pool = SupplierPool()
                pool.request("GET", url, headers={"Cookie": db.get_session_cookie_header("utopya")})
                self.assertEqual(wire.call_args.kwargs["headers"]["Cookie"], "sid=one")
                pool.request("GET", "https://unrelated.test/catalog", headers={"Cookie": "sid=two"})
                self.assertNotIn("Cookie", wire.call_args.kwargs["headers"])
        self.assertEqual(db.get_session_cookie_header("utopya", url), "sid=two")
        db.apply_cookie_renewals("utopya", url, "sid=one", ["sid=late; Path=/"], 0)
        self.assertEqual(db.get_session_cookie_header("utopya", url), "sid=two")
        db.apply_cookie_renewals("utopya", url, "sid=two", ["sid=; Max-Age=0; Path=/"], 0)
        self.assertEqual(db.get_session_cookie_header("utopya", url), "")
        self.assertEqual(db.get_session_cookie_header("utopya", self.shop["base_url"] + "/admin/x"), "admin=panel")

    def test_renewal_refusal_and_timeout_are_distinct_and_not_retried_on_each_search(self):
        db.save_session_cookies("mobilax", refresh_token="test")
        for status, state in ((500, "unverified"), (401, "expired")):
            with self.subTest(status=status), patch.object(auth, "_last_failed_renewal", None):
                with patch.object(urllib3.PoolManager, "request", return_value=urllib3.HTTPResponse(status=status, body=b"{}")) as wire:
                    for _ in range(2):
                        res = auth._sync_verify_supplier_session(db.get_supplier("mobilax"))
                        self.assertEqual(res["session_state"], state)
                    self.assertEqual(wire.call_count, 1)

    def test_expired_cookies_and_repeated_invalid_imports_do_not_probe_again(self):
        expired = [{"name": "sid", "value": "old", "expirationDate": time.time() - 3}]
        with patch.object(auth, "_sync_http_get", return_value=(401, "text/html", "")) as wire:
            self.assertEqual(auth.onboard_session(self.shop, cookies=expired)["session_state"], "expired")
            wire.assert_not_called()
            for _ in range(3):
                result = auth.onboard_session(self.shop, cookie_header="sid=bad")
                self.assertFalse(result["saved"])
            self.assertTrue(result["cached"])
            self.assertEqual(wire.call_count, 1)
        db.save_session_cookies("utopya", cookies=expired)
        db.update_supplier_runtime("utopya", "session_active")
        self.assertEqual(db.get_supplier("utopya")["session_state"], "expired")

    def test_redirects_strip_account_headers_and_never_resubmit_a_post(self):
        url = self.shop["base_url"] + "/account"
        db.save_session_cookies("utopya", cookie_header="sid=test")
        def respond(method, target, **kwargs):
            if target == url:
                return urllib3.HTTPResponse(status=307, headers={"Location": "https://separate.test/account"})
            return urllib3.HTTPResponse(status=200, body=b"ok")
        with supplier_scope("utopya", self.shop["base_url"], 2, 0), patch.object(
            urllib3.PoolManager, "request", side_effect=respond
        ) as wire:
            pool = SupplierPool()
            pool.request("GET", url, headers={"Cookie": "sid=test", "Authorization": "test", "X-XSRF-TOKEN": "test"})
            self.assertEqual(wire.call_count, 2)
            self.assertEqual(wire.call_args.kwargs["headers"], {})
            wire.reset_mock()
            self.assertEqual(pool.request("POST", url, body=b"example").status, 307)
            self.assertEqual(wire.call_count, 1)

    def test_rate_limit_stops_queued_requests_while_another_supplier_can_search(self):
        started_two = threading.Event()
        release = threading.Event()
        counter_lock = threading.Lock()
        calls = 0

        def respond(method, target, **kwargs):
            nonlocal calls
            if "utopya" not in target:
                return urllib3.HTTPResponse(status=200, body=b"other")
            with counter_lock:
                calls += 1
                if calls == 2:
                    started_two.set()
            self.assertTrue(release.wait(2))
            return urllib3.HTTPResponse(status=429, body=b"stop")

        def search():
            with supplier_scope("utopya", self.shop["base_url"], 4, 0):
                with self.assertRaises(SupplierPaused):
                    SupplierPool().request("GET", self.shop["base_url"])

        with patch.object(urllib3.PoolManager, "request", side_effect=respond), ThreadPoolExecutor(5) as pool:
            jobs = [pool.submit(search) for _ in range(5)]
            try:
                self.assertTrue(started_two.wait(2))
                with supplier_scope("france_access", "https://france-access.fr", 2, 0):
                    self.assertEqual(SupplierPool().request("GET", "https://france-access.fr").status, 200)
            finally:
                release.set()
            for job in jobs:
                job.result()
            self.assertEqual(calls, 2)

    def test_double_click_opens_a_single_browser(self):
        started = threading.Event()
        release = threading.Event()
        def sign_in(_supplier):
            started.set()
            self.assertTrue(release.wait(3))
            return {"ok": True}

        async def double_click():
            first = asyncio.create_task(auth.launch_chrome_login(self.shop))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                self.assertFalse((await auth.launch_chrome_login(self.shop))["ok"])
            finally:
                release.set()
            self.assertTrue((await first)["ok"])

        with patch.dict("os.environ", {"DISPLAY": ":test"}), patch.object(auth, "_sync_launch_chrome_login", side_effect=sign_in) as browser:
            asyncio.run(double_click())
            self.assertEqual(browser.call_count, 1)

    def test_editing_supplier_settings_keeps_session_only_on_the_original_origin(self):
        db.save_session_cookies("utopya", cookie_header="sid=test")
        shop = db.upsert_supplier({**self.shop, "name": "Shop Pro"})
        self.assertTrue(shop["has_session"])
        self.assertEqual(shop["session_epoch"], 0)
        shop = db.upsert_supplier({**shop, "base_url": "https://different.test"})
        self.assertFalse(shop["has_session"])
        self.assertEqual(shop["session_epoch"], 1)
        self.assertEqual(shop["session_state"], "disconnected")
