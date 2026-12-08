import asyncio
import json
import time
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.discovery import DiscoveryService, date_range, expansion_dates
from backend.models import Discovery, Search, sample_dates, today
from backend.service import FlightService


@pytest.fixture
def harness(tmp_path, monkeypatch):
    import backend.main as main
    service = FlightService(tmp_path / 'cache.sqlite3')
    discovery = DiscoveryService()
    monkeypatch.setattr(main, 'service', service)
    monkeypatch.setattr(main, 'discovery_service', discovery)
    monkeypatch.setenv('SERPAPI_API_KEY', 'test-only-secret')
    monkeypatch.setenv('FLY_DAILY_BUDGET', '200')
    h = SimpleNamespace(service=service, discovery=discovery, calls=[], fail=set(), empty=False)

    async def provider(self, url, params):
        h.calls.append(params['outbound_date'])
        if len(h.calls) in h.fail:
            return httpx.Response(503, json={'error': 'test-only-secret'})
        return httpx.Response(200, json={
            'search_parameters': {'currency': 'TRY'},
            'best_flights': [] if h.empty else [{
                'price': 1000 + int(params['outbound_date'][-2:]) * 10,
                'total_duration': 90,
                'flights': [{'airline': 'Test airline', 'flight_number': 'T123',
                             'departure_airport': {'id': params['departure_id'], 'time': params['outbound_date'] + ' 12:00'},
                             'arrival_airport': {'id': params['arrival_id'], 'time': params['outbound_date'] + ' 13:30'}}],
            }],
        })

    monkeypatch.setattr(httpx.AsyncClient, 'get', provider)
    h.client = TestClient(main.app)
    h.query = Discovery(origin='ASR', destination='IST', date=today() + timedelta(days=7),
                        end_date=today() + timedelta(days=36))
    return h


def start(h, **changes):
    response = h.client.post('/api/discover', json={**h.query.model_dump(mode='json'), **changes})
    assert response.status_code == 200, response.text
    return response.json()


def expand(h, result):
    response = h.client.post(f"/api/discover/{result['sessionId']}/expand", json={'revision': result['revision']})
    assert response.status_code == 200, response.text
    return response.json()


def usage(h):
    with h.service.db() as db:
        return db.execute('SELECT COALESCE(SUM(count),0) FROM usage').fetchone()[0]


def test_initial_preserves_sampling_and_endpoints(harness):
    h = harness
    result = start(h)
    expected = [str(d) for d in sample_dates(h.query.date, h.query.end_date)]
    assert result['sampledDates'] == expected == h.calls
    assert expected[0] == str(h.query.date) and expected[-1] == str(h.query.end_date)
    assert result['coverage']['searchedDates'] == expected
    assert result['coverage']['totalDates'] == 30
    assert result['coverage']['remainingDates'] == 25
    assert result['coverage']['coverageRatio'] == 5 / 30
    assert result['coverage']['canExpand'] is True


def test_expansion_adds_only_new_dates(harness):
    first = start(harness)
    second = expand(harness, first)
    assert len(harness.calls) == len(set(harness.calls)) == 10
    assert len(second['days']) == 10
    assert not set(first['coverage']['searchedDates']) & set(second['sampledDates'])
    assert set(first['coverage']['searchedDates']) < set(second['coverage']['searchedDates'])


def test_low_price_neighbors_are_prioritized():
    start_date = today()
    days = date_range(start_date, start_date + timedelta(days=29))
    checked = {days[i] for i in (0, 7, 14, 21, 29)}
    prices = dict(zip(sorted(checked), (2400, 2050, 1450, 1600, 2300)))
    result = expansion_dates(days[0], days[-1], checked, prices)
    assert result[:3] == [days[13], days[15], days[20]]
    assert not checked & set(result)
    assert result == expansion_dates(days[0], days[-1], checked, prices)


def test_large_gaps_are_explored_without_prices():
    days = date_range(today(), today() + timedelta(days=29))
    result = expansion_dates(days[0], days[-1], {days[0], days[-1]}, {})
    assert result[0] == days[14]
    assert any(d < days[10] for d in result)
    assert any(d > days[20] for d in result)
    assert len(result) == len(set(result)) == 5


def test_initial_imports_all_fresh_cache_in_range(harness):
    h = harness
    asyncio.run(h.service.search(Search(**h.query.model_dump(exclude={'end_date'}))))
    middle = h.query.date + timedelta(days=2)
    asyncio.run(h.service.search(Search(**{**h.query.model_dump(exclude={'end_date'}), 'date': middle})))
    first = start(h)
    assert len(first['days']) == 6
    assert set(first['coverage']['cachedDates']) == {str(h.query.date), str(middle)}
    assert len(h.calls) == usage(h) == 6
    repeated = start(h)
    assert len(h.calls) == usage(h) == 6
    assert len(repeated['coverage']['cachedDates']) == 6


def test_expansion_imports_cache_before_new_calls(harness):
    h = harness
    first = start(h)
    new_date = h.query.date + timedelta(days=1)
    asyncio.run(h.service.search(Search(**{**h.query.model_dump(exclude={'end_date'}), 'date': new_date})))
    second = expand(h, first)
    assert str(new_date) in second['coverage']['cachedDates']
    assert str(new_date) not in second['sampledDates']
    assert len(h.calls) == len(set(h.calls)) == 11


def test_budget_partial_keeps_previous_results(harness, monkeypatch):
    h = harness
    first = start(h)
    monkeypatch.setenv('FLY_DAILY_BUDGET', '7')
    second = expand(h, first)
    assert len(h.calls) == usage(h) == 7
    assert len(second['days']) == 7
    assert second['status'] == 'partial'
    assert second['errors'][0]['code'] == 429
    assert second['coverage']['remainingDates'] == 23
    assert {d['date'] for d in first['days']} <= {d['date'] for d in second['days']}
    assert second['errors'][0]['date'] not in second['coverage']['searchedDates']


