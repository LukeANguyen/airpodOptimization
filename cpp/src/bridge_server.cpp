#include "axo/anomaly_detector.hpp"
#include "axo/raw_packet.hpp"
#include "axo/telemetry_packet.hpp"
#include "axo/transforms.hpp"

#include <Eigen/Geometry>

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <string>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <winsock2.h>
#include <ws2tcpip.h>
#pragma comment(lib, "Ws2_32.lib")
#else
#include <arpa/inet.h>
#include <csignal>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>
#endif

#ifdef _WIN32
using socket_t = SOCKET;
constexpr socket_t kInvalidSocket = INVALID_SOCKET;
inline void close_socket(socket_t s) { ::closesocket(s); }
#else
using socket_t = int;
constexpr socket_t kInvalidSocket = -1;
inline void close_socket(socket_t s) { ::close(s); }
#endif

namespace {

std::atomic<bool> g_stop{false};

#ifdef _WIN32
BOOL WINAPI console_ctrl_handler(DWORD) {
  g_stop.store(true);
  return TRUE;
}
#else
void posix_signal_handler(int) { g_stop.store(true); }
#endif

[[nodiscard]] bool read_exact_socket(socket_t s, void* buf, std::size_t len) {
  auto* p = static_cast<std::byte*>(buf);
  std::size_t off = 0;
  while (off < len) {
#ifdef _WIN32
    const int r = ::recv(s, reinterpret_cast<char*>(p + off),
                         static_cast<int>(len - off), 0);
    if (r <= 0) {
      return false;
    }
    off += static_cast<std::size_t>(r);
#else
    const ssize_t r = ::recv(s, p + off, len - off, 0);
    if (r <= 0) {
      return false;
    }
    off += static_cast<std::size_t>(r);
#endif
  }
  return true;
}

[[nodiscard]] bool write_exact_socket(socket_t s, const void* buf, std::size_t len) {
  const auto* p = static_cast<const std::byte*>(buf);
  std::size_t off = 0;
  while (off < len) {
#ifdef _WIN32
    const int w = ::send(s, reinterpret_cast<const char*>(p + off),
                         static_cast<int>(len - off), 0);
    if (w <= 0) {
      return false;
    }
    off += static_cast<std::size_t>(w);
#else
    const ssize_t w = ::send(s, p + off, len - off, 0);
    if (w <= 0) {
      return false;
    }
    off += static_cast<std::size_t>(w);
#endif
  }
  return true;
}

#ifdef _WIN32
[[nodiscard]] bool read_exact_handle(HANDLE h, void* buf, std::size_t len) {
  auto* p = static_cast<std::byte*>(buf);
  std::size_t off = 0;
  while (off < len) {
    DWORD br = 0;
    if (!::ReadFile(h, p + off, static_cast<DWORD>(len - off), &br, nullptr) || br == 0) {
      return false;
    }
    off += static_cast<std::size_t>(br);
  }
  return true;
}

[[nodiscard]] bool write_exact_handle(HANDLE h, const void* buf, std::size_t len) {
  const auto* p = static_cast<const std::byte*>(buf);
  std::size_t off = 0;
  while (off < len) {
    DWORD bw = 0;
    if (!::WriteFile(h, p + off, static_cast<DWORD>(len - off), &bw, nullptr) || bw == 0) {
      return false;
    }
    off += static_cast<std::size_t>(bw);
  }
  return true;
}

#endif

[[nodiscard]] axo::TelemetryPacket process_raw(const axo::RawImuPacket& raw,
                                               axo::AnomalyDetector& detector) {
  Eigen::Quaternionf q(raw.quat_wxyz[0], raw.quat_wxyz[1], raw.quat_wxyz[2], raw.quat_wxyz[3]);
  if (q.squaredNorm() > 1e-8F) {
    q.normalize();
  } else {
    q = Eigen::Quaternionf::Identity();
  }

  const Eigen::Vector3f acc_l(raw.accel_local[0], raw.accel_local[1], raw.accel_local[2]);
  const Eigen::Vector3f gyr_l(raw.gyro_local[0], raw.gyro_local[1], raw.gyro_local[2]);

  const Eigen::Vector3f acc_g = axo::rotate_vector_to_global(q, acc_l);
  const Eigen::Vector3f gyr_g = axo::rotate_vector_to_global(q, gyr_l);
  const Eigen::Vector3f euler = axo::quaternion_to_euler_rpy_deg(q);

  float hr_z = 0.0F;
  float motion_z = 0.0F;
  float macd_h = 0.0F;
  detector.observe(raw.heart_rate_bpm, acc_g, raw.timestamp_us, hr_z, motion_z, macd_h);
  const float jerk = detector.last_jerk_norm();

  axo::TelemetryPacket out{};
  out.timestamp_us = raw.timestamp_us;
  out.sequence = raw.sequence;
  out.accel_global[0] = acc_g.x();
  out.accel_global[1] = acc_g.y();
  out.accel_global[2] = acc_g.z();
  out.gyro_global[0] = gyr_g.x();
  out.gyro_global[1] = gyr_g.y();
  out.gyro_global[2] = gyr_g.z();
  out.euler_rpy_deg[0] = euler.x();
  out.euler_rpy_deg[1] = euler.y();
  out.euler_rpy_deg[2] = euler.z();
  out.heart_rate_bpm = raw.heart_rate_bpm;
  out.jerk_norm = jerk;
  out.hr_z_score = hr_z;
  out.motion_z_score = motion_z;
  out.macd_histogram = macd_h;
  return out;
}

[[nodiscard]] bool session_loop_socket(socket_t client, axo::AnomalyDetector& detector) {
  while (!g_stop.load()) {
    axo::RawImuPacket raw{};
    if (!read_exact_socket(client, &raw, sizeof(raw))) {
      return true;
    }
    const axo::TelemetryPacket tele = process_raw(raw, detector);
    if (!write_exact_socket(client, &tele, sizeof(tele))) {
      return false;
    }
  }
  return true;
}

#ifdef _WIN32
[[nodiscard]] bool session_loop_pipe(HANDLE client, axo::AnomalyDetector& detector) {
  while (!g_stop.load()) {
    axo::RawImuPacket raw{};
    if (!read_exact_handle(client, &raw, sizeof(raw))) {
      return true;
    }
    const axo::TelemetryPacket tele = process_raw(raw, detector);
    if (!write_exact_handle(client, &tele, sizeof(tele))) {
      return false;
    }
  }
  return true;
}
#endif

void print_usage() {
  std::cerr << "axo_bridge [--tcp PORT] [--pipe]\n"
               "  --tcp PORT   Listen on 127.0.0.1:PORT (default 8765). Bidirectional binary stream:\n"
               "               client sends RawImuPacket, server replies TelemetryPacket.\n"
#ifdef _WIN32
               "  --pipe       Windows named pipe \\\\.\\pipe\\AXO_TELEMETRY (duplex, same binary protocol).\n"
#endif
            << std::flush;
}

}  // namespace

