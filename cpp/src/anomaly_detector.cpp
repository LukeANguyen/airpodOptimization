#include "axo/anomaly_detector.hpp"

#include <cmath>
#include <limits>

namespace axo {

namespace {

[[nodiscard]] float clamp_finite(float v) noexcept {
  if (!std::isfinite(v)) {
    return 0.0F;
  }
  return v;
}

[[nodiscard]] float window_mean(const std::array<float, AnomalyDetector::kWindow>& ring,
                                std::size_t len, std::size_t head_next) noexcept {
  if (len == 0) {
    return 0.0F;
  }
  float sum = 0.0F;
  for (std::size_t i = 0; i < len; ++i) {
    const std::size_t idx =
        (head_next + AnomalyDetector::kWindow - 1U - i) % AnomalyDetector::kWindow;
    sum += ring[idx];
  }
  return sum / static_cast<float>(len);
}

[[nodiscard]] float window_std_sample(const std::array<float, AnomalyDetector::kWindow>& ring,
                                    std::size_t len, std::size_t head_next, float mean) noexcept {
  if (len < 2) {
    return 1.0F;
  }
  float acc = 0.0F;
  for (std::size_t i = 0; i < len; ++i) {
    const std::size_t idx =
        (head_next + AnomalyDetector::kWindow - 1U - i) % AnomalyDetector::kWindow;
    const float d = ring[idx] - mean;
    acc += d * d;
  }
  const float var = acc / static_cast<float>(len - 1);
  const float sigma = std::sqrt(std::max(var, 1e-6F));
  return sigma;
}

}  // namespace

AnomalyDetector::AnomalyDetector() noexcept = default;

void AnomalyDetector::observe(float hr_bpm, const Eigen::Vector3f& accel_global,
                              std::uint64_t timestamp_us, float& out_hr_z, float& out_motion_z,
                              float& out_macd_hist) noexcept {
  hr_bpm = clamp_finite(hr_bpm);

  float jerk = 0.0F;
  if (have_prev_accel_) {
    const float dt_s =
        std::max(static_cast<float>(timestamp_us - prev_ts_us_) * 1e-6F, 1e-4F);
    jerk = (accel_global - prev_accel_).norm() / dt_s;
  }
  jerk = clamp_finite(jerk);
  last_jerk_norm_ = jerk;

  hr_ring_[hr_pos_] = hr_bpm;
  hr_pos_ = (hr_pos_ + 1U) % kWindow;
  if (hr_len_ < kWindow) {
    ++hr_len_;
  }

  jerk_ring_[jerk_pos_] = jerk;
  jerk_pos_ = (jerk_pos_ + 1U) % kWindow;
  if (jerk_len_ < kWindow) {
    ++jerk_len_;
  }

  const float hr_mu = window_mean(hr_ring_, hr_len_, hr_pos_);
  const float hr_sigma = window_std_sample(hr_ring_, hr_len_, hr_pos_, hr_mu);
  out_hr_z = (hr_bpm - hr_mu) / hr_sigma;

  const float jerk_mu = window_mean(jerk_ring_, jerk_len_, jerk_pos_);
  const float jerk_sigma = window_std_sample(jerk_ring_, jerk_len_, jerk_pos_, jerk_mu);
  out_motion_z = (jerk - jerk_mu) / jerk_sigma;

  const float mag = accel_global.norm();
  constexpr float alpha_fast = 2.0F / (12.0F + 1.0F);
  constexpr float alpha_slow = 2.0F / (26.0F + 1.0F);
  constexpr float alpha_sig = 2.0F / (9.0F + 1.0F);

  if (!macd_init_) {
    ema_fast_ = mag;
    ema_slow_ = mag;
    signal_ = 0.0F;
    macd_init_ = true;
  } else {
    ema_fast_ = alpha_fast * mag + (1.0F - alpha_fast) * ema_fast_;
    ema_slow_ = alpha_slow * mag + (1.0F - alpha_slow) * ema_slow_;
  }
  const float macd_line = ema_fast_ - ema_slow_;
  signal_ = alpha_sig * macd_line + (1.0F - alpha_sig) * signal_;
  out_macd_hist = macd_line - signal_;

  prev_accel_ = accel_global;
  prev_ts_us_ = timestamp_us;
  have_prev_accel_ = true;

  out_hr_z = clamp_finite(out_hr_z);
  out_motion_z = clamp_finite(out_motion_z);
  out_macd_hist = clamp_finite(out_macd_hist);
}

}  // namespace axo
