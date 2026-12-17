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
EDITOR_INTERFACE std::uint32_t SetEntityAnimationClip(std::uint64_t entity_id,
	std::uint32_t clip_index, std::uint32_t loop);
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

// ---- S2（character-animation T2.1/T2.2）：刚体写回 + IK 叠算 + Sequence
// 姿态直通（只增不改；语义同 Engine/Components/AnimationPlayer.h 注释）----

// 绑定关节 → 实体（刚体层级写回；机械臂模板每关节一实体）。返回 1=成功。
EDITOR_INTERFACE std::uint32_t BindEntityJointEntity(std::uint64_t entity_id,
	std::uint32_t joint_index, std::uint64_t bound_entity_id);
// 挂 RigProfile（.prig.json 注册 id；0=卸下）。返回 1=成功。
EDITOR_INTERFACE std::uint32_t SetEntityRigProfile(std::uint64_t entity_id, std::uint64_t rig_id);
// 设置链 IK 目标（世界系）+ 极向量 + 权重 0..1；active=0 该链回 FK。
EDITOR_INTERFACE std::uint32_t SetEntityIkTarget(std::uint64_t entity_id,
	std::uint32_t chain_index, const float target[3], const float pole[3],
	float weight, std::uint32_t active);
// FK 采样 + IK 叠算 + 刚体写回。返回写回的关节数（0=无组件/资源缺失）。
EDITOR_INTERFACE std::uint32_t EntityEvaluateAndWriteback(std::uint64_t entity_id, float time);

// Sequence FK 轨姿态直写（rotation_euler_deg 度 / translation 米；
// update_translation=0 只覆盖旋转——平移保持 bind，避免旋转键清零骨长）。
// 返回 1=成功。
EDITOR_INTERFACE std::uint32_t SetEntitySequenceJointPose(std::uint64_t entity_id,
	std::uint32_t joint_index, const float rotation_euler_deg[3],
	const float translation[3], std::uint32_t update_translation);
// 清空全部 sequence 姿态槽（回 bind）。
EDITOR_INTERFACE void ClearEntitySequencePoses(std::uint64_t entity_id);
// sequence 姿态求值（→ IK 叠算 → 蒙皮缓存；writeback=1 时写回绑定实体）。
// 返回 joint_count。
EDITOR_INTERFACE std::uint32_t EntityEvaluateSequencePose(std::uint64_t entity_id,
	std::uint32_t writeback);
// 关节名解析（Sequence FK 轨引用通道）：语义别名优先，回退骨名。
// 返回关节序；未命中返回 0xFFFFFFFF。
EDITOR_INTERFACE std::uint32_t GetEntityJointIndex(std::uint64_t entity_id, const char* name);
// IK 链名 → RigProfile ikChains 序；未命中返回 0xFFFFFFFF。
EDITOR_INTERFACE std::uint32_t GetEntityRigChainIndex(std::uint64_t entity_id, const char* name);
// 从磁盘读取 .prig.json 并注册（skeleton_id 提供骨名→关节序映射）。
// 返回 rig 资源 id（0 = 失败，原因走 stderr 日志）。
EDITOR_INTERFACE std::uint64_t CreateRigProfileFromFile(const char* path,
	std::uint64_t skeleton_id);
// 最近一次求值的 IK 链状态（0=reached 1=clamped 2=unreachable 3=invalid；
// 链未求解返回 0xFFFFFFFF）——视口告警与 Snap 的事实源。
EDITOR_INTERFACE std::uint32_t GetEntityLastIkState(std::uint64_t entity_id,
	std::uint32_t chain_index);
// 最近一次求值的关节局部姿态（欧拉度 + 米；Snap/Bake 回写 F-Curve 键用）。
// 返回 1 = 成功。
EDITOR_INTERFACE std::uint32_t GetEntityJointLocalPose(std::uint64_t entity_id,
	std::uint32_t joint_index, float* out_euler_deg, float* out_translation);

// ---- S3-T3.1：Crossfade 混合求值（只增不改）----
// 采样 from_clip(from_time) 与 to_clip(to_time) 按 alpha ∈ [0,1] 混合并输出蒙皮矩阵。
// 返回 joint_count（0 = 失败）。
EDITOR_INTERFACE std::uint32_t EvaluateAnimationCrossfade(std::uint64_t skeleton_id,
	std::uint64_t from_clip_id, std::uint32_t from_clip_index, float from_time,
	std::uint64_t to_clip_id, std::uint32_t to_clip_index, float to_time,
	float alpha, float* out_matrices, std::uint32_t capacity_f32);

