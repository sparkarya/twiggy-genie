"""Seed fingerprints are from the supplied v1 ZIP. Ignore only checkout line endings."""
import csv
import hashlib
import json
from pathlib import Path
import unittest

DATA = Path(__file__).resolve().parents[1] / "data"
EXPECTED = {
    "intents.json": "9135aee90a94cc974c912253203610d96d07e3c94f9afa4b1b42bd012df0a2bc",
    "dishes.csv": "094df53f74f2a296ab7155db57f8adfc5c8414508843633bae3b809254d5184f",
    "README.md": "15ee2593a9cf02bf73914b46c2cd5a4428fb03dbbb85daa2b59443a3c3c320b2",
    "restaurants.csv": "a8853ff413dd55d39ad70d06a5ded732f6a0b3b8c24c6f40960e1adb25c9c60a",
    "dishes.json": "c83e1dea36bc499cc46e5b01205694a7c3315d16720ab6caea08b3ed15b15c23",
    "restaurants.json": "4b5456c2fc5d90e8f641a93bf0ed376503597e3eab25f3b7b5b1142235eaed08",
}


class IntegrityTests(unittest.TestCase):
    def test_organizer_files(self):
        for filename, expected in EXPECTED.items():
            with self.subTest(filename=filename):
                raw = (DATA / filename).read_bytes().replace(b"\r\n", b"\n")
                self.assertEqual(hashlib.sha256(raw).hexdigest(), expected)

    def test_json_and_csv_mapping(self):
        for name in ("restaurants", "dishes"):
            rows = json.loads((DATA / (name + ".json")).read_text(encoding="utf-8"))
            with (DATA / (name + ".csv")).open(newline="", encoding="utf-8") as f:
                table = list(csv.DictReader(f))
            self.assertEqual(len(rows), len(table))
            for a, b in zip(rows, table):
                self.assertEqual(a["id"], b["id"])
                self.assertEqual(a["name"], b["name"])
                if name == "dishes":
                    self.assertEqual(a["restaurant_id"], b["restaurant_id"])
                    self.assertEqual(a["price"], int(b["price"]))
                    self.assertEqual(";".join(a["allergens"]), b["allergens"])
