#pragma once

#include "Common.h"

#include <cstdint>

// character-animation S1（2026-12-07）：骨骼/动画资源与实体播放组件的 C ABI。
// 纪律：只增不改；POD 镜像 static_assert(sizeof) 沿 AssetAPI.h 惯例。
//
// 资源 id（u64）= content 资源 id（asset_type::skeleton / animation，经带尺寸
// 的 create_resource 重载注册）；0 = 无效/失败（失败原因走 stderr 日志）。
// 播放组件挂在实体上（Engine/Components/AnimationPlayer），求值共用
// Engine/Animation 的确定性 FK —— 编辑器预览、Player、--headless 同一求解器。

extern "C" {

// 从磁盘读取已 cook 的 PRIMALSKEL1 / PNS1 blob 并注册为资源。
// 返回资源 id（0 = 失败）。out_clip_count 可空（动画容器返回 clip 数）。
EDITOR_INTERFACE std::uint64_t CreateSkeletonResourceFromFile(const char* path);
EDITOR_INTERFACE std::uint64_t CreateAnimationResourceFromFile(const char* path, std::uint32_t* out_clip_count);
EDITOR_INTERFACE void DestroyAnimationResource(std::uint64_t id, std::uint32_t is_skeleton);

// 骨架信息（编辑器导入报告 / Player 校验）。
EDITOR_INTERFACE std::uint32_t GetSkeletonJointCount(std::uint64_t skeleton_id);
EDITOR_INTERFACE std::uint32_t GetSkeletonSkinVertexCount(std::uint64_t skeleton_id);
// 蒙皮顶点数 ↔ mesh 顶点数一致性（契约 §2.1；不匹配 → 拒绝加载）。
EDITOR_INTERFACE std::uint32_t SkinMatchesMesh(std::uint64_t skeleton_id, std::uint32_t mesh_vertex_count);
// 关节名（写入 dst，NUL 终止；返回写入长度，joint 越界返回 0）。
EDITOR_INTERFACE std::uint32_t GetSkeletonJointName(std::uint64_t skeleton_id, std::uint32_t joint_index,
	char* dst, std::uint32_t capacity);

// 确定性求值：指定 skeleton + clip 在 time（秒，调用方负责循环相位）的蒙皮矩阵
// 写入 out_matrices（joint_count*16 列主序 f32）。返回 joint_count（0 = 失败）。
EDITOR_INTERFACE std::uint32_t EvaluateAnimation(std::uint64_t skeleton_id, std::uint64_t clip_id,
	std::uint32_t clip_index, float time, float* out_matrices, std::uint32_t capacity_f32);

// 实体播放组件（Animator）。entity_id 为 game_entity id（u64 装载 u32 id）。
EDITOR_INTERFACE std::uint32_t AddEntityAnimationPlayer(std::uint64_t entity_id,
	std::uint64_t skeleton_id, std::uint64_t clip_id, std::uint32_t clip_index,
	float speed, float start_time, std::uint32_t playing, std::uint32_t loop);
EDITOR_INTERFACE void RemoveEntityAnimationPlayer(std::uint64_t entity_id);
EDITOR_INTERFACE std::uint32_t HasEntityAnimationPlayer(std::uint64_t entity_id);
EDITOR_INTERFACE std::uint32_t SetEntityAnimationState(std::uint64_t entity_id,
	float time, float speed, std::uint32_t playing, std::uint32_t loop);
// 读取播放状态（出参可空）；返回 1 = 存在。
EDITOR_INTERFACE std::uint32_t GetEntityAnimationState(std::uint64_t entity_id,
	float* out_time, float* out_speed, std::uint32_t* out_playing, std::uint32_t* out_loop);
// 所有活动播放器推进一个固定逻辑步；返回活动组件数。
EDITOR_INTERFACE std::uint32_t AnimationTick(float step_seconds);
// 实体在给定相位的蒙皮矩阵（缓存写入组件；返回 joint_count）。
EDITOR_INTERFACE std::uint32_t EvaluateEntityAnimation(std::uint64_t entity_id,
	float time, float* out_matrices, std::uint32_t capacity_f32);
// 最近一次求值的缓存矩阵指针（GPU Compute Skinning 上传源）；返回 f32 数量。
EDITOR_INTERFACE std::uint32_t GetEntityAnimationCachedMatrices(std::uint64_t entity_id,
	const float** out_matrices);

} // extern "C"
