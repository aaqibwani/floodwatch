from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

IST = timezone(timedelta(hours=5, minutes=30))
BASE_URL = "https://kashmirfloodwatch.com/"
RIVER_WATCH_URL = urljoin(BASE_URL, "RiverWatch.aspx")
RAINFALL_WATCH_URL = urljoin(BASE_URL, "RainfallWatchFull.aspx")
ALERTS_URL = urljoin(BASE_URL, "StationAboveDangerLevel.aspx")
DASHBOARD_URL = RIVER_WATCH_URL

STATUS_MAP = {
    "below warning level": "normal",
    "warning level (flood declaration)": "warning",
    "warning level": "warning",
    "flood declaration": "warning",
    "danger level": "danger",
    "highest flood level": "extreme",
    "hfl": "extreme",
}

# Approximate marker positions for situational display. They are not survey-grade coordinates.
COORDINATES = {
    "sangam": (33.8333, 75.0669),
    "pampore": (34.0060, 74.9300),
    "ram munshi bagh": (34.0694, 74.8386),
    "asham": (34.3385, 74.5880),
    "wular": (34.3380, 74.5950),
    "vishow nallah khudwani": (33.7100, 75.1100),
    "rambiyara nallah wachi": (33.7900, 75.0600),
    "lidder nallah batkoot": (34.0100, 75.3300),
    "romshi nallah aglar": (33.8600, 74.9300),
    "aru nallah pahalgam": (34.0160, 75.3160),
    "sheshnag nallah betab valley": (34.0010, 75.3110),
    "romshi nallah pohu": (33.9100, 74.8500),
    "aripal nallah pastuna": (33.9460, 75.0800),
    "doodganga nallah brenwar": (33.8000, 74.6800),
    "dachigam nallah": (34.1360, 74.9910),
    "erin nallah papchan": (34.4290, 74.6500),
    "madumati nallah sonarwani": (34.4520, 74.6100),
}

DISTRICTS = {
    "sangam": "Anantnag",
    "pampore": "Pulwama",
    "ram munshi bagh": "Srinagar",
    "asham": "Bandipora",
    "wular": "Bandipora",
    "vishow nallah khudwani": "Kulgam",
    "rambiyara nallah wachi": "Shopian",
    "lidder nallah batkoot": "Anantnag",
    "romshi nallah aglar": "Pulwama",
    "aru nallah pahalgam": "Anantnag",
    "sheshnag nallah betab valley": "Anantnag",
    "romshi nallah pohu": "Pulwama",
    "aripal nallah pastuna": "Pulwama",
    "doodganga nallah brenwar": "Budgam",
    "dachigam nallah": "Srinagar",
    "erin nallah papchan": "Bandipora",
    "madumati nallah sonarwani": "Bandipora",
}

RIVERS = {
    "sangam": "Jhelum",
    "pampore": "Jhelum",
    "ram munshi bagh": "Jhelum",
    "asham": "Jhelum",
    "wular": "Wular Lake / Jhelum",
}

MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
DATE_RE = rf"\d{{1,2}}\s+(?:{MONTHS})\s+\d{{4}}"
TIME_RE = r"\d{1,2}:\d{2}\s*(?:AM|PM)"


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def normalize_key(value: str) -> str:
    value = value.lower().replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return normalize_space(value)


def parse_datetime(date_text: str, time_text: str) -> str | None:
    try:
        dt = datetime.strptime(f"{normalize_space(date_text)} {normalize_space(time_text)}", "%d %b %Y %I:%M %p")
        return dt.replace(tzinfo=IST).isoformat()
    except (ValueError, TypeError):
        return None


def status_code(status_text: str | None) -> str:
    text = normalize_space(status_text or "").lower()
    for label, code in STATUS_MAP.items():
        if label in text:
            return code
    return "no-data"


def classify_value(value: float | None, warning: float | None, danger: float | None, hfl: float | None) -> str:
    if value is None:
        return "no-data"
    if hfl is not None and value >= hfl:
        return "extreme"
    if danger is not None and value >= danger:
        return "danger"
    if warning is not None and value >= warning:
        return "warning"
    return "normal"


def station_coordinates(name: str) -> tuple[float, float]:
    key = normalize_key(name)
    if key in COORDINATES:
        return COORDINATES[key]
    for candidate, coords in COORDINATES.items():
        if candidate in key or key in candidate:
            return coords
    return (34.0837, 74.7973)


