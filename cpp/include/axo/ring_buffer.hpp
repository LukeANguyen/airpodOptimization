#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <type_traits>

namespace axo {

/// Fixed-capacity lock-free single-producer single-consumer (SPSC) ring buffer.
/// Storage is preallocated with zero heap traffic; producer and consumer indices sit
/// on separate cache lines to avoid false sharing.
template <typename T, std::size_t Capacity>
class RingBuffer {
  static_assert(std::is_trivially_copyable_v<T>, "T must be trivially copyable");
  static_assert(Capacity > 1U, "Capacity must be at least 2 (one sentinel slot)");
  static_assert(std::atomic<std::size_t>::is_always_lock_free,
                "std::atomic<std::size_t> must be lock-free");

 public:
  RingBuffer() noexcept = default;

  RingBuffer(const RingBuffer&) = delete;
  RingBuffer& operator=(const RingBuffer&) = delete;
  RingBuffer(RingBuffer&&) = delete;
  RingBuffer& operator=(RingBuffer&&) = delete;

  /// Producer-only: push one element. Returns false when the buffer is full.
  [[nodiscard]] bool try_push(const T& value) noexcept {
    const std::size_t head = head_.load(std::memory_order_relaxed);
    const std::size_t next = advance(head);
    if (next == tail_.load(std::memory_order_acquire)) {
      return false;
    }
    slots_[head] = value;
    head_.store(next, std::memory_order_release);
    return true;
  }

  /// Consumer-only: pop one element. Returns false when the buffer is empty.
  [[nodiscard]] bool try_pop(T& out) noexcept {
    const std::size_t tail = tail_.load(std::memory_order_relaxed);
    if (tail == head_.load(std::memory_order_acquire)) {
      return false;
    }
    out = slots_[tail];
    tail_.store(advance(tail), std::memory_order_release);
    return true;
  }

  /// Approximate element count (safe to call from either thread).
  [[nodiscard]] std::size_t size_estimate() const noexcept {
    const std::size_t head = head_.load(std::memory_order_acquire);
    const std::size_t tail = tail_.load(std::memory_order_acquire);
    if (head >= tail) {
      return head - tail;
    }
    return Capacity - (tail - head);
  }

  [[nodiscard]] bool empty() const noexcept {
    return tail_.load(std::memory_order_acquire) == head_.load(std::memory_order_acquire);
  }

  [[nodiscard]] bool full() const noexcept {
    const std::size_t next = advance(head_.load(std::memory_order_acquire));
    return next == tail_.load(std::memory_order_acquire);
  }

  /// Not thread-safe: call only when producer and consumer are quiesced.
  void reset() noexcept {
    head_.store(0U, std::memory_order_relaxed);
    tail_.store(0U, std::memory_order_relaxed);
  }

  [[nodiscard]] static constexpr std::size_t capacity() noexcept { return Capacity - 1U; }

 private:
  [[nodiscard]] static constexpr std::size_t advance(std::size_t idx) noexcept {
    if constexpr ((Capacity & (Capacity - 1U)) == 0U) {
      return (idx + 1U) & (Capacity - 1U);
    } else {
      const std::size_t next = idx + 1U;
      return (next == Capacity) ? 0U : next;
    }
  }

  static constexpr std::size_t kCacheLine = 64U;

  std::array<T, Capacity> slots_{};
  alignas(kCacheLine) std::atomic<std::size_t> head_{0U};
  alignas(kCacheLine) std::atomic<std::size_t> tail_{0U};
};

}  // namespace axo
