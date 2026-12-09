"""Verified, read-only fallback for a merchant catalog captured on this machine."""

import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from backend.catalog_csv import catalog_item, catalog_records
from backend import db


ROOT = Path(os.environ.get("REPAIR_PRICE_SNAPSHOT_DIR", Path(__file__).resolve().parents[2] / "test_snapshots"))


def catalog_path(directory, sid):
    if not sid or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in sid):
        raise ValueError(f"Invalid supplier ID: {sid!r}")
    return directory / f"{sid}.csv"


def has_snapshot(sid):
    try:
        path = catalog_path(ROOT, sid)
    except ValueError:
        return False
    return path.is_file() and path.with_suffix(".snapshot.json").is_file()


@lru_cache(maxsize=8)
def _load(path, csv_stat, receipt_stat):
    raw = path.read_bytes()
    receipt_bytes = path.with_suffix(".snapshot.json").read_bytes()
    receipt = json.loads(receipt_bytes)
    if hashlib.sha256(raw).hexdigest() != receipt["sha256"]:
        raise ValueError("Catalog checksum mismatch")
    stamp = float(receipt["captured_at"])
    index_dir = path.parent / ".index"
    index_dir.mkdir(exist_ok=True)
    # A different mapping or import schema must produce a separate index even
    # when the original CSV bytes are identical.
    version = hashlib.sha256(b"catalog-v1:" + receipt_bytes).hexdigest()
    index = index_dir / f"{path.stem}-{version}.sqlite3"
    if index.exists():
        return stamp, index
    with tempfile.NamedTemporaryFile(dir=index_dir, delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        with closing(sqlite3.connect(pending)) as conn:
            conn.execute("CREATE TABLE catalog_items (id INTEGER PRIMARY KEY, supplier_id TEXT, product_title TEXT,"
                         "price_ht REAL, sku TEXT, product_url TEXT, in_stock INTEGER)")
            count = 0
            for count, record in enumerate(catalog_records(raw.decode(receipt["encoding"]), receipt["columns"]), 1):
                item = catalog_item(record)
                if item:
                    conn.execute("INSERT INTO catalog_items VALUES (:id,:supplier_id,:product_title,:price_ht,"
                                 ":sku,:product_url,:in_stock)", dict(item, id=count, supplier_id=path.stem))
            if count == 0 or count != receipt["expected_rows"]:
                raise ValueError("Incomplete catalog")
            conn.execute("CREATE INDEX snapshot_price ON catalog_items (supplier_id, price_ht, id)")
            conn.commit()
        try:
            os.link(pending, index)
        except FileExistsError:
            pass
        return stamp, index
    finally:
        pending.unlink(missing_ok=True)


def search_snapshot(directory, sid, parsed):
    path = catalog_path(directory, sid)
    receipt = path.with_suffix(".snapshot.json")
    if not path.is_file() or not receipt.is_file():
        return None
    stamp, index = _load(path, path.stat().st_mtime_ns, receipt.stat().st_mtime_ns)
    with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        return stamp, db.matching_catalog_rows(conn, sid, parsed.model_tokens, None, parsed)
