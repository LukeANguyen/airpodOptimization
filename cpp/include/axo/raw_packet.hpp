#pragma once

#include <cstddef>
#include <cstdint>
#include <type_traits>

namespace axo {

/// Raw IMU + HR payload as produced by a sensor stack (e.g. CMHeadphoneMotionManager).
/// Layout is fixed-size, little-endian, and packed for zero-copy binary streaming.
#pragma pack(push, 1)
struct RawImuPacket {
  std::uint64_t timestamp_us{};
  std::uint32_t sequence{};
  float accel_local[3]{};  ///< m/s^2 in sensor/body frame
  float gyro_local[3]{};   ///< rad/s in body frame
  float quat_wxyz[4]{};    ///< unit quaternion (w, x, y, z) body->world
  float heart_rate_bpm{};
};
#pragma pack(pop)

static_assert(sizeof(RawImuPacket) == 56, "RawImuPacket size drift");
static_assert(std::is_trivially_copyable_v<RawImuPacket>,
              "RawImuPacket must remain trivially copyable");
static_assert(offsetof(RawImuPacket, timestamp_us) == 0, "timestamp_us offset drift");
static_assert(offsetof(RawImuPacket, sequence) == 8, "sequence offset drift");
static_assert(offsetof(RawImuPacket, accel_local) == 12, "accel_local offset drift");
static_assert(offsetof(RawImuPacket, gyro_local) == 24, "gyro_local offset drift");
static_assert(offsetof(RawImuPacket, quat_wxyz) == 36, "quat_wxyz offset drift");
static_assert(offsetof(RawImuPacket, heart_rate_bpm) == 52, "heart_rate_bpm offset drift");

}  // namespace axo
