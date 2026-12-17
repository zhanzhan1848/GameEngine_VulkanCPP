# Sponza 原生像素的线性间接辐照度对照

该工具用 20 个固定的原生 GBuffer 像素验证一次漫反射间接辐照度 E。每个有效像素采两组独立打乱、旋转的 4096 条余弦方向，按真实 owner、primitive、材质和表面卡片积分。方向太阳的次级可见性使用完整场景 BVH。主射逃逸按引擎的独立天空积分契约给该反弹项贡献零。两个分估分别保留，其半差反映本次取样离散程度。

参考着色代码取自仓库提交 `50eb2787f6e18b72b7f4d501a7c27e0c828b663a`。构建脚本用 `git show` 读取该版本并核对源码摘要，在构建时提取独立测量用的函数。可给 `--product-root` 指定另一个候选的 shader 根。其源码和 SPIR-V 需能由当前 glslangValidator 逐字节重建。新输出目录只保存着色器二进制和清单。仓库保留测量扩展及参数，不保存展开的原版着色器或实机产物。

以下命令从仓库根目录执行。先将 `WORK` 设为可写的工作目录，`SPONZA_SDF` 设为当前 Sponza 模型生成的全局 SDF 缓存，`SPONZA_BINARY` 设为构建好的 Vulkan Sponza 可执行文件。需要 Python 3.10+、Git、glslangValidator、spirv-dis 和 spirv-val。

```sh
T=Testing/DynamicGI/sponza_reference_receivers
python3 "$T/build.py" "$WORK/receiver-shaders"
python3 "$T/run.py" "$WORK/receiver-shaders" "$WORK/run-256" \
    --binary "$SPONZA_BINARY" --sdf-cache "$SPONZA_SDF" --samples 256
python3 "$T/analyze.py" "$WORK/run-256" "$WORK/summary-256.json"
python3 "$T/run.py" "$WORK/receiver-shaders" "$WORK/run-128" \
    --binary "$SPONZA_BINARY" --sdf-cache "$SPONZA_SDF" --samples 128
python3 "$T/analyze.py" "$WORK/run-128" "$WORK/summary-128.json" --compare "$WORK/summary-256.json"
```

`points.json` 定义初始静止画面的五个区域及各四个像素。默认采集 120、180、240、320、400 号视图，运动时保持屏幕坐标固定。每个像素记录深度位、法线、原生 E、路径覆盖和方向光可见性无法确定的次数。产品数据使用原版 WorldBounceReconstruct 输出，在同一个原生像素中心坐标对 RGBA16F 纹理取四点线性采样。汇总给出各区域的线性 RGB RMSE、亮度 MAE 和分估半差。配对读回还会校验两个运行中的实际深度、法线和原生测量。脚本支持原始 capture 或现有 capture.py 工具生成的已校验 gzip 归档。

该专项需要 1920×1080、spacing 64 和每帧至少 500 个工作表 word。测量只占用工作表的诊断区，产品积分和纹理继续执行。支持精确序号的宿主会在指定采集帧执行额外测量。旧宿主只能按 16 相位筛选。性能测试使用常规产品着色器。
