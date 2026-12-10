
import os
import re
import time
import csv
import io
import hashlib
import html
import ipaddress
import json
import math
import secrets
import socket
import sqlite3
import threading
import zipfile
from array import array
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse, quote
from zoneinfo import ZoneInfo

import requests
from flask import Flask, jsonify, request, send_from_directory
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__, static_folder="static")

FEED_URL = os.getenv("GTFS_RT_VEHICLE_POSITIONS_URL", "").strip()
API_KEY = (
    os.getenv("TFNSW_API_KEY", "").strip()
    or os.getenv("NSW_OPEN_DATA_API_KEY", "").strip()
)
API_KEY_HEADER = os.getenv("NSW_API_KEY_HEADER", "Authorization").strip()
API_KEY_PREFIX = os.getenv("NSW_API_KEY_PREFIX", "apikey ")
REFRESH_SECONDS = max(5, int(os.getenv("REFRESH_SECONDS", "15")))
REQUEST_TIMEOUT = max(3, int(os.getenv("REQUEST_TIMEOUT", "12")))
PRIMARY_FEED_TIMEOUT = max(1, int(os.getenv("TFNSW_PRIMARY_TIMEOUT", "6")))
TFNSW_PRIMARY_URLS = [
    value.strip() for value in os.getenv(
        "TFNSW_PRIMARY_URLS",
        ",".join(filter(None, [
            FEED_URL,
            "https://api.transport.nsw.gov.au/v2/gtfs/realtime/sydneytrains",
            "https://api.transport.nsw.gov.au/v2/gtfs/realtime/nswtrains",
        ]))
    ).split(",") if value.strip()
]
if FEED_URL and FEED_URL not in TFNSW_PRIMARY_URLS:
    TFNSW_PRIMARY_URLS.insert(0, FEED_URL)
BACKUP_API_KEY = os.getenv("TFNSW_BACKUP_API_KEY", "").strip()
BACKUP_TRIP_PLANNER_URL = os.getenv(
    "TFNSW_BACKUP_TRIP_PLANNER_URL",
    "https://api.transport.nsw.gov.au/v1/tp/departure_mon"
).strip()
BACKUP_STOP_ID = os.getenv("TFNSW_BACKUP_STOP_ID", "").strip()
FALLBACK_TRACKER_URL = os.getenv("FALLBACK_TRACKER_URL", "").strip()
BACKUP_TIMEOUT = 6
FALLBACK_TIMEOUT = 6

SCHEDULE_URL = "https://api.transport.nsw.gov.au/v1/gtfs/schedule/sydneytrains"
LOCAL_TIMEZONE = ZoneInfo("Australia/Sydney")

# Station information feeds. Both need to be added to your Open Data application
# on the Transport for NSW portal before the same API key will work for them.
TRIP_UPDATES_URL = os.getenv(
    "GTFS_RT_TRIP_UPDATES_URL",
    "https://api.transport.nsw.gov.au/v2/gtfs/realtime/sydneytrains"
).strip()
ALERTS_URL = os.getenv(
    "GTFS_RT_ALERTS_URL",
    "https://api.transport.nsw.gov.au/v2/gtfs/alerts/sydneytrains"
).strip()
STATION_REFRESH_SECONDS = max(10, int(os.getenv("STATION_REFRESH_SECONDS", "20")))
ALERT_REFRESH_SECONDS = max(30, int(os.getenv("ALERT_REFRESH_SECONDS", "60")))
STATIC_RETRY_SECONDS = 300
UPCOMING_ALERT_WINDOW = 72 * 3600

APP_VERSION = "0.7.0-alpha"
BASE_DIR = Path(__file__).resolve().parent
ANALYTICS_DB = Path(os.getenv("ANALYTICS_DB", BASE_DIR / "data" / "analytics.db"))
HISTORY_DB = Path(os.getenv("HISTORY_DB", BASE_DIR / "data" / "history.db"))
HISTORY_RETENTION_SECONDS = 7 * 24 * 3600
HISTORY_SAMPLE_SECONDS = 60
STALE_AFTER_SECONDS = 120
VEHICLE_CACHE_SECONDS = max(30, int(os.getenv("VEHICLE_CACHE_SECONDS", "1800")))
SPOTS_PER_IP_PER_DAY = max(1, int(os.getenv("SPOTS_PER_IP_PER_DAY", "20")))
SYNC_TOKEN_MIN_LENGTH = 32
SYNC_MAX_BYTES = 256 * 1024
SYNC_DB = Path(os.getenv("SYNC_DB", BASE_DIR / "data" / "sync.db"))
LEVEL_CROSSINGS_GEOJSON = Path(os.getenv(
    "LEVEL_CROSSINGS_GEOJSON", BASE_DIR / "data" / "level_crossings.geojson"
))
STATION_AMENITIES_JSON = Path(os.getenv(
    "STATION_AMENITIES_JSON", BASE_DIR / "data" / "station_amenities.json"
))

# Heritage / rare-event submissions.
EVENTS_DB = Path(os.getenv("EVENTS_DB", BASE_DIR / "data" / "events.db"))
EVENTS_ADMIN_TOKEN = os.getenv("EVENTS_ADMIN_TOKEN", "").strip()
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
ARTICLE_MAX_BYTES = 2_000_000
ARTICLE_MAX_CHARS = 14_000
EVENT_TEXT_LIMIT = 160
KEY_TEST_WINDOW = 60
KEY_TEST_MAX = 10
AI_TEST_WINDOW = 60
AI_TEST_MAX = 12
AI_ASK_WINDOW = 60
AI_ASK_MAX = 8
AI_ASK_MAX_CHARS = 4500
AI_PROVIDER_ENDPOINTS = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}
AI_KEY_PATTERN = re.compile(r"^[^\s]{8,400}$")

# Non-revenue, special and regional services are "notable": they are the rare
# sets (XPT, Xplorer, Hunter, Endeavour, V-set, engineering vehicles, empty
# trains) that people like to spot. Only these are shown as passing services,
# otherwise every express that runs through a station would flood the list.
NOTABLE_VEHICLE_FAMILIES = {"X", "P", "J", "N", "V", "R", "I", "U", "Z"}
SPECIAL_HEADSIGNS = {"empty train", "special", "charter", "out of service"}
# Passing trains are shown up to half a day ahead: rare sets are worth
# planning around and there are few enough of them that the list stays short.
PASSING_WINDOW_SECONDS = 12 * 3600
PASSING_LIMIT = 12

route_lookup = {}
trip_lookup = {}
stop_lookup = {}
station_lookup = {}      # station id -> station info (name, platforms, ...)
stop_to_station = {}     # any stop/platform id -> station id
platform_labels = {}     # platform stop id -> "1", "2", ...
station_routes = {}      # station id -> set of route ids that stop there
trip_schedules = {}      # trip id -> (stop ids, arrival secs, departure secs)
vehicle_categories = {}  # vehicle category id -> official name
trip_passes = {}         # trip id -> [(station id, stop id, arrival, departure)]
agency_lookup = {}       # agency id -> operator name
shape_lookup = {}        # shape id -> [(lat, lon), ...] ordered along the route
static_loaded_at = 0
static_error = None
_static_failed_at = 0
_static_lock = threading.Lock()

_last_result = {
    "vehicles": [],
    "status": "demo",
    "message": "Showing sample vehicles.",
    "updated_at": None,
    "active_source": "demo"
}
_last_fetch = 0
_vehicle_fetch_lock = threading.Lock()
_vehicle_last_seen = {}
_spot_submission_times = defaultdict(list)
_sync_request_times = defaultdict(list)
_sync_rate_lock = threading.Lock()


def _headers(api_key=None):
    headers = {"User-Agent": f"OpenRailsNSW/{APP_VERSION}"}
    key = API_KEY if api_key is None else api_key
    if key:
        headers[API_KEY_HEADER] = f"{API_KEY_PREFIX}{key}"
    return headers


