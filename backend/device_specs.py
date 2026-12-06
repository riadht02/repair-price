"""Offline enriched smartphone identification specs for instant counter visual validation.

Provides screen size (inches), charging port (Lightning vs USB-C), exact body dimensions (mm),
and quick physical distinguishing cues (camera layout, notch vs Dynamic Island, S-Pen, frame)
so technicians can verify a customer's phone model in < 2 seconds with zero external API latency.
"""

from __future__ import annotations

import re
from typing import Any

from backend.classifier import normalize_text


def _norm_key(text: str) -> str:
    s = normalize_text(str(text or "").replace("+", " plus "))
    s = re.sub(r"\b(apple|samsung|google|xiaomi|honor|huawei|oppo|motorola|oneplus)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


# Format: normalized model key -> (screen, port, dimensions_mm, quick_cues, year)
_DEVICE_SPECS_DB: dict[str, tuple[str, str, str, list[str], str]] = {
    # ── APPLE iPHONE ──────────────────────────────────────────────────────────
    "iphone 17 pro max": ('6,9" OLED 120 Hz', "USB-C", "163,4 × 78,0 × 8,7 mm", ["Dynamic Island", "3 caméras · barre arrière", "Bouton Action + Contrôle Caméra"], "2025"),
    "iphone 17 pro": ('6,3" OLED 120 Hz', "USB-C", "150,0 × 71,9 × 8,7 mm", ["Dynamic Island", "3 caméras · barre arrière", "Bouton Action + Contrôle Caméra"], "2025"),
    "iphone 17 air": ('6,6" OLED 120 Hz', "USB-C", "156,2 × 74,7 × 5,6 mm", ["Ultra-fin (5,6 mm)", "1 seule caméra arrière", "Dynamic Island"], "2025"),
    "iphone 17": ('6,3" OLED 120 Hz', "USB-C", "149,6 × 71,5 × 8,0 mm", ["Dynamic Island", "2 caméras VERTICALES", "Bouton Action + Contrôle Caméra"], "2025"),
    "iphone 16 pro max": ('6,9" OLED 120 Hz', "USB-C", "163,0 × 77,6 × 8,3 mm", ["Dynamic Island", "3 caméras · châssis titane", "Bouton Contrôle Caméra (droite)"], "2024"),
    "iphone 16 pro": ('6,3" OLED 120 Hz', "USB-C", "149,6 × 71,5 × 8,3 mm", ["Dynamic Island", "3 caméras · châssis titane", "Bouton Contrôle Caméra (droite)"], "2024"),
    "iphone 16 plus": ('6,7" OLED 60 Hz', "USB-C", "160,9 × 77,8 × 7,8 mm", ["Dynamic Island", "2 caméras VERTICALES (pilule)", "Bouton Action + Contrôle Caméra"], "2024"),
    "iphone 16": ('6,1" OLED 60 Hz', "USB-C", "147,6 × 71,6 × 7,8 mm", ["Dynamic Island", "2 caméras VERTICALES (pilule)", "Bouton Action + Contrôle Caméra"], "2024"),
    "iphone 16e": ('6,1" OLED 60 Hz', "USB-C", "146,7 × 71,5 × 7,8 mm", ["Encoche (pas Dynamic Island)", "1 seule caméra arrière", "Bouton Action (pas de switch)"], "2025"),
    "iphone 15 pro max": ('6,7" OLED 120 Hz', "USB-C", "159,9 × 76,7 × 8,3 mm", ["Dynamic Island", "3 caméras · châssis titane", "Bouton Action (pas Contrôle Caméra)"], "2023"),
    "iphone 15 pro": ('6,1" OLED 120 Hz', "USB-C", "146,6 × 70,6 × 8,3 mm", ["Dynamic Island", "3 caméras · châssis titane", "Bouton Action (pas Contrôle Caméra)"], "2023"),
    "iphone 15 plus": ('6,7" OLED 60 Hz', "USB-C", "160,9 × 77,8 × 7,8 mm", ["Dynamic Island", "2 caméras en DIAGONALE", "Dos verre mat · switch silence"], "2023"),
    "iphone 15": ('6,1" OLED 60 Hz', "USB-C", "147,6 × 71,6 × 7,8 mm", ["Dynamic Island", "2 caméras en DIAGONALE", "Dos verre mat · switch silence"], "2023"),
    "iphone 14 pro max": ('6,7" OLED 120 Hz', "Lightning", "160,7 × 77,6 × 7,9 mm", ["Dynamic Island", "3 caméras · acier brillant", "Port Lightning (≠ 15 Pro Max)"], "2022"),
    "iphone 14 pro": ('6,1" OLED 120 Hz', "Lightning", "147,5 × 71,5 × 7,9 mm", ["Dynamic Island", "3 caméras · acier brillant", "Port Lightning (≠ 15 Pro)"], "2022"),
    "iphone 14 plus": ('6,7" OLED 60 Hz', "Lightning", "160,8 × 78,1 × 7,8 mm", ["Petite encoche", "2 caméras en DIAGONALE", "Dos verre brillant amovible"], "2022"),
    "iphone 14": ('6,1" OLED 60 Hz', "Lightning", "146,7 × 71,5 × 7,8 mm", ["Petite encoche", "2 caméras en DIAGONALE", "Dos amovible (≠ iPhone 13)"], "2022"),
    "iphone 13 pro max": ('6,7" OLED 120 Hz', "Lightning", "160,8 × 78,1 × 7,7 mm", ["Petite encoche (≠ 14 Pro Max)", "3 caméras · acier brillant", "Port Lightning"], "2021"),
    "iphone 13 pro": ('6,1" OLED 120 Hz', "Lightning", "146,7 × 71,5 × 7,7 mm", ["Petite encoche (≠ 14 Pro)", "3 caméras · acier brillant", "Port Lightning"], "2021"),
    "iphone 13 mini": ('5,4" OLED 60 Hz', "Lightning", "131,5 × 64,2 × 7,7 mm", ["Format compact 5,4\"", "2 caméras en DIAGONALE", "Petite encoche"], "2021"),
    "iphone 13": ('6,1" OLED 60 Hz', "Lightning", "146,7 × 71,5 × 7,7 mm", ["Petite encoche", "2 caméras en DIAGONALE", "Ouverture par l'écran uniquement"], "2021"),
    "iphone 12 pro max": ('6,7" OLED 60 Hz', "Lightning", "160,8 × 78,1 × 7,4 mm", ["Grande encoche", "3 caméras + LiDAR", "Bords plats acier brillant"], "2020"),
    "iphone 12 pro": ('6,1" OLED 60 Hz', "Lightning", "146,7 × 71,5 × 7,4 mm", ["Grande encoche", "3 caméras + LiDAR", "Bords plats acier brillant"], "2020"),
    "iphone 12 mini": ('5,4" OLED 60 Hz', "Lightning", "131,5 × 64,2 × 7,4 mm", ["Format compact 5,4\"", "2 caméras VERTICALES", "Bords plats alu"], "2020"),
    "iphone 12": ('6,1" OLED 60 Hz', "Lightning", "146,7 × 71,5 × 7,4 mm", ["Grande encoche", "2 caméras VERTICALES", "Bords plats alu (≠ iPhone 11)"], "2020"),
    "iphone 11 pro max": ('6,5" OLED 60 Hz', "Lightning", "158,0 × 77,8 × 8,1 mm", ["Bords ARRONDIS acier", "3 caméras (sans LiDAR)", "Dos verre mat"], "2019"),
    "iphone 11 pro": ('5,8" OLED 60 Hz', "Lightning", "144,0 × 71,4 × 8,1 mm", ["Bords ARRONDIS acier", "3 caméras (sans LiDAR)", "Format 5,8\" compact"], "2019"),
    "iphone 11": ('6,1" LCD IPS', "Lightning", "150,9 × 75,7 × 8,3 mm", ["Bords ARRONDIS alu", "2 caméras VERTICALES (carré)", "Logo Apple centré au dos"], "2019"),
    "iphone xs max": ('6,5" OLED 60 Hz', "Lightning", "157,5 × 77,4 × 7,7 mm", ["Bords arrondis acier", "2 caméras pilule verticale", "Pas de bloc carré arrière"], "2018"),
    "iphone xs": ('5,8" OLED 60 Hz', "Lightning", "143,6 × 70,9 × 7,7 mm", ["Bords arrondis acier", "2 caméras pilule verticale", "Trait antenne en bas droit"], "2018"),
    "iphone xr": ('6,1" LCD IPS', "Lightning", "150,9 × 75,7 × 8,3 mm", ["Bords arrondis alu", "1 seule caméra arrière", "Encoche Face ID"], "2018"),
    "iphone x": ('5,8" OLED 60 Hz', "Lightning", "143,6 × 70,9 × 7,7 mm", ["Bords arrondis acier", "2 caméras pilule verticale", "Encoche Face ID"], "2017"),
    "iphone se 2022": ('4,7" LCD Retina', "Lightning", "138,4 × 67,3 × 7,3 mm", ["Bouton Home Touch ID", "1 caméra · dos verre", "Logo Apple centré"], "2022"),
    "iphone se 2020": ('4,7" LCD Retina', "Lightning", "138,4 × 67,3 × 7,3 mm", ["Bouton Home Touch ID", "1 caméra · dos verre", "Logo Apple centré"], "2020"),
    "iphone 8 plus": ('5,5" LCD Retina', "Lightning", "158,4 × 78,1 × 7,5 mm", ["Bouton Home Touch ID", "2 caméras HORIZONTALES", "Dos verre"], "2017"),
    "iphone 8": ('4,7" LCD Retina', "Lightning", "138,4 × 67,3 × 7,3 mm", ["Bouton Home Touch ID", "1 caméra · dos verre", "Logo Apple en haut du dos"], "2017"),

    # ── SAMSUNG GALAXY S / A / Z ──────────────────────────────────────────────
    "galaxy s26 ultra": ('6,9" AMOLED 120 Hz', "USB-C", "163,6 × 78,1 × 7,9 mm", ["Coins légèrement arrondis · ultra-fin 7,9 mm", "Stylet S-Pen intégré · îlot pilule 3 caméras", "Modèle SM-S948B"], "2026"),
    "galaxy s26 plus": ('6,7" AMOLED 120 Hz', "USB-C", "158,4 × 75,8 × 7,3 mm", ["3 caméras verticales · îlot fin", "Tranches plates alu · 7,3 mm", "Modèle SM-S947B / SM-S946B"], "2026"),
    "galaxy s26": ('6,3" AMOLED 120 Hz', "USB-C", "149,6 × 71,7 × 7,2 mm", ["Format compact 6,3\" · 7,2 mm", "3 caméras verticales", "Modèle SM-S942B / SM-S941B"], "2026"),
    "galaxy s25 edge": ('6,7" AMOLED 120 Hz', "USB-C", "158,2 × 75,6 × 5,8 mm", ["Ultra-fin 5,8 mm · châssis titane", "2 caméras arrière (pilule)", "Modèle SM-S937B"], "2025"),
    "galaxy s25 ultra": ('6,9" AMOLED 120 Hz', "USB-C", "162,8 × 77,6 × 8,2 mm", ["Coins LÉGÈREMENT ARRONDIS (≠ S24U)", "Stylet S-Pen intégré", "Anneaux caméras noirs épais · SM-S938"], "2025"),
    "galaxy s25 plus": ('6,7" AMOLED 120 Hz', "USB-C", "158,4 × 75,8 × 7,3 mm", ["3 objectifs séparés · anneaux noirs", "Ultra-fin 7,3 mm", "Modèle SM-S936B"], "2025"),
    "galaxy s25": ('6,2" AMOLED 120 Hz', "USB-C", "146,9 × 70,5 × 7,2 mm", ["Format compact 6,2\"", "3 objectifs séparés · anneaux noirs", "Modèle SM-S931B"], "2025"),
    "galaxy s24 ultra": ('6,8" AMOLED 120 Hz', "USB-C", "162,3 × 79,0 × 8,6 mm", ["Écran PLAT + coins carrés 90°", "Stylet S-Pen intégré · titane", "Modèle SM-S928B"], "2024"),
    "galaxy s24 plus": ('6,7" AMOLED 120 Hz', "USB-C", "158,5 × 75,9 × 7,7 mm", ["Tranches PLATES mat (≠ S23+)", "3 objectifs séparés verticaux", "Modèle SM-S926B"], "2024"),
    "galaxy s24 fe": ('6,7" AMOLED 120 Hz', "USB-C", "162,0 × 77,3 × 8,0 mm", ["Bordures écran plus épaisses", "3 objectifs séparés", "Modèle SM-S721B"], "2024"),
    "galaxy s24": ('6,2" AMOLED 120 Hz', "USB-C", "147,0 × 70,6 × 7,6 mm", ["Tranches PLATES mat", "Format compact 6,2\"", "Modèle SM-S921B"], "2024"),
    "galaxy s23 ultra": ('6,8" AMOLED 120 Hz', "USB-C", "163,4 × 78,1 × 8,9 mm", ["Écran légèrement INCURVÉ + coins 90°", "Stylet S-Pen intégré", "Modèle SM-S918B"], "2023"),
    "galaxy s23 plus": ('6,6" AMOLED 120 Hz', "USB-C", "157,8 × 76,2 × 7,6 mm", ["Tranches arrondies brillantes", "3 objectifs séparés (sans îlot)", "Modèle SM-S916B"], "2023"),
    "galaxy s23 fe": ('6,4" AMOLED 120 Hz', "USB-C", "158,0 × 76,5 × 8,2 mm", ["Format 6,4\" · bordures visibles", "3 objectifs séparés", "Modèle SM-S711B"], "2023"),
    "galaxy s23": ('6,1" AMOLED 120 Hz', "USB-C", "146,3 × 70,9 × 7,6 mm", ["Tranches arrondies brillantes", "3 objectifs séparés", "Modèle SM-S911B"], "2023"),
    "galaxy s22 ultra": ('6,8" AMOLED 120 Hz', "USB-C", "163,3 × 77,9 × 8,9 mm", ["Écran INCURVÉ · coins 90°", "Stylet S-Pen intégré", "Modèle SM-S908B"], "2022"),
    "galaxy s22 plus": ('6,6" AMOLED 120 Hz', "USB-C", "157,4 × 75,8 × 7,6 mm", ["Îlot caméra Contour Cut", "3 caméras alignées", "Modèle SM-S906B"], "2022"),
    "galaxy s22": ('6,1" AMOLED 120 Hz', "USB-C", "146,0 × 70,6 × 7,6 mm", ["Îlot caméra Contour Cut", "Format compact 6,1\"", "Modèle SM-S901B"], "2022"),
    "galaxy s21 ultra": ('6,8" AMOLED 120 Hz', "USB-C", "165,1 × 75,6 × 8,9 mm", ["Gros bloc caméra 4 objectifs", "PAS de S-Pen intégré", "Modèle SM-G998B"], "2021"),
    "galaxy s21 fe": ('6,4" AMOLED 120 Hz', "USB-C", "155,7 × 74,5 × 7,9 mm", ["Dos polycarbonate mat", "Îlot caméra couleur du dos", "Modèle SM-G990B"], "2022"),
    "galaxy a57 5g": ('6,7" AMOLED 120 Hz', "USB-C", "161,5 × 76,8 × 7,0 mm", ["Îlot pilule noire 3 caméras · ultra-fin", "Key Island sur tranche droite", "Modèle SM-A576B"], "2026"),
    "galaxy a56 5g": ('6,7" AMOLED 120 Hz', "USB-C", "162,2 × 77,5 × 7,4 mm", ["Îlot pilule noire 3 caméras", "Key Island sur tranche droite", "Modèle SM-A566B"], "2025"),
    "galaxy a55 5g": ('6,6" AMOLED 120 Hz', "USB-C", "161,1 × 77,4 × 8,2 mm", ["Châssis ALU + bosse Key Island", "3 objectifs séparés · dos verre", "Modèle SM-A556B"], "2024"),
    "galaxy a54 5g": ('6,4" AMOLED 120 Hz', "USB-C", "158,2 × 76,7 × 8,2 mm", ["Tranches lisses plastique (pas Key Island)", "3 objectifs séparés · dos verre", "Modèle SM-A546B"], "2023"),
    "galaxy a53 5g": ('6,5" AMOLED 120 Hz', "USB-C", "159,6 × 74,8 × 8,1 mm", ["Îlot 4 caméras fondu dans le dos", "Sans prise jack 3,5 mm", "Modèle SM-A536B"], "2022"),
    "galaxy a37 5g": ('6,7" AMOLED 120 Hz', "USB-C", "162,6 × 78,0 × 7,4 mm", ["Îlot pilule noire 3 caméras", "Key Island sur tranche droite", "Modèle SM-A376B"], "2026"),
    "galaxy a35 5g": ('6,6" AMOLED 120 Hz', "USB-C", "161,7 × 78,0 × 8,2 mm", ["Poinçon caméra avant (≠ A34 goutte)", "Key Island · tranches plastique", "Modèle SM-A356B"], "2024"),
    "galaxy a34 5g": ('6,6" AMOLED 120 Hz', "USB-C", "161,3 × 78,1 × 8,2 mm", ["Encoche GOUTTE d'eau avant", "3 objectifs séparés · dos mat", "Modèle SM-A346B"], "2023"),
    "galaxy a25 5g": ('6,5" AMOLED 120 Hz', "USB-C", "161,0 × 76,5 × 8,3 mm", ["Encoche goutte d'eau + jack 3,5 mm", "Key Island · 3 objectifs séparés", "Modèle SM-A256B"], "2024"),
    "galaxy a17 5g": ('6,7" AMOLED 90 Hz', "USB-C", "164,4 × 77,9 × 7,5 mm", ["Îlot pilule noire · sans jack 3,5 mm", "Key Island · encoche goutte", "Modèle SM-A176B"], "2025"),
    "galaxy a17 4g": ('6,7" AMOLED 90 Hz', "USB-C", "164,4 × 77,9 × 7,5 mm", ["Îlot pilule noire · sans jack 3,5 mm", "Key Island · encoche goutte", "Modèle SM-A175F"], "2025"),
    "galaxy a16 5g": ('6,7" AMOLED 90 Hz', "USB-C", "164,4 × 77,9 × 7,9 mm", ["PAS de jack 3,5 mm (≠ A15)", "Key Island · encoche goutte", "Modèle SM-A166B"], "2024"),
    "galaxy a16 4g": ('6,7" AMOLED 90 Hz', "USB-C", "164,4 × 77,9 × 7,9 mm", ["PAS de jack 3,5 mm (≠ A15)", "Key Island · encoche goutte", "Modèle SM-A165F"], "2024"),
    "galaxy a15 5g": ('6,5" AMOLED 90 Hz', "USB-C", "160,1 × 76,8 × 8,4 mm", ["Prise jack 3,5 mm + Key Island", "3 objectifs séparés · goutte avant", "Modèle SM-A156B"], "2024"),
    "galaxy a15 4g": ('6,5" AMOLED 90 Hz', "USB-C", "160,1 × 76,8 × 8,4 mm", ["Prise jack 3,5 mm + Key Island", "3 objectifs séparés · goutte avant", "Modèle SM-A155F"], "2024"),
    "galaxy a14 5g": ('6,6" LCD 90 Hz', "USB-C", "167,7 × 78,0 × 9,1 mm", ["Dos texturé rainuré · jack 3,5 mm", "PAS de Key Island", "Modèle SM-A146B"], "2023"),
    "galaxy a14 4g": ('6,6" LCD 60 Hz', "USB-C", "167,7 × 78,0 × 9,1 mm", ["Dos texturé rainuré · jack 3,5 mm", "PAS de Key Island", "Modèle SM-A145F"], "2023"),
    "galaxy z flip 7": ('6,9" Pliable + 4,1" ext.', "USB-C", "166,7 × 75,2 × 6,5 mm", ["Grand écran externe bord-à-bord 4,1\"", "Très fin 6,5 mm ouvert", "Modèle SM-F766B"], "2025"),
    "galaxy z flip 6": ('6,7" Pliable + 3,4" ext.', "USB-C", "165,1 × 71,9 × 6,9 mm", ["Écran externe « dossier » 3,4\"", "Anneaux caméras couleur du châssis", "Modèle SM-F741B"], "2024"),
    "galaxy z flip 5": ('6,7" Pliable + 3,4" ext.', "USB-C", "165,1 × 71,9 × 6,9 mm", ["Écran externe « dossier » 3,4\"", "Anneaux caméras noirs", "Modèle SM-F731B"], "2023"),
    "galaxy z fold 7": ('8,0" Pliable + 6,5" ext.', "USB-C", "158,4 × 143,2 × 4,2 mm", ["Ultra-fin 4,2 mm ouvert (8,9 mm plié)", "Écran externe plus large 6,5\"", "Modèle SM-F966B"], "2025"),
    "galaxy z fold 6": ('7,6" Pliable + 6,3" ext.', "USB-C", "153,5 × 132,6 × 5,6 mm", ["Coins carrés · tranches plates", "3 caméras anneaux striés", "Modèle SM-F956B"], "2024"),
    "galaxy z fold 5": ('7,6" Pliable + 6,2" ext.', "USB-C", "154,9 × 129,9 × 6,1 mm", ["Coins arrondis · charnière plate", "3 caméras pilule verticale", "Modèle SM-F946B"], "2023"),

    # ── XIAOMI / REDMI / POCO ─────────────────────────────────────────────────
    "redmi note 14 pro plus 5g": ('6,67" AMOLED Incurvé 120 Hz', "USB-C", "162,5 × 74,7 × 8,8 mm", ["Écran INCURVÉ", "Grand îlot caméra CENTRÉ squircle", "3 caméras + flash en carré"], "2025"),
    "redmi note 14 pro 5g": ('6,67" AMOLED Incurvé 120 Hz', "USB-C", "162,3 × 74,4 × 8,4 mm", ["Écran INCURVÉ", "Îlot caméra CENTRÉ squircle", "Sans jack 3,5 mm"], "2025"),
    "redmi note 14 pro 4g": ('6,67" AMOLED 120 Hz', "USB-C", "162,2 × 74,9 × 8,2 mm", ["Îlot caméra CENTRÉ squircle", "Prise jack 3,5 mm en haut", "200 MP"], "2025"),
    "redmi note 13 pro plus 5g": ('6,67" AMOLED Incurvé 120 Hz', "USB-C", "161,4 × 74,2 × 8,9 mm", ["Écran INCURVÉ", "Dos bi-ton / 2 gros objectifs + 1 petit", "Sans prise jack 3,5 mm"], "2024"),
    "redmi note 13 pro 5g": ('6,67" AMOLED Plat 120 Hz', "USB-C", "161,2 × 74,2 × 8,0 mm", ["Écran PLAT · jack 3,5 mm", "Îlot carré divisé en 3 zones", "200 MP"], "2024"),
    "redmi note 13 pro 4g": ('6,67" AMOLED Plat 120 Hz', "USB-C", "161,1 × 75,0 × 8,0 mm", ["Écran PLAT · jack 3,5 mm", "3 objectifs sans bordure d'îlot", "200 MP"], "2024"),
    "redmi note 13 5g": ('6,67" AMOLED 120 Hz', "USB-C", "161,1 × 75,0 × 7,6 mm", ["Ultra-fin 7,6 mm · lecteur empreinte latéral", "Îlot noir brillant 3 caméras", "108 MP"], "2024"),
    "redmi note 13 4g": ('6,67" AMOLED 120 Hz', "USB-C", "162,2 × 75,6 × 8,0 mm", ["Empreinte SOUS L'ÉCRAN", "3 objectifs sans îlot carré", "108 MP"], "2024"),
    "redmi note 12 pro 5g": ('6,67" AMOLED 120 Hz', "USB-C", "162,9 × 76,0 × 7,9 mm", ["Écran plat · jack 3,5 mm", "Îlot rectangulaire 2+1 caméras", "Empreinte latérale"], "2023"),
    "redmi note 12 4g": ('6,67" AMOLED 120 Hz', "USB-C", "165,7 × 76,0 × 7,9 mm", ["Écran plat · jack 3,5 mm", "Îlot noir 3 caméras · 50 MP", "Empreinte latérale"], "2023"),
    "redmi 13c": ('6,74" LCD 90 Hz', "USB-C", "168,0 × 78,0 × 8,1 mm", ["Encoche goutte d'eau", "2 grands cercles caméra arrière", "Jack 3,5 mm"], "2023"),
    "redmi 14c": ('6,88" LCD 120 Hz', "USB-C", "171,9 × 77,8 × 8,2 mm", ["Gros cercle caméra CENTRÉ", "Très grand 6,88\"", "Jack 3,5 mm"], "2024"),

    # ── GOOGLE PIXEL ──────────────────────────────────────────────────────────
    "pixel 10 pro xl": ('6,8" OLED 120 Hz', "USB-C", "162,8 × 76,6 × 8,5 mm", ["Barre caméra pilule flottante", "3 objectifs + thermomètre", "Tranches brillantes"], "2025"),
    "pixel 10 pro": ('6,3" OLED 120 Hz', "USB-C", "152,8 × 72,0 × 8,5 mm", ["Barre caméra pilule flottante", "3 objectifs + thermomètre", "Format compact 6,3\""], "2025"),
    "pixel 10": ('6,3" OLED 120 Hz', "USB-C", "152,8 × 72,0 × 8,5 mm", ["Barre caméra pilule flottante", "Tranches mates", "Format 6,3\""], "2025"),
    "pixel 9 pro xl": ('6,8" OLED 120 Hz', "USB-C", "162,8 × 76,6 × 8,5 mm", ["Barre pilule flottante (ne touche pas les bords)", "3 caméras + thermomètre", "Tranches plates brillantes"], "2024"),
    "pixel 9 pro": ('6,3" OLED 120 Hz', "USB-C", "152,8 × 72,0 × 8,5 mm", ["Barre pilule flottante", "3 caméras + thermomètre", "Format compact 6,3\""], "2024"),
    "pixel 9": ('6,3" OLED 120 Hz', "USB-C", "152,8 × 72,0 × 8,5 mm", ["Barre pilule flottante", "2 caméras · dos verre brillant", "Tranches plates mates"], "2024"),
    "pixel 8 pro": ('6,7" OLED 120 Hz', "USB-C", "162,6 × 76,5 × 8,8 mm", ["Visière métal bord-à-bord", "3 caméras dans une seule pilule + capteur temp.", "Dos mat"], "2023"),
    "pixel 8": ('6,2" OLED 120 Hz', "USB-C", "150,5 × 70,8 × 8,9 mm", ["Visière métal bord-à-bord", "2 caméras · format 6,2\"", "Coins arrondis"], "2023"),
    "pixel 8a": ('6,1" OLED 120 Hz', "USB-C", "152,1 × 72,7 × 8,9 mm", ["Visière fine · dos plastique mat", "Bordures écran épaisses", "2 caméras"], "2024"),
    "pixel 7 pro": ('6,7" OLED 120 Hz', "USB-C", "162,9 × 76,6 × 8,9 mm", ["Écran INCURVÉ · visière brillante", "Pilule + 1 cercle téléobjectif séparé", "Dos brillant"], "2022"),
    "pixel 7": ('6,3" OLED 90 Hz', "USB-C", "155,6 × 73,2 × 8,7 mm", ["Visière alu mat bord-à-bord", "2 caméras en pilule", "Écran plat"], "2022"),

    # ── HONOR / HUAWEI / ONEPLUS / OPPO ───────────────────────────────────────
    "magic 6 pro": ('6,8" OLED Incurvé 120 Hz', "USB-C", "162,5 × 75,8 × 8,9 mm", ["Pilule Face ID en haut d'écran", "Gros module caméra circulaire/coussin", "3 caméras en triangle"], "2024"),
    "200 pro": ('6,78" OLED Incurvé 120 Hz', "USB-C", "163,3 × 75,2 × 8,2 mm", ["Îlot ovale vertical asymétrique", "Pilule double caméra avant", "Écran incurvé"], "2024"),
    "90": ('6,7" OLED Incurvé 120 Hz', "USB-C", "161,9 × 74,1 × 7,8 mm", ["2 gros anneaux arrière séparés", "Écran très incurvé · fin 7,8 mm", "Poinçon centré"], "2023"),
    "12": ('6,82" OLED Incurvé 120 Hz', "USB-C", "164,3 × 75,8 × 9,2 mm", ["Gros cadran caméra rond décalé à gauche (Hasselblad)", "Alert Slider sur tranche gauche", "Écran incurvé"], "2024"),
}


def get_device_specs(device_model: str) -> dict[str, Any] | None:
    """Return enriched counter visual-validation specs for a smartphone model (instant, offline)."""
    raw = (device_model or "").strip()
    if not raw:
        return None
    key = _norm_key(raw)

    hit = _DEVICE_SPECS_DB.get(key)
    if not hit:
        # Try stripping trailing 5g/4g or adding 5g
        no_net = re.sub(r"\b(?:5g|4g)\b", "", key).strip()
        no_net = re.sub(r"\s+", " ", no_net)
        hit = _DEVICE_SPECS_DB.get(no_net) or _DEVICE_SPECS_DB.get(f"{no_net} 5g") or _DEVICE_SPECS_DB.get(f"{no_net} 4g")

    if not hit:
        # Also resolve raw hardware codes (SM-S948B -> Samsung Galaxy S26 Ultra, A3106 -> iPhone 15 Pro Max)
        from backend.model_codes import resolve_model_code

        resolved = resolve_model_code(raw, allow_fastboot_codename=False)
        if resolved and resolved.full_name:
            raw = resolved.full_name
            rkey = _norm_key(raw)
            rno_net = re.sub(r"\s+", " ", re.sub(r"\b(?:5g|4g)\b", "", rkey).strip())
            hit = (
                _DEVICE_SPECS_DB.get(rkey)
                or _DEVICE_SPECS_DB.get(rno_net)
                or _DEVICE_SPECS_DB.get(f"{rno_net} 5g")
                or _DEVICE_SPECS_DB.get(f"{rno_net} 4g")
            )

    if hit:
        screen, port, dims, cues, year = hit
        return {
            "screen": screen,
            "port": port,
            "dimensions": dims,
            "quick_cues": cues,
            "year": year,
            "exact": True,
        }

    # Smart offline family fallback so every model still gets useful port/series cues
    low = normalize_text(raw)
    if "iphone" in low:
        m = re.search(r"iphone\s*(\d+)", low)
        gen = int(m.group(1)) if m else 0
        port = "USB-C" if gen >= 15 else "Lightning"
        cues = [
            "Dynamic Island" if gen >= 15 else ("Bouton Home Touch ID" if gen <= 8 else "Encoche Face ID"),
            "3 caméras arrière" if "pro" in low else "2 caméras arrière",
        ]
        return {"screen": "OLED / Retina", "port": port, "dimensions": "", "quick_cues": cues, "year": "", "exact": False}
    if any(k in low for k in ("samsung", "galaxy", "xiaomi", "redmi", "poco", "pixel", "honor", "huawei", "oppo", "oneplus", "motorola")):
        cues = []
        if "ultra" in low:
            cues.append("Grand format Ultra")
        if "fold" in low or "flip" in low:
            cues.append("Écran pliable")
        return {"screen": "", "port": "USB-C", "dimensions": "", "quick_cues": cues, "year": "", "exact": False}

    return None
