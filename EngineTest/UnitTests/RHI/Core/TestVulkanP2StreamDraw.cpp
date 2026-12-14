#include "../../TestFramework.h"
#include "P2StreamDrawHost.h"
#include "Graphics/RHI/Core/RHIDeviceFactory.h"
#include "Graphics/RHI/Core/RHIDevice.h"
#include "Graphics/RHI/Core/RHICommand.h"
#include "Graphics/RHI/Core/RHITypes.h"
#include "Graphics/RHI/Core/P2GeometryLoadBatch.h"

#if defined(ENABLE_VULKAN) && ENABLE_VULKAN
#include "Graphics/RHI/Platforms/Vulkan/VulkanDevice.h"
#include "Graphics/RHI/Platforms/Vulkan/VulkanCommandBuffer.h"
#endif

#include <cstring>
#include <iostream>
#include <vector>

using namespace primal::graphics::rhi;
using namespace primal::graphics::rhi::p2_geometry;
using namespace primal::graphics::rhi::p2_stream_draw;
using namespace primal::graphics::rhi::p2_upload;
using namespace Engine::Test;

#if defined(ENABLE_VULKAN) && ENABLE_VULKAN

namespace {

struct DeviceFixture {
    RHIDeviceBase* base{nullptr};
    VulkanDevice* vk{nullptr};
    ~DeviceFixture() {
        if (base) base->Shutdown();
    }
    bool Init() {
        DeviceDesc desc{};
        desc.platform = RHIPlatform::Vulkan;
        desc.enableValidation = true;
        desc.enableDebug = true;
        base = CreateRHIDevice(desc);
        if (!base) return false;
        vk = static_cast<VulkanDevice*>(base);
        return true;
    }
};

TestResult TestBatchUploadReadbackAndStreamDraw() {
    DeviceFixture fx;
    TEST_ASSERT(fx.Init(), "Vulkan device init");

    std::vector<u8> src(64);
    for (size_t i = 0; i < src.size(); ++i) src[i] = static_cast<u8>(i + 1);

    BufferDesc vbDesc{};
    vbDesc.size = 256;
    vbDesc.type = BufferType::Vertex;
    vbDesc.memoryUsage = GPUMemoryUsage::Static;
    vbDesc.bindFlags = static_cast<u32>(ResourceUsage::VertexBuffer) |
                       static_cast<u32>(ResourceUsage::CopyDest) |
                       static_cast<u32>(ResourceUsage::CopySource);
    vbDesc.name = "P2BatchVB";
    const ResourceHandle vb = fx.base->CreateBuffer(vbDesc);
    TEST_ASSERT(vb != handles::INVALID_RESOURCE, "Create vertex buffer");
    const u32 generation = static_cast<u32>(vb >> 32);
    TEST_ASSERT(generation != 0, "buffer generation");

    u64 capacity = 0;
    TEST_ASSERT(fx.base->GetBufferByteSize(vb, capacity) && capacity >= src.size(), "buffer size");

    GeometryBatchItem item{};
    item.resourceId = 1;
    item.generation = generation;
    item.buffer = vb;
    item.dstOffset = 0;
    item.dstCapacity = capacity;
    item.src = src.data();
    item.srcBytes = src.size();
    item.payloadBytes = src.size();
    const auto report = RunGeometryLoadBatch(fx.base, &item, 1, P2GeometryPagePool::ConfigDesktop());
    TEST_ASSERT(report.ok, "batch ok");
    TEST_ASSERT(report.batched == 1 && report.submitCount == 1, "one batch submit");
    TEST_ASSERT(report.ticket != 0 && report.poolTicket != 0 && report.pageId != 0, "batch tickets");

    BufferDesc readbackDesc{};
    readbackDesc.size = 256;
    readbackDesc.type = BufferType::Raw;
    readbackDesc.memoryUsage = GPUMemoryUsage::Readback;
    readbackDesc.bindFlags = static_cast<u32>(ResourceUsage::CopyDest);
    readbackDesc.name = "P2BatchReadback";
    const ResourceHandle readback = fx.base->CreateBuffer(readbackDesc);
    TEST_ASSERT(readback != handles::INVALID_RESOURCE, "Create readback");

    const CommandBufferHandle cmdHandle = fx.base->CreateCommandBuffer(CommandQueueType::Graphics);
    VulkanCommandBuffer* cmd = fx.vk->GetCommandBuffer(cmdHandle);
    TEST_ASSERT(cmd, "command buffer");
    TEST_ASSERT(cmd->Reset() && cmd->Begin(), "begin readback");
    cmd->MemoryBarrier(PipelineStage::VertexInput, PipelineStage::Transfer,
                       AccessFlag::VertexAttributeRead, AccessFlag::TransferRead);
    cmd->CopyBuffer(vb, readback, 0, 0, src.size());
    cmd->MemoryBarrier(PipelineStage::Transfer, PipelineStage::Host,
                       AccessFlag::TransferWrite, AccessFlag::HostRead);
    TEST_ASSERT(cmd->End() && cmd->Submit(0) && cmd->WaitForCompletion(), "readback submit");

    void* mapped = fx.base->MapBuffer(readback, 0, src.size());
    TEST_ASSERT(mapped, "map readback");
    TEST_ASSERT(std::memcmp(mapped, src.data(), src.size()) == 0, "batch bytes match");
    fx.base->UnmapBuffer(readback);

    const StreamProofResult proof = RunProof(*fx.vk);
    TEST_ASSERT(proof.ok, "stream draw ok");
    TEST_ASSERT(proof.pixelMatched, "sentinel pixel");
    TEST_ASSERT(proof.proof.firstUse == 1, "first use");
    TEST_ASSERT(proof.proof.ticket != 0, "draw ticket");
    TEST_ASSERT(proof.proof.generation != 0, "draw generation");
    TEST_ASSERT(proof.proof.frame == 45, "proof frame");
    TEST_ASSERT(proof.pixelR == proof.proof.sentinel, "pixel matches sentinel");
    char line[512];
    FormatStreamDrawLine(proof.proof, line, sizeof(line));
    TEST_ASSERT(std::strstr(line, "consumer=RenderMesh::Draw") != nullptr, "consumer token");
    TEST_ASSERT(std::strstr(line, "DrawIndirect") == nullptr, "not DrawIndirect");
    std::cout << line << std::endl;

    fx.base->DestroyCommandBuffer(cmdHandle);
    fx.base->DestroyBuffer(readback);
    fx.base->DestroyBuffer(vb);
    return TestResult::Passed;
}

void RegisterTests() {
    auto suite = std::make_shared<TestSuite>("VulkanP2StreamDraw");
    suite->AddTestCase(TestCase("BatchUploadReadbackAndStreamDraw", TestBatchUploadReadbackAndStreamDraw));
    TestRunner::RegisterTestSuite(suite);
}

} // namespace

int main() {
    RegisterTests();
    const auto stats = TestRunner::RunAllSuites();
    return stats.failedTests == 0 ? 0 : 1;
}

#else

int main() {
    std::cout << "[TestVulkanP2StreamDraw] ENABLE_VULKAN not defined\n";
    return 0;
}

#endif
