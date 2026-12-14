#pragma once

#include <cstddef>
#include <cstdint>

namespace primal::graphics::rhi::p2_upload {

constexpr std::uint32_t kDenseStreamWindow = 600;

// True for frames (interval, 2*interval, ...) strictly inside [1, window).
bool IsDenseStreamTrigger(std::uint32_t frame, std::uint32_t interval, std::uint32_t window);
std::uint32_t CountDenseStreamTriggers(std::uint32_t interval, std::uint32_t window);

// First-use proof for the explicit RenderMesh::Draw consumer.
// consumer is always "RenderMesh::Draw" — Stage3 DrawIndirect is not a substitute.
struct StreamDrawProof {
    std::uint64_t ticket = 0;
    std::uint32_t generation = 0;
    std::uint64_t offset = 0;
    std::uint32_t sentinel = 0;
    std::uint32_t frame = 0;
    std::uint32_t pageId = 0;
    std::uint32_t pageGeneration = 0;
    std::uint64_t poolTicket = 0;
    int firstUse = 0;
    const char* camera = "unset";
};

void FormatStreamDrawLine(const StreamDrawProof& proof, char* out, std::size_t outBytes);
void LogStreamDrawProof(const StreamDrawProof& proof);

} // namespace primal::graphics::rhi::p2_upload
