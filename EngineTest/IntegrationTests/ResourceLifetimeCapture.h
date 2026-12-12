#pragma once

#include "Graphics/RenderPipeline/StandardRenderPipeline.h"
#include "Graphics/Nanite/NaniteStreamingManager.h"
#include "Graphics/Lumen/GIWarmup.h"

#include <cstdlib>
#include <cstring>
#include <fstream>
#include <charconv>

namespace primal::test {

// Test-host only. Keep per-frame I/O out of performance captures and the engine.
class ResourceLifetimeCapture {
    using Event = graphics::rhi::ResourceLedgerEvent;
    using Device = graphics::rhi::RHIDeviceBase;
    using Sample = void (*)(Device&, std::ostream&, const Event*);
    Device* device_{};
    Sample sample_{};
    std::ofstream out_;
    u32 cycles_{}, cycle_{}, step_{};
    bool timing_{}, tracking_{}, indirectRecovery_{};
    u32 recoveryGIFrame_{};
    graphics::RenderPipelineSettings previous_{};
    static constexpr u32 warmup = 8, steps = 10;
    // The N-2 lighting source needs two fresh slots, then exercise two
    // complete V5 stride-4 refresh periods before releasing this generation.
    static constexpr u32 recoveryWarmup = 120, recoveryOn = 10, recoveryGenerations = 3;

    static void Record(void* context, const Event& event) {
        auto& self = *static_cast<ResourceLifetimeCapture*>(context);
        using namespace graphics::rhi;
        if (event.kind == ResourceLedgerEventKind::Bind) return;
        self.out_ << "{\"phase\":\"P1\",\"event\":\"resource\",\"kind\":" << u32(event.kind)
                  << ",\"owner\":\"" << (event.owner == ResourceOwner::SurfaceCache ? "sc" : "nanite")
                  << "\",\"id\":" << event.handleId << ",\"generation\":" << event.generation
                  << ",\"rhi_backing\":" << event.backingId << ",\"bytes\":" << event.bytes
                  << ",\"frame\":" << event.frame << ",\"slot\":" << event.frameSlot
                  << ",\"queue\":\"graphics\",\"ticket\":" << event.completionTicket;
        if (event.kind == ResourceLedgerEventKind::CreateSucceeded && self.sample_)
            self.sample_(*self.device_, self.out_, &event);
        self.out_ << "}\n";
    }
    u64 lastCompleted_{};
    bool initialized_{};
    static bool Enabled(const char* name) {
        const auto* value = std::getenv(name);
        return value && !std::strcmp(value, "1");
    }

    void Snapshot(const graphics::StandardRenderPipeline& pipeline, const char* event) {
        using namespace graphics::rhi;
        const auto& switches = pipeline.GetP1SwitchReceipt();
        const auto& timeline = pipeline.ResourceSubmissions();
        out_ << std::boolalpha << "{\"phase\":\"P1\",\"frame\":" << pipeline.GetFrameCount()
             << ",\"event\":\"" << event << "\",\"ticket\":" << timeline.Submitted()
             << ",\"completed_ticket\":" << timeline.Completed()
             << ",\"cycle\":" << cycle_ << ",\"step\":" << step_
             << ",\"debug_view\":" << pipeline.GetPassDebugView()
             << ",\"render_scale\":" << pipeline.GetSettings().quality.render_scale
             << ",\"sc_requested\":" << switches.requestedOnDemandSurfaceCache
             << ",\"sc_effective\":" << switches.effectiveOnDemandSurfaceCache
             << ",\"nanite_requested\":" << switches.requestedOnDemandNanite
             << ",\"nanite_effective\":" << switches.effectiveOnDemandNanite;
        if (indirectRecovery_ && std::strcmp(event, "submitted") == 0) {
            const auto* pass = pipeline.GetSurfaceCachePass();
            if (!pass) std::_Exit(7);
            const auto& counts = pass->GetIndirectDispatchCounts();
            out_ << ",\"gi_frame\":" << recoveryGIFrame_
                 << ",\"gi_warmup\":" << graphics::lumen::GIWarmupFrames()
                 << ",\"indirect_dispatches\":{\"trace\":" << counts.trace
                 << ",\"resolve\":" << counts.resolve << ",\"reconstruct\":" << counts.reconstruct
                 << ",\"cold_resolve\":" << counts.coldResolve
                 << ",\"warm_resolve\":" << counts.warmResolve << "}";
        }
        for (const auto owner : {ResourceOwner::SurfaceCache, ResourceOwner::Nanite}) {
            const auto& stats = pipeline.GetResourceLedger().GetOwnerStats(owner);
            out_ << (owner == ResourceOwner::SurfaceCache ? ",\"sc\":{" : ",\"nanite\":{")
                 << "\"live_handles\":" << stats.liveHandles << ",\"live_bytes\":" << stats.liveBytes
                 << ",\"retiring_handles\":" << stats.retiringHandles << ",\"retiring_bytes\":" << stats.retiringBytes
                 << ",\"peak_in_flight_bytes\":" << stats.peakInFlightBytes
                 << ",\"create_failures\":" << stats.createFailureCount << "}";
        }
        if (const auto* manager = pipeline.GetStreamingManager()) {
            const auto& stats = manager->GetStats();
            out_ << ",\"page_requests\":" << stats.page_request_count
                 << ",\"page_allocations\":" << stats.logical_page_alloc_count
                 << ",\"page_draws\":" << stats.submitted_page_draws
                 << ",\"page_fallbacks\":" << stats.page_fallback_count
                 << ",\"pool_generation\":" << manager->GetPagePoolGeneration();
        }
        if (sample_) sample_(*device_, out_, nullptr);
        out_ << ",\"physical_committed_bytes\":null,\"physical_reason\":\"no per-owner whole-block release callback\"}\n";
        out_.flush();
        if (!out_) std::_Exit(7);
    }

