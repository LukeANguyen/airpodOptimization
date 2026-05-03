#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <type_traits>

namespace axo {

/// Fixed-capacity single-producer single-consumer ring buffer.
/// Storage is preallocated; push/pop move trivially copyable types without heap traffic.
template <typename T, std::size_t Capacity>
class RingBuffer {
  static_assert(std::is_trivially_copyable_v<T>, "T must be trivially copyable");
  static_assert(Capacity > 0, "Capacity must be positive");

 public:
  RingBuffer() = default;

  /// Returns false if the buffer is full (drops are avoided by checking capacity first).
  [[nodiscard]] bool try_push(const T& value) noexcept {
    const std::size_t next = (head_ + 1U) % Capacity;
    if (next == tail_) {
      return false;
    }
    slots_[head_] = value;
    head_ = next;
    return true;
  }

  [[nodiscard]] bool try_pop(T& out) noexcept {
    if (tail_ == head_) {
      return false;
    }
    out = slots_[tail_];
    tail_ = (tail_ + 1U) % Capacity;
    return true;
  }

  [[nodiscard]] std::size_t size_estimate() const noexcept {
    if (head_ >= tail_) {
      return head_ - tail_;
    }
    return Capacity - (tail_ - head_);
  }

  [[nodiscard]] bool empty() const noexcept { return tail_ == head_; }

  [[nodiscard]] constexpr std::size_t capacity() const noexcept { return Capacity - 1U; }

 private:
  std::array<T, Capacity> slots_{};
  std::size_t head_{};
  std::size_t tail_{};
};

}  // namespace axo