def _history_connect():
    HISTORY_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(HISTORY_DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _ensure_history():
    with _history_connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS vehicle_history (
                id INTEGER PRIMARY KEY,
                seen_at INTEGER NOT NULL,
                run_number TEXT,
                vehicle_id TEXT NOT NULL,
                station_id TEXT,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                payload TEXT NOT NULL
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS history_run_time "
            "ON vehicle_history(run_number, seen_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS history_time "
            "ON vehicle_history(seen_at)"
        )
        conn.execute("""
            DELETE FROM vehicle_history WHERE seen_at < ?
        """, (int(time.time()) - HISTORY_RETENTION_SECONDS,))


def _sync_connect():
    SYNC_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(SYNC_DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _ensure_sync():
    with _sync_connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sync_profiles (
                token_hash TEXT PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS railfan_spots (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                direction TEXT,
                photo_url TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS spots_updated ON railfan_spots(updated_at)"
        )


def _token_from_request():
    authorization = request.headers.get("Authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    body = request.get_json(silent=True) or {}
    return str(body.get("token") or request.headers.get("X-Sync-Token", "")).strip()


def _sync_token_hash(token):
    if len(token) < SYNC_TOKEN_MIN_LENGTH or len(token) > 256:
        return None
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _rate_limit(bucket, key, max_hits, window_seconds):
    now = time.time()
    with _sync_rate_lock:
        hits = [stamp for stamp in bucket[key] if now - stamp < window_seconds]
        if len(hits) >= max_hits:
            bucket[key] = hits
            return False
        hits.append(now)
        bucket[key] = hits
    return True


# ---------------------------------------------------------------------------
# Static timetable (routes, trips, stops, stations)
# ---------------------------------------------------------------------------

def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _hms_seconds(value):
    """Parse a GTFS HH:MM:SS time (which may exceed 24:00) into seconds."""
    try:
        hours, minutes, seconds = (int(part) for part in (value or "").split(":"))
    except (TypeError, ValueError):
        return None
    if hours < 0 or minutes < 0 or seconds < 0:
        return None
    return hours * 3600 + minutes * 60 + seconds


def _hex_colour(value):
    value = (value or "").strip().lstrip("#")
    return value.upper() if re.fullmatch(r"[0-9A-Fa-f]{6}", value) else None


def _run_number(trip_id):
    """Return the TfNSW run number at the start of a trip id (e.g. 612V)."""
    value = (trip_id or "").split(".", 1)[0].strip()
    if not value or value.lower().startswith("nontimetabled"):
        return None
    # Revenue run numbers are short alphanumeric codes such as 612V, 285B,
    # P462, SN33 or 22-B. Placeholders like 1--A are not useful on the map.
    return value if re.fullmatch(r"[A-Za-z0-9]{1,5}(?:-[A-Za-z0-9])?", value) else None


def _wheelchair(value):
    value = (value or "").strip()
    if value == "1":
        return True
    if value == "2":
        return False
    return None


def _station_display_name(name):
    name = re.sub(r",?\s*Platform\s*\w+.*$", "", name or "", flags=re.I)
    name = re.sub(r"\s+(Railway\s+)?Station$", "", name, flags=re.I)
    return name.strip() or (name or "").strip()


def _platform_label(row):
    code = (row.get("platform_code") or "").strip()
    if code:
        return code
    match = re.search(r"Platform\s*(\w+)", row.get("stop_name") or "", flags=re.I)
    return match.group(1) if match else None


def _new_station(row):
    return {
        "id": row["stop_id"],
        "name": _station_display_name(row.get("stop_name") or row["stop_id"]),
        "latitude": _to_float(row.get("stop_lat")),
        "longitude": _to_float(row.get("stop_lon")),
        "wheelchair": _wheelchair(row.get("wheelchair_boarding")),
        "platforms": [],
    }


def build_stations(stops):
    """Group platform-level stops under their parent station."""
    stations = {}
    mapping = {}
    labels = {}

    for row in stops:
        if (row.get("location_type") or "0").strip() == "1":
            stations[row["stop_id"]] = _new_station(row)
            mapping[row["stop_id"]] = row["stop_id"]

    for row in stops:
        if (row.get("location_type") or "0").strip() not in ("0", ""):
            continue  # entrances, generic nodes, boarding areas

        stop_id = row["stop_id"]
        parent = (row.get("parent_station") or "").strip()

        if parent and parent in stations:
            station_id = parent
        else:
            station_id = stop_id
            stations.setdefault(stop_id, _new_station(row))

        station = stations[station_id]
        label = _platform_label(row)
        mapping[stop_id] = station_id
        labels[stop_id] = label
        station["platforms"].append({
            "stop_id": stop_id,
            "label": label,
            "accessible": _wheelchair(row.get("wheelchair_boarding")),
        })

        if station["latitude"] is None:
            station["latitude"] = _to_float(row.get("stop_lat"))
            station["longitude"] = _to_float(row.get("stop_lon"))

    for station in stations.values():
        station["platforms"].sort(
            key=lambda p: (len(p["label"] or ""), p["label"] or "", p["stop_id"])
        )
        if station["wheelchair"] is None and station["platforms"]:
            flags = [p["accessible"] for p in station["platforms"]]
            if any(f is True for f in flags):
                station["wheelchair"] = True
            elif all(f is False for f in flags):
                station["wheelchair"] = False

    return stations, mapping, labels


def index_station_routes(archive, trips, mapping):
    """Stream stop_times.txt once and build three compact indexes.

    Returns ``(station_routes, trip_schedules, trip_passes)`` where

    * ``station_routes``  - station id -> set of route ids that call there
    * ``trip_schedules``  - trip id -> (stop ids, arrival secs, departure secs)
    * ``trip_passes``     - trip id -> [(station id, stop id, arrival, departure)]
                            for notable trains that only pass through a station.
                            Keyed by trip so the live refresh only has to look at
                            trips that are actually running right now.

    The file is huge, so it is read row by row. Each trip's timetable is kept
    as three parallel sequences so the memory footprint stays small.
    """
    member = next(
        (name for name in archive.namelist()
         if name.rsplit("/", 1)[-1].lower() == "stop_times.txt"),
        None
    )
    if not member:
        return {}, {}, {}

    trip_route = {trip_id: row.get("route_id") for trip_id, row in trips.items()}
    notable_trips = {
        trip_id for trip_id, row in trips.items() if _is_notable_trip(row)
    }
    result = defaultdict(set)
    schedules = {}
    passes = defaultdict(list)
    with archive.open(member) as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig"))
        header = next(reader, None)
        if not header:
            return {}, {}, {}

        columns = {name.strip(): index for index, name in enumerate(header)}
        trip_col = columns.get("trip_id")
        stop_col = columns.get("stop_id")
        arrival_col = columns.get("arrival_time")
        departure_col = columns.get("departure_time")
        pickup_col = columns.get("pickup_type")
        dropoff_col = columns.get("drop_off_type")
        if trip_col is None or stop_col is None:
            return {}, {}, {}

        for row in reader:
            try:
                trip_id = row[trip_col]
                stop_id = row[stop_col]
                arrival_raw = row[arrival_col] if arrival_col is not None else None
                departure_raw = row[departure_col] if departure_col is not None else None
                pickup = row[pickup_col] if pickup_col is not None else "0"
                dropoff = row[dropoff_col] if dropoff_col is not None else "0"
            except IndexError:
                continue

            route_id = trip_route.get(trip_id)
            station_id = mapping.get(stop_id)
            if route_id and station_id:
                result[station_id].add(route_id)

            arrival = _hms_seconds(arrival_raw)
            departure = _hms_seconds(departure_raw)
            if arrival is None and departure is None:
                continue

            entry = schedules.get(trip_id)
            if entry is None:
                entry = ([], array("i"), array("i"))
                schedules[trip_id] = entry
            entry[0].append(stop_id)
            entry[1].append(arrival if arrival is not None else -1)
            entry[2].append(departure if departure is not None else -1)

            # A train "passes" when it may neither pick up nor set down here.
            if (
                station_id
                and trip_id in notable_trips
                and (pickup or "0").strip() == "1"
                and (dropoff or "0").strip() == "1"
            ):
                passes[trip_id].append((
                    station_id,
                    stop_id,
                    arrival if arrival is not None else -1,
                    departure if departure is not None else -1,
                ))

    return (
        dict(result),
        {
            trip_id: (tuple(stop_ids), arrivals, departures)
            for trip_id, (stop_ids, arrivals, departures) in schedules.items()
        },
        dict(passes),
    )


def _download_static_gtfs():
    global route_lookup, trip_lookup, stop_lookup, static_loaded_at
    global station_lookup, stop_to_station, platform_labels, station_routes
    global trip_schedules, vehicle_categories, trip_passes
    global agency_lookup, shape_lookup

    response = requests.get(
        SCHEDULE_URL,
        headers=_headers(),
        timeout=60
    )
    response.raise_for_status()

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:

        def read_table(filename):
            match = next(
                (name for name in archive.namelist()
                 if name.rsplit("/", 1)[-1].lower() == filename),
                None
            )
            if not match:
                return []

            with archive.open(match) as file:
                return list(csv.DictReader(
                    io.TextIOWrapper(file, encoding="utf-8-sig")
                ))

        routes = read_table("routes.txt")
        trips = read_table("trips.txt")
        stops = read_table("stops.txt")
        categories = read_table("vehicle_categories.txt")
        agencies = read_table("agency.txt")
        shapes = read_table("shapes.txt")

        new_routes = {row["route_id"]: row for row in routes}
        new_trips = {row["trip_id"]: row for row in trips}
        new_stops = {row["stop_id"]: row for row in stops}
        new_categories = {
            row["vehicle_category_id"]: row["vehicle_category_name"]
            for row in categories
        }
        new_agencies = {
            row["agency_id"]: (row.get("agency_name") or row["agency_id"])
            for row in agencies
        }

        # Shapes arrive ordered by shape_id and shape_pt_sequence. Keep them as
        # compact lat/lon tuples so the map can draw a selected train's route.
        new_shapes = defaultdict(list)
        for row in shapes:
            shape_id = (row.get("shape_id") or "").strip()
            lat = _to_float(row.get("shape_pt_lat"))
            lon = _to_float(row.get("shape_pt_lon"))
            if not shape_id or lat is None or lon is None:
                continue
            try:
                sequence = int(row.get("shape_pt_sequence") or 0)
            except (TypeError, ValueError):
                sequence = 0
            new_shapes[shape_id].append((sequence, lat, lon))
        new_shapes = {
            shape_id: [(lat, lon) for _, lat, lon in sorted(points)]
            for shape_id, points in new_shapes.items()
        }

        new_stations, new_mapping, new_labels = build_stations(stops)
        new_station_routes, new_trip_schedules, new_trip_passes = (
            index_station_routes(archive, new_trips, new_mapping)
        )

    # Swap everything in at the end so readers never see half-built data.
    route_lookup = new_routes
    trip_lookup = new_trips
    stop_lookup = new_stops
    station_lookup = new_stations
    stop_to_station = new_mapping
    platform_labels = new_labels
    station_routes = new_station_routes
    trip_schedules = new_trip_schedules
    vehicle_categories = new_categories
    trip_passes = new_trip_passes
    agency_lookup = new_agencies
    shape_lookup = new_shapes
    static_loaded_at = time.time()

    print(
        f"Loaded {len(route_lookup)} routes, "
        f"{len(trip_lookup)} trips, {len(stop_lookup)} stops, "
        f"{len(station_lookup)} stations, "
        f"{len(shape_lookup)} route shapes and "
        f"{sum(len(v) for v in trip_passes.values())} passing calls."
    )


def _service_epoch(seconds_of_day, now_ts):
    """Turn a GTFS seconds-of-day into an absolute epoch.

    GTFS times are relative to the service day and may exceed 24:00. The
    realtime feed does not carry the service date, so use whichever of
    yesterday/today/tomorrow puts the time closest to now.
    """
    local_now = datetime.fromtimestamp(now_ts, LOCAL_TIMEZONE)
    midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)

    best = None
    for offset in (-1, 0, 1):
        candidate = int((midnight + timedelta(days=offset)).timestamp()) + seconds_of_day
        if best is None or abs(candidate - now_ts) < abs(best - now_ts):
            best = candidate
    return best


def _scheduled_seconds(trip_id, stop_id):
    """Return (arrival, departure) scheduled seconds-of-day for a trip stop."""
    entry = trip_schedules.get(trip_id)
    if not entry:
        return None, None

    stop_ids, arrivals, departures = entry
    try:
        index = stop_ids.index(stop_id)
    except ValueError:
        return None, None

    arrival = arrivals[index]
    departure = departures[index]
    return (
        arrival if arrival >= 0 else None,
        departure if departure >= 0 else None,
    )


def _static_is_fresh():
    return bool(route_lookup) and time.time() - static_loaded_at < 86400


def load_static_gtfs(block=True):
    """Download the timetable if it is missing or older than a day.

    Failures are remembered for STATIC_RETRY_SECONDS so a broken download is
    not retried on every poll. With block=False the call returns immediately
    if another thread is already loading.
    """
    global _static_failed_at, static_error

    if _static_is_fresh() or time.time() - _static_failed_at < STATIC_RETRY_SECONDS:
        return

    if not _static_lock.acquire(blocking=block):
        return

    try:
        if _static_is_fresh() or time.time() - _static_failed_at < STATIC_RETRY_SECONDS:
            return
        try:
            _download_static_gtfs()
            static_error = None
        except Exception as exc:
            _static_failed_at = time.time()
            static_error = f"Timetable unavailable: {exc}"
            raise
    finally:
        _static_lock.release()


def _background_static_load():
    try:
        load_static_gtfs(block=False)
    except Exception as exc:
        print(f"Static timetable unavailable: {exc}")


def ensure_static_loaded_async():
    """Kick off a timetable (re)load in the background without blocking a request."""
    if _static_is_fresh() or _static_lock.locked():
        return
    if time.time() - _static_failed_at < STATIC_RETRY_SECONDS:
        return
    threading.Thread(target=_background_static_load, daemon=True).start()


def get_train_details(category):
    category = (category or "").upper()

    families = {
        "M": "M set",
        "K": "K set",
        "C": "C set",
        "S": "S set",
        "A": "Waratah",
        "B": "Waratah",
        "D": "Mariyung",
        "H": "Oscar",
        "T": "Tangara",
        "V": "V set",
        "J": "Hunter",
        "N": "Endeavour",
        "P": "Xplorer",
        "R": "Regional",
        "I": "Track Inspection",
        "U": "Engineering",
        "Z": "Engineering",
        "X": "XPT",
    }

    family_code = category[:1]
    carriage_text = category[1:]

    return {
        "set_name": families.get(family_code, "Unknown"),
        "carriages": int(carriage_text) if carriage_text.isdigit() else None
    }


def _category_name(category):
    """Official fleet name from vehicle_categories.txt, if known."""
    return vehicle_categories.get((category or "").strip())


def _is_notable_trip(trip_info):
    """Rare services worth surfacing: non-revenue, special and regional sets."""
    route_id = trip_info.get("route_id") or ""
    if route_id.startswith("RTTA_"):
        return True

    headsign = (trip_info.get("trip_headsign") or "").strip().lower()
    if headsign in SPECIAL_HEADSIGNS:
        return True

    category = (trip_info.get("vehicle_category_id") or "").upper()
    return category[:1] in NOTABLE_VEHICLE_FAMILIES


def _service_type(trip_info):
    """Label for non-standard services, or None for a normal timetabled run."""
    route_id = trip_info.get("route_id") or ""
    headsign = (trip_info.get("trip_headsign") or "").strip()

    if route_id == "RTTA_REV":
        return "Non Revenue"
    if route_id == "RTTA_DEF":
        return "Out Of Service"
    if headsign.lower() in SPECIAL_HEADSIGNS:
        return headsign.title()

    family = (trip_info.get("vehicle_category_id") or "")[:1].upper()
    return {
        "X": "Regional (XPT)",
        "P": "Regional (Xplorer)",
        "J": "Intercity (Hunter)",
        "N": "Intercity (Endeavour)",
        "V": "Intercity (V set)",
        "R": "Regional",
        "I": "Special",
        "U": "Engineering",
        "Z": "Engineering",
    }.get(family)


def get_clean_stop_name(stop_id, stop_info):
    name = stop_info.get("stop_name")

    if name:
        return name

    if not stop_id:
        return "Unknown"

    return stop_id.split(".")[0].replace("_", " ")


def _trip_stop_name(stop_id):
    """Readable station name for a stop in the static timetable."""
    if not stop_id:
        return None
    stop_info = stop_lookup.get(stop_id, {})
    name = get_clean_stop_name(stop_id, stop_info)
    return _station_display_name(name) or name or None


def _trip_endpoints(trip_id):
    """Return (first stop, last stop) for a trip, or (None, None)."""
    entry = trip_schedules.get(trip_id)
    if not entry or not entry[0]:
        return None, None
    stop_ids = entry[0]
    return _trip_stop_name(stop_ids[0]), _trip_stop_name(stop_ids[-1])


def _point_distance_km(a, b):
    """Approximate distance between two (lat, lon) pairs."""
    lat1, lon1 = a
    lat2, lon2 = b
    dy = (lat1 - lat2) * 111.32
    dx = (lon1 - lon2) * 111.32 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(dx, dy)


def _trip_endpoint_points(trip_id):
    """Return the coordinates of the first and last scheduled stops."""
    entry = trip_schedules.get(trip_id)
    if not entry or not entry[0]:
        return None, None

    def coords(stop_id):
        stop = stop_lookup.get(stop_id) or {}
        lat = _to_float(stop.get("stop_lat"))
        lon = _to_float(stop.get("stop_lon"))
        if lat is None or lon is None:
            return None
        return (lat, lon)

    return coords(entry[0][0]), coords(entry[0][-1])


def _shape_slice(shape_id, start_pt, end_pt, limit=900):
    """Clip a route-level shape to the section a trip actually travels.

    TfNSW shapes are stored per route pattern, so a single shape can cover
    branches and the full line. Draw only the section between the trip's first
    and last stops, and fall back to scheduled stops when the shape does not
    pass close to both endpoints.
    """
    points = shape_lookup.get(shape_id) or []
    if len(points) < 2 or not start_pt or not end_pt:
        return []

    def nearest(target):
        best_index = 0
        best_distance = float("inf")
        for index, candidate in enumerate(points):
            distance = _point_distance_km(target, candidate)
            if distance < best_distance:
                best_index = index
                best_distance = distance
        return best_index, best_distance

    start_index, start_distance = nearest(start_pt)
    end_index, end_distance = nearest(end_pt)
    if start_distance > 1.5 or end_distance > 1.5 or start_index == end_index:
        return []

    if start_index <= end_index:
        segment = points[start_index:end_index + 1]
    else:
        segment = list(reversed(points[end_index:start_index + 1]))

    if len(segment) > limit:
        stride = len(segment) / float(limit)
        sampled = [segment[min(len(segment) - 1, int(i * stride))]
                   for i in range(limit)]
        if sampled[-1] != segment[-1]:
            sampled.append(segment[-1])
        segment = sampled

    return [[round(lat, 6), round(lon, 6)] for lat, lon in segment]


def _trip_stop_points(trip_id, limit=900):
    """Fallback route line built from the trip's scheduled stops."""
    entry = trip_schedules.get(trip_id)
    if not entry:
        return []

    points = []
    for stop_id in entry[0]:
        stop = stop_lookup.get(stop_id) or {}
        lat = _to_float(stop.get("stop_lat"))
        lon = _to_float(stop.get("stop_lon"))
        if lat is None or lon is None:
            continue
        point = (lat, lon)
        if not points or points[-1] != point:
            points.append(point)

    if len(points) > limit:
        stride = len(points) / float(limit)
        sampled = [points[min(len(points) - 1, int(i * stride))]
                   for i in range(limit)]
        if sampled[-1] != points[-1]:
            sampled.append(points[-1])
        points = sampled

    return [[round(lat, 6), round(lon, 6)] for lat, lon in points]


# ---------------------------------------------------------------------------
# Live vehicles
# ---------------------------------------------------------------------------

def fetch_live_vehicles(feed_url=None, api_key=None, timeout=None):
    feed_url = feed_url or FEED_URL
    if not feed_url:
        raise RuntimeError("No vehicle positions URL configured.")

    from google.transit import gtfs_realtime_pb2

    response = requests.get(
        feed_url,
        headers=_headers(api_key),
        timeout=timeout or REQUEST_TIMEOUT
    )
    response.raise_for_status()

    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(response.content)

    try:
        load_static_gtfs(block=False)
    except Exception as exc:
        print(f"Static timetable unavailable: {exc}")

    vehicles = []

    for entity in feed.entity:
        if not entity.HasField("vehicle"):
            continue

        vp = entity.vehicle
        if not vp.HasField("position"):
            continue

        pos = vp.position
        trip = vp.trip if vp.HasField("trip") else None
        vehicle = vp.vehicle if vp.HasField("vehicle") else None

        trip_id = trip.trip_id if trip and trip.trip_id else None
        route_id = trip.route_id if trip and trip.route_id else None
        stop_id = vp.stop_id if vp.HasField("stop_id") else None

        trip_info = trip_lookup.get(trip_id, {})
        category = trip_info.get("vehicle_category_id")
        train_details = get_train_details(category)

        route_info = route_lookup.get(route_id, {})
        stop_info = stop_lookup.get(stop_id, {})
        origin, final_destination = _trip_endpoints(trip_id)
        agency_id = route_info.get("agency_id")

        timestamp = int(vp.timestamp) if vp.HasField("timestamp") else None
        age = max(0, int(time.time()) - timestamp) if timestamp else None

        vehicles.append({
            "id": vehicle.id if vehicle and vehicle.id else entity.id,
            "label": vehicle.label if vehicle and vehicle.label else (
                vehicle.id if vehicle and vehicle.id else entity.id
            ),
            "latitude": pos.latitude,
            "longitude": pos.longitude,
            "bearing": pos.bearing if pos.HasField("bearing") else None,
            "speed": pos.speed if pos.HasField("speed") else None,
            "route_id": route_id,
            "route_name": (
                route_info.get("route_short_name")
                or route_info.get("route_long_name")
                or route_id
            ),
            "route_long_name": route_info.get("route_long_name"),
            "route_color": _hex_colour(route_info.get("route_color")),
            "route_text_color": _hex_colour(route_info.get("route_text_color")),
            "run_number": _run_number(trip_id),
            "destination": (
                trip_info.get("trip_headsign") or final_destination
            ),
            "final_destination": final_destination,
            "origin": origin,
            "trip_id": trip_id,
            "trip_short_name": trip_info.get("trip_short_name") or None,
            "shape_id": trip_info.get("shape_id") or None,
            "block_id": trip_info.get("block_id"),
            "vehicle_category_id": category,
            "vehicle_category_name": _category_name(category),
            "set_name": train_details["set_name"],
            "carriages": train_details["carriages"],
            "agency_id": agency_id,
            "agency_name": agency_lookup.get(agency_id) or agency_id,
            "start_date": trip.start_date if trip and trip.start_date else None,
            "current_stop_sequence": (
                vp.current_stop_sequence
                if vp.HasField("current_stop_sequence") else None
            ),
            "stop_id": stop_id,
            "stop_name": get_clean_stop_name(stop_id, stop_info),
            "timestamp": timestamp,
            "age_seconds": age,
            "status": "live"
        })

    return vehicles


def _haversine_metres(lat1, lon1, lat2, lon2):
    radius = 6_371_000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    value = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return radius * 2 * math.atan2(math.sqrt(value), math.sqrt(max(0, 1 - value)))


def _is_freight_vehicle(vehicle):
    run = str(vehicle.get("run_number") or "").upper().strip()
    route = str(vehicle.get("route_id") or "").upper().strip()
    corridor = str(vehicle.get("route_name") or "").upper()
    freight_code = bool(re.fullmatch(r"(?:[0-9][A-Z]{2}[0-9]|[0-9]{4})", run))
    freight_route = any(word in route or word in corridor for word in (
        "FREIGHT", "GOODS", "PORTBOTANY", "ENFIELD", "FMC"
    ))
    return not route or freight_code or freight_route


def _timeout_reason(vehicle, stale_seconds):
    if stale_seconds <= STALE_AFTER_SECONDS:
        return None
    category = str(vehicle.get("vehicle_category_id") or "").lower()
    set_name = str(vehicle.get("set_name") or "").lower()
    if "steam" in category or "steam" in set_name:
        return "Steam water stop"
    if vehicle.get("is_freight"):
        return "Signal blackspot / Freight corridor"
    return "No recent telemetry"


def _predicted_passes(vehicle, now):
    trip_id = vehicle.get("trip_id")
    schedule = trip_schedules.get(trip_id)
    stop_ids, arrivals, departures = schedule or ([], [], [])

    latitude = _to_float(vehicle.get("latitude"))
    longitude = _to_float(vehicle.get("longitude"))
    if latitude is None or longitude is None:
        return []

    nearest_index = 0
    nearest_distance = float("inf")
    for index, stop_id in enumerate(stop_ids):
        stop = stop_lookup.get(stop_id, {})
        stop_lat = _to_float(stop.get("stop_lat"))
        stop_lon = _to_float(stop.get("stop_lon"))
        if stop_lat is None or stop_lon is None:
            continue
        distance = _haversine_metres(latitude, longitude, stop_lat, stop_lon)
        if distance < nearest_distance:
            nearest_distance, nearest_index = distance, index

    speed_kmh = _to_float(vehicle.get("speed_kmh"))
    if speed_kmh is None or speed_kmh < 5:
        speed_kmh = 40
    speed_mps = max(5, speed_kmh / 3.6)
    elapsed_distance = 0
    previous_lat, previous_lon = latitude, longitude
    result = []

    for index in range(nearest_index, min(len(stop_ids), nearest_index + 6)):
        stop_id = stop_ids[index]
        stop = stop_lookup.get(stop_id, {})
        station_id = stop_to_station.get(stop_id)
        station = station_lookup.get(station_id) if station_id else None
        stop_lat = _to_float(stop.get("stop_lat"))
        stop_lon = _to_float(stop.get("stop_lon"))
        if stop_lat is None or stop_lon is None:
            continue
        elapsed_distance += _haversine_metres(
            previous_lat, previous_lon, stop_lat, stop_lon
        )
        previous_lat, previous_lon = stop_lat, stop_lon
        eta = max(0, int(elapsed_distance / speed_mps))
        platform = platform_labels.get(stop_id)
        result.append({
            "station_id": station_id,
            "name": station["name"] if station else (
                stop.get("stop_name") or stop_id
            ),
            "platform": platform,
            "predicted_at": datetime.fromtimestamp(
                now + eta, timezone.utc
            ).isoformat(),
            "eta_seconds": eta,
            "passing_side": None,
            "estimate": "distance/speed; approximate",
        })

    bearing = _to_float(vehicle.get("bearing"))
    if bearing is not None:
        depots = (
            ("Flemington Maintenance Centre", 151.072, -33.858),
            ("Enfield Yard", 151.083, -33.889),
            ("Auburn Maintenance Centre", 151.034, -33.849),
            ("Mortdale Maintenance Centre", 151.072, -33.967),
            ("Hornsby Maintenance Centre", 151.103, -33.704),
            ("Eveleigh Railway Workshops", 151.195, -33.891),
        )
        for name, depot_lon, depot_lat in depots:
            distance = _haversine_metres(latitude, longitude, depot_lat, depot_lon)
            if distance > 30_000:
                continue
            y = math.sin(math.radians(depot_lon - longitude)) * math.cos(math.radians(depot_lat))
            x = (
                math.cos(math.radians(latitude)) * math.sin(math.radians(depot_lat))
                - math.sin(math.radians(latitude)) * math.cos(math.radians(depot_lat))
                * math.cos(math.radians(depot_lon - longitude))
            )
            target_bearing = (math.degrees(math.atan2(y, x)) + 360) % 360
            angle_delta = abs((target_bearing - bearing + 180) % 360 - 180)
            if angle_delta > 75:
                continue
            eta = int(distance / speed_mps)
            result.append({
                "station_id": None,
                "name": name,
                "platform": None,
                "predicted_at": datetime.fromtimestamp(
                    now + eta, timezone.utc
                ).isoformat(),
                "eta_seconds": eta,
                "passing_side": None,
                "estimate": "bearing and straight-line distance; approximate",
                "kind": "maintenance_centre",
            })
    return result


def _record_vehicle_history(vehicles, now):
    _ensure_history()
    with _history_connect() as conn:
        for vehicle in vehicles:
            vehicle_id = str(vehicle.get("id") or "")
            run_number = str(vehicle.get("run_number") or "")
            if not vehicle_id or vehicle.get("stale"):
                continue
            previous = conn.execute(
                "SELECT seen_at FROM vehicle_history "
                "WHERE vehicle_id=? ORDER BY seen_at DESC LIMIT 1",
                (vehicle_id,)
            ).fetchone()
            if previous and now - previous["seen_at"] < HISTORY_SAMPLE_SECONDS:
                continue
            station_id = stop_to_station.get(vehicle.get("stop_id"))
            conn.execute(
                "INSERT INTO vehicle_history "
                "(seen_at, run_number, vehicle_id, station_id, latitude, longitude, payload) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    now,
                    run_number or None,
                    vehicle_id,
                    station_id,
                    vehicle["latitude"],
                    vehicle["longitude"],
                    json.dumps(vehicle, separators=(",", ":"), ensure_ascii=False),
                )
            )
        conn.execute(
            "DELETE FROM vehicle_history WHERE seen_at < ?",
            (now - HISTORY_RETENTION_SECONDS,)
        )


def _enrich_vehicle_data(vehicles, now):
    global _vehicle_last_seen
    current = {}
    enriched = []
    for vehicle in vehicles:
        item = dict(vehicle)
        key = str(item.get("run_number") or item.get("id") or "")
        if not key:
            continue
        timestamp = int(_to_float(item.get("timestamp")) or now)
        previous = _vehicle_last_seen.get(key)
        speed = _to_float(item.get("speed"))
        speed_kmh = speed * 3.6 if speed is not None and speed >= 0 else None
        if speed_kmh is None and previous:
            delta = timestamp - previous["timestamp"]
            if 5 <= delta <= 600:
                distance = _haversine_metres(
                    previous["latitude"], previous["longitude"],
                    item["latitude"], item["longitude"]
                )
                estimate = distance / delta * 3.6
                if 0 <= estimate <= 300:
                    speed_kmh = estimate
        age_seconds = max(0, now - timestamp)
        is_freight = _is_freight_vehicle(item)
        item.update({
            "speed_kmh": round(speed_kmh, 1) if speed_kmh is not None else None,
            "speed_source": (
                "gtfs-realtime" if speed is not None
                else "position-delta" if speed_kmh is not None
                else None
            ),
            "last_seen": datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
            "stale_seconds": age_seconds,
            "stale": age_seconds > STALE_AFTER_SECONDS,
            "timeout_reason": None,
            "is_freight": is_freight,
            "category": "freight" if is_freight else "passenger",
        })
        item["timeout_reason"] = _timeout_reason(item, age_seconds)
        item["predicted_passes"] = _predicted_passes(item, now)
        current[key] = {
            "timestamp": timestamp,
            "latitude": item["latitude"],
            "longitude": item["longitude"],
            "vehicle": item,
        }
        enriched.append(item)

    # Keep recently disappeared trains visible as stale rather than silently
    # dropping them; remove them after the documented rolling-history window.
    for key, previous in list(_vehicle_last_seen.items()):
        if key in current:
            continue
        age = now - previous["timestamp"]
        if age > VEHICLE_CACHE_SECONDS:
            continue
        item = dict(previous["vehicle"])
        item["age_seconds"] = age
        item["stale_seconds"] = age
        item["stale"] = age > STALE_AFTER_SECONDS
        item["timeout_reason"] = _timeout_reason(item, age)
        item["predicted_passes"] = []
        enriched.append(item)
        current[key] = previous

    _vehicle_last_seen = current
    try:
        _record_vehicle_history(enriched, now)
    except Exception as exc:
        print(f"Vehicle history unavailable: {exc}")
    return enriched


def _normalise_fallback_vehicles(payload, source):
    if isinstance(payload, dict):
        if payload.get("type") == "FeatureCollection":
            candidates = []
            for feature in payload.get("features", []):
                if not isinstance(feature, dict):
                    continue
                geometry = feature.get("geometry") or {}
                coordinates = geometry.get("coordinates") or []
                properties = feature.get("properties") or {}
                if geometry.get("type") == "Point" and len(coordinates) >= 2:
                    candidates.append({
                        **properties,
                        "coordinates": coordinates,
                    })
        else:
            candidates = payload.get("vehicles") or payload.get("trains")
        if candidates is None:
            candidates = (
                payload.get("stopEvents") or payload.get("departureList")
                or payload.get("data") or payload.get("results")
            )
        if isinstance(candidates, dict):
            candidates = (
                candidates.get("vehicles") or candidates.get("trains")
                or candidates.get("stopEvents") or candidates.get("departureList") or []
            )
    else:
        candidates = payload
    if not isinstance(candidates, list):
        return []

    vehicles = []
    for index, raw in enumerate(candidates):
        if not isinstance(raw, dict):
            continue
        position = raw.get("position") if isinstance(raw.get("position"), dict) else {}
        location = raw.get("location") if isinstance(raw.get("location"), dict) else {}
        transportation = (
            raw.get("transportation")
            if isinstance(raw.get("transportation"), dict) else {}
        )
        product = transportation.get("product")
        product = product if isinstance(product, dict) else {}
        destination_data = raw.get("destination") if isinstance(raw.get("destination"), dict) else {}
        coordinate = (
            location.get("coord") or raw.get("coord")
            or raw.get("coordinates") or []
        )
        if not isinstance(coordinate, (list, tuple)):
            coordinate = []
        latitude = _to_float(
            raw.get("latitude", raw.get("lat",
                position.get("latitude", position.get("lat",
                    coordinate[1] if len(coordinate) > 1 else None))))
        )
        longitude = _to_float(
            raw.get("longitude", raw.get("lon", raw.get("lng",
                position.get("longitude", position.get("lon", position.get("lng",
                    coordinate[0] if coordinate else None))))))
        )
        if latitude is None or longitude is None:
            continue
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            continue
        route_id = raw.get("route_id") or raw.get("route") or product.get("class")
        trip_id = (
            raw.get("trip_id") or raw.get("run_id") or raw.get("id")
            or transportation.get("id")
        )
        run_number = raw.get("run_number") or _run_number(str(trip_id or ""))
        vehicle_id = (
            raw.get("vehicle_id") or raw.get("id") or raw.get("label")
            or transportation.get("id") or f"{source}-{index + 1}"
        )
        speed = _to_float(raw.get("speed"))
        if speed is None:
            speed_kmh = _to_float(raw.get("speed_kmh"))
            speed = speed_kmh / 3.6 if speed_kmh is not None else None
        timestamp = int(_to_float(raw.get("timestamp")) or time.time())
        vehicles.append({
            "id": str(vehicle_id),
            "label": str(raw.get("label") or vehicle_id),
            "latitude": latitude,
            "longitude": longitude,
            "bearing": _to_float(raw.get("bearing")),
            "speed": speed,
            "route_id": route_id,
            "route_name": (
                raw.get("route_name") or raw.get("route_short_name")
                or transportation.get("name") or route_id
            ),
            "route_long_name": raw.get("route_long_name"),
            "route_color": _hex_colour(str(raw.get("route_color") or "")),
            "route_text_color": _hex_colour(str(raw.get("route_text_color") or "")),
            "run_number": str(run_number or ""),
            "destination": (
                raw.get("destination") if isinstance(raw.get("destination"), str)
                else destination_data.get("name") or raw.get("headsign")
            ),
            "trip_id": str(trip_id or ""),
            "block_id": raw.get("block_id"),
            "vehicle_category_id": raw.get("vehicle_category_id") or raw.get("category"),
            "set_name": raw.get("set_name") or raw.get("vehicle_type"),
            "carriages": raw.get("carriages"),
            "start_date": raw.get("start_date"),
            "current_stop_sequence": raw.get("current_stop_sequence"),
            "stop_id": raw.get("stop_id"),
            "stop_name": raw.get("stop_name"),
            "timestamp": timestamp,
            "age_seconds": max(0, int(time.time()) - timestamp),
            "status": "fallback",
            "source": source,
            "location_approximate": source == "tfnsw-trip-planner",
        })
    return vehicles


def _fetch_trip_planner_vehicles():
    if not BACKUP_API_KEY:
        raise RuntimeError("TFNSW_BACKUP_API_KEY is not configured.")
    if not BACKUP_STOP_ID:
        raise RuntimeError("TFNSW_BACKUP_STOP_ID is not configured.")
    now = datetime.now(LOCAL_TIMEZONE)
    response = requests.get(
        BACKUP_TRIP_PLANNER_URL,
        headers=_headers(BACKUP_API_KEY),
        params={
            "outputFormat": "rapidJSON",
            "coordOutputFormat": "EPSG:4326",
            "depArr": "dep",
            "itdDate": now.strftime("%Y%m%d"),
            "itdTime": now.strftime("%H%M"),
            "name_dm": BACKUP_STOP_ID,
            "type_dm": "stop",
            "useRealtime": "1",
        },
        timeout=BACKUP_TIMEOUT,
    )
    response.raise_for_status()
    return _normalise_fallback_vehicles(response.json(), "tfnsw-trip-planner")


def _fetch_third_party_vehicles():
    parsed = urlparse(FALLBACK_TRACKER_URL)
    if parsed.scheme != "https" or not parsed.hostname:
        raise RuntimeError("FALLBACK_TRACKER_URL must be an HTTPS URL.")
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443)
        if any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
            raise RuntimeError("FALLBACK_TRACKER_URL resolves to a non-public address.")
    except socket.gaierror as exc:
        raise RuntimeError(f"Fallback tracker hostname could not be resolved: {exc}") from exc
    response = requests.get(
        FALLBACK_TRACKER_URL,
        headers={"User-Agent": f"OpenRailsNSW/{APP_VERSION}", "Accept": "application/json"},
        timeout=FALLBACK_TIMEOUT,
        allow_redirects=False,
    )
    response.raise_for_status()
    return _normalise_fallback_vehicles(response.json(), "third-party")


def demo_vehicles():
    now = int(time.time())
    return [
        {
            "id": "DEMO-01",
            "label": "Demo train 01",
            "latitude": -33.8731,
            "longitude": 151.2065,
            "bearing": 95,
            "speed": None,
            "route_id": "DEMO-T1",
            "route_name": "Demo route",
            "route_long_name": "Demo route",
            "route_color": "6F818E",
            "route_text_color": "FFFFFF",
            "run_number": "DEMO",
            "destination": "Demo destination",
            "final_destination": "Demo destination",
            "origin": "Demo origin",
            "trip_id": "DEMO-TRIP-01",
            "trip_short_name": None,
            "shape_id": None,
            "block_id": None,
            "vehicle_category_id": "AM",
            "vehicle_category_name": "Demo train",
            "set_name": "Demo set",
            "carriages": 8,
            "agency_id": "OpenRailsNSW",
            "agency_name": "OpenRailsNSW",
            "start_date": None,
            "current_stop_sequence": None,
            "stop_id": None,
            "stop_name": None,
            "timestamp": now,
            "age_seconds": 0,
            "status": "demo"
        }
    ]


def get_vehicle_data(force=False):
    global _last_result, _last_fetch

    now = time.time()

    if not force and now - _last_fetch < REFRESH_SECONDS:
        return _last_result

    with _vehicle_fetch_lock:
        now = time.time()
        if not force and now - _last_fetch < REFRESH_SECONDS:
            return _last_result
        _last_fetch = now

        if not API_KEY and not FEED_URL:
            _last_result = {
                "vehicles": demo_vehicles(),
                "status": "demo",
                "message": "Demo mode: sample markers only.",
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "active_source": "demo",
            }
            return _last_result

        failures = []
        vehicles = None
        active_source = None
        for url in dict.fromkeys(TFNSW_PRIMARY_URLS):
            try:
                vehicles = fetch_live_vehicles(
                    feed_url=url,
                    api_key=API_KEY or None,
                    timeout=PRIMARY_FEED_TIMEOUT,
                )
                active_source = "tfnsw-gtfs-rt:" + (urlparse(url).path.rsplit("/", 1)[-1] or "primary")
                break
            except Exception as exc:
                failures.append(f"Primary {urlparse(url).path.rsplit('/', 1)[-1]}: {exc}")

        if vehicles is None and BACKUP_API_KEY:
            try:
                vehicles = _fetch_trip_planner_vehicles()
                active_source = "tfnsw-trip-planner"
            except Exception as exc:
                failures.append(f"Trip Planner: {exc}")

        if vehicles is None and FALLBACK_TRACKER_URL:
            try:
                vehicles = _fetch_third_party_vehicles()
                active_source = "third-party"
            except Exception as exc:
                failures.append(f"Third-party tracker: {exc}")

        if vehicles is None:
            stale_vehicles = _enrich_vehicle_data([], int(time.time()))
            _last_result = {
                "vehicles": stale_vehicles,
                "status": "error",
                "message": "All vehicle sources failed. " + " | ".join(failures),
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "active_source": None,
            }
            return _last_result

        vehicles = _enrich_vehicle_data(vehicles, int(time.time()))
        _last_result = {
            "vehicles": vehicles,
            "status": "live" if active_source and active_source.startswith("tfnsw-gtfs-rt") else "fallback",
            "message": f"Received {len(vehicles)} vehicle positions from {active_source}.",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "active_source": active_source,
        }
        return _last_result


# ---------------------------------------------------------------------------
# Station information: upcoming trains (trip updates) and alerts
# ---------------------------------------------------------------------------

def _fetch_gtfs_rt(url):
    from google.transit import gtfs_realtime_pb2

    response = requests.get(url, headers=_headers(), timeout=REQUEST_TIMEOUT)
    response.raise_for_status()

    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(response.content)
    return feed


def _trip_offset(trip_id, updates, now):
    """Estimate how far a live trip is from its timetable, in seconds."""
    for stu in updates:
        arrival = stu.arrival if stu.HasField("arrival") else None
        departure = stu.departure if stu.HasField("departure") else None

        absolute = None
        for event in (departure, arrival):
            if event is not None and event.HasField("time") and event.time:
                absolute = event.time
                break
        if absolute is None:
            continue

        scheduled_arrival, scheduled_departure = _scheduled_seconds(trip_id, stu.stop_id)
        base = (
            scheduled_departure if scheduled_departure is not None
            else scheduled_arrival
        )
        if base is None:
            continue
        return int(absolute) - _service_epoch(base, now)

    for stu in updates:
        arrival = stu.arrival if stu.HasField("arrival") else None
        departure = stu.departure if stu.HasField("departure") else None
        for event in (departure, arrival):
            if event is not None and event.HasField("delay"):
                return int(event.delay)

    return 0


def _trip_calling_points(trip_id, now, offset):
    """Full calling pattern for a trip, with live-adjusted times."""
    schedule = trip_schedules.get(trip_id)
    if not schedule:
        return []

    stop_ids, arrivals, departures = schedule
    points = []
    for index, stop_id in enumerate(stop_ids):
        station_id = stop_to_station.get(stop_id)
        station = station_lookup.get(station_id) if station_id else None
        name = (
            station["name"] if station
            else (stop_lookup.get(stop_id, {}).get("stop_name") or stop_id)
        )

        arrival = arrivals[index] if index < len(arrivals) else -1
        departure = departures[index] if index < len(departures) else -1
        seconds = departure if departure is not None and departure >= 0 else arrival
        when = None
        if seconds is not None and seconds >= 0:
            when = int(_service_epoch(seconds, now) + offset)

        points.append({
            "station_id": station_id,
            "name": name,
            "platform": platform_labels.get(stop_id),
            "time": when,
        })

    return points


def build_passing_index(trip_offsets, now):
    """Notable trains that run through stations without stopping.

    The realtime feed omits stops a train only passes, so this merges the
    static passing timetable with each live trip's estimated offset. Only
    rare sets (XPT, Xplorer, engineering vehicles, empty trains, ...) are
    included, otherwise every express would flood the list.
    """
    if not trip_passes or not trip_offsets:
        return {}

    by_station = defaultdict(dict)
    window_end = now + PASSING_WINDOW_SECONDS

    for trip_id, (offset, vehicle_id) in trip_offsets.items():
        rows = trip_passes.get(trip_id)
        if not rows:
            continue

        trip_info = trip_lookup.get(trip_id, {})
        route_id = trip_info.get("route_id")
        route_info = route_lookup.get(route_id, {})
        category = trip_info.get("vehicle_category_id")
        details = get_train_details(category)
        service_type = _service_type(trip_info)
        calling = None

        for station_id, stop_id, arrival, departure in rows:
            if trip_id in by_station.get(station_id, {}):
                continue

            base = departure if departure is not None and departure >= 0 else arrival
            if base is None or base < 0:
                continue

            when = _service_epoch(base, now) + offset
            if when < now - 60 or when > window_end:
                continue

            if calling is None:
                calling = _trip_calling_points(trip_id, now, offset)
            origin = calling[0]["name"] if calling else None
            terminus = calling[-1]["name"] if calling else None
            headsign = (trip_info.get("trip_headsign") or "").strip()
            destination = (
                terminus
                if (not headsign or headsign.lower() in SPECIAL_HEADSIGNS)
                else headsign
            )

            by_station[station_id][trip_id] = {
                "trip_id": trip_id,
                "vehicle_id": vehicle_id,
                "route_id": route_id,
                "route_name": (
                    route_info.get("route_short_name")
                    or service_type
                    or route_info.get("route_long_name")
                    or route_id
                ),
                "route_long_name": route_info.get("route_long_name"),
                "route_color": _hex_colour(route_info.get("route_color")),
                "route_text_color": _hex_colour(route_info.get("route_text_color")),
                "destination": destination,
                "terminus": terminus,
                "origin": origin,
                "platform": platform_labels.get(stop_id),
                "time": int(when),
                "delay_seconds": offset,
                "vehicle_category_id": category,
                "category_name": _category_name(category),
                "set_name": details["set_name"],
                "carriages": details["carriages"],
                "service_type": service_type,
                "passing": True,
                "calling_points": calling,
            }

    return {
        station_id: sorted(items.values(), key=lambda item: item["time"])
        for station_id, items in by_station.items()
    }


def build_arrivals_index():
    """Return (station id -> upcoming stops, trip id -> live offset)."""
    from google.transit import gtfs_realtime_pb2

    skipped = gtfs_realtime_pb2.TripUpdate.StopTimeUpdate.SKIPPED
    cancelled_code = gtfs_realtime_pb2.TripDescriptor.CANCELED

    feed = _fetch_gtfs_rt(TRIP_UPDATES_URL)
    by_station = defaultdict(list)
    trip_offsets = {}
    now = int(time.time())

    for entity in feed.entity:
        if not entity.HasField("trip_update"):
            continue

        tu = entity.trip_update
        updates = list(tu.stop_time_update)

        trip_id = tu.trip.trip_id or None
        cancelled = tu.trip.schedule_relationship == cancelled_code
        vehicle_id = tu.vehicle.id if tu.HasField("vehicle") and tu.vehicle.id else None

        # Register the trip even when the feed has no stop updates: non-revenue
        # and engineering moves often carry none, but we can still show their
        # scheduled passes from the timetable.
        if trip_id and not cancelled:
            trip_offsets[trip_id] = (_trip_offset(trip_id, updates, now), vehicle_id)

        if not updates:
            continue

        trip_info = trip_lookup.get(trip_id, {})
        route_id = tu.trip.route_id or trip_info.get("route_id")
        route_info = route_lookup.get(route_id, {})
        category = trip_info.get("vehicle_category_id")
        details = get_train_details(category)

        last_station_id = stop_to_station.get(updates[-1].stop_id)
        destination = trip_info.get("trip_headsign") or (
            station_lookup.get(last_station_id, {}).get("name")
        )

        for index, stu in enumerate(updates):
            if stu.schedule_relationship == skipped:
                continue

            station_id = stop_to_station.get(stu.stop_id)
            if not station_id:
                continue

            arrival = stu.arrival if stu.HasField("arrival") else None
            departure = stu.departure if stu.HasField("departure") else None

            delay = None
            for event in (departure, arrival):
                if event is not None and event.HasField("delay"):
                    delay = int(event.delay)
                    break

            arrival_time = arrival.time if arrival is not None and arrival.time else None
            departure_time = departure.time if departure is not None and departure.time else None
            when = departure_time or arrival_time

            if when is None and delay is not None:
                # Transport for NSW frequently sends only a delay, with no
                # absolute time. Rebuild the timestamp from the timetable so
                # suburban services are not silently dropped.
                scheduled_arrival, scheduled_departure = _scheduled_seconds(
                    trip_id, stu.stop_id
                )
                base = (
                    scheduled_departure if scheduled_departure is not None
                    else scheduled_arrival
                )
                if base is not None:
                    when = _service_epoch(base, now) + delay
                    if arrival_time is None and scheduled_arrival is not None:
                        arrival_time = _service_epoch(scheduled_arrival, now) + delay
                    if departure_time is None and scheduled_departure is not None:
                        departure_time = _service_epoch(scheduled_departure, now) + delay

            if when is None:
                continue

            by_station[station_id].append({
                "trip_id": trip_id,
                "vehicle_id": vehicle_id,
                "route_id": route_id,
                "route_name": (
                    route_info.get("route_short_name")
                    or route_info.get("route_long_name")
                    or route_id
                ),
                "route_long_name": route_info.get("route_long_name"),
                "route_color": _hex_colour(route_info.get("route_color")),
                "route_text_color": _hex_colour(route_info.get("route_text_color")),
                "destination": destination,
                "platform": platform_labels.get(stu.stop_id),
                "arrival_time": arrival_time,
                "departure_time": departure_time,
                "time": int(when),
                "delay_seconds": delay,
                "vehicle_category_id": category,
                "category_name": _category_name(category),
                "set_name": details["set_name"],
                "carriages": details["carriages"],
                "service_type": _service_type(trip_info),
                "cancelled": cancelled,
                "terminates": index == len(updates) - 1 and len(updates) > 1,
            })

    for items in by_station.values():
        items.sort(key=lambda item: item["time"])

    return dict(by_station), build_passing_index(trip_offsets, now)


_arrivals_state = {
    "fetched_at": 0,
    "by_station": {},
    "passing_by_station": {},
    "error": None,
    "updated_at": None,
}
_arrivals_lock = threading.Lock()


def get_arrivals_state():
    if time.time() - _arrivals_state["fetched_at"] < STATION_REFRESH_SECONDS:
        return _arrivals_state

    with _arrivals_lock:
        if time.time() - _arrivals_state["fetched_at"] < STATION_REFRESH_SECONDS:
            return _arrivals_state

        # Stamp first so a failing feed is not hammered on every request.
        _arrivals_state["fetched_at"] = time.time()
        try:
            index, passing = build_arrivals_index()
            _arrivals_state["by_station"] = index
            _arrivals_state["passing_by_station"] = passing
            _arrivals_state["error"] = None
            _arrivals_state["updated_at"] = int(time.time())
        except Exception as exc:
            # Keep serving the last good data, but report the problem.
            _arrivals_state["error"] = f"Trip updates unavailable: {exc}"

    return _arrivals_state


def _translated(text):
    translations = list(text.translation) if text is not None else []
    if not translations:
        return None
    for item in translations:
        if (item.language or "").lower().startswith("en"):
            return item.text
    return translations[0].text


def _enum_label(enum_type, value):
    try:
        return enum_type.Name(value).replace("_", " ").capitalize()
    except Exception:
        return None


def build_alerts():
    from google.transit import gtfs_realtime_pb2

    feed = _fetch_gtfs_rt(ALERTS_URL)
    now = int(time.time())
    alerts = []

    for entity in feed.entity:
        if not entity.HasField("alert"):
            continue

        alert = entity.alert

        periods = []
        for period in alert.active_period:
            start = int(period.start) if period.HasField("start") and period.start else None
            end = int(period.end) if period.HasField("end") and period.end else None
            periods.append((start, end))

        if periods:
            active = any(
                (start is None or start <= now) and (end is None or now <= end)
                for start, end in periods
            )
            upcoming_starts = [
                start for start, _ in periods
                if start is not None and now < start <= now + UPCOMING_ALERT_WINDOW
            ]
            if not active and not upcoming_starts:
                continue
            starts_at = (
                min((s for s, _ in periods if s is not None and s <= now), default=None)
                if active else min(upcoming_starts)
            )
            ends_candidates = [e for _, e in periods if e is not None and e >= now]
            ends_at = min(ends_candidates) if ends_candidates else None
        else:
            active = True
            starts_at = None
            ends_at = None

        stop_ids = set()
        line_route_ids = set()
        for informed in alert.informed_entity:
            if informed.stop_id:
                stop_ids.add(informed.stop_id)
            elif informed.route_id:
                line_route_ids.add(informed.route_id)

        header = _translated(alert.header_text) if alert.HasField("header_text") else None
        description = (
            _translated(alert.description_text)
            if alert.HasField("description_text") else None
        )
        url = _translated(alert.url) if alert.HasField("url") else None

        alerts.append({
            "id": entity.id,
            "header": header,
            "description": description,
            "url": url if url and re.match(r"https?://", url) else None,
            "cause": _enum_label(gtfs_realtime_pb2.Alert.Cause, alert.cause),
            "effect": _enum_label(gtfs_realtime_pb2.Alert.Effect, alert.effect),
            "active": active,
            "starts_at": starts_at,
            "ends_at": ends_at,
            "_stop_ids": stop_ids,
            "_route_ids": line_route_ids,
            "_text": f"{header or ''}\n{description or ''}",
        })

    return alerts


_alerts_state = {"fetched_at": 0, "alerts": [], "error": None, "updated_at": None}
_alerts_lock = threading.Lock()


def get_alerts_state():
    if time.time() - _alerts_state["fetched_at"] < ALERT_REFRESH_SECONDS:
        return _alerts_state

    with _alerts_lock:
        if time.time() - _alerts_state["fetched_at"] < ALERT_REFRESH_SECONDS:
            return _alerts_state

        _alerts_state["fetched_at"] = time.time()
        try:
            _alerts_state["alerts"] = build_alerts()
            _alerts_state["error"] = None
            _alerts_state["updated_at"] = int(time.time())
        except Exception as exc:
            _alerts_state["error"] = f"Alerts unavailable: {exc}"

    return _alerts_state


def lines_for_station(station_id):
    seen = {}
    for route_id in sorted(station_routes.get(station_id, ())):
        route = route_lookup.get(route_id) or {}
        short = (route.get("route_short_name") or "").strip()
        long_name = (route.get("route_long_name") or "").strip()
        if (short or route_id).upper().startswith("RTTA_"):
            continue  # internal non-timetabled route codes
        key = short or route_id
        if key in seen:
            continue
        seen[key] = {
            "short_name": key,
            "long_name": long_name or None,
            "color": _hex_colour(route.get("route_color")),
            "text_color": _hex_colour(route.get("route_text_color")),
        }
    return sorted(seen.values(), key=lambda line: line["short_name"])


def alerts_for_station(station, alerts):
    """Match alerts to a station.

    station  - the alert names one of this station's stops or platforms
    mentioned - the alert text names the station (some alerts carry no stop ids)
    line     - the alert applies to a line that serves the station
    """
    station_id = station["id"]
    stop_ids = {station_id} | {p["stop_id"] for p in station["platforms"]}
    route_keys = set(station_routes.get(station_id, ()))
    route_keys |= {
        (route_lookup.get(route_id) or {}).get("route_short_name")
        for route_id in list(route_keys)
    }
    route_keys.discard(None)

    name_pattern = (
        re.compile(r"\b" + re.escape(station["name"]) + r"\b", re.I)
        if station["name"] else None
    )

    matched = []
    for alert in alerts:
        if alert["_stop_ids"] & stop_ids:
            scope = "station"
        elif name_pattern and name_pattern.search(alert["_text"]):
            scope = "mentioned"
        elif alert["_route_ids"] & route_keys:
            scope = "line"
        else:
            continue

        matched.append({
            **{k: v for k, v in alert.items() if not k.startswith("_")},
            "scope": scope,
        })

    scope_order = {"station": 0, "mentioned": 1, "line": 2}
    matched.sort(key=lambda a: (
        not a["active"], scope_order[a["scope"]], a["starts_at"] or 0
    ))
    return matched


def _stations_unavailable():
    ensure_static_loaded_async()

    if station_lookup:
        return None

    if not API_KEY:
        message = "Station information needs NSW_OPEN_DATA_API_KEY to be set."
    else:
        message = static_error or "Station data is still loading. Try again in a moment."

    return jsonify({"status": "loading", "message": message}), 503


def _station_amenities(station_id):
    if not STATION_AMENITIES_JSON.is_file():
        return {}
    try:
        with STATION_AMENITIES_JSON.open(encoding="utf-8") as file:
            data = json.load(file)
        item = data.get(station_id, {}) if isinstance(data, dict) else {}
        return item if isinstance(item, dict) else {}
    except (OSError, ValueError) as exc:
        print(f"Station amenities unavailable: {exc}")
        return {}


def _corridor_features():
    features = []

    def depot(name, longitude, latitude, width=0.0014, height=0.001):
        features.append({
            "type": "Feature",
            "properties": {
                "id": re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"),
                "name": name,
                "kind": "maintenance_centre",
                "approximate": True,
            },
            "geometry": {
                "type": "Polygon",
                "coordinates": [[
                    [longitude - width, latitude - height],
                    [longitude + width, latitude - height],
                    [longitude + width, latitude + height],
                    [longitude - width, latitude + height],
                    [longitude - width, latitude - height],
                ]],
            },
        })

    depot("Flemington Maintenance Centre", 151.072, -33.858, 0.003, 0.002)
    depot("Enfield Yard", 151.083, -33.889, 0.003, 0.002)
    depot("Auburn Maintenance Centre", 151.034, -33.849, 0.002, 0.0015)
    depot("Mortdale Maintenance Centre", 151.072, -33.967, 0.002, 0.0015)
    depot("Hornsby Maintenance Centre", 151.103, -33.704, 0.002, 0.0015)
    depot("Eveleigh Railway Workshops", 151.195, -33.891, 0.002, 0.0015)
    features.append({
        "type": "Feature",
        "properties": {
            "id": "fmc-enfield-sydenham-port-botany",
            "name": "Approximate FMC – Enfield – Sydenham – Port Botany freight corridor",
            "kind": "predicted_freight_route",
            "approximate": True,
            "style": "dashed",
        },
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [151.072, -33.858],
                [151.083, -33.889],
                [151.127, -33.91],
                [151.167, -33.913],
                [151.205, -33.95],
            ],
        },
    })

    if LEVEL_CROSSINGS_GEOJSON.is_file():
        try:
            with LEVEL_CROSSINGS_GEOJSON.open(encoding="utf-8") as file:
                crossing_data = json.load(file)
            if crossing_data.get("type") == "FeatureCollection":
                for feature in crossing_data.get("features", []):
                    if not isinstance(feature, dict):
                        continue
                    properties = feature.get("properties") or {}
                    properties["kind"] = "level_crossing"
                    feature["properties"] = properties
                    features.append(feature)
        except (OSError, ValueError, AttributeError) as exc:
            print(f"Level crossing inventory unavailable: {exc}")

    return features


