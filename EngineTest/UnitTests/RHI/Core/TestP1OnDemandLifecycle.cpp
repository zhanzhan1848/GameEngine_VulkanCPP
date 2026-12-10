#include "Engine/Graphics/RHI/Core/RHIResourceLedger.h"
#include "Engine/Graphics/RHI/Core/FrameSlotCompletion.h"
#include "Engine/Graphics/RHI/Core/P1OnDemandLifecycle.h"

#include <cassert>
#include <cstdio>
#include <vector>

using namespace primal::graphics::rhi;

namespace {

constexpr u64 kAtlas2048RGBA16FBytes = 2048ull * 2048ull * 8ull; // 32 MiB
constexpr u64 kSixAtlasesBytes = 6ull * kAtlas2048RGBA16FBytes;  // 192 MiB
constexpr u64 kNaniteDefaultPoolBytes = 256ull * 1024ull * 1024ull; // 256 MiB

void TestBaselineLegacyPolicyLedgerObservability() {
    RHIResourceLedger ledger;
    P1SurfaceCacheLifecycle sc(&ledger);
    P1NaniteLifecycle nanite(&ledger);

    P1LifecycleConfig cfg{};
    cfg.onDemandSurfaceCache = false;
    cfg.onDemandNanite = false;

    // Legacy SC allocates all 6 atlases upfront even with no consumers
    assert(sc.Initialize(cfg, /*frame=*/1, /*ticket=*/10));
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveHandles == 6);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveBytes == kSixAtlasesBytes);

    // Legacy Nanite allocates 256 MiB pool upfront even on empty working set
    assert(nanite.Initialize(cfg, kNaniteDefaultPoolBytes, /*frame=*/1, /*ticket=*/10));
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveHandles == 1);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveBytes == kNaniteDefaultPoolBytes);

    // Last-use submit & shutdown drain
    sc.RecordLastUseSubmit(/*frame=*/2, /*frameSlot=*/0, /*ticket=*/20);
    nanite.RecordLastUseSubmit(/*frame=*/2, /*frameSlot=*/0, /*ticket=*/20);

    sc.Shutdown(/*frame=*/3, /*frameSlot=*/1, /*retireTicket=*/20);
    nanite.Shutdown(/*frame=*/3, /*frameSlot=*/1, /*retireTicket=*/20);

    // Still retiring before fence completes
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).retiringHandles == 6);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).retiringHandles == 1);

    // Fence drain
    sc.OnFenceCompleted(/*completedTicket=*/20, /*frame=*/4);
    nanite.OnFenceCompleted(/*completedTicket=*/20, /*frame=*/4);

    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveHandles == 0);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).retiringHandles == 0);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveHandles == 0);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).retiringHandles == 0);
    std::printf("[PASS] TestBaselineLegacyPolicyLedgerObservability\n");
}

void TestSCOnlyOnDemandFaultInjectionAndInFlightSwitch() {
    RHIResourceLedger ledger;
    P1SurfaceCacheLifecycle sc(&ledger);

    P1LifecycleConfig cfg{};
    cfg.onDemandSurfaceCache = true;
    cfg.onDemandNanite = false;

    assert(sc.Initialize(cfg, /*frame=*/1, /*ticket=*/10));
    // No consumers -> 0 bytes allocated (saves 192 MiB)
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveHandles == 0);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveBytes == 0);

    // Inject creation failure on the 2nd texture (index 1)
    sc.SetInjectCreateFailureAt(1);
    P1SurfaceCacheConsumers consumers{};
    consumers.needsLightingNoDirect = true;
    consumers.needsIndirectOut = true;
    assert(!sc.SyncConsumers(consumers, /*frame=*/2, /*frameSlot=*/0, /*ticket=*/20));
    // Partial allocations must be rolled back, no half-published handles
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveHandles == 0);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).createFailureCount == 1);
    assert(!sc.IsPublishedReady());

    // Clear fault injection and retry -> full recovery
    sc.SetInjectCreateFailureAt(-1);
    assert(sc.SyncConsumers(consumers, /*frame=*/3, /*frameSlot=*/1, /*ticket=*/30));
    assert(sc.IsPublishedReady());
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveHandles == 6);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveBytes == kSixAtlasesBytes);

    // Record in-flight use on ticket 40, then switch off consumers
    sc.RecordLastUseSubmit(/*frame=*/4, /*frameSlot=*/2, /*ticket=*/40);
    P1SurfaceCacheConsumers none{};
    assert(sc.SyncConsumers(none, /*frame=*/5, /*frameSlot=*/0, /*ticket=*/40));
    // Old generation must remain retiring until ticket 40 completes
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveHandles == 0);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).retiringHandles == 6);

    sc.OnFenceCompleted(/*completedTicket=*/39, /*frame=*/6);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).retiringHandles == 6);

    sc.OnFenceCompleted(/*completedTicket=*/40, /*frame=*/7);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).retiringHandles == 0);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveBytes == 0);
    std::printf("[PASS] TestSCOnlyOnDemandFaultInjectionAndInFlightSwitch\n");
}

