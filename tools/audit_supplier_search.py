"""Replay STATION M's local catalog search against independently labelled CSV rows."""

import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from backend.catalog_csv import catalog_item, catalog_records
from backend.classifier import is_plausible_part_price, parse_query, title_matches_query
from backend.suppliers.snapshots import ROOT, catalog_path, search_snapshot
from tools.catalog_snapshots import MERCHANTS, verify


FAMILIES = Path(__file__).resolve().parents[1] / "tests/fixtures/phone_families.tsv"
NEGATIVES = {"iPhone 15 Ultra", "Pixel 9 Pro Max", "Galaxy S24 Mini", "OnePlus 12 Pro Max"}
PARTS = {"model": "", "screen": "écran ", "battery": "batterie ", "port": "connecteur ",
         "camera": "caméra ", "back": "vitre arrière "}
PART_WORDS = {
    "back": r"\b(back ?(?:cover|glass)|battery (?:door|cover)|vitre arriere|cache batterie|chassis arriere)\b",
    "port": r"\b(charging port|charge port|dock (?:de )?charge|connecteur (?:de )?charge|port usb)\b",
    "camera": r"\b(camera|lentille|appareil photo)\b",
    "battery": r"\b(batterie|battery|accu)\b",
    "screen": r"\b(ecran|screen|display|lcd|amoled|oled|afficheur|incell|bloc avant|vitre tactile)\b",
}
ACCESSORY = re.compile(
    r"\b(screen protector|protection (?:d )?ecran|tempered glass|verre trempe|"
    r"(?:usb|lcd|display|charging) cable|cable (?:usb|lcd)|case for|protective case|etui|housse|"
    r"film (?:protecteur|de protection|hydrogel)|coque de protection|tournevis|testeur)\b"
    r"|^(?:kit |lot )?(?:adhesif|joint|sticker|autocollant)\b"
)


def fold(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(c))


def model_pattern(name):
    # Construct from the independent list of released devices. Consume a longer
    # sibling first. Compact spellings and punctuation are allowed only between
    # the known model's components, never inside an unrelated product code.
    words = re.findall(r"[a-z]+|\d+", fold(name))
    return r"[\s_-]*".join(r"(?:plus|\+)" if w == "plus" else w for w in words)


class Reference:
    def __init__(self):
        names = []
        with FAMILIES.open(encoding="utf-8") as file:
            for row in csv.DictReader(file, delimiter="\t"):
                names.extend(f"{row['family']} {s}" for s in row["models"].split("|"))
        self.names = sorted(set(names))
        aliases = {name: name for name in self.names}
        aliases.update({"iPhone SE3": "iPhone SE 2022", "iPhone SE 3": "iPhone SE 2022"})
        for name in self.names:
            if name.startswith("Moto "):
                aliases[name.replace("Moto ", "Motorola ", 1)] = name
            elif name.startswith("Xiaomi "):
                aliases[name.replace("Xiaomi ", "Mi ", 1)] = name
            elif name.startswith("Galaxy "):
                aliases[name.replace("Galaxy ", "Samsung ", 1)] = name
        self.groups = {}
        patterns = []
        for i, alias in enumerate(sorted(aliases, key=len, reverse=True)):
            self.groups[f"m{i}"] = aliases[alias]
            patterns.append(f"(?P<m{i}>{model_pattern(alias)})")
        self.pattern = re.compile(r"(?<![a-z0-9])(?:" + "|".join(patterns) + r")(?![a-z0-9])"
                                  r"(?!\s*(?:\+|(?:pro|max|mini|lite|neo|fe|ultra|plus|xl|edge|fusion)\b))")

    def labels(self, record):
        title = fold(record["title"])
        part = next((p for p, expr in PART_WORDS.items() if re.search(expr, title)), "")
        if ACCESSORY.search(title) or re.match(r"^(?:coque|case)\b", title) and part != "back":
            return "accessory", set()
        # A structured model may disambiguate a generic part title. Prefer an
        # explicit compatibility field when present.
        subject = fold(" ".join((record["brand"], record["model"]))) if record["model"] else title
        subject = re.split(r"\b(?:sauf|except|non compatible|not compatible)\b", subject, maxsplit=1)[0]
        models = set()
        family = ""
        for segment in re.split(r"[/;,|&]|\bet\b", subject):
            segment = segment.strip()
            if family and re.match(r"^\d+(?:[a-z]?\b)", segment) and not re.match(r"^\d+\s*(?:go|gb|mois|hz)\b", segment):
                segment = family + " " + segment
            for match in self.pattern.finditer(segment):
                name = self.groups[match.lastgroup]
                models.add(name)
                family = re.split(r"\s+(?=[a-z]?\d)", name, maxsplit=1, flags=re.I)[0].lower()
        return part, models


def queries(names):
    for model in [*names, *sorted(NEGATIVES)]:
        for part, prefix in PARTS.items():
            yield prefix + model, part, model
        if model in NEGATIVES:
            continue
        for alternate in dict.fromkeys((model.replace(" Plus", "+"), model.replace(" ", "-"),
                                        model.replace(" ", "") if len(model.split()) == 2 else model,
                                        model + " 256 Go noir Grade A", model + " 128GB")):
            if alternate != model:
                yield "écran " + alternate, "screen", model


