#pragma once
#include <array>
#include <cstdint>
namespace primal::graphics::rhi {
// Render-thread contract: publish only after the host's slot fence succeeded.
// A frame number or device BeginFrame by itself never proves completion.
class FrameSlotCompletion {
    std::array<uint64_t,3> serials_{};
    uint32_t active_=UINT32_MAX;
public:
    void Invalidate(){active_=UINT32_MAX;}
    bool Publish(uint32_t slot){
        if(slot>=serials_.size() || serials_[slot]==UINT64_MAX){Invalidate();return false;}
        ++serials_[slot];active_=slot;return true;
    }
    uint64_t Serial(uint32_t slot)const{return slot<serials_.size()?serials_[slot]:0;}
    bool CanReuse(uint32_t slot,uint64_t previous)const{
        return slot<serials_.size() && active_==slot && serials_[slot]>previous;
    }
};

// Render-thread submission order for one graphics queue. Slot serials are
// independent witnesses. A successful wait on a later submission also covers
// earlier work on that queue. Never compare serials from different slots.
class GraphicsSubmissionTimeline {
    struct Slot { uint64_t ticket{}, serial{}; };
    std::array<Slot, 3> slots_{};
    uint64_t submitted_{}, completed_{};
public:
    uint64_t Submitted() const { return submitted_; }
    uint64_t Completed() const { return completed_; }
    bool Pending() const { return completed_ != submitted_; }

    uint64_t Commit(const FrameSlotCompletion& fences, uint32_t slot) {
        if (slot >= slots_.size() || submitted_ == UINT64_MAX) return 0;
        slots_[slot] = {++submitted_, fences.Serial(slot)};
        return submitted_;
    }

    bool Poll(const FrameSlotCompletion& fences, uint32_t slot) {
        if (slot >= slots_.size()) return false;
        const Slot& prior = slots_[slot];
        if (prior.ticket <= completed_ || !fences.CanReuse(slot, prior.serial)) return false;
        completed_ = prior.ticket;
        return true;
    }

    bool CompleteLatest(uint64_t ticket, bool waitSucceeded) {
        if (!waitSucceeded || !Pending() || ticket != submitted_) return false;
        completed_ = ticket;
        return true;
    }
};
}
