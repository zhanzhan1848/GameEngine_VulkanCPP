#include "Graphics/Animation/SkinningPass.h"

#include "Graphics/RHI/Core/RHIDevice.h"
#include "Graphics/RHI/Core/RHICommand.h"
#include "Animation/AnimationAssets.h"
#include "Engine/Common/CoreLogStream.h"

#include <cstring>
#include <mutex>
#include <unordered_map>

namespace primal::graphics::animation
{
	using namespace rhi;

	namespace
	{
		// GPU/CPU ABI 对账锚：MSL SkinVertex 与 AnimationAssets.h skin_vertex
		// 必须同布局（u16 joints[4] + f32 weights[4] = 24 B，对齐 4）。
		static_assert(sizeof(primal::animation::skin_vertex) == 24,
			"skin_vertex layout must match the MSL SkinVertex ABI (24 bytes)");

		// ---- Skinning kernel（MSL 文本；Metal 后端 CreateShader 从源编译，
		// fast-math 固定关闭——见 MetalShader.cpp 的 CompileOptions 设置）----
		// 数学与 skin_vertices_cpu 逐项一致：每权重分别 4x4/3x3 变换后累加，
		// 权重 f32 全精度；矩阵列主序 m[col*4+row]；法线混合后 normalize，
		// len<=1e-12 时保持原值（退化法线不发散）。----
		constexpr const char* kSkinningMSL = R"METAL(
#include <metal_stdlib>
using namespace metal;

// ABI == primal::animation::skin_vertex（u16 joints[4] + f32 weights[4]）
struct SkinVertex {
    ushort joints[4];
    float  weights[4];
};

struct SkinningCounts {
    uint vertexCount;
    uint jointCount;
    uint _pad[2];
};

kernel void skinVerticesKernel(
    uint                     gid           [[thread_position_in_grid]],
    device const float*      positions     [[buffer(0)]],
    device const SkinVertex* skin          [[buffer(1)]],
    device const float*      matrices      [[buffer(2)]],
    device float*            outPositions  [[buffer(3)]],
    device float*            outNormals    [[buffer(4)]],
    constant SkinningCounts& counts        [[buffer(5)]])
{
    if (gid >= counts.vertexCount) return;

    const device SkinVertex& sv = skin[gid];
    const float x = positions[gid * 3 + 0];
    const float y = positions[gid * 3 + 1];
    const float z = positions[gid * 3 + 2];
    // 法线就地变换：outNormals 先当输入读，再写回自身槽位（同 CPU 语义）
    const float nx = outNormals[gid * 3 + 0];
    const float ny = outNormals[gid * 3 + 1];
    const float nz = outNormals[gid * 3 + 2];

    float accP0 = 0.0f, accP1 = 0.0f, accP2 = 0.0f;
    float accN0 = 0.0f, accN1 = 0.0f, accN2 = 0.0f;
    for (uint c = 0; c < 4; ++c)
    {
        const float w = sv.weights[c];
        if (w <= 0.0f) continue;
        const ushort j = sv.joints[c];
        if (j >= counts.jointCount) continue;
        device const float* m = matrices + (size_t)j * 16;
        accP0 += w * (m[0]  * x  + m[4] * y  + m[8]  * z  + m[12]);
        accP1 += w * (m[1]  * x  + m[5] * y  + m[9]  * z  + m[13]);
        accP2 += w * (m[2]  * x  + m[6] * y  + m[10] * z  + m[14]);
        accN0 += w * (m[0]  * nx + m[4] * ny + m[8]  * nz);
        accN1 += w * (m[1]  * nx + m[5] * ny + m[9]  * nz);
        accN2 += w * (m[2]  * nx + m[6] * ny + m[10] * nz);
    }

    outPositions[gid * 3 + 0] = accP0;
    outPositions[gid * 3 + 1] = accP1;
    outPositions[gid * 3 + 2] = accP2;

    const float len = sqrt(accN0 * accN0 + accN1 * accN1 + accN2 * accN2);
    if (len > 1e-12f)
    {
        const float inv = 1.0f / len;
        accN0 *= inv;
        accN1 *= inv;
        accN2 *= inv;
    }
    outNormals[gid * 3 + 0] = accN0;
    outNormals[gid * 3 + 1] = accN1;
    outNormals[gid * 3 + 2] = accN2;
}
)METAL";

		constexpr const char* kSkinningEntry = "skinVerticesKernel";

		// ---- 每设备管线缓存（shader/layout/pipeline + 计数 UBO）----
		struct SkinPipelineCache
		{
			ShaderHandle					shader{ handles::INVALID_SHADER };
			DescriptorSetLayoutHandle		setLayout{ handles::INVALID_DESCRIPTOR_SET_LAYOUT };
			PipelineLayoutHandle			pipelineLayout{ handles::INVALID_PIPELINE_LAYOUT };
			PipelineHandle					pipeline{ handles::INVALID_PIPELINE };
			ResourceHandle					countsCB{ handles::INVALID_RESOURCE };
			bool							valid{ false };
		};

		std::mutex& cache_mutex()
		{
			static std::mutex m;
			return m;
		}

