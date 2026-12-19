// P4.3 software-only Vulkan check. No swapchain, scene assets or timing gate.
#include <vulkan/vulkan.hpp>
#include "Graphics/Scene/WorldLightGrid2.h"

#include <array>
#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>

using namespace primal;
using namespace primal::graphics;

int main(int argc, char** argv) try {
    if (argc != 2) throw std::runtime_error("usage: TestLavapipeWorldGrid WorldGridSmoke.spv");
    std::ifstream file(argv[1], std::ios::binary | std::ios::ate);
    if (!file) throw std::runtime_error("cannot open smoke shader");
    std::vector<u32> code(size_t(file.tellg()) / sizeof(u32));
    file.seekg(0).read(reinterpret_cast<char*>(code.data()), code.size() * sizeof(u32));

    // The same WLM2 record that follows the authored table in StandardRenderPipeline.
    constexpr u32 count = 4;
    struct Table {
        u32 header[4] = {kWorldLightRecordVersion, count, 0, 0};
        WorldLightRecord lights[count]{};
        WorldLightRecord meta{};
    } table;
    for (u32 i = 0; i < count; ++i) {
        auto& light = table.lights[i];
        light.identity[0] = 101 + i;
        light.identity[1] = i == 1 ? 0 : 1; // Global sun between the local lights.
        light.position_range = {i < 2 ? .5f : 5.5f, .5f, .5f, .25f};
    }
    WorldLightGrid2 grid;
    constexpr u64 epoch = 7, snapshot = 11;
    if (!grid.Update(table.lights, {0, 0, 0}, epoch, snapshot, {1.f, 1}))
        throw std::runtime_error("WLG2 build failed");
    const auto& words = grid.Words();
    const u64 generations[] = {grid.version, snapshot, epoch};
    std::memcpy(&table.meta.position_range, generations, 16);
    std::memcpy(&table.meta.color_intensity, generations + 2, 8);
    table.meta.identity[0] = 0x574c4d32u;
    table.meta.identity[1] = WorldLightGrid2::layout;
    table.meta.identity[2] = u32(words.size());
    table.meta.identity[3] = count;

    auto instance = vk::createInstanceUnique({});
    auto physical = instance->enumeratePhysicalDevices().at(0);
    const auto props = physical.getProperties();
    if (props.deviceType != vk::PhysicalDeviceType::eCpu)
        throw std::runtime_error("expected the selected Mesa CPU ICD");
    const auto families = physical.getQueueFamilyProperties();
    u32 family = 0;
    while (!(families.at(family).queueFlags & vk::QueueFlagBits::eCompute)) ++family;
    const float priority = 1;
    vk::DeviceQueueCreateInfo queueInfo({}, family, 1, &priority);
    auto device = physical.createDeviceUnique({{}, 1, &queueInfo});
    auto queue = device->getQueue(family, 0);

    // Three disjoint descriptor ranges in one coherent allocation.
    using Result = std::array<u32, 12>;
    const auto alignment = props.limits.minStorageBufferOffsetAlignment;
    auto align = [alignment](vk::DeviceSize n) { return (n + alignment - 1) & ~(alignment - 1); };
    const auto gridOffset = align(sizeof(table));
    const auto gridBytes = words.size() * sizeof(u32);
    const auto resultOffset = align(gridOffset + gridBytes);
    const auto bytes = resultOffset + sizeof(Result);
    vk::UniqueDeviceMemory memory;
    auto buffer = device->createBufferUnique({{}, bytes, vk::BufferUsageFlagBits::eStorageBuffer});
    const auto req = device->getBufferMemoryRequirements(*buffer);
    const auto types = physical.getMemoryProperties();
    const auto flags = vk::MemoryPropertyFlagBits::eHostVisible | vk::MemoryPropertyFlagBits::eHostCoherent;
    u32 type = 0;
    for (; type < types.memoryTypeCount; ++type)
        if ((req.memoryTypeBits & (1u << type)) && (types.memoryTypes[type].propertyFlags & flags) == flags) break;
    if (type == types.memoryTypeCount) throw std::runtime_error("no coherent memory");
    memory = device->allocateMemoryUnique({req.size, type});
    device->bindBufferMemory(*buffer, *memory, 0);
    auto* mapped = static_cast<u8*>(device->mapMemory(*memory, 0, bytes));
    std::memcpy(mapped, &table, sizeof(table));
    std::memcpy(mapped + gridOffset, words.data(), gridBytes);
    std::memset(mapped + resultOffset, 0, sizeof(Result));

    constexpr auto storage = vk::DescriptorType::eStorageBuffer;
    std::array<vk::DescriptorSetLayoutBinding, 3> bindings{};
    for (u32 i = 0; i < bindings.size(); ++i)
        bindings[i] = vk::DescriptorSetLayoutBinding(i, storage, 1, vk::ShaderStageFlagBits::eCompute);
    auto layout = device->createDescriptorSetLayoutUnique({{}, bindings});
    auto pipelineLayout = device->createPipelineLayoutUnique({{}, *layout});
    vk::DescriptorPoolSize poolSize(storage, 3);
    auto pool = device->createDescriptorPoolUnique({{}, 1, poolSize});
    auto set = device->allocateDescriptorSets({*pool, *layout}).front();
    const vk::DescriptorBufferInfo ranges[] = {
        {*buffer, 0, sizeof(table)}, {*buffer, gridOffset, gridBytes}, {*buffer, resultOffset, sizeof(Result)}
    };
    for (u32 i = 0; i < bindings.size(); ++i)
        device->updateDescriptorSets(vk::WriteDescriptorSet(set, i, 0, 1, storage, nullptr, &ranges[i]), {});

    auto shader = device->createShaderModuleUnique({{}, code});
    vk::PipelineShaderStageCreateInfo stage({}, vk::ShaderStageFlagBits::eCompute, *shader, "main");
    auto pipeline = device->createComputePipelineUnique({}, {{}, stage, *pipelineLayout}).value;
    auto commandPool = device->createCommandPoolUnique({{}, family});
    auto command = device->allocateCommandBuffers({*commandPool, vk::CommandBufferLevel::ePrimary, 1}).front();
    command.begin(vk::CommandBufferBeginInfo{});
    command.bindPipeline(vk::PipelineBindPoint::eCompute, *pipeline);
    command.bindDescriptorSets(vk::PipelineBindPoint::eCompute, *pipelineLayout, 0, set, {});
    command.dispatch(1, 1, 1);
    vk::MemoryBarrier readback(vk::AccessFlagBits::eShaderWrite, vk::AccessFlagBits::eHostRead);
    command.pipelineBarrier(vk::PipelineStageFlagBits::eComputeShader, vk::PipelineStageFlagBits::eHost,
                            {}, readback, {}, {});
    command.end();
    queue.submit(vk::SubmitInfo({}, {}, command));
    queue.waitIdle();

    Result result;
    std::memcpy(result.data(), mapped + resultOffset, sizeof(result));
    device->unmapMemory(*memory);
    // Per lane: indexed, count, ordered UIDs (unused values remain zero).
    const Result expected{1, 2, 101, 102, 0, 0, 0, 4, 101, 102, 103, 104};
    std::cout << "adapter=" << props.deviceName.data() << " grid_words=" << words.size() << " readback=";
    for (auto word : result) std::cout << ' ' << word;
    std::cout << '\n';
    if (result != expected) throw std::runtime_error("unexpected grid or overflow traversal");
    std::cout << "PASS lavapipe WLG2 indexed and overflow queries\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
