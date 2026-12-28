#include "axo/transforms.hpp"

#include <algorithm>
#include <cmath>

namespace axo {

namespace {

constexpr float kRadToDeg = 180.0F / 3.14159265358979323846F;
constexpr float kHalfPi = 1.57079632679489661923F;
constexpr float kMinQuatNormSq = 1e-8F;
constexpr float kMinHrBpm = 0.0F;
constexpr float kMaxHrBpm = 300.0F;

[[nodiscard]] bool is_quat_finite(float w, float x, float y, float z) noexcept {
  return std::isfinite(w) && std::isfinite(x) && std::isfinite(y) && std::isfinite(z);
}

[[nodiscard]] bool is_vec_finite(const Eigen::Vector3f& v) noexcept {
  return std::isfinite(v.x()) && std::isfinite(v.y()) && std::isfinite(v.z());
}

}  // namespace

Eigen::Quaternionf sanitize_quaternion(float w, float x, float y, float z,
                                       bool& out_was_bad) noexcept {
  if (!is_quat_finite(w, x, y, z)) {
    out_was_bad = true;
    return Eigen::Quaternionf::Identity();
  }
  const float sq_norm = w * w + x * x + y * y + z * z;
  if (!std::isfinite(sq_norm) || sq_norm <= kMinQuatNormSq) {
    out_was_bad = true;
    return Eigen::Quaternionf::Identity();
  }
  if (std::abs(sq_norm - 1.0F) > 1e-3F) {
    // Minor drift is common in float32 sensor streams; flag only notable non-unit norms.
    if (std::abs(sq_norm - 1.0F) > 0.05F) {
      out_was_bad = true;
    }
    const float inv_norm = 1.0F / std::sqrt(sq_norm);
    return Eigen::Quaternionf{w * inv_norm, x * inv_norm, y * inv_norm, z * inv_norm};
  }
  const float inv_norm = 1.0F / std::sqrt(sq_norm);
  return Eigen::Quaternionf{w * inv_norm, x * inv_norm, y * inv_norm, z * inv_norm};
}

Eigen::Vector3f sanitize_vec3(const float v[3], bool& out_was_bad) noexcept {
  Eigen::Vector3f out{0.0F, 0.0F, 0.0F};
  for (int i = 0; i < 3; ++i) {
    if (std::isfinite(v[i])) {
      out[i] = v[i];
    } else {
      out_was_bad = true;
      out[i] = 0.0F;
    }
  }
  return out;
}

float sanitize_hr(float hr_bpm, bool& out_was_bad) noexcept {
  if (!std::isfinite(hr_bpm)) {
    out_was_bad = true;
    return 0.0F;
  }
  if (hr_bpm < kMinHrBpm || hr_bpm > kMaxHrBpm) {
    out_was_bad = true;
    return std::clamp(hr_bpm, kMinHrBpm, kMaxHrBpm);
  }
  return hr_bpm;
}

Eigen::Vector3f rotate_vector_to_global(const Eigen::Quaternionf& q_body_to_world,
                                        const Eigen::Vector3f& v_body) noexcept {
  if (!is_vec_finite(v_body)) {
    return Eigen::Vector3f::Zero();
  }
  if (!is_quat_finite(q_body_to_world.w(), q_body_to_world.x(), q_body_to_world.y(),
                      q_body_to_world.z())) {
    return v_body;
  }
  const float sq_norm = q_body_to_world.squaredNorm();
  if (!std::isfinite(sq_norm) || sq_norm <= kMinQuatNormSq) {
    return v_body;
  }
  const float inv_norm = 1.0F / std::sqrt(sq_norm);
  const Eigen::Quaternionf q_unit =
      (std::abs(sq_norm - 1.0F) > 1e-5F)
          ? Eigen::Quaternionf{q_body_to_world.w() * inv_norm, q_body_to_world.x() * inv_norm,
                               q_body_to_world.y() * inv_norm, q_body_to_world.z() * inv_norm}
          : q_body_to_world;
  const Eigen::Vector3f rotated = q_unit * v_body;
  return is_vec_finite(rotated) ? rotated : v_body;
}

Eigen::Vector3f quaternion_to_euler_rpy_deg(const Eigen::Quaternionf& q_unit) noexcept {
  if (!is_quat_finite(q_unit.w(), q_unit.x(), q_unit.y(), q_unit.z())) {
    return Eigen::Vector3f::Zero();
  }
  const float sq_norm = q_unit.squaredNorm();
  if (!std::isfinite(sq_norm) || sq_norm <= kMinQuatNormSq) {
    return Eigen::Vector3f::Zero();
  }
  const float inv_norm = 1.0F / std::sqrt(sq_norm);
  const Eigen::Quaternionf q_norm =
      (std::abs(sq_norm - 1.0F) > 1e-5F)
          ? Eigen::Quaternionf{q_unit.w() * inv_norm, q_unit.x() * inv_norm,
                               q_unit.y() * inv_norm, q_unit.z() * inv_norm}
          : q_unit;

  const Eigen::Matrix3f R = q_norm.toRotationMatrix();
  const float r00 = R(0, 0);
  const float r01 = R(0, 1);
  const float r10 = R(1, 0);
  const float r11 = R(1, 1);
  const float r20 = R(2, 0);
  const float r21 = R(2, 1);
  const float r22 = R(2, 2);

  const float cos_pitch = std::sqrt(r00 * r00 + r10 * r10);
  float roll = 0.0F;
  float pitch = 0.0F;
  float yaw = 0.0F;

  if (cos_pitch < 1e-5F) {
    // Gimbal lock near +/-90 deg pitch: absorb rotation into yaw with roll=0.
    pitch = (-r20 >= 0.0F) ? kHalfPi : -kHalfPi;
    roll = 0.0F;
    yaw = std::atan2(-r01, r11);
  } else {
    roll = std::atan2(r21, r22);
    pitch = std::atan2(-r20, cos_pitch);
    yaw = std::atan2(r10, r00);
  }

  return Eigen::Vector3f{roll * kRadToDeg, pitch * kRadToDeg, yaw * kRadToDeg};
}

}  // namespace axo
