#include "WorldBounceReference.h"
#include "FusionCompositeModule.h"
#include "Graphics/RenderGraph/RenderGraph.h"
#include "Graphics/RHI/Core/RHICommand.h"
#include "Engine/Common/CoreLogStream.h"
#include <array>

namespace primal::graphics {
using namespace rhi;
using namespace rendergraph;
namespace {
constexpr DescriptorType types[]{
    DescriptorType::SampledDepthImage, DescriptorType::SampledImage, DescriptorType::SampledImage,
    DescriptorType::SampledImage, DescriptorType::SampledImage, DescriptorType::StorageImage,
    DescriptorType::UniformBuffer, DescriptorType::StorageBuffer, DescriptorType::StorageBuffer,
    DescriptorType::StorageBuffer, DescriptorType::StorageBuffer, DescriptorType::StorageBuffer,
    DescriptorType::StorageBuffer, DescriptorType::StorageBuffer,
    DescriptorType::SampledImage, DescriptorType::Sampler, DescriptorType::StorageBuffer, DescriptorType::StorageBuffer
};
struct alignas(16) BounceView {
    math::m4x4 inverse_view_projection;
    math::v4 jitter;
    u32 counts[4];
};
static_assert(sizeof(BounceView) == 96);
}

bool WorldBounceReference::Initialize(RHIDeviceBase& device, ShaderHandle shader, u32 width, u32 height) {
    if (shader == handles::INVALID_SHADER) return false;
    device_ = &device;
    shader_ = shader;
    DescriptorSetLayoutBinding bindings[std::size(types)]{};
    for (u32 i=0; i<std::size(types); ++i) {
        bindings[i] = {i,types[i],1,ShaderStage::Compute,nullptr};
        bindings[i].readonly = types[i] == DescriptorType::StorageBuffer;
    }
    set_layout_ = device.CreateDescriptorSetLayout({u32(std::size(types)),bindings});
    if (set_layout_ != handles::INVALID_DESCRIPTOR_SET_LAYOUT) layout_ = device.CreatePipelineLayout({1,&set_layout_});
    if (layout_ != handles::INVALID_PIPELINE_LAYOUT) {
        ComputePipelineDesc desc{};
        desc.computeShader = shader;
        desc.layout = layout_;
        desc.threadGroupSize = {64,1,1};
        pipeline_ = device.CreateComputePipeline(desc);
    }
    if (!IsEnabled()) {Shutdown(device); return false;}
    output_desc_.type = TextureType::Texture2D;
    output_desc_.size = {(width+15)/16,(height+15)/16,1};
    output_desc_.format = DataFormat::RGBA16_Float;
    output_desc_.usage = TextureUsage::ShaderResource | TextureUsage::UnorderedAccess | TextureUsage::CopySource;
    output_desc_.name = "WorldBounceIrradiance";
    BufferDesc uniform{};
    uniform.type = BufferType::Constant;
    uniform.size = sizeof(BounceView);
    uniform.usage = uniform.memoryUsage = GPUMemoryUsage::Dynamic;
    uniform.bindFlags = u32(BufferUsageFlags::Uniform);
    for (auto& slot : slots_) {
        slot.set = device.CreateDescriptorSet({set_layout_});
        slot.texture = device.CreateTexture(output_desc_);
        slot.uniform = device.CreateBuffer(uniform);
        if (slot.set == handles::INVALID_DESCRIPTOR_SET || slot.texture == handles::INVALID_RESOURCE ||
            slot.uniform == handles::INVALID_RESOURCE) {Shutdown(device); return false;}
    }
    PRIMAL_LOG_STREAM(Info,"Render") << "[WorldBounceReference] grid=" << output_desc_.size.x << "x"
        << output_desc_.size.y << " cosine_samples=2048 material=owner_card direct=world_snapshot";
    return true;
}

void WorldBounceReference::Shutdown(RHIDeviceBase& device) {
    for (auto& slot : slots_) {
        if (slot.set != handles::INVALID_DESCRIPTOR_SET) device.DestroyDescriptorSet(slot.set);
        if (slot.texture != handles::INVALID_RESOURCE) device.DestroyTexture(slot.texture);
        if (slot.uniform != handles::INVALID_RESOURCE) device.DestroyBuffer(slot.uniform);
        slot = {};
    }
    if (pipeline_ != handles::INVALID_PIPELINE) device.DestroyPipeline(pipeline_);
    if (layout_ != handles::INVALID_PIPELINE_LAYOUT) device.DestroyPipelineLayout(layout_);
    if (set_layout_ != handles::INVALID_DESCRIPTOR_SET_LAYOUT) device.DestroyDescriptorSetLayout(set_layout_);
    if (shader_ != handles::INVALID_SHADER) device.DestroyShader(shader_);
    pipeline_ = handles::INVALID_PIPELINE;
    layout_ = handles::INVALID_PIPELINE_LAYOUT;
    set_layout_ = handles::INVALID_DESCRIPTOR_SET_LAYOUT;
    shader_ = handles::INVALID_SHADER;
    device_ = nullptr;
}

void WorldBounceReference::AddPass(RenderGraph& graph, FusionInputs& fusion,
        const WorldLightBinding& lights, const lumen::SurfaceCacheView& cache,
        ResourceHandle normalAtlas, ResourceHandle depth, ResourceHandle normal, RGResourceHandle depthRG,
        RGResourceHandle normalRG, RGResourceHandle cacheRG, const std::function<bool(math::v2&)>& jitterProvider) {
    if (!IsEnabled() || fusion.environment_only) return;
    // This is a one-bounce reference: replacing all approximate diffuse
    // contributions preserves the units and prevents accidental double counting.
    fusion.ssgi_rg = {}; fusion.ssgi_tex = fusion.black_texture;
    fusion.spgi_rg = {}; fusion.spgi_tex = fusion.black_texture; fusion.spgi_pass = nullptr;
    fusion.ddgi_rg = {}; fusion.ddgi_tex = fusion.black_texture;
    fusion.pixel_gi_spgi_only = false;
    if (!cacheRG.IsValid() || lights.table == handles::INVALID_RESOURCE ||
        !cache.card_count || !cache.lookup_count || !depthRG.IsValid() || !normalRG.IsValid()) return;
    const Slot slot = slots_[lights.slot];
    const ResourceHandle images[]{depth,normal,cache.depth_atlas,cache.albedo_atlas,normalAtlas,slot.texture};
    const ResourceHandle buffers[]{slot.uniform,cache.card_data,cache.card_lookup,lights.table,
        lights.geometry[0],lights.geometry[1],lights.geometry[2],lights.geometry[3]};
    for (auto image : images) if (image == handles::INVALID_RESOURCE) return;
    for (auto buffer : buffers) if (buffer == handles::INVALID_RESOURCE) return;
    DescriptorBufferInfo surface[2]{{lights.surface_table,0,lights.surface_table_bytes},
                                    {lights.surface_geometry,0,lights.surface_geometry_bytes}};
    const u64 sizes[]{sizeof(BounceView),u64(cache.card_count)*64,u64(cache.lookup_count)*48,lights.table_bytes,
        lights.geometry_bytes[0],lights.geometry_bytes[1],lights.geometry_bytes[2],lights.geometry_bytes[3]};
    DescriptorImageInfo ii[std::size(images)]{};
    DescriptorImageInfo skyImage{}, skySampler{};
    skyImage.imageView = lights.diffuse_sky;
    skyImage.imageLayout = ResourceState::ShaderResource;
    skySampler.sampler = lights.sky_sampler;
    DescriptorBufferInfo bi[std::size(buffers)]{};
    WriteDescriptorSet writes[std::size(types)]{};
    for (u32 i=0; i<std::size(writes); ++i) {
        writes[i].dstSet = slot.set; writes[i].dstBinding = i; writes[i].descriptorCount = 1;
        writes[i].descriptorType = types[i];
        if (i < std::size(images)) {
            ii[i].imageView = images[i];
            ii[i].imageLayout = types[i] == DescriptorType::StorageImage ? ResourceState::UnorderedAccess : ResourceState::ShaderResource;
            writes[i].imageInfo = &ii[i];
        } else if (i >= 16) {
            writes[i].bufferInfo = &surface[i-16];
        } else if (i >= std::size(images) + std::size(buffers)) {
            writes[i].imageInfo = i == 14 ? &skyImage : &skySampler;
        } else {
            const auto b = i-std::size(images);
            bi[b] = {buffers[b],0,sizes[b]};
            writes[i].bufferInfo = &bi[b];
        }
    }
    device_->UpdateDescriptorSets(u32(std::size(writes)),writes);
    const auto out = graph.ImportTexture(output_desc_.name,slot.texture,output_desc_);
    const auto albedoRG = graph.ImportResource("SC_SurfaceValidity",cache.albedo_atlas);
    const auto sourceDepth = graph.ImportResource("WorldBounceCardDepth",cache.depth_atlas);
    const auto sourceNormal = graph.ImportResource("WorldBounceCardNormal",normalAtlas);
    struct Pass {};
    graph.AddPass<Pass>("WorldBounceReference",RGPassType::Compute,RGPassCategory::Lighting,
        [=](Pass&, RenderGraphBuilder& builder) {
            for (auto input : {depthRG,normalRG,cacheRG,albedoRG,sourceDepth,sourceNormal})
                builder.Read(input,ResourceState::ShaderResource);
            builder.Write(out,ResourceState::UnorderedAccess);
        },
        [this,slot,inv=fusion.inv_view_projection,cache,jitterProvider](const Pass&,RenderGraphContext& ctx) {
            math::v2 jitter{};
            const bool valid = jitterProvider(jitter);
            BounceView view{inv,{jitter.x,jitter.y,0,0},{cache.card_count,cache.lookup_count,valid ? 2048u : 0u,0}};
            device_->UpdateBufferData(slot.uniform,&view,sizeof(view),0);
            auto* cmd = ctx.cmdBuffer;
            cmd->MemoryBarrier(PipelineStage::Host | PipelineStage::AllCommands,PipelineStage::ComputeShader,
                               AccessFlag::HostWrite | AccessFlag::MemoryWrite,AccessFlag::ShaderRead);
            cmd->BindComputePipeline(pipeline_);
            cmd->BindDescriptorSets(PipelineBindPoint::Compute,layout_,0,1,&slot.set,0,nullptr);
            cmd->Dispatch(output_desc_.size.x,output_desc_.size.y,1);
        });
    fusion.ddgi_rg = out;
    fusion.ddgi_tex = slot.texture;
}
}
