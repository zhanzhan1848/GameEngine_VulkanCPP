#include "Engine/Graphics/RHI/Platforms/Dawn/DawnDeviceLimits.h"

#include <cassert>
#include <iostream>
#include <string>

using namespace primal::graphics::rhi;

static void TestSwiftShader4SlotClampsAndFlagsUnsupported() {
    DawnLimitValues swiftShader{};
    swiftShader.maxBufferSize = 256ull * 1024ull * 1024ull;
    swiftShader.maxStorageBufferBindingSize = 128ull * 1024ull * 1024ull;
    swiftShader.maxUniformBufferBindingSize = 64u * 1024u;
    swiftShader.maxStorageBuffersPerShaderStage = 8u;
    swiftShader.maxStorageTexturesPerShaderStage = 4u; // SwiftShader software cap
    swiftShader.maxTextureDimension3D = 2048u;

    const auto res = NegotiateDawnDeviceLimits(swiftShader, DefaultDesiredDawnLimits());
    assert(res.negotiated.maxStorageTexturesPerShaderStage == 4u);
    assert(res.capabilityUnsupported == true);
    assert(res.storageTextures8SlotSupported == false);
    assert(res.lowStorageTextureFallbackActive == true);
    assert(res.unsupportedLimits.size() == 1u);
    assert(std::string(res.unsupportedLimits[0].name) == "maxStorageTexturesPerShaderStage");
    assert(res.unsupportedLimits[0].requested == 8u);
    assert(res.unsupportedLimits[0].supported == 4u);

    const std::string log = res.FormatCapabilityUnsupportedLog("Google SwiftShader");
    assert(log.find("capability unsupported") != std::string::npos);
    assert(log.find("Google SwiftShader") != std::string::npos);
    assert(log.find("requested=8") != std::string::npos);
    assert(log.find("supported=4") != std::string::npos);
    assert(log.find("low-storage-texture fallback") != std::string::npos);
}

static void TestHardware8SlotPreservedWithoutDowngrade() {
    DawnLimitValues hardware{};
    hardware.maxBufferSize = 1024ull * 1024ull * 1024ull;
    hardware.maxStorageBufferBindingSize = 256ull * 1024ull * 1024ull;
    hardware.maxUniformBufferBindingSize = 64u * 1024u;
    hardware.maxStorageBuffersPerShaderStage = 16u;
    hardware.maxStorageTexturesPerShaderStage = 8u;
    hardware.maxTextureDimension3D = 2048u;

    const auto res = NegotiateDawnDeviceLimits(hardware, DefaultDesiredDawnLimits());
    assert(res.negotiated.maxStorageTexturesPerShaderStage == 8u);
    assert(res.negotiated.maxStorageBuffersPerShaderStage == 16u);
    assert(res.negotiated.maxBufferSize == 1024ull * 1024ull * 1024ull);
    assert(res.capabilityUnsupported == false);
    assert(res.storageTextures8SlotSupported == true);
    assert(res.lowStorageTextureFallbackActive == false);
    assert(res.unsupportedLimits.empty());
    assert(res.FormatCapabilityUnsupportedLog("Apple M4 Pro").empty());
}

static void TestMultipleLimitsClampedNeverExceedAdapter() {
    DawnLimitValues constrained{};
    constrained.maxBufferSize = 128ull * 1024ull * 1024ull;
    constrained.maxStorageBufferBindingSize = 64ull * 1024ull * 1024ull;
    constrained.maxUniformBufferBindingSize = 16u * 1024u;
    constrained.maxStorageBuffersPerShaderStage = 4u;
    constrained.maxStorageTexturesPerShaderStage = 4u;
    constrained.maxTextureDimension3D = 128u;

    const auto res = NegotiateDawnDeviceLimits(constrained, DefaultDesiredDawnLimits());
    assert(res.capabilityUnsupported == true);
    assert(res.unsupportedLimits.size() == 6u);
    assert(res.negotiated.maxBufferSize <= constrained.maxBufferSize);
    assert(res.negotiated.maxStorageBufferBindingSize <= constrained.maxStorageBufferBindingSize);
    assert(res.negotiated.maxUniformBufferBindingSize <= constrained.maxUniformBufferBindingSize);
    assert(res.negotiated.maxStorageBuffersPerShaderStage <= constrained.maxStorageBuffersPerShaderStage);
    assert(res.negotiated.maxStorageTexturesPerShaderStage <= constrained.maxStorageTexturesPerShaderStage);
    assert(res.negotiated.maxTextureDimension3D <= constrained.maxTextureDimension3D);
    assert(res.storageTextures8SlotSupported == false);
    assert(res.lowStorageTextureFallbackActive == true);
}

int main() {
    TestSwiftShader4SlotClampsAndFlagsUnsupported();
    TestHardware8SlotPreservedWithoutDowngrade();
    TestMultipleLimitsClampedNeverExceedAdapter();
    std::cout << "[PASS] TestDawnDeviceLimits (3/3)" << std::endl;
    return 0;
}
