$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PRIMAL_SHADER_PYTHON = 'python'
$env:PATH = "$(Split-Path -Parent $env:PRIMAL_CI_NAGA);$env:PATH"

# System32\bash.exe launches WSL. Git Bash shares MSBuild's Windows checkout.
$bash = (Resolve-Path (Join-Path (git --exec-path) '../../../bin/bash.exe')).Path
foreach ($script in 'Engine/Graphics/Vulkan/shaders/build_spv.sh', 'Engine/Graphics/Vulkan/shaders/Forward/build_spv.sh') {
    & $bash --noprofile --norc $script
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
& python scripts/build_vulkan_tangent_frame_spv.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# VirtualTextureSystem resolves its page-table update kernel from the test's
# working directory (the checkout root for TestSponzaVT).
New-Item -ItemType Directory -Force -Path Assets/Shaders | Out-Null
& glslangValidator --quiet -V EngineTest/assets/shaders/VTSys_UpdatePageTable.comp -o Assets/Shaders/VTSys_UpdatePageTable.comp.spv
exit $LASTEXITCODE
