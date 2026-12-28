#include "axo/anomaly_detector.hpp"
#include "axo/raw_packet.hpp"
#include "axo/ring_buffer.hpp"
#include "axo/telemetry_packet.hpp"
#include "axo/transforms.hpp"

#include <Eigen/Geometry>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#pragma comment(lib, "Ws2_32.lib")
#else
#include <arpa/inet.h>
#include <csignal>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>
#endif

#ifdef _WIN32
using socket_t = SOCKET;
constexpr socket_t kInvalidSocket = INVALID_SOCKET;
inline void close_socket(socket_t s) noexcept { ::closesocket(s); }
#else
using socket_t = int;
constexpr socket_t kInvalidSocket = -1;
inline void close_socket(socket_t s) noexcept { ::close(s); }
#endif

namespace {

constexpr int kPollIntervalMs = 200;
constexpr std::size_t kDefaultMaxClients = 32U;
constexpr std::size_t kSessionHistoryCap = 128U;

std::atomic<bool> g_stop{false};
std::mutex g_log_mutex;

#ifdef _WIN32
BOOL WINAPI console_ctrl_handler(DWORD) {
  g_stop.store(true, std::memory_order_release);
  return TRUE;
}
#else
void posix_signal_handler(int) { g_stop.store(true, std::memory_order_release); }
#endif

void log_line(const std::string& msg) {
  std::lock_guard<std::mutex> lock(g_log_mutex);
  std::cerr << msg << '\n' << std::flush;
}

[[nodiscard]] bool wait_readable(socket_t s, int timeout_ms) noexcept {
#ifdef _WIN32
  fd_set rfds;
  FD_ZERO(&rfds);
  FD_SET(s, &rfds);
  timeval tv{};
  tv.tv_sec = timeout_ms / 1000;
  tv.tv_usec = (timeout_ms % 1000) * 1000;
  const int rc = ::select(0, &rfds, nullptr, nullptr, &tv);
  return rc > 0 && FD_ISSET(s, &rfds);
#else
  pollfd pfd{};
  pfd.fd = s;
  pfd.events = POLLIN;
  const int rc = ::poll(&pfd, 1, timeout_ms);
  return rc > 0 && (pfd.revents & (POLLIN | POLLHUP | POLLERR)) != 0;
#endif
}

[[nodiscard]] bool read_exact_socket(socket_t s, void* buf, std::size_t len) noexcept {
  auto* p = static_cast<std::byte*>(buf);
  std::size_t off = 0;
  while (off < len) {
    if (g_stop.load(std::memory_order_acquire)) {
      return false;
    }
    if (!wait_readable(s, kPollIntervalMs)) {
      continue;
    }
#ifdef _WIN32
    const int r = ::recv(s, reinterpret_cast<char*>(p + off), static_cast<int>(len - off), 0);
    if (r == SOCKET_ERROR && ::WSAGetLastError() == WSAEINTR) {
      continue;
    }
    if (r <= 0) {
      return false;
    }
    off += static_cast<std::size_t>(r);
#else
    const ssize_t r = ::recv(s, p + off, len - off, 0);
    if (r < 0 && errno == EINTR) {
      continue;
    }
    if (r <= 0) {
      return false;
    }
    off += static_cast<std::size_t>(r);
#endif
  }
  return true;
}

[[nodiscard]] bool write_exact_socket(socket_t s, const void* buf, std::size_t len) noexcept {
  const auto* p = static_cast<const std::byte*>(buf);
  std::size_t off = 0;
  while (off < len) {
#ifdef _WIN32
    const int w = ::send(s, reinterpret_cast<const char*>(p + off), static_cast<int>(len - off), 0);
    if (w == SOCKET_ERROR && ::WSAGetLastError() == WSAEINTR) {
      continue;
    }
    if (w <= 0) {
      return false;
    }
    off += static_cast<std::size_t>(w);
#else
    int send_flags = 0;
#ifdef MSG_NOSIGNAL
    send_flags = MSG_NOSIGNAL;
#endif
    const ssize_t w = ::send(s, p + off, len - off, send_flags);
    if (w < 0 && errno == EINTR) {
      continue;
    }
    if (w <= 0) {
      return false;
    }
    off += static_cast<std::size_t>(w);
#endif
  }
  return true;
}

void configure_client_socket(socket_t s) noexcept {
#ifdef _WIN32
  BOOL nodelay = TRUE;
  ::setsockopt(s, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&nodelay),
               sizeof(nodelay));
#else
  int nodelay = 1;
  ::setsockopt(s, IPPROTO_TCP, TCP_NODELAY, &nodelay, sizeof(nodelay));
#endif
}

