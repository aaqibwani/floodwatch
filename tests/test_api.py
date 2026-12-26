from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from requests import ConnectionError

import app as server


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        environment = patch.dict(os.environ, {"DATA_MODE": "fixture"})
        environment.start()
        self.addCleanup(environment.stop)
        cache = patch.object(server, "CACHE", server.StaleCache())
        cache.start()
        self.addCleanup(cache.stop)
        self.client = server.app.test_client()

    def test_root_and_static_assets(self) -> None:
        root = self.client.get("/")
        self.assertEqual(root.status_code, 200)
        self.assertIn(b"/static/styles.css", root.data)
        javascript = self.client.get("/static/app.js")
        self.addCleanup(javascript.close)
        self.assertEqual(javascript.status_code, 200)
        self.assertIn(b"loadDashboard", javascript.data)

    def test_unknown_station_returns_404(self) -> None:
        for endpoint in ("stations", "forecast"):
            with self.subTest(endpoint=endpoint):
                response = self.client.get(f"/api/{endpoint}/unknown")
                self.assertEqual(response.status_code, 404)

    def test_cold_cache_source_failure_preserves_station_drilldown(self) -> None:
        with patch.dict(os.environ, {"DATA_MODE": "live"}), patch.object(
            server.HTTP, "get", side_effect=ConnectionError("offline")
        ):
            dashboard = self.client.get("/api/dashboard")
            detail = self.client.get("/api/stations/2")
            forecast = self.client.get("/api/forecast/2")
        self.assertEqual(dashboard.status_code, 200)
        self.assertTrue(dashboard.get_json()["fallback"])
        self.assertFalse(dashboard.get_json()["live"])
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.get_json()["fallback"])
        self.assertEqual(forecast.status_code, 200)
        self.assertFalse(forecast.get_json()["available"])


    def test_station_detail_prefers_newer_official_dashboard_observation(self) -> None:
        newer_time = server._now()
        older_time = newer_time - server.timedelta(hours=4)
        summary = {
            "id": "2",
            "observed_at": newer_time.isoformat(),
            "gauge_value": 0.0,
            "gauge_unit": "ft",
            "status": "normal",
            "live": True,
        }
        detail = {
            "current_value": 18.0,
            "current_unit": "ft",
            "observed_at": older_time.isoformat(),
            "thresholds_verified": True,
            "threshold_unit": "ft",
            "fallback": True,
            "live": False,
        }
        result = server._newest_station_reading(detail, summary)
        self.assertEqual(result["current_value"], 0.0)
        self.assertEqual(result["observed_at"], newer_time.isoformat())
        self.assertEqual(result["observation_source"], "river-watch")
        self.assertTrue(result["live"])
        self.assertFalse(result["thresholds_verified"])

    def test_live_detail_survives_historical_dashboard_fallback(self) -> None:
        now = server._now()
        detail = {"current_value": 12.0, "live": True, "observed_at": now.isoformat(), "status": "normal"}
        summary = {"gauge_value": 18.0, "fallback": True, "observed_at": now.isoformat(), "status": "warning"}
        self.assertIs(server._newest_station_reading(detail, summary), detail)

    def test_observation_parser_accepts_24_hour_and_compact_pm(self) -> None:
        expected = "2026-07-25T16:04:00+05:30"
        self.assertEqual(server._parse_observation("25 Jul 2026 16:04"), expected)
        self.assertEqual(server._parse_observation("25 Jul 2026 4:04PM"), expected)


if __name__ == "__main__":
    unittest.main()
