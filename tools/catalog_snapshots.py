"""Capture each full supplier export once. No search endpoints are used."""

import argparse
import csv
import hashlib
import json
import os
import shutil
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

import urllib3

from backend import db
from backend.catalog_csv import catalog_item, catalog_records
from backend.suppliers.snapshots import ROOT, catalog_path
from backend.suppliers.traffic import SupplierPaused, retry_time


MERCHANTS = ("lcd_phone", "deshgsm", "utopya", "mobilax", "tout_pour_phone", "axesspop")


def supplier_ids() -> list[str]:
    if not db.DB_PATH.is_file():
        return [s["id"] for s in db.DEFAULT_SUPPLIERS]
    with sqlite3.connect(db.DB_PATH.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        return [sid for sid, in conn.execute("SELECT id FROM suppliers ORDER BY id")]


def verify(path, spec):
    encoding = spec.get("encoding", "utf-8-sig")
    raw = path.read_bytes()
    rows = titles = priced = 0
    for row in catalog_records(raw.decode(encoding), spec.get("columns")):
        rows += 1
        titles += bool(row["title"])
        priced += catalog_item(row) is not None
    expected = spec.get("expected_rows")
    if not priced or titles != rows or (expected is not None and rows != expected):
        raise ValueError(f"{path.name}: {rows} records, {titles} titles, {priced} prices, expected {expected}")
    digest = hashlib.sha256(raw).hexdigest()
    if spec.get("sha256") and digest != spec["sha256"]:
        raise ValueError(f"{path.name}: checksum changed")
    return {"expected_rows": rows, "sha256": digest, "encoding": encoding, "columns": spec.get("columns", {})}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def capture(directory, sid, spec, source_dir):
    target = catalog_path(directory, sid)
    with closing(sqlite3.connect(target.with_suffix(".capture-lock.sqlite"), timeout=1)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        _capture_locked(target, sid, spec, source_dir)


def _capture_locked(target, sid, spec, source_dir):
    receipt = target.with_suffix(".snapshot.json")
    if target.exists() and receipt.exists():
        existing = json.loads(receipt.read_text("utf-8"))
        verify(target, existing)
        return
    # SQLite releases the capture lock even after a process crash. Only a
    # verified file is published, so any abandoned partial can be overwritten.
    pending = target.with_suffix(".pending")
    with pending.open("wb") as output:
        try:
            if not target.exists():
                source = spec.get("source", "")
                if spec.get("listing_urls"):
                    from tools.catalog_listing import export_listing
                    export_listing(sid, spec, output, target.parent)
                elif source.startswith("https://"):
                    if db.supplier_pause_until(sid) > time.time():
                        raise SupplierPaused()
                    headers = {"User-Agent": "STATION-M catalog export"}
                    shop = db.get_supplier(sid)
                    if shop and urlsplit(source).netloc.lower() == urlsplit(shop["base_url"]).netloc.lower():
                        cookie = db.get_session_cookie_header(sid, source)
                        if cookie:
                            headers["Cookie"] = cookie
                    request = urllib.request.Request(source, headers=headers)
                    with urllib.request.build_opener(NoRedirect).open(request, timeout=60) as response:
                        if response.status != 200:
                            raise ValueError(f"Incomplete export (HTTP {response.status})")
                        shutil.copyfileobj(response, output)
                        size = response.headers.get("Content-Length")
                        if size and output.tell() != int(size):
                            raise ValueError("Truncated export")
                elif "://" in source:
                    raise ValueError("Expected local file or HTTPS export")
                else:
                    with (source_dir / source).open("rb") as stream:
                        shutil.copyfileobj(stream, output)
            output.close()
            metadata = verify(target if target.exists() else pending, spec)
            stamp = time.time()
            if target.exists():
                stamp = target.stat().st_mtime
            elif spec.get("source") and not spec["source"].startswith("https://"):
                stamp = (source_dir / spec["source"]).stat().st_mtime
            metadata["captured_at"] = spec.get("captured_at", stamp)
            if not target.exists():
                os.replace(pending, target)
            temp_receipt = receipt.with_suffix(".tmp")
            temp_receipt.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
            os.replace(temp_receipt, receipt)
        finally:
            output.close()
            pending.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="?", help="Local JSON manifest with one full-export source per supplier")
    parser.add_argument("--directory", type=Path, default=ROOT)
    parser.add_argument("--suppliers", nargs="+", help="Merchant accounts in this capture")
    args = parser.parse_args()
    sources = args.sources or args.directory / "sources.json"
    specs = json.loads(sources.read_text("utf-8-sig")) if args.sources or sources.exists() else {}
    args.directory.mkdir(parents=True, exist_ok=True)
    configured = supplier_ids()
    suppliers = args.suppliers or MERCHANTS
    if (set(specs) | set(suppliers)) - set(configured):
        parser.error("Unknown supplier ID in manifest")
    failed = False
    delayed_hosts = {}
    for sid in suppliers:
        path = catalog_path(args.directory, sid)
        spec = specs.get(sid, {})
        existing = path.exists() and path.with_suffix(".snapshot.json").exists()
        if not existing and not (spec.get("source") or path.is_file() or
                                 spec.get("listing_urls") and spec.get("expected_rows", 0) > 0):
            print(f"{sid}: full export missing")
            failed = True
            continue
        host = urlsplit(spec.get("source", "")).hostname if not path.exists() else None
        try:
            if host:
                # Do not revisit a host that rejected a request in this pass.
                if delayed_hosts.get(host) == float("inf"):
                    raise ValueError("Host paused")
                time.sleep(max(0, delayed_hosts.get(host, 0) - time.monotonic()))
                delayed_hosts[host] = time.monotonic() + max(2, spec.get("delay_seconds", 2))
            capture(args.directory, sid, spec, sources.parent)
            print(f"{sid}: verified")
        except urllib.error.HTTPError as error:
            delayed_hosts[host] = float("inf")
            if error.code in {403, 429} or error.headers.get("Retry-After"):
                db.pause_supplier(sid, retry_time(error.headers.get("Retry-After"), time.time()))
            print(f"{sid}: HTTP {error.code}, paused (Retry-After: {error.headers.get('Retry-After', 'unspecified')})")
            failed = True
        except SupplierPaused:
            print(f"{sid}: supplier pause active")
            failed = True
        except urllib3.exceptions.HTTPError as error:
            print(f"{sid}: {type(error).__name__} during catalog capture")
            failed = True
        except (OSError, ValueError, KeyError, csv.Error, sqlite3.Error) as error:
            # An exception may contain a private signed URL. Keep it out of the log.
            print(f"{sid}: {type(error).__name__}, verify the source, header mapping and row count")
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
