from __future__ import annotations
import json
import os
import urllib.request
base = os.getenv("FLOODWATCH_URL", "http://127.0.0.1:8080").rstrip("/")
for path in ("/healthz", "/readyz", "/api/health", "/api/dashboard"):
    with urllib.request.urlopen(base + path, timeout=15) as response:
        if response.status != 200:
            raise SystemExit(f"{path} returned {response.status}")
        if path.startswith("/api/") or path.endswith("z"):
            json.loads(response.read())
print("FloodWatch smoke checks passed")
