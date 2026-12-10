#pragma once

#include "Engine/Common/CommonHeaders.h"
#include "Engine/Graphics/RHI/Core/RHIResourceLedger.h"
#include "Engine/Graphics/RHI/Core/FrameSlotCompletion.h"

#include <array>
#include <cstdint>

namespace primal::graphics::rhi {

struct P1LifecycleConfig {
    bool onDemandSurfaceCache = false;
    bool onDemandNanite = false;
};

struct P1SurfaceCacheConsumers {
    bool needsLightingNoDirect = false;
    bool needsIndirectOut = false;
};

/// P1 SurfaceCache on-demand & legacy lifecycle controller wired to RHIResourceLedger.
/// Manages the 6 optional 2048x2048 RGBA16F atlases (3x lighting_nodirect + 3x indirect_out = 192 MiB)
/// with atomic rollback on partial creation failure and fence-protected retirement.
class P1SurfaceCacheLifecycle {
public:
    static constexpr u64 kAtlasBytes = 2048ull * 2048ull * 8ull; // 32 MiB

    explicit P1SurfaceCacheLifecycle(RHIResourceLedger* ledger) : ledger_(ledger) {}

    bool Initialize(const P1LifecycleConfig& cfg, u64 frame, u64 ticket) {
        cfg_ = cfg;
        if (!cfg_.onDemandSurfaceCache) {
            P1SurfaceCacheConsumers all{true, true};
            return SyncConsumers(all, frame, 0, ticket);
        }
        return true;
    }

    bool Reconfigure(const P1LifecycleConfig& cfg, u64 frame, u64 ticket) {
        cfg_ = cfg;
        if (!cfg_.onDemandSurfaceCache) {
            P1SurfaceCacheConsumers all{true, true};
            return SyncConsumers(all, frame, 0, ticket);
        }
        return true;
    }

    void SetInjectCreateFailureAt(int index) { injectFailIndex_ = index; }

    bool IsPublishedReady() const {
        const bool ndOk = !activeConsumers_.needsLightingNoDirect || hasNoDirect_;
        const bool ioOk = !activeConsumers_.needsIndirectOut || hasIndirectOut_;
        return ndOk && ioOk;
    }

    bool SyncConsumers(const P1SurfaceCacheConsumers& desired, u64 frame, u32 frameSlot, u64 ticket) {
        if (!cfg_.onDemandSurfaceCache) {
            P1SurfaceCacheConsumers all{true, true};
            return ApplyTargetState(all, frame, frameSlot, ticket);
        }
        return ApplyTargetState(desired, frame, frameSlot, ticket);
    }

    void RecordLastUseSubmit(u64 frame, u32 frameSlot, u64 ticket) {
        if (!ledger_) return;
        for (u64 h : noDirectHandles_) {
            if (h != 0) ledger_->OnLastUseSubmit(h, frame, frameSlot, ticket);
        }
        for (u64 h : indirectOutHandles_) {
            if (h != 0) ledger_->OnLastUseSubmit(h, frame, frameSlot, ticket);
        }
    }

    void Shutdown(u64 frame, u32 frameSlot, u64 retireTicket) {
        ReleaseGroup(noDirectHandles_, hasNoDirect_, frame, frameSlot, retireTicket);
        ReleaseGroup(indirectOutHandles_, hasIndirectOut_, frame, frameSlot, retireTicket);
        activeConsumers_ = {};
    }

