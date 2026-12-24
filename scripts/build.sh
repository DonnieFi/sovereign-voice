#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/esphome-env.sh"
python3 "$ROOT/scripts/firmware_assets.py"
cd "$ROOT"
echo "== validator =="
python3 firmware/core/validate.py \
  firmware/core/core.yaml \
  firmware/sovereign-voice.yaml
echo "== ESPHome version =="
"$ESPHOME_BIN" version
echo "== compile =="
cd firmware
"$ESPHOME_BIN" compile sovereign-voice.yaml