void TestNaniteOnlyOnDemandPayloadAndSceneSwitch() {
    RHIResourceLedger ledger;
    P1NaniteLifecycle nanite(&ledger);

    P1LifecycleConfig cfg{};
    cfg.onDemandSurfaceCache = false;
    cfg.onDemandNanite = true;

    // Empty working set: 0 bytes allocated
    assert(nanite.Initialize(cfg, kNaniteDefaultPoolBytes, /*frame=*/1, /*ticket=*/10));
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveHandles == 0);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveBytes == 0);

    // First real request triggers pool creation + payload write + checksum
    const u64 payloadChecksum = 0xDEADBEEF12345678ull;
    assert(nanite.RequestAndUploadPage(/*pageId=*/42, payloadChecksum, /*frame=*/2, /*ticket=*/25));
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveHandles == 1);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveBytes == kNaniteDefaultPoolBytes);
    assert(nanite.VerifyDrawRead(/*pageId=*/42, payloadChecksum, /*completedTicket=*/25));
    assert(!nanite.VerifyDrawRead(/*pageId=*/42, payloadChecksum, /*completedTicket=*/24)); // upload not complete

    // Duplicate request must not allocate a second pool
    assert(nanite.RequestAndUploadPage(/*pageId=*/42, payloadChecksum, /*frame=*/3, /*ticket=*/26));
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveHandles == 1);

    // Scene switch retires old pool protected by lastUseTicket
    nanite.RecordLastUseSubmit(/*frame=*/4, /*frameSlot=*/1, /*ticket=*/50);
    nanite.BeginSceneUnload(/*frame=*/5, /*frameSlot=*/2, /*retireTicket=*/50);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveHandles == 0);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).retiringHandles == 1);

    nanite.OnFenceCompleted(/*completedTicket=*/49, /*frame=*/6);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).retiringHandles == 1);

    nanite.OnFenceCompleted(/*completedTicket=*/50, /*frame=*/7);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).retiringHandles == 0);
    std::printf("[PASS] TestNaniteOnlyOnDemandPayloadAndSceneSwitch\n");
}

void TestCombined20RoundTripsAndIndependentFallback() {
    RHIResourceLedger ledger;
    P1SurfaceCacheLifecycle sc(&ledger);
    P1NaniteLifecycle nanite(&ledger);

    P1LifecycleConfig cfg{};
    cfg.onDemandSurfaceCache = true;
    cfg.onDemandNanite = true;

    assert(sc.Initialize(cfg, /*frame=*/1, /*ticket=*/1));
    assert(nanite.Initialize(cfg, kNaniteDefaultPoolBytes, /*frame=*/1, /*ticket=*/1));

    u64 frame = 2;
    u64 ticket = 10;
    for (int round = 0; round < 20; ++round) {
        P1SurfaceCacheConsumers on{};
        on.needsLightingNoDirect = true;
        on.needsIndirectOut = (round % 2 == 0);
        assert(sc.SyncConsumers(on, frame, static_cast<u32>(frame % 3), ticket));
        assert(nanite.RequestAndUploadPage(static_cast<u32>(100 + round), 0x1000ull + round, frame, ticket));

        sc.RecordLastUseSubmit(frame, static_cast<u32>(frame % 3), ticket);
        nanite.RecordLastUseSubmit(frame, static_cast<u32>(frame % 3), ticket);

        // Toggle off & unload
        P1SurfaceCacheConsumers off{};
        assert(sc.SyncConsumers(off, frame + 1, static_cast<u32>((frame + 1) % 3), ticket));
        nanite.BeginSceneUnload(frame + 1, static_cast<u32>((frame + 1) % 3), ticket);

        // Drain fence
        sc.OnFenceCompleted(ticket, frame + 2);
        nanite.OnFenceCompleted(ticket, frame + 2);

        assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveHandles == 0);
        assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).retiringHandles == 0);
        assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveHandles == 0);
        assert(ledger.GetOwnerStats(ResourceOwner::Nanite).retiringHandles == 0);

        frame += 3;
        ticket += 10;
    }

    // Independent fallback: disable SC on-demand first, then Nanite on-demand
    cfg.onDemandSurfaceCache = false;
    assert(sc.Reconfigure(cfg, frame++, ticket));
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveHandles == 6);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveHandles == 0);

    cfg.onDemandNanite = false;
    assert(nanite.Reconfigure(cfg, kNaniteDefaultPoolBytes, frame++, ticket));
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).liveHandles == 1);

    // Clean shutdown
    sc.Shutdown(frame, 0, ticket);
    nanite.Shutdown(frame, 0, ticket);
    sc.OnFenceCompleted(ticket, frame + 1);
    nanite.OnFenceCompleted(ticket, frame + 1);
    assert(ledger.GetGlobalStats().liveHandles == 0);
    assert(ledger.GetGlobalStats().retiringHandles == 0);
    std::printf("[PASS] TestCombined20RoundTripsAndIndependentFallback\n");
}

} // namespace

int main() {
    TestBaselineLegacyPolicyLedgerObservability();
    TestSCOnlyOnDemandFaultInjectionAndInFlightSwitch();
    TestNaniteOnlyOnDemandPayloadAndSceneSwitch();
    TestCombined20RoundTripsAndIndependentFallback();
    std::printf("All P1 on-demand lifecycle tests passed.\n");
    return 0;
}
