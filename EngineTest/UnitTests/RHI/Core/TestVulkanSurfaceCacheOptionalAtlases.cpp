// P1 rollback on a real Vulkan device. The only injected result is one
// CreateTexture failure. The two compute programs are the production kernels.
#include "Common/CoreLogStream.h"
#include "Graphics/Lumen/SurfaceCache/SurfaceCacheOptionalAtlases.h"
#include "Graphics/Lumen/SurfaceCache/SurfaceCacheTypes.h"
#include "Graphics/RHI/Core/RHICommand.h"
#include "Graphics/RHI/Core/RHIDeviceFactory.h"
#include "Graphics/Utils/ShaderRegistry.h"

#include <array>
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <memory>

namespace {
using namespace primal::graphics;
using namespace primal::graphics::lumen;
using namespace primal::graphics::rhi;

// A failed submit or wait gives no right to release potentially in-use objects.
// This process owns a single test device. Fail without running its destructors.
#define SC_REQUIRE(expr) do { if (!(expr)) { \
    PRIMAL_LOG_STREAM(Error, "Test") << "[SC recovery] line=" << __LINE__ << " failed " << #expr; \
    std::fflush(stderr); std::_Exit(1); } } while (false)

constexpr u32 size = 16, tile = 8, grid = size / tile;
using Pixel = std::array<u16, 4>;
using Image = std::array<Pixel, size * size>;
static_assert(sizeof(Image) == size * size * 8);
constexpr u16 one = 0x3c00, half = 0x3800, quarter = 0x3400;
constexpr Pixel poison{0x4000, 0x4000, 0x4000, one};

bool IsAtlas(RHIDeviceBase& device, ResourceHandle texture) {
    u32 w{}, h{};
    if (!device.GetTextureSize(texture, w, h)) return false;
    SC_REQUIRE(w == size && h == size && device.GetTextureFormat(texture) == DataFormat::RGBA16_Float);
    return true;
}

struct Allocator {
    RHIDeviceBase& device;
    u32 failAt, attempts{}, destroyed{};
    std::array<ResourceHandle, 2> rolledBack{};

    ResourceHandle CreateTexture(const TextureDesc& desc) {
        if (++attempts == failAt) return handles::INVALID_RESOURCE;
        const auto texture = device.CreateTexture(desc);
        SC_REQUIRE(IsAtlas(device, texture));
        if (attempts < failAt) rolledBack[attempts - 1] = texture;
        return texture;
    }
    void DestroyTexture(ResourceHandle texture) {
        SC_REQUIRE(IsAtlas(device, texture));
        device.DestroyTexture(texture);
        SC_REQUIRE(!IsAtlas(device, texture));
        ++destroyed;
    }
    ResourceHandle CreateBuffer(const BufferDesc& desc) { return device.CreateBuffer(desc); }
    void* MapBuffer(ResourceHandle h) { return device.MapBuffer(h); }
    void UnmapBuffer(ResourceHandle h) { device.UnmapBuffer(h); }
    void DestroyBuffer(ResourceHandle h) { device.DestroyBuffer(h); }
    DescriptorSetHandle CreateDescriptorSet(const DescriptorSetDesc& desc) { return device.CreateDescriptorSet(desc); }
    void DestroyDescriptorSet(DescriptorSetHandle h) { device.DestroyDescriptorSet(h); }
};

using Types = std::array<DescriptorType, 7>;
using Resources = std::array<ResourceHandle, 7>;

struct Kernel {
    Types types;
    DescriptorSetLayoutHandle setLayout;
    PipelineLayoutHandle layout;
    PipelineHandle pipeline;
    ShaderHandle shader;