def _history_rows(sql, params, limit):
    _ensure_history()
    with _history_connect() as conn:
        rows = conn.execute(
            sql + " ORDER BY seen_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    result = []
    for row in reversed(rows):
        try:
            item = json.loads(row["payload"])
        except (TypeError, ValueError):
            continue
        item["history_at"] = row["seen_at"]
        result.append(item)
    return result


# ---------------------------------------------------------------------------
# Visit analytics (privacy-friendly, first party)
#
# A page view is counted when someone loads the app. Each visitor gets a short
# salted hash of their IP + user agent; raw addresses are never stored. The
# totals are exposed publicly through /api/stats so the README badge and the
# site footer can display a live count.
# ---------------------------------------------------------------------------

_analytics_lock = threading.Lock()
_analytics_ready = False
_visitor_salt = None


def _analytics_connect():
    conn = sqlite3.connect(ANALYTICS_DB, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _ensure_analytics():
    global _analytics_ready, _visitor_salt
    if _analytics_ready:
        return
    with _analytics_lock:
        if _analytics_ready:
            return
        ANALYTICS_DB.parent.mkdir(parents=True, exist_ok=True)
        conn = _analytics_connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS visitors (
                    visitor TEXT PRIMARY KEY,
                    first_seen INTEGER NOT NULL,
                    last_seen INTEGER NOT NULL,
                    visits INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS daily (
                    day TEXT PRIMARY KEY,
                    visits INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS daily_visitors (
                    day TEXT NOT NULL,
                    visitor TEXT NOT NULL,
                    PRIMARY KEY (day, visitor)
                );
                """
            )
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'visitor_salt'"
            ).fetchone()
            if row is None:
                _visitor_salt = secrets.token_hex(16)
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES('visitor_salt', ?)",
                    (_visitor_salt,),
                )
            else:
                _visitor_salt = row[0]
            conn.commit()
        finally:
            conn.close()
        _analytics_ready = True


def _client_ip():
    # Tailscale Funnel and other reverse proxies pass the real address here.
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.remote_addr or "unknown"


def _visitor_id():
    _ensure_analytics()
    user_agent = request.headers.get("User-Agent", "")
    raw = f"{_visitor_salt}|{_client_ip()}|{user_agent}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def record_visit():
    _ensure_analytics()
    now = int(time.time())
    day = datetime.fromtimestamp(now, LOCAL_TIMEZONE).strftime("%Y-%m-%d")
    visitor = _visitor_id()

    with _analytics_lock:
        conn = _analytics_connect()
        try:
            conn.execute(
                """
                INSERT INTO visitors(visitor, first_seen, last_seen, visits)
                VALUES(?, ?, ?, 1)
                ON CONFLICT(visitor) DO UPDATE SET
                    last_seen = excluded.last_seen,
                    visits = visitors.visits + 1
                """,
                (visitor, now, now),
            )
            conn.execute(
                """
                INSERT INTO daily(day, visits) VALUES(?, 1)
                ON CONFLICT(day) DO UPDATE SET visits = daily.visits + 1
                """,
                (day,),
            )
            conn.execute(
                "INSERT OR IGNORE INTO daily_visitors(day, visitor) VALUES(?, ?)",
                (day, visitor),
            )
            conn.commit()
        finally:
            conn.close()


def analytics_stats():
    _ensure_analytics()
    now = int(time.time())
    day = datetime.fromtimestamp(now, LOCAL_TIMEZONE).strftime("%Y-%m-%d")

    with _analytics_lock:
        conn = _analytics_connect()
        try:
            views = conn.execute(
                "SELECT COALESCE(SUM(visits), 0) FROM visitors"
            ).fetchone()[0]
            visitors = conn.execute(
                "SELECT COUNT(*) FROM visitors"
            ).fetchone()[0]
            first_seen = conn.execute(
                "SELECT MIN(first_seen) FROM visitors"
            ).fetchone()[0]
            today_row = conn.execute(
                "SELECT visits FROM daily WHERE day = ?", (day,)
            ).fetchone()
            today_views = today_row[0] if today_row else 0
            today_visitors = conn.execute(
                "SELECT COUNT(*) FROM daily_visitors WHERE day = ?", (day,)
            ).fetchone()[0]
        finally:
            conn.close()

    return {
        "views": int(views),
        "visitors": int(visitors),
        "today_views": int(today_views),
        "today_visitors": int(today_visitors),
        "tracking_since": (
            datetime.fromtimestamp(first_seen, LOCAL_TIMEZONE).isoformat()
            if first_seen else None
        ),
        "day": day,
    }


# ---------------------------------------------------------------------------
# Heritage and rare events
# ---------------------------------------------------------------------------

_events_lock = threading.Lock()
_events_ready = False


def _events_connect():
    conn = sqlite3.connect(EVENTS_DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _ensure_events():
    global _events_ready
    if _events_ready:
        return
    with _events_lock:
        if _events_ready:
            return
        EVENTS_DB.parent.mkdir(parents=True, exist_ok=True)
        conn = _events_connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    banner TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    url TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'event',
                    source TEXT,
                    image_url TEXT,
                    location TEXT,
                    date_text TEXT,
                    starts_at INTEGER,
                    ends_at INTEGER,
                    status TEXT NOT NULL DEFAULT 'draft',
                    ai INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    published_at INTEGER,
                    created_by TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_events_status
                    ON events(status, published_at);
                """
            )
            conn.commit()
        finally:
            conn.close()
        _events_ready = True


def _event_dict(row):
    if row is None:
        return None
    data = {key: row[key] for key in row.keys()}
    data["ai"] = bool(data.get("ai"))
    return data


def _get_event(event_id):
    _ensure_events()
    with _events_lock:
        conn = _events_connect()
        try:
            row = conn.execute(
                "SELECT * FROM events WHERE id = ?", (event_id,)
            ).fetchone()
        finally:
            conn.close()
    return _event_dict(row)


def _list_events(status=None, limit=50):
    _ensure_events()
    sql = "SELECT * FROM events"
    params = []
    if status:
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY COALESCE(published_at, created_at) DESC, id DESC LIMIT ?"
    params.append(limit)
    with _events_lock:
        conn = _events_connect()
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
    return [_event_dict(row) for row in rows]


def _create_event(fields, status="draft", created_by="admin"):
    _ensure_events()
    now = int(time.time())
    published_at = now if status == "published" else None

    def _stamp(value):
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    with _events_lock:
        conn = _events_connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO events(
                    title, banner, summary, url, category, source, image_url,
                    location, date_text, starts_at, ends_at, status, ai,
                    created_at, published_at, created_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fields["title"],
                    fields["banner"],
                    fields["summary"],
                    fields["url"],
                    fields.get("category", "event"),
                    fields.get("source"),
                    fields.get("image_url"),
                    fields.get("location"),
                    fields.get("date_text"),
                    _stamp(fields.get("starts_at")),
                    _stamp(fields.get("ends_at")),
                    status,
                    1 if fields.get("ai") else 0,
                    now,
                    published_at,
                    created_by,
                ),
            )
            conn.commit()
            event_id = cur.lastrowid
        finally:
            conn.close()
    return _get_event(event_id)


def _set_event_status(event_id, status):
    _ensure_events()
    published_at = int(time.time()) if status == "published" else None
    with _events_lock:
        conn = _events_connect()
        try:
            if status == "published":
                cur = conn.execute(
                    "UPDATE events SET status = ?, published_at = ? WHERE id = ?",
                    (status, published_at, event_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE events SET status = ? WHERE id = ?",
                    (status, event_id),
                )
            conn.commit()
            changed = cur.rowcount
        finally:
            conn.close()
    return _get_event(event_id) if changed else None


def _update_event(event_id, updates):
    _ensure_events()
    allowed = {"title", "banner", "summary", "category", "location", "date_text"}
    updates = {key: value for key, value in updates.items() if key in allowed}
    if not updates:
        return _get_event(event_id)
    assignments = ", ".join(f"{key} = ?" for key in updates)
    with _events_lock:
        conn = _events_connect()
        try:
            cur = conn.execute(
                f"UPDATE events SET {assignments} WHERE id = ?",
                (*updates.values(), event_id),
            )
            conn.commit()
            changed = cur.rowcount
        finally:
            conn.close()
    return _get_event(event_id) if changed else None


def _delete_event(event_id):
    _ensure_events()
    with _events_lock:
        conn = _events_connect()
        try:
            cur = conn.execute("DELETE FROM events WHERE id = ?", (event_id,))
            conn.commit()
            changed = cur.rowcount
        finally:
            conn.close()
    return bool(changed)


class _ArticleParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "form", "nav", "footer", "aside"}
    MAIN = {"article", "main"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.main_depth = 0
        self.in_title = False
        self.title_parts = []
        self.meta = {}
        self.all_parts = []
        self.main_parts = []
        self.image_url = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in self.SKIP:
            self.skip += 1
        if tag in self.MAIN:
            if self.main_depth == 0:
                self.main_parts = []
            self.main_depth += 1
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            if name in ("description", "og:description", "twitter:description", "og:title"):
                self.meta[name] = attrs.get("content", "")
            if name in ("og:image", "twitter:image") and attrs.get("content"):
                self.image_url = attrs["content"]

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag in self.MAIN and self.main_depth:
            self.main_depth -= 1
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_title:
            self.title_parts.append(data)
            return
        text = " ".join(data.split())
        if text:
            self.all_parts.append(text)
            if self.main_depth:
                self.main_parts.append(text)


def _validate_fetch_url(url):
    if not url or len(url) > 2048:
        raise ValueError("Enter a valid http or https link.")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Only http and https links are supported.")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError("That link has an invalid port.") from exc
    try:
        infos = socket.getaddrinfo(
            parsed.hostname, port, type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve {parsed.hostname}.") from exc
    for info in infos:
        raw = info[4][0].split("%")[0]
        address = ipaddress.ip_address(raw)
        if (address.is_private or address.is_loopback or address.is_link_local
                or address.is_multicast or address.is_reserved
                or address.is_unspecified):
            raise ValueError("Private and local addresses are not allowed.")
    return parsed


def _fetch_article(url):
    _validate_fetch_url(url)
    try:
        response = requests.get(
            url,
            headers={
                "User-Agent": (
                    f"Mozilla/5.0 (compatible; OpenRailsNSW/{APP_VERSION}; "
                    "+https://github.com/tx-bers/OpenRailsNSW)"
                )
            },
            timeout=25,
            stream=True,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        raise ValueError(f"Could not fetch that link: {exc}") from exc

    _validate_fetch_url(response.url)

    chunks = []
    total = 0
    for chunk in response.iter_content(65536):
        total += len(chunk)
        if total > ARTICLE_MAX_BYTES:
            break
        chunks.append(chunk)

    raw = b"".join(chunks)
    encoding = response.encoding or "utf-8"
    try:
        page = raw.decode(encoding, errors="replace")
    except LookupError:
        page = raw.decode("utf-8", errors="replace")

    parser = _ArticleParser()
    parser.feed(page)
    main_text = "\n".join(parser.main_parts)
    all_text = "\n".join(parser.all_parts)
    text = main_text if len(main_text) > 400 else all_text

    lines = []
    seen = set()
    for line in text.splitlines():
        line = " ".join(line.split())
        if len(line) < 3 or line in seen:
            continue
        seen.add(line)
        lines.append(line)
    text = "\n".join(lines)[:ARTICLE_MAX_CHARS]

    if not text:
        raise ValueError("That page did not contain readable text.")

    title = " ".join(parser.title_parts).strip()
    description = (
        parser.meta.get("og:description")
        or parser.meta.get("description")
        or parser.meta.get("twitter:description")
        or ""
    )
    return {
        "url": response.url,
        "title": title,
        "description": description,
        "text": text,
        "image_url": parser.image_url,
        "source": urlparse(response.url).netloc.replace("www.", ""),
    }


def _json_object(text):
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _ollama_summary(prompt):
    response = requests.post(
        f"{OLLAMA_URL}/api/generate",
        json={
            "model": OLLAMA_MODEL,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {"num_predict": 260, "temperature": 0.3},
        },
        timeout=90,
    )
    response.raise_for_status()
    return response.json().get("response", "")


def _gemini_summary(prompt):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    model = os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest").strip()
    response = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        params={"key": key},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "response_mime_type": "application/json",
                "temperature": 0.3,
                "maxOutputTokens": 500,
            },
        },
        timeout=45,
    )
    if response.status_code != 200:
        return None
    try:
        return response.json()["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError):
        return None


def _openai_summary(base_url, key, model, prompt):
    if not key:
        return None
    response = requests.post(
        base_url.rstrip("/") + "/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.3,
            "max_tokens": 500,
        },
        timeout=45,
    )
    if response.status_code != 200:
        return None
    try:
        return response.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return None


def _provider_error(response):
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = error.get("message")
        elif isinstance(error, str):
            message = error
        else:
            message = None
        message = message or data.get("message")
        if message:
            return str(message)[:300]
    return None


def _test_ai_provider(provider, model, key, base_url):
    """Make one tiny request with a visitor-supplied AI key.

    The key is used for this request only. Nothing is written to disk or logs.
    """
    provider = str(provider or "").strip().lower()
    model = _clean(model, 120)
    key = str(key or "").strip()
    if provider not in ("openai", "gemini", "openrouter", "custom"):
        raise ValueError("Choose a supported AI provider.")
    if not model:
        raise ValueError("A model name is required.")
    if not AI_KEY_PATTERN.fullmatch(key):
        raise ValueError("That does not look like a valid API key.")

    if provider == "custom":
        base_url = str(base_url or "").strip().rstrip("/")
        if base_url.endswith("/chat/completions"):
            base_url = base_url[: -len("/chat/completions")]
        if not base_url:
            raise ValueError("A custom endpoint is required.")
        _validate_fetch_url(base_url + "/chat/completions")
    else:
        base_url = AI_PROVIDER_ENDPOINTS[provider]

    label = {
        "openai": "OpenAI",
        "gemini": "Gemini",
        "openrouter": "OpenRouter",
        "custom": "the custom provider",
    }[provider]

    try:
        if provider == "gemini":
            response = requests.post(
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{quote(model, safe='')}:generateContent",
                params={"key": key},
                json={
                    "contents": [
                        {"parts": [{"text": "Reply with the single word OK."}]}
                    ],
                    "generationConfig": {
                        "maxOutputTokens": 5,
                        "temperature": 0,
                    },
                },
                timeout=25,
            )
        else:
            response = requests.post(
                base_url + "/chat/completions",
                headers={
                    "Authorization": f"Bearer {key}",
                    "User-Agent": f"OpenRailsNSW/{APP_VERSION}",
                },
                json={
                    "model": model,
                    "messages": [
                        {"role": "user", "content": "Reply with the single word OK."}
                    ],
                    "max_tokens": 5,
                    "temperature": 0,
                },
                timeout=25,
            )
    except requests.RequestException as exc:
        return jsonify({
            "ok": False,
            "message": f"Could not reach {label}: {exc}",
        }), 502

    if response.status_code == 200:
        return jsonify({
            "ok": True,
            "message": f"{label} accepted the key and model '{model}'.",
            "status": 200,
        })

    detail = _provider_error(response)
    message = {
        401: f"{label} rejected the key (401 Unauthorised).",
        403: f"{label} refused access (403 Forbidden).",
        404: f"{label} could not find the model '{model}' (404).",
        429: f"The key works, but {label} is rate-limiting requests (429).",
    }.get(response.status_code)
    if not message:
        message = f"{label} returned HTTP {response.status_code}."
    if detail and response.status_code not in (401, 403, 429):
        message += " " + detail
    return jsonify({
        "ok": False,
        "message": message,
        "status": response.status_code,
    })


def _clean(value, limit):
    return " ".join(str(value or "").split())[:limit].strip()


_NOTABLE_TRAINS = (
    (r"\bV sets?\b", "V set"),
    (r"\bS sets?\b", "S set"),
    (r"\bK sets?\b", "K set"),
    (r"\bC sets?\b", "C set"),
    (r"\bRed Rattler\b", "Red Rattler"),
    (r"\bBlue Goose\b", "Blue Goose"),
    (r"\bsteam locomotives?\b", "steam locomotive"),
    (r"\bheritage electric trains?\b", "heritage electric trains"),
)


def _notable_trains(text):
    found = []
    for pattern, label in _NOTABLE_TRAINS:
        if re.search(pattern, text, re.I) and label not in found:
            found.append(label)
    if "V set" in found and "Blue Goose" in found:
        found.remove("V set")
        found[found.index("Blue Goose")] = "V set 'Blue Goose'"
    elif "Blue Goose" in found:
        found[found.index("Blue Goose")] = "V set 'Blue Goose'"
    if (
        re.search(
            r"V set[^.]{0,80}since (its )?retirement"
            r"|since (its )?retirement[^.]{0,80}V set",
            text,
            re.I,
        )
        and "V set 'Blue Goose'" in found
    ):
        found[found.index("V set 'Blue Goose'")] = (
            "V set 'Blue Goose' first run since retirement"
        )
    return found


def _normalise_event(data, article, ai):
    def mention_key(label):
        return label.split("'")[0].strip().lower()

    title = (
        _clean(data.get("title"), 120)
        or _clean(article.get("title"), 120)
        or "Rail event"
    )
    title = re.sub(
        r"\s*[|–—]\s*Transport for NSW.*$", "", title, flags=re.I
    ).strip()
    summary = (
        _clean(data.get("summary"), 600)
        or _clean(article.get("description"), 600)
        or _clean(article.get("text"), 320)
    )
    banner = _clean(data.get("banner"), EVENT_TEXT_LIMIT)
    if not banner:
        banner = f"{title}. {summary}"[:EVENT_TEXT_LIMIT].strip()

    # Small local models often miss the most interesting detail. If the article
    # names heritage trains, guarantee they appear in the banner and summary.
    notable = _notable_trains(article.get("text", ""))
    if notable and not all(
        mention_key(item) in banner.lower() for item in notable
    ):
        parts = [title, ", ".join(notable)]
        date_text = _clean(data.get("date_text"), 120)
        location = _clean(data.get("location"), 120)
        if date_text:
            parts.append(date_text)
        if location:
            parts.append(location)
        banner = " · ".join(parts)[:EVENT_TEXT_LIMIT].strip()

    missing = [
        item for item in notable
        if mention_key(item) not in summary.lower()
    ]
    if missing:
        summary = (
            summary.rstrip() + " Heritage trains include " + ", ".join(missing) + "."
        )[:600]

    category = _clean(data.get("category"), 20).lower()
    if category not in ("heritage", "rare", "event"):
        category = "heritage"
    if category == "event" and (
        notable
        or re.search(
            r"heritage|centenary|anniversary|vintage train|rail history",
            article.get("text", ""),
            re.I,
        )
    ):
        category = "heritage"
    return {
        "title": title,
        "banner": banner,
        "summary": summary,
        "url": article["url"],
        "category": category,
        "source": article.get("source"),
        "image_url": article.get("image_url"),
        "location": _clean(data.get("location"), 120),
        "date_text": _clean(data.get("date_text"), 120),
        "ai": ai,
    }


def _summarise_article(article):
    prompt = f"""You write short notices for a live Sydney train map.

Summarise the article below for a heritage or rare-train event. Reply with strict JSON only:
{{"title": "...", "banner": "...", "summary": "...", "category": "heritage|rare|event", "location": "...", "date_text": "..."}}

Rules:
- "title": clear event title, max 80 characters. Remove any site-name suffix.
- "banner": one scrolling-banner line, max 140 characters. Start with the event name, then the most interesting detail (named heritage/rare trains, dates, location).
- "summary": two sentences, max 70 words. Include what, when and where.
- If the article names specific trains or fleet types (for example V set, S set, steam locomotive, Red Rattler), include those names.
- "location" and "date_text": copy facts from the article, or null.
- Use only facts in the article. Do not invent train types, dates or locations.
- If it is not a heritage or rare rail event, still summarise it and use category "event".

Article title: {article.get('title', '')}
Article description: {article.get('description', '')}
Article URL: {article.get('url', '')}

Article text:
{article.get('text', '')}
"""

    providers = [
        ("local", lambda: _ollama_summary(prompt)),
        ("gemini", lambda: _gemini_summary(prompt)),
        (
            "groq",
            lambda: _openai_summary(
                "https://api.groq.com/openai/v1",
                os.getenv("GROQ_API_KEY", "").strip(),
                os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip(),
                prompt,
            ),
        ),
        (
            "openrouter",
            lambda: _openai_summary(
                "https://openrouter.ai/api/v1",
                os.getenv("OPENROUTER_API_KEY", "").strip(),
                os.getenv(
                    "OPENROUTER_MODEL",
                    "meta-llama/llama-3.3-70b-instruct:free",
                ).strip(),
                prompt,
            ),
        ),
    ]

    for name, call in providers:
        try:
            raw = call()
        except Exception as exc:
            print(f"Event summary provider {name} failed: {exc}")
            continue
        data = _json_object(raw)
        if data and (data.get("title") or data.get("summary")):
            print(f"Event summary generated with {name}")
            return _normalise_event(data, article, ai=True)

    print("Event summary fell back to page metadata")
    return _normalise_event({}, article, ai=False)


def _admin_required():
    if not EVENTS_ADMIN_TOKEN:
        return jsonify({
            "status": "unavailable",
            "message": "Event admin is not configured. Set EVENTS_ADMIN_TOKEN in .env.",
        }), 503
    # Admin routes are for the Telegram bot, which runs on this host. Refuse
    # anything that arrived through the public Funnel proxy or another network
    # interface, even if it somehow has the token.
    proxy_headers = ("X-Forwarded-For", "X-Real-IP", "Forwarded")
    if any(request.headers.get(name, "").strip() for name in proxy_headers):
        return jsonify({
            "status": "forbidden",
            "message": "Event admin is only available from the server. Use the Telegram bot.",
        }), 403
    if (request.remote_addr or "") not in ("127.0.0.1", "::1"):
        return jsonify({
            "status": "forbidden",
            "message": "Event admin is only available from the server. Use the Telegram bot.",
        }), 403
    supplied = request.headers.get("X-Admin-Token", "").strip()
    if not supplied:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
    if not secrets.compare_digest(supplied, EVENTS_ADMIN_TOKEN):
        return jsonify({
            "status": "unauthorised",
            "message": "A valid admin token is required.",
        }), 401
    return None


_key_test_hits = {}
_key_test_lock = threading.Lock()


def _key_test_allowed(ip):
    now = time.time()
    with _key_test_lock:
        hits = [
            stamp for stamp in _key_test_hits.get(ip, [])
            if now - stamp < KEY_TEST_WINDOW
        ]
        if len(hits) >= KEY_TEST_MAX:
            _key_test_hits[ip] = hits
            return False
        hits.append(now)
        _key_test_hits[ip] = hits
        return True


_ai_test_hits = {}
_ai_test_lock = threading.Lock()


def _ai_test_allowed(ip):
    now = time.time()
    with _ai_test_lock:
        hits = [
            stamp for stamp in _ai_test_hits.get(ip, [])
            if now - stamp < AI_TEST_WINDOW
        ]
        if len(hits) >= AI_TEST_MAX:
            _ai_test_hits[ip] = hits
            return False
        hits.append(now)
        _ai_test_hits[ip] = hits
        return True


_ai_ask_hits = {}
_ai_ask_lock = threading.Lock()


def _ai_ask_allowed(ip):
    now = time.time()
    with _ai_ask_lock:
        hits = [
            stamp for stamp in _ai_ask_hits.get(ip, [])
            if now - stamp < AI_ASK_WINDOW
        ]
        if len(hits) >= AI_ASK_MAX:
            _ai_ask_hits[ip] = hits
            return False
        hits.append(now)
        _ai_ask_hits[ip] = hits
        return True


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.before_request
def _count_page_view():
    if request.method == "GET" and request.path in ("/", "/index.html"):
        try:
            record_visit()
        except Exception as exc:
            print(f"Visit analytics unavailable: {exc}")


@app.get("/")
def index():
    return send_from_directory("static", "index.html")


@app.get("/settings")
def settings_page():
    return send_from_directory("static", "settings.html")


@app.get("/api/vehicles")
def vehicles():
    data = get_vehicle_data()
    return jsonify({**data, "refresh_seconds": REFRESH_SECONDS})


@app.get("/api/journey")
def journey():
    """Route geometry and endpoints for a tracked trip."""
    ensure_static_loaded_async()

    trip_id = str(request.args.get("trip_id") or "").strip()[:200]
    if not trip_id:
        return jsonify({"status": "bad_request", "message": "trip_id is required."}), 400

    trip_info = trip_lookup.get(trip_id)
    if not trip_info:
        if not trip_lookup:
            return jsonify({
                "status": "loading",
                "message": static_error or "Timetable data is still loading.",
            }), 503
        return jsonify({
            "status": "not_found",
            "message": "That trip is not in the current timetable.",
        }), 404

    route_id = trip_info.get("route_id")
    route_info = route_lookup.get(route_id, {})
    agency_id = route_info.get("agency_id")
    origin, final_destination = _trip_endpoints(trip_id)
    shape_id = trip_info.get("shape_id")
    origin_point, destination_point = _trip_endpoint_points(trip_id)
    points = _shape_slice(shape_id, origin_point, destination_point)
    geometry = "shape" if points else "stops"
    if not points:
        points = _trip_stop_points(trip_id)

    response = jsonify({
        "status": "ok",
        "trip_id": trip_id,
        "shape_id": shape_id,
        "geometry": geometry,
        "route_id": route_id,
        "route_name": (
            route_info.get("route_short_name")
            or route_info.get("route_long_name")
            or route_id
        ),
        "route_long_name": route_info.get("route_long_name"),
        "route_color": _hex_colour(route_info.get("route_color")),
        "agency_name": agency_lookup.get(agency_id) or agency_id,
        "origin": origin,
        "destination": final_destination or trip_info.get("trip_headsign"),
        "headsign": trip_info.get("trip_headsign"),
        "points": points,
    })
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


@app.get("/api/status")
def status():
    data = get_vehicle_data()
    return jsonify({
        "status": data["status"],
        "message": data["message"],
        "updated_at": data["updated_at"],
        "active_source": data.get("active_source"),
        "feed_configured": bool(FEED_URL or API_KEY),
        "fallback_configured": bool(BACKUP_API_KEY or FALLBACK_TRACKER_URL),
        "stations_loaded": bool(station_lookup),
        "version": APP_VERSION,
        "refresh_seconds": REFRESH_SECONDS
    })


@app.get("/api/stats")
def stats():
    data = analytics_stats()
    data["version"] = APP_VERSION
    data["name"] = "OpenRailsNSW"
    response = jsonify(data)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/stats/badge")
def stats_badge():
    data = analytics_stats()
    metric = request.args.get("metric", "visitors")

    if metric == "views":
        label, value = "website views", data["views"]
    elif metric == "today":
        label, value = "visitors today", data["today_visitors"]
    else:
        label, value = "website visitors", data["visitors"]

    response = jsonify({
        "schemaVersion": 1,
        "label": label,
        "message": f"{value:,}",
        "color": "2ea44f" if value else "9e9e9e",
        "cacheSeconds": 300,
    })
    response.headers["Cache-Control"] = "public, max-age=300"
    return response


@app.get("/api/events")
def events():
    now = int(time.time())
    items = [
        event for event in _list_events("published", limit=20)
        if not event.get("ends_at") or event["ends_at"] >= now - 3600
    ]
    public = [
        {
            key: event[key]
            for key in (
                "id", "title", "banner", "summary", "url", "category",
                "source", "image_url", "location", "date_text",
                "published_at", "starts_at", "ends_at",
            )
        }
        for event in items[:10]
    ]
    response = jsonify({
        "events": public,
        "count": len(public),
        "server_time": now,
    })
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/events/admin")
def events_admin():
    denied = _admin_required()
    if denied:
        return denied
    items = _list_events(limit=100)
    response = jsonify({"events": items, "count": len(items)})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/events/draft")
def event_draft():
    denied = _admin_required()
    if denied:
        return denied

    payload = request.get_json(silent=True) or {}
    url = str(payload.get("url") or "").strip()
    if not url:
        return jsonify({
            "status": "error",
            "message": "A link is required.",
        }), 400

    try:
        article = _fetch_article(url)
        fields = _summarise_article(article)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception as exc:
        print(f"Event draft failed: {exc}")
        return jsonify({
            "status": "error",
            "message": "Could not summarise that link.",
        }), 502

    event = _create_event(fields, status="draft", created_by="admin")
    return jsonify({"event": event}), 201


@app.post("/api/events")
def event_create():
    denied = _admin_required()
    if denied:
        return denied

    payload = request.get_json(silent=True) or {}
    title = _clean(payload.get("title"), 120)
    summary = _clean(payload.get("summary"), 600)
    url = str(payload.get("url") or "").strip()
    if not title or not summary or not url:
        return jsonify({
            "status": "error",
            "message": "title, summary and url are required.",
        }), 400
    try:
        _validate_fetch_url(url)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    banner = _clean(payload.get("banner"), EVENT_TEXT_LIMIT)
    fields = {
        "title": title,
        "banner": banner or f"{title}. {summary}"[:EVENT_TEXT_LIMIT],
        "summary": summary,
        "url": url,
        "category": _clean(payload.get("category"), 20).lower() or "event",
        "source": _clean(payload.get("source"), 120),
        "image_url": payload.get("image_url"),
        "location": _clean(payload.get("location"), 120),
        "date_text": _clean(payload.get("date_text"), 120),
        "starts_at": payload.get("starts_at"),
        "ends_at": payload.get("ends_at"),
        "ai": bool(payload.get("ai")),
    }
    status = "published" if payload.get("status") == "published" else "draft"
    event = _create_event(fields, status=status, created_by="manual")
    return jsonify({"event": event}), 201


@app.post("/api/events/<int:event_id>/publish")
def event_publish(event_id):
    denied = _admin_required()
    if denied:
        return denied
    event = _set_event_status(event_id, "published")
    if not event:
        return jsonify({
            "status": "not_found",
            "message": "Unknown event.",
        }), 404
    return jsonify({"event": event})


@app.post("/api/events/<int:event_id>/archive")
def event_archive(event_id):
    denied = _admin_required()
    if denied:
        return denied
    event = _set_event_status(event_id, "archived")
    if not event:
        return jsonify({
            "status": "not_found",
            "message": "Unknown event.",
        }), 404
    return jsonify({"event": event})


@app.patch("/api/events/<int:event_id>")
def event_update(event_id):
    denied = _admin_required()
    if denied:
        return denied

    payload = request.get_json(silent=True) or {}
    updates = {}
    for field, limit in (
        ("title", 120),
        ("banner", EVENT_TEXT_LIMIT),
        ("summary", 600),
        ("category", 20),
        ("location", 120),
        ("date_text", 120),
    ):
        if field in payload:
            value = _clean(payload.get(field), limit)
            if field in ("title", "banner", "summary") and not value:
                continue
            updates[field] = value
    if "category" in updates and updates["category"] not in ("heritage", "rare", "event"):
        updates["category"] = "event"

    if not updates:
        return jsonify({
            "status": "error",
            "message": "No editable fields were supplied.",
        }), 400

    event = _update_event(event_id, updates)
    if not event:
        return jsonify({
            "status": "not_found",
            "message": "Unknown event.",
        }), 404
    return jsonify({"event": event})


@app.delete("/api/events/<int:event_id>")
def event_delete(event_id):
    denied = _admin_required()
    if denied:
        return denied
    if not _delete_event(event_id):
        return jsonify({
            "status": "not_found",
            "message": "Unknown event.",
        }), 404
    return jsonify({"status": "deleted", "id": event_id})


@app.post("/api/key/test")
def key_test():
    ip = _client_ip()
    if not _key_test_allowed(ip):
        return jsonify({
            "ok": False,
            "message": "Too many key tests. Try again in a minute.",
        }), 429

    payload = request.get_json(silent=True) or {}
    key = str(payload.get("key") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._\-]{8,200}", key):
        return jsonify({
            "ok": False,
            "message": "That does not look like a valid API key.",
        }), 400

    headers = {"User-Agent": f"OpenRailsNSW/{APP_VERSION}"}
    headers[API_KEY_HEADER] = f"{API_KEY_PREFIX}{key}"
    try:
        response = requests.get(
            FEED_URL,
            headers=headers,
            timeout=min(REQUEST_TIMEOUT, 15),
        )
    except requests.RequestException as exc:
        return jsonify({
            "ok": False,
            "message": f"Could not reach Transport for NSW: {exc}",
        }), 502

    if response.status_code == 200:
        return jsonify({
            "ok": True,
            "message": "Key works — Transport for NSW accepted it.",
            "status": 200,
        })

    message = {
        401: "Transport for NSW rejected the key (401 Unauthorised).",
        403: "Transport for NSW refused access to the feed (403 Forbidden).",
        429: "The key is valid but is being rate-limited (429).",
    }.get(
        response.status_code,
        f"Transport for NSW returned HTTP {response.status_code}.",
    )
    return jsonify({
        "ok": False,
        "message": message,
        "status": response.status_code,
    })


@app.post("/api/ai/test")
def ai_test():
    ip = _client_ip()
    if not _ai_test_allowed(ip):
        return jsonify({
            "ok": False,
            "message": "Too many AI connection tests. Try again in a minute.",
        }), 429

    payload = request.get_json(silent=True) or {}
    try:
        return _test_ai_provider(
            payload.get("provider"),
            payload.get("model"),
            payload.get("key"),
            payload.get("base_url"),
        )
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400


@app.post("/api/ai/ask")
def ai_ask():
    """One-off AI request using a visitor-supplied key.

    Used for approximate information when a train has stopped reporting. The
    key is used for this request only and is never written to disk or logs.
    """
    ip = _client_ip()
    if not _ai_ask_allowed(ip):
        return jsonify({
            "ok": False,
            "message": "Too many AI requests. Try again in a minute.",
        }), 429

    payload = request.get_json(silent=True) or {}
    provider = str(payload.get("provider") or "").strip().lower()
    model = _clean(payload.get("model"), 120)
    key = str(payload.get("key") or "").strip()
    base_url = str(payload.get("base_url") or "").strip()
    prompt = str(payload.get("prompt") or "").strip()

    if provider not in ("openai", "gemini", "openrouter", "custom"):
        return jsonify({"ok": False, "message": "Choose a supported AI provider."}), 400
    if not model:
        return jsonify({"ok": False, "message": "A model name is required."}), 400
    if not AI_KEY_PATTERN.fullmatch(key):
        return jsonify({
            "ok": False,
            "message": "That does not look like a valid API key.",
        }), 400
    if not prompt:
        return jsonify({"ok": False, "message": "A prompt is required."}), 400
    if len(prompt) > AI_ASK_MAX_CHARS:
        return jsonify({"ok": False, "message": "That prompt is too long."}), 400

    label = {
        "openai": "OpenAI",
        "gemini": "Gemini",
        "openrouter": "OpenRouter",
        "custom": "the custom provider",
    }[provider]

    try:
        if provider == "gemini":
            endpoint = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{quote(model, safe='')}:generateContent"
            )
            response = requests.post(
                endpoint,
                params={"key": key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.3,
                        "maxOutputTokens": 380,
                    },
                },
                timeout=45,
            )
        else:
            if provider == "custom":
                base_url = base_url.rstrip("/")
                if base_url.endswith("/chat/completions"):
                    base_url = base_url[: -len("/chat/completions")]
                if not base_url:
                    return jsonify({
                        "ok": False,
                        "message": "A custom endpoint is required.",
                    }), 400
                _validate_fetch_url(base_url + "/chat/completions")
            else:
                base_url = AI_PROVIDER_ENDPOINTS[provider]

            response = requests.post(
                base_url + "/chat/completions",
                headers={
                    "Authorization": f"Bearer {key}",
                    "User-Agent": f"OpenRailsNSW/{APP_VERSION}",
                },
                json={
                    "model": model,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You write short, cautious updates for a public "
                                "rail tracking map. Reply in plain text only."
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.3,
                    "max_tokens": 380,
                },
                timeout=45,
            )
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    except requests.RequestException as exc:
        return jsonify({
            "ok": False,
            "message": f"Could not reach {label}: {exc}",
        }), 502

    if response.status_code != 200:
        detail = _provider_error(response)
        message = {
            401: f"{label} rejected the key (401 Unauthorised).",
            403: f"{label} refused access (403 Forbidden).",
            404: f"{label} could not find the model '{model}' (404).",
            429: f"{label} is rate-limiting requests (429).",
        }.get(response.status_code, f"{label} returned HTTP {response.status_code}.")
        if detail and response.status_code not in (401, 403, 429):
            message += " " + detail
        return jsonify({"ok": False, "message": message}), 502

    try:
        data = response.json()
        if provider == "gemini":
            text = data["candidates"][0]["content"]["parts"][0]["text"]
        else:
            text = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        text = ""

    text = str(text or "").strip()
    if not text:
        return jsonify({
            "ok": False,
            "message": f"{label} returned an empty response.",
        }), 502

    return jsonify({"ok": True, "text": text[:3000], "provider": label})


