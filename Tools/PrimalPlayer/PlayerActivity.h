#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <optional>

// Platform delegates on the UI thread own the reasons. The render thread reads
// one snapshot, including a generation so a complete interruption between two
// frames is still observable.
class PlayerActivity {
public:
    enum Reason : unsigned { Focus = 1, Background = 2, Menu = 4, Inactive = 8, Hidden = 16 };

    bool Set(Reason reason, bool blocked) {
        const unsigned next = blocked ? reasons_ | reason : reasons_ & ~reason;
        const bool transition = (next == 0) != (reasons_ == 0);
        reasons_ = next;
        if (transition) {
            const auto generation = (Snapshot() >> 1) + 1;
            snapshot_.store((generation << 1) | (next != 0), std::memory_order_release);
        }
        return transition;
    }
    std::uint64_t Snapshot() const { return snapshot_.load(std::memory_order_acquire); }
    static bool Suspended(std::uint64_t state) { return (state & 1) != 0; }

private:
    unsigned reasons_ = 0;
    std::atomic<std::uint64_t> snapshot_{0};
};

// Metal can temporarily have no drawable. Bound repeated presentation
// failures by elapsed foreground time, independent of the frame rate.
class PlayerDrawableTimeout {
public:
    using Clock = std::chrono::steady_clock;
    bool Expired(bool failed, Clock::time_point now) {
        if (!failed) { firstMiss_.reset(); return false; }
        if (!firstMiss_) firstMiss_ = now;
        return now - *firstMiss_ >= std::chrono::seconds(2);
    }
private:
    std::optional<Clock::time_point> firstMiss_;
};
