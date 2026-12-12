#include "Graphics/RHI/Core/RHIDeviceFactory.h"
#include "Graphics/RHI/Core/RHICommand.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

#if defined(ENABLE_VULKAN)
#define STABLE_COMPACTION_VULKAN 1
#endif

using namespace primal;
using namespace primal::graphics::rhi;

namespace {
constexpr u32 kGroupSize = 64;
constexpr u32 kCanary = 0xC0FFEE11u;
constexpr u32 kInputCanary = 0xA55A1234u;
constexpr u32 kListCanary = 0xD15EA5E0u;
constexpr u32 kCommandCanary = 0xBADC0DE0u;
constexpr std::array<u32, 7> kCapacities{0, 1, 63, 64, 65, 129, 2278};

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

// Byte-for-byte CullingUniforms ABI used by GPUCullingPipeline.wgsl and Metal.
// Three matrices + camera float4 + 17 scalar words = 276 bytes, rounded to
// 288 by the 16-byte uniform alignment.
struct alignas(16) CullingUniforms {
    float matricesAndCamera[52]{};
    u32 scalarWords[17]{};
};
static_assert(sizeof(CullingUniforms) == 288);

struct Row {
    u32 visible;
    u32 clusterId;
    u32 padding[10];
};
static_assert(sizeof(Row) == 48);

struct Fixture {
    RHIDeviceBase* device{};
    std::vector<ResourceHandle> buffers;
    std::vector<ShaderHandle> shaders;
    std::vector<PipelineHandle> pipelines;
    PipelineLayoutHandle pipelineLayout{handles::INVALID_PIPELINE_LAYOUT};
    DescriptorSetLayoutHandle setLayout{handles::INVALID_DESCRIPTOR_SET_LAYOUT};
    DescriptorSetHandle descriptorSet{handles::INVALID_DESCRIPTOR_SET};

