#!/usr/bin/env python3
"""Bounded Wyoming replay; measures client wall time, NOT wake-to-playback.

Uses the existing Wyoming client dependency. Never loads an inference model.
Audio is sent in a burst; this isolates STT and is not a live microphone test.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import time
import wave


def resource_snapshot(pid, proc=Path('/proc')):
    """Observe a nominated local process, never its command line or environment."""
    process = proc / str(pid)
    # comm can contain spaces and ')'; remaining fields start at field 3.
    fields = (process / 'stat').read_text().rsplit(')', 1)[1].split()
    counters = {name: int(fields[index]) for name, index in
                [('minor_faults', 7), ('major_faults', 9),
                 ('user_ticks', 11), ('system_ticks', 12)]}
    memory = {}
    for line in (process / 'status').read_text().splitlines():
        if line.startswith(('VmRSS:', 'VmSwap:')):
            key, value, unit = line.split()
            if unit != 'kB':
                raise ValueError('unexpected process memory unit')
            memory[key.rstrip(':') + '_kib'] = int(value)
    io = {}
    try:
        for line in (process / 'io').read_text().splitlines():
            key, value = line.split(':', 1)
            if key in ('read_bytes', 'write_bytes'):
                io[key] = int(value)
    except PermissionError:
        pass
    host = {}
    for line in (proc / 'vmstat').read_text().splitlines():
        key, value = line.split()
        if key in ('pgmajfault', 'pswpin', 'pswpout'):
            host[key] = int(value)
    return dict(pid=pid, start_ticks=int(fields[19]), counters=counters,
                memory=memory, io=io, host_counters=host)


def resource_delta(before, after, ticks_per_second):
    """Counters bracket the whole request, not just audio-stop -> transcript."""
    if (before['pid'], before['start_ticks']) != (after['pid'], after['start_ticks']):
        return {'available': False, 'reason': 'process_replaced'}
    changes = {}
    for group in ('counters', 'io', 'host_counters'):
        changes[group] = {key: after[group][key] - value
                          for key, value in before[group].items() if key in after[group]}
        if any(value < 0 for value in changes[group].values()):
            return {'available': False, 'reason': 'counter_reset'}
    cpu = changes['counters']
    return dict(available=True, pid=before['pid'], scope='whole_replay_request',
                process_counter_delta=cpu,
                process_cpu_seconds=round((cpu['user_ticks'] + cpu['system_ticks']) / ticks_per_second, 4),
                process_io_delta=changes['io'], memory_before=before['memory'],
                memory_after=after['memory'], host_counter_delta=changes['host_counters'],
                host_counters_are_system_wide=True, establishes_delay_cause=False)


def read_audio(path):
    with wave.open(str(path), 'rb') as wav:
        if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels(), wav.getcomptype()) != (16000, 2, 1, 'NONE'):
            raise ValueError('expected uncompressed 16 kHz mono PCM16 WAV')
        return wav.readframes(wav.getnframes())


def result(port, elapsed, text, expected, budget):
    return dict(port=port, metric='audio_stop_to_transcript', seconds=round(elapsed, 4),
                text=text, transcript_ok=bool(text.strip()) and (expected is None or text.strip() == expected),
                stt_budget_s=budget, within_stt_budget=elapsed <= budget,
                wake_to_playback_verified=False)


async def probe(args):
    from wyoming.client import AsyncTcpClient
    from wyoming.audio import AudioStart, AudioChunk, AudioStop
    from wyoming.asr import Transcribe
    pcm = read_audio(args.wav)
    async with AsyncTcpClient(args.host, args.port) as client:
        await client.write_event(Transcribe(language='en').event())
        await client.write_event(AudioStart(rate=16000, width=2, channels=1).event())
        for offset in range(0, len(pcm), 3200):
            await client.write_event(AudioChunk(audio=pcm[offset:offset+3200], rate=16000, width=2, channels=1).event())
        start = time.perf_counter()
        await client.write_event(AudioStop().event())
        while True:
            event = await client.read_event()
            if event is None:
                raise RuntimeError('disconnected before transcript')
            if event.type == 'error':
                raise RuntimeError('server returned an error')
            if event.type == 'transcript':
                return result(args.port, time.perf_counter()-start, event.data.get('text', ''), args.expected, args.stt_budget)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wav')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=10301)
    parser.add_argument('--expected')
    parser.add_argument('--stt-budget', type=float, default=2.0)
    parser.add_argument('--timeout', type=float, default=25.0)
    parser.add_argument('--pid', type=int, help='observe nominated local STT PID counters (no model load)')
    args = parser.parse_args()
    if not 0 < args.timeout <= 30 or args.stt_budget <= 0 or (args.pid is not None and args.pid <= 0):
        parser.error('timeout must be in (0, 30]; STT budget and optional PID must be positive')
    resources = {}
    async def bounded():
        before = resource_snapshot(args.pid) if args.pid is not None else None
        try:
            return await asyncio.wait_for(probe(args), args.timeout)
        finally:
            if before is not None:
                try:
                    resources.update(resource_delta(before, resource_snapshot(args.pid), os.sysconf('SC_CLK_TCK')))
                except (OSError, ValueError, IndexError):
                    resources.update(available=False, reason='process_snapshot_unavailable')
    try:
        measured = asyncio.run(bounded())
    except (TimeoutError, RuntimeError, OSError, ValueError, wave.Error) as exc:
        print(json.dumps(dict(error=str(exc) or type(exc).__name__, port=args.port,
                              **({'resources': resources} if resources else {}))))
        raise SystemExit(1)
    if resources:
        measured['resources'] = resources
    print(json.dumps(measured), flush=True)
    raise SystemExit(0 if measured['transcript_ok'] and measured['within_stt_budget'] else 1)


if __name__ == '__main__':
    main()