    void ObserveCompletion(const graphics::StandardRenderPipeline& pipeline) {
        const auto completed = pipeline.ResourceSubmissions().Completed();
        if (completed > lastCompleted_) {
            lastCompleted_ = completed;
            Snapshot(pipeline, "completed");
        }
    }

public:
    static bool PerformanceRun() {
        return Enabled("PRIMAL_P1_TIMING") && Enabled("SPONZA_TIMING_ONLY") && !std::getenv("PRIMAL_P1_TRACE");
    }

    void Configure(graphics::StandardRenderPipeline& pipeline, Device& device, Sample sample) {
        device_ = &device;
        sample_ = sample;
        timing_ = PerformanceRun();
        const auto* path = std::getenv("PRIMAL_P1_TRACE");
        if (path && *path) {
            out_.open(path);
            if (!out_.is_open()) std::_Exit(7);
            pipeline.GetResourceLedger().SetEventSink(this, Record);
        }
        if (const char* c = std::getenv("PRIMAL_P1_CYCLES")) {
            const char* end = c + std::strlen(c);
            const auto result = std::from_chars(c, end, cycles_);
            if (result.ec != std::errc{} || result.ptr != end || cycles_ == 0 || cycles_ > 20 ||
                !out_.is_open() || !Enabled("PRIMAL_P1_SC") || !Enabled("PRIMAL_P1_NANITE")) std::_Exit(7);
        }
        indirectRecovery_ = Enabled("PRIMAL_P1_INDIRECT_RECOVERY");
        if (indirectRecovery_ && (cycles_ || !out_.is_open() || !Enabled("PRIMAL_P1_SC") ||
            !Enabled("PRIMAL_P1_NANITE") || Enabled("PRIMAL_P1_PAGE_DRAW") ||
            device.GetPlatform() != graphics::rhi::RHIPlatform::Vulkan)) std::_Exit(7);
        tracking_ = out_.is_open() || timing_ || Enabled("PRIMAL_P1_PAGE_DRAW") ||
                    Enabled("PRIMAL_P1_SC") || Enabled("PRIMAL_P1_NANITE");
        if (!tracking_) return;
        pipeline.EnableResourceSubmissions(Enabled("PRIMAL_P1_PAGE_DRAW"));
        pipeline.SetP1CandidateConfig({Enabled("PRIMAL_P1_SC"), Enabled("PRIMAL_P1_NANITE")});
    }