#ifdef _WIN32
[[nodiscard]] bool wait_overlapped(HANDLE h, OVERLAPPED& ov, DWORD& out_bytes) noexcept {
  while (true) {
    const DWORD wait_rc = ::WaitForSingleObject(ov.hEvent, static_cast<DWORD>(kPollIntervalMs));
    if (wait_rc == WAIT_OBJECT_0) {
      return ::GetOverlappedResult(h, &ov, &out_bytes, FALSE) != FALSE;
    }
    if (wait_rc == WAIT_TIMEOUT) {
      if (g_stop.load(std::memory_order_acquire)) {
        ::CancelIo(h);
        ::GetOverlappedResult(h, &ov, &out_bytes, TRUE);
        return false;
      }
      continue;
    }
    return false;
  }
}

[[nodiscard]] bool read_exact_pipe(HANDLE h, HANDLE event, void* buf, std::size_t len) noexcept {
  auto* p = static_cast<std::byte*>(buf);
  std::size_t off = 0;
  while (off < len) {
    if (g_stop.load(std::memory_order_acquire)) {
      return false;
    }
    ::ResetEvent(event);
    OVERLAPPED ov{};
    ov.hEvent = event;
    DWORD br = 0;
    const BOOL ok = ::ReadFile(h, p + off, static_cast<DWORD>(len - off), &br, &ov);
    if (!ok) {
      if (::GetLastError() != ERROR_IO_PENDING) {
        return false;
      }
      if (!wait_overlapped(h, ov, br)) {
        return false;
      }
    }
    if (br == 0) {
      return false;
    }
    off += static_cast<std::size_t>(br);
  }
  return true;
}

[[nodiscard]] bool write_exact_pipe(HANDLE h, HANDLE event, const void* buf,
                                    std::size_t len) noexcept {
  const auto* p = static_cast<const std::byte*>(buf);
  std::size_t off = 0;
  while (off < len) {
    if (g_stop.load(std::memory_order_acquire)) {
      return false;
    }
    ::ResetEvent(event);
    OVERLAPPED ov{};
    ov.hEvent = event;
    DWORD bw = 0;
    const BOOL ok = ::WriteFile(h, p + off, static_cast<DWORD>(len - off), &bw, &ov);
    if (!ok) {
      if (::GetLastError() != ERROR_IO_PENDING) {
        return false;
      }
      if (!wait_overlapped(h, ov, bw)) {
        return false;
      }
    }
    if (bw == 0) {
      return false;
    }
    off += static_cast<std::size_t>(bw);
  }
  return true;
}
#endif

