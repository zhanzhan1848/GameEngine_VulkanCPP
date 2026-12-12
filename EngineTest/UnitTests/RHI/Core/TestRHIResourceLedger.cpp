#include "Engine/Graphics/RHI/Core/RHIResourceLedger.h"

#include <cassert>
#include <cstdio>

using namespace primal::graphics::rhi;

static void TestBackingDedupAndOwnerAccounting() {
    RHIResourceLedger ledger;
    FrameSlotCompletion slotCompletion;

    // 1. Create a 10 MiB backing owned by SurfaceCache
    constexpr u64 k10MiB = 10ull * 1024ull * 1024ull;
    const u64 h1 = ledger.OnCreateSucceeded(ResourceOwner::SurfaceCache, /*backingId*/ 100,
                                            /*logicalBytes*/ k10MiB, /*physicalBytes*/ k10MiB,
                                            ResourceBindingKind::Primary, /*frame*/ 1, /*ticket*/ 10);
    assert(h1 != 0);
    assert(ledger.GetGlobalStats().liveHandles == 1);
    assert(ledger.GetGlobalStats().liveLogicalBytes == k10MiB);
    assert(ledger.GetGlobalStats().physicalCommittedBytes == k10MiB);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).liveBytes == k10MiB);

    // 2. Add a View, Import, and Alias referencing the SAME backingId=100
    // Physical bytes MUST be deduplicated (still 10 MiB), while logical handles increase.
    const u64 hView = ledger.OnCreateSucceeded(ResourceOwner::SurfaceCache, /*backingId*/ 100,
                                               k10MiB, k10MiB, ResourceBindingKind::View, 1, 10);
    const u64 hImport = ledger.OnCreateSucceeded(ResourceOwner::RenderGraph, /*backingId*/ 100,
                                                 k10MiB, k10MiB, ResourceBindingKind::Import, 1, 10);
    const u64 hAlias = ledger.OnCreateSucceeded(ResourceOwner::History, /*backingId*/ 100,
                                                k10MiB, k10MiB, ResourceBindingKind::Alias, 1, 10);
    assert(hView != 0 && hImport != 0 && hAlias != 0);
    assert(ledger.GetGlobalStats().liveHandles == 4);
    assert(ledger.GetGlobalStats().physicalCommittedBytes == k10MiB);
    assert(ledger.GetGlobalStats().deduplicatedAliasCount == 3);

    // 3. Bind & LastUseSubmit
    ledger.OnBind(h1, /*frame*/ 2);
    ledger.OnLastUseSubmit(h1, /*frame*/ 2, /*slot*/ 0, /*ticket*/ 20);

    // 4. Logical release moves handle into retiring state until completion ticket
    assert(ledger.OnLogicalRelease(h1, /*frame*/ 2, /*slot*/ 0, /*retireTicket*/ 20));
    assert(ledger.GetGlobalStats().liveHandles == 3);
    assert(ledger.GetGlobalStats().retiringHandles == 1);
    assert(ledger.GetOwnerStats(ResourceOwner::SurfaceCache).retiringBytes == k10MiB);

    // 5. Duplicate release must be rejected and counted
    assert(!ledger.OnLogicalRelease(h1, /*frame*/ 2, /*slot*/ 0, /*retireTicket*/ 20));
    assert(ledger.GetGlobalStats().duplicateReleaseCount == 1);

    // 6. Retire completed after frame slot completion
    slotCompletion.Publish(0);
    ledger.OnRetireCompleted(/*completedTicket*/ 20, /*frame*/ 3);
    assert(ledger.GetGlobalStats().retiringHandles == 0);
    // Backing still has 3 active refs (view, import, alias), so physical bytes remain committed
    assert(ledger.GetGlobalStats().physicalCommittedBytes == k10MiB);

    // Release remaining 3 refs and retire
    assert(ledger.OnLogicalRelease(hView, 3, 0, 21));
    assert(ledger.OnLogicalRelease(hImport, 3, 0, 21));
    assert(ledger.OnLogicalRelease(hAlias, 3, 0, 21));
    ledger.OnRetireCompleted(21, 4);
    ledger.OnPhysicalBlockReturned(/*backingId*/ 100, k10MiB, 4);
    assert(ledger.GetGlobalStats().physicalCommittedBytes == 0);
    assert(ledger.GetGlobalStats().peakPhysicalCommittedBytes == k10MiB);
}

static void TestCreateFailureBudgetAndHeapPolling() {
    RHIResourceLedger ledger;

    constexpr u64 k4MiB = 4ull * 1024ull * 1024ull;
    ledger.OnCreateFailed(ResourceOwner::Nanite, k4MiB, /*frame*/ 5);
    assert(ledger.GetGlobalStats().createFailureCount == 1);
    assert(ledger.GetOwnerStats(ResourceOwner::Nanite).createFailureCount == 1);

    // Missing OS budget
    ledger.OnHeapSample(/*intervalMs*/ 16.0, /*driverUsage*/ 128ull << 20,
                        /*driverBudget*/ 0, /*budgetAvailable*/ false,
                        /*processRss*/ 512ull << 20, /*frame*/ 6);
    assert(!ledger.GetHeapStats().budgetAvailable);
    assert(ledger.GetHeapStats().missingBudgetSampleCount == 1);
    assert(ledger.GetHeapStats().observedMaxDriverUsageBytes == (128ull << 20));

    // Subsequent valid sample with higher usage updates observed max
    ledger.OnHeapSample(/*intervalMs*/ 16.0, /*driverUsage*/ 256ull << 20,
                        /*driverBudget*/ 1024ull << 20, /*budgetAvailable*/ true,
                        /*processRss*/ 600ull << 20, /*frame*/ 7);
    assert(ledger.GetHeapStats().budgetAvailable);
    assert(ledger.GetHeapStats().observedMaxDriverUsageBytes == (256ull << 20));
    assert(ledger.GetHeapStats().observedMaxProcessRssBytes == (600ull << 20));
}

static void TestLogicalKeyGenerationBump() {
    RHIResourceLedger ledger;
    constexpr u64 kKey = 0xABCDull;
    constexpr u64 kBytes = 1024ull;
    const u64 h1 = ledger.OnCreateSucceeded(ResourceOwner::SurfaceCache, 1, kBytes, kBytes,
                                            ResourceBindingKind::Primary, 1, 10, kKey);
    const u64 h2 = ledger.OnCreateSucceeded(ResourceOwner::SurfaceCache, 2, kBytes, kBytes,
                                            ResourceBindingKind::Primary, 2, 20, kKey);
    assert(ledger.GetHandleGeneration(h1) == 1);
    assert(ledger.GetHandleGeneration(h2) == 2);
    assert(ledger.GetHandleLogicalKey(h1) == kKey);
    assert(ledger.GetHandleLogicalKey(h2) == kKey);
}

int main() {
    TestBackingDedupAndOwnerAccounting();
    TestCreateFailureBudgetAndHeapPolling();
    TestLogicalKeyGenerationBump();
    std::printf("[UnitRHIResourceLedger] ALL PASSED\n");
    return 0;
}
