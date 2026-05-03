#pragma once

#include <cstdint>

namespace axo {

/// Raw IMU + HR payload as produced by a sensor stack (e.g. CMHeadphoneMotionManager).
/// Layout is fixed-size and packed for zero-copy binary streaming.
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

}  // namespace axo
