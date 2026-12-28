#pragma once

#include <cstddef>
#include <cstdint>
#include <type_traits>

namespace axo {

inline constexpr std::uint8_t kProtocolVersion = 1U;

namespace flags {
inline constexpr std::uint8_t kWarmup = 1U << 0;         ///< Baseline window still filling.
inline constexpr std::uint8_t kHrAnomaly = 1U << 1;      ///< |hr_z_score| >= threshold.
inline constexpr std::uint8_t kMotionAnomaly = 1U << 2;  ///< motion_z_score >= threshold.
inline constexpr std::uint8_t kPacketDrop = 1U << 3;     ///< Sequence gap detected.
inline constexpr std::uint8_t kBadQuat = 1U << 4;        ///< Quaternion sanitized.
inline constexpr std::uint8_t kBadTimestamp = 1U << 5;   ///< Non-monotonic/duplicate timestamp.
inline constexpr std::uint8_t kBadInput = 1U << 6;       ///< Non-finite/out-of-range input sanitized.
}  // namespace flags

/// Compute CRC-8 (polynomial 0x07, init 0x00) for telemetry framing integrity.
[[nodiscard]] constexpr std::uint8_t compute_crc8(const std::uint8_t* data,
                                                  std::size_t len) noexcept {
  std::uint8_t crc = 0x00U;
  for (std::size_t i = 0; i < len; ++i) {
    crc ^= data[i];
    for (int bit = 0; bit < 8; ++bit) {
      if ((crc & 0x80U) != 0U) {
        crc = static_cast<std::uint8_t>((crc << 1U) ^ 0x07U);
      } else {
        crc = static_cast<std::uint8_t>(crc << 1U);
      }
    }
  }
  return crc;
}

/// Processed telemetry emitted to the Python layer after transforms + anomaly scoring.
/// Layout is fixed-size, little-endian, and packed (72 bytes).
/// reserved[0] = diagnostic flag bitmask (axo::flags::*)
/// reserved[1] = dropped packet count since previous packet (saturated at 255)
/// reserved[2] = CRC-8 over bytes [0..69]
/// reserved[3] = protocol version (axo::kProtocolVersion)
#pragma pack(push, 1)
struct TelemetryPacket {
  std::uint64_t timestamp_us{};
  std::uint32_t sequence{};
  float accel_global[3]{};     ///< m/s^2 rotated into global frame
  float gyro_global[3]{};      ///< rad/s rotated into global frame
  float euler_rpy_deg[3]{};    ///< roll, pitch, yaw degrees derived from quaternion
  float heart_rate_bpm{};
  float jerk_norm{};           ///< vector finite-difference norm of global accel (m/s^3)
  float hr_z_score{};          ///< trailing-window Z-score of heart rate
  float motion_z_score{};      ///< trailing-window Z-score of jerk magnitude
  float macd_histogram{};      ///< time-constant MACD histogram on excess |a_global|
  std::uint8_t reserved[4]{};  ///< [flags, dropped_since_last, crc8, version]
};
#pragma pack(pop)

static_assert(sizeof(TelemetryPacket) == 72, "TelemetryPacket size drift");
static_assert(std::is_trivially_copyable_v<TelemetryPacket>,
              "TelemetryPacket must remain trivially copyable");
static_assert(offsetof(TelemetryPacket, timestamp_us) == 0, "timestamp_us offset drift");
static_assert(offsetof(TelemetryPacket, sequence) == 8, "sequence offset drift");
static_assert(offsetof(TelemetryPacket, accel_global) == 12, "accel_global offset drift");
static_assert(offsetof(TelemetryPacket, gyro_global) == 24, "gyro_global offset drift");
static_assert(offsetof(TelemetryPacket, euler_rpy_deg) == 36, "euler_rpy_deg offset drift");
static_assert(offsetof(TelemetryPacket, heart_rate_bpm) == 48, "heart_rate_bpm offset drift");
static_assert(offsetof(TelemetryPacket, jerk_norm) == 52, "jerk_norm offset drift");
static_assert(offsetof(TelemetryPacket, hr_z_score) == 56, "hr_z_score offset drift");
static_assert(offsetof(TelemetryPacket, motion_z_score) == 60, "motion_z_score offset drift");
static_assert(offsetof(TelemetryPacket, macd_histogram) == 64, "macd_histogram offset drift");
static_assert(offsetof(TelemetryPacket, reserved) == 68, "reserved offset drift");

inline void finalize_telemetry_header(TelemetryPacket& packet, std::uint8_t flag_bits,
                                      std::uint32_t dropped_since_last) noexcept {
  packet.reserved[0] = flag_bits;
  packet.reserved[1] = static_cast<std::uint8_t>(dropped_since_last > 255U ? 255U : dropped_since_last);
  packet.reserved[2] = compute_crc8(reinterpret_cast<const std::uint8_t*>(&packet),
                                    offsetof(TelemetryPacket, reserved) + 2U);
  packet.reserved[3] = kProtocolVersion;
}

}  // namespace axo
