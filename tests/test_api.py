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


    @staticmethod
    def river_page(body, url="https://kashmirfloodwatch.com/RiverWatch.aspx", status=200):
        response = server.requests.Response()
        response.url = url
        response.status_code = status
        response.headers["Content-Type"] = "text/html; charset=utf-8"
        response.encoding = "utf-8"
        response._content = body.encode("utf-8")
        return response

    def test_fresh_partial_listing_keeps_missing_gauges_unknown(self) -> None:
        endpoint = "https://kashmirfloodwatch.com/RiverWatch.aspx"
        sample = '<a href="DetailsPage.aspx?id=1">Sangam 1590.826 m 26 Dec 2026 17:00 Below Warning Level</a>'
        now = server.datetime(2026, 12, 26, 17, 10, tzinfo=server.IST)
        with patch.dict(os.environ, {"DATA_MODE": "live"}), patch.object(
            server, "RIVER_URL", endpoint
        ), patch.object(server, "_now", return_value=now), patch.object(
            server.HTTP, "get", return_value=self.river_page(sample)
        ) as fetch:
            response = self.client.get("/api/dashboard")
        self.assertEqual(response.status_code, 200)
        dashboard = response.get_json()
        self.assertTrue(dashboard["live"])
        self.assertFalse(dashboard["fallback"])
        self.assertEqual(dashboard["data_quality"]["fresh_station_count"], 1)
        by_id = {station["id"]: station for station in dashboard["stations"]}
        self.assertEqual(by_id["1"]["status"], "normal")
        self.assertIsNone(by_id["2"]["observed_at"])
        self.assertIsNone(by_id["2"]["reduced_level_m"])
        self.assertEqual(by_id["2"]["status"], "no-data")
        fetch.assert_called_once()

    def test_same_network_alert_page_can_supply_current_table_rows(self) -> None:
        endpoint = "https://kashmirfloodwatch.com/RiverWatch.aspx"
        alternative = "https://kashmirfloodwatch.com/StationAboveDangerLevel.aspx"
        html = (
            '<table><tr><td><a href="DetailsPage.aspx?id=1">Sangam</a></td>'
            '<td>1590.826 m</td><td>0.00 ft</td><td>26 Dec 2026</td>'
            '<td>17:00</td><td>Below Warning Level</td></tr></table>'
        )
        now = server.datetime(2026, 12, 26, 17, 10, tzinfo=server.IST)
        with patch.dict(os.environ, {"DATA_MODE": "live"}), patch.object(
            server, "RIVER_URL", endpoint
        ), patch.object(server, "_now", return_value=now), patch.object(
            server.HTTP, "get", side_effect=[self.river_page(""), self.river_page(html, alternative)]
        ):
            dashboard = self.client.get("/api/dashboard").get_json()
            health = self.client.get("/api/health").get_json()
        self.assertTrue(dashboard["live"])
        self.assertEqual(dashboard["source_url"], alternative)
        self.assertEqual(dashboard["stations"][0]["gauge_value"], 0.0)
        self.assertEqual([probe["outcome"] for probe in health["river_watch_probes"]],
                         ["empty_body", "current_observations"])

    def test_challenge_page_is_classified_without_alternate_request(self) -> None:
        endpoint = "https://kashmirfloodwatch.com/RiverWatch.aspx"
        html = "<html><title>Just a moment...</title><body>private response marker</body></html>"
        with patch.dict(os.environ, {"DATA_MODE": "live"}), patch.object(
            server, "RIVER_URL", endpoint
        ), patch.object(server.HTTP, "get", return_value=self.river_page(html)) as fetch:
            dashboard = self.client.get("/api/dashboard").get_json()
            health = self.client.get("/api/health").get_json()
        self.assertTrue(dashboard["fallback"])
        self.assertFalse(dashboard["live"])
        self.assertIn("access_interstitial", dashboard["error"])
        probe = health["river_watch_probes"][0]
        self.assertEqual(probe["http_status"], 200)
        self.assertEqual(probe["outcome"], "access_interstitial")
        self.assertNotIn("private response marker", str(probe))
        fetch.assert_called_once()

    def test_observation_in_shared_row_is_not_assigned_to_two_stations(self) -> None:
        html = (
            '<table><tr><td><a href="DetailsPage.aspx?id=1">Sangam</a></td>'
            '<td><a href="DetailsPage.aspx?id=2">Pampore</a></td>'
            '<td>1590.826 m</td><td>26 Dec 2026</td><td>17:00</td></tr></table>'
        )
        stations = server.parse_live_dashboard(html)
        self.assertEqual(len(stations), 2)
        self.assertTrue(all(station["observed_at"] is None for station in stations))
        self.assertTrue(all(station["reduced_level_m"] is None for station in stations))

    def test_stale_cache_evicts_oldest_entries_when_full(self) -> None:
        cache = server.StaleCache(max_entries=16)
        for index in range(20):
            cache.set(f"k{index}", 60, index)
        self.assertEqual(len(cache._values), 16)
        self.assertFalse(cache.get("k0")[0])
        self.assertIsNone(cache.get("k0")[1])
        self.assertEqual(cache.get("k19"), (True, 19))

    def test_weather_and_releases_sanitize_upstream_errors(self) -> None:
        with patch.dict(os.environ, {"DATA_MODE": "live", "RESERVOIR_FEED_URL": "https://secret.example.test/feed"}), patch.object(
            server.HTTP, "get", side_effect=ConnectionError("internal-upstream-host-leaked")
        ):
            weather = self.client.get("/api/weather?lat=34.0&lon=74.9")
            releases = self.client.get("/api/releases")
        self.assertEqual(weather.status_code, 503)
        self.assertNotIn("internal-upstream-host-leaked", weather.get_json()["error"])
        self.assertIn("ConnectionError", weather.get_json()["error"])
        self.assertEqual(releases.status_code, 200)
        self.assertNotIn("internal-upstream-host-leaked", releases.get_json()["error"])
        self.assertIn("ConnectionError", releases.get_json()["error"])

    def test_frontend_exposes_floodwatch_api_and_has_no_question_placeholders(self) -> None:
        root = self.client.get("/")
        self.assertNotIn(b"???", root.data)
        self.assertIn(b'id="mapZoomIn"', root.data)
        javascript = self.client.get("/static/app.js")
        self.addCleanup(javascript.close)
        self.assertIn(b"window.FloodWatch", javascript.data)
        self.assertIn(b"setRiverLevel", javascript.data)


if __name__ == "__main__":
    unittest.main()
