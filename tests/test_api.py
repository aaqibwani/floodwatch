from __future__ import annotations

import json
import os
import threading
import unittest
from urllib.request import urlopen

os.environ["DATA_MODE"] = "fixture"
os.environ["QUIET_HTTP_LOGS"] = "1"

from app import create_server  # noqa: E402


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = create_server(host="127.0.0.1", port=0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def get_json(self, path: str) -> dict:
        with urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as response:  # noqa: S310 - loopback test server
            self.assertEqual(response.status, 200)
            return json.loads(response.read().decode("utf-8"))

    def test_healthz(self) -> None:
        self.assertEqual(self.get_json("/healthz")["status"], "ok")

    def test_root_and_static_assets(self) -> None:
        with urlopen(f"http://127.0.0.1:{self.port}/", timeout=5) as response:  # noqa: S310
            html = response.read().decode("utf-8")
        self.assertIn("How is your area today?", html)
        self.assertIn('/static/styles.css', html)
        with urlopen(f"http://127.0.0.1:{self.port}/static/app.js", timeout=5) as response:  # noqa: S310
            javascript = response.read().decode("utf-8")
        self.assertIn("loadDashboard", javascript)

    def test_dashboard_api(self) -> None:
        payload = self.get_json("/api/dashboard")
        self.assertEqual(len(payload["stations"]), 17)
        self.assertFalse(payload["fallback"])

    def test_station_api(self) -> None:
        payload = self.get_json("/api/stations/2")
        self.assertEqual(payload["name"], "Pampore")
        self.assertEqual(payload["status"], "danger")
        self.assertEqual(payload["threshold_unit"], "m")


if __name__ == "__main__":
    unittest.main()
