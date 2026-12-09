"""Walk the merchant's paginated catalog once, using STATION M's scoped session."""

import csv
import io
import json
import sqlite3
import time
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit

from backend import db
from backend.suppliers.connector import _sync_http_get
from backend.suppliers.parsers import (
    detect_login_gate, detect_login_page, parse_axesspop_html, parse_deshgsm_html, parse_prestashop_html,
)
from backend.suppliers.traffic import supplier_scope


PARSERS = {"lcd_phone": parse_prestashop_html, "deshgsm": parse_deshgsm_html, "axesspop": parse_axesspop_html}


class Pagination(HTMLParser):
    def __init__(self):
        super().__init__()
        self.next = ""
        self.details = {}
        self.card = None
        self.root_tag = ""
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if {"premium-product-card", "js-product-miniature", "ax-prod"}.intersection(classes):
            self.card = {}
            self.root_tag = tag
            self.depth = 0
        if self.card is not None:
            if tag == self.root_tag:
                self.depth += 1
            for key in ("sku", "product-sku", "id-product", "product-id", "variant-id", "brand", "model",
                        "manufacturer", "ean", "reference", "quantity", "stock"):
                if a.get("data-" + key):
                    self.card[key] = a["data-" + key]
                    if key in {"sku", "product-sku", "id-product", "product-id", "variant-id"}:
                        self.details[a["data-" + key]] = self.card
            prop = a.get("itemprop")
            if prop in {"sku", "brand", "model", "gtin13", "mpn", "availability", "priceCurrency"}:
                if a.get("content") or a.get("href"):
                    self.card[prop] = a.get("content") or a["href"]
            if tag == "a" and a.get("href"):
                self.details[a["href"]] = self.card
        if tag in {"a", "link"}:
            tokens = (a.get("rel") or "").lower().split() + (a.get("class") or "").lower().split()
            if {"next", "pagination__next", "pagination__item--next"}.intersection(tokens) and a.get("href"):
                self.next = a["href"]

    def handle_endtag(self, tag):
        if self.card is not None and tag == self.root_tag:
            self.depth -= 1
            if self.depth == 0:
                self.card = None


def export_listing(sid, spec, output, directory):
    if sid not in PARSERS:
        raise ValueError("A full merchant feed is required for this supplier")
    shop = db.get_supplier(sid)
    if not shop or not shop["has_session"]:
        raise ValueError("Connect this supplier in STATION M")
    base = urlsplit(shop["base_url"])
    starts = list(dict.fromkeys(spec["listing_urls"]))
    if not starts:
        raise ValueError("Full catalog landing URL required")
    # This local checkpoint contains product fields and page URLs only. A
    # restart resumes after the last committed page without requesting it again.
    checkpoint = directory / f"{sid}.capture.sqlite"
    conn = sqlite3.connect(checkpoint)
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS pages (url TEXT PRIMARY KEY, next TEXT);
            CREATE TABLE IF NOT EXISTS products (identity TEXT PRIMARY KEY, title TEXT, sku TEXT,
                url TEXT, price REAL, stock INTEGER, brand TEXT, model TEXT, metadata TEXT);
            CREATE TABLE IF NOT EXISTS config (value TEXT);
        """)
        key = json.dumps([shop["base_url"], starts, spec["expected_rows"]])
        config = conn.execute("SELECT value FROM config").fetchone()
        if config and config[0] != key:
            raise ValueError("Checkpoint belongs to another catalog")
        if not config:
            conn.execute("INSERT INTO config VALUES (?)", (key,))
            conn.commit()
        delay = max(2, float(spec.get("delay_seconds", 5)))
        for start in starts:
            url = urljoin(shop["base_url"], start)
            visited = set()
            while url:
                target = urlsplit(url)
                if target.scheme != "https" or target.netloc.lower() != base.netloc.lower() or url in visited:
                    raise ValueError("Invalid catalog pagination")
                visited.add(url)
                done = conn.execute("SELECT next FROM pages WHERE url=?", (url,)).fetchone()
                if done:
                    url = done[0]
                    continue
                cookie = db.get_session_cookie_header(sid, url)
                if not cookie:
                    raise ValueError("No matching merchant session")
                with supplier_scope(sid, shop["base_url"], 25, shop["session_epoch"], login_url=shop["login_url"]):
                    status, _, body = _sync_http_get(url, cookie, 20)
                if status != 200 or detect_login_page(body) or detect_login_gate(body):
                    raise ValueError("Catalog unavailable with this merchant session")
                products, auth_required = PARSERS[sid](body, shop["base_url"])
                if auth_required or not products or not any(p.price_ht is not None for p in products):
                    raise ValueError("Missing merchant products or prices")
                links = Pagination()
                links.feed(body)
                next_url = urldefrag(urljoin(url, links.next)).url if links.next else ""
                with conn:
                    for p in products:
                        if not p.url and not p.sku:
                            raise ValueError("Missing product identity")
                        details = links.details.get(p.sku) or links.details.get(p.url) or links.details.get(urlsplit(p.url).path, {})
                        conn.execute("INSERT OR IGNORE INTO products VALUES (?,?,?,?,?,?,?,?,?)",
                                     (json.dumps([p.sku, p.url]), p.title, p.sku, p.url, p.price_ht, p.in_stock,
                                      details.get("brand", details.get("manufacturer", "")), details.get("model", ""),
                                      json.dumps(details, ensure_ascii=False)))
                    conn.execute("INSERT INTO pages VALUES (?,?)", (url, next_url))
                url = next_url
                if url or start != starts[-1]:
                    time.sleep(delay)
        text = io.TextIOWrapper(output, encoding="utf-8", newline="")
        try:
            writer = csv.writer(text)
            writer.writerow(("product_title", "sku", "product_url", "price_ht", "in_stock", "brand", "model", "metadata"))
            writer.writerows(conn.execute("SELECT title,sku,url,price,stock,brand,model,metadata FROM products ORDER BY rowid"))
            text.flush()
        finally:
            text.detach()
    finally:
        conn.close()
