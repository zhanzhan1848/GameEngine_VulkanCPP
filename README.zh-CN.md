[English](README.md) | [简体中文](README.zh-CN.md)

# Primal Engine

[![CI](https://github.com/zhanzhan1848/GameEngine_VulkanCPP/actions/workflows/ci.yml/badge.svg)](https://github.com/zhanzhan1848/GameEngine_VulkanCPP/actions/workflows/ci.yml)

AI 原生的 C++20 游戏引擎：渲染图（Render Graph）RHI 让同一套高层管线运行在
**Vulkan / Metal / Direct3D 12 / WebGPU（Dawn）** 四种图形 API 上。整个引擎核心可交叉编译为
WebAssembly——下面的演示都是在你浏览器里实时运行的。

> 开源的 Lumen 级全局光照参考实现（卡片化表面缓存、屏幕探针、WRC、DDGI、GlobalSDF，
> 共 48 个 compute shader）+ 四 API RHI 对等矩阵 + Nanite 风格虚拟化几何 +
> 稳定 C ABI 门面（约 320 个导出）+ WebGPU/WASM + MCP/CLI agent 接口。

![Primal Engine — Vulkan 后端动态 DDGI 全局光照渲染 Sponza 中庭](dynamic-ddgi-vulkan.jpg)

## 在线试玩——无需安装

所有演示都是真实引擎核心编译为 WASM 后的实时画面，不是录屏。

| 演示 | 内容 | 技术栈 |
|---|---|---|
| [WFC 程序化地牢生成](https://zhanzhan1848.github.io/GameEngine_VulkanCPP/wfc.html) | 波函数坍缩实时求解 + 即时渲染，Kenney 地牢 tile 集，多风格可组合 | WebGPU (Dawn) |
| [WebGPU 渲染 + DDGI 全局光照](https://zhanzhan1848.github.io/GameEngine_VulkanCPP/wasm.html) | 完整渲染图与 GI 管线装进单个 WASM 模块渲染 Sponza | WebGPU (Dawn) + Emscripten |
| [实时流体模拟](https://zhanzhan1848.github.io/GameEngine_VulkanCPP/fluid/index.html) | 爆炸 / 水流 / 拖尾爆发 / 集群辉光四个交互案例 | WebGL 2（移动端可跑） |
| [引擎整合 · Sponza 机器人](https://zhanzhan1848.github.io/GameEngine_VulkanCPP/#play) | 第三人称控制机器人，切换灯光、抛出光球、推开随风摆动的布帘 | WebGPU (Dawn) + Dynamic GI |

WFC、基础渲染和引擎整合需要支持 WebGPU 的浏览器。进入引擎整合后，用 WASD 移动，拖动鼠标转动视角，空格跳跃，E 切换灯光，Q 投掷光球，每局最多五次。用 J/L 左右转动太阳，I/K 升降太阳，R 重置场景。

引擎整合复用引擎内的 Jolt 角色控制器、刚体和柔体系统。场景与 Dynamic GI 演示共用 DDGI 和屏幕探针（SPGI），机器人和光球的间接光由 WorldBounce 计算。

## 核心特性

- **渲染图 RHI 跨四种图形 API**——一套高层管线由对等矩阵维护，在 Vulkan、Metal、
  D3D12、Dawn（WebGPU）上保持同步。
- **Lumen 级全局光照**——卡片化表面缓存、屏幕探针 GI、WRC、DDGI（静态 + 动态）、
  GlobalSDF，可作为可读的参考实现。
- **GPU-driven 渲染**——多阶段 compute 剔除 + DrawIndirect 提交，实测实时剔除
  17,000+ 动态点光源。
- **Nanite 风格虚拟化几何**——meshlet 管线 + 后台流送。
- **体积渲染**——Froxel 体积雾、Global SDF 遮挡、VSM/PCSS 体积阴影。
- **AI 原生工具链**——`primal` CLI + MCP 桥，架在稳定 C ABI 门面（约 320 个导出）上：
  AI agent 可以端到端地烘焙资产、搭建场景、渲染测试与诊断引擎。
- **生成式资产管线**——glTF/GLB 导入；AI 生成模型 → 自动骨骼绑定与蒙皮 →
  引擎可用的 cook 资产。
- **完整引擎配套**——Jolt 物理、Lua 脚本、GPU 粒子、WFC 程序化生成、Avalonia
  跨平台编辑器。

## 构建

前置要求：CMake ≥ 3.24、C++20 工具链、[Vulkan SDK](https://vulkan.lunarg.com/)
（Vulkan 后端）、[.NET 8 SDK](https://dotnet.microsoft.com/)（编辑器与 CLI 工具）。

```bash
git clone --recurse-submodules https://github.com/zhanzhan1848/GameEngine_VulkanCPP.git
cd GameEngine_VulkanCPP

# 引擎核心 + DLL 门面 + 离线执行器
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build -j

# Vulkan 后端 + 渲染测试（使用独立构建树）
cmake -S . -B build-vulkan -DCMAKE_BUILD_TYPE=Debug -DENABLE_VULKAN=ON
cmake --build build-vulkan -j

# Avalonia 编辑器 + primal CLI（C#）
dotnet build PrimalEditor_Avalonia/PrimalEditor_Avalonia.csproj -c DebugEditor
```

WASM 演示由 Emscripten 构建，CI 在每次 push 到 `dev` 时自动部署到 GitHub Pages。

## 仓库结构

| 路径 | 内容 |
|---|---|
| `Engine/` | 引擎核心（C++20）：RHI、渲染图、GI、物理、脚本 |
| `EngineDLL/` | 稳定 C ABI 门面（约 320 个导出） |
| `PrimalEditor_Avalonia/` | 跨平台编辑器（C# / Avalonia） |
| `Primal.CliFramework/`、`PrimalCli/`、`Tools/primal-mcp/` | AI/agent 接口：命令框架、CLI 客户端、MCP 桥 |
| `Tools/PrimalBuild/`、`Tools/PrimalEngineCli/` | 离线场景打包与引擎执行器 |
| `ContentTools/` | 离线资产烘焙（网格、纹理、GI） |
| `wasm/`、`wfc/`、`index.html` | WebGPU/WASM 演示页（部署到 GitHub Pages） |

## 致谢

本项目起步自 **Primal+** 覆盖层
（[TheGameEngineers/PrimalPlus](https://github.com/TheGameEngineers/PrimalPlus)）——
**Arash Khatami** 的 **Primal Engine** 的社区平台/API 扩展代码。Primal Engine 本体在他的
YouTube 频道 [Game Engine Series](https://www.youtube.com/c/gameengineseries)
（*Game Engine Programming* 系列）中直播构建——主源码并不公开，开发进展看视频更新。
此后两条线各自演进、方向渐异：本仓库长成了一个拥有 Vulkan/Metal/D3D12/WebGPU 渲染图、
Lumen 级全局光照、GPU-driven 剔除与 AI 原生工具链的完整引擎，上游则沿自己的路线继续前进。
没有那个教程系列，这一切都不会存在——感谢原作者！
