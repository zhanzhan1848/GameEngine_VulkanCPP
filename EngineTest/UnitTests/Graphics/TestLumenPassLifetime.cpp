#include "MockStreamingDevice.h"
#include "Graphics/Lumen/DDGI/LumenDDGIPass.h"
#include "Graphics/Lumen/WRC/LumenWRCPass.h"

#include "Graphics/Lumen/SurfaceCache/SurfaceCacheTypes.h"
#include "EngineTest/Utils/TestEnv.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <type_traits>
#include <unordered_map>

using namespace primal::graphics;
using namespace primal::graphics::lumen;
using namespace primal::graphics::rhi;

namespace {
#define CHECK(expr) do { if (!(expr)) { \
    std::fprintf(stderr, "Lumen lifecycle check failed at %d: %s\n", __LINE__, #expr); \
    std::abort(); } } while (false)

// Exercise the real pass owners and shader loaders on the CPU. No driver is
// created and no work is submitted. Each failure point is a single Create* call.
class LifetimeDevice final : public MockRHIDeviceForStreaming {
    enum class Kind { Buffer, Texture, Shader, Pipeline, Set, SetLayout, Layout, Sync };
    std::unordered_map<u64, Kind> live_;

    u64 Create(Kind kind) {
        if (++createCalls == failAt) return handles::INVALID_RESOURCE;
        const auto handle = ++nextBufferHandle_;
        CHECK(live_.emplace(handle, kind).second);
        return handle;
    }

    void Require(u64 handle, Kind kind) const {
        const auto it = live_.find(handle);
        CHECK(it != live_.end() && it->second == kind);
    }

    void Destroy(u64 handle, Kind kind) {
        Require(handle, kind);
        live_.erase(handle);
    }

public:
    bool rejectWrites{};

    LifetimeDevice() { nextBufferHandle_ = ~u64(0); } // handle zero is valid

    RHIPlatform GetPlatform() const override { return RHIPlatform::Vulkan; }
    bool Submit(const QueueSubmitInfo&) override { std::abort(); }

    ResourceHandle CreateBuffer(const BufferDesc& desc) override {
        // The eight-probe WRC grid still needs room for its 64-byte debug copy.
        if (desc.memoryUsage == GPUMemoryUsage::Readback) CHECK(desc.size >= 64);
        auto h = MockRHIDeviceForStreaming::CreateBuffer(desc);
        if (h != handles::INVALID_RESOURCE) CHECK(live_.emplace(h, Kind::Buffer).second);
        return h;
    }
    void DestroyBuffer(ResourceHandle h) override {
        Destroy(h, Kind::Buffer);
        MockRHIDeviceForStreaming::DestroyBuffer(h);
    }
    void* MapBuffer(ResourceHandle h, u64 offset, u64 size) override {
        Require(h, Kind::Buffer);
        return rejectWrites ? nullptr : MockRHIDeviceForStreaming::MapBuffer(h, offset, size);
    }
    ResourceHandle CreateTexture(const TextureDesc&) override { return Create(Kind::Texture); }
    void DestroyTexture(ResourceHandle h) override { Destroy(h, Kind::Texture); }
    ShaderHandle CreateShader(const void* data, size_t bytes, ShaderStage stage, const char*) override {
        // Fixtures use the production .comp.spv paths, including case on Linux.
        u32 magic = 0;
        CHECK(stage == ShaderStage::Compute && data && bytes >= 5 * sizeof(u32));
        std::memcpy(&magic, data, sizeof(magic));
        CHECK(magic == 0x07230203u);
        return Create(Kind::Shader);
    }
    void DestroyShader(ShaderHandle h) override { Destroy(h, Kind::Shader); }
    DescriptorSetLayoutHandle CreateDescriptorSetLayout(const DescriptorSetLayoutDesc&) override {
        return Create(Kind::SetLayout);
    }
    void DestroyDescriptorSetLayout(DescriptorSetLayoutHandle h) override { Destroy(h, Kind::SetLayout); }
    PipelineLayoutHandle CreatePipelineLayout(const PipelineLayoutDesc& desc) override {
        for (u32 i = 0; i < desc.setLayoutCount; ++i) Require(desc.setLayouts[i], Kind::SetLayout);
        return Create(Kind::Layout);
    }
    void DestroyPipelineLayout(PipelineLayoutHandle h) override { Destroy(h, Kind::Layout); }
    PipelineHandle CreateComputePipeline(const ComputePipelineDesc& desc) override {
        Require(desc.computeShader, Kind::Shader);
        Require(desc.layout, Kind::Layout);
        return Create(Kind::Pipeline);
    }
    void DestroyPipeline(PipelineHandle h) override { Destroy(h, Kind::Pipeline); }
    DescriptorSetHandle CreateDescriptorSet(const DescriptorSetDesc& desc) override {
        Require(desc.layout, Kind::SetLayout);
        return Create(Kind::Set);
    }
    void DestroyDescriptorSet(DescriptorSetHandle h) override { Destroy(h, Kind::Set); }
    SyncHandle CreateSync() override { return Create(Kind::Sync); }
    void DestroySync(SyncHandle h) override { Destroy(h, Kind::Sync); }

