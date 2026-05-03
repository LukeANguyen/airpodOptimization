#pragma once

#include <Eigen/Geometry>

namespace axo {

/// Rotate a vector from the body/sensor frame into the global/world frame using a unit quaternion.
/// \param q_body_to_world Hamilton convention: v_world = q * v_body * q^{-1}.
/// \param v_body Vector expressed in body axes.
/// \return Vector expressed in the global reference frame.
[[nodiscard]] Eigen::Vector3f rotate_vector_to_global(const Eigen::Quaternionf& q_body_to_world,
                                                      const Eigen::Vector3f& v_body) noexcept;

/// Maps quaternion orientation to roll/pitch/yaw (degrees) using ZYX extrinsic (equivalent Tait–Bryan chain).
/// \param q_unit Unit quaternion (body->world).
/// \return Roll, pitch, yaw in degrees.
[[nodiscard]] Eigen::Vector3f quaternion_to_euler_rpy_deg(const Eigen::Quaternionf& q_unit) noexcept;

}  // namespace axo
