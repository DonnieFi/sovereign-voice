"""Ensure STT-only timing cannot claim the full puck acceptance target."""
import importlib.util
from pathlib import Path
import wave

import pytest

spec = importlib.util.spec_from_file_location('stt_probe', Path(__file__).resolve().parents[1] / 'scripts/stt_latency_probe.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_budget_and_transcript_are_independent():
    measured = probe.result(10301, 2.1, 'wrong', 'expected', 2)
    assert not measured['within_stt_budget']
    assert not measured['transcript_ok']
    assert not measured['wake_to_playback_verified']
    assert not probe.result(10300, .5, ' ', None, 2)['transcript_ok']
    assert probe.result(10300, .5, 'expected', 'expected', 2)['transcript_ok']


def test_rejects_audio_server_cannot_interpret(tmp_path):
    path = tmp_path / 'wrong-rate.wav'
    with wave.open(str(path), 'wb') as wav:
        wav.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        wav.writeframes(b'\0\0' * 800)
    with pytest.raises(ValueError, match='16 kHz'):
        probe.read_audio(path)


def fake_proc(root, *, start=100, user=10, system=3, major=2):
    process = root / '123'
    process.mkdir(exist_ok=True)
    fields = ['0'] * 22
    for index, value in [(7, 4), (9, major), (11, user), (12, system), (19, start)]:
        fields[index] = str(value)
    (process / 'stat').write_text('123 (a process ) name) ' + ' '.join(fields))
    (process / 'status').write_text('Name:\tignored\nVmRSS:\t2048 kB\nVmSwap:\t512 kB\n')
    (process / 'io').write_text('rchar: 99\nread_bytes: 4096\nwrite_bytes: 0\n')
    (root / 'vmstat').write_text('pgmajfault 100\npswpin 20\npswpout 5\nnr_dirty 1\n')
    return probe.resource_snapshot(123, root)


def test_resource_counters_and_scope_are_explicit(tmp_path):
    before = fake_proc(tmp_path)
    after = fake_proc(tmp_path, user=110, system=13, major=7)
    value = probe.resource_delta(before, after, 100)
    assert value['process_cpu_seconds'] == 1.1
    assert value['process_counter_delta']['major_faults'] == 5
    assert value['memory_after'] == {'VmRSS_kib': 2048, 'VmSwap_kib': 512}
    assert value['process_io_delta'] == {'read_bytes': 0, 'write_bytes': 0}
    assert value['scope'] == 'whole_replay_request'
    assert value['host_counters_are_system_wide']
    assert not value['establishes_delay_cause']


def test_refuse_resource_deltas_after_pid_reuse(tmp_path):
    before = fake_proc(tmp_path)
    after = fake_proc(tmp_path, start=101)
    assert probe.resource_delta(before, after, 100) == {'available': False, 'reason': 'process_replaced'}


def test_refuse_negative_counter_deltas(tmp_path):
    before = fake_proc(tmp_path)
    after = fake_proc(tmp_path, user=9)
    assert probe.resource_delta(before, after, 100) == {'available': False, 'reason': 'counter_reset'}
