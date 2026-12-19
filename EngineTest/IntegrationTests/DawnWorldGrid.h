#pragma once
#include "Engine/Graphics/Scene/WorldLightGrid2.h"
#include "Engine/Graphics/RHI/Platforms/Dawn/DawnDevice.h"
#include "DawnSponzaLightFile.h"
#include <cstdlib>
#include <cstring>
#include <sstream>
#include <string_view>

namespace primal::tests::dawn_sponza {

// Keep group 1 at five storage buffers. A variable-length trailer on binding 0
// leaves all three group 0 bindings available to the bounce kernel.
class DawnWorldGrid {
    using Grid = graphics::WorldLightGrid2;
    using Record = graphics::WorldLightRecord;
    static constexpr u32 capacity = 32;
    static constexpr u32 auditWords = 1 + 2 * 8;
    static constexpr u32 metaWords = 10;
    static bool Enabled(const char* name) {
        const char* s = std::getenv(name);
        return s && !std::strcmp(s, "1");
    }
    Grid grid_;
    bool enabled_ = Enabled("PRIMAL_P4_WLG2");
    bool audit_ = enabled_ && Enabled("PRIMAL_P4_LIGHT_AUDIT");
    bool observe_ = false;
    std::vector<u32> image_;
    graphics::rhi::ResourceHandle last_ = graphics::rhi::handles::INVALID_RESOURCE;
public:
    enum class Path { Full, Indexed, Truncated, Overflow };
    Path path = Path::Indexed;
    bool Auditing() const { return audit_; }
    void ObserveNext() { observe_ = true; }

    u64 AllocationBytes() const {
        constexpr u32 gridWords = Grid::header + Grid::levels * Grid::cells * (2 + capacity) + kWorldLightCapacity;
        return 16 + kWorldLightCapacity * sizeof(Record) +
               sizeof(u32) * ((audit_ ? auditWords : 0) + (enabled_ ? metaWords + gridWords : 0));
    }

    // Only the opt-in diagnostic shader can write counters. Keep the normal
    // version read-only and the original header and record layout unchanged.
    bool Instrument(std::string& src, bool bounce) const {
        if (!audit_) return true;
        auto replace = [&](std::string_view key, const std::string& value) {
            const auto pos = src.find(key);
            if (pos == std::string::npos) return false;
            src.replace(pos, key.size(), value);
            return true;
        };
        return replace("// P4_AUDIT_FIELDS", "observe: u32, stats: array<atomic<u32>, 16>,") &&
               replace("var<storage, read> worldLights:", "var<storage, read_write> worldLights:") &&
               replace(bounce ? "// P4_AUDIT_BOUNCE" : "// P4_AUDIT_DEFERRED",
                       std::string("if (worldLights.observe != 0u) { let base = ") + (bounce ? "8u;" : "0u;") + R"(
                         atomicAdd(&worldLights.stats[base + candidates.route], 1u);
                         atomicAdd(&worldLights.stats[base + 5u], candidates.count);
                         atomicMax(&worldLights.stats[base + 6u], arrayLength(&worldLights.words));
                         atomicMax(&worldLights.stats[base + 7u], wlAnalyticCount());
                       })");
    }