    Kernel(RHIDeviceBase& device, const char* name, const char* entry, Types bindings,
           u32 groupX, u32 groupY) : types(bindings) {
        const auto path = utils::ShaderRegistry::GetLumenShaderPath(RHIPlatform::Vulkan, name);
        std::ifstream file(path, std::ios::binary | std::ios::ate);
        const std::streamsize bytes = file.tellg();
        SC_REQUIRE(bytes > 0 && bytes % 4 == 0);
        primal::utl::vector<u32> words(static_cast<size_t>(bytes) / 4);
        SC_REQUIRE(file.seekg(0).read(reinterpret_cast<char*>(words.data()), bytes));
        shader = device.CreateShader(words.data(), static_cast<size_t>(bytes), ShaderStage::Compute, entry);
        SC_REQUIRE(shader != handles::INVALID_SHADER);
        DescriptorSetLayoutBinding desc[7]{};
        for (u32 i = 0; i < 7; ++i) desc[i] = {i, types[i], 1, ShaderStage::Compute, nullptr};
        setLayout = device.CreateDescriptorSetLayout({7, desc});
        SC_REQUIRE(setLayout != handles::INVALID_DESCRIPTOR_SET_LAYOUT);
        PipelineLayoutDesc pl{};
        pl.setLayoutCount = 1;
        pl.setLayouts = &setLayout;
        layout = device.CreatePipelineLayout(pl);
        SC_REQUIRE(layout != handles::INVALID_PIPELINE_LAYOUT);
        ComputePipelineDesc cp{};
        cp.layout = layout;
        cp.computeShader = shader;
        cp.threadGroupSize = {groupX, groupY, 1};
        pipeline = device.CreateComputePipeline(cp);
        SC_REQUIRE(pipeline != handles::INVALID_PIPELINE);
    }

    void Bind(RHIDeviceBase& device, RHICommandBuffer& cmd, DescriptorSetHandle set,
              const Resources& resources) const {
        DescriptorImageInfo image[7]{};
        DescriptorBufferInfo buffer[7]{};
        WriteDescriptorSet writes[7]{};
        for (u32 i = 0; i < 7; ++i) {
            auto& w = writes[i];
            w.dstSet = set;
            w.dstBinding = i;
            w.descriptorCount = 1;
            w.descriptorType = types[i];
            if (types[i] == DescriptorType::UniformBuffer || types[i] == DescriptorType::StorageBuffer) {
                buffer[i] = {resources[i], 0, ~u64{0}};
                w.bufferInfo = &buffer[i];
            } else {
                image[i].imageView = resources[i];
                image[i].imageLayout = types[i] == DescriptorType::StorageImage
                    ? ResourceState::UnorderedAccess : ResourceState::ShaderResource;
                w.imageInfo = &image[i];
            }
        }
        device.UpdateDescriptorSets(7, writes);
        cmd.BindComputePipeline(pipeline);
        cmd.BindDescriptorSets(PipelineBindPoint::Compute, layout, 0, 1, &set, 0, nullptr);
    }

    void Destroy(RHIDeviceBase& device) const {
        device.DestroyPipeline(pipeline);
        device.DestroyPipelineLayout(layout);
        device.DestroyDescriptorSetLayout(setLayout);
        device.DestroyShader(shader);
    }
};

struct Upload {
    Image sentinel;
    std::array<std::array<u8, 4>, size * size> albedo;
    std::array<float, size * size> depth;
    std::array<std::array<u16, 2>, size * size> normal;
    std::array<Pixel, grid * grid> incident;
    std::array<Pixel, grid * grid> aux;
};

ResourceHandle MakeBuffer(RHIDeviceBase& device, BufferType type, GPUMemoryUsage usage,
                          const void* data, u64 bytes) {
    BufferDesc desc{};
    desc.type = type;
    desc.memoryUsage = desc.usage = usage;
    desc.size = bytes;
    const auto h = device.CreateBuffer(desc);
    SC_REQUIRE(h != handles::INVALID_RESOURCE && device.UpdateBufferData(h, data, bytes));
    return h;
}

void Transition(RHICommandBuffer& cmd, ResourceHandle texture, ResourceState before, ResourceState after) {
    ResourceBarrier barrier{};
    barrier.resource = texture;
    barrier.beforeState = before;
    barrier.afterState = after;
    cmd.InsertBarrier(&barrier, 1);
}

// Exact binary16 comparisons. The first six images prove every atlas contained
// the sentinel, the next six prove the clear, and the final pair checks explicit
// writes to valid AND rejected receivers, including alpha.
using Readback = std::array<Image, 14>;
void Verify(const Readback& images, Pixel lit, u32 failAt) {
    for (u32 i = 0; i < images.size(); ++i) {
        for (u32 p = 0; p < size * size; ++p) {
            Pixel expected{};
            if (i < 6 || i == 12) expected = poison;
            if (i == 13 && p % size < tile) {
                expected = lit;
                if (p / size >= tile) expected[1] = 0; // lower half absorbs green
            }
            for (u32 c = 0; c < 4; ++c) {
                if (images[i][p][c] != expected[c]) {
                    PRIMAL_LOG_STREAM(Error, "Test") << "[SC recovery] failAt=" << failAt
                        << " image=" << i << " x=" << p % size << " y=" << p / size
                        << " channel=" << c << " half_bits=" << images[i][p][c] << " expected=" << expected[c];
                    SC_REQUIRE(images[i][p][c] == expected[c]);
                }
            }
        }
    }
}