[[nodiscard]] axo::TelemetryPacket process_raw(const axo::RawImuPacket& raw,
                                               axo::AnomalyDetector& detector) noexcept {
  bool bad_quat = false;
  bool bad_input = false;

  const Eigen::Quaternionf q = axo::sanitize_quaternion(
      raw.quat_wxyz[0], raw.quat_wxyz[1], raw.quat_wxyz[2], raw.quat_wxyz[3], bad_quat);
  const Eigen::Vector3f acc_l = axo::sanitize_vec3(raw.accel_local, bad_input);
  const Eigen::Vector3f gyr_l = axo::sanitize_vec3(raw.gyro_local, bad_input);
  const float hr = axo::sanitize_hr(raw.heart_rate_bpm, bad_input);

  const Eigen::Vector3f acc_g = axo::rotate_vector_to_global(q, acc_l);
  const Eigen::Vector3f gyr_g = axo::rotate_vector_to_global(q, gyr_l);
  const Eigen::Vector3f euler = axo::quaternion_to_euler_rpy_deg(q);

  const auto obs = detector.observe_full(hr, acc_g, raw.timestamp_us, raw.sequence);
  std::uint8_t flag_bits = obs.flags;
  if (bad_quat) {
    flag_bits |= axo::flags::kBadQuat;
  }
  if (bad_input) {
    flag_bits |= axo::flags::kBadInput;
  }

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
  out.heart_rate_bpm = hr;
  out.jerk_norm = obs.jerk_norm;
  out.hr_z_score = obs.hr_z_score;
  out.motion_z_score = obs.motion_z_score;
  out.macd_histogram = obs.macd_histogram;
  axo::finalize_telemetry_header(out, flag_bits, obs.dropped_since_last);
  return out;
}

struct SessionStats {
  std::uint64_t packets{0U};
  std::uint64_t anomalies{0U};
  std::uint64_t dropped{0U};
};

void record_in_ring(axo::RingBuffer<axo::TelemetryPacket, kSessionHistoryCap>& ring,
                    const axo::TelemetryPacket& tele, SessionStats& stats) noexcept {
  if (!ring.try_push(tele)) {
    axo::TelemetryPacket evicted{};
    static_cast<void>(ring.try_pop(evicted));
    static_cast<void>(ring.try_push(tele));
  }
  ++stats.packets;
  if ((tele.reserved[0] & (axo::flags::kHrAnomaly | axo::flags::kMotionAnomaly)) != 0U) {
    ++stats.anomalies;
  }
  stats.dropped += tele.reserved[1];
}

struct WorkerSlot {
  std::thread thread;
  std::atomic<bool> done{false};
};

void reap_finished_workers(std::vector<std::unique_ptr<WorkerSlot>>& workers) {
  std::size_t write_idx = 0U;
  for (std::size_t i = 0U; i < workers.size(); ++i) {
    if (workers[i]->done.load(std::memory_order_acquire)) {
      if (workers[i]->thread.joinable()) {
        workers[i]->thread.join();
      }
    } else {
      if (write_idx != i) {
        workers[write_idx] = std::move(workers[i]);
      }
      ++write_idx;
    }
  }
  workers.resize(write_idx);
}

void run_socket_session(socket_t client, std::atomic<std::size_t>& active_clients,
                        std::atomic<bool>& done_flag) {
  configure_client_socket(client);
  axo::AnomalyDetector detector{};
  axo::RingBuffer<axo::TelemetryPacket, kSessionHistoryCap> recent_ring{};
  SessionStats stats{};

  while (!g_stop.load(std::memory_order_acquire)) {
    axo::RawImuPacket raw{};
    if (!read_exact_socket(client, &raw, sizeof(raw))) {
      break;
    }
    const axo::TelemetryPacket tele = process_raw(raw, detector);
    record_in_ring(recent_ring, tele, stats);
    if (!write_exact_socket(client, &tele, sizeof(tele))) {
      break;
    }
  }
  close_socket(client);
  active_clients.fetch_sub(1U, std::memory_order_acq_rel);
  done_flag.store(true, std::memory_order_release);
  log_line("AXO session closed: packets=" + std::to_string(stats.packets) +
           " anomalies=" + std::to_string(stats.anomalies) +
           " dropped=" + std::to_string(stats.dropped));
}

#ifdef _WIN32
void run_pipe_session(HANDLE hPipe, HANDLE hEvent) {
  axo::AnomalyDetector detector{};
  axo::RingBuffer<axo::TelemetryPacket, kSessionHistoryCap> recent_ring{};
  SessionStats stats{};

  while (!g_stop.load(std::memory_order_acquire)) {
    axo::RawImuPacket raw{};
    if (!read_exact_pipe(hPipe, hEvent, &raw, sizeof(raw))) {
      break;
    }
    const axo::TelemetryPacket tele = process_raw(raw, detector);
    record_in_ring(recent_ring, tele, stats);
    if (!write_exact_pipe(hPipe, hEvent, &tele, sizeof(tele))) {
      break;
    }
  }
  log_line("AXO pipe session closed: packets=" + std::to_string(stats.packets) +
           " anomalies=" + std::to_string(stats.anomalies) +
           " dropped=" + std::to_string(stats.dropped));
}
#endif

