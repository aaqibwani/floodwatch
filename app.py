from __future__ import annotations

import json
import logging
import math
import os
import re
import statistics
import threading
import time
import uuid
from collections import OrderedDict, defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from flask import Flask, Response, g, jsonify, render_template, request
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from werkzeug.middleware.proxy_fix import ProxyFix

ROOT = Path(__file__).resolve().parent
DATA_FILE = ROOT / "data" / "fallback_snapshot.json"
IST = timezone(timedelta(hours=5, minutes=30))
RIVER_URL = os.getenv("RIVER_SOURCE_URL") or "https://kashmirfloodwatch.jk.gov.in/Site/RiverWatch.aspx"
DETAIL_URL = os.getenv("RIVER_DETAIL_URL") or "https://kashmirfloodwatch.jk.gov.in/Site/DetailsPage.aspx?id={}"
WEATHER_URL = os.getenv("WEATHER_SOURCE_URL", "https://api.open-meteo.com/v1/forecast")
GOOGLE_FLOOD_URL = "https://floodforecasting.googleapis.com/v1/gauges:queryGaugeForecasts"
APP_VERSION = os.getenv("APP_VERSION", "2.1.0")

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)
app.config.update(
    JSON_SORT_KEYS=False,
    MAX_CONTENT_LENGTH=64 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "true").lower() == "true",
)
TRUSTED_HOSTS = {item.strip().lower() for item in os.getenv("TRUSTED_HOSTS", "").split(",") if item.strip()}
FORCE_HTTPS = os.getenv("FORCE_HTTPS", "false").lower() == "true"
PRODUCTION_MODE = os.getenv("PRODUCTION_MODE", "true").lower() == "true"

with DATA_FILE.open("r", encoding="utf-8") as handle:
    FALLBACK: dict[str, Any] = json.load(handle)

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(message)s")
logger = logging.getLogger("floodwatch")


def _session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=2,
        connect=2,
        read=2,
        backoff_factor=0.4,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,
    )
    session.mount("https://", HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=20))
    session.headers.update(
        {
            "User-Agent": f"FloodWatch/2.0 ({os.getenv('APP_CONTACT', 'operator-not-configured')})",
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        }
    )
    return session


HTTP = _session()


class StaleCache:
    def __init__(self, max_entries: int = 256) -> None:
        self._values: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._max_entries = max(16, max_entries)
        self._lock = threading.Lock()

    def get(self, key: str) -> tuple[bool, Any | None]:
        now = time.time()
        with self._lock:
            item = self._values.get(key)
            if not item:
                return False, None
            self._values.move_to_end(key)
            return item[0] > now, item[1]

    def set(self, key: str, ttl: int, value: Any) -> Any:
        with self._lock:
            if key in self._values:
                self._values.move_to_end(key)
            self._values[key] = (time.time() + ttl, value)
            while len(self._values) > self._max_entries:
                self._values.popitem(last=False)
        return value

    def delete(self, key: str) -> None:
        with self._lock:
            self._values.pop(key, None)

    def load(self, key: str, ttl: int, loader: Callable[[], Any], allow_stale: bool = True) -> Any:
        fresh, value = self.get(key)
        if fresh:
            return value
        try:
            return self.set(key, ttl, loader())
        except Exception:
            if allow_stale and value is not None:
                stale = json.loads(json.dumps(value))
                if isinstance(stale, dict):
                    stale["stale"] = True
                    stale["live"] = False
                    stale["fallback"] = True
                return stale
            raise


CACHE = StaleCache()
DASHBOARD_LOCK = threading.Lock()
DASHBOARD_LAST_ATTEMPT = float("-inf")
RIVER_MAX_OBSERVATION_AGE_SECONDS = int(os.getenv("RIVER_MAX_OBSERVATION_AGE_SECONDS", "10800"))
REQUEST_COUNTS: dict[str, deque[float]] = defaultdict(deque)
METRICS = defaultdict(int)
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "180"))


def _now() -> datetime:
    return datetime.now(IST)


def _observation_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        observed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return observed if observed.tzinfo is not None else None


def _current_observation(value: str | None, now: datetime | None = None) -> bool:
    observed = _observation_time(value)
    if observed is None:
        return False
    age = ((now or _now()) - observed).total_seconds()
    return -300 <= age <= RIVER_MAX_OBSERVATION_AGE_SECONDS


