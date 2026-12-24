# Provide a local wake model

The original Hey Bernie model was trained for personal, non-commercial use. See the [offline qualification report](../../../docs/hey-bernie-qualification-report.html). The weights, training data and recordings are not distributed in this source preview.

Before building the standard or hybrid firmware, place a compatible **streaming microWakeWord v2** model you have permission to use at `firmware/wake-words/hey-bernie/hey_bernie.tflite`. If using another wake phrase, supply its matching JSON manifest at `hey_bernie.json` in this directory. Keep the manifest's `model` field consistent with the local filename and use the correct threshold, tensor arena, feature step, author and attribution for that model. Do not reuse the original thresholds without testing. The internal ESPHome ID stays `hey_bernie`.

Use your actual phrase in manual checks. The historical wake acceptance tests specifically look for Hey Bernie. Do not claim the old model's results for new weights. Keep private weights, enrollment data and generated firmware out of Git.
