#include "UiOverlayModule.h"
#include "Graphics/RenderGraph/RenderGraph.h"
#include "Graphics/RenderGraph/RenderGraphBuilder.h"
#include "Engine/Common/CoreLogStream.h"

#include <cstring>
#include <string>
#include <vector>

namespace primal::graphics
{
    using namespace rhi;
    using namespace rendergraph;

    namespace
    {
        // Metal：复用 fullscreen triangle + 采样 UI 纹理（alpha 混合由 PSO 完成）。
        static const char* kUiOverlayMetal = R"MSL(
#include <metal_stdlib>
using namespace metal;
struct VSOut { float4 position [[position]]; float2 uv; };
vertex VSOut ui_overlay_vs(uint vid [[vertex_id]]) {
    VSOut o;
    float2 p = float2((vid << 1) & 2, vid & 2);
    o.position = float4(p * 2.0f - 1.0f, 0.0f, 1.0f);
    o.uv = float2(p.x, 1.0f - p.y);
    return o;
}
fragment float4 ui_overlay_fs(VSOut in [[stage_in]],
                              texture2d<float> src [[texture(0)]],
                              sampler smp [[sampler(1)]]) {
    return src.sample(smp, in.uv);
}
)MSL";

        struct DescData
        {
            u32 binding;
            DescriptorType type;
            ResourceHandle resource;
            SamplerHandle sampler;
            u32 count = 1;
        };

