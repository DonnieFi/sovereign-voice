#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export CUDA_VISIBLE_DEVICES=""

exec "$ROOT/.venv-piper/bin/python" -m wyoming_piper \
  --voice "${SOVEREIGN_PIPER_VOICE:-en_US-lessac-medium}" \
  --uri "${SOVEREIGN_PIPER_URI:-tcp://0.0.0.0:10200}" \
  --data-dir "$ROOT/models/piper" \
  --download-dir "$ROOT/models/piper"
