#pragma once

#include "CommonHeaders.h"
#include "AnimationRuntime.h"

#include <string>
#include <vector>

// character-animation S3-T3.1：.panim.json 非破坏性分层（Base + Override / Additive
// + 骨骼遮罩 Mask）、Crossfade 混合与确定性动画事件触发。
//
// 纯函数确定性求值：输入/输出局部姿态缓冲均为 joints*10 f32（T3 R4 S3），
// 与 AnimationRuntime::evaluate_fk_locals / compute_skinning_from_locals 共用布局。

namespace primal::animation
{
	enum class anim_layer_mode : u32
	{
		override_mode = 0,
		additive_mode = 1,
	};

	struct anim_event
	{
		f32		time{ 0.f };			// 秒
		char	name[64]{};
	};

	struct anim_layer_entry
	{
		char				name[64]{};
		u32					clip_index{ 0 };
		anim_layer_mode		mode{ anim_layer_mode::override_mode };
		f32					weight{ 1.f };			// [0, 1]
		// 关节遮罩权重（空 = 全部关节 1.0；非空时长度 = skeleton.joints.size()）。
		std::vector<f32>	joint_mask;
	};

	struct anim_layer_doc
	{
		u32								schema_version{ 1 };
		u32								base_clip_index{ 0 };
		std::vector<anim_layer_entry>	layers;
		std::vector<anim_event>			events;
	};

	struct anim_layer_parse_error
	{
		u32		code{ 0 };				// 0 = ok
		char	message[256]{};
	};

	constexpr u32 panim_error_ok{ 0 };
	constexpr u32 panim_error_parse{ 1 };
	constexpr u32 panim_error_schema{ 2 };
	constexpr u32 panim_error_joint_unknown{ 3 };
	constexpr u32 panim_error_mode_unknown{ 4 };

	// 解析 .panim.json（schemaVersion=1）。skeleton 用于将 mask 中的关节名解析为关节序。
	// 失败时 error.code != 0 且 out 保持不变。
	bool parse_anim_layer_doc(const char* json_text, u64 size,
		const skeleton_data& skeleton, anim_layer_doc& out,
		anim_layer_parse_error& error);

	// Override 分层混合：out = lerp/slerp(base, layer, clamp(weight * mask[j], 0, 1))。
	// mask 可为 nullptr（等价全 1.0）；out_locals 可与 base_locals 别名。
	void blend_locals_override(const skeleton_data& skeleton,
		const f32* base_locals, const f32* layer_locals,
		f32 weight, const f32* mask, f32* out_locals);

	// Additive 分层混合：在 base 上叠加 (layer - ref) * w。
	// ref_locals 可为 nullptr（默认取 skeleton bind pose）。
	void blend_locals_additive(const skeleton_data& skeleton,
		const f32* base_locals, const f32* ref_locals, const f32* layer_locals,
		f32 weight, const f32* mask, f32* out_locals);

	// Crossfade 混合：采样 from_clip(from_time) 与 to_clip(to_time) 按 alpha ∈ [0,1] 混合。
	void evaluate_crossfade_locals(const skeleton_data& skeleton,
		const clip_data& from_clip, f32 from_time,
		const clip_data& to_clip, f32 to_time,
		f32 alpha, f32* out_locals);

	// 确定性事件收集：收集落在逻辑步窗口 [prev_time, curr_time) 内的事件下标。
	// 支持 loop=true 时的跨尾回绕；保证同一逻辑步内每个事件最多触发一次。
	void collect_triggered_events(const std::vector<anim_event>& events,
		f32 prev_time, f32 curr_time, f32 duration, bool loop,
		std::vector<u32>& out_indices);
} // namespace primal::animation
