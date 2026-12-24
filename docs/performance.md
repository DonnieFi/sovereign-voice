# Measuring voice performance

Use the same consented 16 kHz mono PCM16 WAV and expected transcript for each backend. Run serially on the speech host. Use a Python environment with Wyoming installed.

```sh
python3 scripts/stt_latency_probe.py sample.wav --port 10300 --expected "what time is it"
python3 scripts/stt_latency_probe.py sample.wav --port 10301 --expected "what time is it"
```

Record cold startup, first request after idle, and at least 20 warm requests separately. Compare median and p95, exact transcript matches, errors, CPU, RSS, swap and page faults. Supply `--pid` for process counters after verifying the ASR process. The default STT budget is two seconds. Repeat with a slow or unavailable classifier. The tee must preserve the wire bytes and return the transcript without waiting for diagnostics.

The probe measures audio-stop to transcript. For the physical eight-second target, measure wake to first meaningful audible answer on the board in both modes. Verify interruption, mute, two consecutive speakers, a second device, reconnection and guest fallback. Never count a chime, successful HTTP response or generated URI as audible proof.
