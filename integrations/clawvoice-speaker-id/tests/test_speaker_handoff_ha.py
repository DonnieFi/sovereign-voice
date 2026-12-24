"""Evaluate the repository YAML/Jinja contract, NOT a live HA integration test.

YAML and Jinja are optional test tools (not speaker-ID runtime dependencies).
No household audio, running HA, network, or actual secrets are used.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

yaml = pytest.importorskip('yaml')
jinja2 = pytest.importorskip('jinja2')
from jinja2.nativetypes import NativeEnvironment

from wyoming_tee.dispatch import STAMP_MAX_AGE_SECONDS, STAMP_SCHEMA_VERSION


class PackageLoader(yaml.SafeLoader):
    pass


PackageLoader.add_constructor('!secret', lambda loader, node: loader.construct_scalar(node))
PACKAGE_PATH = Path(__file__).resolve().parents[3] / 'ha/packages/sovereign_speaker_id.yaml'


class Package:
    def __init__(self):
        self.yaml = yaml.load(PACKAGE_PATH.read_text(), Loader=PackageLoader)
        self.automation = self.yaml['automation'][0]
        self.states = {
            f'input_text.{key}': value.get('initial', 'unknown')
            for key, value in self.yaml['input_text'].items()
        }
        self.now = 1001.0
        self.env = NativeEnvironment(undefined=jinja2.StrictUndefined)
        self.env.filters['regex_match'] = lambda value, pattern: re.match(pattern, value) is not None
        self.env.globals.update(
            states=lambda entity: self.states.get(entity, 'unknown'),
            now=lambda: datetime.fromtimestamp(self.now, timezone.utc),
            as_timestamp=lambda value: value.timestamp(),
        )

    def render(self, template, **context):
        return self.env.from_string(str(template).strip()).render(**context)

    def receive(self, stamp):
        context = dict(self.automation['variables'], trigger=SimpleNamespace(json=stamp))
        # Model only the ordered template-condition and helper writes. Actual HA
        # admission, queue scheduling, persistence and service calls are untested.
        for action in self.automation['action']:
            if action.get('condition') == 'template':
                if not self.render(action['value_template'], **context):
                    return False
            else:
                assert action['action'] == 'input_text.set_value'
                value = str(self.render(action['data']['value'], **context))
                helper = action['target']['entity_id']
                assert len(value) <= self.yaml['input_text'][helper.split('.')[1]]['max']
                self.states[helper] = value
        return True

    def sensor(self, unique_id):
        sensors = self.yaml['template'][0]['sensor']
        sensor = next(s for s in sensors if s['unique_id'] == unique_id)
        return self.render(sensor['state'])

    def assert_neutral(self):
        assert self.sensor('sovereign_speaker_status') == 'unknown'
        assert self.sensor('sovereign_speaker_name') == 'Unknown'
        assert self.states['input_text.sovereign_last_speaker_name'] == 'Unknown'
        assert self.states['input_text.sovereign_last_speaker'].startswith('unknown|unknown|Unknown|')


def stamp(**overrides):
    value = dict(schema_version=1, device_id='sovereign-voice', turn_id='a' * 32,
                 turn_id_scope='tee-local', source_ts=1000.0, ts=1000.0,
                 status='accepted', user_id='alice', confidence=0.93, enforced=False)
    value.update(overrides)
    return value


def test_example_schema_matches_producer_and_guards_inside_queue():
    package = Package()
    assert STAMP_SCHEMA_VERSION == 1
    assert package.automation['variables']['max_age_seconds'] == STAMP_MAX_AGE_SECONDS
    assert package.automation['mode'] == 'queued'
    assert package.automation['action'][0]['condition'] == 'template'
    assert 'condition' not in package.automation
    assert package.automation['trigger'][0]['local_only'] is True
    assert package.automation['trigger'][0]['allowed_methods'] == ['POST']
    # Restart must not restore a legacy global identity; diagnostic high-water
    # marks may restore, not reset unconditionally to zero.
    assert 'initial' not in package.yaml['input_text']['sovereign_speaker_source_ts']
    package.assert_neutral()


@pytest.mark.parametrize('status,uid', [('accepted', 'alice'), ('unknown', 'unknown'),
                                      ('uncertain', 'unknown')])
def test_valid_classification_is_only_a_diagnostic_and_preserves_source(status, uid):
    package = Package()
    assert package.receive(stamp(status=status, user_id=uid))
    assert package.states['input_text.sovereign_speaker_source_ts'] == '1000.0'
    assert package.states['input_text.sovereign_speaker_turn_id'] == 'a' * 32
    assert package.states['input_text.sovereign_speaker_device_id'] == 'sovereign-voice'
    assert package.states['input_text.sovereign_speaker_result_status'] == status
    assert package.states['input_text.sovereign_last_speaker'].endswith('|1000.0')
    package.assert_neutral()
    package.now = 1005.001
    assert package.sensor('sovereign_speaker_diagnostic_status') == 'unknown'
    package.assert_neutral()


def test_receiver_rejects_duplicate_delayed_out_of_order_and_wrong_device():
    package = Package()
    assert package.receive(stamp())
    assert not package.receive(stamp())  # exact retry/replay
    assert not package.receive(stamp(turn_id='b' * 32, source_ts=999.5, ts=999.5))
    assert not package.receive(stamp(turn_id='b' * 32, device_id='other-device'))
    assert package.receive(stamp(turn_id='b' * 32, source_ts=1001.0, ts=1001.0))
    package.now = 1006.001
    assert not package.receive(stamp(turn_id='c' * 32, source_ts=1001.0, ts=1001.0))
    package.assert_neutral()


@pytest.mark.parametrize('missing', [
    'schema_version', 'status', 'device_id', 'turn_id', 'turn_id_scope',
    'source_ts', 'ts', 'user_id', 'confidence', 'enforced',
])
def test_receiver_rejects_missing_fields_without_changing_state(missing):
    package = Package()
    body = stamp()
    del body[missing]
    before = dict(package.states)
    assert not package.receive(body)
    assert package.states == before
    package.assert_neutral()


@pytest.mark.parametrize('body', [
    None, [], 'invalid', {},
    stamp(schema_version=True), stamp(schema_version=2), stamp(schema_version='1'),
    stamp(schema_version=1.0), stamp(turn_id=''), stamp(turn_id=42),
    stamp(turn_id='a' * 32 + '\n'), stamp(turn_id_scope='ha-assist'),
    stamp(source_ts=True, ts=True), stamp(source_ts='1000', ts='1000'),
    stamp(source_ts=float('nan')), stamp(source_ts=float('inf')),
    stamp(source_ts=1001.01, ts=1001.01), stamp(source_ts=995.999, ts=995.999),
    stamp(ts=1000.1), stamp(ts=True), stamp(status='unsupported'), stamp(status=[]),
    stamp(user_id='unknown'), stamp(status='unknown', user_id='alice'),
    stamp(user_id='alice|accepted'), stamp(user_id='alice\n'),
    stamp(confidence=True), stamp(confidence='0.93'), stamp(confidence=float('nan')),
    stamp(confidence=float('inf')), stamp(confidence=-1.01), stamp(confidence=1.01),
    stamp(enforced='false'),
])
def test_receiver_rejects_malformed_legacy_or_uncorrelatable_envelopes(body):
    package = Package()
    before = dict(package.states)
    assert not package.receive(body)
    assert package.states == before
    package.assert_neutral()


@pytest.mark.asyncio
async def test_actual_dispatcher_envelope_passes_repository_package(monkeypatch):
    import asyncio
    from .test_speaker_handoff import Session, accepted, dispatcher, process

    async def inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr('wyoming_tee.dispatch.time.time', lambda: 1000.0)
    monkeypatch.setattr(asyncio, 'to_thread', inline)
    session = Session(accepted())
    await process(dispatcher(session), device_id='sovereign-voice')
    stamp, = session.stamps
    package = Package()
    assert package.receive(stamp)
    assert not package.receive(stamp)
    package.assert_neutral()