def _normalise(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _parse_observation(text: str) -> str | None:
    date = re.search(r"\b\d{1,2}\s+[A-Za-z]{3}\s+\d{4}\b", text)
    if not date:
        return None
    clock_pattern = r"\b\d{1,2}:[0-5]\d(?:\s*[AP]M\b)?"
    clock = re.search(clock_pattern, text[date.end():], re.I) or re.search(clock_pattern, text[:date.start()], re.I)
    if not clock:
        return None
    value = clock.group().upper()
    value = re.sub(r"(?<=\d)([AP]M)$", r" \1", value)
    pattern = "%d %b %Y %I:%M %p" if value.endswith(("AM", "PM")) else "%d %b %Y %H:%M"
    try:
        return datetime.strptime(f"{date.group()} {value}", pattern).replace(tzinfo=IST).isoformat()
    except ValueError:
        return None


def _safe_float(value: Any) -> float | None:
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _status_from_text(value: str | None) -> str:
    """Map an official station label to the public risk state.

    The explicit below-warning check must run before the generic warning check.
    Otherwise the phrase ``Below Warning Level`` is incorrectly classified as
    warning, which was the cause of all live markers appearing yellow.
    """
    text = _normalise(value or "").lower()
    if not text:
        return "no-data"
    if re.search(r"\bbelow\s+warning\s+level\b", text):
        return "normal"
    if "highest flood" in text or "extreme" in text or re.search(r"\bhfl\b", text):
        return "extreme"
    if re.search(r"\bdanger\s+level\b", text):
        return "danger"
    if re.search(r"\bwarning\s+level\b", text) or "flood declaration" in text:
        return "warning"
    return "no-data"


def _extract_official_status(text: str) -> str | None:
    patterns = (
        r"Below\s+Warning\s+Level",
        r"Highest\s+Flood\s+Level",
        r"Danger\s+Level",
        r"Warning\s+Level(?:\s*\(Flood Declaration\))?",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            return _normalise(match.group(0))
    return None


def _status_from_thresholds(current: float | None, warning: float | None, danger: float | None, hfl: float | None) -> str:
    if current is None:
        return "no-data"
    if hfl is not None and current >= hfl:
        return "extreme"
    if danger is not None and current >= danger:
        return "danger"
    if warning is not None and current >= warning:
        return "warning"
    return "normal"


def _thresholds_valid(warning: float | None, danger: float | None, hfl: float | None) -> bool:
    return all(value is not None for value in (warning, danger, hfl)) and bool(warning < danger < hfl)


def _fallback_dashboard(error: str | None = None) -> dict[str, Any]:
    data = json.loads(json.dumps(FALLBACK))
    data.pop("details", None)
    data.pop("fallback_details", None)
    data.update(
        {
            "live": False,
            "fallback": True,
            "stale": True,
            "retrieved_at": _now().isoformat(),
            "error": error,
            "source_name": data.get("source_name", "J&K Flood Early Warning System"),
            "source_url": data.get("source_url", RIVER_URL),
        }
    )
    return data


def _station_id(href: str) -> str | None:
    try:
        link = urlparse(href)
        if link.path.rsplit("/", 1)[-1].lower() != "detailspage.aspx":
            return None
        ids = [value for key, values in parse_qs(link.query).items() if key.lower() == "id" for value in values]
    except ValueError:
        return None
    return ids[0] if len(ids) == 1 and re.fullmatch(r"[0-9]{1,12}", ids[0]) else None


def _river_levels(text: str) -> tuple[float | None, float | None]:
    # One unambiguous measurement per unit. Do not choose between a level and a threshold.
    metres = re.findall(r"(?<![\d.])(\d{4}(?:\.\d+)?)\s*m\b", text, re.I)
    feet = re.findall(r"(?<![\d.])(-?\d+(?:\.\d+)?)\s*(?:feet|ft)\b", text, re.I)
    return (
        _safe_float(metres[0]) if len(metres) == 1 else None,
        _safe_float(feet[0]) if len(feet) == 1 else None,
    )


def _station_row(anchor: Any, station_id: str) -> tuple[str, str | None]:
    row = anchor.find_parent("tr")
    if row is None:
        return "", None
    row_ids = {_station_id(link["href"]) for link in row.find_all("a", href=True)}
    if row_ids - {None} != {station_id}:
        return "", None
    cells = [_normalise(cell.get_text(" ", strip=True)) for cell in row.find_all("td", recursive=False)]
    status = next(
        (label for cell in cells if (label := _extract_official_status(cell)) and label.casefold() == cell.casefold()),
        None,
    )
    # Exclude labelled limit values from the observation.
    text = " ".join(
        cell for cell in cells
        if not re.search(r"(?:warning|danger|highest\s+flood|hfl)\s*(?:level)?\s*[:=]\s*-?\d", cell, re.I)
    )
    if len(re.findall(r"\b\d{1,2}\s+[A-Za-z]{3}\s+\d{4}\b", text)) != 1:
        return "", None
    if len(re.findall(r"\b\d{1,2}:[0-5]\d(?:\s*[AP]M\b)?", text, re.I)) != 1:
        return "", None
    return text, status


def _has_river_observation(station: dict[str, Any]) -> bool:
    return _observation_time(station.get("observed_at")) is not None and (
        station.get("gauge_value") is not None or station.get("reduced_level_m") is not None
    )


def _parse_river_stations(soup: BeautifulSoup, source_url: str) -> list[dict[str, Any]]:
    by_id = {str(item["id"]): item for item in FALLBACK["stations"]}
    stations: dict[str, dict[str, Any]] = {}
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"]
        station_id = _station_id(href)
        if station_id is None:
            continue
        anchor_text = _normalise(anchor.get_text(" ", strip=True))
        text, official_status = anchor_text, _extract_official_status(anchor_text)
        observed_at = _parse_observation(text)
        metres, feet = _river_levels(text)
        if station_id in by_id and (observed_at is None or metres is None and feet is None):
            row_text, row_status = _station_row(anchor, station_id)
            row_time = _parse_observation(row_text)
            row_metres, row_feet = _river_levels(row_text)
            if row_time and (row_metres is not None or row_feet is not None):
                observed_at, metres, feet = row_time, row_metres, row_feet
                official_status = official_status or row_status
        base = by_id.get(station_id, {})
        name = re.split(r"\b\d{1,2}\s+[A-Za-z]{3}\s+\d{4}\b|(?<![\d.])\d{4}(?:\.\d+)?\s*m\b", anchor_text, maxsplit=1)[0].strip()
        if not observed_at:
            metres = feet = None
        stale = not _current_observation(observed_at)
        current_status = _status_from_text(official_status) if not stale and (metres is not None or feet is not None) else "no-data"
        row = {
            **base,
            "id": station_id,
            "name": base.get("name") or name or f"Station {station_id}",
            "reduced_level_m": metres,
            "gauge_value": feet,
            "gauge_unit": "ft" if feet is not None else None,
            "observed_at": observed_at,
            "official_status": official_status,
            "status": current_status,
            "stale": stale,
            "detail_url": urljoin(source_url, href),
        }
        previous = stations.get(station_id)
        if previous is None or (
            _has_river_observation(row)
            and (not _has_river_observation(previous) or row["observed_at"] > previous["observed_at"])
        ):
            stations[station_id] = row
    return list(stations.values())


def parse_live_dashboard(html: str) -> list[dict[str, Any]]:
    return _parse_river_stations(BeautifulSoup(html, "html.parser"), RIVER_URL)


class RiverWatchUnavailable(ValueError):
    """River Watch did not produce a usable observation."""


def _river_body_kind(response: requests.Response, soup: BeautifulSoup) -> str | None:
    if not response.content.strip():
        return "empty_body"
    title = _normalise(soup.title.get_text(" ", strip=True)).lower() if soup.title else ""
    lead = _normalise(soup.get_text(" ", strip=True)[:1600]).lower()
    if any(word in title for word in ("website closed", "site closed", "site unavailable", "maintenance")) or "website has been permanently closed" in lead:
        return "publisher_unavailable"
    if any(word in title for word in ("access denied", "request blocked", "just a moment", "browser verification", "verify you are human", "attention required")) or "verifying you are human" in lead:
        return "access_interstitial"
    if response.headers.get("Content-Type", "").split(";", 1)[0].lower() == "application/json":
        return "unexpected_json"
    return None


def _probe_river_watch(url: str, timeout: float, endpoint: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    probe: dict[str, Any] = {"endpoint": endpoint, "checked_at": _now().isoformat()}
    stations: list[dict[str, Any]] = []
    try:
        response = HTTP.get(url, headers={"Cache-Control": "no-cache"}, timeout=timeout)
        probe.update(
            http_status=response.status_code,
            final_host=urlparse(response.url or url).hostname,
            redirects=len(response.history),
            content_type=response.headers.get("Content-Type", "").split(";", 1)[0][:80],
            body_bytes=len(response.content),
        )
        cache_age = response.headers.get("Age", "")
        if re.fullmatch(r"[0-9]{1,9}", cache_age):
            probe["cache_age_seconds"] = int(cache_age)
        if response.status_code == 403:
            probe["outcome"] = "http_access_denied"
        elif response.status_code == 429:
            probe["outcome"] = "http_rate_limit"
        elif not 200 <= response.status_code < 300:
            probe["outcome"] = "http_error"
        else:
            soup = BeautifulSoup(response.text, "html.parser")
            page_kind = _river_body_kind(response, soup)
            if page_kind:
                probe["outcome"] = page_kind
            else:
                link_count = sum(_station_id(a["href"]) is not None for a in soup.find_all("a", href=True))
                stations = _parse_river_stations(soup, url)
                observations = [station for station in stations if _has_river_observation(station)]
                fresh_count = sum(not station["stale"] for station in observations)
                probe.update(
                    station_links=link_count,
                    parsed_stations=len(stations),
                    usable_observations=len(observations),
                    fresh_observations=fresh_count,
                    latest_observation=max((station["observed_at"] for station in observations), default=None),
                )
                if fresh_count:
                    probe["outcome"] = "current_observations"
                elif observations:
                    probe["outcome"] = "historical_observations"
                elif link_count:
                    probe["outcome"] = "station_observations_unreadable"
                else:
                    probe["outcome"] = "station_links_missing"
                stations = observations
    except requests.RequestException as exc:
        probe.update(outcome="request_failed", failure_type=type(exc).__name__)
    except ValueError as exc:
        probe.update(outcome="invalid_response", failure_type=type(exc).__name__)
    logger.info(json.dumps({"event": "river_watch_probe", **probe}))
    return stations, probe


def _river_watch_dashboard(stations: list[dict[str, Any]], source_url: str, probes: list[dict[str, Any]]) -> dict[str, Any]:
    by_id = {station["id"]: station for station in stations}
    # Partial coverage must not look like every station is currently reporting.
    for saved in FALLBACK["stations"]:
        station_id = str(saved["id"])
        if station_id not in by_id:
            by_id[station_id] = {
                **{key: saved.get(key) for key in ("name", "river", "district", "latitude", "longitude", "detail_url")},
                "id": station_id,
                "observed_at": None,
                "gauge_value": None,
                "gauge_unit": None,
                "reduced_level_m": None,
                "official_status": None,
                "status": "no-data",
                "stale": True,
            }
    coverage = list(by_id.values())
    status_counts: dict[str, int] = defaultdict(int)
    for row in coverage:
        status_counts[row["status"]] += 1
    unknown = [str(row["name"]) for row in stations if _status_from_text(row.get("official_status")) == "no-data"]
    stale = sum(row["stale"] for row in stations)
    fresh = len(stations) - stale
    return {
        "stations": coverage,
        "live": fresh > 0,
        "fallback": False,
        "stale": fresh == 0,
        "retrieved_at": _now().isoformat(),
        "source_updated_at": max(row["observed_at"] for row in stations),
        "source_name": FALLBACK.get("source_name", "J&K Flood Early Warning System"),
        "source_url": source_url,
        "coverage_note": FALLBACK.get("coverage_note"),
        "data_quality": {
            "station_count": len(coverage),
            "fresh_station_count": fresh,
            "max_observation_age_seconds": RIVER_MAX_OBSERVATION_AGE_SECONDS,
            "stale_station_count": stale,
            "missing_observation_count": len(coverage) - len(stations),
            "status_counts": dict(status_counts),
            "unknown_status_stations": unknown,
            "parser_ok": not unknown,
            "river_watch_probes": probes,
        },
    }


def load_dashboard() -> dict[str, Any]:
    if os.getenv("DATA_MODE", "live").lower() == "fixture":
        return _fallback_dashboard("Fixture mode")
    timeout = float(os.getenv("UPSTREAM_TIMEOUT_SECONDS", "18"))
    started = time.monotonic()
    primary, report = _probe_river_watch(RIVER_URL, timeout, "river_watch")
    probes = [report]
    selected, source_url = primary, RIVER_URL
    parts = urlparse(RIVER_URL)
    if (
        parts.scheme == "https"
        and parts.hostname in {"kashmirfloodwatch.com", "www.kashmirfloodwatch.com"}
        and parts.path.lower() == "/riverwatch.aspx"
        and report["outcome"] in {"station_links_missing", "station_observations_unreadable", "historical_observations", "empty_body"}
        and time.monotonic() - started < 8
    ):
        extra_url = urljoin(RIVER_URL, "/StationAboveDangerLevel.aspx")
        alternate, extra_report = _probe_river_watch(extra_url, min(timeout, 5), "station_alerts")
        probes.append(extra_report)
        if extra_report["outcome"] == "current_observations":
            selected, source_url = alternate, extra_url
    CACHE.set("river_watch_probes", 0, probes)
    if not selected:
        raise RiverWatchUnavailable(report["outcome"])
    return _river_watch_dashboard(selected, source_url, probes)


def get_dashboard(force: bool = False) -> dict[str, Any]:
    global DASHBOARD_LAST_ATTEMPT
    ttl = int(os.getenv("CACHE_TTL_SECONDS", "180"))
    with DASHBOARD_LOCK:
        fresh, previous = CACHE.get("dashboard")
        now = time.monotonic()
        if fresh and (not force or now - DASHBOARD_LAST_ATTEMPT < min(ttl, 30)):
            return previous
        DASHBOARD_LAST_ATTEMPT = now
        try:
            dashboard = load_dashboard()
            previous_time = _observation_time(previous.get("source_updated_at")) if previous else None
            received_time = _observation_time(dashboard.get("source_updated_at"))
            if not dashboard.get("live") and previous_time and received_time and received_time < previous_time:
                raise RiverWatchUnavailable("upstream_observations_older_than_cache")
        except (requests.RequestException, ValueError) as exc:
            reason = str(exc) if isinstance(exc, RiverWatchUnavailable) else type(exc).__name__
            error = f"River source unavailable ({reason})"
            logger.warning(json.dumps({"event": "river_source_unavailable", "error_type": type(exc).__name__}))
            dashboard = previous or _fallback_dashboard(error)
            quality = dict(dashboard.get("data_quality", {}))
            quality["stale_station_count"] = quality.get("stale_station_count", 0) + quality.get("fresh_station_count", 0)
            quality["fresh_station_count"] = 0
            quality["station_count"] = len(dashboard.get("stations", []))
            dashboard = {**dashboard, "live": False, "stale": True, "fallback": True, "error": error, "data_quality": quality}
            ttl = min(ttl, 60)
        if dashboard.get("stale"):
            ttl = min(ttl, 60)
        return CACHE.set("dashboard", ttl, dashboard)


def _extract_threshold(text: str, label: str) -> tuple[float | None, str | None]:
    pattern = rf"{label}\s*(?:Level)?\s*[:=]?\s*([0-9]+(?:\.[0-9]+)?)\s*(ft|feet|m)\b"
    match = re.search(pattern, text, re.I)
    if not match:
        return None, None
    unit = "ft" if match.group(2).lower() in {"ft", "feet"} else "m"
    return float(match.group(1)), unit


def _trend(history: list[dict[str, Any]], hours: int) -> float | None:
    if len(history) < 2:
        return None
    latest = history[-1]
    latest_time = datetime.fromisoformat(latest["observed_at"])
    target = latest_time - timedelta(hours=hours)
    candidate = min(history[:-1], key=lambda item: abs((datetime.fromisoformat(item["observed_at"]) - target).total_seconds()))
    return round(float(latest["value"]) - float(candidate["value"]), 4)


def parse_detail_html(html: str, station: dict[str, Any]) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    text = _normalise(soup.get_text(" ", strip=True))
    hfl, hfl_unit = _extract_threshold(text, r"(?:HFL|Highest Flood)")
    danger, danger_unit = _extract_threshold(text, "Danger")
    warning, warning_unit = _extract_threshold(text, "Warning")
    threshold_unit = warning_unit or danger_unit or hfl_unit
    zero_match = re.search(r"RL\s+of\s+zero\s+of\s+gauge\s*[:=]?\s*([0-9]+(?:\.[0-9]+)?)\s*m", text, re.I)
    gauge_zero_m = float(zero_match.group(1)) if zero_match else _safe_float(station.get("gauge_zero_m"))

    history: list[dict[str, Any]] = []
    for row in soup.find_all("tr"):
        row_text = _normalise(" ".join(row.stripped_strings))
        observed = _parse_observation(row_text)
        if observed is None:
            continue
        metres = re.findall(r"(\d{4}(?:\.\d+)?)\s*m\b", row_text, re.I)
        feet = re.findall(r"(-?\d+(?:\.\d+)?)\s*(?:ft|feet)\b", row_text, re.I)
        if threshold_unit == "ft" and feet:
            value, unit = float(feet[-1]), "ft"
        elif threshold_unit == "m" and metres:
            value, unit = float(metres[-1]), "m"
        elif feet:
            value, unit = float(feet[-1]), "ft"
        elif metres:
            value, unit = float(metres[-1]), "m"
        else:
            continue
        history.append({"observed_at": observed, "value": value, "unit": unit})

    history.sort(key=lambda item: item["observed_at"])
    if history:
        current_value = float(history[-1]["value"])
        current_unit = history[-1]["unit"]
        observed_at = history[-1]["observed_at"]
    else:
        current_unit = threshold_unit or station.get("gauge_unit") or "m"
        current_value = _safe_float(station.get("gauge_value" if current_unit == "ft" else "reduced_level_m"))
        observed_at = station.get("observed_at")

    history = [point for point in history if point["unit"] == current_unit]
    verified = _thresholds_valid(warning, danger, hfl) and warning_unit == danger_unit == hfl_unit == current_unit
    current = current_value is not None and _current_observation(observed_at)
    status = _status_from_thresholds(current_value, warning, danger, hfl) if verified else station.get("status", "no-data")
    if not current:
        status = "no-data"
    return {
        **station,
        "current_value": current_value,
        "current_unit": current_unit,
        "gauge_zero_m": gauge_zero_m,
        "warning": warning,
        "danger": danger,
        "hfl": hfl,
        "threshold_unit": threshold_unit or current_unit,
        "thresholds_verified": verified,
        "status": status,
        "trend_1h": _trend(history, 1),
        "trend_3h": _trend(history, 3),
        "observed_at": observed_at,
        "history": history[-48:],
        "source_url": DETAIL_URL.format(station["id"]),
        "live": current,
        "fallback": not history,
        "stale": not current,
        "retrieved_at": _now().isoformat(),
    }


def generic_detail(station: dict[str, Any], error: str | None = None) -> dict[str, Any]:
    saved_details = FALLBACK.get("details") or FALLBACK.get("fallback_details", {})
    detail = json.loads(json.dumps(saved_details.get(str(station["id"]), {})))
    if detail:
        history = detail.get("history", [])
        detail["trend_1h"] = _trend(history, 1)
        detail["trend_3h"] = _trend(history, 3)
        detail["thresholds_verified"] = _thresholds_valid(
            _safe_float(detail.get("warning")),
            _safe_float(detail.get("danger")),
            _safe_float(detail.get("hfl")),
        ) and detail.get("threshold_unit") == detail.get("current_unit")
        if detail.get("thresholds_verified"):
            detail["status"] = _status_from_thresholds(
                _safe_float(detail.get("current_value")),
                _safe_float(detail.get("warning")),
                _safe_float(detail.get("danger")),
                _safe_float(detail.get("hfl")),
            )
        detail.update({"live": False, "fallback": True, "stale": True, "error": error})
        return detail
    gauge = _safe_float(station.get("gauge_value"))
    current = gauge if gauge is not None else _safe_float(station.get("reduced_level_m"))
    unit = (station.get("gauge_unit") or "ft") if gauge is not None else "m"
    return {
        **station,
        "current_value": current,
        "current_unit": unit,
        "gauge_zero_m": None,
        "warning": None,
        "danger": None,
        "hfl": None,
        "threshold_unit": unit,
        "thresholds_verified": False,
        "trend_1h": None,
        "trend_3h": None,
        "history": [],
        "source_url": station.get("detail_url"),
        "live": False,
        "fallback": True,
        "stale": True,
        "error": error,
    }


def get_station_summary(station_id: str) -> dict[str, Any] | None:
    dashboard = get_dashboard()
    station = next((item for item in dashboard.get("stations", []) if str(item.get("id")) == station_id), None)
    if station is None:
        return None
    return {
        **station,
        "fallback": bool(dashboard.get("fallback")),
        "live": bool(dashboard.get("live")) and not dashboard.get("fallback"),
    }


def _newest_station_reading(
    detail: dict[str, Any], station: dict[str, Any]
) -> dict[str, Any]:
    summary_time = _observation_time(station.get("observed_at"))
    detail_time = _observation_time(detail.get("observed_at"))
    summary_current = bool(
        station.get("live") and not station.get("fallback") and not station.get("stale")
        and _current_observation(station.get("observed_at"))
    )
    detail_current = bool(
        detail.get("live") and not detail.get("fallback") and not detail.get("stale")
        and _current_observation(detail.get("observed_at"))
    )
    detail_live = detail_current and _safe_float(detail.get("current_value")) is not None
    newer = summary_time is not None and (detail_time is None or summary_time > detail_time)
    same_time_current = summary_time == detail_time and summary_current and not detail_live
    gauge = _safe_float(station.get("gauge_value"))
    metres = _safe_float(station.get("reduced_level_m"))
    gauge_unit = station.get("gauge_unit") or "ft"
    if detail.get("current_unit") == "m" and metres is not None:
        value, unit = metres, "m"
    elif gauge is not None:
        value, unit = gauge, gauge_unit
    else:
        value, unit = metres, "m"
    if value is not None and (newer or same_time_current) and (summary_current or not detail_live):
        compatible = (
            not detail.get("fallback")
            and detail.get("thresholds_verified") is True
            and detail.get("threshold_unit") == unit
        )
        return {
            **detail,
            "current_value": value,
            "current_unit": unit,
            "observed_at": station["observed_at"],
            "official_status": station.get("official_status"),
            "status": station.get("status", "no-data") if summary_current else "no-data",
            "live": summary_current,
            "fallback": bool(station.get("fallback")),
            "stale": not summary_current,
            "observation_source": "river-watch",
            "source_url": RIVER_URL,
            "thresholds_verified": compatible,
            "history": [point for point in detail.get("history", []) if point.get("unit") == unit],
            "trend_1h": None,
            "trend_3h": None,
        }
    if detail_live:
        return detail
    return {**detail, "live": False, "stale": True, "status": "no-data"}


def load_station_detail(station_id: str, station: dict[str, Any] | None = None) -> dict[str, Any]:
    station = station if station is not None else get_station_summary(station_id)
    if not station:
        raise KeyError("Station not found")
    if os.getenv("DATA_MODE", "live").lower() == "fixture":
        return generic_detail(station, "Fixture mode")
    try:
        response = HTTP.get(
            DETAIL_URL.format(station_id),
            headers={"Cache-Control": "no-cache"},
            timeout=float(os.getenv("UPSTREAM_TIMEOUT_SECONDS", "18")),
        )
        response.raise_for_status()
        detail = parse_detail_html(response.text, station)
        if detail["current_value"] is not None and detail["history"]:
            return detail
    except (requests.RequestException, ValueError) as exc:
        logger.warning(json.dumps({"event": "station_source_unavailable", "station_id": station_id, "error_type": type(exc).__name__}))
    return generic_detail(station, "Station detail source unavailable")


def get_station_detail(station_id: str) -> dict[str, Any]:
    station = get_station_summary(station_id)
    if not station:
        raise KeyError("Station not found")
    detail = CACHE.load(
        f"detail:{station_id}",
        int(os.getenv("DETAIL_CACHE_TTL_SECONDS", "300")),
        lambda: load_station_detail(station_id, station),
        allow_stale=True,
    )
    return _newest_station_reading(detail, station)


def load_weather(lat: float, lon: float) -> dict[str, Any]:
    params = {
        "latitude": lat,
        "longitude": lon,
        "timezone": "Asia/Kolkata",
        "forecast_days": 2,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,surface_pressure",
        "hourly": "temperature_2m,relative_humidity_2m,precipitation_probability,precipitation,weather_code,wind_speed_10m",
    }
    response = HTTP.get(WEATHER_URL, params=params, timeout=12)
    response.raise_for_status()
    raw = response.json()
    hourly = raw.get("hourly", {})
    times = hourly.get("time", [])
    current_raw = raw.get("current", {})
    current_time = current_raw.get("time")
    start = 0
    if current_time and times:
        current_dt = datetime.fromisoformat(current_time)
        start = min(range(len(times)), key=lambda index: abs((datetime.fromisoformat(times[index]) - current_dt).total_seconds()))
    keys = {
        "temperature_c": "temperature_2m",
        "humidity": "relative_humidity_2m",
        "precipitation_probability": "precipitation_probability",
        "precipitation_mm": "precipitation",
        "weather_code": "weather_code",
        "wind_kmh": "wind_speed_10m",
    }
    rows: list[dict[str, Any]] = []
    for index in range(start, min(start + 12, len(times))):
        row: dict[str, Any] = {"time": times[index]}
        for output, source in keys.items():
            values = hourly.get(source, [])
            row[output] = values[index] if index < len(values) else None
        rows.append(row)
    return {
        "live": True,
        "fallback": False,
        "stale": False,
        "location": {"latitude": raw.get("latitude", lat), "longitude": raw.get("longitude", lon)},
        "current": {
            "temperature_c": current_raw.get("temperature_2m"),
            "apparent_temperature_c": current_raw.get("apparent_temperature"),
            "humidity": current_raw.get("relative_humidity_2m"),
            "precipitation_mm": current_raw.get("precipitation"),
            "weather_code": current_raw.get("weather_code"),
            "wind_kmh": current_raw.get("wind_speed_10m"),
            "pressure_hpa": current_raw.get("surface_pressure"),
        },
        "hourly": rows,
        "source": "Open-Meteo",
        "source_url": "https://open-meteo.com/",
        "retrieved_at": _now().isoformat(),
    }


def fixture_weather(lat: float, lon: float) -> dict[str, Any]:
    now = _now().replace(minute=0, second=0, microsecond=0)
    rows = []
    for index, (temperature, rain, probability, code) in enumerate(
        zip([21, 21, 20, 20, 19, 19, 18, 18, 18, 17, 17, 17], [1.2, 1.8, 1.5, 1.2, .8, .6, .4, .3, .2, .1, 0, 0], [71, 89, 86, 71, 58, 43, 31, 25, 18, 12, 8, 5], [61, 61, 95, 61, 61, 3, 3, 61, 61, 3, 2, 2])
    ):
        rows.append({"time": (now + timedelta(hours=index)).isoformat(), "temperature_c": temperature, "precipitation_mm": rain, "precipitation_probability": probability, "weather_code": code, "humidity": 85 - index, "wind_kmh": 8 + index % 4})
    return {
        "live": False,
        "fallback": True,
        "stale": False,
        "location": {"latitude": lat, "longitude": lon},
        "current": {"temperature_c": 21, "apparent_temperature_c": 20, "humidity": 85, "precipitation_mm": .6, "weather_code": 61, "wind_kmh": 8, "pressure_hpa": 1012},
        "hourly": rows,
        "source": "Fixture weather",
        "retrieved_at": _now().isoformat(),
    }


def _linear_slope(history: list[dict[str, Any]]) -> float:
    if len(history) < 2:
        return 0.0
    recent = history[-12:]
    base = datetime.fromisoformat(recent[0]["observed_at"])
    xs = [(datetime.fromisoformat(item["observed_at"]) - base).total_seconds() / 3600 for item in recent]
    ys = [float(item["value"]) for item in recent]
    mean_x, mean_y = statistics.mean(xs), statistics.mean(ys)
    denominator = sum((x - mean_x) ** 2 for x in xs)
    if denominator == 0:
        return 0.0
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denominator


def trend_outlook(detail: dict[str, Any]) -> dict[str, Any]:
    history = [
        point for point in detail.get("history", [])
        if point.get("unit") == detail.get("current_unit") and _current_observation(point.get("observed_at"))
    ]
    current = _safe_float(detail.get("current_value"))
    if (
        current is None or detail.get("fallback") or detail.get("stale")
        or not _current_observation(detail.get("observed_at"))
        or len({point["observed_at"] for point in history}) < 2
        or history[-1]["observed_at"] != detail.get("observed_at")
    ):
        return {"available": False, "source_type": "none", "message": "A recent station observation and compatible history are required."}
    slope = _linear_slope(history)
    observed_range = max([abs(float(item["value"]) - current) for item in history] or [0.1])
    max_slope = max(0.02, observed_range / max(1, len(history) - 1) * 2.5)
    slope = max(-max_slope, min(max_slope, slope))
    base_time = datetime.fromisoformat(detail.get("observed_at")) if detail.get("observed_at") else _now()
    points = []
    for hours in range(0, 25, 3):
        damping = math.exp(-hours / 20)
        value = current + slope * hours * damping
        points.append({"time": (base_time + timedelta(hours=hours)).isoformat(), "value": round(value, 4)})
    return {
        "available": True,
        "official": False,
        "source_type": "trend",
        "thresholds_compatible": bool(detail.get("thresholds_verified")),
        "source": "Trend-based outlook",
        "issued_at": _now().isoformat(),
        "unit": detail.get("current_unit"),
        "points": points,
        "confidence": "low",
        "message": "Short-term outlook calculated from recent observed movement. It is not an official flood forecast.",
    }


def _google_map() -> dict[str, Any]:
    raw = os.getenv("GOOGLE_FLOOD_GAUGE_MAP", "{}")
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except json.JSONDecodeError:
        return {}


def google_forecast(station_id: str, detail: dict[str, Any]) -> dict[str, Any] | None:
    api_key = os.getenv("GOOGLE_FLOOD_API_KEY")
    mapping = _google_map().get(station_id)
    if not api_key or not mapping:
        return None
    config = {"gauge_id": mapping} if isinstance(mapping, str) else mapping
    gauge_id = config.get("gauge_id")
    if not gauge_id:
        return None
    response = HTTP.get(GOOGLE_FLOOD_URL, params=[("gaugeIds", gauge_id), ("key", api_key)], timeout=18)
    response.raise_for_status()
    raw = response.json()
    forecast_set = raw.get("forecasts", {}).get(gauge_id, {})
    forecasts = forecast_set.get("forecasts", [])
    if not forecasts:
        return None
    latest = max(forecasts, key=lambda item: item.get("issuedTime", ""))
    scale = _safe_float(config.get("scale", 1))
    offset = _safe_float(config.get("offset", 0))
    unit = config.get("unit")
    if scale is None or offset is None or not isinstance(unit, str) or not unit.strip():
        return None
    issued_at = latest.get("issuedTime")
    try:
        issued = datetime.fromisoformat(issued_at)
    except (TypeError, ValueError):
        return None
    if issued.tzinfo is None or not -300 <= (_now() - issued).total_seconds() <= 86400:
        return None
    points = []
    for row in latest.get("forecastRanges", []):
        value = _safe_float(row.get("value"))
        if value is None:
            continue
        points.append({"time": row.get("forecastStartTime"), "end_time": row.get("forecastEndTime"), "value": round(value * scale + offset, 4)})
    if not points:
        return None
    return {
        "available": True,
        "official": True,
        "source_type": "google",
        "source": "Google Flood Forecasting API",
        "issued_at": issued_at,
        "unit": unit,
        "thresholds_compatible": (
            config.get("thresholds_compatible") is True
            and config.get("datum") == "station"
            and unit == detail.get("threshold_unit")
            and bool(detail.get("thresholds_verified"))
        ),
        "points": points,
        "confidence": "provider model",
        "message": "Model forecast supplied by the configured Google Flood Forecasting gauge mapping.",
    }


def load_forecast(station_id: str) -> dict[str, Any]:
    detail = get_station_detail(station_id)
    if os.getenv("DATA_MODE", "live").lower() == "fixture":
        return trend_outlook(detail)
    try:
        provider = google_forecast(station_id, detail)
        if provider:
            return provider
    except Exception as exc:
        logger.warning(json.dumps({"event": "google_forecast_error", "station_id": station_id, "error_type": type(exc).__name__}))
    return trend_outlook(detail)


def load_releases() -> dict[str, Any]:
    url = os.getenv("RESERVOIR_FEED_URL")
    if not url:
        return {"configured": False, "live": False, "items": [], "message": "No verified reservoir-release source is configured."}
    response = HTTP.get(url, timeout=15)
    response.raise_for_status()
    payload = response.json()
    items = payload.get("items", []) if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise ValueError("Invalid reservoir-release feed")
    items = [item for item in items if isinstance(item, dict)]
    cleaned = []
    for item in items[:20]:
        link = item.get("source_url") or url
        if not isinstance(link, str) or urlparse(link).scheme not in {"http", "https"}:
            link = url
        cleaned.append({"name": str(item.get("name", "Unknown facility")), "release": item.get("release"), "unit": item.get("unit", "cusecs"), "observed_at": item.get("observed_at"), "source_url": link})
    return {"configured": True, "live": True, "items": cleaned, "retrieved_at": _now().isoformat(), "source_url": url}


@app.before_request
def before_request() -> Response | None:
    g.request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))[:64]
    g.started_at = time.perf_counter()
    host = (request.host or "").split(":", 1)[0].lower()
    if TRUSTED_HOSTS and host not in TRUSTED_HOSTS and host not in {"127.0.0.1", "localhost"}:
        return jsonify({"error": "Unrecognised host", "request_id": g.request_id}), 400
    if FORCE_HTTPS and request.headers.get("X-Forwarded-Proto", request.scheme) != "https" and host not in {"127.0.0.1", "localhost"}:
        target = request.url.replace("http://", "https://", 1)
        return Response(status=308, headers={"Location": target})
    if request.path.startswith("/api/"):
        key = request.remote_addr or "unknown"
        now = time.time()
        if len(REQUEST_COUNTS) > 1000:
            stale_keys = [ip for ip, entries in REQUEST_COUNTS.items() if not entries or entries[-1] < now - 60]
            for ip in stale_keys:
                REQUEST_COUNTS.pop(ip, None)
        bucket = REQUEST_COUNTS[key]
        while bucket and bucket[0] < now - 60:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT_PER_MINUTE:
            return jsonify({"error": "Rate limit exceeded", "request_id": g.request_id}), 429
        bucket.append(now)
    return None


@app.after_request
def after_request(response: Response) -> Response:
    duration_ms = round((time.perf_counter() - getattr(g, "started_at", time.perf_counter())) * 1000, 2)
    response.headers["X-Request-ID"] = getattr(g, "request_id", "")
    response.headers["X-App-Version"] = APP_VERSION
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
    response.headers["Permissions-Policy"] = "geolocation=(self), camera=(), microphone=(), payment=()"
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
    if request.is_secure or request.headers.get("X-Forwarded-Proto") == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=3600, must-revalidate"
    else:
        response.headers["Cache-Control"] = "no-cache"
    logger.info(json.dumps({"event": "request", "request_id": getattr(g, "request_id", None), "method": request.method, "path": request.path, "status": response.status_code, "duration_ms": duration_ms}))
    METRICS[f"http_{response.status_code}"] += 1
    return response


@app.get("/")
def index() -> str:
    return render_template("index.html", app_version=APP_VERSION)


@app.get("/privacy")
def privacy() -> str:
    return render_template("legal.html", title="Privacy", heading="Privacy notice", body=[
        "FloodWatch does not require an account and does not intentionally collect precise location, phone numbers or contact lists in this release.",
        "The hosting provider may record standard request metadata such as IP address, browser type, requested path and response status for security and reliability.",
        "Do not submit sensitive personal information through the dashboard. Contact the service operator using the address published in security.txt for privacy enquiries.",
    ])


@app.get("/terms")
def terms() -> str:
    return render_template("legal.html", title="Terms and disclaimer", heading="Terms and public-safety disclaimer", body=[
        "FloodWatch is an independent information dashboard and is not an official evacuation, rescue or emergency-command service.",
        "River readings and forecasts can be delayed, incomplete or unavailable. Always follow instructions from district administration, emergency services and other competent authorities.",
        "Weather forecasts and trend-based river outlooks are contextual guidance. They must not be treated as guaranteed predictions.",
    ])


@app.get("/api/dashboard")
def api_dashboard() -> Response:
    return jsonify(get_dashboard(force=request.args.get("refresh") == "1"))


@app.get("/api/stations/<station_id>")
def api_station(station_id: str) -> tuple[Response, int] | Response:
    try:
        return jsonify(get_station_detail(station_id))
    except KeyError:
        return jsonify({"error": "Station not found"}), 404
    except Exception as exc:
        logger.warning(json.dumps({"event": "station_detail_error", "station_id": station_id, "error_type": type(exc).__name__}))
        station = get_station_summary(station_id)
        if not station:
            return jsonify({"error": "Station not found"}), 404
        return jsonify(generic_detail(station, f"Station detail unavailable ({type(exc).__name__})"))


@app.get("/api/weather")
def api_weather() -> tuple[Response, int] | Response:
    try:
        lat = float(request.args.get("lat", "34.0837"))
        lon = float(request.args.get("lon", "74.7973"))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
    except ValueError:
        return jsonify({"error": "Invalid latitude or longitude"}), 400
    if os.getenv("DATA_MODE", "live").lower() == "fixture":
        return jsonify(fixture_weather(lat, lon))
    key = f"weather:{lat:.3f}:{lon:.3f}"
    try:
        return jsonify(CACHE.load(key, int(os.getenv("WEATHER_CACHE_TTL_SECONDS", "600")), lambda: load_weather(lat, lon), allow_stale=True))
    except Exception as exc:
        logger.warning(json.dumps({"event": "weather_source_unavailable", "error_type": type(exc).__name__}))
        return jsonify({"live": False, "fallback": False, "unavailable": True, "error": f"Weather source unavailable ({type(exc).__name__})", "hourly": [], "current": {}, "retrieved_at": _now().isoformat()}), 503


@app.get("/api/forecast/<station_id>")
def api_forecast(station_id: str) -> tuple[Response, int] | Response:
    try:
        return jsonify(CACHE.load(f"forecast:{station_id}", int(os.getenv("FORECAST_CACHE_TTL_SECONDS", "900")), lambda: load_forecast(station_id), allow_stale=True))
    except KeyError:
        return jsonify({"error": "Station not found"}), 404


@app.get("/api/releases")
def api_releases() -> Response:
    try:
        return jsonify(CACHE.load("releases", int(os.getenv("RELEASE_CACHE_TTL_SECONDS", "900")), load_releases, allow_stale=True))
    except Exception as exc:
        logger.warning(json.dumps({"event": "release_source_unavailable", "error_type": type(exc).__name__}))
        return jsonify({"configured": True, "live": False, "items": [], "error": f"Release feed unavailable ({type(exc).__name__})"})


@app.get("/api/health")
def api_health() -> Response:
    dashboard = get_dashboard()
    return jsonify(
        {
            "status": "ok",
            "river_source_live": bool(dashboard.get("live")),
            "river_source_fallback": bool(dashboard.get("fallback")),
            "river_watch_probes": CACHE.get("river_watch_probes")[1] or [],
            "weather_provider": "Open-Meteo",
            "forecast_provider": "Google Flood Forecasting API when configured; otherwise trend-based outlook",
            "release_provider_configured": bool(os.getenv("RESERVOIR_FEED_URL")),
            "security_headers": True,
            "app_version": APP_VERSION,
            "rate_limit_per_minute": RATE_LIMIT_PER_MINUTE,
            "data_quality": dashboard.get("data_quality", {}),
            "source_updated_at": dashboard.get("source_updated_at"),
            "time": _now().isoformat(),
        }
    )


@app.get("/healthz")
def healthz() -> Response:
    return jsonify({"status": "ok"})


@app.get("/readyz")
def readyz() -> tuple[Response, int] | Response:
    contact = os.getenv("APP_CONTACT", "").strip()
    security_contact = os.getenv("SECURITY_CONTACT", "").strip()
    checks = {
        "fallback_snapshot": DATA_FILE.exists() and DATA_FILE.stat().st_size > 0,
        "templates": (ROOT / "templates" / "index.html").exists(),
        "static": (ROOT / "static" / "app.js").exists(),
        "operator_contact": bool(contact and "not-configured" not in contact),
        "security_contact": bool(security_contact and "not-configured" not in security_contact),
    }
    required = checks if PRODUCTION_MODE else {key: checks[key] for key in ("fallback_snapshot", "templates", "static")}
    status = 200 if all(required.values()) else 503
    return jsonify({"status": "ready" if status == 200 else "not-ready", "checks": checks, "production_mode": PRODUCTION_MODE}), status


@app.get("/metrics")
def metrics() -> Response:
    lines = ["# TYPE floodwatch_http_responses_total counter"]
    for key, value in sorted(METRICS.items()):
        if key.startswith("http_"):
            lines.append(f'floodwatch_http_responses_total{{status="{key[5:]}"}} {value}')
    lines.append(f"floodwatch_cache_entries {len(CACHE._values)}")
    return Response("\n".join(lines) + "\n", mimetype="text/plain")


@app.get("/robots.txt")
def robots() -> Response:
    return Response("User-agent: *\nAllow: /\nDisallow: /metrics\n", mimetype="text/plain")


@app.get("/.well-known/security.txt")
def security_txt() -> Response:
    contact = os.getenv("SECURITY_CONTACT", os.getenv("APP_CONTACT", "mailto:operator@example.org"))
    if "@" in contact and not contact.startswith("mailto:"):
        contact = f"mailto:{contact}"
    body = f"Contact: {contact}\nExpires: {(_now() + timedelta(days=365)).date().isoformat()}T00:00:00Z\nPreferred-Languages: en\n"
    return Response(body, mimetype="text/plain")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8080")), debug=False)
