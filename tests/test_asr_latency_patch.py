"""Public audio-stop handler must include lazy transcript work in reported time.

No model loaded, no service started. The tiny synthetic engine advances a
controlled clock only when its result is iterated, reproducing the real pattern.
"""
import ast
import asyncio
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

def handler_type(source):
    np = pytest.importorskip('numpy')
    class Clock:
        now = 100.0
        def perf_counter(self):
            return self.now
    clock = Clock()
    class BaseHandler:
        def __init__(self, reader, writer):
            self.sent = []
        async def write_event(self, event):
            self.sent.append(event)
    class EventKind:
        def __init__(self, name):
            self.name = name
        def is_type(self, name):
            return self.name == name
        def from_event(self, event):
            return SimpleNamespace(rate=event.data['rate'], channels=event.data['channels'],
                                   width=event.data['width'], audio=event.payload)
    class Transcript:
        def __init__(self, text):
            self.text = text
        def event(self):
            return {'type': 'transcript', 'text': self.text}
    tree = ast.parse(source)
    defs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))
            and n.name in ('extract_text', 'OnnxAsrEventHandler')]
    namespace = dict(time=clock, np=np, asyncio=asyncio, threading=threading,
                     ThreadPoolExecutor=ThreadPoolExecutor, MAX_AUDIO_BYTES=32000, LOG=logging.getLogger('test.asr.timer'),
                     STREAM_LOG=logging.getLogger('test.asr.stream'),
                     AsyncEventHandler=BaseHandler, Event=object,
                     AudioStart=EventKind('audio-start'), AudioChunk=EventKind('audio-chunk'),
                     AudioStop=EventKind('audio-stop'), Transcript=Transcript,
                     EXPECTED_SAMPLE_RATE=16000, DEFAULT_ENDPOINT_MS=500, MIN_AUDIO_MS=200)
    exec(compile(ast.Module(body=defs, type_ignores=[]), '<real-asr-handler>', 'exec'), namespace)
    return namespace['OnnxAsrEventHandler'], clock


def measured_inference(source, caplog):
    handler_cls, clock = handler_type(source)
    class Model:
        def recognize(self, audio):
            def lazy():
                clock.now += 2.0
                yield SimpleNamespace(text='the expected transcript')
            return lazy()
    handler = handler_cls(Model(), None, None, 'test')
    handler.audio_data = bytearray(16000)
    handler.start_time = 100.0
    with caplog.at_level(logging.INFO, logger='test.asr.timer'):
        assert asyncio.run(handler.handle_event(SimpleNamespace(type='audio-stop')))
    assert handler.sent == [{'type': 'transcript', 'text': 'the expected transcript'}]
    record = [r for r in caplog.records if r.name == 'test.asr.timer' and 'ASR RESULT' in r.msg][-1]
    return record.args[2], record.args[3]


def test_regression_harness_detects_original_underreported_lazy_work(caplog, original_asr):
    assert measured_inference(original_asr, caplog) == (0.0, 0.0)


def test_source_pinned_patch_reports_real_completion(patched_asr, caplog):
    assert measured_inference(patched_asr, caplog) == (2.0, 2.0)

    assert 'the expected transcript' not in caplog.text


def audio(kind, payload=b'', **attributes):
    data = {'rate': 16000, 'width': 2, 'channels': 1, **attributes}
    return SimpleNamespace(type='audio-' + kind, payload=payload, data=data)


async def send(handler, *events):
    for event in events:
        assert await handler.handle_event(event)


@pytest.mark.parametrize('invalid', [
    [audio('start', rate=8000), audio('chunk', bytes(12000), rate=8000)],
    [audio('start'), audio('chunk', bytes(12000), width=1)],
    [audio('start'), audio('chunk', bytes(12000), channels=2)],
    [audio('start'), audio('chunk', b'x')],
    [audio('start'), audio('chunk', bytes(32000)), audio('chunk', b'xx')],
    [audio('start'), SimpleNamespace(type='audio-chunk', data={}, payload=b'')],
    [SimpleNamespace(type='audio-start', data={}, payload=b'')],
    [],
])
def test_bad_recording_discards_its_tail_and_recovers(patched_asr, invalid):
    calls = []
    def recognize(samples):
        calls.append(len(samples))
        return 'only the next turn'
    handler_cls, _ = handler_type(patched_asr)
    handler = handler_cls(SimpleNamespace(recognize=recognize), None, None, 'test')

    async def exercise():
        tail = [audio('chunk', bytes(12000)), audio('stop')]
        await send(handler, *invalid, *tail)
        assert not calls
        await send(handler, audio('start'), *tail)
        assert calls == [6000]
        assert [r['text'] for r in handler.sent] == ['', 'only the next turn']
    asyncio.run(exercise())


def test_cancelled_client_cannot_overlap_or_exhaust_the_worker(patched_asr, caplog):
    started = threading.Event()
    release = threading.Event()
    calls = []
    def recognize(_):
        calls.append(threading.get_ident())
        if len(calls) == 1:
            started.set()
            assert release.wait(3)
        yield SimpleNamespace(text='private phrase')
    handler_cls, _ = handler_type(patched_asr)
    first, next_request, busy = [handler_cls(SimpleNamespace(recognize=recognize), None, None, 'test')
                                 for _ in range(3)]
    events = [audio('start'), audio('chunk', bytes(12000)), audio('stop')]
    async def exercise():
        task = asyncio.create_task(send(first, *events))
        try:
            assert await asyncio.to_thread(started.wait, 1)
            assert calls[0] != threading.get_ident()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            queued = asyncio.create_task(send(next_request, *events))
            await asyncio.sleep(0)
            queued.cancel()
            with pytest.raises(asyncio.CancelledError):
                await queued
            # Even a cancelled queue entry holds its slot until the worker
            # drains it. A disconnect storm must never grow a hidden queue.
            await asyncio.sleep(0)
            await asyncio.wait_for(send(busy, *events), 1)
            assert len(calls) == 1 and busy.sent[0]['text'] == ''
        finally:
            release.set()
        async def retry():
            while not next_request.sent or not next_request.sent[-1]['text']:
                await asyncio.sleep(0.01)
                await send(next_request, *events)
        await asyncio.wait_for(retry(), 2)
        assert len(calls) == 2 and calls[0] == calls[1]
        assert next_request.sent[-1]['text'] == 'private phrase' and not first.sent
    asyncio.run(exercise())
    assert 'private phrase' not in caplog.text


def test_iterator_errors_are_distinct_from_silence_and_redacted(patched_asr, caplog):
    def recognize(_):
        yield SimpleNamespace(text='private partial')
        raise ValueError('private payload')
    handler_cls, _ = handler_type(patched_asr)
    handler = handler_cls(SimpleNamespace(recognize=recognize), None, None, 'test')
    asyncio.run(send(handler, audio('start'), audio('chunk', bytes(12000)), audio('stop')))
    assert handler.sent[0]['text'] == ''
    assert 'ASR FAILURE' in caplog.text and 'ValueError' in caplog.text
    assert 'private' not in caplog.text
