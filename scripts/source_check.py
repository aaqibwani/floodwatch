from __future__ import annotations
import json
import sys
from app import HTTP, RIVER_URL, parse_live_dashboard

response = HTTP.get(RIVER_URL, timeout=20)
response.raise_for_status()
stations = parse_live_dashboard(response.text)
counts = {}
for station in stations:
    counts[station["status"]] = counts.get(station["status"], 0) + 1
if len(stations) < 10:
    raise SystemExit(f"Source returned only {len(stations)} stations")
if counts.get("no-data", 0):
    raise SystemExit(f"Unrecognised status for {counts['no-data']} stations")
print(json.dumps({"station_count": len(stations), "status_counts": counts}, indent=2))
