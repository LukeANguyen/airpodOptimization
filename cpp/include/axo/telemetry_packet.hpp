#pragma once

#include <cstdint>

namespace axo {

/// Processed telemetry emitted to the Python layer after transforms + anomaly scoring.
#pragma pack(push, 1)
struct TelemetryPacket {
  std::uint64_t timestamp_us{};
  std::uint32_t sequence{};
  float accel_global[3]{};    ///< m/s^2 rotated into global frame
  float gyro_global[3]{};     ///< rad/s (aligned with global basis for display)
  float euler_rpy_deg[3]{};   ///< roll, pitch, yaw degrees derived from quaternion
  float heart_rate_bpm{};
  float jerk_norm{};          ///< finite-difference magnitude of acceleration (m/s^3 scale)
  float hr_z_score{};         ///< sliding-window Z-score of heart rate
  float motion_z_score{};     ///< Z-score of jerk magnitude (jerky movement)
  float macd_histogram{};     ///< MACD histogram on |a_global| for trend breaks
  std::uint8_t reserved[4]{}; ///< future flags / CRC
};
#pragma pack(pop)

static_assert(sizeof(TelemetryPacket) == 72, "TelemetryPacket size drift");

}  // namespace axo