[[nodiscard]] bool parse_uint16(const std::string& text, std::uint16_t& out) noexcept {
  try {
    std::size_t idx = 0;
    const unsigned long val = std::stoul(text, &idx);
    if (idx != text.size() || val == 0UL || val > 65535UL) {
      return false;
    }
    out = static_cast<std::uint16_t>(val);
    return true;
  } catch (...) {
    return false;
  }
}

[[nodiscard]] bool parse_size(const std::string& text, std::size_t& out, std::size_t min_v,
                              std::size_t max_v) noexcept {
  try {
    std::size_t idx = 0;
    const unsigned long long val = std::stoull(text, &idx);
    if (idx != text.size() || val < min_v || val > max_v) {
      return false;
    }
    out = static_cast<std::size_t>(val);
    return true;
  } catch (...) {
    return false;
  }
}

void print_usage() {
  std::cerr << "axo_bridge [--host IP] [--tcp PORT] [--max-clients N] [--pipe]\n"
               "  --host IP        Bind IPv4 address (default 127.0.0.1)\n"
               "  --tcp PORT       Listen port 1..65535 (default 8765). Bidirectional binary stream:\n"
               "                   client sends RawImuPacket (56B), server replies TelemetryPacket (72B).\n"
               "  --max-clients N  Maximum concurrent TCP sessions (default 32, max 256).\n"
#ifdef _WIN32
               "  --pipe           Windows named pipe \\\\.\\pipe\\AXO_TELEMETRY (duplex, overlapped).\n"
#endif
            << std::flush;
}

int run_tcp_server(const std::string& host, std::uint16_t port, std::size_t max_clients) {
  socket_t listen_fd = ::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
  if (listen_fd == kInvalidSocket) {
    log_line("socket failed");
    return 1;
  }

#ifdef _WIN32
  BOOL yes = TRUE;
  ::setsockopt(listen_fd, SOL_SOCKET, SO_REUSEADDR, reinterpret_cast<const char*>(&yes), sizeof(yes));
#else
  int yes = 1;
  ::setsockopt(listen_fd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));
