#pragma once

// character-animation 测试共享夹具：PRIMALSKEL1 / PNS1 blob 的最小独立
// 写出器（TestAnimationRuntime 与 TestIK 的刚体写回用例复用同一
// (skeleton, clip) 夹具——跨 TU 逐字节一致的 blob 本身就是确定性锚）。
//
// 刻意不依赖 ContentTools（离线工具不进引擎测试）；语义与 ContentTools
// 测试夹具同模型但代码独立。

#include "CommonHeaders.h"

#include <cmath>
#include <cstring>
#include <vector>

namespace skeletal_test
{
	constexpr double kPi{ 3.14159265358979323846 };
	constexpr u32 kJointCount{ 2 };
	constexpr u32 kVertexCount{ 12 };

	// ---- blob 写出（独立于 ContentTools 实现；同 PRIMALSKEL1/PNS1 契约）----
	inline void wr_u32(std::vector<u8>& v, u32 x)
	{
		v.insert(v.end(), { (u8)(x & 0xFF), (u8)((x >> 8) & 0xFF), (u8)((x >> 16) & 0xFF), (u8)((x >> 24) & 0xFF) });
	}
	inline void wr_f32(std::vector<u8>& v, f32 x)
	{
		u32 b;
		memcpy(&b, &x, 4);
		wr_u32(v, b);
	}
	inline void wr_u16(std::vector<u8>& v, u16 x)
	{
		v.insert(v.end(), { (u8)(x & 0xFF), (u8)((x >> 8) & 0xFF) });
	}
	inline void wr_name(std::vector<u8>& v, const char* s)
	{
		v.insert(v.end(), s, s + strlen(s) + 1);
		while (v.size() % 4) v.emplace_back(0);
	}

	// 2 关节：root 原点 identity；tip T(1,0,0)；IBM 同 ContentTools 夹具。
	inline std::vector<u8> build_skeleton_blob()
	{
		std::vector<u8> out;
		wr_u32(out, 0x314C4B53);
		wr_u32(out, 1);
		wr_u32(out, kJointCount);
		std::vector<u8> names;
		const u32 off_root{ (u32)names.size() };
		names.insert(names.end(), "joint_root", "joint_root" + strlen("joint_root") + 1);
		const u32 off_tip{ (u32)names.size() };
		names.insert(names.end(), "joint_tip", "joint_tip" + strlen("joint_tip") + 1);
		const u32 off_mesh{ (u32)names.size() };
		names.insert(names.end(), "bar", "bar" + strlen("bar") + 1);
		while (names.size() % 4) names.emplace_back(0);
		wr_u32(out, (u32)names.size());
		out.insert(out.end(), names.begin(), names.end());

		// joint records（112 B each）
		auto joint_record = [&](u32 name_off, u32 parent, f32 tx, f32 ty, f32 tz)
		{
			wr_u32(out, name_off);
			wr_u32(out, parent);
			wr_f32(out, tx); wr_f32(out, ty); wr_f32(out, tz);
			wr_f32(out, 0.f); wr_f32(out, 0.f); wr_f32(out, 0.f); wr_f32(out, 1.f);
			wr_f32(out, 1.f); wr_f32(out, 1.f); wr_f32(out, 1.f);
			// IBM
			f32 ibm[16]{};
			ibm[0] = ibm[5] = ibm[10] = ibm[15] = 1.f;
			ibm[12] = -tx; ibm[13] = -ty; ibm[14] = -tz;	// 平移取负（bind 仅平移）
			for (u32 c{ 0 }; c < 16; ++c) wr_f32(out, ibm[c]);
		};
		joint_record(off_root, 0xFFFFFFFFu, 0.f, 0.f, 0.f);
		joint_record(off_tip, 0, 1.f, 0.f, 0.f);

		wr_u32(out, 1);		// skins
		wr_u32(out, off_mesh);
		wr_u32(out, kVertexCount);
		for (u32 v{ 0 }; v < kVertexCount; ++v)
		{
			// 夹具权重：槽序 = 源顶点序 × 2 行（v % 6 = 源顶点）；
			// 源 0-1 → root:1、2-3 → 0.5/0.5、4-5 → tip:1（两行同构）
			const u32 src{ v % 6 };
			const f32 wr{ (src < 2) ? 1.f : (src < 4 ? 0.5f : 0.f) };
			const f32 wt{ (src >= 4) ? 1.f : (src >= 2 ? 0.5f : 0.f) };
			wr_u16(out, 0); wr_u16(out, 1); wr_u16(out, 0); wr_u16(out, 0);
			wr_f32(out, wr); wr_f32(out, wt); wr_f32(out, 0.f); wr_f32(out, 0.f);
		}
		return out;
	}

	// "flap" clip：root Rz 0→90→0、tip Rz 0→-90→0，linear @0/1/2s。
	inline std::vector<u8> build_animations_blob()
	{
		const double k45{ kPi / 4.0 };
		std::vector<u8> out;
		wr_u32(out, 0x31534E50);
		wr_u32(out, 1);
		wr_u32(out, 1);
		const u32 offsets_pos{ (u32)out.size() };
		wr_u32(out, 0);
		const u32 clip_offset{ (u32)out.size() };
		{
			u8* slot{ out.data() + offsets_pos };
			memcpy(slot, &clip_offset, 4);
		}
		wr_u32(out, 0x314D4150);
		wr_u32(out, 1);
		wr_u32(out, 4);
		out.insert(out.end(), "flap", "flap" + strlen("flap"));
		while (out.size() % 4) out.emplace_back(0);
		wr_f32(out, 2.f);
		wr_u32(out, 2);		// 2 tracks
		auto track = [&](u32 joint, f32 z1)
		{
			wr_u32(out, joint);
			wr_u32(out, 1);	// rotation
			wr_u32(out, 1);	// linear
			wr_u32(out, 3);	// keys
			wr_f32(out, 0.f); wr_f32(out, 1.f); wr_f32(out, 2.f);
			wr_f32(out, 0.f); wr_f32(out, 0.f); wr_f32(out, 0.f); wr_f32(out, 1.f);
			wr_f32(out, 0.f); wr_f32(out, 0.f); wr_f32(out, (f32)z1); wr_f32(out, (f32)std::cos(k45));
			wr_f32(out, 0.f); wr_f32(out, 0.f); wr_f32(out, 0.f); wr_f32(out, 1.f);
		};
		track(0, std::sin(k45));
		track(1, -std::sin(k45));
		return out;
	}
} // namespace skeletal_test