    void CheckDrained() const {
        CHECK(live_.empty() && bufferStorage_.empty() && !doubleDestroy);
    }
};

// CPU readback in the exact std430 layout consumed by WRCCardInject.comp.
// Each of eight probes has one uint2 header and sixteen uint2 entries.
void CheckWRCCardList() {
    CHECK(!primaltest::SetEnv("PRIMAL_WRC_CARD_INJECT", "1"));
    CHECK(!primaltest::SetEnv("PRIMAL_WRC_INJECT_CAP", "0.6"));
    LifetimeDevice device;
    LumenWRCPass pass;
    WRCRuntimeParams params{};
    params.probe_count_x = params.probe_count_y = params.probe_count_z = 2;
    params.probe_spacing = 8.0f;
    CHECK(pass.Initialize(&device, params));
    pass.SetVolumeOrigin({0, 0, 0});
    const auto initialBuffers = device.bufferStorage_.size();
    const auto lastInitialHandle = device.nextBufferHandle_;
    auto table = [&]() {
        CHECK(device.bufferStorage_.size() == initialBuffers + 1);
        for (const auto& [handle, data] : device.bufferStorage_) {
            if (handle <= lastInitialHandle) continue;
            CHECK(data.size() == 8u * 136u);
            return handle;
        }
        CHECK(false);
        return u64{};
    };

    std::array<SurfaceCacheCard, 17> cards{};
    auto place = [&](u32 probe) {
        // At the chosen probe d² is clamped to 1 and area is (i+1)/16.
        // At every other probe d² >= 64, so even the largest weight is < 0.01.
        for (u32 i = 0; i < cards.size(); ++i) {
            auto& card = cards[i];
            card.resolution = 32;
            card.axis_direction = 2;
            card.center = {float(probe & 1) * 8, float((probe >> 1) & 1) * 8,
                           float(probe >> 2) * 8, 0};
            card.extent = {float(i + 1) / 32, 0.5f, 0.125f, 0};
        }
    };
    auto verify = [&](u32 probe, u32 count) {
        // The expected byte stream is independent of the producer's stride.
        // Include every unused pair and the very last word of the buffer.
        std::array<u32, 8 * 34> expected{};
        const u32 base = probe * 34;
        expected[base] = (std::min)(count, 16u);
        for (u32 i = 0; i < expected[base]; ++i) {
            const u32 card = count - 1 - i;
            expected[base + 2 + 2 * i] = card;
            expected[base + 3 + 2 * i] = std::bit_cast<u32>(0.3f * float(card + 1) / 16);
        }
        const auto h = table();
        CHECK(!std::memcmp(device.bufferStorage_.at(h).data(), expected.data(), sizeof(expected)));
        return h;
    };

    u32 epoch = 1;
    CHECK(pass.UpdateProbeCardList(nullptr, 0, epoch));
    CHECK(device.bufferStorage_.size() == initialBuffers);
    place(7);
    for (u32 count : {1u, 8u, 9u, 16u, 17u}) {
        CHECK(pass.UpdateProbeCardList(cards.data(), count, ++epoch));
        const auto h = verify(7, count);
        const u32 creates = device.createCalls;
        device.rejectWrites = true;
        CHECK(pass.UpdateProbeCardList(cards.data(), count, epoch));
        device.rejectWrites = false;
        CHECK(device.createCalls == creates && verify(7, count) == h);
    }

    // Same cardinality, new generation. A failed candidate must never
    // overwrite the old bytes, leak a new buffer or suppress the retry.
    u32 previous = 7;
    for (bool failCreate : {true, false}) {
        const auto old = table();
        const u32 next = failCreate ? 0 : 3;
        place(next);
        const u32 creates = device.createCalls;
        device.failAt = failCreate ? creates + 1 : 0;
        device.rejectWrites = !failCreate;
        CHECK(!pass.UpdateProbeCardList(cards.data(), 17, ++epoch));
        CHECK(device.createCalls == creates + 1 && verify(previous, 17) == old);
        device.failAt = 0;
        device.rejectWrites = false;
        CHECK(pass.UpdateProbeCardList(cards.data(), 17, epoch));
        CHECK(verify(next, 17) != old && !device.bufferStorage_.count(old));
        previous = next;
    }

    const auto old = table();
    CHECK(pass.UpdateProbeCardList(nullptr, 0, ++epoch));
    CHECK(device.bufferStorage_.size() == initialBuffers && !device.bufferStorage_.count(old));
    CHECK(pass.UpdateProbeCardList(cards.data(), 17, ++epoch));
    verify(previous, 17);
    device.rejectWrites = true;
    CHECK(!pass.UpdateProbeCardList(cards.data(), 17, ++epoch));
    pass.Shutdown();
    device.CheckDrained();
}

