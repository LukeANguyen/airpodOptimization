#pragma once

#include <Eigen/Core>

#include <array>
#include <cstddef>
#include <cstdint>

namespace axo {

/// Sliding-window statistics + MACD-style trend detector without heap allocations.
/// Jerk uses finite differences on global acceleration magnitude; HR uses BPM stream.
class AnomalyDetector {
 public:
  static constexpr std::size_t kWindow = 64;

  AnomalyDetector() noexcept;

  /// Updates internal windows and returns Z-scores for HR and jerk, plus MACD histogram on |a_global|.
  /// \param hr_bpm Instantaneous heart rate sample.
  /// \param accel_global Global-frame acceleration (m/s^2).
  /// \param timestamp_us Monotonic timestamp for dt estimation.
  /// \param out_hr_z Populated with HR Z-score vs trailing window mean/variance.
  /// \param out_motion_z Populated with jerk Z-score (jerky movement proxy).
  /// \param out_macd_hist MACD histogram value for sudden motion-energy shifts.
  void observe(float hr_bpm, const Eigen::Vector3f& accel_global, std::uint64_t timestamp_us,
               float& out_hr_z, float& out_motion_z, float& out_macd_hist) noexcept;

  /// Jerk magnitude from the last `observe` call (finite difference on global acceleration).
  [[nodiscard]] float last_jerk_norm() const noexcept { return last_jerk_norm_; }

 private:
  std::array<float, kWindow> hr_ring_{};
  std::array<float, kWindow> jerk_ring_{};
  std::size_t hr_len_{};
  std::size_t jerk_len_{};
  std::size_t hr_pos_{};
  std::size_t jerk_pos_{};

  Eigen::Vector3f prev_accel_{0.0F, 0.0F, 0.0F};
  bool have_prev_accel_{false};
  std::uint64_t prev_ts_us_{};

  float ema_fast_{};
  float ema_slow_{};
  float signal_{};
  bool macd_init_{false};
  float last_jerk_norm_{};
};

}  // namespace axo
