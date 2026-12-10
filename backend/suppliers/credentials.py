"""Read the shop's local Excel credential list, without copying it into SQLite."""

import re
import unicodedata
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from backend import db


_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def workbook_path() -> Path:
    # An isolated data directory represents a separate shop instance.
    root = db.BASE_DIR if db.DATA_DIR.resolve() == (db.BASE_DIR / "data").resolve() else db.DATA_DIR
    return root / "mdp.xlsx"


def _key(value: str) -> str:
    return re.sub("[^a-z0-9]", "", unicodedata.normalize("NFKD", value.casefold()))


def _cell_text(element):
    return "".join(node.text or "" for node in element.iter(_NS + "t"))


def read_accounts(path: Path) -> dict[str, tuple[str, str]]:
    aliases = {_key(s["name"]): s["id"] for s in db.DEFAULT_SUPPLIERS}
    aliases.update({_key(s["id"]): s["id"] for s in db.DEFAULT_SUPPLIERS})
    aliases.update(utopia="utopya", jensmobile="jensmobiles")
    accounts = {}
    seen = set()
    with ZipFile(path) as book:
        shared = []
        if "xl/sharedStrings.xml" in book.namelist():
            shared = [_cell_text(item) for item in ET.fromstring(book.read("xl/sharedStrings.xml"))]
        for sheet in book.namelist():
            if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", sheet):
                continue
            columns = {}
            for row in ET.fromstring(book.read(sheet)).iter(_NS + "row"):
                values = {}
                for cell in row.findall(_NS + "c"):
                    col = re.sub(r"\d+$", "", cell.get("r", ""))
                    kind = cell.get("t")
                    if cell.find(_NS + "f") is not None:
                        continue
                    value = cell.findtext(_NS + "v", "")
                    if kind == "s":
                        value = shared[int(value)]
                    elif kind == "inlineStr":
                        value = _cell_text(cell)
                    elif kind not in (None, "n", "str"):
                        continue
                    values[col] = value
                if not columns:
                    headers = {_key(v): col for col, v in values.items()}
                    if {"fournisseur", "login", "mdp"} <= headers.keys():
                        columns = headers
                    continue
                sid = aliases.get(_key(values.get(columns["fournisseur"], "")))
                if not sid:
                    continue
                login = values.get(columns["login"], "").strip()
                password = values.get(columns["mdp"], "")
                if sid in seen:
                    accounts.pop(sid, None)
                elif login and password:
                    accounts[sid] = (login, password)
                seen.add(sid)
    return accounts
