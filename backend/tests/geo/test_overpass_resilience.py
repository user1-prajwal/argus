"""Tests for fetch_buildings' retry, mirror-fallback and caching behavior."""

from __future__ import annotations

import httpx
import pytest

from app.geo import overpass
from app.geo.conversion import GeoBounds
from app.geo.overpass import OverpassError, fetch_buildings

BOUNDS = GeoBounds(south=12.93, west=77.61, north=12.94, east=77.62)
OK_BODY = {
    "elements": [
        {
            "type": "way",
            "id": 42,
            "geometry": [
                {"lat": 12.931, "lon": 77.611},
                {"lat": 12.931, "lon": 77.612},
                {"lat": 12.932, "lon": 77.612},
            ],
        }
    ]
}


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


class TestRetries:
    def test_transient_503_is_retried_then_succeeds(self) -> None:
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(503) if len(calls) < 3 else httpx.Response(200, json=OK_BODY)

        buildings = fetch_buildings(BOUNDS, client=_client(handler))

        assert len(buildings) == 1
        assert len(calls) == 3

    def test_retries_alternate_between_mirrors(self) -> None:
        urls = []

        def handler(request: httpx.Request) -> httpx.Response:
            urls.append(str(request.url))
            return httpx.Response(429)

        with pytest.raises(OverpassError):
            fetch_buildings(BOUNDS, client=_client(handler))

        assert urls == [
            overpass.OVERPASS_API_URLS[0],
            overpass.OVERPASS_API_URLS[1],
            overpass.OVERPASS_API_URLS[0],
        ]

    def test_network_errors_are_retried(self) -> None:
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            if len(calls) == 1:
                raise httpx.ConnectTimeout("slow", request=request)
            return httpx.Response(200, json=OK_BODY)

        assert len(fetch_buildings(BOUNDS, client=_client(handler))) == 1
        assert len(calls) == 2

    def test_gives_up_after_the_maximum_attempts_with_the_last_error(self) -> None:
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(502, text="bad gateway")

        with pytest.raises(OverpassError, match="502"):
            fetch_buildings(BOUNDS, client=_client(handler))
        assert len(calls) == overpass._MAX_ATTEMPTS

    def test_non_transient_errors_fail_fast_without_retrying(self) -> None:
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(400, text="bad query")

        with pytest.raises(OverpassError, match="400"):
            fetch_buildings(BOUNDS, client=_client(handler))
        assert len(calls) == 1

    def test_malformed_json_is_not_retried(self) -> None:
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(200, text="not json {{{")

        with pytest.raises(OverpassError):
            fetch_buildings(BOUNDS, client=_client(handler))
        assert len(calls) == 1

    def test_backoff_doubles_between_attempts(self, monkeypatch) -> None:
        delays: list[float] = []
        monkeypatch.setattr(overpass, "_sleep", delays.append)

        with pytest.raises(OverpassError):
            fetch_buildings(BOUNDS, client=_client(lambda r: httpx.Response(503)))

        assert delays == [0.5, 1.0]  # no sleep after the final attempt


class TestCache:
    def test_second_call_is_served_from_cache(self) -> None:
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(200, json=OK_BODY)

        client = _client(handler)
        first = fetch_buildings(BOUNDS, client=client, use_cache=True)
        second = fetch_buildings(BOUNDS, client=client, use_cache=True)

        assert first == second
        assert len(calls) == 1

    def test_different_areas_do_not_share_cache_entries(self) -> None:
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(200, json=OK_BODY)

        client = _client(handler)
        other = GeoBounds(south=12.95, west=77.61, north=12.96, east=77.62)
        fetch_buildings(BOUNDS, client=client, use_cache=True)
        fetch_buildings(other, client=client, use_cache=True)
        assert len(calls) == 2

    def test_cache_is_bypassed_by_default_when_a_client_is_injected(self) -> None:
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(200, json=OK_BODY)

        client = _client(handler)
        fetch_buildings(BOUNDS, client=client)
        fetch_buildings(BOUNDS, client=client)
        assert len(calls) == 2

    def test_failures_are_never_cached(self) -> None:
        responses = iter([400, 200])

        def handler(request: httpx.Request) -> httpx.Response:
            status = next(responses)
            return httpx.Response(status, json=OK_BODY) if status == 200 else httpx.Response(status)

        client = _client(handler)
        with pytest.raises(OverpassError):
            fetch_buildings(BOUNDS, client=client, use_cache=True)
        assert len(fetch_buildings(BOUNDS, client=client, use_cache=True)) == 1

    def test_entries_expire_after_the_ttl(self, monkeypatch) -> None:
        clock = [1000.0]
        monkeypatch.setattr(overpass, "_now", lambda: clock[0])
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(200, json=OK_BODY)

        client = _client(handler)
        fetch_buildings(BOUNDS, client=client, use_cache=True)
        clock[0] += overpass._CACHE_TTL_SECONDS - 1
        fetch_buildings(BOUNDS, client=client, use_cache=True)
        assert len(calls) == 1
        clock[0] += 2
        fetch_buildings(BOUNDS, client=client, use_cache=True)
        assert len(calls) == 2

    def test_cache_is_bounded(self, monkeypatch) -> None:
        monkeypatch.setattr(overpass, "_CACHE_MAX_ENTRIES", 3)
        client = _client(lambda r: httpx.Response(200, json=OK_BODY))
        for i in range(6):
            b = GeoBounds(south=12.0 + i, west=77.0, north=12.01 + i, east=77.01)
            fetch_buildings(b, client=client, use_cache=True)
        assert len(overpass._cache) == 3

    def test_cached_list_cannot_be_corrupted_by_the_caller(self) -> None:
        client = _client(lambda r: httpx.Response(200, json=OK_BODY))
        first = fetch_buildings(BOUNDS, client=client, use_cache=True)
        first.clear()
        assert len(fetch_buildings(BOUNDS, client=client, use_cache=True)) == 1