// ---- S3-T3.3：烘焙 glTF 导出 + 重导入对账（只增不改；路径均为磁盘文件）----
// 烘焙导出：cooked .skel + cooked .anims（取 clip_index）+ 可选 .panim.json 分层
// → 逐帧 FK 烘焙 → 标准 glTF 2.0（单文件，data URI 缓冲）→ out_gltf_path。
// 导出前内存自检（重导入姿态误差 ≤ 1e-4）；自检不过不落盘。
// layers_path 为空串或 nullptr = 不分层。fps ∈ (0, 240]。
// 返回 1 = 成功且自检通过。report_json（容量 report_capacity，截断安全）写入 JSON
// 结构化报告（字段见 Engine/Animation/AnimGltf.h gltf_check_report_to_json）。
EDITOR_INTERFACE std::uint32_t AnimExportBakedGltf(const char* skeleton_path, const char* anims_path,
	std::uint32_t clip_index, const char* layers_path, float fps, const char* out_gltf_path,
	char* report_json, std::uint32_t report_capacity);

// ---- S4-B4.1：烘焙导出 v2（只增不改）----
// 同 AnimExportBakedGltf，额外接受 rig_path（.prig.json，RigProfile；nullptr/空串 = 无 IK 求解器）。
// .panim.json 可为 schemaVersion=2：kind=ik 层（chain 名引用 rig 的 ikChains）与顶层 crossfade。
// IK 层缺 rig → 返回 0 并在报告 code=gltf_err_input。
EDITOR_INTERFACE std::uint32_t AnimExportBakedGltfEx(const char* skeleton_path, const char* anims_path,
	std::uint32_t clip_index, const char* layers_path, const char* rig_path, float fps, const char* out_gltf_path,
	char* report_json, std::uint32_t report_capacity);

// 重导入对账（只读）：解析 glTF，输出缺失/多余节点与图层修复表（A02）。
// 返回 1 = 无缺失节点、无图层修复项且结构可解析。report_json 同上。
// 运动学自检（S4-B4.3，A02）：与 AnimExportBakedGltfEx 同输入烘焙后检测穿地 / 限位超限 / 抽搐。
// 阈值显式传入（ABI 只增不改）。返回 1 = 输入有效且无违例；0 = 有违例或输入错误。
// report_json 为结构化 JSON（字段契约见 Engine/Animation/AnimKinematics.h），总是写入。
EDITOR_INTERFACE std::uint32_t AnimValidateBakedKinematics(const char* skeleton_path, const char* anims_path,
	std::uint32_t clip_index, const char* layers_path, const char* rig_path, float fps,
	float ground_y, float limit_tolerance_deg, float max_angular_speed_deg_s,
	char* report_json, std::uint32_t report_capacity);

EDITOR_INTERFACE std::uint32_t AnimReimportCheck(const char* skeleton_path, const char* layers_path,
	const char* gltf_path, char* report_json, std::uint32_t report_capacity);

// ---- S4-B4.6：整数步事件时钟接线（只增不改）----
// 绑定实体动画事件列表（time 单位秒，name UTF-8，最多 63 字节）。
EDITOR_INTERFACE std::uint32_t SetEntityAnimationEvents(std::uint64_t entity_id,
	const float* times, const char* const* names, std::uint32_t count);

// 读取最近一次 PipelineTick/TickAnimationPlayers 触发的事件。
// out_names_buf 写入以 '\n' 分隔的触发事件名（'\0' 结尾）；返回本步触发总数。
EDITOR_INTERFACE std::uint32_t ReadEntityAnimationTriggeredEvents(std::uint64_t entity_id,
	float* out_times, std::uint32_t max_events, char* out_names_buf, std::uint32_t names_buf_cap);

// Link an editor render proxy to the AnimationPlayer on its source entity.
EDITOR_INTERFACE std::uint32_t SetRenderMeshAnimationSource(std::uint64_t mesh_entity, std::uint64_t source_entity);

} // extern "C"
