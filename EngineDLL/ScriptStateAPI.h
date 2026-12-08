#pragma once
// runtime-ui S2：ScriptState 只读路径 C ABI（UI 绑定 / 宿主拼 context）。
// 纪律：只增不改。

#include "Common.h"

#include <cstdint>

#ifdef __cplusplus
extern "C" {
#endif

// 点分路径（engine.frame / game.k / entities.<id>.k / types.<Name>.k）。
// 返回 1=命中并写入 dst（NUL 终止），0=缺失/无效。capacity 含 NUL。
EDITOR_INTERFACE std::uint32_t ScriptStateTryGetPath(const char* dot_path,
                                                     char* dst, std::uint32_t capacity);

#ifdef __cplusplus
}
#endif
