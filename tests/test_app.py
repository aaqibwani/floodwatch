from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["DATA_MODE"] = "fixture"
os.environ["APP_CONTACT"] = "test@example.com"
os.environ["SECURITY_CONTACT"] = "security@example.com"

from app import (  # noqa: E402
    app,
    parse_detail_html,
    parse_live_dashboard,
    trend_outlook,
    _status_from_text,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


class ParserTests(unittest.TestCase):
    @patch('app._current_observation', return_value=True)
    def test_dashboard_status_and_units(self, _current) -> None:
        stations = parse_live_dashboard((FIXTURES / "dashboard.html").read_text())
        self.assertEqual(len(stations), 3)
        by_id = {item["id"]: item for item in stations}
        self.assertEqual(by_id["1"]["gauge_unit"], "ft")
        self.assertEqual(by_id["1"]["official_status"], "Below Warning Level")
        self.assertEqual(by_id["1"]["status"], "normal")
        self.assertEqual(by_id["2"]["status"], "warning")
        self.assertAlmostEqual(by_id["2"]["reduced_level_m"], 1587.244)


    def test_official_below_warning_is_normal(self) -> None:
        self.assertEqual(_status_from_text("Below Warning Level"), "normal")
        self.assertEqual(_status_from_text("Warning Level (Flood Declaration)"), "warning")
        self.assertEqual(_status_from_text("Danger Level"), "danger")


    @patch('app._current_observation', return_value=True)
    def test_current_source_below_warning_stations_are_all_normal(self, _current) -> None:
        stations = parse_live_dashboard((FIXTURES / "live-current.html").read_text())
        self.assertEqual(len(stations), 17)
        self.assertTrue(all(item["status"] == "normal" for item in stations))

    @patch('app._current_observation', return_value=True)
    def test_detail_thresholds_and_falling_trend(self, _current) -> None:
        station = {"id": "2", "name": "Pampore", "river": "Jhelum", "district": "Pulwama", "status": "warning"}
        detail = parse_detail_html((FIXTURES / "detail.html").read_text(), station)
        self.assertTrue(detail["thresholds_verified"])
        self.assertEqual(detail["current_unit"], "m")
        self.assertAlmostEqual(detail["warning"], 1587.184)
        self.assertAlmostEqual(detail["trend_1h"], -0.07)
        self.assertEqual(detail["status"], "warning")

    @patch('app._current_observation', return_value=True)
    def test_trend_outlook_is_labelled_non_official(self, _current) -> None:
        station = {"id": "2", "name": "Pampore", "river": "Jhelum", "district": "Pulwama", "status": "warning"}
        detail = parse_detail_html((FIXTURES / "detail.html").read_text(), station)
        outlook = trend_outlook(detail)
        self.assertTrue(outlook["available"])
        self.assertFalse(outlook["official"])
        self.assertEqual(outlook["source_type"], "trend")
        self.assertGreaterEqual(len(outlook["points"]), 8)


    def test_missing_live_fields_do_not_reuse_archived_readings(self) -> None:
        readings = parse_live_dashboard('<a href="DetailsPage.aspx?id=1">Sangam</a>')
        station = readings[0]
        self.assertIsNone(station["observed_at"])
        self.assertIsNone(station["gauge_value"])
        self.assertIsNone(station["reduced_level_m"])
        self.assertEqual(station["status"], "no-data")

    def test_stale_observation_has_no_trend_forecast(self) -> None:
        detail = {
            "current_value": 12.0,
            "current_unit": "ft",
            "observed_at": "2000-07-25T16:02:00+05:30",
            "history": [
                {"observed_at": "2000-07-25T15:02:00+05:30", "value": 11.0, "unit": "ft"},
                {"observed_at": "2000-07-25T16:02:00+05:30", "value": 12.0, "unit": "ft"},
            ],
        }
        self.assertFalse(trend_outlook(detail)["available"])


    @patch('app._current_observation', return_value=True)
    def test_mixed_threshold_units_are_not_verified(self, _current) -> None:
        html = (FIXTURES / "detail.html").read_text(encoding="utf-8")
        html = html.replace("Danger Level: 1590.334 m", "Danger Level: 1590.334 ft")
        detail = parse_detail_html(html, {"id": "2", "status": "warning"})
        self.assertFalse(detail["thresholds_verified"])
        self.assertEqual(detail["status"], "warning")


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        app.config.update(TESTING=True)
        self.client = app.test_client()

    def test_root_and_legal_pages(self) -> None:
        root = self.client.get("/")
        self.assertEqual(root.status_code, 200)
        self.assertIn(b"Dashboard", root.data)
        self.assertNotIn(b"Connect an approved CWC", root.data)
        self.assertNotIn(b"Production Controls", root.data)
        self.assertEqual(self.client.get("/privacy").status_code, 200)
        self.assertEqual(self.client.get("/terms").status_code, 200)

    def test_health_and_security_headers(self) -> None:
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "ok")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertEqual(self.client.get("/readyz").status_code, 200)

    def test_fixture_apis(self) -> None:
        dashboard = self.client.get("/api/dashboard").get_json()
        self.assertEqual(len(dashboard["stations"]), 17)
        detail = self.client.get("/api/stations/2").get_json()
        self.assertTrue(detail["thresholds_verified"])
        self.assertAlmostEqual(detail["trend_1h"], -0.07)
        forecast = self.client.get("/api/forecast/2").get_json()
        self.assertFalse(forecast["available"])
        weather = self.client.get("/api/weather?lat=34.0&lon=74.9").get_json()
        self.assertGreaterEqual(len(weather["hourly"]), 12)

    def test_invalid_weather_location(self) -> None:
        response = self.client.get("/api/weather?lat=999&lon=74")
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