    explicit Fixture(RHIPlatform platform) {
        DeviceDesc desc{};
        desc.platform = platform;
        desc.enableValidation = true;
        desc.enableDebug = true;
        device = CreateRHIDevice(desc);
        check(device != nullptr, "create RHI device");
    }
    ~Fixture() {
        if (!device) return;
        if (descriptorSet != handles::INVALID_DESCRIPTOR_SET) device->DestroyDescriptorSet(descriptorSet);
        for (auto p : pipelines) if (p != handles::INVALID_PIPELINE) device->DestroyPipeline(p);
        if (pipelineLayout != handles::INVALID_PIPELINE_LAYOUT) device->DestroyPipelineLayout(pipelineLayout);
        if (setLayout != handles::INVALID_DESCRIPTOR_SET_LAYOUT) device->DestroyDescriptorSetLayout(setLayout);
        for (auto s : shaders) if (s != handles::INVALID_SHADER) device->DestroyShader(s);
        for (auto b : buffers) if (b != handles::INVALID_RESOURCE) device->DestroyBuffer(b);
        device->Shutdown();
    }
    ResourceHandle makeBuffer(u64 size, GPUMemoryUsage usage, u32 flags, const void* initial = nullptr) {
        BufferDesc desc{};
        desc.size = size;
        desc.type = BufferType::Raw;
        desc.memoryUsage = usage;
        desc.usage = usage;
        desc.bindFlags = flags;
        desc.name = "StableClusterCompactionFixture";
        auto handle = device->CreateBuffer(desc);
        check(handle != handles::INVALID_RESOURCE, "create buffer");
        buffers.push_back(handle);
        if (initial) check(device->UpdateBufferData(handle, initial, size), "initialize buffer");
        return handle;
    }
    void initPipeline(const u32* bindings, const DescriptorType* types, u32 bindingCount,
                      const void* shaderBytes, size_t shaderSize, const char* entrypoint) {
        std::vector<DescriptorSetLayoutBinding> layoutBindings(bindingCount);
        for (u32 i = 0; i < bindingCount; ++i) {
            layoutBindings[i] = {bindings[i], types[i], 1, ShaderStage::Compute, nullptr};
            layoutBindings[i].readonly = bindings[i] == 4 || bindings[i] == 9;
        }
        setLayout = device->CreateDescriptorSetLayout({bindingCount, layoutBindings.data()});
        check(setLayout != handles::INVALID_DESCRIPTOR_SET_LAYOUT, "create set layout");
        pipelineLayout = device->CreatePipelineLayout({1, &setLayout});
        check(pipelineLayout != handles::INVALID_PIPELINE_LAYOUT, "create pipeline layout");
        auto shader = device->CreateShader(shaderBytes, shaderSize, ShaderStage::Compute, entrypoint);
        check(shader != handles::INVALID_SHADER, "create compute shader");
        shaders.push_back(shader);
        ComputePipelineDesc desc{};
        desc.layout = pipelineLayout;
        desc.computeShader = shader;
        desc.threadGroupSize = {kGroupSize, 1, 1};
        auto pipeline = device->CreateComputePipeline(desc);
        check(pipeline != handles::INVALID_PIPELINE, "create compute pipeline");
        pipelines.push_back(pipeline);
        descriptorSet = device->CreateDescriptorSet({setLayout});
        check(descriptorSet != handles::INVALID_DESCRIPTOR_SET, "create descriptor set");
    }
    void uploadBindings(const u32* bindingNumbers, const DescriptorType* types,
                        const ResourceHandle* resources, const u64* sizes, u32 count,
                        const u64* offsets = nullptr) {
        std::vector<DescriptorBufferInfo> infos(count);
        std::vector<WriteDescriptorSet> writes(count);
        for (u32 i = 0; i < count; ++i) {
            infos[i] = {resources[i], offsets ? offsets[i] : 0, sizes[i]};
            writes[i] = {descriptorSet, bindingNumbers[i], 0, 1, types[i], nullptr, &infos[i]};
        }
        device->UpdateDescriptorSets(count, writes.data());
    }
};

std::vector<u8> readFile(const char* path) {
    std::ifstream file(path, std::ios::binary | std::ios::ate);
    check(bool(file), "open shader module");
    auto size = file.tellg();
    check(size > 0, "shader module is empty");
    std::vector<u8> bytes(static_cast<size_t>(size));
    file.seekg(0);
    check(bool(file.read(reinterpret_cast<char*>(bytes.data()), size)), "read shader module");
    return bytes;
}

void runCase(RHIPlatform platform, const void* shader, size_t shaderSize, const char* stage6Entry,
             const char* stage7Entry, u32 capacity) {
    Fixture f(platform);
    // The candidate stable kernel binds rows/count/list/uniform at 4/5/6/2
    // and the source row count at 9. Keep the same set layout for both stages.
    constexpr u32 bindings[] = {2, 4, 5, 6, 7, 9};
    constexpr DescriptorType types[] = {DescriptorType::UniformBuffer, DescriptorType::StorageBuffer,
        DescriptorType::StorageBuffer, DescriptorType::StorageBuffer, DescriptorType::StorageBuffer,
        DescriptorType::StorageBuffer};

    CullingUniforms uniforms{};
    uniforms.scalarWords[10] = capacity; // cluster_count
    std::vector<u32> rowStorage(std::max<u32>(capacity, 1) * 12u, kInputCanary);
    std::vector<u32> expected;
    for (u32 i = 0; i < capacity; ++i) {
        const u32 id = capacity - 1u - i; // intentionally non-ascending input order
        const bool hidden = (i % 5u) == 1u;
        const bool outOfRange = (i % 7u) == 3u;
        rowStorage[i * 12u] = hidden ? 0u : 1u;
        rowStorage[i * 12u + 1u] = outOfRange ? capacity + 11u + i : id;
        if (!hidden && !outOfRange) expected.push_back(id);
    }
    // A sentinel row proves the kernel clamps against both the atomic total and
    // uniform capacity; it must not inspect or emit this row.
    const u32 submittedRows = capacity == 0 ? 0u : capacity + 1u;
    const u64 inputBytes = u64(std::max<u32>(capacity, 1) * 12u) * sizeof(u32);
    std::vector<u32> list(capacity + 1u, kListCanary);
    std::array<u32, 6> command{ kCommandCanary, kCommandCanary, kCommandCanary,
        kCommandCanary, kCommandCanary, kCommandCanary };
    u32 visibleCount = kCanary;
    u32 inputCount = submittedRows;

    auto uniformBuffer = f.makeBuffer(sizeof(uniforms), GPUMemoryUsage::Dynamic,
        static_cast<u32>(BufferUsageFlags::Uniform), &uniforms);
    auto rowsBuffer = f.makeBuffer(inputBytes, GPUMemoryUsage::Dynamic,
        static_cast<u32>(BufferUsageFlags::Storage), rowStorage.data());
    auto countBuffer = f.makeBuffer(sizeof(visibleCount), GPUMemoryUsage::Dynamic,
        static_cast<u32>(BufferUsageFlags::Storage), &visibleCount);
    auto listBuffer = f.makeBuffer(u64(list.size()) * sizeof(u32), GPUMemoryUsage::Dynamic,
        static_cast<u32>(BufferUsageFlags::Storage), list.data());
    auto commandBuffer = f.makeBuffer(sizeof(command), GPUMemoryUsage::Dynamic,
        static_cast<u32>(BufferUsageFlags::Storage), command.data());
    auto inputCountBuffer = f.makeBuffer(sizeof(inputCount), GPUMemoryUsage::Dynamic,
        static_cast<u32>(BufferUsageFlags::Storage), &inputCount);

    ResourceHandle resources[] = {uniformBuffer, rowsBuffer, countBuffer, listBuffer, commandBuffer, inputCountBuffer};
    const u64 sizes[] = {sizeof(uniforms), inputBytes, sizeof(visibleCount), std::max<u64>(sizeof(u32), u64(capacity) * sizeof(u32)),
                         sizeof(command), sizeof(inputCount)};
    const u64 offsets[] = {0, 0, 0, 0, 0, 0};
    f.initPipeline(bindings, types, 6, shader, shaderSize, stage6Entry);
    f.uploadBindings(bindings, types, resources, sizes, 6, offsets);

    auto stage7 = f.device->CreateShader(shader, shaderSize, ShaderStage::Compute, stage7Entry);
    check(stage7 != handles::INVALID_SHADER, "create stage7 shader");
    f.shaders.push_back(stage7);
    ComputePipelineDesc stage7Desc{};
    stage7Desc.layout = f.pipelineLayout;
    stage7Desc.computeShader = stage7;
    stage7Desc.threadGroupSize = {kGroupSize, 1, 1};
    auto stage7Pipeline = f.device->CreateComputePipeline(stage7Desc);
    check(stage7Pipeline != handles::INVALID_PIPELINE, "create stage7 pipeline");
    f.pipelines.push_back(stage7Pipeline);

    // Same descriptor set, but stage 7 only consumes counter/list/uniform and
    // writes the indirect command. Bindings remain valid for both entrypoints.
    auto cmdHandle = f.device->CreateCommandBuffer(CommandQueueType::Compute);
    check(cmdHandle != handles::INVALID_COMMAND_BUFFER, "create command buffer");
    auto* cmd = GetCommandBuffer(cmdHandle);
    check(cmd && cmd->Reset() && cmd->Begin(), "begin command buffer");
    cmd->MemoryBarrier(PipelineStage::Host, PipelineStage::ComputeShader,
        AccessFlag::HostWrite, AccessFlag::ShaderRead | AccessFlag::ShaderWrite);
    cmd->BindComputePipeline(f.pipelines[0]);
    cmd->BindDescriptorSets(PipelineBindPoint::Compute, f.pipelineLayout, 0, 1, &f.descriptorSet, 0, nullptr);
    cmd->Dispatch(1, 1, 1); // stable scan is exactly one 64-lane workgroup, including empty input
    cmd->MemoryBarrier(PipelineStage::ComputeShader, PipelineStage::ComputeShader,
        AccessFlag::ShaderWrite, AccessFlag::ShaderRead | AccessFlag::ShaderWrite);
    cmd->BindComputePipeline(stage7Pipeline);
    cmd->Dispatch(1, 1, 1);
    cmd->MemoryBarrier(PipelineStage::ComputeShader, PipelineStage::Transfer,
        AccessFlag::ShaderWrite, AccessFlag::TransferRead);
    // Copy count, list including both guards, command args into a single readback allocation.
    const u64 countOffset = 0;
    const u64 listOffset = 16;
    const u64 commandOffset = listOffset + u64(list.size()) * sizeof(u32);
    const u64 readbackSize = commandOffset + sizeof(command);
    auto readback = f.makeBuffer(readbackSize, GPUMemoryUsage::Readback,
        static_cast<u32>(BufferUsageFlags::TransferDst));
    cmd->CopyBuffer(countBuffer, readback, 0, countOffset, sizeof(visibleCount));
    cmd->CopyBuffer(listBuffer, readback, 0, listOffset, u64(list.size()) * sizeof(u32));
    cmd->CopyBuffer(commandBuffer, readback, 0, commandOffset, sizeof(command));
    cmd->MemoryBarrier(PipelineStage::Transfer, PipelineStage::Host,
        AccessFlag::TransferWrite, AccessFlag::HostRead);
    check(cmd->End(), "end command buffer");
    check(cmd->Submit(0), "submit command buffer");
    check(cmd->WaitForCompletion(), "wait for GPU completion");
    f.device->DestroyCommandBuffer(cmdHandle);

    auto* mapped = static_cast<const u8*>(f.device->MapBuffer(readback, 0, readbackSize));
    check(mapped != nullptr, "map readback");
    std::memcpy(&visibleCount, mapped + countOffset, sizeof(visibleCount));
    std::memcpy(list.data(), mapped + listOffset, list.size() * sizeof(u32));
    std::memcpy(command.data(), mapped + commandOffset, sizeof(command));
    f.device->UnmapBuffer(readback);

    check(visibleCount == expected.size(), "visible count differs from CPU reference");
    check(std::equal(expected.begin(), expected.end(), list.begin()), "stable output order differs from input order");
    for (size_t i = expected.size(); i < list.size(); ++i)
        check(list[i] == kListCanary, "compaction wrote past visible count");
    check(command[0] == 384u && command[1] == expected.size() && command[2] == 0u && command[3] == 0u,
        "indirect command does not match compacted count");
    check(command[4] == kCommandCanary && command[5] == kCommandCanary,
        "indirect command write crossed its guard words");
    std::cout << "[STABLE_CLUSTER_COMPACTION] platform=" << (platform == RHIPlatform::Vulkan ? "Vulkan" : "Metal")
              << " capacity=" << capacity << " rows=" << submittedRows << " visible=" << visibleCount
              << " group_size=" << kGroupSize << " order=stable guards=ok indirect=ok\n";
}

void run(RHIPlatform platform) {
    if (platform == RHIPlatform::Vulkan) {
#if defined(STABLE_COMPACTION_VULKAN)
        const char* overridePath = std::getenv("STABLE_COMPACTION_VULKAN_SPV");
        const auto bytes = readFile(overridePath ? overridePath : STABLE_COMPACTION_VULKAN_SPV);
        for (u32 capacity : kCapacities)
            runCase(platform, bytes.data(), bytes.size(), "stage6_compact_stable", "stage7_build_indirect_commands", capacity);
        return;
#else
        throw std::runtime_error("Vulkan backend is not built");
#endif
    }
    if (platform == RHIPlatform::Metal) {
#if defined(STABLE_COMPACTION_METAL_SOURCE)
        std::ifstream source(STABLE_COMPACTION_METAL_SOURCE, std::ios::binary | std::ios::ate);
        check(bool(source) && source.tellg() > 0, "open candidate Metal source");
        const auto size = source.tellg();
        std::vector<char> code(static_cast<size_t>(size));
        source.seekg(0);
        check(bool(source.read(code.data(), size)), "read candidate Metal source");
        for (u32 capacity : kCapacities)
            runCase(platform, code.data(), code.size(), "stage6_compact_stable", "stage7_build_indirect_commands", capacity);
        return;
#else
        throw std::runtime_error("Metal backend is not built on this platform");
#endif
    }
    throw std::runtime_error("requested backend is not built on this platform");
}
} // namespace

int main(int argc, char** argv) {
    try {
        check(argc == 2, "usage: TestStableClusterCompaction <vulkan|metal>");
        const std::string backend = argv[1];
        if (backend == "vulkan") run(RHIPlatform::Vulkan);
        else if (backend == "metal") run(RHIPlatform::Metal);
        else throw std::runtime_error("unknown backend");
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "[STABLE_CLUSTER_COMPACTION] FAIL " << e.what() << '\n';
        return 1;
    }
}
