#pragma once

#include "Graphics/RenderGraph/LumenCompareCapture.h"
#include "Graphics/Scene/WorldLightBinding.h"
#include "Graphics/Scene/WorldLightGrid2.h"
#include <string_view>

namespace primal::graphics::WorldLightAudit {

// WLA2 capture only. Vulkan and Metal append three blocks to the grid.
// D3D12 keeps the SRV range intact and binds one block per pass at u39.
constexpr const char* Pass = "WorldLight.Audit";
constexpr const char* Consumers[] = {"deferred", "surface", "bounce"};
constexpr u32 Magic = 0x574c4132u; // WLA2, mirrored by WorldLightGrid.glsl and p4_audit.py

inline bool Enabled(rhi::RHIDeviceBase* device) {
    const char* value = std::getenv("PRIMAL_P4_LIGHT_AUDIT");
    if (!value || std::strcmp(value, "1") != 0) return false;
    return device->GetPlatform() == rhi::RHIPlatform::D3D12 ||
           device->GetPlatform() == rhi::RHIPlatform::Metal ||
           (device->GetPlatform() == rhi::RHIPlatform::Vulkan && device->SupportsFragmentStorageWrites());
}

inline constexpr std::string_view MetalDefine = "#define PRIMAL_P4_LIGHT_AUDIT 1\n";

inline bool Capturing(rhi::RHIDeviceBase* device) {
    return lumencompare::enabled && Enabled(device) && lumencompare::Selected(Pass);
}

inline u32 RecordCount(const WorldLightBinding& frame) {
    return u32((frame.table_bytes - 16) / sizeof(WorldLightRecord));
}

inline u32 BlockWords(u32 count) {
    // Metadata + exact histogram (0..256, full >256) + visible UIDs +
    // 16 receivers with linear RGB, grid level and ordered (UID, index | accepted bit).
    return 272 + count + 16 * (13 + 2 * count);
}

inline std::string_view Fault(rhi::RHIDeviceBase* device) {
    if (Capturing(device))
        if (const char* value = std::getenv("PRIMAL_P4_WLG2_FAULT")) return value;
    return {};
}

// Instrument the actual slot image after host validation, never a CPU rebuild.
// Vulkan uses the descriptor range. Metal carries effective counts in the slot metadata.
inline bool AppendGrid2(rhi::RHIDeviceBase* device, rhi::ResourceHandle buffer,
                        const std::vector<u32>& grid, std::string_view fault, u64& bytes) {
    using Grid = WorldLightGrid2;
    const u32 count = grid[3];
    if (fault == "truncated") bytes -= sizeof(u32);
    if (!fault.empty()) {
        auto* dst = static_cast<u32*>(device->MapBuffer(buffer));
        if (!dst) return false;
        if (fault == "magic") dst[0] ^= 1;
        if (fault == "layout") dst[1] ^= 1;
        if (fault == "generation") dst[12] ^= 1;
        for (u32 level = 0; level < Grid::levels; ++level) {
            const u32 desc = Grid::descriptor + level * Grid::layerWords;
            if (fault == "offset") dst[desc + 7] = ~u32(0);
            if (fault != "index") continue;
            for (u32 cell = 0; cell < Grid::cells; ++cell) {
                const u32 n = grid[grid[desc + 7] + 2 * cell];
                if (n && n != Grid::overflow) dst[grid[desc + 8] + cell * grid[6] + n - 1] = count;
            }
        }
        device->UnmapBuffer(buffer);
    }
    if (device->GetPlatform() == rhi::RHIPlatform::D3D12) return true;
    std::vector<u32> tail(std::size(Consumers) * BlockWords(count));
    for (u32 pass = 0; pass < std::size(Consumers); ++pass) {
        auto* block = tail.data() + pass * BlockWords(count);
        block[0] = Magic;
        block[1] = count;
    }
    const u64 size = tail.size() * sizeof(u32);
    if (!device->UpdateBufferData(buffer, tail.data(), size, bytes)) return false;
    bytes += size;
    return true;
}

constexpr u32 AuditUAV = 39;

inline bool SeparateUAV(rhi::RHIDeviceBase* device) {
    return device->GetPlatform() == rhi::RHIPlatform::D3D12 && Enabled(device);
}

// A raw D3D12 view starts on a 16-byte boundary. Exclude the inter-block
// padding from GetDimensions and from the WLA2 readback.
inline u32 UAVStride(u32 words) { return (words + 3u) & ~3u; }

// The normal light buffers live on UPLOAD heaps. Only the diagnostic output
// requires a writable DEFAULT buffer. The slot's last submission has completed.
inline bool PrepareUAV(rhi::RHIDeviceBase* device, WorldLightBinding& frame, auto& slot) {
    using namespace rhi;
    const u32 count = RecordCount(frame);
    const bool active = Capturing(device);
    const u32 words = active ? BlockWords(count) : 2u;
    const u32 stride = UAVStride(words);
    const u64 bytes = sizeof(u32) * std::size(Consumers) * stride;
    if (bytes > slot.audit_capacity) {
        BufferDesc desc{};
        desc.name = "WorldLightAudit";
        desc.size = bytes;
        desc.type = BufferType::Structured;
        desc.usage = desc.memoryUsage = GPUMemoryUsage::Static;
        desc.bindFlags = u32(BufferUsageFlags::Storage | BufferUsageFlags::TransferSrc | BufferUsageFlags::TransferDst);
        auto replacement = device->CreateBuffer(desc);
        if (replacement == handles::INVALID_RESOURCE) return false;
        slot.Retire(slot.audit_buffer, slot.audit_capacity);
        slot.audit_buffer = replacement;
        slot.audit_capacity = bytes;
    }
    // The same PSOs execute during warmup. A zero header disables capture.
    std::vector<u32> initial(std::size(Consumers) * stride);
    if (active) {
        for (u32 i = 0; i < std::size(Consumers); ++i) {
            initial[i * stride] = Magic;
            initial[i * stride + 1] = count;
        }
    }
    if (!device->UpdateBufferData(slot.audit_buffer, initial.data(), bytes)) return false;
    frame.audit_uav = slot.audit_buffer;
    frame.audit_block_words = words;
    return true;
}

inline void BindUAV(rhi::RHIDeviceBase* device, rhi::DescriptorSetHandle set,
                    const WorldLightBinding& frame, u32 consumer) {
    using namespace rhi;
    if (frame.audit_uav == handles::INVALID_RESOURCE) return;
    const u64 bytes = frame.audit_block_words * sizeof(u32);
    DescriptorBufferInfo info{frame.audit_uav, consumer * UAVStride(frame.audit_block_words) * sizeof(u32), bytes};
    WriteDescriptorSet write{set, AuditUAV, 0, 1, DescriptorType::StorageBuffer, nullptr, &info};
    device->UpdateDescriptorSets(1, &write);
}

inline void BeginWrites(rhi::RHICommandBuffer* cmd, const WorldLightBinding& frame) {
    using namespace rhi;
    if (frame.audit_uav == handles::INVALID_RESOURCE) return;
    ResourceBarrier barrier{};
    barrier.resource = frame.audit_uav;
    barrier.beforeState = ResourceState::Unknown;
    barrier.afterState = ResourceState::UnorderedAccess;
    cmd->InsertBarrier(&barrier, 1);
}

inline void Prepare(rhi::RHIDeviceBase* device, WorldLightBinding& frame,
                    rhi::ResourceHandle& buffer, u64& capacity, const std::vector<u32>& grid,
                    auto& slot) {
    using namespace rhi;
    if (frame.grid_layout == 2 || !Capturing(device)) return;
    const bool indexed = frame.candidates != frame.table;
    const u32 gridWords = indexed ? u32(grid.size()) : 20;
    const u32 count = RecordCount(frame);
    const u64 bytes = (gridWords + std::size(Consumers) * BlockWords(count)) * sizeof(u32);
    if (bytes > 128ull * 1024 * 1024) {
        PRIMAL_LOG_STREAM(Error, "Render") << "[WorldLightAudit] capture exceeds storage range";
        return;
    }

    // Called only after UploadWorldLights confirmed this slot is reusable.
    if (capacity < bytes) {
        BufferDesc desc{};
        desc.name = "WorldLightAudit";
        desc.size = bytes;
        desc.type = BufferType::Structured;
        desc.usage = desc.memoryUsage = GPUMemoryUsage::Dynamic;
        desc.bindFlags = u32(BufferUsageFlags::Storage | BufferUsageFlags::TransferSrc);
        auto replacement = device->CreateBuffer(desc);
        if (replacement == handles::INVALID_RESOURCE) {
            PRIMAL_LOG_STREAM(Error, "Render") << "[WorldLightAudit] allocation failed";
            return;
        }
        slot.Retire(buffer, capacity);
        buffer = replacement;
        capacity = bytes;
    }
    auto* dst = static_cast<u32*>(device->MapBuffer(buffer));
    if (!dst) {
        PRIMAL_LOG_STREAM(Error, "Render") << "[WorldLightAudit] mapping failed";
        return;
    }
    std::memset(dst, 0, bytes);
    if (indexed) {
        std::copy(grid.begin(), grid.end(), dst);
        if (lumencompare::Selected("SurfaceCache.LightCandidates"))
            dst[14] = std::getenv("PRIMAL_VK_SUN_VERIFY") ? 2u : 1u;
    }
    for (u32 pass = 0; pass < std::size(Consumers); ++pass) {
        u32* block = dst + gridWords + pass * BlockWords(count);
        block[0] = Magic;
        block[1] = count;
    }
    device->UnmapBuffer(buffer);
    frame.candidates = buffer;
    frame.candidate_bytes = bytes;
    frame.audit_block_words = BlockWords(count);
}

inline void Capture(rhi::RHIDeviceBase* device, rhi::RHICommandBuffer* cmd,
                    const WorldLightBinding& frame, u32 pass) {
    if (!Capturing(device) || frame.table == rhi::handles::INVALID_RESOURCE) return;
    if (!frame.audit_block_words) return;
    const u64 bytes = frame.audit_block_words * sizeof(u32);
    if (frame.audit_uav != rhi::handles::INVALID_RESOURCE) {
        const u64 offset = pass * UAVStride(frame.audit_block_words) * sizeof(u32);
        lumencompare::BufferSlice(device, cmd, Pass, Consumers[pass], frame.audit_uav, offset, bytes);
        return;
    }
    if (frame.candidate_bytes < std::size(Consumers) * bytes) return;
    const u64 offset = frame.candidate_bytes - (std::size(Consumers) - pass) * bytes;
    // BufferSlice includes shader-write -> transfer-read and transfer-write ->
    // host-read barriers. LumenCompare drains after actual queue completion.
    lumencompare::BufferSlice(device, cmd, Pass, Consumers[pass], frame.candidates, offset, bytes);
}

} // namespace primal::graphics::WorldLightAudit
