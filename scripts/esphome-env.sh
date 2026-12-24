# Shared by the build, log and flash entry points.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ESPHOME_BIN="${ESPHOME_BIN:-$(command -v esphome || true)}"
if [[ ! -x "$ESPHOME_BIN" ]]; then
  echo "Set ESPHOME_BIN to an ESPHome 2026.11.x executable" >&2
  exit 1
fi