def test_no_budget_still_returns_cached_dates(harness, monkeypatch):
    first = start(harness)
    monkeypatch.setenv('FLY_DAILY_BUDGET', '5')
    again = start(harness)
    assert len(again['days']) == 5 and not again['errors']
    assert len(harness.calls) == usage(harness) == 5
    second = expand(harness, again)
    assert second['days'] == again['days']
    assert second['errors'][0]['code'] == 429
    assert len(first['days']) == 5


def test_provider_failure_and_explicit_retry(harness):
    h = harness
    first = start(h)
    h.fail.add(7)
    partial = expand(h, first)
    assert len(partial['days']) == 6
    assert len(h.calls) == 7
    assert partial['errors'][0]['code'] == 502
    assert 'test-only-secret' not in json.dumps(partial)
    replay = expand(h, first)
    assert replay == partial and len(h.calls) == 7
    recovered = expand(h, partial)
    assert len(recovered['days']) == 11
    assert not recovered['errors']


@pytest.mark.parametrize('span', [0, 1, 2, 3, 4, 5, 90])
def test_short_and_maximum_ranges_complete_without_duplicates(harness, span):
    h = harness
    result = start(h, end_date=str(h.query.date + timedelta(days=span)))
    while result['coverage']['canExpand']:
        result = expand(h, result)
    assert result['coverage']['totalDates'] == span + 1
    assert result['coverage']['remainingDates'] == 0
    assert result['coverage']['coverageRatio'] == 1
    assert result['status'] == 'complete'
    assert len(h.calls) == len(set(h.calls)) == span + 1
    after = expand(h, result)
    assert after['coverage']['canExpand'] is False
    assert len(h.calls) == span + 1


@pytest.mark.parametrize('change', ['before', 'too_long', 'past', 'bad_date'])
def test_invalid_discovery_ranges(harness, change):
    h = harness
    edits = {
        'before': {'end_date': str(h.query.date - timedelta(days=1))},
        'too_long': {'end_date': str(h.query.date + timedelta(days=91))},
        'past': {'date': str(today() - timedelta(days=1))},
        'bad_date': {'end_date': 'invalid'},
    }
    response = h.client.post('/api/discover', json={**h.query.model_dump(mode='json'), **edits[change]})
    assert response.status_code == 422
    assert not h.calls


def test_identical_concurrent_expansion_is_idempotent(harness):
    h = harness
    async def run():
        first = await h.discovery.start(h.service, h.query)
        results = await asyncio.gather(*[
            h.discovery.expand(h.service, first['sessionId'], first['revision']) for _ in range(3)
        ])
        assert results[0] == results[1] == results[2]
        assert len(h.calls) == len(set(h.calls)) == 10
    asyncio.run(run())


def test_replay_after_cache_expiry_does_not_refetch(harness, monkeypatch):
    h = harness
    first = start(h)
    second = expand(h, first)
    now = time.time()
    monkeypatch.setattr(time, 'time', lambda: now + h.service.ttl + 1)
    replay = expand(h, first)
    assert len(h.calls) == 10
    assert len(replay['coverage']['staleDates']) == 10
    expanded = expand(h, second)
    assert len(h.calls) == len(set(h.calls)) == 15
    assert len(expanded['coverage']['staleDates']) == 10
    new_session = start(h)
    assert len(h.calls) == 20
    assert not new_session['coverage']['staleDates']


def test_selected_day_updates_coverage_and_refreshes_only_when_stale(harness, monkeypatch):
    h = harness
    first = start(h)
    date = str(h.query.date + timedelta(days=1))
    url = f"/api/discover/{first['sessionId']}/day"
    response = h.client.post(url, json={'date': date}).json()
    assert date in response['coverage']['searchedDates'] and len(h.calls) == 6
    h.client.post(url, json={'date': date})
    assert len(h.calls) == 6
    now = time.time()
    monkeypatch.setattr(time, 'time', lambda: now + h.service.ttl + 1)
    refreshed = h.client.post(url, json={'date': date}).json()
    assert len(h.calls) == 7
    assert date not in refreshed['coverage']['staleDates']
    assert len(refreshed['coverage']['staleDates']) == 5


def test_no_flights_counts_as_checked(harness):
    h = harness
    h.empty = True
    first = start(h)
    second = expand(h, first)
    assert len(second['coverage']['searchedDates']) == 10
    assert all(not d['flights'] for d in second['days'])
    assert len(set(h.calls)) == 10


def test_session_survives_service_restart(harness):
    h = harness
    first = start(h)
    restored = DiscoveryService()
    second = asyncio.run(restored.expand(h.service, first['sessionId'], first['revision']))
    assert len(second['days']) == 10 and len(h.calls) == 10


def test_unknown_session_future_revision_and_out_of_range(harness):
    h = harness
    assert h.client.post('/api/discover/missing/expand', json={'revision': 0}).status_code == 404
    first = start(h)
    base = f"/api/discover/{first['sessionId']}"
    assert h.client.post(base + '/expand', json={'revision': 999}).status_code == 409
    assert h.client.post(base + '/expand', json={'revision': -1}).status_code == 422
    assert h.client.post(base + '/day', json={'date': str(h.query.end_date + timedelta(days=1))}).status_code == 422
    assert len(h.calls) == 5


def test_cache_isolated_by_route_and_passengers(harness):
    h = harness
    start(h)
    second = start(h, adults=2)
    third = start(h, destination='SAW')
    assert not second['coverage']['cachedDates'] and not third['coverage']['cachedDates']
    assert len(h.calls) == usage(h) == 15