def station_district(name: str) -> str:
    key = normalize_key(name)
    for candidate, district in DISTRICTS.items():
        if candidate in key or key in candidate:
            return district
    return "Jammu & Kashmir"


def station_river(name: str) -> str:
    key = normalize_key(name)
    for candidate, river in RIVERS.items():
        if candidate in key or key in candidate:
            return river
    if "nallah" in key:
        return name.split("(")[0].strip()
    return "Jhelum basin"


def _parse_station_anchor(text: str, station_id: str, href: str) -> dict[str, Any] | None:
    text = normalize_space(text)
    # Example:
    # Sangam 1590.826 m 24 Jul 2026 19.77 Feet 9:00 PM Below Warning Level
    pattern = re.compile(
        rf"^(?P<name>.+?)\s+(?P<rl>-?\d+(?:\.\d+)?)\s+(?:m|Metre)\s+"
        rf"(?P<date>{DATE_RE})\s+"
        rf"(?:(?P<gauge>-?\d+(?:\.\d+)?)\s+(?P<unit>Feet|ft|metre|meter|m)\s+)?"
        rf"(?P<time>{TIME_RE})\s+"
        rf"(?P<status>.+)$",
        re.IGNORECASE,
    )
    match = pattern.match(text)
    if not match:
        return None

    groups = match.groupdict()
    name = normalize_space(groups["name"])
    latitude, longitude = station_coordinates(name)
    gauge = float(groups["gauge"]) if groups.get("gauge") else None
    gauge_unit = groups.get("unit")
    if gauge_unit:
        gauge_unit = "ft" if gauge_unit.lower() in {"feet", "ft"} else "m"
    observed_at = parse_datetime(groups["date"], groups["time"])
    official_status = normalize_space(groups["status"])

    return {
        "id": str(station_id),
        "name": name,
        "district": station_district(name),
        "river": station_river(name),
        "latitude": latitude,
        "longitude": longitude,
        "reduced_level_m": float(groups["rl"]),
        "gauge_value": gauge,
        "gauge_unit": gauge_unit,
        "observed_at": observed_at,
        "official_status": official_status,
        "status": status_code(official_status),
        "detail_url": urljoin(BASE_URL, href),
    }


def _extract_station_id(href: str) -> str | None:
    match = re.search(r"DetailsPage\.aspx\?id=(\d+)", href or "", re.IGNORECASE)
    return match.group(1) if match else None


