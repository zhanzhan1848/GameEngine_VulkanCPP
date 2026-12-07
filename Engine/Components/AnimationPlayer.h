#pragma once

#include "ComponentsCommon.h"
#include "../EngineAPI/AnimationPlayerComponent.h"

// character-animation S1：实体动画播放组件（骨架 + clip 引用与播放状态）。
// 求值共用 Engine/Animation 的确定性 FK（编辑器预览 / Player / --headless 同一
// 代码路径）；tick 由宿主固定逻辑步驱动（RuntimeClock::StepSeconds）。
//
// skeleton_id / clip_id 为 content 资源 id（asset_type::skeleton / animation，
// 经 EngineDLL AnimationAPI 或 create_resource 创建）。clip_index 指向动画
// 容器内的第 N 个 clip。

namespace primal::animation_player
{
	struct init_info
	{
		u64						skeleton_id{ 0 };
		u64						clip_id{ 0 };
		u32						clip_index{ 0 };
		f32						speed{ 1.f };
		f32						time{ 0.f };
		u32						playing{ 1 };
		u32						loop{ 1 };
	};

	// 组件生命周期（与 Collider/RigidBody 同款：entity-index 平行数组）。
	component create(init_info info, game_entity::entity entity);
	void remove(component c);
	bool exists(game_entity::entity_id id);

	// 状态读写（EngineDLL AnimationAPI 的落点）。
	bool set_state(component c, f32 time, f32 speed, u32 playing, u32 loop);
	bool read_state(component c, f32* out_time, f32* out_speed, u32* out_playing, u32* out_loop);
	bool set_references(component c, u64 skeleton_id, u64 clip_id, u32 clip_index);
	bool read_references(component c, u64* out_skeleton_id, u64* out_clip_id, u32* out_clip_index);

	// 求值：把实体当前相位的蒙皮矩阵写入 out（joint_count*16 列主序）。
	// 返回 joint_count（实体无组件/资源缺失返回 0）。time 由调用方给（tick 后
	// 的相位）——保持求值纯函数化，跨帧率可复现。
	u32 evaluate(component c, f32 time, f32* out_matrices, u32 capacity_f32);

	// 所有活动播放器推进一个逻辑步（time += step*speed；循环相位在求值端 wrap）。
	// 返回活动组件数。宿主（Player PipelineTick / 编辑器预览）每步调用一次。
	u32 tick(f32 step_seconds);

	// 蒙皮矩阵缓存（最近一次 tick/evaluate 的结果；GPU Compute Skinning 上传源）。
	// 返回矩阵 f32 数量（joints*16），无组件返回 0。
	u32 cached_matrices(component c, const f32** out_matrices);
} // namespace primal::animation_player