def audit(directory, suppliers, destination, iteration, fixes):
    reference = Reference()
    inputs = []
    for sid in suppliers:
        path = catalog_path(directory, sid)
        receipt = json.loads(path.with_suffix(".snapshot.json").read_text("utf-8"))
        verify(path, receipt)
        inputs.append((sid, path, receipt))
    destination.mkdir(parents=True, exist_ok=False)
    stats = Counter()
    counts = {}
    reviewed = {}
    review_file = directory / "labels.csv"
    if review_file.is_file():
        with review_file.open(encoding="utf-8-sig", newline="") as file:
            for record in csv.DictReader(file):
                part = record["part"]
                models = set(filter(None, record["models"].split("|")))
                if part not in {*PARTS, "accessory", ""} or models.difference(reference.names):
                    raise ValueError("Invalid reviewed model or part")
                reviewed[record["sha256"], int(record["row"])] = (part, models)
    with (destination / "queries.jsonl").open("w", encoding="utf-8") as log:
        for sid, path, receipt in inputs:
            rows = {}
            import_rows = {}
            truth = defaultdict(set)
            for n, record in enumerate(catalog_records(path.read_text(receipt["encoding"]), receipt["columns"]), 1):
                labels = reviewed.get((receipt["sha256"], n))
                part, models = reference.labels(record) if labels is None else labels
                rows[n] = (record["title"], record["sku"], part, sorted(models))
                import_rows[n] = catalog_item(record)
                for model in models:
                    truth["model", model].add(n)
                    if part:
                        truth[part, model].add(n)
            counts[sid] = {"rows": len(rows), "models_with_truth": len({m for p,m in truth if p == "model"}),
                           "labelled_rows": sum(bool(r[3]) for r in rows.values()), "sha256": receipt["sha256"]}
            for query, part, model in queries(reference.names):
                parsed = parse_query(query)
                _, matches = search_snapshot(directory, sid, parsed)
                actual = [r["id"] for r in matches]
                expected = truth.get((part, model), set())
                missing, wrong = sorted(expected.difference(actual)), sorted(set(actual) - expected)
                stats.update(queries=1, expected=len(expected), returned=len(actual), fn=len(missing), fp=len(wrong))
                events = []
                for i in missing:
                    item = import_rows[i]
                    if not item:
                        reason = "unpriced or unimportable"
                    elif not is_plausible_part_price(item["price_ht"], parsed.part_category):
                        reason = "price floor"
                    elif not title_matches_query(item["product_title"], parsed):
                        reason = "model or part filter"
                    else:
                        reason = "catalog candidate selection"
                    events.append({"kind": "FN", "row": i, "record": rows[i], "reason": reason})
                events.extend({"kind": "FP", "row": i, "record": rows[i],
                               "reason": "accessory" if rows[i][2] == "accessory" else
                                         "other model" if model not in rows[i][3] else "other part"} for i in wrong)
                log.write(json.dumps({"supplier": sid, "query": query, "part": part,
                                      "matches": [{"row": r["id"], "sku": r["sku"], "title": r["product_title"],
                                                   "price_ht": r["price_ht"], "rank": rank, "exact_match": True}
                                                  for rank, r in enumerate(matches, 1)],
                                      "expected_rows": sorted(expected), "errors": events}, ensure_ascii=False) + "\n")
    passed = all(v["labelled_rows"] for v in counts.values()) and stats["expected"] > 0 and (
        stats["fn"] / stats["expected"] < .02 and stats["fp"] == 0)
    summary = {"iteration": iteration, "root_causes_fixed": fixes, **stats, "suppliers": counts,
               "models": len(reference.names), "passed": passed,
               "model_file_sha256": hashlib.sha256(FAMILIES.read_bytes()).hexdigest(),
               "review_sha256": hashlib.sha256(review_file.read_bytes()).hexdigest() if review_file.is_file() else ""}
    (destination / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT)
    parser.add_argument("--suppliers", nargs="+", default=MERCHANTS)
    parser.add_argument("--iteration", type=int, default=1)
    parser.add_argument("--fixes", default="baseline")
    args = parser.parse_args()
    missing = [sid for sid in args.suppliers if not catalog_path(args.directory, sid).is_file()
               or not catalog_path(args.directory, sid).with_suffix(".snapshot.json").is_file()]
    if missing:
        parser.exit(2, "Captures complètes manquantes : " + ", ".join(missing) + "\n")
    report = args.directory / "reports" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    result = audit(args.directory, args.suppliers, report, args.iteration, args.fixes)
    print("Iteration | Queries | FN | FP | Root causes fixed")
    for path in sorted(report.parent.glob("*/summary.json")):
        run = json.loads(path.read_text("utf-8"))
        if all(run.get(k) == result[k] for k in ("suppliers", "model_file_sha256", "review_sha256")):
            print(f"{run['iteration']} | {run['queries']} | {run['fn']} | {run['fp']} | {run['root_causes_fixed']}")
    print(report)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
