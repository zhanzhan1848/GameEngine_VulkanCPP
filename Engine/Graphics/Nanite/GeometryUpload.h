#pragma once

#include "../RHI/Core/RHITypes.h"
#include <cstring>

namespace primal::graphics::nanite {

// Merged geometry uses host-visible buffers where available. On D3D12 the
// UAV-capable default heap requires the device staging path instead.
template<class Device>
bool UploadGeometryBuffer(Device& device, rhi::ResourceHandle buffer,
                          const void* data, u64 bytes, u64 capacity) {
    if (buffer == rhi::handles::INVALID_RESOURCE || !data || !bytes || bytes > capacity)
        return false;
    if (void* dst = device.MapBuffer(buffer)) {
        std::memcpy(dst, data, bytes);
        device.UnmapBuffer(buffer);
        return true;
    }
    return device.UpdateBufferData(buffer, data, bytes, 0);
}

} // namespace primal::graphics::nanite