@app.get("/api/stations")
def stations():
    unavailable = _stations_unavailable()
    if unavailable:
        return unavailable

    items = []
    for station in station_lookup.values():
        if station["latitude"] is None or station["longitude"] is None:
            continue
        # Skip stops that no train in the timetable calls at.
        if station_routes and station["id"] not in station_routes:
            continue
        items.append({
            "id": station["id"],
            "name": station["name"],
            "latitude": station["latitude"],
            "longitude": station["longitude"],
            "lines": [line["short_name"] for line in lines_for_station(station["id"])],
        })

    items.sort(key=lambda item: item["name"])

    response = jsonify({"stations": items, "count": len(items)})
    response.headers["Cache-Control"] = "public, max-age=600"
    return response


@app.get("/api/stations/<station_id>")
def station_detail(station_id):
    unavailable = _stations_unavailable()
    if unavailable:
        return unavailable

    station = station_lookup.get(station_id)
    if station is None:
        return jsonify({
            "status": "not_found",
            "message": f"Unknown station '{station_id}'."
        }), 404

    try:
        limit = min(max(int(request.args.get("limit", 20)), 1), 60)
    except ValueError:
        limit = 20

    arrivals_state = get_arrivals_state()
    alerts_state = get_alerts_state()
    now = int(time.time())

    arrivals = []
    for item in arrivals_state["by_station"].get(station_id, []):
        if item["time"] < now - 30:
            continue
        delay = item["delay_seconds"]
        arrivals.append({
            **item,
            "due_seconds": item["time"] - now,
            "scheduled_time": item["time"] - delay if delay is not None else None,
        })
        if len(arrivals) >= limit:
            break

    passing = []
    for item in arrivals_state["passing_by_station"].get(station_id, []):
        if item["time"] < now - 60:
            continue
        delay = item["delay_seconds"]
        passing.append({
            **item,
            "due_seconds": item["time"] - now,
            "scheduled_time": item["time"] - delay if delay is not None else None,
        })
        if len(passing) >= PASSING_LIMIT:
            break

    station_alerts = alerts_for_station(station, alerts_state["alerts"])
    amenities = _station_amenities(station_id)
    accessibility_metadata = amenities.get("accessibility")
    if not isinstance(accessibility_metadata, dict):
        accessibility_metadata = {}
    amenity_list = amenities.get("amenities")
    if not isinstance(amenity_list, dict):
        amenity_list = {}
    return jsonify({
        "station": {
            "id": station["id"],
            "name": station["name"],
            "latitude": station["latitude"],
            "longitude": station["longitude"],
            "accessible": station["wheelchair"],
            "platforms": station["platforms"],
            "accessibility": {
                "wheelchair": station["wheelchair"],
                "platforms": station["platforms"],
                **accessibility_metadata,
            },
            "amenities": amenity_list,
        },
        "lines": lines_for_station(station_id),
        "arrivals": arrivals,
        "passing": passing,
        "alerts": station_alerts,
        "trackwork": [
            alert for alert in station_alerts
            if any(word in " ".join(filter(None, [
                alert.get("header"), alert.get("description")
            ])).lower() for word in (
                "trackwork", "track work", "track closure", "replacement bus",
                "suspended", "no service", "altered service",
            ))
        ],
        "realtime": {
            "server_time": now,
            "arrivals_error": arrivals_state["error"],
            "arrivals_updated_at": arrivals_state["updated_at"],
            "alerts_error": alerts_state["error"],
            "alerts_updated_at": alerts_state["updated_at"],
        },
    })


