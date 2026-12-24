#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Run ASR on CPU so the GPU is reserved for the conversation model.
# CUDA_VISIBLE_DEVICES is cleared because onnx-asr loads its VAD model
# without honouring --cpu.
export CUDA_VISIBLE_DEVICES=""

cd "$ROOT/vendor/wyoming-onnx-asr"
sha256sum --check "$ROOT/integrations/wyoming-onnx-asr/patched.sha256"
exec .venv/bin/python wyoming_onnx_asr.py \
  --cpu \
  --model parakeet-v2 \
  --model-dir "$ROOT/models/parakeet-v2" \
  --quantization "${SOVEREIGN_ASR_QUANTIZATION:-int8}" \
  --uri "${SOVEREIGN_ASR_URI:-tcp://127.0.0.1:10300}"
