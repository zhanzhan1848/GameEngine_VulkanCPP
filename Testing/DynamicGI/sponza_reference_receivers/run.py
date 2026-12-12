"""Capture the 20 fixed Sponza receivers with the compiled diagnostic overlay."""
import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[2]

# Phase 0 in TestVulkanSponzaRenderGraph. The general art-direction preset
# has a different yaw (12 degrees) and sees sky at the ceiling receivers.
MOTION_START = '-12.5,1.7,-0.7,14,2'

def p1_sources(args, root, manifest, native, build):
    """Pin the overlay and resources actually selected for this invocation."""
    assets = args.asset_dir.resolve()
    lumen = root / build.REL
    if (manifest['reference_git_commit'] != build.REFERENCE or
            manifest['frozen_reference_input_sha256'] != build.REFERENCE_SHA256 or
            manifest['dispatch_shader_sha256'] != native.digest(HERE / 'measure.glsl') or
            manifest['spec_sha256'] != native.digest(HERE / 'points.json') or
            manifest['reconstruction_spv_sha256'] != native.digest(lumen / 'WorldBounceReconstruct.comp.spv') or
            manifest['oracle_spv_sha256'] != native.digest(lumen / 'WorldBounceReference.comp.spv')):
        raise ValueError('V5 receiver inputs do not match the diagnostic overlay')
    textures = sorted((assets / 'models/Sponza').glob('*.png')) + sorted(assets.glob('*.png'))
    return {'binary_sha256': native.digest(args.binary), 'model_sha256': native.digest(assets / 'Sponza.model'),
            'sdf_sha256': native.digest(args.sdf_cache), 'lights_sha256': native.digest(native.V5_SUN),
            'hdr_sha256': native.digest(assets / 'textures/hdr/sunset.hdr'),
            'textures': {p.relative_to(assets).as_posix(): native.digest(p) for p in textures},
            'shaders': native.shader_inputs(root, 'vulkan'),
            'observer_sha256': native.digest(REPO / 'Engine/Graphics/RenderGraph/LumenCompareCapture.h')}


def verify_p1_host(output, case, config, native, stress):
    log = (output / 'render.log').read_text(encoding='utf-8', errors='replace')
    failure = stress.FAILURE.search(log)
    if failure:
        raise ValueError(f'render log contains {failure[0]}')
    scene = native.scene_observation(log, 'vulkan')
    scene['v5'] = native.v5_observation(log, 'vulkan', config)
    if (not scene['adapter'] or (scene['meshes'], scene['proxies']) != (393, 393) or
            '[Part37] IBL wired to pipeline' not in log or
            '[WorldBounceReference] grid=30x17 cosine_samples=256 material=owner_card direct=world_snapshot' not in log):
        raise ValueError('missing V5 Sponza geometry, IBL or 256-sample world lighting')
    count = int(config['SPONZA_MAX_FRAMES'])
    actual = [(int(f), int(p)) for f, p in re.findall(r'\[CamScript\] frame=(\d+) phase=(\d+)', log)]
    expected = [(f, p) for p, f in enumerate((0, 120, 240, 300, 360))
                if 'SPONZA_CAM_SCRIPT' in config and f < count]
    if actual != expected:
        raise ValueError(f'camera phase mismatch: {actual} vs {expected}')
    poses = re.findall(r'\[Cam\] override ([^\r\n]+)', log)
    if poses != ([config['SPGI_CAM']] if 'SPGI_CAM' in config else []):
        raise ValueError('missing or unexpected camera override')
    trace = output / 'p1.jsonl'
    receipt = native.read_trace(trace, case, count)
    if receipt['sc_fallback'] or receipt['last_ticket'] != count:
        raise ValueError('P1 candidate fell back or did not submit all frames')
    for row in stress.checked_snapshots(trace):
        if row['event'] == 'submitted':
            stress.check_policy(row, 'vulkan', *native.CASES[case])
            if row['frame'] != row['ticket'] or row.get('debug_view') != 0 or row.get('cycle') != 0:
                raise ValueError('unexpected P1 frame, diagnostic view or switch cycle')
    stress.read_ppm(output / 'frame.ppm', scene['v5']['render_extent'])
    return {'scene': scene, 'ledger': receipt, 'trace_sha256': native.digest(trace),
            'render_log_sha256': native.digest(output / 'render.log')}


