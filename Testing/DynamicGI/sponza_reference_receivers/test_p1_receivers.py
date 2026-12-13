"""CPU-only checks for the V5 receiver policy and provenance contract."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from Testing.DynamicGI.sponza_reference_receivers import analyze, build, run
from Tools.RenderBaseline import run_p1_native as native, run_p1_stress as stress
from Tools.RenderBaseline.test_p1_stress import trace, write_trace


class TestP1Receivers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.assets = self.root / 'assets'
        self.overlay = self.root / 'overlay'
        self.binary = self.root / 'host'
        self.binary.write_bytes(b'host')
        self.cache = self.assets / 'Sponza_global_sdf.v3.cache'
        (self.assets / 'textures/hdr').mkdir(parents=True)
        self.cache.write_bytes(b'sdf')
        (self.assets / 'textures/hdr/sunset.hdr').write_bytes(b'hdr')
        (self.assets / 'Sponza.model').write_bytes(b'model')
        lumen = self.overlay / build.REL
        lumen.mkdir(parents=True)
        oracle, reconstruct = (lumen / f'WorldBounce{name}.comp.spv' for name in ('Reference', 'Reconstruct'))
        oracle.write_bytes(b'overlay')
        reconstruct.write_bytes(b'reconstruction')
        manifest = dict(reference_git_commit=build.REFERENCE, frozen_reference_input_sha256=build.REFERENCE_SHA256,
                        dispatch_shader_sha256=native.digest(run.HERE / 'measure.glsl'),
                        spec_sha256=native.digest(run.HERE / 'points.json'), frozen_measurement_functions_sha256='a'*64,
                        oracle_spv_sha256=native.digest(oracle), reconstruction_spv_sha256=native.digest(reconstruct))
        (self.overlay / 'oracle-manifest.json').write_text(json.dumps(manifest))

    def argv(self, name):
        return [str(self.overlay), str(self.root / name), '--binary', str(self.binary),
                '--asset-dir', str(self.assets), '--sdf-cache', str(self.cache)]

    def test_legacy_driver_and_argument_guards(self):
        with patch.object(run.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as host, \
             patch.dict(os.environ, PRIMAL_P1_SC='1', PRIMAL_P1_TRACE='stale'):
            self.assertEqual(run.main(self.argv('legacy') + ['--samples', '128']), 0)
        self.assertTrue(host.call_args.args[0][1].endswith('capture.py'))
        env = host.call_args.kwargs['env']
        self.assertEqual(env['PRIMAL_VK_WORLD_BOUNCE_SAMPLES'], '128')
        self.assertFalse(any(k.startswith('PRIMAL_P1_') for k in env))
        for bad in (['--samples', '128'], ['--timeout', '0'], ['--frames', '119'], ['--frames', '400,180']):
            with self.subTest(bad=bad), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                run.main(self.argv('bad') + ['--p1-case', 'A'] + bad)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            run.main(self.argv('assets') + ['--p1-case', 'both'])

    def frame(self, output, ordinal, problem):
        folder = output / f'frame-{ordinal}'
        folder.mkdir()
        work = bytearray(30 * 17 * 4)
        for i, (_, x, y) in enumerate(analyze.POINTS):
            stamp = 0 if problem == 'stale' else ordinal
            struct.pack_into('<5I', work, i * 100, 0xe1c00001 | i << 8, x | y << 16,
                             0x3f000000, 0x123456, stamp << 9)
            for part in range(4):
                struct.pack_into('<4fI', work, i * 100 + 20 * (part + 1),
                                 .1, .2, .3, 1., 0xa7000000 | i << 18 | part << 16)
        texture = struct.pack('<4e', .1, .2, .3, 1.) * (480 * 270)
        resources = [{'pass': 'WorldBounce.Work', 'name': 'receivers', 'status': 'captured',
                      'file': 'receivers.raw', 'bytes': len(work), 'source_offset': 0},
                     {'pass': 'WorldBounceReconstruct', 'name': 'WorldBounceReconstructed', 'status': 'captured',
                      'file': 'texture.raw', 'bytes': len(texture), 'width': 480, 'height': 270, 'depth': 1,
                      'source_x': 0, 'source_y': 0, 'bpp': 8, 'format': 55}]
        meta = dict(ordinal=ordinal, engine_frame=ordinal-1, complete=True,
                    completion_checked=problem != 'unconfirmed', resources=resources)
        (folder / 'capture.json').write_text(json.dumps(meta))
        (folder / 'receivers.raw').write_bytes(work)
        (folder / 'texture.raw').write_bytes(texture[:-1] if problem == 'short' else texture)

    def collect(self, case, name, *, static=False, hold=False, problem='', full=False):
        output = (self.root / name).resolve()
        real_digest = native.digest

        def digest(path):
            if path.name == 'Sponza.model':
                return 'b0c1f2d5e583508aab922c6e4c2c38cf2a564f952709f45827ac10d4c4757390'
            return real_digest(path)

        def host(command, *, env, cwd, timeout, stdout, stderr):
            self.assertEqual(command, [str(self.binary.resolve())])
            self.assertEqual(Path(env['LUMEN_COMPARE_DIR']), output)
            self.assertEqual(env['LUMEN_COMPARE_PASSES'], 'WorldBounce.Work,WorldBounceReconstruct')
            self.assertEqual(env['LUMEN_COMPARE_RAW_STARTUP'], '1')
            self.assertNotEqual(env['PRIMAL_SDF_CACHE_PATH'], str(self.cache.resolve()))
            self.assertEqual((env['PRIMAL_P1_SC'], env['PRIMAL_P1_NANITE']),
                             tuple(str(int(v)) for v in native.CASES[case]))
            self.assertNotIn('PRIMAL_P1_CYCLES', env)
            self.assertNotIn('SPONZA_TIMING_ONLY', env)
            self.assertEqual('SPONZA_CAM_SCRIPT' in env, not (static or hold))
            self.assertEqual(env.get('SPGI_CAM'), '-12.5,1.7,-0.7,14,2' if hold else None)
            self.assertEqual(env['PRIMAL_VK_WORLD_BOUNCE_SAMPLES'], '256')
            self.assertEqual(env['PRIMAL_VK_WORLD_BOUNCE_SPACING'], '64')
            frames = [int(f) for f in env['LUMEN_COMPARE_FRAMES'].split(',')]
            count = int(env['SPONZA_MAX_FRAMES'])
            self.assertEqual(count, frames[-1] + 2)
            samples = 128 if problem == 'samples' else 256
            log = ("[Part30.4] Loaded 393 meshes from Sponza.model\n[Part30.4] Scene proxies: 393\n"
                   "[VulkanDevice] Picked physical device: Test\n[Part37] IBL wired to pipeline\n"
                   "[Part37] IBL wired to pipeline\n"
                   f"[WorldLightFixture] loaded lights=1 file={env['PRIMAL_TEST_LIGHT_FILE']}\n"
                   f"[OfflineSDFMerger] Loaded cache: {env['PRIMAL_SDF_CACHE_PATH']}\n"
                   "[WorldGI.NativeExtent] image=1920x1080 desc=1920x1080\n[Pipeline] render=1920x1080\n"
                   f"[WorldBounceReference] grid=30x17 cosine_samples={samples} material=owner_card direct=world_snapshot\n")
            if hold and problem != 'pose':
                log += f"[Cam] override {env['SPGI_CAM']}\n"
            if not (static or hold) and problem != 'camera':
                log += ''.join(f'[CamScript] frame={f} phase={i}\n' for i, f in enumerate((0, 120, 240, 300, 360))
                               if f < count)
            stdout.write((log + ('VUID-vkCmdDispatch-01234' if problem == 'validation' else '')).encode())
            with patch.object(stress, 'IMAGE_WARMUP', count - 1):
                rows = trace(cycles=0, case='A' if problem == 'policy' else case)
            write_trace(Path(env['PRIMAL_P1_TRACE']), rows[:-1] if problem == 'drain' else rows)
            if problem == 'changed':
                self.binary.write_bytes(b'changed')
            (output / 'frame.ppm').write_bytes(b'P6\n1920 1080\n255\n' + b'\0' * (1920 * 1080 * 3 - 1) + b'\1')
            for ordinal in frames:
                self.frame(output, ordinal, problem)
            return subprocess.CompletedProcess(command, 0)

        args = self.argv(name) + ['--p1-case', case]
        if static:
            args.append('--static')
        if hold:
            args.append('--hold-motion-start')
        if not full:
            args += ['--frames', '120']
        with patch.dict(os.environ, PRIMAL_P1_CYCLES='9', SPONZA_TIMING_ONLY='1', SPONZA_CAM_SCRIPT='1'), \
             patch.object(native, 'git', side_effect=['1' * 40, '']), patch.object(native, 'digest', side_effect=digest), \
             patch.object(run.subprocess, 'run', side_effect=host) as runner, \
             redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            code = run.main(args)
        self.assertEqual(runner.call_count, 1)
        self.assertEqual(self.cache.read_bytes(), b'sdf')
        self.assertFalse((output / 'v5-sdf.cache').exists())
        job = json.loads((output / 'oracle-job.json').read_text())
        self.assertEqual(code, int(bool(problem)), job.get('reason'))
        self.assertEqual(job['status'], 'failed' if problem else 'observed')
        self.assertFalse(job['p1_signed_off'])
        return output, job

    def test_full_schedule_and_independent_policies(self):
        for case in native.CASES:
            output, job = self.collect(case, case, full=True)
            self.assertTrue(job['full_schedule'])
            self.assertEqual(job['measurements']['valid_surface_points'], 100)
            self.assertEqual(job['ledger']['completed_ticket'], 402)
            self.assertIn('--p1-case ' + case, job['rerun_command'])
            if case != 'A':
                summary = analyze.analyze(output, self.root / 'A/summary.json')
                self.assertEqual(summary['paired']['same_gbuffer'], 100)
                self.assertEqual(summary['paired']['native_reference_identical'], 100)
        output, job = self.collect('both', 'static', static=True, full=True)
        self.assertIn('--static', job['rerun_command'])
        with self.assertRaisesRegex(ValueError, 'trajectory'):
            analyze.analyze(output, self.root / 'A/summary.json')

    def test_motion_start_is_a_separate_verified_pose(self):
        ref, _ = self.collect('A', 'static', static=True)
        held, job = self.collect('A', 'held', hold=True)
        self.assertIn('--hold-motion-start', job['rerun_command'])
        with self.assertRaisesRegex(ValueError, 'trajectory'):
            analyze.analyze(held, ref / 'summary.json')
        self.collect('both', 'wrong-pose', hold=True, problem='pose')

    def test_partial_schedule_and_failed_evidence(self):
        _, job = self.collect('SC', 'partial')
        self.assertFalse(job['full_schedule'])
        for problem in ('samples', 'camera', 'validation', 'policy', 'drain', 'stale', 'unconfirmed', 'short', 'changed'):
            with self.subTest(problem=problem):
                self.collect('both', problem, problem=problem)


if __name__ == '__main__':
    unittest.main()
