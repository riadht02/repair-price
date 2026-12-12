"""Local rules for explaining an offer. No HTTP, price heuristics or third-party service."""
from __future__ import annotations

import hashlib
import json
import re

from backend.classifier import (
    QUALITY_META, classify_quality, get_quality_meta, has_compatible_frame,
    marketing_comparison, normalize_text,
)

DETAIL_TTL = 30 * 86400
REFERENCE_TTL = 90 * 86400
COMPATIBLE_ENTRY = {
    "label": "Écran compatible — Premier prix",
    "short": "Compatible premier prix",
    "description": "Pièce compatible d’entrée de gamme. La technologie varie selon l’offre.",
}


def third_party_fields(text: str) -> dict[str, str]:
    """Require labelled statements about the product, not marketing comparisons."""
    technical = normalize_text(text)
    facts = {}
    if re.search(r"\btype (?:piece detachee |ecran )?compatible non oem\b", technical):
        facts["type"] = "Pièce compatible (non OEM)"
    if re.search(r"\borigine (?:selection de |issue de |de )?fabricants? tiers\b", technical):
        facts["origin"] = "Fabricants tiers"
    return facts


def digest(*values) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def product_id(offer, category):
    sku = str(offer.get("sku") or "")
    url = (offer.get("product_url") or "").split("#", 1)[0].split("?", 1)[0]
    return digest(category, offer.get("supplier_id"), offer.get("raw_source", "live"), sku,
                  url, normalize_text(offer["product_title"]) if not sku else "")


def listing_signature(offer):
    return digest(normalize_text(offer["product_title"]), normalize_text(offer.get("quality_badge", "")))


def _description_grade(description: str, category: str):
    """Match assertions in the item's own description, never an isolated 'original'."""
    text = normalize_text(description)
    if not text:
        return None
    if marketing_comparison(text):
        return ("a_verifier" if category == "ecran" else "compatible",
                "La comparaison avec l’original ne confirme ni l’origine ni la technologie.")
    if re.search(r"\b(?:ne (?:provient|s agit) pas|n est pas|sans garantie d origine|pas d origine)\b", text):
        return "a_verifier", "La description ne confirme pas l’origine de la pièce."
    if re.search(r"\b(?:preleve\w* sur (?:un |une )?(?:appareil|telephone|smartphone)|pulled|"
                 r"vitre (?:a ete )?(?:remplacee|changee)|dalle (?:d origine )?reconditionnee)\b", text):
        return "original_recond", "Pièce prélevée sur un appareil ou dalle avec vitre remplacée."
    if re.search(r"\b(?:dalle|ecran(?: tactile)?|piece|batterie) (?:samsung |apple )?(?:d origine|originale?)\b", text):
        if "chassis compatible" in text:
            return "original", "Dalle d’origine assemblée sur un châssis compatible."
        if re.search(r"\b(?:neuf|neuve|scelle\w*|service pack)\b", text):
            return "original", "La description précise l’origine constructeur et l’état neuf."
    if re.search(r"\b(?:piece constructeur sous emballage scelle|service pack (?:constructeur|officiel|samsung))\b", text):
        return "original", "La description indique une pièce constructeur sous emballage scellé ou un Service Pack."
    if category == "ecran":
        if re.search(r"\b(?:soft oled|oled flexible)\b", text):
            return "oled_compatible", "Dalle OLED flexible (Soft OLED)."
        if re.search(r"\b(?:hard oled|oled rigide)\b", text):
            return "oled_compatible", "Dalle OLED rigide (Hard OLED)."
        if re.search(r"\b(?:technologie|ecran|dalle) (?:lcd )?(?:incell|in cell|tft|ltps)\b", text):
            return "premier_prix", "La description indique une dalle Incell, TFT ou LTPS."
    return None


def _conflict(norm: str) -> bool:
    return bool(re.search(r"\b(?:service pack|originale?|origine|gh82)\b", norm)
                and re.search(r"\b(?:soft oled|hard oled|incell|in cell|tft|ltps|copie)\b", norm)
                and not re.search(r"\b(?:bordures d origine|format original)\b", norm))


