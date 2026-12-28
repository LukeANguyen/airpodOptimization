#pragma once

#include <Eigen/Geometry>

namespace axo {

/// Validate and normalize a (w, x, y, z) quaternion.
/// Falls back to identity and sets `out_was_bad = true` if any component is non-finite
/// or the norm is degenerate.
[[nodiscard]] Eigen::Quaternionf sanitize_quaternion(float w, float x, float y, float z,
                                                     bool& out_was_bad) noexcept;

/// Validate a 3-vector; replaces non-finite components with 0 and sets `out_was_bad`.
[[nodiscard]] Eigen::Vector3f sanitize_vec3(const float v[3], bool& out_was_bad) noexcept;

/// Validate heart rate (BPM); rejects non-finite values and clamps to [0, 300] BPM.
[[nodiscard]] float sanitize_hr(float hr_bpm, bool& out_was_bad) noexcept;

/// Rotate a vector from the body/sensor frame into the global/world frame using a quaternion.
/// Normalizes defensively if non-unit and guards against non-finite/degenerate inputs.
[[nodiscard]] Eigen::Vector3f rotate_vector_to_global(const Eigen::Quaternionf& q_body_to_world,
                                                      const Eigen::Vector3f& v_body) noexcept;

/// Maps quaternion orientation to roll/pitch/yaw (degrees) using ZYX Tait-Bryan convention
/// with explicit gimbal-lock handling near +/-90 deg pitch.
[[nodiscard]] Eigen::Vector3f quaternion_to_euler_rpy_deg(const Eigen::Quaternionf& q_unit) noexcept;

}  // namespace axo