@app.get("/api/corridors")
def corridors():
    response = jsonify({
        "type": "FeatureCollection",
        "features": _corridor_features(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "message": "Corridor geometry is approximate; crossing inventory is deployment supplied.",
    })
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


@app.get("/api/history/train/<run_number>")
def train_history(run_number):
    run_number = run_number.strip()[:32]
    if not run_number:
        return jsonify({"status": "invalid", "message": "A run number is required."}), 400
    try:
        limit = min(max(int(request.args.get("limit", 1000)), 1), 5000)
    except ValueError:
        limit = 1000
    since = int(time.time()) - HISTORY_RETENTION_SECONDS
    points = _history_rows(
        "SELECT * FROM vehicle_history WHERE run_number=? AND seen_at>=?",
        (run_number, since),
        limit,
    )
    return jsonify({
        "run_number": run_number,
        "period_seconds": HISTORY_RETENTION_SECONDS,
        "count": len(points),
        "points": points,
    })


@app.get("/api/history/station/<station_id>")
def station_history(station_id):
    unavailable = _stations_unavailable()
    if unavailable:
        return unavailable
    station = station_lookup.get(station_id)
    if station is None:
        return jsonify({
            "status": "not_found",
            "message": f"Unknown station '{station_id}'.",
        }), 404
    try:
        limit = min(max(int(request.args.get("limit", 1000)), 1), 5000)
    except ValueError:
        limit = 1000
    since = int(time.time()) - HISTORY_RETENTION_SECONDS
    latitude = station.get("latitude")
    longitude = station.get("longitude")
    if latitude is None or longitude is None:
        return jsonify({"station_id": station_id, "count": 0, "points": []})
    points = _history_rows(
        "SELECT * FROM vehicle_history WHERE seen_at>=? "
        "AND latitude BETWEEN ? AND ? AND longitude BETWEEN ? AND ?",
        (since, latitude - 0.02, latitude + 0.02, longitude - 0.025, longitude + 0.025),
        limit,
    )
    points = [
        point for point in points
        if _haversine_metres(
            latitude, longitude, point["latitude"], point["longitude"]
        ) <= 2000
    ]
    return jsonify({
        "station_id": station_id,
        "period_seconds": HISTORY_RETENTION_SECONDS,
        "count": len(points),
        "points": points,
    })


@app.route("/api/spots", methods=["GET", "POST"])
def spots():
    _ensure_sync()
    if request.method == "GET":
        try:
            limit = min(max(int(request.args.get("limit", 200)), 1), 500)
        except ValueError:
            limit = 200
        with _sync_connect() as conn:
            rows = conn.execute(
                "SELECT * FROM railfan_spots ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return jsonify({
            "count": len(rows),
            "spots": [dict(row) for row in rows],
        })

    client = _client_ip()
    if not _rate_limit(_spot_submission_times, client, SPOTS_PER_IP_PER_DAY, 86400):
        return jsonify({"status": "rate_limited", "message": "Spot submission limit reached."}), 429
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"status": "invalid", "message": "Expected a JSON object."}), 400
    name = str(body.get("name") or "").strip()
    latitude = _to_float(body.get("latitude"))
    longitude = _to_float(body.get("longitude"))
    if not name or len(name) > 100:
        return jsonify({"status": "invalid", "message": "Name must be 1–100 characters."}), 400
    if latitude is None or longitude is None or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        return jsonify({"status": "invalid", "message": "Valid latitude and longitude are required."}), 400
    notes = str(body.get("notes") or "").strip()
    direction = str(body.get("direction") or "").strip()[:80] or None
    photo_url = str(body.get("photo_url") or "").strip() or None
    if len(notes) > 500:
        return jsonify({"status": "invalid", "message": "Notes must be 500 characters or fewer."}), 400
    if photo_url:
        parsed = urlparse(photo_url)
        if parsed.scheme != "https" or not parsed.hostname or len(photo_url) > 2048:
            return jsonify({"status": "invalid", "message": "Photo URL must be a valid HTTPS URL."}), 400
    now = int(time.time())
    with _sync_connect() as conn:
        cursor = conn.execute(
            "INSERT INTO railfan_spots "
            "(name, latitude, longitude, notes, direction, photo_url, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (name, latitude, longitude, notes, direction, photo_url, now, now),
        )
        row = conn.execute(
            "SELECT * FROM railfan_spots WHERE id=?", (cursor.lastrowid,)
        ).fetchone()
    return jsonify({"spot": dict(row)}), 201


