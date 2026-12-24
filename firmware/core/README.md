# Vendored ESPHome core

Source: https://github.com/MichalZaniewicz/esphome-waveshare-esp32-s3-audio-va
Commit: 542c471f9237ea38720f536f2a54aefec7e47418 (main, one docs commit after v1.3.0)

`core.yaml` was copied from `base/core.yaml` at that commit so the device
repo builds without a separate vendor checkout. It is no longer byte-identical:
- commit `8b3fc5f` adds wake-handoff diagnostic logging only (no audio or
  wake/playback control-flow changes).
- Bernie-only wake word update replaces stock `alexa`/`okay_nabu`/`hey_jarvis`/`hey_mycroft`
  models with the local `wake-words/hey-bernie/hey_bernie.json` model (retaining
  internal `stop` and `vad`) and seeds `wake_word_threshold` from `id(hey_bernie)`.

Upstream is MIT licensed; see `LICENSE`. Do not edit this copy without recording
the change and re-running `scripts/build.sh` and `pytest tests`.

The December 12 startup update routes both connection and fallback startup
through one script. It honors diagnostic microphone disable, rechecks night
mode and boot sound after the clock settles, and guards manual Assist starts.
The ordinary Microphone Mute switch still resets at boot.

Each Assist start also generates a fresh 64-bit diagnostic turn ID shared by
the two HA events. It is local correlation data with no authorization role.

Speaker-ring reply colour feedback parses only exact leading `[sv:orange] `,
`[sv:purple] `, `[sv:pink] `, or `[sv:blue] ` markers in `on_tts_start`
(including the trailing space) for verified turns, overrides only the REPLY
phase colour (falling back from rainbow/random/fixed-palette effects such as
`Wipe`, `Fire`, `Fireworks`, `Random Twinkle`, and `Rainbow *` to `Breathe`
while keeping colour-compatible animations and day/night brightness), leaves
untagged or invalid text on the normal configured accent, and clears the
transient override on turn start, phase transitions, errors, interruptions,
disconnects, and turn end.

Current SHA-256 `d8b48b5c7ee1f9a9ee60a68a45f08be2cca43c9f12307a4c9244215980803591`.
Previous startup/locked-assets SHA-256 `28d6622fd3f4275678e2495255ffa00003020c273f260794f1ae458149f9a6c0`.
Previous locked Bernie-only SHA-256 `e2ffdd79f249dcb5723b3aa4748ba8561d9a480df5128c1c0d984e8ca893ab37`.
Previous diagnostic-baseline SHA-256: `cb24ab940c398a1297af56af1177bb3c972f86449cba037b9876b6aa0735b408`.
Original upstream SHA-256: `f2db1241012f93c902a8fdef683c3df4e65f91fd25da56e8f634c81b266ac056`.
The locked asset revision replaces external sound, Stop and VAD URLs with local files checked against firmware/assets.lock.json. The preceding Bernie-only hash was 0727ebcbe7f505cd804d18077c95a3c4901d11ba86fdb4e93a7e1bba0e91564d.
