#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/esphome-env.sh"
umask 077
mkdir -p "$ROOT/logs"
LOG="$ROOT/logs/serial-$(date +%Y%m%d-%H%M%S).log"
ln -sfn "$(basename "$LOG")" "$ROOT/logs/serial-latest.log"
cd "$ROOT/firmware"
echo "capturing to $LOG"
"$ESPHOME_BIN" logs sovereign-voice.yaml | tee "$LOG"
