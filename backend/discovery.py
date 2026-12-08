import asyncio
import json
import time
from datetime import date, datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException

from .models import DISCOVERY_BATCH_SIZE, Discovery, Search, sample_dates, today

NEIGHBOR_SLOTS = 3
SESSION_RETENTION_SECONDS = 7 * 24 * 60 * 60


def date_range(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def expansion_dates(start: date, end: date, checked: set[date],
                    prices: dict[date, float]) -> list[date]:
    remaining = set(date_range(start, end)) - checked
    selected = []
    anchors = sorted((d for d in prices if d in checked), key=lambda d: (prices[d], d))
    # Reserve slots for global exploration so local bargains cannot hide large gaps.
    for distance in range(1, (end - start).days + 1):
        for anchor in anchors:
            for candidate in (anchor - timedelta(days=distance), anchor + timedelta(days=distance)):
                if candidate in remaining and len(selected) < NEIGHBOR_SLOTS:
                    selected.append(candidate)
                    remaining.remove(candidate)
        if len(selected) >= NEIGHBOR_SLOTS or not anchors or not remaining:
            break
    while remaining and len(selected) < DISCOVERY_BATCH_SIZE:
        ordered = sorted(remaining)
        gaps = [[ordered[0]]]
        for candidate in ordered[1:]:
            if candidate - gaps[-1][-1] == timedelta(days=1):
                gaps[-1].append(candidate)
            else:
                gaps.append([candidate])
        gap = min(gaps, key=lambda values: (-len(values), values[0]))
        midpoint = gap[(len(gap) - 1) // 2]
        selected.append(midpoint)
        remaining.remove(midpoint)
    return selected


class DiscoveryService:
    def __init__(self):
        self.lock = asyncio.Lock()

    def prepare(self, service):
        with service.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS discoveries '
                       '(id TEXT PRIMARY KEY, touched REAL, body TEXT)')
            db.execute('DELETE FROM discoveries WHERE touched < ?',
                       (time.time() - SESSION_RETENTION_SECONDS,))

    def save(self, service, state):
        with service.db() as db:
            db.execute('INSERT OR REPLACE INTO discoveries VALUES (?, ?, ?)',
                       (state['id'], time.time(), json.dumps(state)))

    def load(self, service, session_id):
        self.prepare(service)
        with service.db() as db:
            row = db.execute('SELECT body FROM discoveries WHERE id=?', (session_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'Keşif oturumu bulunamadı. Lütfen tarih aralığını yeniden arayın.')
        state = json.loads(row[0])
        if date.fromisoformat(state['query']['date']) < today():
            raise HTTPException(409, 'Keşfin başlangıç tarihi geçmişte kaldı. Yeni bir tarih aralığı seçin.')
        return state

    def import_cache(self, service, state, query):
        for day, result in service.cached_range(query).items():
            previous = state['days'].get(day)
            if not previous or result['updatedAt'] > previous.get('updatedAt', ''):
                state['days'][day] = result

    def response(self, service, state):
        searched = sorted(state['days'])
        total = (date.fromisoformat(state['query']['end_date']) -
                 date.fromisoformat(state['query']['date'])).days + 1
        stale = [day for day in searched if not self.fresh(service, state['days'][day])]
        remaining = total - len(searched)
        return {
            'sessionId': state['id'], 'revision': state['revision'],
            'startDate': state['query']['date'], 'endDate': state['query']['end_date'],
            'days': [state['days'][d] for d in searched], 'errors': state['errors'],
            'sampledDates': state['sampledDates'],
            'coverage': {'searchedDates': searched, 'totalDates': total,
                         'cachedDates': [d for d in searched if state['days'][d].get('cached')],
                         'staleDates': stale, 'remainingDates': remaining,
                         'coverageRatio': len(searched) / total, 'canExpand': remaining > 0},
            'status': 'partial' if state['errors'] else 'complete' if not remaining else 'ready',
        }

    @staticmethod
    def fresh(service, result):
        stamp = result.get('updatedAt')
        return bool(stamp and time.time() - datetime.fromisoformat(stamp).timestamp() < service.ttl)

    async def scan(self, service, state, query, candidates):
        state['errors'] = []
        state['sampledDates'] = [str(d) for d in candidates]
        for day in candidates:
            try:
                search = Search(**{**query.model_dump(exclude={'end_date'}), 'date': day})
                state['days'][str(day)] = await service.search(search)
                self.save(service, state)
            except HTTPException as error:
                message = ('Bugün daha fazla tarih kontrol edilemiyor. Bulunan sonuçlar korundu; '
                           'daha sonra tekrar deneyebilirsiniz.' if error.status_code == 429 else
                           'Bazı tarihler şu anda kontrol edilemiyor. Bulunan sonuçlar korundu. '
                           'Lütfen daha sonra tekrar deneyin.')
                state['errors'].append({'date': str(day), 'message': message, 'code': error.status_code})
                break
        state['revision'] += 1
        self.save(service, state)
        return self.response(service, state)

    async def start(self, service, query: Discovery):
        async with self.lock:
            self.prepare(service)
            state = {'id': uuid4().hex, 'revision': 0, 'query': query.model_dump(mode='json'),
                     'days': {}, 'errors': [], 'sampledDates': []}
            self.import_cache(service, state, query)
            candidates = [d for d in sample_dates(query.date, query.end_date) if str(d) not in state['days']]
            return await self.scan(service, state, query, candidates)

    async def expand(self, service, session_id: str, revision: int):
        async with self.lock:
            state = self.load(service, session_id)
            if revision > state['revision']:
                raise HTTPException(409, 'Keşif sürümü geçersiz. Son sonuçlarla tekrar deneyin.')
            if revision < state['revision']:
                return self.response(service, state)
            query = Discovery(**state['query'])
            self.import_cache(service, state, query)
            prices = {}
            for day, result in state['days'].items():
                values = [f['price'] for f in result['flights']
                          if f.get('currency') == 'TRY' and f.get('price') is not None]
                if values:
                    prices[date.fromisoformat(day)] = min(values)
            candidates = expansion_dates(query.date, query.end_date,
                                         {date.fromisoformat(d) for d in state['days']}, prices)
            return await self.scan(service, state, query, candidates)

    async def day(self, service, session_id: str, day: date):
        async with self.lock:
            state = self.load(service, session_id)
            query = Discovery(**state['query'])
            if not query.date <= day <= query.end_date:
                raise HTTPException(422, 'Seçilen gün keşif aralığının dışında.')
            self.import_cache(service, state, query)
            previous = state['days'].get(str(day))
            if previous and self.fresh(service, previous):
                self.save(service, state)
                return self.response(service, state)
            return await self.scan(service, state, query, [day])