@app.route("/api/sync", methods=["GET", "POST"])
def sync_data():
    token = _token_from_request()
    token_hash = _sync_token_hash(token)
    if token_hash is None:
        return jsonify({
            "status": "invalid_token",
            "message": "Provide a private random sync token of at least 32 characters.",
        }), 401
    client = _client_ip()
    if not _rate_limit(_sync_request_times, client, 60, 60):
        return jsonify({"status": "rate_limited", "message": "Sync request limit reached."}), 429
    _ensure_sync()
    if request.method == "GET":
        with _sync_connect() as conn:
            row = conn.execute(
                "SELECT data, updated_at FROM sync_profiles WHERE token_hash=?",
                (token_hash,),
            ).fetchone()
        if row is None:
            return jsonify({"status": "not_found", "message": "No synced profile exists yet."}), 404
        return jsonify({
            "data": json.loads(row["data"]),
            "updated_at": row["updated_at"],
        })

    if request.content_length and request.content_length > SYNC_MAX_BYTES:
        return jsonify({"status": "too_large", "message": "Sync data exceeds 256 KiB."}), 413
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"status": "invalid", "message": "Expected a JSON object."}), 400
    payload = body.get("data", {key: value for key, value in body.items() if key != "token"})
    allowed = {
        "favourite_sets", "bookmarked_stations", "bookmarked_spots",
        "spots", "theme_settings",
    }
    if not isinstance(payload, dict) or set(payload) - allowed:
        return jsonify({
            "status": "invalid",
            "message": (
                "Sync data may contain only favourite_sets, bookmarked_stations, "
                "bookmarked_spots, spots, and theme_settings."
            ),
        }), 400
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > SYNC_MAX_BYTES:
        return jsonify({"status": "too_large", "message": "Sync data exceeds 256 KiB."}), 413
    now = int(time.time())
    with _sync_connect() as conn:
        conn.execute(
            "INSERT INTO sync_profiles (token_hash, data, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(token_hash) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
            (token_hash, encoded, now),
        )
    return jsonify({"status": "ok", "updated_at": now}), 200


