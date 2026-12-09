import unittest

from backend.classifier import parse_query, title_matches_query


class PhoneVariants(unittest.TestCase):
    def test_exact_variants_and_noise(self):
        examples = [
            ("GalaxyS24", "Écran Samsung Galaxy S24", True),
            ("Galaxy-S24", "Écran Samsung GalaxyS24+", False),
            ("Galaxy S23 +", "LCD Galaxy-S23 Plus", True),
            ("Redmi Note 13 Pro+", "LCD Redmi Note13 Pro+ 5G", True),
            ("Redmi Note 13 Pro", "LCD Redmi Note 13 Pro+5G", False),
            ("Pixel 8 128GB noir Grade A", "Écran Google Pixel8", True),
            ("Pixel 8", "LCD Pixel 8a", False),
            ("iPhone 16e", "Écran iPhone 16 e", True),
            ("iPhone 16", "Écran iPhone 16 e", False),
            ("iPhone 16", "Écran iPhone 16 Grade A+", True),
            ("OnePlus 12R 256 Go", "OLED OnePlus12R", True),
            ("OnePlus 12", "OLED OnePlus 12 R", False),
            ("Redmi Note 12S", "Écran Xiaomi Redmi Note 12 S", True),
            ("Galaxy A15 4G", "LCD Galaxy A15 5G", False),
            ("Galaxy A15 LTE", "LCD Galaxy A15 4G", True),
            ("iPhone 15 Pro 5G", "OLED iPhone 15 Pro Grade A", True),
            ("Pixel 9 Pro Max", "Écran Pixel 9 Pro XL", False),
            ("iPhone 15 Ultra", "OEM iPhone 15 Pro Max OLED", False),
            ("Galaxy Z Flip 6", "OLED Samsung Galaxy Z Flip6", True),
            ("Galaxy S24", "Screen protector for Galaxy S24", False),
            ("Oppo Reno 12 Pro", "OLED OPPO Reno12 Pro", True),
            ("Pixel 8", "LCD cable for Pixel 8", False),
            ("iPhone 15", "Protective case with screen cover for iPhone 15", False),
        ]
        for model, title, expected in examples:
            with self.subTest(model=model, title=title):
                self.assertEqual(title_matches_query(title, parse_query("écran " + model)), expected)

    def test_bare_model_rejects_accessories(self):
        for title in ("Screen protector for iPhone 15", "USB cable for iPhone 15", "Case for iPhone 15"):
            self.assertFalse(title_matches_query(title, parse_query("iPhone 15")), title)