    void BeforeRender(graphics::StandardRenderPipeline& pipeline) {
        if (!out_.is_open()) return;
        if (!initialized_) {
            Snapshot(pipeline, "initialized");
            initialized_ = true;
        }
        const auto submitted = pipeline.ResourceSubmissions().Submitted();
        using graphics::PassDebugView;
        if (indirectRecovery_) {
            recoveryGIFrame_ = pipeline.GetGIFrameIndex();
            if (submitted < recoveryWarmup) return;
            cycle_ = 1 + u32((submitted - recoveryWarmup) / (recoveryOn + 1));
            step_ = u32((submitted - recoveryWarmup) % (recoveryOn + 1));
            if (cycle_ > recoveryGenerations) std::_Exit(7);
            if (!step_) pipeline.SetPassDebugView(u32(PassDebugView::SCIndirect));
            if (step_ == recoveryOn) {
                pipeline.SetPassDebugView(u32(PassDebugView::Off));
                pipeline.SetEditorMode(false);
            }
            return;
        }
        if (!cycles_ || submitted < warmup) return;
        cycle_ = 1 + u32((submitted - warmup) / steps);
        step_ = u32((submitted - warmup) % steps);
        if (cycle_ > cycles_) std::_Exit(7);
        switch (step_) {
        case 0: case 2:
            pipeline.SetPassDebugView(u32(PassDebugView::SCIndirect));
            break;
        case 1: case 3:
            pipeline.SetPassDebugView(u32(PassDebugView::Off));
            pipeline.SetEditorMode(false);
            break;
        case 4: pipeline.SetP1CandidateConfig({false, false}); break;
        case 5: pipeline.SetP1CandidateConfig({true, true}); break;
        case 6: {
            previous_ = pipeline.GetSettings();
            auto low = previous_;
            low.quality.enable_ddgi = low.quality.enable_surface_cache = false;
            low.quality.enable_screen_probes = low.quality.enable_ssgi = low.quality.enable_ssr = false;
            low.quality.render_scale *= 0.75f;
            pipeline.UpdateSettings(low);
            break;
        }
        case 7:
            pipeline.UpdateSettings(previous_);
            pipeline.ResetComparisonGIHistory();
            break;
        }
    }

    void AfterSubmit(graphics::StandardRenderPipeline& pipeline, u32 slot, graphics::rhi::SyncHandle fence, bool ok) {
        if (!tracking_) {
            (void)pipeline.CommitResourceSubmission(slot, fence, ok);
            return;
        }
        if (out_.is_open()) ObserveCompletion(pipeline);
        if (!pipeline.CommitResourceSubmission(slot, fence, ok)) {
            if (out_.is_open()) {
                Snapshot(pipeline, "submit_failed");
                std::_Exit(7);
            }
            return;
        }
        const auto submitted = pipeline.ResourceSubmissions().Submitted();
        if (timing_ && (submitted == 1 || submitted == 120)) {
            const auto& switches = pipeline.GetP1SwitchReceipt();
            PRIMAL_LOG_STREAM(Info, "Render") << "[P1] sc_requested=" << int(switches.requestedOnDemandSurfaceCache)
                << " sc_effective=" << int(switches.effectiveOnDemandSurfaceCache)
                << " nanite_requested=" << int(switches.requestedOnDemandNanite)
                << " nanite_effective=" << int(switches.effectiveOnDemandNanite) << std::endl;
        }
        if (out_.is_open()) Snapshot(pipeline, "submitted");
        if (cycles_ && cycle_ && step_ == steps - 1) {
            if (!pipeline.DrainResourceSubmissions()) std::_Exit(7);
            ObserveCompletion(pipeline);
            Snapshot(pipeline, "cycle_drained");
        }
    }

    void Finish(graphics::StandardRenderPipeline& pipeline) {
        if (!out_.is_open()) return;
        if (!pipeline.DrainResourceSubmissions()) {
            Snapshot(pipeline, "drain_failed");
            std::_Exit(7);
        }
        ObserveCompletion(pipeline);
        if (!pipeline.TryShutdown()) {
            Snapshot(pipeline, "shutdown_failed");
            std::_Exit(7);
        }
        if (cycles_ && pipeline.ResourceSubmissions().Submitted() != warmup + cycles_ * steps) std::_Exit(7);
        if (indirectRecovery_ && pipeline.ResourceSubmissions().Submitted() !=
            recoveryWarmup + recoveryGenerations * (recoveryOn + 1)) std::_Exit(7);
        pipeline.GetResourceLedger().SetEventSink(nullptr, nullptr);
        Snapshot(pipeline, "drained");
        out_.close();
    }
};

inline ResourceLifetimeCapture& LifetimeCapture() {
    static ResourceLifetimeCapture capture;
    return capture;
}
} // namespace primal::test
