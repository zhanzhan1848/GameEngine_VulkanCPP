// SkeletalFixtures: character-animation S1 双格式测试共享夹具。
//
// 规范模型（冻结，A01 用）：2 关节 + 6 顶点皮条。
//   joint_root  — 原点，identity
//   joint_tip   — joint_root 子关节，local translation (1,0,0)
//   顶点（世界=bind 空间，mesh 节点 identity）：
//     v0 (0,-0.1,0)  w=(root:1)
//     v1 (0, 0.1,0)  w=(root:1)
//     v4 (1,-0.1,0)  w=(root:0.5, tip:0.5)
//     v5 (1, 0.1,0)  w=(root:0.5, tip:0.5)
//     v2 (2,-0.1,0)  w=(tip:1)
//     v3 (2, 0.1,0)  w=(tip:1)
//   三角形：(0,1,4)(1,5,4)(4,5,2)(5,3,2)，法线 +Z，无 UV，无材质。
//   动画 "flap"（0..2s，linear）：
//     root Rz: 0° → 90° (t=1) → 0°；tip Rz: 0° → -90° (t=1) → 0°
//
// 解析参考求值器独立于引擎/导入器实现（直接 TRS 数学），作为跨实现 oracle。
#pragma once

#include "Geometry.h"

#include <cmath>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace skeletal_fixtures
{
	constexpr double kPi{ 3.14159265358979323846 };
	constexpr size_t kVertexCount{ 6 };
	constexpr size_t kIndexCount{ 12 };

	struct reference_vertex
	{
		double p[3];
		double weights[2];   // {root, tip}（其余两槽 0）
	};

	inline const reference_vertex* reference_vertices()
	{
		static const reference_vertex kVerts[kVertexCount] = {
			{ { 0.0, -0.1, 0.0 }, { 1.0, 0.0 } },   // v0
			{ { 0.0,  0.1, 0.0 }, { 1.0, 0.0 } },   // v1
			{ { 1.0, -0.1, 0.0 }, { 0.5, 0.5 } },   // v4 槽位 2
			{ { 1.0,  0.1, 0.0 }, { 0.5, 0.5 } },   // v5 槽位 3
			{ { 2.0, -0.1, 0.0 }, { 0.0, 1.0 } },   // v2 槽位 4
			{ { 2.0,  0.1, 0.0 }, { 0.0, 1.0 } },   // v3 槽位 5
		};
		return kVerts;
	}

	inline const uint16_t* reference_indices()
	{
		static const uint16_t kIndices[kIndexCount] = { 0, 1, 2, 1, 3, 2, 2, 3, 4, 3, 5, 4 };
		return kIndices;
	}

	// ---- 独立 4x4（行=低 4 元素为列主序 m[col*4+row]）----
	struct rmat
	{
		double m[16]{};
		static rmat identity()
		{
			rmat r{};
			r.m[0] = r.m[5] = r.m[10] = r.m[15] = 1.0;
			return r;
		}
	};

	inline rmat mul(const rmat& a, const rmat& b)
	{
		rmat o{};
		for (uint32_t c{ 0 }; c < 4; ++c)
			for (uint32_t r{ 0 }; r < 4; ++r)
			{
				double s{ 0.0 };
				for (uint32_t k{ 0 }; k < 4; ++k) s += a.m[k * 4 + r] * b.m[c * 4 + k];
				o.m[c * 4 + r] = s;
			}
		return o;
	}

	inline rmat rz_deg(double deg)
	{
		const double a{ deg * kPi / 180.0 };
		rmat r{ rmat::identity() };
		r.m[0] = std::cos(a);  r.m[4] = -std::sin(a);
		r.m[1] = std::sin(a);  r.m[5] = std::cos(a);
		return r;
	}

	inline rmat translation(double x, double y, double z)
	{
		rmat r{ rmat::identity() };
		r.m[12] = x; r.m[13] = y; r.m[14] = z;
		return r;
	}

	inline void apply(const rmat& t, double p[3])
	{
		const double x{ p[0] }, y{ p[1] }, z{ p[2] };
		p[0] = t.m[0] * x + t.m[4] * y + t.m[8] * z + t.m[12];
		p[1] = t.m[1] * x + t.m[5] * y + t.m[9] * z + t.m[13];
		p[2] = t.m[2] * x + t.m[6] * y + t.m[10] * z + t.m[14];
	}

	// bind 全局：root=I；tip=T(1,0,0)
	inline rmat bind_global(uint32_t joint)
	{
		return joint == 0 ? rmat::identity() : translation(1.0, 0.0, 0.0);
	}

	inline rmat inverse_bind(uint32_t joint)
	{
		// bind 只有平移，逆 = 平移负值（root = I）
		return joint == 0 ? rmat::identity() : translation(-1.0, 0.0, 0.0);
	}

	// 姿态全局（t 秒）：root local = Rz(a)；tip local = T(1,0,0)·Rz(-a)，
	// a 由 linear 关键帧插值（0→90→0）。
	inline double flap_angle_deg(double t)
	{
		if (t <= 1.0) return 90.0 * t;
		return 90.0 * (2.0 - t);	// t∈(1,2] 线性回 0
	}

	inline rmat pose_global(uint32_t joint, double t)
	{
		const double a{ flap_angle_deg(t) };
		const rmat root{ rz_deg(a) };
		if (joint == 0) return root;
		return mul(root, mul(translation(1.0, 0.0, 0.0), rz_deg(-a)));
	}

	// 解析蒙皮位置（线性混合，双关节）
	inline void skinned_position(size_t vertex, double t, double out[3])
	{
		const reference_vertex& v{ reference_vertices()[vertex] };
		double acc[3]{ 0.0, 0.0, 0.0 };
		for (uint32_t j{ 0 }; j < 2; ++j)
		{
			if (v.weights[j] == 0.0) continue;
			double p[3]{ v.p[0], v.p[1], v.p[2] };
			const rmat skinning{ mul(pose_global(j, t), inverse_bind(j)) };
			apply(skinning, p);
			acc[0] += v.weights[j] * p[0];
			acc[1] += v.weights[j] * p[1];
			acc[2] += v.weights[j] * p[2];
		}
		out[0] = acc[0]; out[1] = acc[1]; out[2] = acc[2];
	}

	// ---- glTF 规范夹具（GLB 容器；0.7071067811865476 的 f32 精度四元数）----
	inline void append_u32(std::vector<uint8_t>& v, uint32_t x)
	{
		v.insert(v.end(), { (uint8_t)(x & 0xFF), (uint8_t)((x >> 8) & 0xFF),
			(uint8_t)((x >> 16) & 0xFF), (uint8_t)((x >> 24) & 0xFF) });
	}

	inline void append_aligned(std::vector<uint8_t>& v, const void* data, size_t size)
	{
		const uint8_t* p{ (const uint8_t*)data };
		v.insert(v.end(), p, p + size);
		while (v.size() % 4) v.emplace_back(0);
	}

	// 每顶点 4 槽关节/权重（JOINTS_0 / WEIGHTS_0 逐字节数据；槽序无关）。
	inline const uint16_t* reference_joints(size_t vertex)
	{
		static const uint16_t kJoints[kVertexCount][4] = {
			{ 0, 0, 0, 0 },   // v0 root:1
			{ 0, 0, 0, 0 },   // v1 root:1
			{ 0, 1, 0, 0 },   // v4 0.5/0.5
			{ 0, 1, 0, 0 },   // v5 0.5/0.5
			{ 1, 0, 0, 0 },   // v2 tip:1
			{ 1, 0, 0, 0 },   // v3 tip:1
		};
		return kJoints[vertex];
	}

	inline const float* reference_weights4(size_t vertex)
	{
		static const float kWeights[kVertexCount][4] = {
			{ 1.f, 0.f, 0.f, 0.f },
			{ 1.f, 0.f, 0.f, 0.f },
			{ 0.5f, 0.5f, 0.f, 0.f },
			{ 0.5f, 0.5f, 0.f, 0.f },
			{ 1.f, 0.f, 0.f, 0.f },
			{ 1.f, 0.f, 0.f, 0.f },
		};
		return kWeights[vertex];
	}

	// 生成规范模型的 .glb 字节。variant 参数供错误注入测试改写 JSON。
	inline std::vector<uint8_t> build_reference_glb(bool with_armature = false)
	{
		// ---- BIN chunk 内容 ----
		std::vector<uint8_t> bin;
		// positions (6 × VEC3 f32) @0
		for (size_t i{ 0 }; i < kVertexCount; ++i)
		{
			const reference_vertex& v{ reference_vertices()[i] };
			float p[3]{ (float)v.p[0], (float)v.p[1], (float)v.p[2] };
			append_aligned(bin, p, 12);
		}
		// normals (6 × VEC3 f32, +Z) @72
		for (size_t i{ 0 }; i < kVertexCount; ++i)
		{
			float n[3]{ 0.f, 0.f, 1.f };
			append_aligned(bin, n, 12);
		}
		// joints (6 × VEC4 u16) @144
		for (size_t i{ 0 }; i < kVertexCount; ++i)
		{
			uint16_t j[4];
			for (uint32_t c{ 0 }; c < 4; ++c) j[c] = reference_joints(i)[c];
			append_aligned(bin, j, 8);
		}
		// weights (6 × VEC4 f32) @192
		for (size_t i{ 0 }; i < kVertexCount; ++i)
		{
			float w[4];
			for (uint32_t c{ 0 }; c < 4; ++c) w[c] = reference_weights4(i)[c];
			append_aligned(bin, w, 16);
		}
		// indices (12 × u16) @288
		{
			uint16_t idx[kIndexCount];
			for (size_t i{ 0 }; i < kIndexCount; ++i) idx[i] = reference_indices()[i];
			append_aligned(bin, idx, sizeof(idx));
		}
		// inverseBindMatrices (2 × MAT4 f32) @312 — 列主序
		for (uint32_t j{ 0 }; j < 2; ++j)
		{
			const rmat ibm{ inverse_bind(j) };
			float m[16];
			for (uint32_t c{ 0 }; c < 16; ++c) m[c] = (float)ibm.m[c];
			append_aligned(bin, m, 64);
		}
		// anim times (3 × SCALAR f32): 0,1,2 @440
		{
			float ts[3]{ 0.f, 1.f, 2.f };
			append_aligned(bin, ts, 12);
		}
		// anim values root (3 × VEC4 f32 quat xyzw): identity / 90°z / identity @452
		// anim values tip  (3 × VEC4 f32): identity / -90°z / identity @488
		const double k45{ kPi / 4.0 };
		const float kQuats[6][4]{
			{ 0.f, 0.f, 0.f, 1.f },
			{ 0.f, 0.f, (float)std::sin(k45), (float)std::cos(k45) },
			{ 0.f, 0.f, 0.f, 1.f },
			{ 0.f, 0.f, 0.f, 1.f },
			{ 0.f, 0.f, (float)-std::sin(k45), (float)std::cos(k45) },
			{ 0.f, 0.f, 0.f, 1.f } };
		append_aligned(bin, kQuats, sizeof(kQuats));
		// @536 总长 536

		std::string json{
			"{"
			"\"asset\": {\"version\": \"2.0\"},"
			"\"scene\": 0,"
			"\"scenes\": [{\"nodes\": [0, 2]}],"
			"\"nodes\": ["
			"{\"name\": \"joint_root\", \"children\": [1]},"
			"{\"name\": \"joint_tip\", \"translation\": [1.0, 0.0, 0.0]},"
			"{\"name\": \"bar\", \"mesh\": 0, \"skin\": 0}"
			"],"
			"\"skins\": [{\"joints\": [0, 1], \"inverseBindMatrices\": 4}],"
			"\"meshes\": [{\"name\": \"bar\", \"primitives\": [{"
			"\"attributes\": {\"POSITION\": 0, \"NORMAL\": 1, \"JOINTS_0\": 2, \"WEIGHTS_0\": 3},"
			"\"indices\": 5, \"mode\": 4}]}],"
			"\"animations\": [{\"name\": \"flap\", \"samplers\": ["
			"{\"input\": 6, \"output\": 7, \"interpolation\": \"LINEAR\"},"
			"{\"input\": 6, \"output\": 8, \"interpolation\": \"LINEAR\"}"
			"], \"channels\": ["
			"{\"sampler\": 0, \"target\": {\"node\": 0, \"path\": \"rotation\"}},"
			"{\"sampler\": 1, \"target\": {\"node\": 1, \"path\": \"rotation\"}}"
			"]}],"
			"\"buffers\": [{\"byteLength\": 548}],"
			"\"bufferViews\": ["
			"{\"buffer\": 0, \"byteOffset\": 0, \"byteLength\": 72},"
			"{\"buffer\": 0, \"byteOffset\": 72, \"byteLength\": 72},"
			"{\"buffer\": 0, \"byteOffset\": 144, \"byteLength\": 48},"
			"{\"buffer\": 0, \"byteOffset\": 192, \"byteLength\": 96},"
			"{\"buffer\": 0, \"byteOffset\": 288, \"byteLength\": 24},"
			"{\"buffer\": 0, \"byteOffset\": 312, \"byteLength\": 128},"
			"{\"buffer\": 0, \"byteOffset\": 440, \"byteLength\": 12},"
			"{\"buffer\": 0, \"byteOffset\": 452, \"byteLength\": 48},"
			"{\"buffer\": 0, \"byteOffset\": 500, \"byteLength\": 48}"
			"],"
			"\"accessors\": ["
			"{\"bufferView\": 0, \"componentType\": 5126, \"count\": 6, \"type\": \"VEC3\"},"
			"{\"bufferView\": 1, \"componentType\": 5126, \"count\": 6, \"type\": \"VEC3\"},"
			"{\"bufferView\": 2, \"componentType\": 5123, \"count\": 6, \"type\": \"VEC4\"},"
			"{\"bufferView\": 3, \"componentType\": 5126, \"count\": 6, \"type\": \"VEC4\"},"
			"{\"bufferView\": 5, \"componentType\": 5126, \"count\": 2, \"type\": \"MAT4\"},"
			"{\"bufferView\": 4, \"componentType\": 5123, \"count\": 12, \"type\": \"SCALAR\"},"
			"{\"bufferView\": 6, \"componentType\": 5126, \"count\": 3, \"type\": \"SCALAR\"},"
			"{\"bufferView\": 7, \"componentType\": 5126, \"count\": 3, \"type\": \"VEC4\"},"
			"{\"bufferView\": 8, \"componentType\": 5126, \"count\": 3, \"type\": \"VEC4\"}"
			"]"
			"}" };

		if (with_armature)
		{
			json.replace(json.find("[0, 2]"), sizeof("[0, 2]") - 1, "[3]");
			const std::string mesh_node{ "{\"name\": \"bar\", \"mesh\": 0, \"skin\": 0}" };
			json.replace(json.find(mesh_node), mesh_node.size(),
				"{\"name\": \"bar\", \"mesh\": 0, \"skin\": 0, \"translation\": [12, 0, 0]},"
				"{\"name\": \"armature\", \"children\": [0, 2], \"scale\": [0.01, 0.01, 0.01]}");
			// Activate an animation channel on the unweighted armature as well.
			const std::string channel_end{ "]}],\"buffers\"" };
			json.replace(json.find(channel_end), channel_end.size(),
				",{\"sampler\": 0, \"target\": {\"node\": 3, \"path\": \"rotation\"}}]}],\"buffers\"");
		}

		std::vector<uint8_t> out;
		append_u32(out, 0x46546C67);            // 'glTF'
		append_u32(out, 2);
		const uint32_t json_padded{ (uint32_t)((json.size() + 3) & ~size_t(3)) };
		append_u32(out, (uint32_t)(12 + 8 + json_padded + 8 + bin.size()));
		append_u32(out, (uint32_t)json.size());
		append_u32(out, 0x4E4F534A);            // 'JSON'
		append_aligned(out, json.data(), json.size());
		append_u32(out, (uint32_t)bin.size());
		append_u32(out, 0x004E4942);            // 'BIN\0'
		out.insert(out.end(), bin.begin(), bin.end());
		return out;
	}

	// ---- blob 读取辅助（测试内最小实现）----
	struct blob_reader
	{
		const uint8_t* data{};
		size_t size{};
		size_t pos{};

		uint32_t u32()
		{
			uint32_t v;
			std::memcpy(&v, data + pos, 4);
			pos += 4;
			return v;
		}
		float f32()
		{
			float v;
			std::memcpy(&v, data + pos, 4);
			pos += 4;
			return v;
		}
		uint16_t u16()
		{
			uint16_t v;
			std::memcpy(&v, data + pos, 2);
			pos += 2;
			return v;
		}
		};


	// 解析 PRIMALSKEL1 → 关节数组 {name_offset,parent,t,q,s,ibm}
	struct parsed_joint
	{
		uint32_t name_offset;
		uint32_t parent;
		float t[3];
		float q[4];
		float s[3];
		float ibm[16];
	};

	inline bool parse_skeleton_blob(const uint8_t* data, size_t size,
		std::vector<parsed_joint>& joints, std::vector<std::string>& names,
		size_t& skin_vertex_count)
	{
		blob_reader r{ data, size };
		if (r.u32() != 0x314C4B53 || r.u32() != 1) return false;
		const uint32_t joint_count{ r.u32() };
		const uint32_t name_table_size{ r.u32() };
		const uint8_t* name_table{ data + r.pos };
		r.pos += name_table_size;
		joints.resize(joint_count);
		for (uint32_t j{ 0 }; j < joint_count; ++j)
		{
			parsed_joint& pj{ joints[j] };
			pj.name_offset = r.u32();
			pj.parent = r.u32();
			for (float& c : pj.t) c = r.f32();
			for (float& c : pj.q) c = r.f32();
			for (float& c : pj.s) c = r.f32();
			for (float& c : pj.ibm) c = r.f32();
			names.emplace_back((const char*)(name_table + pj.name_offset));
		}
		const uint32_t skin_count{ r.u32() };
		if (skin_count != 1) return false;
		(void)r.u32();	// mesh_name_offset
		skin_vertex_count = r.u32();
		return true;
	}
} // namespace skeletal_fixtures