		std::unordered_map<RHIDeviceBase*, SkinPipelineCache>& device_caches()
		{
			static std::unordered_map<RHIDeviceBase*, SkinPipelineCache> map;
			return map;
		}

		constexpr u64 min_buffer_range(u64 bytes)
		{
			return bytes < 16 ? 16 : bytes;	// 与 Metal 测试模板的 CreateBuffer 下限一致
		}

		void destroy_cache(RHIDeviceBase* device, SkinPipelineCache& cache)
		{
			if (cache.pipeline != handles::INVALID_PIPELINE) device->DestroyPipeline(cache.pipeline);
			if (cache.pipelineLayout != handles::INVALID_PIPELINE_LAYOUT) device->DestroyPipelineLayout(cache.pipelineLayout);
			if (cache.setLayout != handles::INVALID_DESCRIPTOR_SET_LAYOUT) device->DestroyDescriptorSetLayout(cache.setLayout);
			if (cache.countsCB != handles::INVALID_RESOURCE) device->DestroyBuffer(cache.countsCB);
			if (cache.shader != handles::INVALID_SHADER) device->DestroyShader(cache.shader);
			cache = SkinPipelineCache{};
		}

		// 取（或建）设备缓存。失败时清理半建状态并返回 nullptr。
		SkinPipelineCache* get_or_create_cache(RHIDeviceBase* device)
		{
			const std::lock_guard lock{ cache_mutex() };
			auto& caches{ device_caches() };
			auto it{ caches.find(device) };
			if (it != caches.end())
			{
				return it->second.valid ? &it->second : nullptr;
			}

			SkinPipelineCache cache;

			cache.shader = device->CreateShader(kSkinningMSL, std::strlen(kSkinningMSL),
				ShaderStage::Compute, kSkinningEntry);
			if (cache.shader == handles::INVALID_SHADER)
			{
				PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] CreateShader(skinVerticesKernel) failed" << std::endl;
				destroy_cache(device, cache);
				caches[device] = cache;		// 标记 invalid，避免每帧重试刷日志
				return nullptr;
			}

