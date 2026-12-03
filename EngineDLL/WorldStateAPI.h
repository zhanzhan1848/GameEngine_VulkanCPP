#pragma once
#include "Common.h"
#include <stdint.h>

// Main thread, between committed logic steps. IDs identify live native entities;
// stableIds identify the same objects across process restarts and handle reuse.
// Pass a null destination and zero capacity to query size. Failure returns -1.
EDITOR_INTERFACE int WorldCaptureState(const uint32_t* handles, const char* const* stableIds,
                                       uint32_t count, void* destination, uint32_t capacity);
// Check a suspended scene without activating it or running any project code.
EDITOR_INTERFACE int WorldValidateState(const char* const* stableIds, uint32_t count,
                                        const void* bytes, uint32_t size);
// Apply to an assembled candidate. Structural and binding checks precede any
// state mutation. A failing project on_restore hook requires discarding it.
EDITOR_INTERFACE int WorldRestoreState(const uint32_t* handles, const char* const* stableIds,
                                       uint32_t count, const void* bytes, uint32_t size);
EDITOR_INTERFACE const char* WorldStateLastError(void);
EDITOR_INTERFACE void WorldDiscardPendingState(void);
// Bracket script construction on a restore path. on_restore reconnects listeners;
// legacy scripts without that hook use begin_play before saved fields are applied.
EDITOR_INTERFACE void WorldSetRestoringScripts(int active);
