"""Capture the 20 fixed Sponza receivers with the compiled diagnostic overlay."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[2]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('shader_root',type=Path,help='output from build.py')
    p.add_argument('output',type=Path,help='new capture directory')
    p.add_argument('--binary',type=Path,required=True,help='Vulkan Sponza test executable')
    p.add_argument('--sdf-cache',type=Path,required=True,help='prebuilt global SDF for this Sponza model')
    p.add_argument('--asset-dir',type=Path,default=REPO/'EngineTest/assets')
    p.add_argument('--samples',type=int,choices=(64,128,256,512,2048),default=256)
    p.add_argument('--static',action='store_true',help='use the reference camera throughout')
    p.add_argument('--frames',default='120,180,240,320,400',help='increasing subset of the five capture ordinals')
    p.add_argument('--timeout',default=1200,type=int)
    args=p.parse_args()
    if args.output.exists():p.error('choose a new capture directory')
    spec=json.loads((HERE/'points.json').read_text())
    frames=[int(f) for f in args.frames.split(',')]
    if not frames or sorted(set(frames))!=frames or not set(frames)<=set(spec['motion_ordinals']):
        p.error('choose an increasing subset of the configured capture ordinals')
    root=args.shader_root.resolve(strict=True)
    manifest=json.loads((root/'oracle-manifest.json').read_text())
    spv=root/'Engine/Graphics/Vulkan/shaders/Lumen/WorldBounceReference.comp.spv'
    if hashlib.sha256(spv.read_bytes()).hexdigest()!=manifest['oracle_spv_sha256']:
        p.error('instrumented shader SHA mismatch')
    lights=HERE/'sponza-sun.txt'
    config={
        'PRIMAL_SHADER_ROOT':str(root),'PRIMAL_SDF_CACHE_PATH':str(args.sdf_cache.resolve(strict=True)),
        'PRIMAL_TEST_ASSET_DIR':str(args.asset_dir.resolve(strict=True)),'PRIMAL_TEST_LIGHT_FILE':str(lights),
        'SPONZA_REFERENCE':'1','SPGI_CAM_LOCK':'1','PRIMAL_TEST_NATIVE_1080':'1','PRIMAL_RENDER_SCALE':'0.5',
        'PRIMAL_GI_FIXED_SCALE':'0.25','PRIMAL_TONE_ADAPT':'0','PRIMAL_TONE_EV':'0','PRIMAL_FIXED_DT':'0.016',
        'PRIMAL_VK_WORLD_LIGHTS':'1','PRIMAL_SC_OWNER_CARD_DIRECTORY':'1','PRIMAL_VK_LIGHT_SHADOW_PAGES':'16',
        'PRIMAL_VK_SUN_RECEIVER_CACHE':'1','PRIMAL_VK_SUN_SCREEN_CACHE':'1','PRIMAL_VK_SUN_DEPTH_REUSE':'1',
        'PRIMAL_VK_SUN_INTERVALS':'1','DDGI_RAY_SAMPLE':'7','DDGI_MEASURED_GEOMETRY':'1','SPGI_DDGI_VISIBILITY':'2',
        'PRIMAL_VK_WORLD_BOUNCE_SAMPLES':str(args.samples),'PRIMAL_VK_WORLD_BOUNCE_SPACING':'64',
        'PRIMAL_VK_WORLD_BOUNCE_REUSE':'1','PRIMAL_SC_BUDGET':'8','PRIMAL_GI_VIS_DIVISOR':'4',
        'PRIMAL_SC_RADIOSITY_STRIDE':'4','SPONZA_MAX_FRAMES':str(frames[-1]+2),
    }
    if not args.static:config['SPONZA_CAM_SCRIPT']='1'
    env={k:v for k,v in os.environ.items() if not k.startswith(('PRIMAL_','SC_','DDGI_','SPGI_','SPONZA_','LUMEN_COMPARE_','GI_'))}
    command=[sys.executable,str(REPO/'Tools/LumenCompare/capture.py'),'primal','--binary',str(args.binary.resolve(strict=True)),
             '--output',str(args.output.resolve()),'--raw-startup','--frames',args.frames,'--staging-mib','64',
             '--timeout',str(args.timeout),'--passes','WorldBounce.Work,WorldBounceReconstruct']
    result=subprocess.run(command,cwd=REPO,env=env|config)
    if args.output.is_dir():
        job={'instrumented_manifest':manifest,'command':command,'effective_engine_environment':config,
             'lights_sha256':hashlib.sha256(lights.read_bytes()).hexdigest()}
        (args.output/'oracle-job.json').write_text(json.dumps(job,indent=2)+'\n')
    return result.returncode

if __name__=='__main__':sys.exit(main())
