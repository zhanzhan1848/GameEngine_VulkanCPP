#pragma once

#include "Graphics/RenderGraph/RenderGraphDefinitions.h"
#include "Graphics/Scene/WorldLightSnapshot.h"
#include <array>

namespace primal::graphics {
class RenderSceneSnapshot;
namespace rhi { class RHIDeviceBase; }
namespace rendergraph { class RenderGraph; }
namespace nanite { class GPUDrivenDrawPipeline; }

struct WorldShadowPages {
    rendergraph::RGResourceHandle depth_rg{};
    rhi::ResourceHandle depth{rhi::handles::INVALID_RESOURCE};
    rhi::ResourceHandle views{rhi::handles::INVALID_RESOURCE};
    u32 count{};
};

class WorldShadowAtlas {
public:
    // The reference allocator redraws selected views into this completed slot.
    // Every remaining light continues to use the scene BVH.
    static constexpr u32 kPages = 16, kPageSize = 256, kColumns = 4;
    WorldShadowPages AddPass(rendergraph::RenderGraph& graph, nanite::GPUDrivenDrawPipeline& draw,
                             const RenderSceneSnapshot& snapshot, std::span<const WorldLightRecord> lights,
                             u32 slot, u32 budget);
    void Shutdown(rhi::RHIDeviceBase& device);

private:
    struct Slot {
        rhi::ResourceHandle atlas{rhi::handles::INVALID_RESOURCE};
        rhi::ResourceHandle views{rhi::handles::INVALID_RESOURCE};
        rhi::ResourceHandle uniforms{rhi::handles::INVALID_RESOURCE};
        rhi::ResourceHandle clusters{rhi::handles::INVALID_RESOURCE};
        u32 cluster_count{};
        std::array<rhi::DescriptorSetHandle, kPages> sets;
        Slot() { sets.fill(rhi::handles::INVALID_DESCRIPTOR_SET); }
    };
    std::array<Slot, 3> slots_;
};
} // namespace primal::graphics
