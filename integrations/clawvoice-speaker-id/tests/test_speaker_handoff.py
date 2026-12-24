"""Public dispatcher/webhook contract; synthetic PCM only, no model or network."""
from __future__ import annotations

import asyncio
import json
import uuid
from collections import deque

import pytest

from wyoming_tee.dispatch import IdentityDispatcher, Utterance
from wyoming_tee.proxy import TeeProxy

from .helpers import tee_config


class Clock:
    now = 1000.0
    mono = 500.0

    def advance(self, seconds):
        self.now += seconds
        self.mono += seconds


class Response:
    def __init__(self, body=None, *, status=200, hook=None):
        self.body = body
        self.status = status
        self.headers = {}
        self.hook = hook

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def read(self):
        return b""

    async def json(self, **kwargs):
        if self.hook:
            await self.hook()
        return self.body


class Session:
    def __init__(self, *bodies, hook=None, webhook_statuses=(200,)):
        self.bodies = deque(bodies)
        self.hook = hook
        self.identify_calls = 0
        self.stamps = []
        self.webhook_statuses = deque(webhook_statuses)

    def post(self, url, **kwargs):
        if url.endswith('/identify'):
            self.identify_calls += 1
            hook, self.hook = self.hook, None
            return Response(self.bodies.popleft(), hook=hook)
        self.stamps.append(dict(kwargs['json']))
        # Most fixtures use successful requests; retain the final status.
        status = self.webhook_statuses[0]
        if len(self.webhook_statuses) > 1:
            self.webhook_statuses.popleft()
        return Response(status=status)


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr('wyoming_tee.dispatch.time.time', lambda: clock.now)
    monkeypatch.setattr('wyoming_tee.dispatch.time.monotonic', lambda: clock.mono)

    async def inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(asyncio, 'to_thread', inline)
    return clock


def accepted(**overrides):
    result = dict(status='accepted', user_id='alice', confidence=0.93, enforced=True)
    result.update(overrides)
    return result


def dispatcher(session, **overrides):
    return IdentityDispatcher(
        tee_config(1, embed_url='http://embed.test/identify',
                   ha_webhook_url='http://ha.test/hook', **overrides),
        session=session,
    )


async def process(worker, *, source_ts=1000.0, device_id='test-satellite'):
    await worker.process(Utterance((b'\x00\x00',), 16000, 2, 1),
                         device_id=device_id, utterance_ts=source_ts)


@pytest.mark.asyncio
@pytest.mark.parametrize('shadow', [True, False])
async def test_accepted_versioned_additive_envelope(clock, shadow):
    session = Session(accepted(device_id='test-satellite'))
    await process(dispatcher(session, shadow=shadow))
    stamp, = session.stamps
    assert stamp == dict(
        schema_version=1, status='accepted', device_id='test-satellite',
        turn_id=stamp['turn_id'], turn_id_scope='tee-local', user_id='alice',
        confidence=0.93, source_ts=1000.0, ts=1000.0, enforced=not shadow,
    )
    assert uuid.UUID(hex=stamp['turn_id']).hex == stamp['turn_id']
    assert json.loads(json.dumps(stamp, allow_nan=False)) == stamp


@pytest.mark.asyncio
@pytest.mark.parametrize('status', ['unknown', 'uncertain', None, [], {}, 'unsupported'])
async def test_unknown_uncertain_or_missing_status_never_promotes_candidate(clock, status):
    body = accepted(status=status)
    if status is None:
        del body['status']
    session = Session(body)
    await process(dispatcher(session, shadow=False))
    stamp, = session.stamps
    assert stamp['status'] == (status if status in ('unknown', 'uncertain') else 'unknown')
    assert stamp['user_id'] == 'unknown'
    assert stamp['enforced'] is False


@pytest.mark.asyncio
async def test_accepted_unknown_is_neutral(clock):
    session = Session(accepted(user_id='unknown'))
    await process(dispatcher(session))
    assert session.stamps[0]['status'] == 'unknown'


@pytest.mark.asyncio
@pytest.mark.parametrize('body', [
    None, [], 'accepted', {},
    {'status': 'accepted', 'user_id': 'alice'},
    {'status': 'accepted', 'confidence': 0.93},
    accepted(user_id=True), accepted(user_id=''), accepted(user_id='alice|accepted'),
    accepted(user_id='alice\n'), accepted(user_id='x' * 65),
    accepted(confidence='0.93'), accepted(confidence=True),
    accepted(confidence=float('nan')), accepted(confidence=float('inf')),
    accepted(confidence=-float('inf')), accepted(confidence=1.01),
    accepted(confidence=-1.01), accepted(confidence=10**400),
    accepted(device_id='other-device'), accepted(enforced='true'),
])
async def test_malformed_results_are_not_posted(clock, body):
    session = Session(body)
    await process(dispatcher(session))
    assert session.identify_calls == 1
    assert session.stamps == []