    void OnFenceCompleted(u64 completedTicket, u64 frame) {
        if (ledger_) {
            ledger_->OnRetireCompleted(completedTicket, frame);
        }
    }

private:
    bool ApplyTargetState(const P1SurfaceCacheConsumers& target, u64 frame, u32 frameSlot, u64 ticket) {
        // Retire groups no longer needed
        if (!target.needsLightingNoDirect && hasNoDirect_) {
            ReleaseGroup(noDirectHandles_, hasNoDirect_, frame, frameSlot, ticket);
        }
        if (!target.needsIndirectOut && hasIndirectOut_) {
            ReleaseGroup(indirectOutHandles_, hasIndirectOut_, frame, frameSlot, ticket);
        }

        // Atomically create newly needed groups; rollback partial allocations on failure
        int createOrdinal = 0;
        std::array<u64, 3> pendingNoDirect{};
        std::array<u64, 3> pendingIndirect{};
        bool createdND = false;
        bool createdIO = false;

        auto rollback = [&]() {
            if (ledger_) {
                for (u64 h : pendingNoDirect) {
                    if (h != 0) {
                        ledger_->OnLogicalRelease(h, frame, frameSlot, ticket);
                        ledger_->OnRetireCompleted(ticket, frame);
                    }
                }
                for (u64 h : pendingIndirect) {
                    if (h != 0) {
                        ledger_->OnLogicalRelease(h, frame, frameSlot, ticket);
                        ledger_->OnRetireCompleted(ticket, frame);
                    }
                }
            }
        };

        if (target.needsLightingNoDirect && !hasNoDirect_) {
            for (u32 i = 0; i < 3; ++i) {
                if (injectFailIndex_ == createOrdinal++) {
                    if (ledger_) ledger_->OnCreateFailed(ResourceOwner::SurfaceCache, kAtlasBytes, frame);
                    rollback();
                    activeConsumers_ = target;
                    return false;
                }
                if (ledger_) {
                    const u64 backingId = ++nextBackingId_;
                    pendingNoDirect[i] = ledger_->OnCreateSucceeded(
                        ResourceOwner::SurfaceCache, backingId, kAtlasBytes, kAtlasBytes,
                        ResourceBindingKind::Primary, frame, ticket);
                }
            }
            createdND = true;
        }

        if (target.needsIndirectOut && !hasIndirectOut_) {
            for (u32 i = 0; i < 3; ++i) {
                if (injectFailIndex_ == createOrdinal++) {
                    if (ledger_) ledger_->OnCreateFailed(ResourceOwner::SurfaceCache, kAtlasBytes, frame);
                    rollback();
                    activeConsumers_ = target;
                    return false;
                }
                if (ledger_) {
                    const u64 backingId = ++nextBackingId_;
                    pendingIndirect[i] = ledger_->OnCreateSucceeded(
                        ResourceOwner::SurfaceCache, backingId, kAtlasBytes, kAtlasBytes,
                        ResourceBindingKind::Primary, frame, ticket);
                }
            }
            createdIO = true;
        }

        if (createdND) {
            noDirectHandles_ = pendingNoDirect;
            hasNoDirect_ = true;
        }
        if (createdIO) {
            indirectOutHandles_ = pendingIndirect;
            hasIndirectOut_ = true;
        }
        activeConsumers_ = target;
        return true;
    }

    void ReleaseGroup(std::array<u64, 3>& group, bool& flag, u64 frame, u32 frameSlot, u64 retireTicket) {
        if (!flag) return;
        if (ledger_) {
            for (u64& h : group) {
                if (h != 0) {
                    ledger_->OnLogicalRelease(h, frame, frameSlot, retireTicket);
                    h = 0;
                }
            }
        }
        flag = false;
    }

    RHIResourceLedger* ledger_ = nullptr;
    P1LifecycleConfig cfg_{};
    P1SurfaceCacheConsumers activeConsumers_{};
    std::array<u64, 3> noDirectHandles_{};
    std::array<u64, 3> indirectOutHandles_{};
    bool hasNoDirect_ = false;
    bool hasIndirectOut_ = false;
    int injectFailIndex_ = -1;
    u64 nextBackingId_ = 1000;
};

struct NanitePagePayloadRecord {
    u32 pageId = 0;
    u32 generation = 0;
    u64 payloadChecksum = 0;
    u64 uploadTicket = 0;
};

/// P1 Nanite page-pool on-demand & legacy lifecycle controller wired to RHIResourceLedger.
class P1NaniteLifecycle {
public:
    explicit P1NaniteLifecycle(RHIResourceLedger* ledger) : ledger_(ledger) {}