def run_p1(args, config, env, frames, manifest):
    # The general capture driver can terminate the host once its PPM exists.
    # Here the last two frames and the subsequent graphics drain are mandatory.
    sys.path.insert(0, str(REPO))
    from Tools.LumenCompare import capture
    from Tools.RenderBaseline import run_p1_native as native, run_p1_stress as stress
    from Testing.DynamicGI.sponza_reference_receivers import analyze, build

    output, root = args.output.resolve(), args.shader_root.resolve()
    output.mkdir(parents=True, exist_ok=False)
    trace, cache = output / 'p1.jsonl', output / 'v5-sdf.cache'
    sc, nanite = native.CASES[args.p1_case]
    config.update(PRIMAL_P1_SC=str(int(sc)), PRIMAL_P1_NANITE=str(int(nanite)), PRIMAL_P1_TRACE=str(trace),
                  PRIMAL_TEST_MODEL='Sponza.model', PRIMAL_SDF_CACHE_PATH=str(cache), RHI_TEST_PLATFORM='vulkan',
                  LUMEN_COMPARE_DIR=str(output), LUMEN_COMPARE_FRAMES=','.join(map(str, frames)),
                  LUMEN_COMPARE_PREP_VIEWS='0', LUMEN_COMPARE_RAW_STARTUP='1', LUMEN_COMPARE_STAGING_MIB='64',
                  LUMEN_COMPARE_PASSES='WorldBounce.Work,WorldBounceReconstruct',
                  SPONZA_CAPTURE=str(output / 'frame.ppm'), SPONZA_CAPTURE_FRAME=str(frames[-1]-1),
                  SPONZA_CAPTURE_DIR=str(output))
    env = {k: v for k, v in env.items() if not k.startswith(
        ('RHI_TEST_', 'FROXEL', 'SSR', 'SSGI_', 'SDF_', 'OFFLINE_SDF_', 'TONE_OFF'))}
    rerun = [sys.executable, str(Path(__file__).resolve()), str(root), str(output) + '-rerun',
             '--binary', str(args.binary.resolve()), '--sdf-cache', str(args.sdf_cache.resolve()),
             '--asset-dir', str(args.asset_dir.resolve()), '--p1-case', args.p1_case, '--samples', '256',
             '--frames', args.frames, '--timeout', str(args.timeout)] + (['--static'] if args.static else [])
    if args.hold_motion_start:
        rerun.append('--hold-motion-start')
    job = {'instrumented_manifest': manifest, 'command': [str(args.binary.resolve())], 'cwd': str(REPO),
           'effective_engine_environment': config, 'rerun_command': shlex.join(rerun), 'case': args.p1_case,
           'status': 'failed', 'p1_signed_off': False}
    try:
        inputs = p1_sources(args, root, manifest, native, build)
        capture.write(output / 'inputs.json', inputs)
        job.update(model_sha256=inputs['model_sha256'], binary_sha256=inputs['binary_sha256'],
                   inputs_sha256=native.digest(output / 'inputs.json'), sha=native.git('rev-parse', 'HEAD'),
                   worktree_dirty=bool(native.git('status', '--porcelain', '--untracked-files=normal')))
        native.prepare_v5_assets(args.asset_dir.resolve(), cache, job)
        if job['sdf_sha256'] != inputs['sdf_sha256']:
            raise ValueError('requested SDF differs from the V5 Sponza fixture')
        capture.write(output / 'oracle-job.json', job)
        with (output / 'render.log').open('wb') as log:
            result = subprocess.run(job['command'], cwd=REPO, env=env | config, timeout=args.timeout,
                                    stdout=log, stderr=subprocess.STDOUT)
        job['returncode'] = result.returncode
        if result.returncode:
            raise ValueError(f'Vulkan host exited with code {result.returncode}')
        if native.digest(cache) != job['sdf_sha256'] or p1_sources(args, root, manifest, native, build) != inputs:
            raise ValueError('V5 inputs changed during capture')
        job.update(verify_p1_host(output, args.p1_case, config, native, stress))
        identity = {k: job[k] for k in ('case', 'sha', 'worktree_dirty', 'inputs_sha256', 'scene')}
        metadata = {'engine': 'primal', 'frames': frames, 'raw_startup': True, 'raster_preparation_views': 0,
                    'binary_sha256': inputs['binary_sha256'], 'model_sha256': inputs['model_sha256'],
                    'command': job['command'], 'environment': config, 'p1': identity}
        capture.write(output / 'run.json', metadata)
        inventory = capture.inventory(output, 'primal')
        capture.write(output / 'inventory.json', inventory)
        if inventory['frames_present'] != frames or any(
                not row['complete'] or any(not item.get('verified') for item in row['resources'])
                for row in inventory['frames']):
            raise ValueError('missing or incomplete receiver frame')
        summary = analyze.analyze(output)
        capture.write(output / 'summary.json', summary)
        for frame in summary['frames']:
            if (frame['engine_frame'] != frame['ordinal'] - 1 or
                    any(r['shader_ordinal'] != frame['ordinal'] for r in frame['pixels']) or
                    frame['summary']['valid_surface_points'] != len(analyze.POINTS)):
                raise ValueError(f"incomplete V5 surfaces at ordinal {frame['ordinal']}: {frame['summary']['states']}")
        job.update(status='observed', full_schedule=frames == analyze.SPEC['motion_ordinals'],
                   summary_sha256=native.digest(output / 'summary.json'), measurements=summary['all_surfaces'])
        print(json.dumps(job['measurements'], indent=2))
        return 0
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        job['reason'] = str(exc)
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        capture.write(output / 'oracle-job.json', job)
        if cache.is_file() and native.digest(cache) == job.get('sdf_sha256'):
            cache.unlink()


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('shader_root',type=Path,help='output from build.py')
    p.add_argument('output',type=Path,help='new capture directory')
    p.add_argument('--binary',type=Path,required=True,help='Vulkan Sponza test executable')
    p.add_argument('--sdf-cache',type=Path,required=True,help='prebuilt global SDF for this Sponza model')
    p.add_argument('--asset-dir',type=Path,default=REPO/'EngineTest/assets')
    p.add_argument('--samples',type=int,choices=(64,128,256,512,2048),default=256)
    p.add_argument('--static',action='store_true',help='use the reference camera throughout')
    p.add_argument('--hold-motion-start',action='store_true',
                   help='P1 only, hold script phase zero (yaw 2 degrees) at every receiver ordinal')
    p.add_argument('--frames',default='120,180,240,320,400',help='increasing subset of the five capture ordinals')
    p.add_argument('--timeout',default=1200,type=int)
    p.add_argument('--p1-case',choices=('A','SC','Nanite','both'),
                   help='Vulkan P1 policy with V5 256-sample receiver verification and complete submission trace')
    args=p.parse_args(argv)
    if args.p1_case and (args.samples != 256 or args.timeout <= 0):
        p.error('P1 requires --samples 256 and a positive timeout')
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
    if args.hold_motion_start:
        if args.static or not args.p1_case:
            p.error('--hold-motion-start requires --p1-case and cannot be combined with --static')
        config['SPGI_CAM']=MOTION_START
    elif not args.static:config['SPONZA_CAM_SCRIPT']='1'
    env={k:v for k,v in os.environ.items() if not k.startswith(('PRIMAL_','SC_','DDGI_','SPGI_','SPONZA_','LUMEN_COMPARE_','GI_'))}
    if args.p1_case:
        return run_p1(args,config,env,frames,manifest)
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