@pytest.mark.asyncio
@pytest.mark.parametrize('source_ts', [
    None, True, '1000', 0, -1, float('nan'), float('inf'), 10**400, 994.999, 1000.001,
])
async def test_missing_stale_future_or_malformed_source_is_not_dispatched(clock, source_ts):
    session = Session(accepted())
    await process(dispatcher(session), source_ts=source_ts)
    assert session.identify_calls == 0
    assert session.stamps == []


@pytest.mark.asyncio
@pytest.mark.parametrize('device_id', ['', '  ', None, 'x' * 129])
async def test_invalid_device_is_not_dispatched(clock, device_id):
    session = Session(accepted())
    await process(dispatcher(session), device_id=device_id)
    assert session.identify_calls == 0
    assert session.stamps == []


@pytest.mark.asyncio
async def test_result_delayed_past_source_deadline_is_not_posted(clock):
    async def delay():
        clock.advance(5.001)

    session = Session(accepted(), hook=delay)
    await process(dispatcher(session))
    assert session.stamps == []


@pytest.mark.asyncio
async def test_monotonic_deadline_cannot_be_extended_by_wall_clock_rollback(clock):
    async def delay():
        clock.mono += 6
        # Wall time still reports a fresh source. Monotonic time must veto it.

    session = Session(accepted(), hook=delay)
    await process(dispatcher(session))
    assert session.stamps == []


@pytest.mark.asyncio
async def test_webhook_retry_expires_without_restamping(clock, monkeypatch):
    async def expire(_delay):
        clock.advance(5.001)

    monkeypatch.setattr(asyncio, 'sleep', expire)
    session = Session(accepted(), webhook_statuses=(503, 200))
    await process(dispatcher(session))
    assert len(session.stamps) == 1
    assert session.stamps[0]['source_ts'] == session.stamps[0]['ts'] == 1000


@pytest.mark.asyncio
async def test_replay_out_of_order_and_device_isolation(clock):
    session = Session(accepted(), accepted(), accepted())
    worker = dispatcher(session)
    await process(worker)
    await process(worker)  # Same source: no new ID and no second HTTP request.
    clock.advance(1)
    await process(worker, source_ts=1001)
    await process(worker, source_ts=1000.5)  # Older, but still within the TTL.
    await process(worker, source_ts=1001, device_id='other-satellite')
    assert session.identify_calls == len(session.stamps) == 3
    assert len({s['turn_id'] for s in session.stamps}) == 3
    assert [s['source_ts'] for s in session.stamps] == [1000, 1001, 1001]


@pytest.mark.asyncio
@pytest.mark.parametrize('newest_result', [accepted(), None, 'at_capacity'])
async def test_newer_turn_invalidates_inflight_result_even_if_new_result_missing(clock, newest_result):
    entered, release = asyncio.Event(), asyncio.Event()

    async def pause():
        entered.set()
        await release.wait()

    session = Session(accepted(), newest_result, hook=pause)
    worker = dispatcher(session, max_identity_tasks=1)
    if newest_result == 'at_capacity':
        proxy = TeeProxy(worker.config, worker)
        def dispatch():
            proxy.dispatch(Utterance((bytes(2),), 16000, 2, 1), device_id='test-satellite',
                           utterance_ts=clock.now, capture_user='')
        dispatch()
        try:
            await asyncio.wait_for(entered.wait(), timeout=1)
            clock.advance(1)
            dispatch()
        finally:
            release.set()
            await proxy.close()
        assert session.identify_calls == 1
        assert not session.stamps
        return
    old = asyncio.create_task(process(worker))
    await asyncio.wait_for(entered.wait(), timeout=1)
    try:
        clock.advance(1)
        await process(worker, source_ts=1001)
    finally:
        release.set()
        await asyncio.wait_for(old, timeout=1)
    assert len(session.stamps) == (1 if newest_result is not None else 0)
    assert all(s['source_ts'] == 1001 for s in session.stamps)


@pytest.mark.asyncio
async def test_source_tracking_is_bounded_and_expires(clock):
    session = Session(*[accepted() for _ in range(257)])
    worker = dispatcher(session)
    for index in range(257):
        await process(worker, device_id=f'synthetic-{index}')
    assert session.identify_calls == 256
    clock.advance(5.001)
    await process(worker, source_ts=clock.now, device_id='synthetic-256')
    assert session.identify_calls == 257


@pytest.mark.asyncio
async def test_retry_of_superseded_turn_stops_without_a_second_old_post(clock, monkeypatch):
    session = Session(accepted(), accepted(), webhook_statuses=(503, 200, 200))
    worker = dispatcher(session)

    async def newer_turn(_delay):
        clock.advance(1)
        await process(worker, source_ts=1001)

    monkeypatch.setattr(asyncio, 'sleep', newer_turn)
    await process(worker)
    assert [s['source_ts'] for s in session.stamps] == [1000, 1001]
