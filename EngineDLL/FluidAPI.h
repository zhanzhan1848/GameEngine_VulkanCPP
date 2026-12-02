#pragma once

#include "Common.h"
#include "FluidClockSample.h"

// Native fluid case lifecycle for PrimalPlayer and other engine hosts.
// The case uses schemaVersion 1, SI metres, right-handed Y-up coordinates.
// Start reuses an initialized physics world when present; Update advances only
// the fluid session's own fixed clock (never the host's Jolt world).
extern "C" {
EDITOR_INTERFACE u32 FluidSessionStartCase(const char* case_file);
EDITOR_INTERFACE u32 FluidSessionUpdate(f32 elapsed_seconds);
// Decoupled host: advance at each logical step, publish the latest committed
// state before rendering. The original Update performs both operations.
EDITOR_INTERFACE u32 FluidSessionAdvanceLogic(double elapsed_seconds);
// Set both native domain rates at the next logic boundary without restarting.
// Multipliers are dimensionless, 0..4 inclusive. Returns 0 on invalid input
// or without an active native case. Does not change the host physics clock.
EDITOR_INTERFACE u32 FluidSessionSetTimeScales(f32 smoke, f32 water);
EDITOR_INTERFACE u32 FluidSessionPublish();
EDITOR_INTERFACE u32 FluidSessionReadClockSample(FluidClockSample* sample);
// Enables the synthesized environment for a stand-alone fluid preview.
EDITOR_INTERFACE u32 FluidSessionSetPreviewStudio(u32 enabled);
// The framing box uses metres. Both output arrays have three components.
// Returns 1 for a static basin, 2 for evolving smoke bounds, or 0 when unavailable.
EDITOR_INTERFACE u32 FluidSessionGetPreviewBounds(f32* minimum, f32* maximum);
EDITOR_INTERFACE void FluidSessionStop();
}
