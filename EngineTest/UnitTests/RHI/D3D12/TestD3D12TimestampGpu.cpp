// Windows-only real D3D12 GPU timestamp query smoke & adapter probe.
// Reuses primal::graphics::rhi::D3D12Device and d3d12::D3D12QueryPool to submit
// real GPU work, read resolved timestamp samples, and emit structured JSON.

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

#if defined(_WIN32) && defined(ENABLE_D3D12) && ENABLE_D3D12

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <d3d12.h>
#include <dxgi1_6.h>
#include <wrl/client.h>

#include "Engine/Graphics/RHI/Platforms/D3D12/D3D12Device.h"
#include "Engine/Graphics/RHI/Platforms/D3D12/D3D12Query.h"

namespace {

std::string WideToUtf8(const wchar_t* wstr) {
    if (!wstr || !wstr[0]) return "";
    const int needed = WideCharToMultiByte(CP_UTF8, 0, wstr, -1, nullptr, 0, nullptr, nullptr);
    if (needed <= 1) return "";
    std::string out(static_cast<size_t>(needed - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, wstr, -1, out.data(), needed, nullptr, nullptr);
    return out;
}

std::string EscapeJson(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default: out += c; break;
        }
    }
    return out;
}

std::string QueryDriverVersion(IDXGIAdapter1* adapter) {
    if (!adapter) return "unknown";
    LARGE_INTEGER umdVersion{};
    if (FAILED(adapter->CheckInterfaceSupport(__uuidof(IDXGIDevice), &umdVersion))) {
        return "unknown";
    }
    const uint64_t v = static_cast<uint64_t>(umdVersion.QuadPart);
    const uint32_t a = static_cast<uint32_t>((v >> 48) & 0xFFFFu);
    const uint32_t b = static_cast<uint32_t>((v >> 32) & 0xFFFFu);
    const uint32_t c = static_cast<uint32_t>((v >> 16) & 0xFFFFu);
    const uint32_t d = static_cast<uint32_t>(v & 0xFFFFu);
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%u.%u.%u.%u", a, b, c, d);
    return std::string(buf);
}

void EmitJson(const std::string& outPath, const std::string& json) {
    std::printf("%s\n", json.c_str());
    if (!outPath.empty()) {
        std::ofstream ofs(outPath, std::ios::binary | std::ios::trunc);
        if (ofs) {
            ofs << json << "\n";
        }
    }
}

} // namespace

