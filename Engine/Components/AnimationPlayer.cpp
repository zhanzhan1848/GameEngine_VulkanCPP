#include "AnimationPlayer.h"
#include "Entity.h"
#include "../Animation/AnimationRuntime.h"

#include <mutex>
#include <unordered_map>

namespace primal::animation_player
{
	namespace
	{
		struct state
		{
			u64		skeleton_id{ 0 };
			u64		clip_id{ 0 };
			u32		clip_index{ 0 };
			f32		speed{ 1.f };
			f32		time{ 0.f };
			u32		playing{ 1 };
			u32		loop{ 1 };
			std::vector<f32> matrices;		// 最近一次求值（joints*16 列主序）
			u32		joint_count{ 0 };
		};

		std::mutex& state_mutex()
		{
			static std::mutex m;
			return m;
		}

		// entity index → 组件状态（与 Collider 的平行数组不同：动画组件数量少，
		// 用 entity_id → state 的 map 更简单，且支持 remove 后重建）
		std::unordered_map<u64, state>& states()
		{
			static std::unordered_map<u64, state> map;
			return map;
		}

		state* find(u64 entity_id)
		{
			auto it{ states().find(entity_id) };
			return it != states().end() ? &it->second : nullptr;
		}
	} // anonymous namespace

	component create(init_info info, game_entity::entity entity)
	{
		assert(entity.is_valid());
		const u64 key{ static_cast<u64>(static_cast<id::id_type>(entity.get_id())) };
		{
			const std::lock_guard lock{ state_mutex() };
			state s{};
			s.skeleton_id = info.skeleton_id;
			s.clip_id = info.clip_id;
			s.clip_index = info.clip_index;
			s.speed = info.speed;
			s.time = info.time;
			s.playing = info.playing;
			s.loop = info.loop;
			states()[key] = std::move(s);
		}
		return component{ animation_player_component_id{ entity.get_id() } };
	}

	void remove(component c)
	{
		assert(c.is_valid());
		const std::lock_guard lock{ state_mutex() };
		states().erase(static_cast<u64>(static_cast<id::id_type>(c.get_id())));
	}

	bool exists(game_entity::entity_id id)
	{
		const std::lock_guard lock{ state_mutex() };
		return find(static_cast<u64>(static_cast<id::id_type>(id))) != nullptr;
	}

	bool set_state(component c, f32 time, f32 speed, u32 playing, u32 loop)
	{
		const std::lock_guard lock{ state_mutex() };
		state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s) return false;
		s->time = time;
		s->speed = speed;
		s->playing = playing;
		s->loop = loop;
		return true;
	}

	bool read_state(component c, f32* out_time, f32* out_speed, u32* out_playing, u32* out_loop)
	{
		const std::lock_guard lock{ state_mutex() };
		const state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s) return false;
		if (out_time) *out_time = s->time;
		if (out_speed) *out_speed = s->speed;
		if (out_playing) *out_playing = s->playing;
		if (out_loop) *out_loop = s->loop;
		return true;
	}

	bool set_references(component c, u64 skeleton_id, u64 clip_id, u32 clip_index)
	{
		const std::lock_guard lock{ state_mutex() };
		state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s) return false;
		s->skeleton_id = skeleton_id;
		s->clip_id = clip_id;
		s->clip_index = clip_index;
		return true;
	}

	bool read_references(component c, u64* out_skeleton_id, u64* out_clip_id, u32* out_clip_index)
	{
		const std::lock_guard lock{ state_mutex() };
		const state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s) return false;
		if (out_skeleton_id) *out_skeleton_id = s->skeleton_id;
		if (out_clip_id) *out_clip_id = s->clip_id;
		if (out_clip_index) *out_clip_index = s->clip_index;
		return true;
	}

	u32 evaluate(component c, f32 time, f32* out_matrices, u32 capacity_f32)
	{
		const std::lock_guard lock{ state_mutex() };
		state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s || !out_matrices) return 0;

		const animation::skeleton_data* skeleton{ animation::get_skeleton((id::id_type)s->skeleton_id) };
		const animation::clip_data* clip{ animation::get_clip((id::id_type)s->clip_id, s->clip_index) };
		if (!skeleton || !clip) return 0;

		const u32 joint_count{ (u32)skeleton->joints.size() };
		if (capacity_f32 < joint_count * 16) return 0;

		f32 phase{ time };
		if (s->loop) phase = wrap_time(*clip, phase);

		evaluate_skinning_matrices(*skeleton, *clip, phase, out_matrices);
		s->matrices.assign(out_matrices, out_matrices + (size_t)joint_count * 16);
		s->joint_count = joint_count;
		return joint_count;
	}

	u32 tick(f32 step_seconds)
	{
		const std::lock_guard lock{ state_mutex() };
		u32 active{ 0 };
		for (auto& kv : states())
		{
			state& s{ kv.second };
			if (s.playing)
			{
				s.time += step_seconds * s.speed;
				++active;
			}
		}
		return active;
	}

	u32 cached_matrices(component c, const f32** out_matrices)
	{
		const std::lock_guard lock{ state_mutex() };
		const state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s || !out_matrices) return 0;
		*out_matrices = s->matrices.data();
		return (u32)s->matrices.size();
	}
} // namespace primal::animation_player

// EngineAPI component 类的方法实现（委托到 namespace 自由函数）
namespace primal::animation_player
{
	bool component::set_state(f32 time, f32 speed, u32 playing, u32 loop)
	{
		return primal::animation_player::set_state(*this, time, speed, playing, loop);
	}

	bool component::read_state(f32* out_time, f32* out_speed, u32* out_playing, u32* out_loop) const
	{
		// const 语义：read 走同一路径（状态锁内只读）
		return primal::animation_player::read_state(const_cast<component&>(*this), out_time, out_speed, out_playing, out_loop);
	}

	bool component::set_references(u64 skeleton_id, u64 clip_id, u32 clip_index)
	{
		return primal::animation_player::set_references(*this, skeleton_id, clip_id, clip_index);
	}

	bool component::read_references(u64* out_skeleton_id, u64* out_clip_id, u32* out_clip_index) const
	{
		return primal::animation_player::read_references(const_cast<component&>(*this), out_skeleton_id, out_clip_id, out_clip_index);
	}

	u32 component::cached_matrices(const f32** out_matrices) const
	{
		return primal::animation_player::cached_matrices(const_cast<component&>(*this), out_matrices);
	}
} // namespace primal::animation_player
