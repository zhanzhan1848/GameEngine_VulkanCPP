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

// Viewport world sessions share the Player's slot format and atomic revisions.
// All strings are UTF-8. The returned session owns its strings until a mutation
// or WorldPlayClose. For a new session scenes[0] is the initial scene.
EDITOR_INTERFACE void* WorldPlayOpen(const char* project, const char* const* scenes, uint32_t count,
                                    const char* slot, int load);
EDITOR_INTERFACE void WorldPlayClose(void* session);
EDITOR_INTERFACE const char* WorldPlayActive(void* session);
// handles[0] is the swept player. A transfer can capture a walking player, but
// only a stationary, grounded checkpoint can be written to the slot.
EDITOR_INTERFACE int WorldPlayCapture(void* session, const char* scene, const uint32_t* handles,
                                      const char* const* ids, uint32_t count, uint64_t steps,
                                      const char* instances, int checkpoint);
EDITOR_INTERFACE int WorldPlaySave(void* session);
// Local XYZ, Euler XYZ in radians, scale XYZ. A null return with no error means
// first visit. The host recreates the capsule at the checkpoint or portal exit.
EDITOR_INTERFACE const char* WorldPlaySnapshot(void* session, const char* scene, const char* playerStableId,
                                              float* playerTrs9, uint64_t* steps);
// mana=-1 keeps the active slot's balance. Transfers carry the current balance
// across a scene restore even when the destination snapshot has an older one.
EDITOR_INTERFACE int WorldPlayRestore(void* session, const char* scene, const uint32_t* handles,
                                      const char* const* ids, uint32_t count, int mana);
