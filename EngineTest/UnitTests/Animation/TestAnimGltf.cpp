// character-animation S3-T3.3：烘焙导出标准 glTF 2.0 + 重导入对账（跨平台 Headless 单测）。
//   A01：导出 → 重导入 姿态误差 ≤ 1e-4
//   A02：重导入改名节点 → 结构化失配/图层修复表，图层不被清零
#include "Animation/AnimGltf.h"

#include <cmath>
#include <cstring>
#include <iostream>
#include <string>
#include <vector>

namespace
{
	int g_failures = 0;

#define CHECK(cond, msg)                                                     \
	do {                                                                     \
		if (!(cond)) {                                                       \
			std::cerr << "CHECK FAILED: " << msg << " (line " << __LINE__    \
			          << ")\n";                                              \
			++g_failures;                                                    \
		}                                                                    \
	} while (0)

	bool Near(float a, float b, float eps = 1e-4f)
	{
		return std::fabs(a - b) <= eps;
	}

	// pelvis(root) ─ upper_arm(bind ty=1)
	primal::animation::skeleton_data MakeSkeleton()
	{
		using namespace primal::animation;
		skeleton_data sk{};
		sk.joints.resize(2);
		auto init_joint = [](skeleton_joint& j, const char* name, u32 parent, float ty) {
			std::memset(&j, 0, sizeof(j));
			std::strncpy(j.name, name, sizeof(j.name) - 1);
			j.parent = parent;
			j.bind_translation[1] = ty;
			j.bind_rotation[3] = 1.f;
			j.bind_scale[0] = j.bind_scale[1] = j.bind_scale[2] = 1.f;
			j.inverse_bind[0] = j.inverse_bind[5] = j.inverse_bind[10] = j.inverse_bind[15] = 1.f;
		};
		init_joint(sk.joints[0], "pelvis", invalid_joint, 0.f);
		init_joint(sk.joints[1], "upper_arm", 0u, 1.f);
		return sk;
	}

	// 基础 clip：pelvis 平移 0→1、缩放 1→2；upper_arm 绕 Z 旋转 90°（线性键）。
	primal::animation::clip_data MakeBaseClip(float duration)
	{
		using namespace primal::animation;
		clip_data c{};
		std::strncpy(c.name, "base", sizeof(c.name) - 1);
		c.duration = duration;

		anim_track pt{};
		pt.joint = 0; pt.target = 0; pt.interpolation = 1;
		pt.times = { 0.f, duration };
		pt.values = { 0.f, 0.f, 0.f, 1.f, 0.f, 0.f };
		c.tracks.push_back(pt);

		anim_track ps{};
		ps.joint = 0; ps.target = 2; ps.interpolation = 1;
		ps.times = { 0.f, duration };
		ps.values = { 1.f, 1.f, 1.f, 2.f, 2.f, 2.f };
		c.tracks.push_back(ps);

		const float h = 0.70710678f;
		anim_track ur{};
		ur.joint = 1; ur.target = 1; ur.interpolation = 1;
		ur.times = { 0.f, duration };
		ur.values = { 0.f, 0.f, 0.f, 1.f, 0.f, 0.f, h, h };
		c.tracks.push_back(ur);
		return c;
	}

	// 叠加 clip：upper_arm 平移固定到 (2,0,0)（Override 目标）。
	primal::animation::clip_data MakeArmTranslateClip(float x, float y, float z)
	{
		using namespace primal::animation;
		clip_data c{};
		std::strncpy(c.name, "layer", sizeof(c.name) - 1);
		c.duration = 1.f;
		anim_track t{};
		t.joint = 1; t.target = 0; t.interpolation = 1;
		t.times = { 0.f, 1.f };
		t.values = { x, y, z, x, y, z };
		c.tracks.push_back(t);
		return c;
	}

	std::string ReplaceAll(std::string s, const std::string& from, const std::string& to)
	{
		size_t pos = 0;
		while ((pos = s.find(from, pos)) != std::string::npos)
		{
			s.replace(pos, from.size(), to);
			pos += to.size();
		}
		return s;
	}

	bool Contains(const std::vector<std::string>& v, const std::string& s)
	{
		for (const auto& x : v) if (x == s) return true;
		return false;
	}

	// 烘焙 + 写出（辅助）；失败时直接 CHECK 报错并返回 false。
	bool BakeAndWrite(const primal::animation::skeleton_data& sk, const std::vector<primal::animation::clip_data>& clips,
		u32 base_index, const primal::animation::anim_layer_doc* layers, float fps,
		primal::animation::baked_clip& baked, std::string& json)
	{
		using namespace primal::animation;
		gltf_error err{};
		CHECK(bake_layered_clip(sk, clips, base_index, layers, fps, baked, err), "bake ok");
		if (err.code != gltf_ok) std::cerr << "  bake error: " << err.message << "\n";
		gltf_error werr{};
		CHECK(write_baked_gltf(sk, baked, json, werr), "write glTF ok");
		if (werr.code != gltf_ok) std::cerr << "  write error: " << werr.message << "\n";
		return err.code == gltf_ok && werr.code == gltf_ok;
	}
}

