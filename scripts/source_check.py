from __future__ import annotations

import json
from requests import RequestException

from app import load_dashboard


def main() -> None:
    try:
        dashboard = load_dashboard()
    except (RequestException, ValueError) as exc:
        raise SystemExit(f"River Watch fetch or parse failed ({type(exc).__name__})") from None

    quality = dashboard.get("data_quality", {})
    print(json.dumps({
        "live": dashboard.get("live", False),
        "fallback": dashboard.get("fallback", False),
        "source_updated_at": dashboard.get("source_updated_at"),
        "data_quality": quality,
    }, indent=2))
    if quality.get("station_count", 0) < 10:
        raise SystemExit("River Watch returned fewer than 10 stations")
    if not dashboard.get("live") or dashboard.get("fallback"):
        raise SystemExit("River Watch returned no current observations")
    if not quality.get("parser_ok"):
        raise SystemExit("River Watch data quality check failed")


if __name__ == "__main__":
    main()