def explain(offer, category, record, now) -> bool:
    """Assign the grade and its audit trail. Return whether a detail lookup would help."""
    title = offer["product_title"]
    norm = normalize_text(title)
    badge = offer.get("quality_badge", "")
    options = QUALITY_META.get(category, QUALITY_META["default"])
    unknown = "a_verifier" if "a_verifier" in options else "compatible"
    if record and record["signature"] != listing_signature(offer):
        record = None
    checked = record["checked_at"] if record else 0
    data = json.loads(record["details"]) if checked and checked > now - DETAIL_TTL else {}
    # Re-evaluate the description already held in older 30-day records without a new request.
    if data.get("description"):
        data.update(third_party_fields(data["description"]))
    reference = record["reference"] if record and record["reference_at"] > now - REFERENCE_TTL else ""
    manual = record["manual_tier"] if record else ""
    grade = data.get("grade")
    tier = classify_quality(title, category)[0]
    conflict = category == "ecran" and _conflict(norm)
    compare = marketing_comparison(norm) and tier not in {"oled_compatible", "premier_prix"}
    frame = has_compatible_frame(title) or data.get("frame") == "compatible"
    ref_match = re.search(r"\b(?:GH\d{2}|661)-[A-Z0-9]{4,10}\b", title, re.I)
    title_ref = ref_match[0].upper() if ref_match else ""
    reference_conflict = bool(reference and title_ref and reference not in title.upper())
    description = _description_grade(data.get("description", ""), category)
    source = "Titre de l’annonce"
    confidence = "Moyenne"
    reason = "Le libellé indique la gamme de la pièce."
    if tier == "a_verifier" or compare or conflict:
        tier = unknown
        reason = ("Le titre contient des indications contradictoires." if conflict else
                  "Une comparaison avec l’original ne prouve pas l’origine." if compare else
                  "La qualité et la technologie ne sont pas suffisamment précisées.")
    elif tier == "original_recond":
        reason = "Le titre indique une pièce démontée ou reconditionnée."
    elif tier == "original" and frame:
        reason = "La mention compatible concerne le châssis. La dalle est annoncée d’origine."
    elif tier == "original" and title_ref:
        source, reason = "Référence de l’annonce", f"Référence constructeur indiquée dans le titre · {title_ref}."
    elif tier == "original" and "service pack" in norm:
        reason = "La mention Service Pack est explicite."
    elif tier == "original" and "(pa)" in title.lower():
        reason = "La mention Samsung (PA) identifie un écran assemblé d’origine."
    elif tier == "premier_prix":
        reason = "Le libellé identifie une dalle LCD, Incell, TFT ou LTPS."
    elif tier == "oled_compatible":
        reason = "Le libellé identifie un écran OLED sans indication d’origine constructeur."
    elif tier == "compatible":
        reason = "Aucun élément du titre ne permet de certifier l’origine constructeur."
    if not conflict and not compare:
        if badge and tier != "a_verifier" and classify_quality(badge, category)[0] == tier:
            source, reason = "Badge fournisseur", f"Indication du fournisseur · {badge}"
        if tier != "a_verifier" and (source == "Badge fournisseur" or "service pack" in norm or frame):
            confidence = "Élevée"

    ambiguous = (tier == "a_verifier" or compare or conflict or
                 (category != "ecran" and "oem" in norm and not title_ref and not badge))
    if description and ambiguous:
        tier, reason = description
        source, confidence = "Description de la fiche", "Moyenne"
        if tier == "original" and "chassis compatible" in normalize_text(data["description"]):
            frame = True
    if (reference.startswith("GH82-") and category == "ecran" and not conflict and not compare
            and tier == "a_verifier" and "compatible" not in norm and not description and data):
        tier, source = "original", "Référence fabricant de la fiche"
        reason = f"Référence Samsung indiquée par le fournisseur · {reference}."
    if grade:
        tier = classify_quality(grade, category)[0]
        source, confidence = "Caractéristiques de la fiche", "Élevée"
        reason = ("Le fournisseur indique une pièce d’origine neuve." if grade == "Origine neuf"
                  else f"Indication relevée sur la fiche · {grade}.")
    # Compatibility of the part itself is different from "modèle compatible" or
    # "châssis compatible". A URL slug is never evidence of the selected grade.
    compatible = data.get("quality") == "compatible" or "type" in data or "origin" in data
    unspecified_panel = False
    if compatible and not grade:
        source, confidence = "Caractéristiques de la fiche", "Élevée"
        if category == "ecran":
            oled = (tier == "oled_compatible" or "oled" in data.get("technology", "")
                    or re.search(r"\b(?:soft oled|hard oled|amoled|oled)\b", norm))
            if oled:
                tier = "oled_compatible"
                reason = "La fiche confirme une pièce compatible et la technologie OLED est indiquée."
            elif data.get("condition") in {"occasion", "pulled", "refurbished"} or conflict or tier == "original_recond":
                tier = "a_verifier"
                reason = "La pièce est compatible mais les indications de gamme se contredisent."
            else:
                tier = "premier_prix"
                unspecified_panel = not data.get("technology")
                reason = ("La fiche identifie une pièce compatible, non constructeur. "
                          "Sans mention OLED, elle est classée en premier prix.")
        elif tier == "original":
            tier, reason = "compatible", "Le fournisseur indique une pièce compatible."
    if reference_conflict or (data.get("condition") == "occasion" and tier == "original"):
        tier, source = unknown, "Caractéristiques de la fiche"
        reason = ("La référence fabricant ne correspond pas au titre." if reference_conflict else
                  "La fiche indique une pièce d’occasion.")
    if tier not in options:
        tier = unknown
    if tier == "a_verifier":
        confidence = "Insuffisante"
    automatic = tier
    if manual and manual in options:
        tier, source, confidence = manual, "Validation du technicien", "Manuelle"

    offer["quality_tier"] = tier
    offer["quality_label"] = (COMPATIBLE_ENTRY["label"] if unspecified_panel and tier == "premier_prix"
                              else get_quality_meta(category, tier)["label"])
    if reference and not reference_conflict:
        offer["part_ref"] = reference
    elif data.get("supplier_ref"):
        offer["part_ref"] = data["supplier_ref"]
    facts = {k: v for k, v in data.items()
             if k in {"quality", "condition", "technology", "type", "origin", "supplier_ref"}}
    if "condition" in facts:
        facts["condition"] = facts["condition"].replace("reconditionne", "reconditionné").replace("demonte", "démonté")
    if "technology" in facts:
        facts["technology"] = facts["technology"].upper()
    if source == "Description de la fiche" and tier == "oled_compatible":
        soft = re.search(r"\b(?:soft oled|oled flexible)\b", normalize_text(data["description"]))
        facts["technology"] = "Soft OLED" if soft else "Hard OLED"
    if frame:
        facts["frame"] = "compatible"
    if reference or title_ref:
        facts["reference"] = reference or title_ref
    if badge:
        facts["badge"] = badge
    offer["quality_info"] = {
        "product_id": product_id(offer, category),
        "version": digest(listing_signature(offer), record["details"] if record else "", reference, manual),
        "source": source, "confidence": confidence, "reason": reason, "facts": facts,
        "checked_at": checked if data else None, "manual": bool(manual), "automatic": automatic,
        "unspecified_panel": unspecified_panel,
    }
    return not data and (ambiguous or bool(checked and manual))
