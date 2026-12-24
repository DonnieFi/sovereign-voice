# Parakeet CPU backend

The source fixture is the unmodified MIT-licensed wrapper from Luca Chiabrera’s [wyoming-onnx-asr](https://github.com/chiabre/wyoming-onnx-asr) at `dae7763c74284b091bb230cdffe354fe9c2d77ac`. Keep the adjacent license. Tests apply the combined patch to a temporary copy. It selects the configured local model directory, exposes INT8 selection and includes lazy transcription in inference timing.

Send an audio-start marker followed by mono, 16 kHz, little-endian PCM16 chunks and an audio-stop marker. An unsupported format, partial sample or recording over 10 MiB invalidates the whole recording. The handler returns an empty transcript for a rejected turn and accepts a fresh start. One worker serves the shared model with room for one waiting turn. Additional turns receive an empty result and a busy diagnostic. Cancelled queue entries retain their slot until drained. Normal logs include timing and length. Engine failures record the exception class and omit the transcript and exception message.

For a fresh installation, from the project root:

```sh
git clone https://github.com/chiabre/wyoming-onnx-asr vendor/wyoming-onnx-asr
cd vendor/wyoming-onnx-asr
git checkout --detach dae7763c74284b091bb230cdffe354fe9c2d77ac
git apply ../../integrations/wyoming-onnx-asr/sovereign.patch
sha256sum --check ../../integrations/wyoming-onnx-asr/patched.sha256
```

For an existing checkout, compare its checksum to the previously installed release before upgrading. Apply the new patch to a fresh copy of the pinned original in a temporary directory, check its digest against the new manifest and keep a private backup of the prior wrapper. Replace the wrapper atomically, restart the service and verify its Wyoming description. Never stack patches. Install the upstream CPU dependencies into its `.venv` with onnx-asr 0.12.0 and provide Parakeet v2 weights at `models/parakeet-v2` under the project root. Run `scripts/run-wyoming-onnx-asr.sh` from the project. It requires the verified wrapper and defaults to INT8 on loopback port 10300. Set `SOVEREIGN_ASR_QUANTIZATION=none` for full precision. Compare cold, idle and warm results with the [performance guide](../../docs/performance.md).
