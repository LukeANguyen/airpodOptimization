#include "axo/anomaly_detector.hpp"
#include "axo/raw_packet.hpp"
#include "axo/ring_buffer.hpp"
#include "axo/telemetry_packet.hpp"
#include "axo/transforms.hpp"

#include <Eigen/Geometry>

#include <atomic>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <thread>

namespace {

int g_failures = 0;

void expect_true(bool cond, const char* msg) {
  if (!cond) {
    std::cerr << "FAIL: " << msg << '\n';
    ++g_failures;
  }
}

void expect_near(float a, float b, float eps, const char* msg) {
  if (!std::isfinite(a) || !std::isfinite(b) || std::abs(a - b) > eps) {
    std::cerr << "FAIL: " << msg << " (got " << a << ", expected " << b << ")\n";
    ++g_failures;
  }
}

void test_packet_layout_and_crc() {
  expect_true(sizeof(axo::RawImuPacket) == 56U, "RawImuPacket size must be 56");
  expect_true(sizeof(axo::TelemetryPacket) == 72U, "TelemetryPacket size must be 72");

  axo::TelemetryPacket pkt{};
  pkt.timestamp_us = 123456ULL;
  pkt.sequence = 7U;
  axo::finalize_telemetry_header(pkt, axo::flags::kHrAnomaly, 300U);
  expect_true(pkt.reserved[0] == axo::flags::kHrAnomaly, "flag byte stored");
  expect_true(pkt.reserved[1] == 255U, "dropped count saturated at 255");
  expect_true(pkt.reserved[3] == axo::kProtocolVersion, "protocol version stored");

  const std::uint8_t expected_crc =
      axo::compute_crc8(reinterpret_cast<const std::uint8_t*>(&pkt), 70U);
  expect_true(pkt.reserved[2] == expected_crc, "crc8 matches payload");
}

void test_transforms() {
  bool bad = false;
  const Eigen::Quaternionf q_id = axo::sanitize_quaternion(1.0F, 0.0F, 0.0F, 0.0F, bad);
  expect_true(!bad, "identity quat is valid");
  const Eigen::Vector3f v{1.0F, 2.0F, 3.0F};
  const Eigen::Vector3f r_id = axo::rotate_vector_to_global(q_id, v);
  expect_near(r_id.x(), 1.0F, 1e-5F, "identity rotate x");
  expect_near(r_id.y(), 2.0F, 1e-5F, "identity rotate y");
  expect_near(r_id.z(), 3.0F, 1e-5F, "identity rotate z");

  // 90 deg rotation around Z maps +X to +Y.
  const float half = 0.78539816339F;
  const Eigen::Quaternionf q_z90{std::cos(half), 0.0F, 0.0F, std::sin(half)};
  const Eigen::Vector3f r_z90 = axo::rotate_vector_to_global(q_z90, Eigen::Vector3f{1.0F, 0.0F, 0.0F});
  expect_near(r_z90.x(), 0.0F, 1e-4F, "z90 rotate x");
  expect_near(r_z90.y(), 1.0F, 1e-4F, "z90 rotate y");

  // Inf and NaN quaternions must sanitize to identity instead of NaN.
  bad = false;
  const Eigen::Quaternionf q_inf =
      axo::sanitize_quaternion(std::numeric_limits<float>::infinity(), 0.0F, 0.0F, 0.0F, bad);
  expect_true(bad, "inf quat flagged");
  expect_near(q_inf.w(), 1.0F, 1e-5F, "inf quat sanitized to identity");

  // Gimbal lock (+90 deg pitch) must produce finite roll/pitch/yaw.
  const Eigen::Quaternionf q_gimbal{std::cos(half), 0.0F, std::sin(half), 0.0F};
  const Eigen::Vector3f e = axo::quaternion_to_euler_rpy_deg(q_gimbal);
  expect_true(std::isfinite(e.x()) && std::isfinite(e.y()) && std::isfinite(e.z()),
              "gimbal lock euler finite");
  expect_near(e.y(), 90.0F, 0.1F, "gimbal lock pitch ~90");
}

void test_ring_buffer_spsc() {
  axo::RingBuffer<std::uint64_t, 64U> rb;
  expect_true(rb.empty(), "ring starts empty");
  expect_true(rb.capacity() == 63U, "ring usable capacity");

  constexpr std::uint64_t kCount = 100000ULL;
  std::atomic<bool> ok{true};

  std::thread producer([&]() {
    for (std::uint64_t i = 0; i < kCount; ++i) {
      while (!rb.try_push(i)) {
        std::this_thread::yield();
      }
    }
  });

  std::thread consumer([&]() {
    for (std::uint64_t i = 0; i < kCount; ++i) {
      std::uint64_t v = 0;
      while (!rb.try_pop(v)) {
        std::this_thread::yield();
      }
      if (v != i) {
        ok.store(false, std::memory_order_relaxed);
      }
    }
  });

  producer.join();
  consumer.join();
  expect_true(ok.load(), "SPSC ring preserves FIFO order across threads");
  expect_true(rb.empty(), "ring ends empty");
}

void test_anomaly_detector() {
  axo::AnomalyDetector det;
  const Eigen::Vector3f steady_accel{0.0F, 0.0F, axo::AnomalyDetector::kGravityMps2};

  // Warm-up phase must set kWarmup and suppress Z-scores.
  for (std::uint32_t i = 0; i < axo::AnomalyDetector::kMinSamplesForZ; ++i) {
    const auto out = det.observe_full(120.0F, steady_accel, static_cast<std::uint64_t>(i) * 20000ULL, i);
    expect_true((out.flags & axo::flags::kWarmup) != 0U, "warmup flag active");
    expect_near(out.hr_z_score, 0.0F, 1e-6F, "warmup hr z suppressed");
  }

  // Feed steady baseline.
  for (std::uint32_t i = 8; i < 30; ++i) {
    const float hr = 120.0F + ((i % 2U == 0U) ? 0.5F : -0.5F);
    const auto out = det.observe_full(hr, steady_accel, static_cast<std::uint64_t>(i) * 20000ULL, i);
    expect_true((out.flags & axo::flags::kHrAnomaly) == 0U, "steady HR not flagged");
  }

  // Huge HR spike must NOT mask itself and must produce a very large Z-score.
  const auto spike = det.observe_full(170.0F, steady_accel, 30ULL * 20000ULL, 30U);
  expect_true(spike.hr_z_score > 10.0F, "unmasked HR spike Z-score > 10");
  expect_true((spike.flags & axo::flags::kHrAnomaly) != 0U, "HR anomaly flag raised");

  // Dropped sequence gap (30 -> 35 means 4 dropped).
  const auto drop = det.observe_full(121.0F, steady_accel, 31ULL * 20000ULL, 35U);
  expect_true((drop.flags & axo::flags::kPacketDrop) != 0U, "packet drop flagged");
  expect_true(drop.dropped_since_last == 4U, "dropped count equals 4");

  // Backwards timestamp must not underflow or yield NaN.
  const auto rev = det.observe_full(121.0F, steady_accel, 20ULL * 20000ULL, 36U);
  expect_true((rev.flags & axo::flags::kBadTimestamp) != 0U, "backwards timestamp flagged");
  expect_true(std::isfinite(rev.jerk_norm), "jerk remains finite on timestamp reversal");

  // Reset clears state cleanly.
  det.reset();
  expect_true(det.total_dropped_packets() == 0U, "reset clears dropped counter");
  const auto after_reset = det.observe_full(110.0F, steady_accel, 0ULL, 0U);
  expect_true((after_reset.flags & axo::flags::kWarmup) != 0U, "warmup resumes after reset");
}

}  // namespace

int main() {
  test_packet_layout_and_crc();
  test_transforms();
  test_ring_buffer_spsc();
  test_anomaly_detector();

  if (g_failures == 0) {
    std::cout << "All AXO C++ tests passed.\n";
    return 0;
  }
  std::cerr << g_failures << " test failure(s).\n";
  return 1;
}