    u64 Upload(graphics::rhi::DawnDevice& device, graphics::rhi::ResourceHandle buffer,
               std::span<const Record> lights, u32 pages, u32 rectSide, graphics::rhi::math::v3 camera,
               u64 scene, u64 snapshot, bool warmup = false) {
        const u32 count = u32(lights.size());
        const u32 start = 4 + (audit_ ? auditWords : 0);
        const u32 end = start + count * (sizeof(Record) / 4);
        image_.resize(end);
        image_[0] = graphics::kWorldLightRecordVersion;
        image_[1] = count;
        image_[2] = 1; // Both callers require ready geometry.
        image_[3] = pages | (rectSide << 16);
        if (audit_) {
            image_[4] = observe_ && !warmup;
            std::fill(image_.begin() + 5, image_.begin() + start, 0u);
        }
        if (count) std::memcpy(image_.data() + start, lights.data(), lights.size_bytes());
        else image_.resize((start + 4u) & ~3u, 0); // One runtime element, rounded to the header's 16-byte alignment.

        const u32 cap = path == Path::Overflow ? 1u : capacity;
        if (enabled_ && !warmup && count && path != Path::Full &&
            grid_.Update(lights, {camera.x, camera.y, camera.z}, scene, snapshot, {1.f, cap}, true)) {
            const auto& words = grid_.Words();
            image_.insert(image_.end(), {0x574c4d32u, Grid::layout, u32(words.size()), count,
                u32(grid_.version), u32(grid_.version >> 32), u32(snapshot), u32(snapshot >> 32),
                u32(scene), u32(scene >> 32)});
            image_.insert(image_.end(), words.begin(), words.end());
            if (path == Path::Truncated) image_.pop_back();
        }
        const u64 bytes = image_.size() * sizeof(u32);
        if (!device.UpdateBufferData(buffer, image_.data(), bytes)) return 0;
        if (!warmup) {
            last_ = buffer;
            observe_ = false;
        }
        return bytes;
    }

    // Read the lights and both routing counters once, after the measured
    // submission. The multi-megabyte grid itself stays on the device.
    bool Read(graphics::rhi::DawnDevice& device, std::ostringstream& json) const {
        using namespace graphics::rhi;
        const u32 count = image_[1], start = 4 + auditWords;
        const u64 bytes = start * 4 + count * sizeof(Record);
        BufferDesc desc{};
        desc.size = bytes;
        desc.memoryUsage = GPUMemoryUsage::Readback;
        const auto staging = device.CreateBuffer(desc);
        const auto handle = device.CreateCommandBuffer(CommandQueueType::Graphics);
        auto* cmd = device.GetCommandBuffer(handle);
        cmd->Begin();
        cmd->CopyBuffer(last_, staging, 0, 0, bytes);
        cmd->End();
        QueueSubmitInfo submission{};
        submission.cmdBuffer = handle;
        device.Submit(submission);
        const bool done = cmd->WaitForCompletion();
        device.DestroyCommandBuffer(handle);
        const auto* data = done ? static_cast<const u32*>(device.MapBuffer(staging, 0, bytes)) : nullptr;
        bool valid = data && !device.IsDeviceLost() && !device.GetValidationErrorCount();
        json << "{\"uids\":[";
        if (data) {
            valid &= data[1] == count && !std::memcmp(data + start, image_.data() + start, count * sizeof(Record));
            for (u32 i = 0; i < count; ++i)
                json << (i ? "," : "") << data[start + i * 28 + 16];
            json << "]";
            for (u32 pass = 0; pass < 2; ++pass) {
                const auto* q = data + 5 + pass * 8;
                const u32 route = path == Path::Full ? 0 : path == Path::Indexed ? 1 : path == Path::Overflow ? 2 : 3;
                valid &= q[route] && q[6] == image_.size() - start && q[7] == count;
                if (path != Path::Truncated) valid &= !q[3];
                json << (pass ? ",\"bounce\":{" : ",\"deferred\":{")
                     << "\"full\":" << q[0] << ",\"grid\":" << q[1] << ",\"overflow\":" << q[2]
                     << ",\"invalid\":" << q[3] << ",\"outside\":" << q[4] << ",\"visits\":" << q[5]
                     << ",\"words\":" << q[6] << ",\"count\":" << q[7] << "}";
            }
            device.UnmapBuffer(staging);
        } else json << "]";
        device.DestroyBuffer(staging);
        json << ",\"validationErrors\":" << device.GetValidationErrorCount()
             << ",\"passed\":" << (valid ? "true" : "false") << "}";
        return valid;
    }
};
} // namespace primal::tests::dawn_sponza
