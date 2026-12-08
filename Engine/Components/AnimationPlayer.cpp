#include "AnimationPlayer.h"
#include "Entity.h"
#include "../Animation/AnimationRuntime.h"
#include "../Animation/RigProfile.h"
#include "../Animation/IK.h"
#include "Transform.h"

#include <cmath>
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
			// 刚体层级写回（S2-T2.1）：关节序 → 绑定实体 id
			std::vector<std::pair<u32, u64>> joint_entities;
			// IK 叠算（S2-T2.1）：RigProfile 资源 + 链目标
			u64		rig_id{ 0 };
			struct ik_goal
			{
				u32		chain_index{ 0 };
				f32		target[3]{};
				f32		pole[3]{ 0.f, 1.f, 0.f };
				f32		weight{ 1.f };
				u32		active{ 1 };
			};
			std::vector<ik_goal>	ik_goals;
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

	bool bind_joint_entity(component c, u32 joint_index, u64 entity_id)
	{
		const std::lock_guard lock{ state_mutex() };
		state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s) return false;
		for (auto& kv : s->joint_entities)
		{
			if (kv.first == joint_index) { kv.second = entity_id; return true; }
		}
		s->joint_entities.emplace_back(joint_index, entity_id);
		return true;
	}

	u32 joint_entity_count(component c)
	{
		const std::lock_guard lock{ state_mutex() };
		state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		return s ? (u32)s->joint_entities.size() : 0;
	}

	u32 evaluate_and_writeback(component c, f32 time)
	{
		const std::lock_guard lock{ state_mutex() };
		state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s) return 0;

		const animation::skeleton_data* skeleton{ animation::get_skeleton((id::id_type)s->skeleton_id) };
		const animation::clip_data* clip{ animation::get_clip((id::id_type)s->clip_id, s->clip_index) };
		if (!skeleton || !clip) return 0;

		const u32 joint_count{ (u32)skeleton->joints.size() };
		if (s->matrices.size() < (size_t)joint_count * 16) s->matrices.resize((size_t)joint_count * 16);

		f32 phase{ s->loop ? wrap_time(*clip, time) : time };
		animation::evaluate_skinning_matrices(*skeleton, *clip, phase, s->matrices.data());
		s->joint_count = joint_count;

		// 关节局部 TRS 提取：全局 = 父全局 · 局部（列主序），父全局可逆时
		// 局部 = 父全局⁻¹ · 关节全局。Transform::update_local 写入实体局部。
		u32 written{ 0 };
		std::vector<f32> globals((size_t)joint_count * 16);
		animation::evaluate_joint_globals(*skeleton, *clip, phase, globals.data());

		for (const auto& kv : s->joint_entities)
		{
			const u32 j{ kv.first };
			if (j >= joint_count) continue;
			// 无 Transform 组件的实体不参与写回（组件位是事实源；transform
			// 数组按实体索引存放，缺失时直接下标会越界）
			if (!game_entity::has_component_bit(game_entity::entity_id{ (id::id_type)kv.second },
				(u8)component_bit::Transform)) continue;
			// 关节全局 → 实体世界 TRS（实体的 InheritParentTransform 链已与
			// 骨架父链同构——机械臂模板的装配约定）
			f32 const* g{ &globals[(size_t)j * 16] };
			transform::component tc{ transform::transform_id{ (id::id_type)kv.second } };
			if (!tc.is_valid()) continue;
			// 世界 TRS 分解（列主序）：平移 [12..14]，旋转由矩阵提取，缩放取列长
			math::v3 position{ g[12], g[13], g[14] };
			const f32 sx{ std::sqrt(g[0]*g[0] + g[1]*g[1] + g[2]*g[2]) };
			const f32 sy{ std::sqrt(g[4]*g[4] + g[5]*g[5] + g[6]*g[6]) };
			const f32 sz{ std::sqrt(g[8]*g[8] + g[9]*g[9] + g[10]*g[10]) };
			// 归一化旋转列（假设无非均匀剪切的骨架约定；保留缩放）
			f32 r00{ g[0]/sx }, r10{ g[1]/sx }, r20{ g[2]/sx };
			f32 r01{ g[4]/sy }, r11{ g[5]/sy }, r21{ g[6]/sy };
			f32 r02{ g[8]/sz }, r12{ g[9]/sz }, r22{ g[10]/sz };
			const f32 trace{ r00 + r11 + r22 };
			f32 q[4];
			if (trace > 0.f)
			{
				const f32 rr{ std::sqrt(trace + 1.f) * 2.f };
				q[0] = (r21 - r12) / rr; q[1] = (r02 - r20) / rr;
				q[2] = (r10 - r01) / rr; q[3] = 0.25f * rr;
			}
			else if (r00 > r11 && r00 > r22)
			{
				const f32 rr{ std::sqrt(1.f + r00 - r11 - r22) * 2.f };
				q[0] = 0.25f * rr; q[1] = (r01 + r10) / rr;
				q[2] = (r02 + r20) / rr; q[3] = (r21 - r12) / rr;
			}
			else if (r11 > r22)
			{
				const f32 rr{ std::sqrt(1.f + r11 - r00 - r22) * 2.f };
				q[0] = (r01 + r10) / rr; q[1] = 0.25f * rr;
				q[2] = (r12 + r21) / rr; q[3] = (r02 - r20) / rr;
			}
			else
			{
				const f32 rr{ std::sqrt(1.f + r22 - r00 - r11) * 2.f };
				q[0] = (r02 + r20) / rr; q[1] = (r12 + r21) / rr;
				q[2] = 0.25f * rr; q[3] = (r10 - r01) / rr;
			}
			const f32 qlen{ std::sqrt(q[0]*q[0] + q[1]*q[1] + q[2]*q[2] + q[3]*q[3]) };
			if (qlen > 1e-12f) { q[0]/=qlen; q[1]/=qlen; q[2]/=qlen; q[3]/=qlen; }

			transform::component_cache cache{};
			cache.id = tc.get_id();
			cache.position = position;
			cache.rotation = math::v4{ q[0], q[1], q[2], q[3] };
			cache.scale = math::v3{ sx, sy, sz };
			cache.flags = transform::component_flags::position
				| transform::component_flags::rotation
				| transform::component_flags::scale;
			transform::update_local(cache);
			++written;
		}
		return written;
	}

	bool set_rig_profile(component c, u64 rig_id)
	{
		const std::lock_guard lock{ state_mutex() };
		state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s) return false;
		s->rig_id = rig_id;
		return true;
	}

	bool set_ik_target(component c, u32 chain_index, const f32 target[3],
		const f32 pole[3], f32 weight, u32 active)
	{
		const std::lock_guard lock{ state_mutex() };
		state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s) return false;
		for (auto& g : s->ik_goals)
		{
			if (g.chain_index == chain_index)
			{
				memcpy(g.target, target, sizeof(f32) * 3);
				memcpy(g.pole, pole, sizeof(f32) * 3);
				g.weight = weight;
				g.active = active;
				return true;
			}
		}
		state::ik_goal g{};
		g.chain_index = chain_index;
		memcpy(g.target, target, sizeof(f32) * 3);
		memcpy(g.pole, pole, sizeof(f32) * 3);
		g.weight = weight;
		g.active = active;
		s->ik_goals.emplace_back(g);
		return true;
	}

	u32 ik_target_count(component c)
	{
		const std::lock_guard lock{ state_mutex() };
		state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		return s ? (u32)s->ik_goals.size() : 0;
	}

	u32 evaluate_with_ik(component c, f32 time)
	{
		const std::lock_guard lock{ state_mutex() };
		state* s{ find(static_cast<u64>(static_cast<id::id_type>(c.get_id()))) };
		if (!s) return 0;

		const animation::skeleton_data* skeleton{ animation::get_skeleton((id::id_type)s->skeleton_id) };
		const animation::clip_data* clip{ animation::get_clip((id::id_type)s->clip_id, s->clip_index) };
		const animation::rig_profile* rig{ s->rig_id ? animation::get_rig_profile((id::id_type)s->rig_id) : nullptr };
		if (!skeleton || !clip || !rig) return 0;

		const u32 joint_count{ (u32)skeleton->joints.size() };
		if (s->matrices.size() < (size_t)joint_count * 16) s->matrices.resize((size_t)joint_count * 16);
		std::vector<f32> locals((size_t)joint_count * 10);

		f32 phase{ s->loop ? animation::wrap_time(*clip, time) : time };
		animation::evaluate_fk_locals(*skeleton, *clip, phase, locals.data());

		for (const auto& goal : s->ik_goals)
		{
			if (!goal.active || goal.weight <= 0.f) continue;
			if (goal.chain_index >= rig->ik_chains.size()) continue;
			animation::ik_chain chain{};
			if (!animation::build_chain(*rig, goal.chain_index, chain)) continue;
			animation::ik_solve_input in{};
			in.skeleton = skeleton;
			in.locals = locals.data();
			in.chain = &chain;
			memcpy(in.target, goal.target, sizeof(in.target));
			memcpy(in.pole, goal.pole, sizeof(in.pole));
			in.weight = goal.weight;
			switch (chain.solver)
			{
			case 0: animation::solve_two_bone_ik(in); break;
			case 1: animation::solve_fabrik_ik(in); break;
			case 2: animation::solve_ccd_ik(in); break;
			}
		}

		animation::compute_skinning_from_locals(*skeleton, locals.data(), s->matrices.data());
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

	u32 evaluate_all_writebacks()
	{
		const std::lock_guard lock{ state_mutex() };
		u32 written{ 0 };
		for (auto& kv : states())
		{
			state& s{ kv.second };
			if (s.joint_entities.empty()) continue;
			const animation::skeleton_data* skeleton{ animation::get_skeleton((id::id_type)s.skeleton_id) };
			const animation::clip_data* clip{ animation::get_clip((id::id_type)s.clip_id, s.clip_index) };
			if (!skeleton || !clip) continue;
			const u32 joint_count{ (u32)skeleton->joints.size() };
			if (s.matrices.size() < (size_t)joint_count * 16) s.matrices.resize((size_t)joint_count * 16);
			std::vector<f32> locals((size_t)joint_count * 10);
			std::vector<f32> globals((size_t)joint_count * 16);
			f32 phase{ s.loop ? wrap_time(*clip, s.time) : s.time };
			animation::evaluate_fk_locals(*skeleton, *clip, phase, locals.data());
			animation::compute_globals_from_locals(*skeleton, locals.data(), globals.data());
			for (const auto& je : s.joint_entities)
			{
				if (je.first >= joint_count) continue;
				const f32* g{ &globals[(size_t)je.first * 16] };
				transform::component tc{ transform::transform_id{ (id::id_type)je.second } };
				if (!tc.is_valid()) continue;
				const f32 sx{ std::sqrt(g[0]*g[0] + g[1]*g[1] + g[2]*g[2]) };
				const f32 sy{ std::sqrt(g[4]*g[4] + g[5]*g[5] + g[6]*g[6]) };
				const f32 sz{ std::sqrt(g[8]*g[8] + g[9]*g[9] + g[10]*g[10]) };
				if (sx < 1e-12f || sy < 1e-12f || sz < 1e-12f) continue;
				f32 r00{ g[0]/sx }, r10{ g[1]/sx }, r20{ g[2]/sx };
				f32 r01{ g[4]/sy }, r11{ g[5]/sy }, r21{ g[6]/sy };
				f32 r02{ g[8]/sz }, r12{ g[9]/sz }, r22{ g[10]/sz };
				const f32 trace{ r00 + r11 + r22 };
				f32 q[4];
				if (trace > 0.f)
				{
					const f32 rr{ std::sqrt(trace + 1.f) * 2.f };
					q[0] = (r21 - r12) / rr; q[1] = (r02 - r20) / rr;
					q[2] = (r10 - r01) / rr; q[3] = 0.25f * rr;
				}
				else if (r00 > r11 && r00 > r22)
				{
					const f32 rr{ std::sqrt(1.f + r00 - r11 - r22) * 2.f };
					q[0] = 0.25f * rr; q[1] = (r01 + r10) / rr;
					q[2] = (r02 + r20) / rr; q[3] = (r21 - r12) / rr;
				}
				else if (r11 > r22)
				{
					const f32 rr{ std::sqrt(1.f + r11 - r00 - r22) * 2.f };
					q[0] = (r01 + r10) / rr; q[1] = 0.25f * rr;
					q[2] = (r12 + r21) / rr; q[3] = (r02 - r20) / rr;
				}
				else
				{
					const f32 rr{ std::sqrt(1.f + r22 - r00 - r11) * 2.f };
					q[0] = (r02 + r20) / rr; q[1] = (r12 + r21) / rr;
					q[2] = 0.25f * rr; q[3] = (r10 - r01) / rr;
				}
				const f32 qlen{ std::sqrt(q[0]*q[0] + q[1]*q[1] + q[2]*q[2] + q[3]*q[3]) };
				if (qlen > 1e-12f) { q[0]/=qlen; q[1]/=qlen; q[2]/=qlen; q[3]/=qlen; }
				transform::component_cache cache{};
				cache.id = transform::transform_id{ (id::id_type)je.second };
				cache.position = math::v3{ g[12], g[13], g[14] };
				cache.rotation = math::v4{ q[0], q[1], q[2], q[3] };
				cache.scale = math::v3{ sx, sy, sz };
				cache.flags = transform::component_flags::position
					| transform::component_flags::rotation
					| transform::component_flags::scale;
				transform::update_local(cache);
				++written;
			}
		}
		return written;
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

	bool component::set_rig_profile(u64 rig_id)
	{
		return primal::animation_player::set_rig_profile(*this, rig_id);
	}

	bool component::set_ik_target(u32 chain_index, const f32 target[3], const f32 pole[3],
		f32 weight, u32 active)
	{
		return primal::animation_player::set_ik_target(*this, chain_index, target, pole, weight, active);
	}

	u32 component::ik_target_count() const
	{
		return primal::animation_player::ik_target_count(const_cast<component&>(*this));
	}

	u32 component::evaluate_with_ik(f32 time)
	{
		return primal::animation_player::evaluate_with_ik(*this, time);
	}
} // namespace primal::animation_player