        void UpdateDesc(RHIDeviceBase* device, DescriptorSetHandle set, const DescData* params, u32 count)
        {
            std::vector<WriteDescriptorSet> writes(count);
            std::vector<DescriptorImageInfo> imageInfos(count);
            for (u32 i = 0; i < count; ++i)
            {
                writes[i].dstSet = set;
                writes[i].dstBinding = params[i].binding;
                writes[i].descriptorCount = params[i].count;
                writes[i].descriptorType = params[i].type;
                if (params[i].type == DescriptorType::Sampler)
                {
                    imageInfos[i].sampler = params[i].sampler;
                    imageInfos[i].imageView = handles::INVALID_RESOURCE;
                    imageInfos[i].imageLayout = ResourceState::Unknown;
                }
                else
                {
                    imageInfos[i].imageView = params[i].resource;
                    imageInfos[i].imageLayout = ResourceState::ShaderResource;
                }
                writes[i].imageInfo = &imageInfos[i];
            }
            device->UpdateDescriptorSets(count, writes.data());
        }
    }

    bool UiOverlayModule::Initialize(RHIDeviceBase* device, ShaderHandle fullscreen_vs)
    {
        Shutdown();
        if (!device) return false;
        device_ = device;
        (void)fullscreen_vs; // S1 Metal 用成对内嵌 VS/FS，避免与 blit_vs 接口不匹配。

        DescriptorSetLayoutBinding bindings[] = {
            { 0, DescriptorType::SampledImage, 1, ShaderStage::Pixel, nullptr },
            { 1, DescriptorType::Sampler, 1, ShaderStage::Pixel, nullptr }
        };
        set_layout_ = device->CreateDescriptorSetLayout({ 2, bindings });
        layout_ = device->CreatePipelineLayout({ 1, &set_layout_ });
        for (int i = 0; i < 3; ++i)
            descriptor_sets_[i] = device->CreateDescriptorSet({ set_layout_ });

        SamplerDesc samplerDesc{};
        samplerDesc.minFilter = FilterMode::Linear;
        samplerDesc.magFilter = FilterMode::Linear;
        samplerDesc.mipFilter = FilterMode::Nearest;
        samplerDesc.addressU = TextureAddressMode::Clamp;
        samplerDesc.addressV = TextureAddressMode::Clamp;
        samplerDesc.addressW = TextureAddressMode::Clamp;
        sampler_ = device->CreateSampler(samplerDesc);

        // S1：仅 Metal 内嵌成对 VS/FS；其它后端保留 CPU 栅格，GPU 叠绘标视觉待验。
        if (device->GetPlatform() == RHIPlatform::Metal)
        {
            const std::string src(kUiOverlayMetal);
            vs_ = device->CreateShader(src.data(), src.size(), ShaderStage::Vertex, "ui_overlay_vs");
            ps_ = device->CreateShader(src.data(), src.size(), ShaderStage::Pixel, "ui_overlay_fs");
            owns_vs_ = vs_ != handles::INVALID_SHADER;
            if (vs_ != handles::INVALID_SHADER && ps_ != handles::INVALID_SHADER)
                PRIMAL_LOG_STREAM(Info, "Render") << "[UiOverlay] Metal shaders ready" << std::endl;
            else
                PRIMAL_LOG_STREAM(Error, "Render") << "[UiOverlay] Metal shader create failed" << std::endl;
        }
        else
        {
            PRIMAL_LOG_STREAM(Info, "Render")
                << "[UiOverlay] GPU composite deferred on this backend — CPU raster active" << std::endl;
        }
        return true;
    }

    void UiOverlayModule::Shutdown()
    {
        if (!device_) return;
        if (texture_ != handles::INVALID_RESOURCE)
        {
            device_->DestroyTexture(texture_);
            texture_ = handles::INVALID_RESOURCE;
        }
        if (pipeline_ != handles::INVALID_PIPELINE)
        {
            device_->DestroyPipeline(pipeline_);
            pipeline_ = handles::INVALID_PIPELINE;
        }
        for (auto& set : descriptor_sets_)
        {
            if (set != handles::INVALID_DESCRIPTOR_SET) device_->DestroyDescriptorSet(set);
            set = handles::INVALID_DESCRIPTOR_SET;
        }
        if (layout_ != handles::INVALID_PIPELINE_LAYOUT)
        {
            device_->DestroyPipelineLayout(layout_);
            layout_ = handles::INVALID_PIPELINE_LAYOUT;
        }
        if (set_layout_ != handles::INVALID_DESCRIPTOR_SET_LAYOUT)
        {
            device_->DestroyDescriptorSetLayout(set_layout_);
            set_layout_ = handles::INVALID_DESCRIPTOR_SET_LAYOUT;
        }
        if (sampler_ != handles::INVALID_SAMPLER)
        {
            device_->DestroySampler(sampler_);
            sampler_ = handles::INVALID_SAMPLER;
        }
        if (ps_ != handles::INVALID_SHADER)
        {
            device_->DestroyShader(ps_);
            ps_ = handles::INVALID_SHADER;
        }
        if (owns_vs_ && vs_ != handles::INVALID_SHADER)
            device_->DestroyShader(vs_);
        vs_ = handles::INVALID_SHADER;
        owns_vs_ = false;
        device_ = nullptr;
        tex_w_ = tex_h_ = 0;
        pipeline_format_ = DataFormat::Unknown;
    }

    void UiOverlayModule::PrepareCpuRaster()
    {
        cpu_image_.width = static_cast<int>(width_);
        cpu_image_.height = static_cast<int>(height_);
        if (!draw_list_)
        {
            cpu_image_.rgba.clear();
            cpu_dirty_ = false;
            return;
        }
        ui::RasterizeUiDrawList(*draw_list_, cpu_image_, 0x00000000u, atlas_, images_);
        cpu_dirty_ = true;
    }

    bool UiOverlayModule::EnsureGpuResources(u32 w, u32 h, DataFormat format)
    {
        if (!device_ || ps_ == handles::INVALID_SHADER || vs_ == handles::INVALID_SHADER) return false;
        if (w == 0 || h == 0) return false;

        if (texture_ == handles::INVALID_RESOURCE || tex_w_ != w || tex_h_ != h)
        {
            if (texture_ != handles::INVALID_RESOURCE)
            {
                device_->DestroyTexture(texture_);
                texture_ = handles::INVALID_RESOURCE;
            }
            TextureDesc td{};
            td.size = { w, h, 1 };
            td.mipLevels = 1;
            td.arraySize = 1;
            td.format = DataFormat::RGBA8_UNorm;
            td.type = TextureType::Texture2D;
            td.usage = TextureUsage::ShaderResource | TextureUsage::CopyDest;
            td.memoryUsage = GPUMemoryUsage::Dynamic;
            td.name = "UiOverlay";
            texture_ = device_->CreateTexture(td);
            tex_w_ = w;
            tex_h_ = h;
            if (texture_ == handles::INVALID_RESOURCE) return false;
        }

        if (pipeline_ == handles::INVALID_PIPELINE || pipeline_format_ != format)
        {
            if (pipeline_ != handles::INVALID_PIPELINE)
            {
                device_->DestroyPipeline(pipeline_);
                pipeline_ = handles::INVALID_PIPELINE;
            }
            GraphicsPipelineDesc pd{};
            pd.layout = layout_;
            pd.vertexShader = vs_;
            pd.pixelShader = ps_;
            pd.renderTargetFormats[0] = format;
            pd.renderTargetCount = 1;
            pd.depthStencilFormat = DataFormat::Unknown;
            pd.enableDepthTest = false;
            pd.enableDepthWrite = false;
            pd.cullMode = CullMode::None;
            pd.enableBlend = true;
            pd.srcColorBlendFactor = BlendFactor::SrcAlpha;
            pd.dstColorBlendFactor = BlendFactor::InvSrcAlpha;
            pd.colorBlendOp = BlendOp::Add;
            pd.srcAlphaBlendFactor = BlendFactor::One;
            pd.dstAlphaBlendFactor = BlendFactor::InvSrcAlpha;
            pd.alphaBlendOp = BlendOp::Add;
            pd.vertexAttributes.clear();
            pd.vertexBindings.clear();
            pipeline_ = device_->CreateGraphicsPipeline(pd);
            pipeline_format_ = format;
        }
        return pipeline_ != handles::INVALID_PIPELINE && texture_ != handles::INVALID_RESOURCE;
    }

    bool UiOverlayModule::UploadCpuImage()
    {
        if (!device_ || texture_ == handles::INVALID_RESOURCE || !cpu_dirty_) return texture_ != handles::INVALID_RESOURCE;
        if (cpu_image_.rgba.empty() || cpu_image_.width <= 0 || cpu_image_.height <= 0) return false;
        TextureRegionUpdate region{};
        region.width = static_cast<u32>(cpu_image_.width);
        region.height = static_cast<u32>(cpu_image_.height);
        region.depth = 1;
        const u64 size = static_cast<u64>(cpu_image_.rgba.size());
        const bool ok = device_->UpdateTextureRegion(texture_, cpu_image_.rgba.data(), size, region);
        if (ok) cpu_dirty_ = false;
        return ok;
    }

    void UiOverlayModule::AddPass(RenderGraph& graph, const UiOverlayInputs& inputs)
    {
        if (!HasContent() || !device_) return;
        if (cpu_image_.rgba.empty()) PrepareCpuRaster();
        if (!EnsureGpuResources(width_, height_, inputs.output_format)) return;
        if (!UploadCpuImage()) return;

        struct PassData { RGResourceHandle output; };
        const ResourceHandle tex = texture_;
        const PipelineHandle pipe = pipeline_;
        const u32 cbIdx = inputs.current_buffer_index % 3;
        const u32 rw = inputs.render_width > 0 ? inputs.render_width : width_;
        const u32 rh = inputs.render_height > 0 ? inputs.render_height : height_;

        graph.AddPass<PassData>(
            "UiOverlay",
            RGPassType::Graphics,
            RGPassCategory::PostProcess,
            [inputs](PassData& data, RenderGraphBuilder& builder) {
                if (inputs.blit_output_rg.IsValid())
                    builder.Read(inputs.blit_output_rg, ResourceState::RenderTarget);
                data.output = builder.Write(inputs.backbuffer_rg, ResourceState::RenderTarget);
                RGRenderPassDesc rp;
                rp.colors.push_back({
                    .texture = data.output,
                    .loadOp = LoadAction::Load,
                    .storeOp = StoreAction::Store,
                    .clearColor = { math::v4{ 0, 0, 0, 1 } }
                });
                builder.DeclareRenderPass(rp);
            },
            [this, tex, pipe, cbIdx, rw, rh](const PassData&, RenderGraphContext& ctx) {
                auto cmd = ctx.cmdBuffer;
                DescData params[] = {
                    { 0, DescriptorType::SampledImage, tex, handles::INVALID_SAMPLER },
                    { 1, DescriptorType::Sampler, handles::INVALID_RESOURCE, sampler_ },
                };
                UpdateDesc(device_, descriptor_sets_[cbIdx], params, 2);
                cmd->SetViewport({{ 0, 0 }, { static_cast<float>(rw), static_cast<float>(rh) }, 0, 1 });
                cmd->SetScissor({{ 0, 0 }, { rw, rh }});
                cmd->BindGraphicsPipeline(pipe);
                const DescriptorSetHandle sets[] = { descriptor_sets_[cbIdx] };
                cmd->BindDescriptorSets(PipelineBindPoint::Graphics, layout_, 0, 1, sets, 0, nullptr);
                cmd->Draw(3, 0, 1, 0);
            });
    }
}
