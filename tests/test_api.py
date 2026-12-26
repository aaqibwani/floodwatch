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


if __name__ == "__main__":
    unittest.main()