int main(int argc, char** argv) {
  std::uint16_t port = 8765;
  bool use_pipe = false;
  for (int i = 1; i < argc; ++i) {
    const std::string a(argv[i]);
    if (a == "--tcp" && i + 1 < argc) {
      port = static_cast<std::uint16_t>(std::stoi(argv[++i]));
    } else if (a == "--pipe") {
      use_pipe = true;
    } else if (a == "-h" || a == "--help") {
      print_usage();
      return 0;
    }
  }

#ifdef _WIN32
  ::SetConsoleCtrlHandler(console_ctrl_handler, TRUE);
  if (!use_pipe) {
    WSADATA wsa{};
    if (::WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
      std::cerr << "WSAStartup failed\n";
      return 1;
    }
  }
#else
  struct sigaction sa {};
  sa.sa_handler = posix_signal_handler;
  ::sigemptyset(&sa.sa_mask);
  ::sigaction(SIGINT, &sa, nullptr);
  ::sigaction(SIGTERM, &sa, nullptr);
#endif

  axo::AnomalyDetector detector{};

#ifdef _WIN32
  if (use_pipe) {
    std::cerr << "AXO bridge listening on \\\\.\\pipe\\AXO_TELEMETRY\n";
    while (!g_stop.load()) {
      HANDLE hPipe =
          ::CreateNamedPipeW(L"\\\\.\\pipe\\AXO_TELEMETRY",
                             PIPE_ACCESS_DUPLEX,
                             PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                             PIPE_UNLIMITED_INSTANCES, 65536, 65536, 0, nullptr);
      if (hPipe == INVALID_HANDLE_VALUE) {
        std::cerr << "CreateNamedPipe failed\n";
        return 1;
      }
      if (!::ConnectNamedPipe(hPipe, nullptr) && ::GetLastError() != ERROR_PIPE_CONNECTED) {
        ::CloseHandle(hPipe);
        continue;
      }
      session_loop_pipe(hPipe, detector);
      ::DisconnectNamedPipe(hPipe);
      ::CloseHandle(hPipe);
    }
    return 0;
  }

  socket_t listen_fd = ::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
  if (listen_fd == kInvalidSocket) {
    std::cerr << "socket failed\n";
    ::WSACleanup();
    return 1;
  }
  BOOL yes = 1;
  ::setsockopt(listen_fd, SOL_SOCKET, SO_REUSEADDR, reinterpret_cast<const char*>(&yes), sizeof(yes));

  sockaddr_in addr{};
  addr.sin_family = AF_INET;
  addr.sin_port = htons(port);
  addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);

  if (::bind(listen_fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0) {
    std::cerr << "bind failed\n";
    close_socket(listen_fd);
    ::WSACleanup();
    return 1;
  }
  if (::listen(listen_fd, SOMAXCONN) != 0) {
    std::cerr << "listen failed\n";
    close_socket(listen_fd);
    ::WSACleanup();
    return 1;
  }

  std::cerr << "AXO bridge listening on 127.0.0.1:" << port << " (TCP)\n";
  while (!g_stop.load()) {
    socket_t client = ::accept(listen_fd, nullptr, nullptr);
    if (client == kInvalidSocket) {
      if (g_stop.load()) {
        break;
      }
      continue;
    }
    session_loop_socket(client, detector);
    close_socket(client);
  }
  close_socket(listen_fd);
  ::WSACleanup();
  return 0;

#else

  socket_t listen_fd = ::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
  if (listen_fd < 0) {
    std::cerr << "socket failed\n";
    return 1;
  }
  int yes = 1;
  ::setsockopt(listen_fd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));

  sockaddr_in addr{};
  addr.sin_family = AF_INET;
  addr.sin_port = htons(port);
  addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);

  if (::bind(listen_fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0) {
    std::cerr << "bind failed\n";
    close_socket(listen_fd);
    return 1;
  }
  if (::listen(listen_fd, SOMAXCONN) != 0) {
    std::cerr << "listen failed\n";
    close_socket(listen_fd);
    return 1;
  }

  std::cerr << "AXO bridge listening on 127.0.0.1:" << port << " (TCP)\n";
  while (!g_stop.load()) {
    socket_t client = ::accept(listen_fd, nullptr, nullptr);
    if (client < 0) {
      if (g_stop.load()) {
        break;
      }
      continue;
    }
    session_loop_socket(client, detector);
    close_socket(client);
  }
  close_socket(listen_fd);
  return 0;
#endif
}