@app.get("/api/info")
def api_info():
    return jsonify({
        "name": "OpenRailsNSW",
        "description": "Independent live Sydney rail tracking project.",
        "version": APP_VERSION,
        "status_endpoint": "/api/status",
        "vehicles_endpoint": "/api/vehicles",
        "stations_endpoint": "/api/stations",
        "stats_endpoint": "/api/stats",
        "github": "https://github.com/tx-bers/OpenRailsNSW",
"documentation": {
    "api": "https://github.com/tx-bers/OpenRailsNSW/blob/main/API.md",
    "contributors": "https://github.com/tx-bers/OpenRailsNSW/blob/main/CONTRIBUTING.md",
    "ai": "https://github.com/tx-bers/OpenRailsNSW/blob/main/llms.txt"
},
        "data_source": "Transport for NSW GTFS Realtime",
        "refresh_seconds": REFRESH_SECONDS
    })


# Load the timetable in the background at startup so the first station request
# does not have to wait for it.
if API_KEY:
    threading.Thread(target=_background_static_load, daemon=True).start()


if __name__ == "__main__":
    print("\nOpenRailsNSW is starting...")
    print("http://127.0.0.1:5000")
    print("Press Ctrl+C to stop.\n")
    app.run(
        host="127.0.0.1",
        port=int(os.getenv("PORT", "5000")),
        debug=False
    )