int main(int argc, char** argv) {
    using Microsoft::WRL::ComPtr;
    using namespace primal::graphics::rhi;

    std::string outPath;
    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--out") == 0 && i + 1 < argc) {
            outPath = argv[++i];
        }
    }

    DeviceDesc desc{};
    desc.enableValidation = false;
    D3D12Device rhiDevice(desc);

    ID3D12Device* device = rhiDevice.GetNativeDevice();
    ID3D12CommandQueue* queue = rhiDevice.GetGraphicsQueue();
    IDXGIAdapter4* adapter = rhiDevice.GetNativeAdapter();
    const uint64_t freqHz = rhiDevice.GetTimestampFrequencyHz();

    std::string adapterName = "unknown";
    std::string adapterKind = "unknown";
    std::string driverVersion = "unknown";
    if (adapter) {
        DXGI_ADAPTER_DESC1 ad{};
        if (SUCCEEDED(adapter->GetDesc1(&ad))) {
            adapterName = WideToUtf8(ad.Description);
            const bool isSw = ((ad.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) != 0) || rhiDevice.IsWarp();
            adapterKind = isSw ? "software" : "hardware";
        }
        driverVersion = QueryDriverVersion(adapter);
    }

    if (!device || !queue || freqHz == 0) {
        char buf[512];
        std::snprintf(
            buf, sizeof(buf),
            "{\"backend\":\"d3d12\",\"adapter\":\"%s\",\"adapter_kind\":\"%s\",\"driver\":\"%s\","
            "\"queue_frequency_hz\":%llu,\"sample_count\":0,\"samples_ms\":[],\"p95_ms\":null,"
            "\"pass\":false,\"reason\":\"D3D12 device/queue/timestamp frequency unavailable\"}",
            EscapeJson(adapterName).c_str(), adapterKind.c_str(), EscapeJson(driverVersion).c_str(),
            static_cast<unsigned long long>(freqHz));
        EmitJson(outPath, buf);
        return 1;
    }

    constexpr uint32_t kIterations = 8;
    d3d12::D3D12QueryPool queryPool;
    if (!queryPool.Initialize(device, QueryType::Timestamp, kIterations * 2, freqHz)) {
        char buf[512];
        std::snprintf(
            buf, sizeof(buf),
            "{\"backend\":\"d3d12\",\"adapter\":\"%s\",\"adapter_kind\":\"%s\",\"driver\":\"%s\","
            "\"queue_frequency_hz\":%llu,\"sample_count\":0,\"samples_ms\":[],\"p95_ms\":null,"
            "\"pass\":false,\"reason\":\"D3D12QueryPool::Initialize failed\"}",
            EscapeJson(adapterName).c_str(), adapterKind.c_str(), EscapeJson(driverVersion).c_str(),
            static_cast<unsigned long long>(freqHz));
        EmitJson(outPath, buf);
        return 2;
    }

    ComPtr<ID3D12CommandAllocator> allocator;
    ComPtr<ID3D12GraphicsCommandList> cmdList;
    ComPtr<ID3D12Fence> fence;
    HANDLE fenceEvent = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    if (FAILED(device->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT, IID_PPV_ARGS(&allocator))) ||
        FAILED(device->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator.Get(), nullptr, IID_PPV_ARGS(&cmdList))) ||
        FAILED(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence))) ||
        !fenceEvent) {
        if (fenceEvent) CloseHandle(fenceEvent);
        EmitJson(outPath, "{\"backend\":\"d3d12\",\"pass\":false,\"sample_count\":0,\"p95_ms\":null,\"reason\":\"D3D12 command/fence creation failed\"}");
        return 3;
    }
    cmdList->Close();

    // Create 4 MB src & dst GPU buffers for real copy workload inside timestamp brackets.
    constexpr uint64_t kCopyBytes = 4ull * 1024ull * 1024ull;
    D3D12_HEAP_PROPERTIES defaultHeap{};
    defaultHeap.Type = D3D12_HEAP_TYPE_DEFAULT;
    D3D12_RESOURCE_DESC bufDesc{};
    bufDesc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    bufDesc.Width = kCopyBytes;
    bufDesc.Height = 1;
    bufDesc.DepthOrArraySize = 1;
    bufDesc.MipLevels = 1;
    bufDesc.SampleDesc.Count = 1;
    bufDesc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;

    ComPtr<ID3D12Resource> srcBuf;
    ComPtr<ID3D12Resource> dstBuf;
    if (FAILED(device->CreateCommittedResource(&defaultHeap, D3D12_HEAP_FLAG_NONE, &bufDesc,
                                               D3D12_RESOURCE_STATE_COPY_SOURCE, nullptr, IID_PPV_ARGS(&srcBuf))) ||
        FAILED(device->CreateCommittedResource(&defaultHeap, D3D12_HEAP_FLAG_NONE, &bufDesc,
                                               D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&dstBuf)))) {
        CloseHandle(fenceEvent);
        EmitJson(outPath, "{\"backend\":\"d3d12\",\"pass\":false,\"sample_count\":0,\"p95_ms\":null,\"reason\":\"D3D12 buffer creation failed\"}");
        return 4;
    }

    std::vector<double> samplesMs;
    samplesMs.reserve(kIterations);
    uint64_t fenceValue = 0;

    for (uint32_t i = 0; i < kIterations; ++i) {
        const uint32_t qStart = i * 2;
        const uint32_t qEnd = i * 2 + 1;
        const uint64_t frameId = static_cast<uint64_t>(i + 1);
        const uint64_t targetFence = ++fenceValue;

        if (FAILED(allocator->Reset()) || FAILED(cmdList->Reset(allocator.Get(), nullptr))) {
            break;
        }
        queryPool.ResetRange(qStart, 2);
        queryPool.RecordTimestamp(cmdList.Get(), qStart);
        cmdList->CopyBufferRegion(dstBuf.Get(), 0, srcBuf.Get(), 0, kCopyBytes);
        queryPool.RecordTimestamp(cmdList.Get(), qEnd);
        queryPool.ResolvePending(cmdList.Get(), frameId, targetFence);
        if (FAILED(cmdList->Close())) {
            break;
        }

        ID3D12CommandList* lists[] = {cmdList.Get()};
        queue->ExecuteCommandLists(1, lists);
        if (FAILED(queue->Signal(fence.Get(), targetFence))) {
            break;
        }
        if (fence->GetCompletedValue() < targetFence) {
            fence->SetEventOnCompletion(targetFence, fenceEvent);
            WaitForSingleObject(fenceEvent, 10000);
        }

        const uint64_t completed = fence->GetCompletedValue();
        uint64_t ticks[2] = {0, 0};
        if (queryPool.GetResults(qStart, 2, ticks, sizeof(uint64_t), completed, frameId)) {
            if (ticks[1] >= ticks[0]) {
                const double ms = static_cast<double>(ticks[1] - ticks[0]) * 1000.0 / static_cast<double>(freqHz);
                if (std::isfinite(ms) && ms >= 0.0) {
                    samplesMs.push_back(ms);
                }
            }
        }
    }

    CloseHandle(fenceEvent);
    queryPool.Shutdown();

    const bool ok = !samplesMs.empty();
    double p95Ms = 0.0;
    if (ok) {
        std::vector<double> sorted = samplesMs;
        std::sort(sorted.begin(), sorted.end());
        const size_t idx = static_cast<size_t>(std::llround(0.95 * static_cast<double>(sorted.size() - 1)));
        p95Ms = sorted[std::min(idx, sorted.size() - 1)];
    }

    std::string samplesJson = "[";
    for (size_t i = 0; i < samplesMs.size(); ++i) {
        char num[64];
        std::snprintf(num, sizeof(num), "%.6f", samplesMs[i]);
        if (i > 0) samplesJson += ",";
        samplesJson += num;
    }
    samplesJson += "]";

    char p95Buf[64];
    if (ok) {
        std::snprintf(p95Buf, sizeof(p95Buf), "%.6f", p95Ms);
    } else {
        std::snprintf(p95Buf, sizeof(p95Buf), "null");
    }

    char outBuf[2048];
    std::snprintf(
        outBuf, sizeof(outBuf),
        "{\"backend\":\"d3d12\",\"adapter\":\"%s\",\"adapter_kind\":\"%s\",\"driver\":\"%s\","
        "\"queue_frequency_hz\":%llu,\"sample_count\":%zu,\"samples_ms\":%s,\"p95_ms\":%s,\"pass\":%s}",
        EscapeJson(adapterName).c_str(),
        adapterKind.c_str(),
        EscapeJson(driverVersion).c_str(),
        static_cast<unsigned long long>(freqHz),
        samplesMs.size(),
        samplesJson.c_str(),
        p95Buf,
        ok ? "true" : "false");
    EmitJson(outPath, outBuf);
    return ok ? 0 : 5;
}

#else

int main() {
    std::printf("{\"backend\":\"d3d12\",\"pass\":false,\"sample_count\":0,\"p95_ms\":null,\"reason\":\"D3D12 unavailable on this platform\"}\n");
    return 1;
}

#endif
