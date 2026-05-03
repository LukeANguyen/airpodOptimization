#include "axo/transforms.hpp"

#include <cmath>

namespace axo {

Eigen::Vector3f rotate_vector_to_global(const Eigen::Quaternionf& q_body_to_world,
                                        const Eigen::Vector3f& v_body) noexcept {
  const Eigen::Quaternionf v_as_quat{0.0F, v_body.x(), v_body.y(), v_body.z()};
  const Eigen::Quaternionf rotated = q_body_to_world * v_as_quat * q_body_to_world.inverse();
  return Eigen::Vector3f{rotated.x(), rotated.y(), rotated.z()};
}

Eigen::Vector3f quaternion_to_euler_rpy_deg(const Eigen::Quaternionf& q_unit) noexcept {
  const Eigen::Matrix3f R = q_unit.toRotationMatrix();
  const float r00 = R(0, 0);
  const float r10 = R(1, 0);
  const float r20 = R(2, 0);
  const float r21 = R(2, 1);
  const float r22 = R(2, 2);

  float roll = std::atan2(r21, r22);
  float pitch = std::atan2(-r20, std::sqrt(r00 * r00 + r10 * r10));
  float yaw = std::atan2(r10, r00);

  constexpr float kRadToDeg = 180.0F / 3.14159265358979323846F;
  return Eigen::Vector3f{roll * kRadToDeg, pitch * kRadToDeg, yaw * kRadToDeg};
}

}  // namespace axo