#endif

  sockaddr_in addr{};
  addr.sin_family = AF_INET;
  addr.sin_port = htons(port);
  if (::inet_pton(AF_INET, host.c_str(), &addr.sin_addr) != 1) {
    log_line("invalid IPv4 bind address: " + host);
    close_socket(listen_fd);
    return 2;
  }

  if (::bind(listen_fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0) {
    log_line("bind failed on " + host + ":" + std::to_string(port));
    close_socket(listen_fd);
    return 1;
  }
  if (::listen(listen_fd, SOMAXCONN) != 0) {
    log_line("listen failed");
    close_socket(listen_fd);
    return 1;
  }

  log_line("AXO bridge listening on " + host + ":" + std::to_string(port) + " (TCP, max_clients=" +
           std::to_string(max_clients) + ")");

  std::atomic<std::size_t> active_clients{0U};
  std::vector<std::unique_ptr<WorkerSlot>> workers;

  while (!g_stop.load(std::memory_order_acquire)) {
    reap_finished_workers(workers);
    if (!wait_readable(listen_fd, kPollIntervalMs)) {
      continue;
    }
    socket_t client = ::accept(listen_fd, nullptr, nullptr);
    if (client == kInvalidSocket) {
#ifdef _WIN32
      if (::WSAGetLastError() == WSAEINTR) {
        continue;
      }
#else
      if (errno == EINTR) {
        continue;
      }
#endif
      continue;
    }

    if (active_clients.load(std::memory_order_acquire) >= max_clients) {
      log_line("max clients reached; rejecting connection");
      close_socket(client);
      continue;
    }

    active_clients.fetch_add(1U, std::memory_order_acq_rel);
    auto slot = std::make_unique<WorkerSlot>();
    slot->thread = std::thread(run_socket_session, client, std::ref(active_clients),
                               std::ref(slot->done));
    workers.push_back(std::move(slot));
  }

  close_socket(listen_fd);
  for (auto& slot : workers) {
    if (slot->thread.joinable()) {
      slot->thread.join();
    }
  }
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  std::string host = "127.0.0.1";
  std::uint16_t port = 8765U;
  std::size_t max_clients = kDefaultMaxClients;
  bool use_pipe = false;

  for (int i = 1; i < argc; ++i) {
    const std::string a(argv[i]);
    if (a == "--tcp" && i + 1 < argc) {
      if (!parse_uint16(argv[++i], port)) {
        std::cerr << "Invalid --tcp port (expected 1..65535)\n";
        return 2;
      }
    } else if (a == "--host" && i + 1 < argc) {
      host = argv[++i];
    } else if (a == "--max-clients" && i + 1 < argc) {
      if (!parse_size(argv[++i], max_clients, 1U, 256U)) {
        std::cerr << "Invalid --max-clients value (expected 1..256)\n";
        return 2;
      }
    } else if (a == "--pipe") {
      use_pipe = true;
    } else if (a == "-h" || a == "--help") {
      print_usage();
      return 0;
    } else {
      std::cerr << "Unknown or incomplete argument: " << a << '\n';
      print_usage();
      return 2;
    }
  }

#ifdef _WIN32
  ::SetConsoleCtrlHandler(console_ctrl_handler, TRUE);
  if (use_pipe) {
    HANDLE hEvent = ::CreateEventW(nullptr, TRUE, FALSE, nullptr);
    if (hEvent == nullptr) {
      log_line("CreateEvent failed");
      return 1;
    }
    log_line("AXO bridge listening on \\\\.\\pipe\\AXO_TELEMETRY");
    while (!g_stop.load(std::memory_order_acquire)) {
      HANDLE hPipe = ::CreateNamedPipeW(
          L"\\\\.\\pipe\\AXO_TELEMETRY", PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED,
          PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT, 1, 65536, 65536, 0, nullptr);
      if (hPipe == INVALID_HANDLE_VALUE) {
        log_line("CreateNamedPipe failed");
        ::CloseHandle(hEvent);
        return 1;
      }
      ::ResetEvent(hEvent);
      OVERLAPPED ov{};
      ov.hEvent = hEvent;
      BOOL connected = ::ConnectNamedPipe(hPipe, &ov);
      if (!connected) {
        const DWORD err = ::GetLastError();
        if (err == ERROR_PIPE_CONNECTED) {
          connected = TRUE;
        } else if (err == ERROR_IO_PENDING) {
          DWORD dummy = 0;
          connected = wait_overlapped(hPipe, ov, dummy) ? TRUE : FALSE;
        }
      }
      if (connected) {
        run_pipe_session(hPipe, hEvent);
        ::DisconnectNamedPipe(hPipe);
      }
      ::CloseHandle(hPipe);
    }
    ::CloseHandle(hEvent);
    return 0;
  }

  WSADATA wsa{};
  if (::WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
    log_line("WSAStartup failed");
    return 1;
  }
  const int rc = run_tcp_server(host, port, max_clients);
  ::WSACleanup();
  return rc;
#else
  if (use_pipe) {
    std::cerr << "--pipe is only supported on Windows\n";
    return 2;
  }
  struct sigaction sa {};
  sa.sa_handler = posix_signal_handler;
  ::sigemptyset(&sa.sa_mask);
  sa.sa_flags = 0;
  ::sigaction(SIGINT, &sa, nullptr);
  ::sigaction(SIGTERM, &sa, nullptr);
  ::signal(SIGPIPE, SIG_IGN);
  return run_tcp_server(host, port, max_clients);
#endif
}
