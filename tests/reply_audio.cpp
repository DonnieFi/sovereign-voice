// Host substitutes for ESPHome endpoints. Drive the installed callbacks, not a
// reimplementation of the meter. No audio data is needed for the level tests.
#include <cassert>
#include <cstdint>
#include <functional>
#include <mutex>
#include <string>
#include <vector>

using portMUX_TYPE = std::mutex;
#define portMUX_INITIALIZER_UNLOCKED {}
#define portENTER_CRITICAL(m) (m)->lock()
#define portEXIT_CRITICAL(m) (m)->unlock()
#define ESP_LOGI(...) ((void)0)

namespace esphome {
uint32_t now;
uint32_t millis() { return now; }
namespace aec_speexdsp {
constexpr int SAMPLE_RATE = 16000;
struct AECSpeexDspMetersCallback {
  virtual void process_raw(const int16_t *, size_t, uint8_t) = 0;
  virtual void process_reference(const int16_t *, size_t) = 0;
  virtual void process_output(const int16_t *, size_t) = 0;
};
struct AECSpeexDspComponent {
  AECSpeexDspMetersCallback *sink{};
  void register_meters_callback(AECSpeexDspMetersCallback *m) { sink = m; }
};
struct AECSpeexDspMetersComponent {
  unsigned raw{}, reference{}, output{}, peak{};
  float rms{};
  void process_raw(const int16_t *, size_t, uint8_t) { ++raw; }
  void process_reference(const int16_t *, size_t) { ++reference; }
  void process_output(const int16_t *, size_t) { ++output; }
  unsigned get_reference_peak() const { return peak; }
  float get_reference_rms() const { return rms; }
};
}
namespace speaker {
struct Speaker {
  std::function<void(uint32_t, int64_t)> sent;
  void add_audio_output_callback(auto cb) { sent = cb; }
};
}
namespace media_player {
enum MediaPlayerState { IDLE, MEDIA_PLAYER_STATE_ANNOUNCING };
struct MediaPlayer {
  MediaPlayerState state{IDLE};
  float volume{0.5f};
  bool muted{};
  bool is_muted() const { return muted; }
  std::function<void(MediaPlayerState)> changed;
  void add_on_state_callback(auto cb) { changed = cb; }
  void announce(bool on) { changed(state = on ? MEDIA_PLAYER_STATE_ANNOUNCING : IDLE); }
};
}
namespace switch_ {
struct Switch {
  bool state{};
  std::function<void(bool)> changed;
  void add_on_state_callback(auto cb) { changed = cb; }
};
}
namespace text_sensor {
struct TextSensor {
  std::vector<std::string> history;
  void publish_state(const char *s) { history.emplace_back(s); }
};
}
}

#include "reply_audio.h"

int main() {
  using namespace esphome;
  sv::ReplyAudio check;
  aec_speexdsp::AECSpeexDspComponent dsp;
  aec_speexdsp::AECSpeexDspMetersComponent levels;
  speaker::Speaker announcement, media;
  media_player::MediaPlayer player;
  switch_::Switch amp, timer;
  amp.state = true;
  text_sensor::TextSensor sensor;
  check.attach(&dsp, &levels, &announcement, &media, &player, &amp, &timer, &sensor);
  auto frames = [&](unsigned count, unsigned peak, float rms) {
    levels.peak = peak;
    levels.rms = rms;
    while (count--) {
      now += 8;
      dsp.sink->process_reference(nullptr, 128);
    }
  };
  auto start = [&]() {
    check.begin();
    check.dispatched("1234567890abcdef");
    player.announce(true);
  };
  unsigned reports = 0;
  auto result = [&](const std::string &prefix) {
    player.announce(false);
    assert(sensor.history.size() == ++reports);
    assert(sensor.history.back().starts_with(prefix));
    assert(sensor.history.back().size() < 255);
  };

  // Wake sound and standalone announcements must not generate reply evidence.
  dsp.sink->process_raw(nullptr, 128, 4);
  dsp.sink->process_output(nullptr, 128);
  player.announce(true);
  announcement.sent(6400, 0);
  frames(50, 32000, 500);
  player.announce(false);
  check.expect("old");
  check.dispatched("old");
  check.pipeline_end();
  assert(levels.raw == 1 && levels.output == 1 && levels.reference == 50);
  assert(sensor.history.empty());

  // 1.52 s reply inside ~1.98 s of player activity. RUN_END comes first.
  now = UINT32_MAX - 300;
  check.begin();
  check.expect("0000000000000001");
  check.dispatched("0000000000000001");
  check.pipeline_end();
  now += 110;
  player.announce(true);
  frames(30, 6, 2);
  announcement.sent(24320, 0);
  frames(65, 900, 250);
  player.announce(true);  // An unrelated state update must not erase the peak.
  frames(153, 7, 2);
  check.watchdog();
  result("signal turn=0000000000000001 window_ms=1984 sent_ms=1520 meter_ms=1984 "
         "active_ms=520 peak=900 vol=50 mute=0 amp=1");

  // Same player time, but no signal after the DAC.
  start();
  announcement.sent(24320, 0);
  frames(248, 8, 2);
  result("quiet turn=1234567890abcdef window_ms=1984 sent_ms=1520 meter_ms=1984 active_ms=0 peak=8 ");

  start();
  announcement.sent(1280, 0);
  now += 80;
  result("no_meter ");
  start();
  frames(10, 7, 2);
  result("no_output ");
  start();
  announcement.sent(1280, 0);
  frames(1, 7, 2);
  now += 72;
  result("partial ");
  start();
  announcement.sent(1280, 0);
  frames(1, 950, 80);
  frames(9, 7, 2);
  result("brief ");
  start();
  announcement.sent(1280, 0);
  media.sent(256, 0);
  frames(10, 800, 150);
  result("mixed ");

  // Streaming starts before the deferred progress callback; TTS_END comes late.
  check.begin();
  player.announce(true);
  check.dispatched("stream");
  frames(5, 1600, 120);
  announcement.sent(640, 0);
  check.expect("stream");
  check.dispatched("stream");
  result("signal turn=stream window_ms=40 sent_ms=40 meter_ms=40 active_ms=40 peak=1600 ");
  check.dispatched("stream");
  check.pipeline_end();
  check.begin();
  check.expect("missing");
  check.pipeline_end();
  result("no_url ");
  check.begin();
  check.dispatched("missing");
  now += 15000;
  check.watchdog();
  result("no_start turn=missing window_ms=0 sent_ms=0 meter_ms=0 active_ms=0 peak=0 ");
  for (auto why : {"stop", "interrupted", "error", "disconnect"}) {
    start();
    frames(5, 270, 90);
    check.cancel(why);
    frames(25, 32000, 500);
    check.pipeline_end();
    result(std::string(why) + " turn=1234567890abcdef window_ms=40 sent_ms=0 meter_ms=40 active_ms=40 peak=270 ");
  }
  start();
  timer.changed(true);
  result("timer ");
  start();
  check.begin();
  result("superseded ");
  start();
  now += 180000;
  check.watchdog();
  result("timeout ");
}
