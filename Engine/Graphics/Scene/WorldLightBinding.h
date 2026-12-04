#pragma once

#include "Graphics/RHI/Core/RHITypes.h"
#include "Graphics/RenderGraph/RenderGraphDefinitions.h"
#include <array>
#include <cstdlib>
#include <cstring>

namespace primal::graphics {

inline bool WantsWorldLights(rhi::RHIPlatform platform) {
    const char* option = std::getenv("PRIMAL_VK_WORLD_LIGHTS");
    return platform == rhi::RHIPlatform::Vulkan && option && std::strcmp(option, "1") == 0;
}

struct WorldLightBinding {
    rhi::ResourceHandle table{rhi::handles::INVALID_RESOURCE};
    std::array<rhi::ResourceHandle, 4> geometry{};
    std::array<u64, 4> geometry_bytes{};
    u64 table_bytes{};
    u32 slot{};
    u32 sky_samples{};
    int sky_display_mode{-1}; // -1 legacy procedural, 0 hidden, 1 authored HDR
    rhi::ResourceHandle display_sky{rhi::handles::INVALID_RESOURCE};
    u64 scene_epoch{};
    rhi::ResourceHandle immutable_material{rhi::handles::INVALID_RESOURCE};
    rhi::ResourceHandle diffuse_sky{rhi::handles::INVALID_RESOURCE};
    rhi::SamplerHandle sky_sampler{rhi::handles::INVALID_SAMPLER};
    rendergraph::RGResourceHandle shadow_atlas_rg{};
    rhi::ResourceHandle shadow_atlas{rhi::handles::INVALID_RESOURCE};
    rhi::ResourceHandle shadow_views{rhi::handles::INVALID_RESOURCE};
    u64 shadow_view_bytes{};
    rhi::ResourceHandle sun_info{rhi::handles::INVALID_RESOURCE};
    u64 sun_info_bytes{};
    u64 sun_cache_generation{};
    u32 sun_entity{};
    float sun_bias{};
    rhi::ResourceHandle candidates{rhi::handles::INVALID_RESOURCE};
    u64 candidate_bytes{};
    rhi::ResourceHandle surface_table{rhi::handles::INVALID_RESOURCE};
    rhi::ResourceHandle surface_geometry{rhi::handles::INVALID_RESOURCE};
    u64 surface_table_bytes{}, surface_geometry_bytes{};
    rhi::ResourceHandle surface_emission{rhi::handles::INVALID_RESOURCE};
    rendergraph::RGResourceHandle surface_emission_rg{};
    std::array<rhi::ResourceHandle, 4> sun_depth{};
    std::array<rendergraph::RGResourceHandle, 4> sun_depth_rg{};
};

} // namespace primal::graphics
