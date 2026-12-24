#pragma once

#include <cstdint>
#include <cstdio>
#include <string>

// Included after esphome.h. No sampling buffers: all original meter callbacks
// are forwarded; only the existing analog reference's level counters are used.
namespace sv {
namespace aec = esphome::aec_speexdsp;
namespace mp = esphome::media_player;
static_assert(aec::SAMPLE_RATE == 16000);

class ReplyAudio final : public aec::AECSpeexDspMetersCallback {
 public:
  void attach(aec::AECSpeexDspComponent *dsp, aec::AECSpeexDspMetersComponent *meters,
              esphome::speaker::Speaker *announcement, esphome::speaker::Speaker *media,
              mp::MediaPlayer *player, esphome::switch_::Switch *amp,
              esphome::switch_::Switch *timer, esphome::text_sensor::TextSensor *summary) {
    meters_ = meters;
    player_ = player;
    amp_ = amp;
    timer_ = timer;
    summary_ = summary;
    dsp->register_meters_callback(this);
    // Mixer source notifications follow successful I2S writes. Count only
    // announcement frames; other media can also energize the analog reference.
    announcement->add_audio_output_callback([this](uint32_t n, int64_t) { written(n, false); });
    media->add_audio_output_callback([this](uint32_t n, int64_t) { written(n, true); });
    player->add_on_state_callback([this](mp::MediaPlayerState s) { player_state(s); });
    timer->add_on_state_callback([this](bool on) {
      if (on) cancel("timer");
    });
  }

  void process_raw(const int16_t *data, size_t frames, uint8_t slots) override {
    meters_->process_raw(data, frames, slots);
  }
  void process_output(const int16_t *data, size_t frames) override {
    meters_->process_output(data, frames);
  }
  void process_reference(const int16_t *data, size_t frames) override {
    meters_->process_reference(data, frames);
    const auto peak = meters_->get_reference_peak();
    // Normal idle RMS is about 2 counts. 32 (~-60 dBFS) is a diagnostic
    // floor, NOT a claim that someone in the room could hear the speaker.
    const bool active = meters_->get_reference_rms() >= 32.0f;
    portENTER_CRITICAL(&mux_);
    if (measuring_) {
      stats_.observed += frames;
      if (peak > stats_.peak) stats_.peak = peak;
      if (active) stats_.active += frames;
    }
    portEXIT_CRITICAL(&mux_);
  }

  // All turn transitions and publication happen on ESPHome's main loop.
  void begin() {
    cancel("superseded");
    phase_ = TURN;
  }
  void expect(const std::string &turn) {
    if (phase_ != TURN) return;
    turn_ = turn;
    phase_ = EXPECTED;
    since_ = esphome::millis();
  }
  void dispatched(const std::string &turn) {
    expect(turn);
    if (phase_ != EXPECTED) return;  // Not an Assist turn, or already dispatched.
    if (timer_->state) return cancel("timer");
    phase_ = QUEUED;
    since_ = esphome::millis();
    // Streaming callbacks may be deferred until the player is already active.
    player_state(player_->state);
  }
  void pipeline_end() {
    // Assist can finish before the first audio frame. Only the player closes
    // an in-flight measurement, never RUN_END.
    if (phase_ == TURN || phase_ == EXPECTED) cancel("no_url");
  }
  void cancel(const char *why) {
    if (phase_ == IDLE || phase_ == TURN) {
      phase_ = IDLE;
      return;
    }
    finish(why);
  }
  void watchdog() {
    const uint32_t elapsed = esphome::millis() - since_;
    if (phase_ == EXPECTED && elapsed >= 15000) cancel("no_url");
    if (phase_ == QUEUED && elapsed >= 15000) cancel("no_start");
    if (phase_ == PLAYING && elapsed >= 180000) cancel("timeout");
  }

 private:
  struct Stats {
    uint32_t sent{}, observed{}, active{}, peak{};
    bool mixed{};

    const char *result(uint32_t window_ms) const {
      if (mixed) return "mixed";
      if (!sent) return "no_output";
      if (!observed) return "no_meter";
      if (observed / 16 < window_ms * 8 / 10) return "partial";
      if (!active) return "quiet";
      return active < 16 * 32 ? "brief" : "signal";
    }
  };

  void written(uint32_t frames, bool media) {
    portENTER_CRITICAL(&mux_);
    if (measuring_) {
      if (media) stats_.mixed = true;
      else stats_.sent += frames;
    }
    portEXIT_CRITICAL(&mux_);
  }

  void player_state(mp::MediaPlayerState state) {
    if (state == mp::MEDIA_PLAYER_STATE_ANNOUNCING) {
      if (phase_ != QUEUED) return;  // Ignore chimes and repeated state updates.
      phase_ = PLAYING;
      since_ = esphome::millis();
      portENTER_CRITICAL(&mux_);
      stats_ = {};
      measuring_ = true;
      portEXIT_CRITICAL(&mux_);
    } else if (phase_ == PLAYING) {
      finish(nullptr);
    }
  }

  void finish(const char *why) {
    const auto ms = phase_ == PLAYING ? esphome::millis() - since_ : 0U;
    Stats s{};
    portENTER_CRITICAL(&mux_);
    if (measuring_) s = stats_;
    measuring_ = false;
    portEXIT_CRITICAL(&mux_);
    phase_ = IDLE;
    // A unique turn keeps consecutive identical outcomes visible in HA history.
    char line[220];
    std::snprintf(line, sizeof(line),
                  "%s turn=%.16s window_ms=%u sent_ms=%u meter_ms=%u active_ms=%u peak=%u vol=%d mute=%d amp=%d",
                  why ? why : s.result(ms), turn_.c_str(), unsigned(ms), unsigned(s.sent / 16),
                  unsigned(s.observed / 16), unsigned(s.active / 16), unsigned(s.peak),
                  int(player_->volume * 100 + 0.5f), int(player_->is_muted()), int(amp_->state));
    ESP_LOGI("reply_audio", "%s", line);
    summary_->publish_state(line);
  }

  // Only these counters cross tasks. Never call ESPHome, format strings or
  // take a sample buffer copy inside the critical section.
  portMUX_TYPE mux_ = portMUX_INITIALIZER_UNLOCKED;
  bool measuring_{false};
  Stats stats_{};
  enum Phase { IDLE, TURN, EXPECTED, QUEUED, PLAYING } phase_{IDLE};
  uint32_t since_{};
  std::string turn_;
  aec::AECSpeexDspMetersComponent *meters_{};
  mp::MediaPlayer *player_{};
  esphome::switch_::Switch *amp_{}, *timer_{};
  esphome::text_sensor::TextSensor *summary_{};
};

inline ReplyAudio reply;
}  // namespace sv
