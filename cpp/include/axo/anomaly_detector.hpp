#pragma once

#include <Eigen/Core>

#include <array>
#include <cstddef>
#include <cstdint>

namespace axo {

/// Zero-allocation sliding-window anomaly detector + sample-rate-aware MACD detector.
/// - Computes trailing-window mean/sample-std in double precision *before* inserting the
///   current observation, avoiding self-masking of spikes and catastrophic cancellation.
/// - Jerk uses the vector finite-difference norm ||a_global(t) - a_global(t-1)|| / dt.
/// - Guards against duplicate/reversed timestamps, large stream gaps, and NaN/Inf inputs.
/// - Detects uint32 sequence gaps (dropped packets).
class AnomalyDetector {
 public:
  static constexpr std::size_t kWindow = 64U;
  static constexpr std::size_t kMinSamplesForZ = 8U;
  static constexpr float kGravityMps2 = 9.80665F;
  static constexpr float kMinHrSigmaBpm = 0.5F;
  static constexpr float kMinJerkSigmaMps3 = 0.25F;
  static constexpr float kHrZThreshold = 2.5F;
  static constexpr float kMotionZThreshold = 2.5F;

  struct Output {
    float jerk_norm{};
    float hr_z_score{};
    float motion_z_score{};
    float macd_histogram{};
    std::uint8_t flags{};
    std::uint32_t dropped_since_last{};
  };

  AnomalyDetector() noexcept = default;

  /// Reset all sliding windows, MACD EMAs, and sequence/timestamp state.
  void reset() noexcept;

  /// Full observation returning scores, diagnostic flags, and packet-drop count.
  [[nodiscard]] Output observe_full(float hr_bpm, const Eigen::Vector3f& accel_global,
                                    std::uint64_t timestamp_us, std::uint32_t sequence) noexcept;

  /// Backwards-compatible observation API (updates internal state and populates outputs).
  void observe(float hr_bpm, const Eigen::Vector3f& accel_global, std::uint64_t timestamp_us,
               float& out_hr_z, float& out_motion_z, float& out_macd_hist) noexcept;

  /// Jerk magnitude from the last observation (vector finite difference on global accel).
  [[nodiscard]] float last_jerk_norm() const noexcept { return last_jerk_norm_; }

  [[nodiscard]] std::uint64_t total_dropped_packets() const noexcept { return total_dropped_; }

 private:
  std::array<float, kWindow> hr_ring_{};
  std::array<float, kWindow> jerk_ring_{};
  std::size_t hr_len_{0U};
  std::size_t jerk_len_{0U};
  std::size_t hr_pos_{0U};
  std::size_t jerk_pos_{0U};

  Eigen::Vector3f prev_accel_{0.0F, 0.0F, 0.0F};
  bool have_prev_accel_{false};
  std::uint64_t prev_ts_us_{0U};

  bool have_prev_seq_{false};
  std::uint32_t prev_seq_{0U};
  std::uint64_t total_dropped_{0U};

  double ema_fast_{0.0};
  double ema_slow_{0.0};
  double signal_{0.0};
  bool macd_init_{false};
  float last_jerk_norm_{0.0F};
};

}  // namespace axo
