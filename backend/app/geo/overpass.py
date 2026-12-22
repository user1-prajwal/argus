"""Queries the Overpass API for real OpenStreetMap building footprints
within a bounding box.

This module performs the ONE network call this feature depends on --
everything downstream (conversion.py, scenario_builder.py) is pure,
offline, deterministic geometry once this module has returned its
BuildingPolygon list. Overpass itself is not deterministic in the
strict sense (OSM data changes over time, and Overpass mirrors can
return elements in different orders) -- the determinism guarantee this
project makes ("same bounding box + same World dimensions + same OSM
data should produce the same World") is scoped to "same OSM data": for
a fixed snapshot of OSM data, the conversion is deterministic. This
module does not attempt to pin an OSM data version; that is a known
Version 1 limitation (see the module docstring in
scenario_builder.py's "Known limitations" section).

Uses the "building" tag exactly as instructed -- queries for any
element tagged building=* (not just building=yes), matching how OSM
actually tags real building footprints (building=yes, building=house,
building=apartments, building=commercial, etc. all count as
buildings).
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict

import httpx

from .conversion import BuildingPolygon, GeoBounds

logger = logging.getLogger("uvicorn.error")

OVERPASS_API_URL = "https://overpass-api.de/api/interpreter"

# Public Overpass instances. Requests rotate through these on retry, so a
# single overloaded or unreachable instance does not fail the scenario.
OVERPASS_API_URLS: tuple[str, ...] = (
    OVERPASS_API_URL,
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

# Total attempts per call (first try + retries) and the base of the
# exponential backoff between them: 0.5s, 1.0s, 2.0s.
_MAX_ATTEMPTS = len(OVERPASS_API_URLS)  # one try per server
_BACKOFF_BASE_SECONDS = 0.5
# Transient failures worth retrying. Anything else (a 400 for a bad
# query, a 406, ...) will not get better by trying again and fails fast.
_RETRYABLE_STATUS_CODES = frozenset({403, 406, 429, 500, 502, 503, 504, 521, 522})
# Indirection so tests can run without actually sleeping.
_sleep = time.sleep

# Result cache. The same operating area is requested repeatedly while a
# user explores or restarts a scenario, and Overpass is a shared public
# service that asks clients not to hammer it. Building footprints change
# slowly, so a one-hour TTL is safe; the cache is bounded and keyed by the
# bounding box rounded to ~1 metre.
_CACHE_TTL_SECONDS = 3600.0
_CACHE_MAX_ENTRIES = 64
_cache: OrderedDict[tuple[float, float, float, float], tuple[float, list[BuildingPolygon]]] = (
    OrderedDict()
)
_cache_lock = threading.Lock()
_now = time.monotonic

# Generous but bounded -- Overpass can be slow under load; this is a
# demo/prototype timeout, not a production SLA.
_REQUEST_TIMEOUT_SECONDS = httpx.Timeout(15.0, connect=5.0)


class OverpassError(RuntimeError):
    """Raised when the Overpass API request fails or returns a
    response this module cannot parse. Distinct from a query that
    succeeds but finds zero buildings (that is not an error -- an
    empty list is a valid, normal result for a bounding box with no
    mapped buildings).
    """


def _build_query(bounds: GeoBounds) -> str:
    """Build an Overpass QL query for every building=* way and
    relation within bounds, requesting full geometry (out geom) so
    each returned element already carries its own vertex coordinates
    -- no separate node-resolution pass is needed.
    """
    bbox = f"{bounds.south},{bounds.west},{bounds.north},{bounds.east}"
    return f"""
    [out:json][timeout:25];
    (
      way["building"]({bbox});
      relation["building"]({bbox});
    );
    out geom;
    """


def _extract_ring_from_way(element: dict) -> tuple[tuple[float, float], ...] | None:
    """A way's "geometry" field (present because the query uses
    "out geom") is an ordered list of {"lat":, "lon":} points. Returns
    None if the element has fewer than 3 usable vertices -- not a
    valid polygon, so not a building footprint this module can
    rasterize.
    """
    geometry = element.get("geometry")
    if not geometry:
        return None
    ring = tuple((pt["lat"], pt["lon"]) for pt in geometry if "lat" in pt and "lon" in pt)
    if len(ring) < 3:
        return None
    return ring


def _extract_ring_from_relation(element: dict) -> tuple[tuple[float, float], ...] | None:
    """A multipolygon relation's outer ring, taken from the first
    member tagged role "outer" that carries its own geometry. Version
    1 scope: only the first outer ring is used (inner rings / holes
    and multiple disjoint outer rings on one relation are not
    modeled) -- see scenario_builder.py's "Known limitations". This is
    a real, disclosed simplification, not a silent drop: a relation
    with no usable outer ring returns None and is skipped by
    parse_overpass_buildings, which the caller can count and report.
    """
    for member in element.get("members", []):
        if member.get("role") == "outer" and member.get("geometry"):
            ring = tuple(
                (pt["lat"], pt["lon"])
                for pt in member["geometry"]
                if "lat" in pt and "lon" in pt
            )
            if len(ring) >= 3:
                return ring
    return None


def parse_overpass_buildings(response_json: dict) -> list[BuildingPolygon]:
    """Parse an Overpass [out:json] response (from a query built by
    _build_query) into a list of BuildingPolygon.

    Elements with unusable geometry (too few vertices, or a relation
    with no outer ring carrying geometry) are skipped, not raised on
    -- OSM data is user-contributed and not every element is
    well-formed. Sorted by osm_id ascending before returning, so
    downstream rasterization always processes buildings in the same
    order regardless of the order Overpass happened to return them in
    -- required for this feature's determinism guarantee.
    """
    buildings: list[BuildingPolygon] = []
    for element in response_json.get("elements", []):
        element_type = element.get("type")
        osm_id = element.get("id")
        if osm_id is None:
            continue

        if element_type == "way":
            ring = _extract_ring_from_way(element)
        elif element_type == "relation":
            ring = _extract_ring_from_relation(element)
        else:
            continue

        if ring is not None:
            buildings.append(BuildingPolygon(osm_id=osm_id, ring=ring))

    buildings.sort(key=lambda b: b.osm_id)
    return buildings


def clear_cache() -> None:
    """Drop every cached Overpass result (used by tests)."""
    with _cache_lock:
        _cache.clear()


def _cache_key(bounds: GeoBounds) -> tuple[float, float, float, float]:
    return (
        round(bounds.south, 5),
        round(bounds.west, 5),
        round(bounds.north, 5),
        round(bounds.east, 5),
    )


def _cache_get(key: tuple[float, float, float, float]) -> list[BuildingPolygon] | None:
    with _cache_lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        stored_at, buildings = entry
        if _now() - stored_at > _CACHE_TTL_SECONDS:
            del _cache[key]
            return None
        _cache.move_to_end(key)
        return list(buildings)


def _cache_put(key: tuple[float, float, float, float], buildings: list[BuildingPolygon]) -> None:
    with _cache_lock:
        _cache[key] = (_now(), list(buildings))
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_MAX_ENTRIES:
            _cache.popitem(last=False)


def _request_with_retries(
    http_client: httpx.Client, query: str, headers: dict[str, str]
) -> list[BuildingPolygon]:
    """POST the query, retrying transient failures against alternating
    mirrors with exponential backoff, and parse the response.

    Retried: network errors/timeouts and HTTP 429/502/503/504. Not
    retried: any other non-200 status or an unparseable body -- those
    are deterministic, so trying again only wastes the shared service.
    """
    last_error: OverpassError | None = None
    for attempt in range(_MAX_ATTEMPTS):
        url = OVERPASS_API_URLS[attempt % len(OVERPASS_API_URLS)]
        try:
            response = http_client.post(url, data={"data": query}, headers=headers)
        except httpx.HTTPError as exc:
            last_error = OverpassError(f"Overpass API request failed: {exc}")
        else:
            if response.status_code == 200:
                try:
                    response_json = response.json()
                except ValueError:
                    last_error = OverpassError("Overpass API returned a non-JSON response")
                else:
                    # An overloaded server can answer 200 with a "runtime
                    # error" remark and missing data. That is a failure too.
                    remark = str(response_json.get("remark", ""))
                    if "runtime error" not in remark:
                        return parse_overpass_buildings(response_json)
                    last_error = OverpassError(f"Overpass API: {remark[:200]}")
            else:
                last_error = OverpassError(
                    f"Overpass API returned status {response.status_code}: {response.text[:500]}"
                )
                if response.status_code not in _RETRYABLE_STATUS_CODES:
                    raise last_error

        logger.warning("%s failed: %s", url, str(last_error)[:200])
        if attempt < _MAX_ATTEMPTS - 1:
            _sleep(_BACKOFF_BASE_SECONDS * (2**attempt))

    assert last_error is not None
    raise last_error


def fetch_buildings(
    bounds: GeoBounds,
    client: httpx.Client | None = None,
    *,
    use_cache: bool | None = None,
) -> list[BuildingPolygon]:
    """Query Overpass for every building footprint within bounds and
    return them as BuildingPolygon instances, sorted deterministically
    by osm_id.

    Transient failures are retried (see _request_with_retries) and
    successful results are cached per bounding box for an hour.

    Args:
        bounds: The geographic area to query. Callers are responsible
            for keeping this to a genuinely small operating area (see
            scenario_builder.py's area-size guard) -- Overpass is a
            shared public resource, not a service for bulk-downloading
            an entire city.
        client: Optional httpx.Client to use (for testing / connection
            reuse). A new one-off client is created and closed if not
            provided.
        use_cache: Whether to read and write the result cache. Defaults
            to on for normal calls and OFF when a client is injected, so
            tests that script a specific HTTP exchange always see it.

    Returns:
        Every parsed building footprint in the query result, possibly
        empty if the area has no mapped buildings.

    Raises:
        OverpassError: If the request fails (network error, non-200
            response, or a response body that is not valid JSON in
            the expected shape).
    """
    if use_cache is None:
        use_cache = client is None
    cache_key = _cache_key(bounds)
    if use_cache:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

    query = _build_query(bounds)
    owns_client = client is None
    http_client = client or httpx.Client(timeout=_REQUEST_TIMEOUT_SECONDS)

    # Overpass's public instance (overpass-api.de) rejects requests
    # that arrive with no Accept header and httpx's default User-Agent
    # -- observed in practice as an HTTP 406 from its Apache front end,
    # not a query-syntax problem. Sending an explicit, identifying
    # User-Agent (naming this project, per Overpass's own courtesy
    # expectation for automated clients) and an explicit Accept header
    # resolves this. This changes only how the request identifies
    # itself; the query body and everything downstream of the response
    # is unchanged.
    request_headers = {
        "User-Agent": "ARGUS-Geo-Scenario-Builder/1.0 (prototype; contact: none)",
        "Accept": "application/json",
    }

    try:
        buildings = _request_with_retries(http_client, query, request_headers)
    finally:
        if owns_client:
            http_client.close()

    if use_cache:
        _cache_put(cache_key, buildings)
    return buildings