template<class Pass, class Params>
void CheckLifetime(const char* name, Params params) {
    LifetimeDevice device;
    Pass pass;
    params.probe_count_x = params.probe_count_y = params.probe_count_z = 2;
    CHECK(!pass.Initialize(nullptr, params));
    CHECK(pass.Initialize(&device, params));
    const u32 count = device.createCalls;
    CHECK(count && pass.Initialize(&device, params) && device.createCalls == count);
    device.rejectWrites = true;
    CHECK(!pass.TryClearProbeField());
    device.rejectWrites = false;
    CHECK(pass.TryClearProbeField());

    // Borrowed SC handles are intentionally absent from the device's live map.
    SurfaceCacheView view;
    view.card_data = 0xF001;
    view.card_lookup = 0xF002;
    view.grid_offsets = 0xF003;
    view.grid_cards = 0xF004;
    view.depth_atlas = 0xF005;
    view.lighting_atlas = 0xF006;
    view.lookup_count = 1;
    view.atlas_size = 64;
    if constexpr (std::is_same_v<Pass, LumenDDGIPass>) {
        const auto data = pass.GetSCCardDataBuffer();
        const auto offsets = pass.GetSCGridOffsetsBuffer();
        CHECK(device.bufferStorage_.count(data) && device.bufferStorage_.count(offsets));
        pass.SetSurfaceCacheResources(view);
        CHECK(pass.GetSCCardDataBuffer() == view.card_data && pass.GetSCGridOffsetsBuffer() == view.grid_offsets);
        pass.SetSurfaceCacheResources({});
        CHECK(pass.GetSCCardDataBuffer() == data && pass.GetSCGridOffsetsBuffer() == offsets);
        pass.SetSurfaceCacheResources(view);
        pass.ClearSurfaceCacheResources();
        CHECK(pass.GetSCCardDataBuffer() == data && pass.GetSCGridOffsetsBuffer() == offsets);
    }
    pass.SetSurfaceCacheResources(view);
    pass.Shutdown();
    pass.Shutdown();
    device.CheckDrained();

    device.rejectWrites = true;
    CHECK(!pass.Initialize(&device, params));
    device.CheckDrained();
    device.rejectWrites = false;

    // Optional readbacks or alternate trace pipelines may fall back. Hard
    // failures must release everything before Initialize returns to the caller.
    u32 failed = 0;
    for (u32 fail = 1; fail <= count; ++fail) {
        device.createCalls = 0;
        device.failAt = fail;
        if (pass.Initialize(&device, params)) {
            pass.Shutdown();
        } else {
            ++failed;
            CHECK(!pass.IsInitialized());
        }
        CHECK(device.createCalls >= fail);
        device.CheckDrained();
        device.createCalls = device.failAt = 0;
        CHECK(pass.Initialize(&device, params) && device.createCalls == count);
        pass.SetSurfaceCacheResources(view);
        pass.Shutdown();
        device.CheckDrained();
    }
    CHECK(failed > 0);
    {
        Pass other;
        CHECK(other.Initialize(&device, params));
        other.SetSurfaceCacheResources(view);
    }
    device.CheckDrained();
    std::fprintf(stderr, "%s CPU lifetime: %u injected failures, %u rollbacks, %u fallbacks\n",
                 name, count, failed, count - failed);
}
} // namespace

int main() {
    CheckWRCCardList();
    CheckLifetime<LumenDDGIPass>("DDGI", DDGIRuntimeParams{});
    CheckLifetime<LumenWRCPass>("WRC", WRCRuntimeParams{});
    return 0;
}
