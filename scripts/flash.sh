#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/esphome-env.sh"
python3 "$ROOT/scripts/firmware_assets.py"
DEVICE="${1:-${ESPHOME_DEVICE:-}}"
cd "$ROOT/firmware"
if [[ -n "$DEVICE" ]]; then
  "$ESPHOME_BIN" run sovereign-voice.yaml --device "$DEVICE"
else
  "$ESPHOME_BIN" run sovereign-voice.yaml
fi
