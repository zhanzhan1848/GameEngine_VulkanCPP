#pragma once

// Called synchronously on the script/Player thread. Mutations are queued by
// the host and take effect at a committed logic boundary. The caller owns the
// result buffer. The callback copies a stable ID or an error message into it.
using WorldScriptRequest = int (*)(void* context, const char* operation, const char* key,
                                   const float* offset, char* result, unsigned capacity);

extern "C"
#if defined(_MSC_VER) && defined(ENGINEDLL_EXPORTS)
__declspec(dllexport)
#elif defined(_MSC_VER)
__declspec(dllimport)
#endif
void WorldSetScriptHost(WorldScriptRequest callback, void* context);