    bool Initialize(const P1LifecycleConfig& cfg, u64 poolBytes, u64 frame, u64 ticket) {
        cfg_ = cfg;
        poolBytes_ = poolBytes;
        if (!cfg_.onDemandNanite) {
            return EnsurePoolAllocated(frame, ticket);
        }
        return true;
    }

    bool Reconfigure(const P1LifecycleConfig& cfg, u64 poolBytes, u64 frame, u64 ticket) {
        cfg_ = cfg;
        poolBytes_ = poolBytes;
        if (!cfg_.onDemandNanite) {
            return EnsurePoolAllocated(frame, ticket);
        }
        return true;
    }

    bool RequestAndUploadPage(u32 pageId, u64 payloadChecksum, u64 frame, u64 uploadTicket) {
        if (!EnsurePoolAllocated(frame, uploadTicket)) return false;

        for (u64 i = 0; i < residentPages_.size(); ++i) {
            if (residentPages_[i].pageId == pageId) {
                return true; // Duplicate request: no duplicate allocation
            }
        }
        NanitePagePayloadRecord rec{};
        rec.pageId = pageId;
        rec.generation = poolGeneration_;
        rec.payloadChecksum = payloadChecksum;
        rec.uploadTicket = uploadTicket;
        residentPages_.push_back(rec);
        return true;
    }

    bool VerifyDrawRead(u32 pageId, u64 expectedChecksum, u64 completedTicket) const {
        if (poolHandle_ == 0) return false;
        for (u64 i = 0; i < residentPages_.size(); ++i) {
            const auto& rec = residentPages_[i];
            if (rec.pageId == pageId && rec.generation == poolGeneration_) {
                return rec.payloadChecksum == expectedChecksum && rec.uploadTicket <= completedTicket;
            }
        }
        return false;
    }

    void RecordLastUseSubmit(u64 frame, u32 frameSlot, u64 ticket) {
        if (ledger_ && poolHandle_ != 0) {
            ledger_->OnLastUseSubmit(poolHandle_, frame, frameSlot, ticket);
        }
    }

    void BeginSceneUnload(u64 frame, u32 frameSlot, u64 retireTicket) {
        residentPages_.clear();
        if (ledger_ && poolHandle_ != 0) {
            ledger_->OnLogicalRelease(poolHandle_, frame, frameSlot, retireTicket);
            poolHandle_ = 0;
        }
    }

    void Shutdown(u64 frame, u32 frameSlot, u64 retireTicket) {
        BeginSceneUnload(frame, frameSlot, retireTicket);
    }

    void OnFenceCompleted(u64 completedTicket, u64 frame) {
        if (ledger_) {
            ledger_->OnRetireCompleted(completedTicket, frame);
        }
    }

private:
    bool EnsurePoolAllocated(u64 frame, u64 ticket) {
        if (poolHandle_ != 0) return true;
        if (!ledger_) return false;
        const u64 backingId = ++nextBackingId_;
        poolHandle_ = ledger_->OnCreateSucceeded(
            ResourceOwner::Nanite, backingId, poolBytes_, poolBytes_,
            ResourceBindingKind::Primary, frame, ticket);
        ++poolGeneration_;
        return poolHandle_ != 0;
    }

    RHIResourceLedger* ledger_ = nullptr;
    P1LifecycleConfig cfg_{};
    u64 poolBytes_ = 0;
    u64 poolHandle_ = 0;
    u32 poolGeneration_ = 0;
    u64 nextBackingId_ = 2000;
    primal::utl::vector<NanitePagePayloadRecord> residentPages_;
};

} // namespace primal::graphics::rhi