void Run(RHIDeviceBase& device, const Kernel& clear, const Kernel& reconstruct, u32 failAt) {
    RHIResourceLedger ledger;
    SurfaceCacheOptionalAtlases owner;
    owner.SetLedger(&ledger);
    Allocator allocator{device, failAt};
    const auto& stats = ledger.GetOwnerStats(ResourceOwner::SurfaceCache);
    SC_REQUIRE(!owner.Sync(allocator, size, true, 1, clear.setLayout));
    SC_REQUIRE(allocator.attempts == failAt && allocator.destroyed == failAt - 1);
    SC_REQUIRE(owner.Drained() && !owner.NeedsClear() && !owner.LiveCount());
    SC_REQUIRE(owner.ClearSet() == handles::INVALID_DESCRIPTOR_SET && owner.ClearRects() == handles::INVALID_RESOURCE);
    for (u32 i = 0; i < 3; ++i)
        SC_REQUIRE(owner.NoDirect(i) == handles::INVALID_RESOURCE && owner.Indirect(i) == handles::INVALID_RESOURCE);
    SC_REQUIRE(stats.createFailureCount == 1 && !stats.liveHandles && !stats.retiringHandles);
    SC_REQUIRE(!stats.liveBytes && !stats.retiringBytes);
    for (const auto& event : ledger.GetEvents())
        SC_REQUIRE(event.kind != ResourceLedgerEventKind::Bind && event.kind != ResourceLedgerEventKind::LastUseSubmit);

    constexpr u64 frame = 2;
    SC_REQUIRE(owner.Sync(allocator, size, true, frame, clear.setLayout));
    SC_REQUIRE(owner.NeedsClear() && owner.LiveCount() == 6 && allocator.attempts == failAt + 6);
    SC_REQUIRE(stats.liveHandles == 6 && stats.liveBytes == 6 * sizeof(Image));
    SC_REQUIRE(owner.ClearSet() != handles::INVALID_DESCRIPTOR_SET && owner.ClearRects() != handles::INVALID_RESOURCE);
    for (u32 i = 0; i < failAt - 1; ++i) SC_REQUIRE(!IsAtlas(device, allocator.rolledBack[i]));
    const std::array<ResourceHandle, 6> atlas{owner.NoDirect(0), owner.NoDirect(1), owner.NoDirect(2),
        owner.Indirect(0), owner.Indirect(1), owner.Indirect(2)};
    for (u32 i = 0; i < atlas.size(); ++i) {
        SC_REQUIRE(IsAtlas(device, atlas[i]));
        for (u32 j = 0; j < i; ++j) SC_REQUIRE(atlas[i] != atlas[j]);
    }

    // The right card has only invalid taps. Its boundary must reject the
    // adjacent bright card. Switch channels on retry #3 to detect stale data.
    const Pixel lit = failAt == 2 ? Pixel{one, half, quarter, one} : Pixel{quarter, half, one, one};
    Upload data{};
    data.sentinel.fill(poison);
    data.depth.fill(0.5f);
    data.normal.fill({half, half});
    for (u32 p = 0; p < size * size; ++p)
        data.albedo[p] = {255, static_cast<u8>(p / size >= tile ? 0 : 255), 255, 255};
    for (u32 i = 0; i < grid * grid; ++i) {
        data.incident[i] = lit;
        data.aux[i] = {half, half, half, one};
        if (i % grid) {
            data.incident[i][3] = 0;
            data.aux[i][3] = 0x4000;
        }
    }
    IndirectResolveParamsGPU params{};
    params.sc_params.atlas_size = size;
    params.tile_size = tile;
    params.recon_enabled = 1;
    params.hit_band = 0.30f;
    Readback images;
    std::memset(images.data(), 0xaa, sizeof(images)); // an omitted copy must fail
    const auto readback = MakeBuffer(device, BufferType::Raw, GPUMemoryUsage::Readback, &images, sizeof(images));
    const auto staging = MakeBuffer(device, BufferType::Raw, GPUMemoryUsage::Staging, &data, sizeof(data));
    const auto ubo = MakeBuffer(device, BufferType::Constant, GPUMemoryUsage::Dynamic, &params, sizeof(params));
    const auto set = device.CreateDescriptorSet({reconstruct.setLayout});
    SC_REQUIRE(set != handles::INVALID_DESCRIPTOR_SET);
    const auto fence = device.CreateSync();
    SC_REQUIRE(fence != handles::INVALID_SYNC);
    const auto command = device.CreateCommandBuffer(CommandQueueType::Graphics);
    auto* cmd = GetCommandBuffer(command);
    SC_REQUIRE(cmd && cmd->Reset() && cmd->Begin());
    cmd->MemoryBarrier(PipelineStage::Host, PipelineStage::Transfer,
                       AccessFlag::HostWrite, AccessFlag::TransferRead | AccessFlag::TransferWrite);
    cmd->MemoryBarrier(PipelineStage::Host, PipelineStage::ComputeShader,
                       AccessFlag::HostWrite, AccessFlag::UniformRead | AccessFlag::ShaderRead);
    auto input = [&](DataFormat format, u32 width, u64 offset, ResourceState state) {
        TextureDesc desc{};
        desc.size = {width, width, 1};
        desc.type = TextureType::Texture2D;
        desc.format = format;
        desc.usage = TextureUsage::CopyDest | TextureUsage::ShaderResource;
        if (state == ResourceState::UnorderedAccess) desc.usage = desc.usage | TextureUsage::UnorderedAccess;
        const auto texture = device.CreateTexture(desc);
        SC_REQUIRE(texture != handles::INVALID_RESOURCE);
        BufferTextureCopyRegion copy{};
        copy.bufferOffset = offset;
        copy.imageExtent = {width, width, 1};
        cmd->CopyBufferToTexture(staging, texture, &copy, 1);
        Transition(*cmd, texture, ResourceState::CopyDest, state);
        return texture;
    };
    const auto srv = ResourceState::ShaderResource, uav = ResourceState::UnorderedAccess;
    const auto albedo = input(DataFormat::RGBA8_UNorm, size, offsetof(Upload, albedo), uav);
    const auto depth = input(DataFormat::R32_Float, size, offsetof(Upload, depth), srv);
    const auto normal = input(DataFormat::RG16_Float, size, offsetof(Upload, normal), srv);
    const auto incident = input(DataFormat::RGBA16_Float, grid, offsetof(Upload, incident), srv);
    const auto aux = input(DataFormat::RGBA16_Float, grid, offsetof(Upload, aux), srv);
    auto snapshot = [&](ResourceHandle texture, u32 index) {
        BufferTextureCopyRegion copy{};
        copy.imageExtent = {size, size, 1};
        copy.bufferOffset = index * sizeof(Image);
        cmd->CopyTextureToBuffer(texture, readback, &copy, 1);
    };
    auto seed = [&](ResourceHandle texture, u32 index) {
        BufferTextureCopyRegion copy{};
        copy.imageExtent = {size, size, 1};
        copy.bufferOffset = offsetof(Upload, sentinel);
        cmd->CopyBufferToTexture(staging, texture, &copy, 1);
        snapshot(texture, index); // Vulkan copy restores the SRV resting layout
        Transition(*cmd, texture, srv, uav);
    };
    for (u32 i = 0; i < 6; ++i) seed(atlas[i], i);
    cmd->MemoryBarrier(PipelineStage::Transfer, PipelineStage::ComputeShader,
        AccessFlag::TransferWrite | AccessFlag::TransferRead, AccessFlag::ShaderRead | AccessFlag::ShaderWrite);
    clear.Bind(device, *cmd, owner.ClearSet(),
        {atlas[0], atlas[1], atlas[2], atlas[3], atlas[4], atlas[5], owner.ClearRects()});
    for (u32 i = 0; i < 3; ++i) {
        owner.BindNoDirect(i, frame);
        owner.BindIndirect(i, frame);
    }
    cmd->Dispatch(1, 1, 1);
    owner.ClearRecorded();
    SC_REQUIRE(owner.NeedsClear());
    cmd->MemoryBarrier(PipelineStage::ComputeShader, PipelineStage::Transfer,
                       AccessFlag::ShaderWrite, AccessFlag::TransferRead);
    for (u32 i = 0; i < 6; ++i) snapshot(atlas[i], 6 + i);

    const u32 slot = failAt - 1;
    const auto output = owner.Indirect(slot);
    cmd->MemoryBarrier(PipelineStage::Transfer, PipelineStage::Transfer,
                       AccessFlag::TransferRead, AccessFlag::TransferWrite);
    seed(output, 12);
    cmd->MemoryBarrier(PipelineStage::Transfer, PipelineStage::ComputeShader,
                       AccessFlag::TransferRead | AccessFlag::TransferWrite, AccessFlag::ShaderWrite);
    reconstruct.Bind(device, *cmd, set, {ubo, albedo, depth, normal, incident, aux, output});
    owner.BindIndirect(slot, frame);
    cmd->Dispatch(size / 8, size / 8, 1);
    cmd->MemoryBarrier(PipelineStage::ComputeShader, PipelineStage::Transfer,
                       AccessFlag::ShaderWrite, AccessFlag::TransferRead);
    snapshot(output, 13);
    cmd->MemoryBarrier(PipelineStage::Transfer, PipelineStage::Host, AccessFlag::TransferWrite, AccessFlag::HostRead);
    SC_REQUIRE(cmd->End() && cmd->GetStats().computeDispatchCount == 2);

    QueueSubmitInfo submit{};
    submit.cmdBuffer = command;
    submit.signalFence = fence;
    SC_REQUIRE(device.Submit(submit));
    const u64 ticket = failAt - 1;
    SC_REQUIRE(owner.Submitted(frame, slot, ticket) && !owner.NeedsClear());
    SC_REQUIRE(owner.Sync(allocator, size, false, frame + 1));
    SC_REQUIRE(!owner.Present() && !owner.Shutdown(allocator, frame + 1));
    SC_REQUIRE(!stats.liveHandles && stats.retiringHandles == 6 && stats.retiringBytes == 6 * sizeof(Image));
    for (auto h : atlas) SC_REQUIRE(IsAtlas(device, h));
    SC_REQUIRE(device.WaitForSync(fence, 10000));
    const auto* mapped = device.MapBuffer(readback, 0, sizeof(images));
    SC_REQUIRE(mapped);
    std::memcpy(images.data(), mapped, sizeof(images));
    device.UnmapBuffer(readback);
    Verify(images, lit, failAt);

    device.DestroyCommandBuffer(command);
    device.DestroySync(fence);
    device.DestroyDescriptorSet(set);
    owner.Collect(allocator, ticket, frame + 1);
    SC_REQUIRE(owner.Drained() && owner.Shutdown(allocator, frame + 1));
    SC_REQUIRE(allocator.destroyed == failAt - 1 + 6 && !ledger.GetGlobalStats().duplicateReleaseCount);
    SC_REQUIRE(!stats.retiringHandles && !stats.retiringBytes && !stats.liveHandles && !stats.liveBytes);
    for (auto h : {albedo, depth, normal, incident, aux}) device.DestroyTexture(h);
    for (auto h : {staging, ubo, readback}) device.DestroyBuffer(h);
    PRIMAL_LOG_STREAM(Info, "Test") << "[SC recovery] failAt=" << failAt << " rollback=" << failAt - 1
        << " cleared=6 valid=128 rejected=128 completed=" << ticket << " retiring=0";
}
} // namespace

int main() {
    DeviceDesc desc{};
    desc.platform = RHIPlatform::Vulkan;
    desc.enableValidation = desc.enableDebug = true;
    std::unique_ptr<RHIDeviceBase, decltype(&DestroyRHIDevice)> device(CreateRHIDevice(desc), DestroyRHIDevice);
    SC_REQUIRE(device && device->GetPlatform() == RHIPlatform::Vulkan);
    using D = DescriptorType;
    const Kernel clear(*device, "SurfaceCachePageClear.comp", "surface_cache_page_clear",
        {D::StorageImage, D::StorageImage, D::StorageImage, D::StorageImage,
         D::StorageImage, D::StorageImage, D::StorageBuffer}, 256, 1);
    const Kernel reconstruct(*device, "SurfaceCacheIndirectReconstruct.comp", "surface_cache_indirect_reconstruct",
        {D::UniformBuffer, D::StorageImage, D::SampledImage, D::SampledImage,
         D::SampledImage, D::SampledImage, D::StorageImage}, 8, 8);
    Run(*device, clear, reconstruct, 2);
    Run(*device, clear, reconstruct, 3);
    reconstruct.Destroy(*device);
    clear.Destroy(*device);
    return 0;
}
