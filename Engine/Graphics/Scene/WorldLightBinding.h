#pragma once

#include "Graphics/RHI/Core/RHITypes.h"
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
};

} // namespace primal::graphics
