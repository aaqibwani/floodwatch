from __future__ import annotations

import argparse
import json
import os
import urllib.request


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-live", action="store_true", help="Require a current observation from the river feed")
    options = parser.parse_args()
    base = os.getenv("FLOODWATCH_URL", "http://127.0.0.1:8080").rstrip("/")
    responses = {}
    for path in ("/healthz", "/readyz", "/api/health", "/api/dashboard"):
        with urllib.request.urlopen(base + path, timeout=30) as response:
            if response.status != 200:
                raise SystemExit(f"{path} returned {response.status}")
            responses[path] = json.loads(response.read())
    if options.require_live:
        dashboard = responses["/api/dashboard"]
        health = responses["/api/health"]
        if not health.get("river_source_live") or not dashboard.get("live") or dashboard.get("fallback"):
            raise SystemExit("The application is running without current river data")
        if not dashboard.get("source_updated_at"):
            raise SystemExit("The live dashboard is missing its source observation timestamp")
        print(f"Latest river observation: {dashboard['source_updated_at']}")
    print("FloodWatch smoke checks passed")


if __name__ == "__main__":
    main()
