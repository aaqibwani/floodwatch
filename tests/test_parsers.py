from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("DATA_MODE", "fixture")

from floodwatch import (  # noqa: E402
    FloodWatchClient,
    calculate_trend,
    classify_value,
    parse_dashboard_html,
    parse_detail_html,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


class ParserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dashboard = parse_dashboard_html((FIXTURES / "dashboard.html").read_text(encoding="utf-8"))

    def test_dashboard_station_count_and_statuses(self) -> None:
        self.assertEqual(len(self.dashboard["stations"]), 17)
        stations = {item["id"]: item for item in self.dashboard["stations"]}
        self.assertEqual(stations["1"]["name"], "Sangam")
        self.assertEqual(stations["1"]["status"], "normal")
        self.assertEqual(stations["2"]["status"], "danger")
        self.assertEqual(stations["3"]["status"], "warning")
        self.assertEqual(stations["3"]["gauge_unit"], "ft")

    def test_dashboard_rainfall_and_bulletins(self) -> None:
        rainfall = {item["name"]: item["values_mm"] for item in self.dashboard["rainfall"]}
        self.assertEqual(rainfall["Sangam"]["24"], 14.0)
        self.assertEqual(rainfall["Ram Munshi Bagh"]["24"], 1.5)
        self.assertGreaterEqual(len(self.dashboard["bulletins"]), 1)
        self.assertTrue(self.dashboard["bulletins"][0]["url"].startswith("https://"))

    def test_sangam_detail_feet_thresholds(self) -> None:
        detail = parse_detail_html(
            (FIXTURES / "detail-1.html").read_text(encoding="utf-8"),
            "1",
            "https://example.test/1",
        )
        self.assertEqual(detail["name"], "Sangam")
        self.assertEqual(detail["current_unit"], "ft")
        self.assertAlmostEqual(detail["current_value"], 19.77)
        self.assertEqual(detail["warning"], 21.0)
        self.assertEqual(detail["danger"], 25.0)
        self.assertEqual(detail["status"], "normal")
        self.assertEqual(len(detail["history"]), 6)
        self.assertAlmostEqual(calculate_trend(detail["history"], 1), 0.06)

    def test_pampore_absolute_metre_thresholds(self) -> None:
        detail = parse_detail_html(
            (FIXTURES / "detail-2.html").read_text(encoding="utf-8"),
            "2",
            "https://example.test/2",
        )
        self.assertEqual(detail["name"], "Pampore")
        self.assertEqual(detail["current_unit"], "m")
        self.assertAlmostEqual(detail["current_value"], 1587.774)
        self.assertAlmostEqual(detail["danger"], 1587.684)
        self.assertEqual(detail["status"], "danger")

    def test_classification_boundaries(self) -> None:
        self.assertEqual(classify_value(None, 10, 12, 15), "no-data")
        self.assertEqual(classify_value(9.9, 10, 12, 15), "normal")
        self.assertEqual(classify_value(10, 10, 12, 15), "warning")
        self.assertEqual(classify_value(12, 10, 12, 15), "danger")
        self.assertEqual(classify_value(15, 10, 12, 15), "extreme")


class ClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous = os.environ.get("DATA_MODE")
        os.environ["DATA_MODE"] = "fixture"
        self.client = FloodWatchClient(ROOT)

    def tearDown(self) -> None:
        if self.previous is None:
            os.environ.pop("DATA_MODE", None)
        else:
            os.environ["DATA_MODE"] = self.previous

    def test_fixture_dashboard(self) -> None:
        result = self.client.dashboard()
        self.assertFalse(result["live"])
        self.assertFalse(result["fallback"])
        self.assertEqual(len(result["stations"]), 17)

    def test_fixture_station_detail_preserves_station_identity(self) -> None:
        detail = self.client.station_detail("4")
        self.assertEqual(detail["name"], "Asham")
        self.assertEqual(detail["id"], "4")
        self.assertEqual(detail["official_status"], "Below Warning Level")


if __name__ == "__main__":
    unittest.main()