def parse_dashboard_html(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    stations: list[dict[str, Any]] = []
    seen: set[str] = set()

    for anchor in soup.find_all("a", href=True):
        station_id = _extract_station_id(anchor.get("href", ""))
        if not station_id or station_id in seen:
            continue
        parsed = _parse_station_anchor(anchor.get_text(" ", strip=True), station_id, anchor["href"])
        if parsed:
            stations.append(parsed)
            seen.add(station_id)

    # Some versions of the site render current cards without unique anchors in a crawler view.
    # Fall back to scanning lines, but do not invent station IDs.
    if not stations:
        text = soup.get_text("\n", strip=True)
        for line_no, line in enumerate(text.splitlines(), start=1):
            parsed = _parse_station_anchor(line, f"line-{line_no}", DASHBOARD_URL)
            if parsed:
                stations.append(parsed)

    rainfall_rows: list[tuple[str, float]] = []
    rain_pattern = re.compile(r"^ARG\s+(.+?)\s+(-?\d+(?:\.\d+)?)\s*mm$", re.IGNORECASE)
    for anchor in soup.find_all("a"):
        match = rain_pattern.match(normalize_space(anchor.get_text(" ", strip=True)))
        if match:
            rainfall_rows.append((normalize_space(match.group(1)), float(match.group(2))))

    rainfall: list[dict[str, Any]] = []
    if rainfall_rows:
        first_name = normalize_key(rainfall_rows[0][0])
        block_size = next(
            (idx for idx, row in enumerate(rainfall_rows[1:], start=1) if normalize_key(row[0]) == first_name),
            len(rainfall_rows),
        )
        durations = [1, 3, 6, 12, 24]
        grouped: dict[str, dict[str, Any]] = {}
        for duration_index, duration in enumerate(durations):
            chunk = rainfall_rows[duration_index * block_size : (duration_index + 1) * block_size]
            for name, value in chunk:
                item = grouped.setdefault(normalize_key(name), {"name": name, "values_mm": {}})
                item["values_mm"][str(duration)] = value
        rainfall = list(grouped.values())

    bulletins: list[dict[str, str]] = []
    bulletin_seen: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        text = normalize_space(anchor.get_text(" ", strip=True))
        lowered = text.lower()
        if ("update" in lowered or "bulletin" in lowered or "advisory" in lowered) and text not in bulletin_seen:
            bulletins.append({"title": text, "url": urljoin(BASE_URL, anchor["href"])})
            bulletin_seen.add(text)

    observed_times = [s["observed_at"] for s in stations if s.get("observed_at")]
    source_updated_at = max(observed_times) if observed_times else None
    return {
        "stations": stations,
        "rainfall": rainfall,
        "bulletins": bulletins[:8],
        "source_updated_at": source_updated_at,
    }


def _find_value(text: str, label_pattern: str) -> tuple[float | None, str | None]:
    match = re.search(
        rf"{label_pattern}\s*:?\s*(-?\d+(?:\.\d+)?)\s*(Feet|ft|metre|meter|m)\b",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None, None
    unit = "ft" if match.group(2).lower() in {"feet", "ft"} else "m"
    return float(match.group(1)), unit


def parse_detail_html(html: str, station_id: str, source_url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    text = normalize_space(soup.get_text(" ", strip=True))

    current_match = re.search(
        r"(?:List View\s+Chart View\s+)?(?P<name>.+?)\s+(?P<value>-?\d+(?:\.\d+)?)\s*(?P<unit>ft|Feet|m|metre|meter)\s+Water Level",
        text,
        re.IGNORECASE,
    )
    name = normalize_space(current_match.group("name")) if current_match else f"Station {station_id}"
    if name.lower().startswith("government of jammu"):
        # The greedy source text may include the page header. Recover the final title-like token.
        fragments = re.split(r"River Watch|Rainfall Watch|List View|Chart View", name, flags=re.IGNORECASE)
        name = normalize_space(fragments[-1]) or f"Station {station_id}"

    current_value = float(current_match.group("value")) if current_match else None
    current_unit = None
    if current_match:
        current_unit = "ft" if current_match.group("unit").lower() in {"ft", "feet"} else "m"

    hfl, hfl_unit = _find_value(text, r"HFL\s+Level")
    danger, danger_unit = _find_value(text, r"Danger\s+Level")
    warning, warning_unit = _find_value(text, r"warning\s+Level")
    zero_match = re.search(r"RL\s+of\s+zero\s+of\s+gauge\s*=\s*(-?\d+(?:\.\d+)?)\s*m", text, re.IGNORECASE)
    gauge_zero_m = float(zero_match.group(1)) if zero_match else None

    history_pattern = re.compile(
        rf"(?P<date>{DATE_RE})\s+(?P<time>{TIME_RE})\s+"
        rf"(?:(?P<rl>-?\d+(?:\.\d+)?)\s+m\s+)?"
        rf"(?P<gauge>-?\d+(?:\.\d+)?)\s*(?P<unit>ft|Feet|m|metre|meter)\b",
        re.IGNORECASE,
    )
    history: list[dict[str, Any]] = []
    seen_times: set[str] = set()
    for match in history_pattern.finditer(text):
        observed_at = parse_datetime(match.group("date"), match.group("time"))
        if not observed_at or observed_at in seen_times:
            continue
        unit = "ft" if match.group("unit").lower() in {"ft", "feet"} else "m"
        history.append(
            {
                "observed_at": observed_at,
                "reduced_level_m": float(match.group("rl")) if match.group("rl") else None,
                "value": float(match.group("gauge")),
                "unit": unit,
            }
        )
        seen_times.add(observed_at)

    history.sort(key=lambda item: item["observed_at"])
    if history:
        latest = history[-1]
        current_value = latest["value"]
        current_unit = latest["unit"]
        latest_rl = latest.get("reduced_level_m")
    else:
        latest_rl = None

    threshold_unit = warning_unit or danger_unit or hfl_unit or current_unit
    if current_unit and threshold_unit and current_unit != threshold_unit:
        # Do not compare unlike units. Preserve values for display only.
        computed_status = "no-data"
    else:
        computed_status = classify_value(current_value, warning, danger, hfl)

    latitude, longitude = station_coordinates(name)
    return {
        "id": str(station_id),
        "name": name,
        "district": station_district(name),
        "river": station_river(name),
        "latitude": latitude,
        "longitude": longitude,
        "current_value": current_value,
        "current_unit": current_unit,
        "reduced_level_m": latest_rl,
        "gauge_zero_m": gauge_zero_m,
        "warning": warning,
        "danger": danger,
        "hfl": hfl,
        "threshold_unit": threshold_unit,
        "status": computed_status,
        "history": history[-168:],
        "observed_at": history[-1]["observed_at"] if history else None,
        "source_url": source_url,
    }


def calculate_trend(history: list[dict[str, Any]], hours: int) -> float | None:
    if len(history) < 2:
        return None
    latest = history[-1]
    latest_time = datetime.fromisoformat(latest["observed_at"])
    target = latest_time - timedelta(hours=hours)
    candidates = [item for item in history if datetime.fromisoformat(item["observed_at"]) <= target]
    if not candidates:
        return None
    baseline = candidates[-1]
    if baseline.get("unit") != latest.get("unit"):
        return None
    return round(float(latest["value"]) - float(baseline["value"]), 3)


@dataclass
class CacheItem:
    expires_at: float
    value: Any


class TTLCache:
    def __init__(self) -> None:
        self._items: dict[str, CacheItem] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Any | None:
        with self._lock:
            item = self._items.get(key)
            if not item:
                return None
            if item.expires_at < time.time():
                self._items.pop(key, None)
                return None
            return item.value

    def set(self, key: str, value: Any, ttl: int) -> None:
        with self._lock:
            self._items[key] = CacheItem(time.time() + ttl, value)


class FloodWatchClient:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.mode = os.getenv("DATA_MODE", "live").lower()
        self.cache_ttl = int(os.getenv("CACHE_TTL_SECONDS", "180"))
        self.detail_ttl = int(os.getenv("DETAIL_CACHE_TTL_SECONDS", "300"))
        self.timeout = int(os.getenv("UPSTREAM_TIMEOUT_SECONDS", "20"))
        contact = os.getenv("APP_CONTACT", "not-configured")
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": f"FloodWatch-JK-MVP/0.1 (+contact:{contact})",
                "Accept": "text/html,application/xhtml+xml",
            }
        )
        self.cache = TTLCache()
        self.last_error: str | None = None
        self.last_live_fetch: str | None = None

    def _read_fixture(self, name: str) -> str:
        return (self.root / "tests" / "fixtures" / name).read_text(encoding="utf-8")

    def _fetch_html(self, url: str, fixture: str | None = None) -> str:
        if self.mode == "fixture" and fixture:
            return self._read_fixture(fixture)
        response = self.session.get(url, timeout=self.timeout)
        response.raise_for_status()
        self.last_live_fetch = datetime.now(IST).isoformat()
        self.last_error = None
        return response.text

    def _fallback_dashboard(self) -> dict[str, Any]:
        payload = json.loads((self.root / "data" / "fallback_snapshot.json").read_text(encoding="utf-8"))
        payload["live"] = False
        payload["fallback"] = True
        payload["source_error"] = self.last_error
        payload["retrieved_at"] = datetime.now(IST).isoformat()
        return payload

    def dashboard(self, force: bool = False) -> dict[str, Any]:
        cache_key = "dashboard"
        if not force:
            cached = self.cache.get(cache_key)
            if cached is not None:
                return cached
        try:
            river_html = self._fetch_html(RIVER_WATCH_URL, fixture="dashboard.html")
            parsed = parse_dashboard_html(river_html)
            if not parsed["stations"]:
                raise ValueError("No station readings were found in the River Watch page")

            optional_source_errors: list[str] = []
            try:
                rainfall_html = self._fetch_html(RAINFALL_WATCH_URL, fixture="dashboard.html")
                rainfall_parsed = parse_dashboard_html(rainfall_html)
                if rainfall_parsed["rainfall"]:
                    parsed["rainfall"] = rainfall_parsed["rainfall"]
            except Exception as exc:  # noqa: BLE001 - station data remains useful without rainfall
                optional_source_errors.append(f"Rainfall feed: {type(exc).__name__}: {exc}")

            try:
                alerts_html = self._fetch_html(ALERTS_URL, fixture="dashboard.html")
                alerts_parsed = parse_dashboard_html(alerts_html)
                if alerts_parsed["bulletins"]:
                    parsed["bulletins"] = alerts_parsed["bulletins"]
            except Exception as exc:  # noqa: BLE001 - station data remains useful without bulletin links
                optional_source_errors.append(f"Alerts feed: {type(exc).__name__}: {exc}")

            parsed.update(
                {
                    "live": self.mode != "fixture",
                    "fallback": False,
                    "source_name": "J&K Irrigation & Flood Control Department — Flood Early Warning System",
                    "source_url": RIVER_WATCH_URL,
                    "source_urls": {
                        "river_watch": RIVER_WATCH_URL,
                        "rainfall_watch": RAINFALL_WATCH_URL,
                        "alerts": ALERTS_URL,
                    },
                    "source_warnings": optional_source_errors,
                    "retrieved_at": datetime.now(IST).isoformat(),
                    "coverage_note": "Live public gauge network currently covers the Kashmir division. Station coordinates in this MVP are approximate map markers.",
                }
            )
            self.cache.set(cache_key, parsed, self.cache_ttl)
            return parsed
        except Exception as exc:  # noqa: BLE001 - upstream failures must degrade gracefully
            self.last_error = f"{type(exc).__name__}: {exc}"
            fallback = self._fallback_dashboard()
            self.cache.set(cache_key, fallback, min(self.cache_ttl, 60))
            return fallback

    def station_detail(self, station_id: str, force: bool = False) -> dict[str, Any]:
        safe_id = re.sub(r"[^0-9A-Za-z_-]", "", station_id)
        cache_key = f"detail:{safe_id}"
        if not force:
            cached = self.cache.get(cache_key)
            if cached is not None:
                return cached

        dashboard = self.dashboard(force=False)
        station = next((item for item in dashboard.get("stations", []) if str(item.get("id")) == safe_id), None)
        source_url = station.get("detail_url") if station else urljoin(BASE_URL, f"DetailsPage.aspx?id={safe_id}")
        fixture_name = f"detail-{safe_id}.html"
        try:
            fixture_path = self.root / "tests" / "fixtures" / fixture_name
            fixture = fixture_name if fixture_path.exists() else "detail-1.html"
            html = self._fetch_html(source_url, fixture=fixture)
            parsed = parse_detail_html(html, safe_id, source_url)
            if station:
                # The current-card status is the official label and takes precedence over local threshold classification.
                # Dashboard metadata also prevents a fixture fallback from leaking the wrong station identity.
                parsed["name"] = station.get("name") or parsed["name"]
                parsed["official_status"] = station.get("official_status")
                parsed["status"] = station.get("status") or parsed["status"]
                parsed["reduced_level_m"] = station.get("reduced_level_m") or parsed.get("reduced_level_m")
                parsed["district"] = station.get("district") or parsed["district"]
                parsed["river"] = station.get("river") or parsed["river"]
                parsed["latitude"] = station.get("latitude") or parsed["latitude"]
                parsed["longitude"] = station.get("longitude") or parsed["longitude"]
            parsed["trend_1h"] = calculate_trend(parsed["history"], 1)
            parsed["trend_3h"] = calculate_trend(parsed["history"], 3)
            parsed["live"] = self.mode != "fixture"
            parsed["fallback"] = False
            parsed["retrieved_at"] = datetime.now(IST).isoformat()
            self.cache.set(cache_key, parsed, self.detail_ttl)
            return parsed
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{type(exc).__name__}: {exc}"
            fallback_details = dashboard.get("fallback_details", {})
            fallback = fallback_details.get(safe_id)
            if fallback:
                result = dict(fallback)
                result.update({"live": False, "fallback": True, "source_error": self.last_error})
                return result
            if station:
                return {
                    **station,
                    "current_value": station.get("gauge_value") or station.get("reduced_level_m"),
                    "current_unit": station.get("gauge_unit") or "m RL",
                    "warning": None,
                    "danger": None,
                    "hfl": None,
                    "threshold_unit": station.get("gauge_unit"),
                    "history": [],
                    "trend_1h": None,
                    "trend_3h": None,
                    "live": False,
                    "fallback": True,
                    "source_error": self.last_error,
                    "source_url": source_url,
                }
            raise

    def health(self) -> dict[str, Any]:
        return {
            "status": "degraded" if self.last_error else "ok",
            "mode": self.mode,
            "last_live_fetch": self.last_live_fetch,
            "last_error": self.last_error,
            "source": RIVER_WATCH_URL,
            "rainfall_source": RAINFALL_WATCH_URL,
            "alerts_source": ALERTS_URL,
        }