int main()
{
	using namespace primal::animation;

	// ---- A01：往返（导出 → 重导入）姿态误差 ≤ 1e-4 ----
	{
		const skeleton_data sk = MakeSkeleton();
		const std::vector<clip_data> clips{ MakeBaseClip(1.f) };
		baked_clip baked{};
		std::string json;
		if (BakeAndWrite(sk, clips, 0, nullptr, 10.f, baked, json))
		{
			CHECK(baked.frame_count() == 11u, "1s @10fps → 11 frames");
			CHECK(json.find("\"version\":\"2.0\"") != std::string::npos, "glTF asset version 2.0");
			CHECK(json.find("data:application/octet-stream;base64,") != std::string::npos, "embedded data URI buffer");
			CHECK(json.find("\"skins\"") != std::string::npos && json.find("\"inverseBindMatrices\"") != std::string::npos, "skin + IBM emitted");

			gltf_check_report rep{};
			CHECK(check_gltf_roundtrip(sk, json.data(), json.size(), nullptr, &baked, rep), "round-trip check runs");
			CHECK(rep.error.code == gltf_ok, "round-trip no error");
			CHECK(rep.compared, "round-trip compared against baked frames");
			CHECK(rep.max_error <= 1e-4f, "A01 pose error <= 1e-4");
			CHECK(rep.ok, "round-trip ok");
			CHECK(rep.missing_joints.empty() && rep.extra_nodes.empty(), "no missing/extra nodes on clean export");
			CHECK(rep.node_count == 2u && rep.frame_count == 11u, "node/frame counts");
			const std::string rep_json = gltf_check_report_to_json(rep);
			CHECK(rep_json.find("\"ok\":true") != std::string::npos, "report json ok=true");
		}
	}

	// ---- 非整秒时长：末帧钉在 duration，时间严格递增 ----
	{
		const skeleton_data sk = MakeSkeleton();
		const std::vector<clip_data> clips{ MakeBaseClip(1.25f) };
		baked_clip baked{};
		std::string json;
		if (BakeAndWrite(sk, clips, 0, nullptr, 10.f, baked, json))
		{
			CHECK(baked.frame_count() == 14u, "1.25s @10fps → 13 grid frames + duration frame");
			CHECK(Near(baked.times.back(), 1.25f, 1e-6f), "last frame pinned to duration");
			bool strict = true;
			for (size_t i = 1; i < baked.times.size(); ++i) strict = strict && (baked.times[i] > baked.times[i - 1]);
			CHECK(strict, "frame times strictly increasing");
			gltf_check_report rep{};
			CHECK(check_gltf_roundtrip(sk, json.data(), json.size(), nullptr, &baked, rep) && rep.ok, "non-integer duration round-trip ok");
		}
	}

	// ---- 分层烘焙：Override + 骨骼遮罩（mask=0 的 pelvis 保持 base，upper_arm 按 w*mask 混合）----
	{
		const skeleton_data sk = MakeSkeleton();
		std::vector<clip_data> clips{ MakeBaseClip(1.f), MakeArmTranslateClip(2.f, 0.f, 0.f) };
		anim_layer_doc layers{};
		anim_layer_entry e{};
		std::strncpy(e.name, "arm_override", sizeof(e.name) - 1);
		e.clip_index = 1;
		e.mode = anim_layer_mode::override_mode;
		e.weight = 0.5f;
		e.joint_mask = { 0.f, 1.f };
		layers.layers.push_back(e);

		baked_clip baked{};
		gltf_error err{};
		CHECK(bake_layered_clip(sk, clips, 0, &layers, 10.f, baked, err), "layered bake ok");
		CHECK(baked.locals.size() == baked.frame_count() * 2u * 10u, "layered bake locals sized frames*joints*10");
		if (baked.locals.size() >= 20u)
		{
			// frame 0：upper_arm T = lerp((0,1,0), (2,0,0), 0.5) = (1, 0.5, 0)
			const float* arm = &baked.locals[1 * 10];
			CHECK(Near(arm[0], 1.f) && Near(arm[1], 0.5f) && Near(arm[2], 0.f), "override blends upper_arm translation by weight");
			// pelvis mask=0 → base（t=0 时 T=0，S=1）
			const float* pelvis = &baked.locals[0];
			CHECK(Near(pelvis[0], 0.f) && Near(pelvis[7], 1.f), "masked-out joint keeps base pose");
		}
		CHECK(layers.layers.size() == 1u, "bake does not mutate layer doc");
	}

	// ---- 事件随烘焙导出，重导入可读回 ----
	{
		const skeleton_data sk = MakeSkeleton();
		std::vector<clip_data> clips{ MakeBaseClip(1.f) };
		anim_layer_doc layers{};
		anim_event ev{};
		ev.time = 0.5f;
		std::strncpy(ev.name, "hand_apex", sizeof(ev.name) - 1);
		layers.events.push_back(ev);

		baked_clip baked{};
		std::string json;
		if (BakeAndWrite(sk, clips, 0, &layers, 10.f, baked, json))
		{
			gltf_check_report rep{};
			CHECK(check_gltf_roundtrip(sk, json.data(), json.size(), &layers, &baked, rep) && rep.ok, "event round-trip ok");
			CHECK(rep.event_count == 1u, "event count preserved");
			gltf_import imp{};
			gltf_error err{};
			CHECK(import_baked_gltf(json.data(), json.size(), sk, imp, err) && imp.events.size() == 1u, "import reads events");
			CHECK(imp.events.size() == 1u && std::strcmp(imp.events[0].name, "hand_apex") == 0 && Near(imp.events[0].time, 0.5f), "event name/time");
		}
	}

	// ---- A02：重导入改名节点 → 失配清单 + 图层修复表；图层不被清零 ----
	{
		const skeleton_data sk = MakeSkeleton();
		std::vector<clip_data> clips{ MakeBaseClip(1.f), MakeArmTranslateClip(2.f, 0.f, 0.f) };
		anim_layer_doc layers{};
		anim_layer_entry e{};
		std::strncpy(e.name, "arm_override", sizeof(e.name) - 1);
		e.clip_index = 1;
		e.weight = 1.f;
		e.joint_mask = { 0.f, 1.f };
		layers.layers.push_back(e);

		baked_clip baked{};
		std::string json;
		if (BakeAndWrite(sk, clips, 0, &layers, 10.f, baked, json))
		{
			const std::string renamed = ReplaceAll(json, "\"upper_arm\"", "\"upper_arm_renamed\"");
			CHECK(renamed != json, "rename applied to exported glTF");

			gltf_check_report rep{};
			const bool parsed = check_gltf_roundtrip(sk, renamed.data(), renamed.size(), &layers, &baked, rep);
			CHECK(parsed, "renamed glTF still parses (structure ok)");
			CHECK(!rep.ok, "A02 renamed node is not silently accepted");
			CHECK(Contains(rep.missing_joints, "upper_arm"), "missing joint reported");
			CHECK(Contains(rep.extra_nodes, "upper_arm_renamed"), "extra node reported");
			CHECK(!rep.layer_repairs.empty(), "layer repair table non-empty");
			bool mentions_layer = false;
			for (const auto& r : rep.layer_repairs) mentions_layer = mentions_layer || (r.find("arm_override") != std::string::npos);
			CHECK(mentions_layer, "repair entry names the affected layer");
			CHECK(rep.max_error > rep.tolerance, "pose mismatch surfaces as error, not silent");
			// 图层本体保持不变（不清零、不删除遮罩）
			CHECK(layers.layers.size() == 1u && layers.layers[0].joint_mask.size() == 2u && layers.layers[0].joint_mask[1] == 1.f,
				"layer doc preserved after failed reimport");
		}
	}

	// ---- 错误路径：结构化错误码 ----
	{
		const skeleton_data sk = MakeSkeleton();
		gltf_import imp{};
		gltf_error err{};

		CHECK(!import_baked_gltf("{", 1, sk, imp, err) && err.code == gltf_err_parse, "invalid JSON → parse");

		const char* external = R"JSON({"asset":{"version":"2.0"},"buffers":[{"byteLength":4,"uri":"model.bin"}]})JSON";
		CHECK(!import_baked_gltf(external, std::strlen(external), sk, imp, err) && err.code == gltf_err_unsupported,
			"external .bin buffer → unsupported");

		const char* bad_version = R"JSON({"asset":{"version":"1.0"}})JSON";
		CHECK(!import_baked_gltf(bad_version, std::strlen(bad_version), sk, imp, err) && err.code == gltf_err_unsupported,
			"glTF 1.0 → unsupported");

		std::vector<clip_data> clips{ MakeBaseClip(1.f) };
		baked_clip baked{};
		std::string json;
		if (BakeAndWrite(sk, clips, 0, nullptr, 10.f, baked, json))
		{
			const std::string cubic = ReplaceAll(json, "\"LINEAR\"", "\"CUBICSPLINE\"");
			CHECK(!import_baked_gltf(cubic.data(), cubic.size(), sk, imp, err) && err.code == gltf_err_unsupported,
				"CUBICSPLINE → unsupported");
		}

		baked_clip b2{};
		gltf_error berr{};
		CHECK(!bake_layered_clip(sk, clips, 0, nullptr, 0.f, b2, berr) && berr.code == gltf_err_input, "fps=0 → input error");
		CHECK(!bake_layered_clip(sk, clips, 0, nullptr, 300.f, b2, berr) && berr.code == gltf_err_input, "fps>240 → input error");
		CHECK(!bake_layered_clip(sk, clips, 5, nullptr, 10.f, b2, berr) && berr.code == gltf_err_input, "bad base clip index → input error");
	}

	if (g_failures)
	{
		std::cerr << g_failures << " failure(s)\n";
		return 1;
	}
	std::cout << "TestAnimGltf: OK\n";
	return 0;
}
