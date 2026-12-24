# Reproducing the voice review

These checks run against the four voice repositories. They use synthetic inputs, recording providers and test-only state. The two HTTP fixtures bind to ephemeral ports on 127.0.0.1. No hardware, real configuration, external speech service, paired home, household history or Family Pack installation is needed.

## Expected results

Use the four matching source trees. From the scratch directory described below, run `node properties.mjs`, `node history.mjs`, `"$HA_PY" -B ha-cases.py --fixed` and `node admission.mjs --fixed`. All four commands should exit zero. Without the two explicit switches the scripts check for historical failure behaviour.

## Setup

Use Node 24.22.1. Point `REVIEW_ROOT` at a disposable directory with the four clean source trees named `sovereign-voice`, `openclaw-assist-bridge`, `openclaw-home-assistant` and `esphome-claw-node`. Install the Gateway’s SDK dependency in its source copy. Set `HA_PY` to a Python 3.14 interpreter with the companion’s locked test requirements and `ESP_PY` to an interpreter with ESPHome 2026.11.2. Run the following from this checks directory. Keep the temporary test copy outside the source trees.

```sh
scratch="$(mktemp -d)"
cp ./*.py ./*.mjs "$scratch/"
cd "$scratch"
npm install --ignore-scripts --no-fund --no-audit --no-save @anomaly/tear@0.3.1
node properties.mjs
node history.mjs
"$HA_PY" -B ha-cases.py --fixed
node admission.mjs --fixed
```

The checks use synthetic data only. Supply the SDK and Python environments described above; no local deployment files, tokens or audio are needed.
