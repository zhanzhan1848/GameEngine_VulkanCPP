#pragma once
#include <cstdint>

// Installed only for a window and a scene with an explicit content catalog.
// Calls originate on the Player thread. Native controls live on the UI thread.
bool PlayerContentUIOpen(void* host, const char* catalogPath);
void PlayerContentUIStep(std::uint64_t step);
void PlayerContentUIClose();