			// 布局：0-2 SSRV（positions/skin/matrices）、3-4 UAV（输出）、5 计数 UBO
			const DescriptorSetLayoutBinding bindings[6] = {
				{ 0, DescriptorType::StorageBuffer, 1, ShaderStage::Compute, nullptr },
				{ 1, DescriptorType::StorageBuffer, 1, ShaderStage::Compute, nullptr },
				{ 2, DescriptorType::StorageBuffer, 1, ShaderStage::Compute, nullptr },
				{ 3, DescriptorType::StorageBuffer, 1, ShaderStage::Compute, nullptr },
				{ 4, DescriptorType::StorageBuffer, 1, ShaderStage::Compute, nullptr },
				{ 5, DescriptorType::UniformBuffer,  1, ShaderStage::Compute, nullptr },
			};
			const DescriptorSetLayoutDesc layoutDesc{ 6, bindings };
			cache.setLayout = device->CreateDescriptorSetLayout(layoutDesc);
			if (cache.setLayout == handles::INVALID_DESCRIPTOR_SET_LAYOUT)
			{
				PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] CreateDescriptorSetLayout failed" << std::endl;
				destroy_cache(device, cache);
				caches[device] = cache;
				return nullptr;
			}

			const PipelineLayoutDesc pipelineLayoutDesc{ 1, &cache.setLayout };
			cache.pipelineLayout = device->CreatePipelineLayout(pipelineLayoutDesc);
			if (cache.pipelineLayout == handles::INVALID_PIPELINE_LAYOUT)
			{
				PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] CreatePipelineLayout failed" << std::endl;
				destroy_cache(device, cache);
				caches[device] = cache;
				return nullptr;
			}

			ComputePipelineDesc computeDesc{};
			computeDesc.computeShader = cache.shader;
			computeDesc.layout = cache.pipelineLayout;
			computeDesc.threadGroupSize = { skinning_thread_group_size, 1, 1 };
			cache.pipeline = device->CreateComputePipeline(computeDesc);
			if (cache.pipeline == handles::INVALID_PIPELINE)
			{
				PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] CreateComputePipeline failed" << std::endl;
				destroy_cache(device, cache);
				caches[device] = cache;
				return nullptr;
			}

			// 计数 UBO（vertex/joint count；每 dispatch 前 UpdateBufferData 重传）
			BufferDesc countsDesc{};
			countsDesc.size = 16;
			countsDesc.type = BufferType::Constant;
			countsDesc.usage = GPUMemoryUsage::Dynamic;
			countsDesc.memoryUsage = GPUMemoryUsage::Dynamic;
			countsDesc.bindFlags = static_cast<u32>(BufferUsageFlags::Uniform);
			countsDesc.name = "SkinningCountsCB";
			cache.countsCB = device->CreateBuffer(countsDesc);
			if (cache.countsCB == handles::INVALID_RESOURCE)
			{
				PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] CreateBuffer(SkinningCountsCB) failed" << std::endl;
				destroy_cache(device, cache);
				caches[device] = cache;
				return nullptr;
			}

			cache.valid = true;
			caches[device] = cache;
			return &caches[device];
		}
	} // anonymous namespace

	bool dispatch_skinning(RHIDeviceBase* device, const SkinningDispatchInputs& inputs)
	{
		if (!device || !device->IsValid())
		{
			PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] dispatch on invalid device" << std::endl;
			return false;
		}
		if (inputs.vertex_count == 0 || inputs.joint_count == 0)
		{
			PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] invalid counts (vertices="
				<< inputs.vertex_count << " joints=" << inputs.joint_count << ")" << std::endl;
			return false;
		}
		if (inputs.positions == handles::INVALID_RESOURCE || inputs.skin == handles::INVALID_RESOURCE ||
			inputs.matrices == handles::INVALID_RESOURCE || inputs.out_positions == handles::INVALID_RESOURCE ||
			inputs.out_normals == handles::INVALID_RESOURCE)
		{
			PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] invalid buffer handle in SkinningDispatchInputs" << std::endl;
			return false;
		}

		SkinPipelineCache* cache{ get_or_create_cache(device) };
		if (!cache) return false;

		// 计数重传（同一缓存跨不同 mesh 复用）
		struct CountsGPU
		{
			u32 vertexCount;
			u32 jointCount;
			u32 pad[2];
		};
		static_assert(sizeof(CountsGPU) == 16);
		const CountsGPU counts{ inputs.vertex_count, inputs.joint_count, { 0u, 0u } };
		if (!device->UpdateBufferData(cache->countsCB, &counts, sizeof(counts), 0))
		{
			PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] UpdateBufferData(counts) failed" << std::endl;
			return false;
		}

		// 描述符集（每次 dispatch 新建——S1 单次/低频路径；批量帧内使用时
		// 再引入按输入组合缓存）
		const DescriptorSetDesc setDesc{ cache->setLayout };
		DescriptorSetHandle set{ device->CreateDescriptorSet(setDesc) };
		if (set == handles::INVALID_DESCRIPTOR_SET)
		{
			PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] CreateDescriptorSet failed" << std::endl;
			return false;
		}

		const DescriptorBufferInfo bufferInfos[6] = {
			{ inputs.positions,     0, min_buffer_range((u64)inputs.vertex_count * 3 * sizeof(f32)) },
			{ inputs.skin,          0, min_buffer_range((u64)inputs.vertex_count * sizeof(primal::animation::skin_vertex)) },
			{ inputs.matrices,      0, min_buffer_range((u64)inputs.joint_count * 16 * sizeof(f32)) },
			{ inputs.out_positions, 0, min_buffer_range((u64)inputs.vertex_count * 3 * sizeof(f32)) },
			{ inputs.out_normals,   0, min_buffer_range((u64)inputs.vertex_count * 3 * sizeof(f32)) },
			{ cache->countsCB,      0, 16 },
		};
		WriteDescriptorSet writes[6];
		for (u32 i{ 0 }; i < 6; ++i)
		{
			writes[i] = { set, i, 0, 1,
				i == 5 ? DescriptorType::UniformBuffer : DescriptorType::StorageBuffer,
				nullptr, &bufferInfos[i] };
		}
		device->UpdateDescriptorSets(6, writes);

		// 同步提交（S1 语义；命令缓冲获取方式同 Metal compute 测试模板）
		const CommandBufferHandle cmd{ device->CreateCommandBuffer(CommandQueueType::Compute) };
		if (cmd == handles::INVALID_COMMAND_BUFFER)
		{
			PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] CreateCommandBuffer failed" << std::endl;
			device->DestroyDescriptorSet(set);
			return false;
		}

		RHICommandBuffer* c{ GetCommandBuffer(cmd) };
		bool ok{ c != nullptr };
		if (ok) ok = c->Reset() && c->Begin();
		if (ok)
		{
			c->BindComputePipeline(cache->pipeline);
			c->BindDescriptorSets(PipelineBindPoint::Compute, cache->pipelineLayout, 0, 1, &set, 0, nullptr);
			const u32 groupsX{ (inputs.vertex_count + skinning_thread_group_size - 1) / skinning_thread_group_size };
			c->Dispatch(groupsX, 1, 1);
			// 蒙皮写入对后续 compute 消费者可见（rhi-barrier-semantics §1）
			c->MemoryBarrier(PipelineStage::ComputeShader, PipelineStage::ComputeShader,
				AccessFlag::ShaderWrite, AccessFlag::ShaderRead);
			ok = c->End() && c->Submit(0) && c->WaitForCompletion();
		}

		device->DestroyCommandBuffer(cmd);
		device->DestroyDescriptorSet(set);
		if (!ok)
		{
			PRIMAL_LOG_STREAM(Error, "Engine") << "[SkinningPass] compute dispatch failed" << std::endl;
		}
		return ok;
	}

	void shutdown_skinning_pass(RHIDeviceBase* device)
	{
		if (!device) return;
		const std::lock_guard lock{ cache_mutex() };
		auto& caches{ device_caches() };
		const auto it{ caches.find(device) };
		if (it == caches.end()) return;
		destroy_cache(device, it->second);
		caches.erase(it);
	}
} // namespace primal::graphics::animation
