"""Read supplier tariff sheets for the API and offline catalog replay."""

import csv
import io
import re
from collections.abc import Iterator

from backend.suppliers.parsers import parse_euro_price
from backend.classifier import BRAND_ALIASES, normalize_text


_NAMED_DEVICE = re.compile(r"\b(?:" + "|".join(sorted(set().union(*BRAND_ALIASES.values()))) + r")\b.*\d")


FIELDS = {
    "title": ("product_title", "titre", "title", "designation", "désignation", "produit", "nom", "name", "libelle", "libellé"),
    "price": ("prix_ht", "prix ht", "price_ht", "prix", "price", "tarif", "ht"),
    "sku": ("sku", "reference", "référence", "ref", "réf", "code", "id"),
    "url": ("product_url", "url", "lien", "link"),
    "stock": ("in_stock", "stock", "disponible", "dispo"),
    "brand": ("brand", "marque"),
    "model": ("model", "modèle", "modele"),
}


def catalog_records(text: str, columns: dict[str, str] | None = None) -> Iterator[dict[str, str]]:
    source = io.StringIO(text.lstrip("\ufeff"), newline="")
    header = source.readline()
    delimiter = max((",", ";", "\t"), key=header.count)
    source.seek(0)
    reader = csv.DictReader(source, delimiter=delimiter, strict=True)
    names = {name.strip().lower(): name for name in reader.fieldnames or []}
    selected = {}
    for field, aliases in FIELDS.items():
        if columns and field in columns:
            column = columns[field]
            if column not in names.values():
                raise ValueError(f"Colonne absente: {column}")
        else:
            column = next((names[a] for a in aliases if a in names), None)
            if column is None:
                # Preserve the API's support for headers such as "Titre produit".
                column = next((raw for a in aliases for key, raw in names.items() if a in key), None)
        if column:
            selected[field] = column
    if not {"title", "price"} <= selected.keys():
        raise ValueError("Colonnes titre et prix HT requises.")
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"Nombre de champs incorrect, ligne {reader.line_num}.")
        yield {field: row.get(selected.get(field), "").strip() for field in FIELDS}


def catalog_item(record: dict[str, str]) -> dict | None:
    price = parse_euro_price(record["price"])
    if not record["title"] or price is None:
        return None
    title = record["title"]
    model = record["model"]
    if model and not _NAMED_DEVICE.search(normalize_text(title)):
        brand = record["brand"]
        identity = model if not brand or normalize_text(model).startswith(normalize_text(brand)) else f"{brand} {model}"
        if normalize_text(identity) not in normalize_text(title):
            title = f"{title} — {identity}"
    return {
        "product_title": title, "price_ht": price, "sku": record["sku"],
        "product_url": record["url"],
        "in_stock": record["stock"].lower() not in {
            "0", "non", "false", "rupture", "rupture de stock", "epuise", "épuisé",
            "no", "out of stock", "sold out", "indisponible",
        },
    }
