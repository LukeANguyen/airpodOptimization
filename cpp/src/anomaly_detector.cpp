#include "axo/anomaly_detector.hpp"
#include "axo/telemetry_packet.hpp"

#include <algorithm>
#include <cmath>

namespace axo {

namespace {

constexpr float kMinDtS = 1e-4F;
constexpr float kMaxDtS = 10.0F;
constexpr std::uint64_t kRestartBackJumpUs = 5'000'000ULL;

// Equivalent to textbook EMA(12, 26, 9) at nominal 50 Hz (dt = 0.02 s):
// tau = N * dt_nom / 2 => alpha = 1 - exp(-dt / tau).
constexpr double kTauFastS = 0.12;
constexpr double kTauSlowS = 0.26;
constexpr double kTauSigS = 0.09;
constexpr double kNominalDtS = 0.02;

[[nodiscard]] float clamp_finite(float v) noexcept {
  return std::isfinite(v) ? v : 0.0F;
}

[[nodiscard]] bool compute_trailing_stats(const std::array<float, AnomalyDetector::kWindow>& ring,
                                          std::size_t len, std::size_t head_next, double& out_mean,
                                          double& out_std) noexcept {
  if (len == 0U) {
    out_mean = 0.0;
    out_std = 0.0;
    return false;
  }
  double sum = 0.0;
  for (std::size_t i = 0; i < len; ++i) {
    const std::size_t idx =
        (head_next + AnomalyDetector::kWindow - 1U - i) % AnomalyDetector::kWindow;
    sum += static_cast<double>(ring[idx]);
  }
  const double mean = sum / static_cast<double>(len);
  out_mean = mean;
  if (len < 2U) {
    out_std = 0.0;
    return false;
  }
  double acc = 0.0;
  for (std::size_t i = 0; i < len; ++i) {
    const std::size_t idx =
        (head_next + AnomalyDetector::kWindow - 1U - i) % AnomalyDetector::kWindow;
    const double d = static_cast<double>(ring[idx]) - mean;
    acc += d * d;
  }
  const double var = acc / static_cast<double>(len - 1U);
  out_std = std::sqrt(std::max(var, 0.0));
  return true;
}

[[nodiscard]] double exp_alpha(double dt_s, double tau_s) noexcept {
  const double clamped_dt = std::clamp(dt_s, static_cast<double>(kMinDtS), 1.0);
  return 1.0 - std::exp(-clamped_dt / tau_s);
}

}  // namespace

void AnomalyDetector::reset() noexcept {
  hr_ring_.fill(0.0F);
  jerk_ring_.fill(0.0F);
  hr_len_ = 0U;
  jerk_len_ = 0U;
  hr_pos_ = 0U;
  jerk_pos_ = 0U;
  prev_accel_.setZero();
  have_prev_accel_ = false;
  prev_ts_us_ = 0U;
  have_prev_seq_ = false;
  prev_seq_ = 0U;
  total_dropped_ = 0U;
  ema_fast_ = 0.0;
  ema_slow_ = 0.0;
  signal_ = 0.0;
  macd_init_ = false;
  last_jerk_norm_ = 0.0F;
}

AnomalyDetector::Output AnomalyDetector::observe_full(float hr_bpm,
                                                      const Eigen::Vector3f& accel_global,
                                                      std::uint64_t timestamp_us,
                                                      std::uint32_t sequence) noexcept {
  Output out{};

  if (!std::isfinite(hr_bpm)) {
    hr_bpm = 0.0F;
    out.flags |= flags::kBadInput;
  }
  Eigen::Vector3f accel = accel_global;
  for (int i = 0; i < 3; ++i) {
    if (!std::isfinite(accel[i])) {
      accel[i] = 0.0F;
      out.flags |= flags::kBadInput;
    }
  }

  // Wraparound-safe sequence gap detection.
  if (have_prev_seq_) {
    const std::uint32_t delta = sequence - prev_seq_;
    if (delta > 1U && delta < 0x80000000U) {
      out.dropped_since_last = delta - 1U;
      total_dropped_ += out.dropped_since_last;
      out.flags |= flags::kPacketDrop;
    }
  }
  prev_seq_ = sequence;
  have_prev_seq_ = true;

  // Timestamp-safe finite-difference jerk calculation.
  float jerk = 0.0F;
  double dt_s = kNominalDtS;
  bool update_prev_motion = true;
  bool valid_jerk_sample = false;

  if (have_prev_accel_) {
    if (timestamp_us > prev_ts_us_) {
      const double raw_dt = static_cast<double>(timestamp_us - prev_ts_us_) * 1e-6;
      if (raw_dt > static_cast<double>(kMaxDtS)) {
        // Long pause: restart derivative state instead of emitting near-zero stale jerk.
        jerk = 0.0F;
        dt_s = kNominalDtS;
      } else {
        dt_s = std::max(raw_dt, static_cast<double>(kMinDtS));
        jerk = static_cast<float>((accel - prev_accel_).norm() / static_cast<float>(dt_s));
        valid_jerk_sample = true;
      }
    } else {
      // Duplicate or out-of-order timestamp (guard against uint64 underflow).
      out.flags |= flags::kBadTimestamp;
      if (prev_ts_us_ - timestamp_us > kRestartBackJumpUs) {
        // Large backwards jump implies clock/session restart.
        have_prev_accel_ = false;
        macd_init_ = false;
      } else {
        update_prev_motion = false;
      }
    }
  }

  jerk = clamp_finite(jerk);
  last_jerk_norm_ = jerk;

  // Compute trailing baseline Z-scores *before* pushing the current sample so spikes
  // cannot mask themselves in their own mean/variance.
  double hr_mu = 0.0;
  double hr_std = 0.0;
  if (hr_len_ >= kMinSamplesForZ && compute_trailing_stats(hr_ring_, hr_len_, hr_pos_, hr_mu, hr_std)) {
    const double sigma = std::max(hr_std, static_cast<double>(kMinHrSigmaBpm));
    out.hr_z_score = clamp_finite(static_cast<float>((static_cast<double>(hr_bpm) - hr_mu) / sigma));
  } else {
    out.hr_z_score = 0.0F;
    out.flags |= flags::kWarmup;
  }

  double jerk_mu = 0.0;
  double jerk_std = 0.0;
  if (jerk_len_ >= kMinSamplesForZ &&
      compute_trailing_stats(jerk_ring_, jerk_len_, jerk_pos_, jerk_mu, jerk_std)) {
    const double sigma = std::max(jerk_std, static_cast<double>(kMinJerkSigmaMps3));
    out.motion_z_score =
        clamp_finite(static_cast<float>((static_cast<double>(jerk) - jerk_mu) / sigma));
  } else {
    out.motion_z_score = 0.0F;
    out.flags |= flags::kWarmup;
  }

  if ((out.flags & flags::kWarmup) == 0U) {
    if (std::abs(out.hr_z_score) >= kHrZThreshold) {
      out.flags |= flags::kHrAnomaly;
    }
    if (out.motion_z_score >= kMotionZThreshold) {
      out.flags |= flags::kMotionAnomaly;
    }
  }

  // Update trailing rings after scoring.
  hr_ring_[hr_pos_] = hr_bpm;
  hr_pos_ = (hr_pos_ + 1U) % kWindow;
  if (hr_len_ < kWindow) {
    ++hr_len_;
  }

  if (valid_jerk_sample) {
    jerk_ring_[jerk_pos_] = jerk;
    jerk_pos_ = (jerk_pos_ + 1U) % kWindow;
    if (jerk_len_ < kWindow) {
      ++jerk_len_;
    }
  }

  // Sample-rate-aware MACD histogram on gravity-removed acceleration magnitude.
  const double excess_mag = static_cast<double>(accel.norm() - kGravityMps2);
  if (!macd_init_) {
    ema_fast_ = excess_mag;
    ema_slow_ = excess_mag;
    signal_ = 0.0;
    macd_init_ = true;
  } else if (update_prev_motion) {
    const double a_fast = exp_alpha(dt_s, kTauFastS);
    const double a_slow = exp_alpha(dt_s, kTauSlowS);
    const double a_sig = exp_alpha(dt_s, kTauSigS);
    ema_fast_ = a_fast * excess_mag + (1.0 - a_fast) * ema_fast_;
    ema_slow_ = a_slow * excess_mag + (1.0 - a_slow) * ema_slow_;
    const double macd_line = ema_fast_ - ema_slow_;
    signal_ = a_sig * macd_line + (1.0 - a_sig) * signal_;
    out.macd_histogram = clamp_finite(static_cast<float>(macd_line - signal_));
  }

  if (update_prev_motion) {
    prev_accel_ = accel;
    prev_ts_us_ = timestamp_us;
    have_prev_accel_ = true;
  }

  out.jerk_norm = jerk;
  return out;
}

void AnomalyDetector::observe(float hr_bpm, const Eigen::Vector3f& accel_global,
                              std::uint64_t timestamp_us, float& out_hr_z, float& out_motion_z,
                              float& out_macd_hist) noexcept {
  const Output res = observe_full(hr_bpm, accel_global, timestamp_us, prev_seq_ + 1U);
  out_hr_z = res.hr_z_score;
  out_motion_z = res.motion_z_score;
  out_macd_hist = res.macd_histogram;
}

}  // namespace axo
