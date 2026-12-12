import assert from 'node:assert/strict';
import http from 'node:http';
import {mkdtemp, mkdir, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname, join, resolve} from 'node:path';
import test from 'node:test';
import {runInNewContext} from 'node:vm';
import {fileURLToPath} from 'node:url';
import {
    DEVTOOLS_PORT_RETRYABLE_CODES,
    DIAGNOSTIC_RESOLUTION,
    EXPECTED_MODE12_SPP,
    MODE_RUN_STATUS,
    buildAdapterProbeExpression,
    buildEngineAdapterObserver,
    buildChromeArgs,
    buildDiagnosticConfig,
    buildFailureSummary,
    buildModeRunUrl,
    buildModeRuns,
    buildSoftwareCompatSummary,
    buildUnavailableSummary,
    checkModeAdapter,
    checkEngineAdapter,
    classifyModeRunOutcome,
    classifyWebGPUAdapter,
    cleanupStaleChromeProfiles,
    computeWebGPUBrowserBudget,
    createWebGPUBrowserServer,
    detectFatalWebGPULog,
    finalizeAdapterVerificationSummary,
    formatDiagnosticsTail,
    getChromeExecutableCandidates,
    getModeTimeouts,
    isAllowedRemoteAssetUrl,
    isDiagnosticResolution,
    isSoftwareSyncBoundaryError,
    isUnavailableAdapterError,
    parseResolution,
    parseVerifyBrowserArgs,
    planAdapterModeRuns,
    readDevToolsActivePort,
    resolveChromeExecutable,
    rewriteDawnAssetsManifest,
    runIsolatedModeSessions,
    safeRemoveDirSync,
    shutdownVerifierResources,
    validateSessionAndReport,
} from './webgpu_browser_config.mjs';

test('resolveChromeExecutable respects CHROME_BIN override', () => {
    const bin = resolveChromeExecutable({
        platform: 'linux',
        env: {CHROME_BIN: '/custom/chrome'},
        existsSync: () => false,
    });
    assert.equal(bin, '/custom/chrome');
});

test('resolveChromeExecutable selects platform defaults for darwin/win32/linux', () => {
    const mac = resolveChromeExecutable({
        platform: 'darwin',
        env: {},
        existsSync: p => p.includes('Google Chrome.app'),
    });
    assert.equal(mac, '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome');

    const win = resolveChromeExecutable({
        platform: 'win32',
        env: {PROGRAMFILES: 'C:\\Program Files'},
        existsSync: p => p.endsWith('chrome.exe'),
    });
    assert.match(win, /chrome\.exe$/);

    const winPathHit = resolveChromeExecutable({
        platform: 'win32',
        env: {
            PROGRAMFILES: 'C:\\Program Files',
            'PROGRAMFILES(X86)': 'C:\\Program Files (x86)',
            LOCALAPPDATA: 'C:\\Users\\runner\\AppData\\Local',
            PATH: 'C:\\Tools\\Chrome;C:\\Windows\\System32',
        },
        existsSync: p => p === 'C:\\Tools\\Chrome\\chrome.exe',
    });
    assert.equal(winPathHit, 'C:\\Tools\\Chrome\\chrome.exe');

    const winCandidates = getChromeExecutableCandidates({
        platform: 'win32',
        env: {
            PROGRAMFILES: 'C:\\Program Files',
            'PROGRAMFILES(X86)': 'C:\\Program Files (x86)',
            LOCALAPPDATA: 'C:\\Users\\runner\\AppData\\Local',
            PATH: 'C:\\Custom\\Bin',
        },
    });
    assert.equal(winCandidates[0], 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe');
    assert.equal(winCandidates[1], 'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe');
    assert.equal(winCandidates[2], 'C:\\Users\\runner\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe');
    assert.ok(winCandidates.includes('C:\\Custom\\Bin\\chrome.exe'));
    assert.ok(winCandidates.includes('C:\\Custom\\Bin\\chrome'));

    const lin = resolveChromeExecutable({
        platform: 'linux',
        env: {},
        existsSync: p => p === '/usr/bin/google-chrome',
    });
    assert.equal(lin, '/usr/bin/google-chrome');
});

test('buildChromeArgs preserves macOS Metal and adapts Windows/Linux backends', () => {
    const macArgs = buildChromeArgs({platform: 'darwin', profile: '/tmp/p'});
    assert.ok(macArgs.includes('--use-angle=metal'));

    const winArgs = buildChromeArgs({platform: 'win32', profile: '/tmp/p'});
    assert.ok(winArgs.includes('--enable-unsafe-webgpu'));
    assert.ok(winArgs.some(a => a.startsWith('--use-angle=')));

    const linArgs = buildChromeArgs({platform: 'linux', profile: '/tmp/p'});
    assert.ok(linArgs.includes('--enable-unsafe-webgpu'));
    assert.ok(linArgs.includes('--enable-features=Vulkan'));
});

test('buildModeRuns covers mode 12 three tiers (256/128/64 spp) and mode 11 Sponza', () => {
    const runs = buildModeRuns({
        modes: [12, 11],
        tiers: ['high', 'balanced', 'constrained'],
    });
    assert.equal(runs.length, 6);
    assert.deepEqual(EXPECTED_MODE12_SPP, {high: 256, balanced: 128, constrained: 64});
    assert.equal(runs[0].mode, 12);
    assert.equal(runs[0].tier, 'high');
    assert.equal(runs[0].expectedSpp, 256);
    assert.equal(runs[3].mode, 11);
    assert.equal(runs[3].scene, 'sponza');
    for (const run of runs) {
        const base = 'http://127.0.0.1:9';
        assert.equal(new URL(buildModeRunUrl(base, run)).searchParams.get('world_gi'), null);
        const p1 = new URL(buildModeRunUrl(base, run, {sponzaWorldGI: true}));
        assert.equal(p1.searchParams.get('world_gi'), run.mode === 11 ? '1' : null);
        assert.equal(p1.searchParams.get('tier'), run.tier);
        assert.equal(p1.searchParams.has('p1_lifecycle'), false);
        assert.equal(p1.searchParams.has('p1_mode11'), false);
        const lifecycle = new URL(buildModeRunUrl(base, run, {sponzaWorldGI: true, p1Lifecycle: true}));
        assert.equal(lifecycle.searchParams.get('p1_mode11'), run.mode === 11 ? '1' : null);
        if (run.mode === 11)
            assert.throws(() => buildModeRunUrl(base, run, {p1Lifecycle: true}), /World GI/);
        assert.equal(lifecycle.searchParams.get('p1_lifecycle'),
            run.mode === 11 && run.tier === 'balanced' ? '1' : null);
    }
    assert.throws(() => buildModeRunUrl('http://127.0.0.1:9', runs[4], {p1Lifecycle: true}), /World GI/);
});

test('P1 observes the fulfilled engine device request and compares it with the high-performance probe', async () => {
    const info = {vendor: 'nvidia', architecture: 'turing', device: '', description: '', isFallbackAdapter: false};
    const window = {};
    const pending = Promise.resolve({adapterInfo: info});
    class GPUAdapter {
        info = info;
        requestDevice(desc) {
            assert.equal(this.info, info);
            return desc.reject ? Promise.reject(new Error('unsupported limits')) : pending;
        }
    }
    runInNewContext(buildEngineAdapterObserver(), {window, GPUAdapter});
    const adapter = new GPUAdapter();
    await assert.rejects(adapter.requestDevice({reject: true}), /unsupported limits/);
    assert.equal(window.__PRIMAL_DEVICE_ADAPTERS.length, 0);
    assert.equal(adapter.requestDevice({}), pending);
    await pending;
    const devices = window.__PRIMAL_DEVICE_ADAPTERS;
    assert.equal(devices.length, 1);
    const probe = {info, isFallbackAdapter: false};
    assert.equal(checkEngineAdapter(probe, devices).source, 'GPUDevice.adapterInfo');
    assert.equal(checkEngineAdapter(probe, devices).adapterName, 'nvidia turing');
    for (const candidate of [
        [], [...devices, ...devices], [{...devices[0], info: {}}],
        [{...devices[0], info: {...info, architecture: 'pascal'}}],
        [{...devices[0], isFallbackAdapter: true}], [{...devices[0], isFallbackAdapter: null}],
        [{...devices[0], source: 'preflight'}],
    ]) assert.throws(() => checkEngineAdapter(probe, candidate));
    const source = buildAdapterProbeExpression(1000, {highPerformance: true, allowFallback: false});
    const result = await runInNewContext(source, {
        setTimeout() {},
        navigator: {gpu: {requestAdapter(opts) {
            assert.equal(opts.powerPreference, 'high-performance');
            return Promise.resolve({info, limits: {}});
        }}},
    });
    assert.equal(result.available, true);
    assert.equal(result.adapter.isFallbackAdapter, false);
    assert.equal(checkEngineAdapter(result.adapter, devices).adapterKind, 'hardware');
});

test('P1 rejects duplicate tier runs before an earlier result can be overwritten', async () => {
    const run = {mode: 11, tier: 'high'};
    await assert.rejects(runIsolatedModeSessions({modeRuns: [run, {...run}], p1Lifecycle: true,
        runSingleMode: () => assert.fail('duplicate runs reached the browser')}), /Duplicate P1 browser mode/);
});

function checkP1QueueCounters(report, validate) {
    assert.equal(validate({...report, config: {...report.config, bounceSpacing: 128}}).valid, false);
    for (const field of ['bounceWorkgroupsCompleted', 'bounceTileRowsCompleted', 'bounceBatchesCompleted', 'bounceFramesCompleted']) {
        const expected = report.p1Queue[field];
        const queue = {...report.p1Queue};
        delete queue[field];
        assert.equal(validate({...report, p1Queue: queue}).valid, false, 'missing ' + field);
        for (const value of [null, false, true, -1, expected - 1, expected + 1, expected + 0.5,
            String(expected), [expected, expected], expected ? 2 * expected : 30]) {
            assert.equal(validate({...report, p1Queue: {...queue, [field]: value}}).valid, false,
                `${report.tier} ${field}=${JSON.stringify(value)}`);
        }
    }
}

test('P1 mode 11 requires the last queue callback and warms only High', () => {
    const sessionState = {visibilityState: 'visible', canvasWidth: 1280, canvasHeight: 720};
    for (const tier of ['high', 'constrained']) {
        const run = {mode: 11, tier};
        const report = {mode: 11, scene: 'sponza', passed: true, tier, requestedTier: tier,
            worldGIEnabled: true, validationErrorCount: 0, deviceLost: false,
            width: 1280, height: 720, internalWidth: 2560, internalHeight: 1440,
            config: {bounceSamples: EXPECTED_MODE12_SPP[tier], bounceSpacing: 64}, framesRendered: 30,
            p1Queue: {completedFrame: 30, bounceWarmup: tier === 'high',
                bounceWorkgroupsCompleted: tier === 'high' ? 27600 : 0,
                bounceTileRowsCompleted: tier === 'high' ? 690 : 0,
                bounceBatchesCompleted: tier === 'high' ? 360 : 0,
                bounceFramesCompleted: tier === 'high' ? 30 : 0}};
        const validate = r => validateSessionAndReport(run, {report: r, sessionState, p1Lifecycle: true});
        assert.deepEqual(validate(report).errors, []);
        checkP1QueueCounters(report, validate);
        const old = {...report};
        delete old.p1Queue;
        assert.equal(validateSessionAndReport(run, {report: old, sessionState}).valid, true);
        assert.equal(validate(old).valid, false);
        for (const patch of [{completedFrame: 29}, {completedFrame: '30'}, {bounceWarmup: tier !== 'high'},
            {bounceWarmup: 1}, {bounceWarmup: undefined}]) {
            assert.equal(validate({...report, p1Queue: {...report.p1Queue, ...patch}}).valid, false);
        }
        for (const patch of [{framesRendered: 31}, {deviceLost: true}, {validationErrorCount: 1},
            {internalWidth: 1280}]) assert.equal(validate({...report, ...patch}).valid, false);
    }
});

test('P1 requires active triple-buffered Dawn atlases, output resize and Fusion fallback in one run', () => {
    const run = {mode: 11, scene: 'sponza', tier: 'balanced', expectedSpp: null};
    const sessionState = {visibilityState: 'visible', canvasWidth: 1280, canvasHeight: 720};
    const atlas = n => ({handle: String(n), format: 'rgba16f', width: 2048, height: 2048, logicalBytes: 33554432});
    const frames = Array.from({length: 15}, (_, i) => {
        const slot = i % 3, small = i >= 3 && i < 12, fallback = i >= 6 && i < 9;
        const width = small ? 960 : 1280, height = small ? 540 : 720;
        return {frame: 90 + i, slot, width, height, canvasWidth: width, canvasHeight: height,
            indirectActive: true, noDirect: atlas(10 + slot), indirect: atlas(20 + slot),
            world: '9007199254740993', ddgi: fallback ? '31' : '9007199254740993',
            spgi: fallback ? '32' : '9007199254740993'};
    });
    const report = {mode: 11, scene: 'sponza', passed: true, tier: 'Balanced', requestedTier: 'Balanced',
        worldGIEnabled: true, validationErrorCount: 0, deviceLost: false, config: {bounceSamples: 128, bounceSpacing: 64},
        width: 1280, height: 720, internalWidth: 2560, internalHeight: 1440, framesRendered: 108,
        p1Queue: {completedFrame: 108, bounceWarmup: false,
            bounceWorkgroupsCompleted: 0, bounceTileRowsCompleted: 0, bounceBatchesCompleted: 0, bounceFramesCompleted: 0},
        p1Lifecycle: {scope: 'mode11-output-and-fusion', frames}};
    const validate = r => validateSessionAndReport(run, {report: r, sessionState, p1Lifecycle: true});
    assert.deepEqual(validate(report).errors, []);
    checkP1QueueCounters(report, validate);
    for (const change of [
        r => { delete r.p1Lifecycle; },
        r => { delete r.p1Queue; },
        r => { r.p1Queue.completedFrame = 107; },
        r => { r.p1Queue.bounceWarmup = true; },
        r => { r.worldGIEnabled = false; },
        r => { r.tier = 'High'; },
        r => { r.config.bounceSamples = 64; },
        r => { r.framesRendered = 30; },
        r => { r.p1Lifecycle.frames.pop(); },
        r => { r.p1Lifecycle.frames[3].width = 1280; },
        r => { r.p1Lifecycle.frames[12].canvasWidth = 960; },
        r => { r.p1Lifecycle.frames[6].ddgi = frames[0].world; },
        r => { r.p1Lifecycle.frames[9].spgi = '32'; },
        r => { r.p1Lifecycle.frames[4].indirectActive = false; },
        r => { r.p1Lifecycle.frames[5].noDirect.logicalBytes = 0; },
        r => { r.p1Lifecycle.frames[1].indirect.format = 'bgra8'; },
        r => { r.p1Lifecycle.frames[13].indirect.handle = '18446744073709551615'; },
        r => { for (const f of r.p1Lifecycle.frames) f.indirect.handle = f.noDirect.handle; },
        r => { for (const f of r.p1Lifecycle.frames) f.noDirect.handle = '31'; },
    ]) {
        const bad = structuredClone(report);
        change(bad);
        assert.equal(validate(bad).valid, false, String(change));
    }
});

test('parseVerifyBrowserArgs supports single-tier diagnostic 256x144 + low spp', () => {
    assert.deepEqual(parseResolution('256x144'), {width: 256, height: 144, label: '256x144'});
    assert.equal(isDiagnosticResolution(DIAGNOSTIC_RESOLUTION), true);

    const parsed = parseVerifyBrowserArgs(
        ['/tmp/deploy', '/tmp/out', 'constrained', '12', '256x144', '64'],
        {env: {}},
    );
    assert.deepEqual(parsed.tiers, ['constrained']);
    assert.deepEqual(parsed.modes, [12]);
    assert.equal(parsed.resolution.label, '256x144');
    assert.equal(parsed.sppOverride, 64);
    assert.equal(parsed.windowSize, '256,144');
    assert.ok(parsed.diagnosticConfig);
    assert.equal(parsed.diagnosticConfig.enabled, true);
    assert.equal(parsed.diagnosticConfig.note, 'diagnostic config (not P0 spec)');
    assert.equal(parsed.diagnosticConfig.resolution, '256x144');

    const diagRuns = buildModeRuns({
        modes: [12],
        tiers: ['constrained'],
        sppOverride: 64,
        resolution: '256x144',
    });
    assert.equal(diagRuns.length, 1);
    assert.equal(diagRuns[0].expectedSpp, 64);
    assert.equal(diagRuns[0].width, 256);
    assert.equal(diagRuns[0].height, 144);
    assert.equal(diagRuns[0].diagnostic, true);

    const url = buildModeRunUrl('http://127.0.0.1:9', diagRuns[0], {
        resolution: parsed.resolution,
        sppOverride: 64,
    });
    assert.match(url, /mode=12/);
    assert.match(url, /tier=constrained/);
    assert.match(url, /width=256/);
    assert.match(url, /height=144/);
    assert.match(url, /spp=64/);
    assert.match(url, /diagnostic=1/);

    assert.equal(buildDiagnosticConfig({
        resolution: '1440x900',
        tiers: ['high', 'balanced', 'constrained'],
        modes: [12, 11],
    }), null);
});

test('classifyWebGPUAdapter distinguishes hardware, software_only, and unavailable', () => {
    assert.deepEqual(classifyWebGPUAdapter(null), {
        adapterKind: 'none',
        adapterName: 'none',
        qualificationStatus: 'unavailable',
    });

    const swFallback = classifyWebGPUAdapter({
        isFallbackAdapter: true,
        info: {vendor: 'google', architecture: '', device: '', description: 'SwiftShader'},
    });
    assert.equal(swFallback.adapterKind, 'software');
    assert.equal(swFallback.qualificationStatus, 'software_only');
    assert.match(swFallback.adapterName, /SwiftShader/i);

    const lavapipe = classifyWebGPUAdapter({
        isFallbackAdapter: false,
        info: {vendor: 'mesa', architecture: '', device: 'llvmpipe', description: 'llvmpipe (LLVM 17.0.6, 256 bits)'},
    });
    assert.equal(lavapipe.adapterKind, 'software');
    assert.equal(lavapipe.qualificationStatus, 'software_only');

    const hw = classifyWebGPUAdapter({
        isFallbackAdapter: false,
        info: {vendor: 'apple', architecture: 'metal-3', device: 'apple-m4-pro', description: 'Apple M4 Pro'},
    });
    assert.equal(hw.adapterKind, 'hardware');
    assert.equal(hw.qualificationStatus, 'hardware');
    assert.equal(hw.adapterName, 'Apple M4 Pro');
});

test('validateSessionAndReport checks visibility, canvas size, spp, report.passed, and validation errors', () => {
    const mode12High = {mode: 12, tier: 'high', scene: 'world_gi', expectedSpp: 256};
    const okResult = validateSessionAndReport(mode12High, {
        sessionState: {visibilityState: 'visible', canvasWidth: 1280, canvasHeight: 720},
        report: {passed: true, config: {bounceSamples: 256}},
        validationErrors: [],
    });
    assert.equal(okResult.valid, true);
    assert.equal(okResult.actualSpp, 256);
    assert.deepEqual(okResult.errors, []);

    const hiddenRes = validateSessionAndReport(mode12High, {
        sessionState: {visibilityState: 'hidden', canvasWidth: 1280, canvasHeight: 720},
        report: {passed: true, spp: 256},
        validationErrors: [],
    });
    assert.equal(hiddenRes.valid, false);
    assert.ok(hiddenRes.errors.some(e => e.includes('visibilityState')));

    const zeroCanvasRes = validateSessionAndReport(mode12High, {
        sessionState: {visibilityState: 'visible', canvasWidth: 0, canvasHeight: 720},
        report: {passed: true, spp: 256},
        validationErrors: [],
    });
    assert.equal(zeroCanvasRes.valid, false);
    assert.ok(zeroCanvasRes.errors.some(e => e.includes('canvas')));

    const wrongSppRes = validateSessionAndReport(mode12High, {
        sessionState: {visibilityState: 'visible', canvasWidth: 1280, canvasHeight: 720},
        report: {passed: true, config: {bounceSamples: 64}},
        validationErrors: [],
    });
    assert.equal(wrongSppRes.valid, false);
    assert.ok(wrongSppRes.errors.some(e => e.includes('spp')));

    const valErrRes = validateSessionAndReport(
        {mode: 11, tier: 'high', scene: 'sponza', expectedSpp: null},
        {
            sessionState: {visibilityState: 'visible', canvasWidth: 1280, canvasHeight: 720},
            report: {passed: true},
            validationErrors: ['WebGPU validation error: invalid bind group'],
        },
    );
    assert.equal(valErrRes.valid, false);
    assert.ok(valErrRes.errors.some(e => e.includes('validation')));
});

test('buildAdapterProbeExpression includes navigator.gpu check and timeout guard', () => {
    const expr = buildAdapterProbeExpression(12345);
    assert.match(expr, /navigator\.gpu/);
    assert.match(expr, /requestAdapter/);
    assert.match(expr, /12345/);
    assert.match(expr, /forceFallbackAdapter/);
});

test('buildUnavailableSummary produces structured unavailable receipt payload', () => {
    const summary = buildUnavailableSummary({
        platform: 'linux',
        userAgent: 'HeadlessChrome/130.0',
        reason: 'navigator.gpu.requestAdapter() timed out after 15000ms',
        consoleLogs: ['[warning] WebGPU disabled'],
        pageErrors: [],
        validationErrors: [],
    });
    assert.equal(summary.passed, false);
    assert.equal(summary.status, 'unavailable');
    assert.equal(summary.adapterKind, 'none');
    assert.equal(summary.adapterName, 'none');
    assert.equal(summary.qualificationStatus, 'unavailable');
    assert.equal(summary.browserAdapter, null);
    assert.match(summary.reason, /timed out/i);
    assert.deepEqual(summary.consoleLogs, ['[warning] WebGPU disabled']);
    assert.deepEqual(summary.runs, {});
});

test('buildFailureSummary preserves software adapter diagnostics on timeout or page error', () => {
    const swAdapter = {
        isFallbackAdapter: true,
        info: {vendor: 'google', description: 'SwiftShader'},
    };
    const summary = buildFailureSummary({
        platform: 'linux',
        userAgent: 'HeadlessChrome/130.0',
        adapterInfo: swAdapter,
        reason: 'Timed out waiting for WebGPU report (mode=12, tier=high)',
        failedRun: 'mode12_high',
        consoleLogs: ['[log] init wasm', '[error] shader compile stalled'],
        pageErrors: ['Uncaught RuntimeError: memory access out of bounds'],
        validationErrors: ['WebGPU validation error: shader module invalid'],
        runs: {},
    });
    assert.equal(summary.passed, false);
    assert.equal(summary.status, 'failed');
    assert.equal(summary.adapterKind, 'software');
    assert.equal(summary.qualificationStatus, 'software_only');
    assert.equal(summary.failedRun, 'mode12_high');
    assert.match(summary.reason, /Timed out/);
    assert.equal(summary.pageErrors.length, 1);
    assert.equal(summary.consoleLogs.length, 2);

    const diag = formatDiagnosticsTail({
        consoleLogs: summary.consoleLogs,
        pageErrors: summary.pageErrors,
        validationErrors: summary.validationErrors,
    });
    assert.match(diag, /shader compile stalled/);
    assert.match(diag, /memory access out of bounds/);
    assert.match(diag, /shader module invalid/);
});

test('detectFatalWebGPULog matches fatal device/init errors and ignores benign logs', () => {
    assert.ok(detectFatalWebGPULog('Failed to create device: Required limit (8) is greater than the supported limit (4).'));
    assert.ok(detectFatalWebGPULog('[DawnDevice] Device lost (FailedCreation): limit exceeded'));
    assert.ok(detectFatalWebGPULog('[DawnDevice] Device lost (Unknown): A valid external Instance reference no longer exists.'));
    assert.ok(detectFatalWebGPULog('A valid external Instance reference no longer exists.'));
    assert.ok(detectFatalWebGPULog('Aborted(Unexpected failure in GPUShaderModule.getCompilationInfo().)'));
    assert.ok(detectFatalWebGPULog('[DawnCommandBuffer] WaitForCompletion timed out'));
    assert.ok(detectFatalWebGPULog('[DawnDevice] Failed to get device'));
    assert.ok(detectFatalWebGPULog('Failed to initialize Mode 12 (WebGPU World GI Suite)'));
    assert.ok(detectFatalWebGPULog('Failed to initialize Mode 11'));
    assert.equal(detectFatalWebGPULog('[DawnDevice] capability unsupported on adapter SwiftShader -> activating fallback'), null);
    assert.equal(detectFatalWebGPULog('=== Dawn WebGPU WASM ==='), null);
});

test('planAdapterModeRuns preserves full hardware order and prioritizes light tiers on software', () => {
    const hwClass = classifyWebGPUAdapter({
        isFallbackAdapter: false,
        info: {vendor: 'apple', description: 'Apple M4 Pro'},
    });
    const hwPlan = planAdapterModeRuns({
        adapterClass: hwClass,
        modes: [12, 11],
        tiers: ['high', 'balanced', 'constrained'],
    });
    assert.equal(hwPlan.allowSoftwareCompatBoundary, false);
    assert.equal(hwPlan.runs.length, 6);
    assert.deepEqual(
        hwPlan.runs.map(r => `${r.mode}_${r.tier}`),
        ['12_high', '12_balanced', '12_constrained', '11_high', '11_balanced', '11_constrained'],
    );
    assert.deepEqual(
        hwPlan.runs.slice(0, 3).map(r => r.expectedSpp),
        [256, 128, 64],
    );

    const swClass = classifyWebGPUAdapter({
        isFallbackAdapter: true,
        info: {vendor: 'google', description: 'Google SwiftShader'},
    });
    const swPlan = planAdapterModeRuns({
        adapterClass: swClass,
        modes: [12, 11],
        tiers: ['high', 'balanced', 'constrained'],
    });
    assert.equal(swPlan.allowSoftwareCompatBoundary, true);
    assert.equal(swPlan.runs.length, 6);
    assert.deepEqual(
        swPlan.runs.map(r => `${r.mode}_${r.tier}`),
        ['12_constrained', '12_balanced', '12_high', '11_constrained', '11_balanced', '11_high'],
    );
});

test('isSoftwareSyncBoundaryError matches timeout/device-lost/abort and rejects validation errors', () => {
    assert.equal(isSoftwareSyncBoundaryError('Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out'), true);
    assert.equal(isSoftwareSyncBoundaryError('Fatal WebGPU init error: [DawnDevice] Device lost (Unknown): A valid external Instance reference no longer exists.'), true);
    assert.equal(isSoftwareSyncBoundaryError('Fatal WebGPU init error: Aborted(Unexpected failure in GPUShaderModule.getCompilationInfo().)'), true);
    assert.equal(isSoftwareSyncBoundaryError('Timed out waiting for WebGPU report (mode=12, tier=high)'), true);
    assert.equal(isSoftwareSyncBoundaryError('WebGPU validation errors: invalid bind group'), false);
    assert.equal(isSoftwareSyncBoundaryError('Expected spp=256 for mode 12 tier=high, got 64'), false);
});

test('buildSoftwareCompatSummary records software_only compatibility boundary and verified runs', () => {
    const swAdapter = {
        isFallbackAdapter: true,
        info: {vendor: 'google', description: 'Google SwiftShader'},
        limits: {maxStorageTexturesPerShaderStage: 4},
    };
    const runs = {
        mode12_constrained: {
            mode: 12,
            scene: 'world_gi',
            tier: 'constrained',
            expectedSpp: 64,
            actualSpp: 64,
            sessionState: {visibilityState: 'visible', canvasWidth: 1280, canvasHeight: 720},
            timings: {rafMs: 32.0, cpuMs: 18.0, gpuMs: null},
            report: {passed: true, config: {bounceSamples: 64}, capabilityFallback: true, storageTextures8SlotSupported: false},
            validationErrors: [],
            validationPassed: true,
        },
        mode12_high: {
            mode: 12,
            scene: 'world_gi',
            tier: 'high',
            expectedSpp: 256,
            actualSpp: null,
            validationErrors: [],
            validationPassed: false,
            softwareBoundaryExceeded: true,
            failureReason: 'Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out',
        },
    };
    const boundaryRuns = [
        {
            runKey: 'mode12_high',
            mode: 12,
            tier: 'high',
            expectedSpp: 256,
            reason: 'Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out',
        },
    ];
    const summary = buildSoftwareCompatSummary({
        platform: 'linux',
        userAgent: 'HeadlessChrome/130.0',
        adapterInfo: swAdapter,
        runs,
        softwareBoundaryRuns: boundaryRuns,
        deviceInitialized: true,
        consoleLogs: ['[DawnDevice] capability unsupported on adapter google swiftshader'],
        pageErrors: [],
        validationErrors: [],
    });
    assert.equal(summary.passed, true);
    assert.equal(summary.status, 'software_compat');
    assert.equal(summary.adapterKind, 'software');
    assert.equal(summary.qualificationStatus, 'software_only');
    assert.equal(summary.mode12TiersVerified, 1);
    assert.equal(summary.deviceInitialized, true);
    assert.equal(summary.softwareCompatibilityBoundary.exceeded, true);
    assert.equal(summary.softwareCompatibilityBoundary.runs.length, 1);
    assert.equal(summary.softwareCompatibilityBoundary.runs[0].runKey, 'mode12_high');
});

test('safeRemoveDirSync uses recursive force rmSync and swallows ENOTEMPTY cleanup errors', () => {
    let capturedArgs = null;
    safeRemoveDirSync('/tmp/primal-webgpu-chrome-123', (p, opts) => {
        capturedArgs = {p, opts};
        const err = new Error('ENOTEMPTY: directory not empty, rmdir /tmp/primal-webgpu-chrome-123/Default');
        err.code = 'ENOTEMPTY';
        throw err;
    });
    assert.equal(capturedArgs.p, '/tmp/primal-webgpu-chrome-123');
    assert.deepEqual(capturedArgs.opts, {recursive: true, force: true});
});

test('buildAdapterProbeExpression queries maxStorageTexturesPerShaderStage', () => {
    const expr = buildAdapterProbeExpression(15000);
    assert.match(expr, /maxStorageTexturesPerShaderStage/);
});

test('isAllowedRemoteAssetUrl allows r2.dev HTTPS hosts and blocks arbitrary origins', () => {
    assert.equal(
        isAllowedRemoteAssetUrl('https://pub-e0a46516544c4038bea407d5fe82f92a.r2.dev/sha256/abc/Sponza_Roof_normal.png'),
        true,
    );
    assert.equal(isAllowedRemoteAssetUrl('https://evil.example.com/Sponza_Roof_normal.png'), false);
    assert.equal(isAllowedRemoteAssetUrl('file:///etc/passwd'), false);
    assert.equal(isAllowedRemoteAssetUrl('http://127.0.0.1:8080/asset.png'), false);
    assert.equal(
        isAllowedRemoteAssetUrl('http://127.0.0.1:8080/asset.png', {allowHttpLoopback: true}),
        true,
    );
});

test('rewriteDawnAssetsManifest prefers matching local assets and proxies remote R2 assets', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'primal-manifest-rewrite-'));
    try {
        const localDir = join(workDir, 'assets', 'models', 'Sponza');
        await mkdir(localDir, {recursive: true});
        const localPng = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
        await writeFile(join(localDir, 'Sponza_Roof_normal.png'), localPng);
        // Write a size-mismatched local file to verify fallback to proxy.
        await writeFile(join(localDir, 'Sponza_Floor_normal.png'), Buffer.from([1, 2]));

        const manifestSrc = `// Generated manifest
window.DAWN_ASSETS = [
  {
    "url": "https://pub-e0a46516544c4038bea407d5fe82f92a.r2.dev/sha256/aaa/Sponza_Roof_normal.png",
    "fsPath": "/assets/models/Sponza/Sponza_Roof_normal.png",
    "sha256": "deadbeef",
    "size": ${localPng.length},
    "gzip": {
      "url": "https://pub-e0a46516544c4038bea407d5fe82f92a.r2.dev/sha256/bbb/Sponza_Roof_normal.png.gz",
      "size": 5
    }
  },
  {
    "url": "https://pub-e0a46516544c4038bea407d5fe82f92a.r2.dev/sha256/ccc/Sponza_Floor_normal.png",
    "fsPath": "/assets/models/Sponza/Sponza_Floor_normal.png",
    "sha256": "cafebabe",
    "size": 1024
  }
];
window.DAWN_GI_INPUTS = [
  {
    "url": "https://pub-e0a46516544c4038bea407d5fe82f92a.r2.dev/sha256/ddd/SponzaTangentFrames.model",
    "fsPath": "/assets/SponzaTangentFrames.model",
    "sha256": "01234567",
    "size": 2048,
    "gzip": {
      "url": "https://pub-e0a46516544c4038bea407d5fe82f92a.r2.dev/sha256/eee/SponzaTangentFrames.model.gz",
      "size": 512
    }
  }
];
`;

        const rewritten = rewriteDawnAssetsManifest(manifestSrc, {
            localAssetRoots: [workDir],
        });
        const sandboxWindow = {};
        new Function('window', rewritten)(sandboxWindow);

        assert.equal(sandboxWindow.DAWN_ASSETS.length, 2);
        const roof = sandboxWindow.DAWN_ASSETS[0];
        assert.equal(roof.url, '/__local_asset/assets/models/Sponza/Sponza_Roof_normal.png');
        assert.equal(roof.gzip, undefined);
        assert.equal(roof.sha256, 'deadbeef');
        assert.equal(roof.size, localPng.length);

        const floor = sandboxWindow.DAWN_ASSETS[1];
        assert.equal(
            floor.url,
            '/__asset_proxy?url=' + encodeURIComponent('https://pub-e0a46516544c4038bea407d5fe82f92a.r2.dev/sha256/ccc/Sponza_Floor_normal.png'),
        );
        assert.equal(floor.sha256, 'cafebabe');

        assert.equal(sandboxWindow.DAWN_GI_INPUTS.length, 1);
        const tangent = sandboxWindow.DAWN_GI_INPUTS[0];
        assert.equal(
            tangent.url,
            '/__asset_proxy?url=' + encodeURIComponent('https://pub-e0a46516544c4038bea407d5fe82f92a.r2.dev/sha256/ddd/SponzaTangentFrames.model'),
        );
        assert.equal(
            tangent.gzip.url,
            '/__asset_proxy?url=' + encodeURIComponent('https://pub-e0a46516544c4038bea407d5fe82f92a.r2.dev/sha256/eee/SponzaTangentFrames.model.gz'),
        );
        assert.equal(tangent.gzip.size, 512);
    } finally {
        await rm(workDir, {recursive: true, force: true});
    }
});

test('createWebGPUBrowserServer serves local assets, rewrites manifest, and proxies remote assets with CORS and Range support', async () => {
    const deployDir = await mkdtemp(join(tmpdir(), 'primal-webgpu-server-'));
    const remoteBytes = Buffer.from('PNG-REMOTE-TEXTURE-PAYLOAD-0123456789');
    const localBytes = Buffer.from('PNG-LOCAL-TEXTURE-PAYLOAD');

    // Mock upstream server intentionally omitting Access-Control-Allow-Origin (simulating r2.dev).
    const upstream = http.createServer((req, res) => {
        if (req.url === '/sha256/abc/Sponza_Roof_normal.png') {
            const range = req.headers.range;
            if (range) {
                const m = /^bytes=(\d+)-(\d+)$/.exec(range);
                if (m) {
                    const start = Number(m[1]);
                    const end = Math.min(Number(m[2]), remoteBytes.length - 1);
                    const slice = remoteBytes.subarray(start, end + 1);
                    res.writeHead(206, {
                        'Content-Type': 'image/png',
                        'Content-Length': String(slice.length),
                        'Content-Range': `bytes ${start}-${end}/${remoteBytes.length}`,
                        'Accept-Ranges': 'bytes',
                    });
                    res.end(slice);
                    return;
                }
            }
            res.writeHead(200, {
                'Content-Type': 'image/png',
                'Content-Length': String(remoteBytes.length),
                'Accept-Ranges': 'bytes',
            });
            res.end(remoteBytes);
            return;
        }
        res.writeHead(404);
        res.end('Not found');
    });

    await new Promise(r => upstream.listen(0, '127.0.0.1', r));
    const upstreamPort = upstream.address().port;
    const remoteUrl = `http://127.0.0.1:${upstreamPort}/sha256/abc/Sponza_Roof_normal.png`;

    let server;
    try {
        await mkdir(join(deployDir, 'assets', 'models', 'Sponza'), {recursive: true});
        await writeFile(join(deployDir, 'assets', 'models', 'Sponza', 'Local_Albedo.png'), localBytes);
        await writeFile(
            join(deployDir, 'dawn_assets_manifest.js'),
            `window.DAWN_ASSETS = [
  {
    "url": "${remoteUrl}",
    "fsPath": "/assets/models/Sponza/Sponza_Roof_normal.png",
    "sha256": "abc",
    "size": ${remoteBytes.length}
  },
  {
    "url": "http://127.0.0.1:${upstreamPort}/sha256/def/Local_Albedo.png",
    "fsPath": "/assets/models/Sponza/Local_Albedo.png",
    "sha256": "def",
    "size": ${localBytes.length}
  }
];
`,
        );

        server = createWebGPUBrowserServer({
            deployDir,
            localAssetRoots: [deployDir],
            allowHttpLoopback: true,
        });
        await new Promise(r => server.listen(0, '127.0.0.1', r));
        const baseUrl = `http://127.0.0.1:${server.address().port}`;

        // 1. Manifest is rewritten to same-origin local/proxy URLs with CORS header.
        const manifestRes = await fetch(`${baseUrl}/dawn_assets_manifest.js`);
        assert.equal(manifestRes.status, 200);
        assert.equal(manifestRes.headers.get('access-control-allow-origin'), '*');
        const manifestText = await manifestRes.text();
        const sandboxWindow = {};
        new Function('window', manifestText)(sandboxWindow);
        assert.equal(sandboxWindow.DAWN_ASSETS[0].url, `/__asset_proxy?url=${encodeURIComponent(remoteUrl)}`);
        assert.equal(sandboxWindow.DAWN_ASSETS[1].url, '/__local_asset/assets/models/Sponza/Local_Albedo.png');

        // 2. Local asset is served directly with exact bytes and CORS header.
        const localRes = await fetch(`${baseUrl}${sandboxWindow.DAWN_ASSETS[1].url}`);
        assert.equal(localRes.status, 200);
        assert.equal(localRes.headers.get('access-control-allow-origin'), '*');
        assert.deepEqual(Buffer.from(await localRes.arrayBuffer()), localBytes);

        // 3. Proxied remote asset preserves exact bytes and injects CORS headers.
        const proxyRes = await fetch(`${baseUrl}${sandboxWindow.DAWN_ASSETS[0].url}`);
        assert.equal(proxyRes.status, 200);
        assert.equal(proxyRes.headers.get('access-control-allow-origin'), '*');
        assert.equal(proxyRes.headers.get('content-type'), 'image/png');
        assert.deepEqual(Buffer.from(await proxyRes.arrayBuffer()), remoteBytes);

        // 4. Proxied Range request forwards Range and returns 206 + Content-Range + CORS.
        const rangeRes = await fetch(`${baseUrl}${sandboxWindow.DAWN_ASSETS[0].url}`, {
            headers: {Range: 'bytes=0-9'},
        });
        assert.equal(rangeRes.status, 206);
        assert.equal(rangeRes.headers.get('access-control-allow-origin'), '*');
        assert.equal(rangeRes.headers.get('content-range'), `bytes 0-9/${remoteBytes.length}`);
        assert.deepEqual(Buffer.from(await rangeRes.arrayBuffer()), remoteBytes.subarray(0, 10));

        // 5. Preflight OPTIONS succeeds with CORS headers.
        const optRes = await fetch(`${baseUrl}/__asset_proxy`, {method: 'OPTIONS'});
        assert.equal(optRes.status, 204);
        assert.equal(optRes.headers.get('access-control-allow-origin'), '*');
        assert.match(optRes.headers.get('access-control-allow-headers') || '', /Range/i);

        // 6. Disallowed remote origin is rejected with 403.
        const blockedRes = await fetch(`${baseUrl}/__asset_proxy?url=${encodeURIComponent('https://evil.example.com/a.png')}`);
        assert.equal(blockedRes.status, 403);
    } finally {
        if (server) await new Promise(r => server.close(r));
        await new Promise(r => upstream.close(r));
        await rm(deployDir, {recursive: true, force: true});
    }
});

test('rewriteDawnAssetsManifest rewrites every R2 entry in repo wasm/dawn_assets_manifest.js', async () => {
    const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
    const manifestPath = join(repoRoot, 'wasm', 'dawn_assets_manifest.js');
    const raw = await readFile(manifestPath, 'utf8');
    const rewritten = rewriteDawnAssetsManifest(raw, {localAssetRoots: []});

    const origWin = {};
    const newWin = {};
    new Function('window', raw)(origWin);
    new Function('window', rewritten)(newWin);

    assert.equal(newWin.DAWN_ASSETS.length, origWin.DAWN_ASSETS.length);
    assert.equal(newWin.DAWN_GI_INPUTS.length, origWin.DAWN_GI_INPUTS.length);
    for (const list of [newWin.DAWN_ASSETS, newWin.DAWN_GI_INPUTS]) {
        for (const item of list) {
            assert.ok(
                item.url.startsWith('/__asset_proxy?url='),
                `Expected proxied URL for ${item.fsPath}, got ${item.url}`,
            );
            if (item.gzip) {
                assert.ok(
                    item.gzip.url.startsWith('/__asset_proxy?url='),
                    `Expected proxied gzip URL for ${item.fsPath}, got ${item.gzip.url}`,
                );
            }
        }
    }
});

test('finalizeAdapterVerificationSummary handles softwareBoundaryExceeded summary and failure guards', () => {
    const swAdapter = {
        isFallbackAdapter: true,
        info: {vendor: 'google', description: 'SwiftShader'},
    };
    const boundaryRuns = [
        {
            runKey: 'mode12_constrained',
            mode: 12,
            tier: 'constrained',
            expectedSpp: 64,
            reason: 'Timed out waiting for WebGPU report (mode=12, tier=constrained)',
        },
    ];
    const boundaryResults = {
        mode12_constrained: {
            mode: 12,
            scene: 'world_gi',
            tier: 'constrained',
            expectedSpp: 64,
            actualSpp: null,
            validationErrors: [],
            validationPassed: false,
            softwareBoundaryExceeded: true,
            failureReason: boundaryRuns[0].reason,
        },
    };
    const consoleLines = ['[log] === Dawn WebGPU WASM ===', '[log] [DawnDevice] tier=Constrained'];

    const compatSummary = finalizeAdapterVerificationSummary({
        platform: 'linux',
        userAgent: 'HeadlessChrome/130.0',
        adapterInfo: swAdapter,
        runs: boundaryResults,
        allowSoftwareCompatBoundary: true,
        softwareBoundaryRuns: boundaryRuns,
        consoleLogs: consoleLines,
        pageErrors: [],
        validationErrors: [],
    });
    assert.equal(compatSummary.passed, true);
    assert.equal(compatSummary.status, 'software_compat');
    assert.equal(compatSummary.deviceInitialized, true);
    assert.equal(compatSummary.softwareCompatibilityBoundary.exceeded, true);
    assert.deepEqual(compatSummary.consoleLogs, consoleLines);
    assert.equal(compatSummary.runs.mode12_constrained.softwareBoundaryExceeded, true);

    assert.throws(
        () => finalizeAdapterVerificationSummary({
            platform: 'linux',
            userAgent: 'HeadlessChrome/130.0',
            adapterInfo: swAdapter,
            runs: boundaryResults,
            allowSoftwareCompatBoundary: true,
            softwareBoundaryRuns: boundaryRuns,
            consoleLogs: ['[log] unrelated boot log'],
            pageErrors: [],
            validationErrors: [],
        }),
        /failed without device\/tier evidence/,
    );

    assert.throws(
        () => finalizeAdapterVerificationSummary({
            platform: 'linux',
            userAgent: 'HeadlessChrome/130.0',
            adapterInfo: swAdapter,
            runs: boundaryResults,
            allowSoftwareCompatBoundary: true,
            softwareBoundaryRuns: boundaryRuns,
            consoleLogs: consoleLines,
            pageErrors: [],
            validationErrors: ['WebGPU validation error: invalid bind group'],
        }),
        /failed without device\/tier evidence/,
    );

    const passedSummary = finalizeAdapterVerificationSummary({
        platform: 'darwin',
        userAgent: 'Chrome/130.0',
        adapterInfo: {isFallbackAdapter: false, info: {vendor: 'apple', description: 'Apple M4 Pro'}},
        runs: {
            mode12_high: {mode: 12, tier: 'high', validationPassed: true},
            mode11_high: {mode: 11, tier: 'high', validationPassed: true},
        },
        allowSoftwareCompatBoundary: false,
        softwareBoundaryRuns: [],
        consoleLogs: consoleLines,
    });
    assert.equal(passedSummary.passed, true);
    assert.equal(passedSummary.status, 'passed');
    assert.equal(passedSummary.mode12TiersVerified, 1);
    assert.equal(passedSummary.mode11SponzaVerified, 1);
});

test('each isolated mode must use the preflight adapter and reject fallback on a hardware run', () => {
    const hardware = {info: {description: 'NVIDIA GPU', device: '1'}, isFallbackAdapter: false};
    const software = {info: {description: 'SwiftShader'}, isFallbackAdapter: true};
    assert.equal(checkModeAdapter(hardware, {...hardware}, true).adapterKind, 'hardware');
    assert.equal(checkModeAdapter(software, software, false).adapterKind, 'software');
    assert.throws(() => checkModeAdapter(hardware, null, true), /requires hardware/);
    assert.throws(() => checkModeAdapter(hardware, software, true), /requires hardware/);
    assert.throws(() => checkModeAdapter(hardware, {...hardware, isFallbackAdapter: true}, true), /requires hardware/);
    assert.throws(() => checkModeAdapter(hardware, software, false), /changed/);
    assert.throws(() => checkModeAdapter(hardware, {info: {...hardware.info, device: '2'}}, true), /changed/);
});

test('verify_webgpu_browser.mjs does not reference undefined consoleLogs identifier', async () => {
    const scriptPath = join(dirname(fileURLToPath(import.meta.url)), 'verify_webgpu_browser.mjs');
    const src = await readFile(scriptPath, 'utf8');
    // Only property key `consoleLogs: consoleLines` is allowed; bare `consoleLogs` is undefined in this file.
    const matches = [...src.matchAll(/\bconsoleLogs\b(?!\s*:)/g)];
    assert.deepEqual(matches.map(m => m[0]), []);
});

test('getModeTimeouts bounds 6-mode software total budget within ~10 minutes and supports env overrides', () => {
    const swClass = classifyWebGPUAdapter({
        isFallbackAdapter: true,
        info: {vendor: 'google', description: 'Google SwiftShader'},
    });
    const swTimeouts = getModeTimeouts({adapterClass: swClass, env: {}});
    // 6 modes * (probe + report + live) should stay <= 600s (~10 minutes).
    assert.ok(swTimeouts.probeTimeoutMs > 0 && swTimeouts.probeTimeoutMs <= 15000);
    assert.ok(swTimeouts.reportTimeoutMs > 0 && swTimeouts.reportTimeoutMs <= 70000);
    assert.ok(swTimeouts.liveTimeoutMs > 0 && swTimeouts.liveTimeoutMs <= 25000);
    assert.ok(6 * (swTimeouts.probeTimeoutMs + swTimeouts.reportTimeoutMs + swTimeouts.liveTimeoutMs) <= 600000);

    const custom = getModeTimeouts({
        adapterClass: swClass,
        env: {
            PRIMAL_WEBGPU_PROBE_TIMEOUT_MS: '8000',
            PRIMAL_WEBGPU_REPORT_TIMEOUT_MS: '45000',
            PRIMAL_WEBGPU_LIVE_TIMEOUT_MS: '12000',
        },
    });
    assert.equal(custom.probeTimeoutMs, 8000);
    assert.equal(custom.reportTimeoutMs, 45000);
    assert.equal(custom.liveTimeoutMs, 12000);
});

test('classifyModeRunOutcome strictly separates hardware_verified, software_only, unavailable, and failed', () => {
    const hwClass = classifyWebGPUAdapter({
        isFallbackAdapter: false,
        info: {vendor: 'apple', description: 'Apple M4 Pro'},
    });
    const swClass = classifyWebGPUAdapter({
        isFallbackAdapter: true,
        info: {vendor: 'google', description: 'Google SwiftShader'},
    });
    const runSpec = {mode: 12, tier: 'constrained', scene: 'world_gi', expectedSpp: 64};
    const validSession = {visibilityState: 'visible', canvasWidth: 1280, canvasHeight: 720};
    const validReport = {passed: true, config: {bounceSamples: 64}};

    // 1. Hardware pass -> hardware_verified
    const hwOk = classifyModeRunOutcome({
        runSpec,
        adapterClass: hwClass,
        sessionState: validSession,
        report: validReport,
        validation: validateSessionAndReport(runSpec, {sessionState: validSession, report: validReport}),
        allowSoftwareCompatBoundary: false,
    });
    assert.equal(hwOk.status, MODE_RUN_STATUS.HARDWARE_VERIFIED);

    // 2. Software pass -> software_only (never hardware_verified)
    const swOk = classifyModeRunOutcome({
        runSpec,
        adapterClass: swClass,
        sessionState: validSession,
        report: validReport,
        validation: validateSessionAndReport(runSpec, {sessionState: validSession, report: validReport}),
        allowSoftwareCompatBoundary: true,
    });
    assert.equal(swOk.status, MODE_RUN_STATUS.SOFTWARE_ONLY);
    assert.equal(swOk.syncBoundary.exceeded, false);

    // 3. Software sync boundary with device init evidence -> software_only with syncBoundary
    const swBoundary = classifyModeRunOutcome({
        runSpec,
        adapterClass: swClass,
        errorReason: 'Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out after 30005ms',
        consoleLogs: ['[log] === Dawn WebGPU WASM ===', '[log] [DawnDevice] tier=Constrained'],
        validationErrors: [],
        allowSoftwareCompatBoundary: true,
    });
    assert.equal(swBoundary.status, MODE_RUN_STATUS.SOFTWARE_ONLY);
    assert.equal(swBoundary.softwareBoundaryExceeded, true);
    assert.equal(swBoundary.syncBoundary.exceeded, true);
    assert.match(swBoundary.syncBoundary.reason, /WaitForCompletion timed out/);

    // 4. Adapter unavailable -> unavailable (never software_only or hardware_verified)
    assert.equal(isUnavailableAdapterError('Failed to create WebGPU Context Provider'), true);
    assert.equal(isUnavailableAdapterError('requestAdapter returned null'), true);
    const unavail = classifyModeRunOutcome({
        runSpec: {mode: 11, tier: 'high', scene: 'sponza', expectedSpp: null},
        adapterClass: swClass,
        errorReason: 'Fatal WebGPU init error: [WASM] Failed to initialize Mode 11',
        consoleLogs: [
            '[error] [WASM] [DawnDevice] Adapter request failed: WebGPU not available on this browser (requestAdapter returned null)',
        ],
        validationErrors: [],
        allowSoftwareCompatBoundary: true,
    });
    assert.equal(unavail.status, MODE_RUN_STATUS.UNAVAILABLE);
    assert.match(unavail.reason, /requestAdapter returned null/i);

    // 5. Non-boundary error on software -> failed with logs (never disguised as software_only)
    const swFailed = classifyModeRunOutcome({
        runSpec,
        adapterClass: swClass,
        errorReason: 'Browser exception: ReferenceError: foo is not defined',
        consoleLogs: ['[log] === Dawn WebGPU WASM ===', '[error] ReferenceError: foo is not defined'],
        pageErrors: ['ReferenceError: foo is not defined'],
        validationErrors: [],
        allowSoftwareCompatBoundary: true,
    });
    assert.equal(swFailed.status, MODE_RUN_STATUS.FAILED);
    assert.ok(swFailed.logs.pageErrors.length === 1);

    // 6. Hardware timeout -> failed (never software_only)
    const hwTimeout = classifyModeRunOutcome({
        runSpec,
        adapterClass: hwClass,
        errorReason: 'Timed out waiting for WebGPU report (mode=12, tier=constrained)',
        consoleLogs: ['[log] === Dawn WebGPU WASM ==='],
        validationErrors: [],
        allowSoftwareCompatBoundary: false,
    });
    assert.equal(hwTimeout.status, MODE_RUN_STATUS.FAILED);
});

test('runIsolatedModeSessions isolates each mode and continues after device lost or unavailable', async () => {
    const modeRuns = buildModeRuns({modes: [12, 11], tiers: ['constrained', 'high']});
    const visited = [];
    const persisted = [];

    const results = await runIsolatedModeSessions({
        modeRuns,
        runSingleMode: async (runSpec) => {
            const runKey = `mode${runSpec.mode}_${runSpec.tier}`;
            visited.push(runKey);
            if (runKey === 'mode12_constrained') {
                return {
                    mode: 12,
                    scene: 'world_gi',
                    tier: 'constrained',
                    status: MODE_RUN_STATUS.SOFTWARE_ONLY,
                    validationPassed: false,
                    softwareBoundaryExceeded: true,
                    syncBoundary: {exceeded: true, reason: 'Device lost'},
                    failureReason: 'Device lost',
                };
            }
            if (runKey === 'mode12_high') {
                return {
                    mode: 12,
                    scene: 'world_gi',
                    tier: 'high',
                    status: MODE_RUN_STATUS.SOFTWARE_ONLY,
                    validationPassed: true,
                    syncBoundary: {exceeded: false, reason: ''},
                };
            }
            if (runKey === 'mode11_constrained') {
                return {
                    mode: 11,
                    scene: 'sponza',
                    tier: 'constrained',
                    status: MODE_RUN_STATUS.UNAVAILABLE,
                    validationPassed: false,
                    reason: 'navigator.gpu.requestAdapter() returned null',
                };
            }
            return {
                mode: 11,
                scene: 'sponza',
                tier: 'high',
                status: MODE_RUN_STATUS.SOFTWARE_ONLY,
                validationPassed: true,
                syncBoundary: {exceeded: false, reason: ''},
            };
        },
        onModeComplete: async (runKey, record) => {
            persisted.push({runKey, status: record.status});
        },
    });

    assert.deepEqual(visited, ['mode12_constrained', 'mode12_high', 'mode11_constrained', 'mode11_high']);
    assert.equal(persisted.length, 4);
    assert.equal(results.mode12_constrained.status, MODE_RUN_STATUS.SOFTWARE_ONLY);
    assert.equal(results.mode12_high.status, MODE_RUN_STATUS.SOFTWARE_ONLY);
    assert.equal(results.mode11_constrained.status, MODE_RUN_STATUS.UNAVAILABLE);
    assert.equal(results.mode11_high.status, MODE_RUN_STATUS.SOFTWARE_ONLY);
});

test('createWebGPUBrowserServer serves 204 for /favicon.ico and records remote asset failures', async () => {
    const deployDir = await mkdtemp(join(tmpdir(), 'primal-webgpu-favicon-'));
    const upstream = http.createServer((req, res) => {
        res.writeHead(404);
        res.end('Missing on R2');
    });
    await new Promise(r => upstream.listen(0, '127.0.0.1', r));
    const upstreamPort = upstream.address().port;
    let server;
    try {
        server = createWebGPUBrowserServer({
            deployDir,
            localAssetRoots: [deployDir],
            allowHttpLoopback: true,
        });
        await new Promise(r => server.listen(0, '127.0.0.1', r));
        const baseUrl = `http://127.0.0.1:${server.address().port}`;

        const favRes = await fetch(`${baseUrl}/favicon.ico`);
        assert.equal(favRes.status, 204);
        assert.equal(server.getAssetIssues().length, 0);

        const missingRemoteUrl = `http://127.0.0.1:${upstreamPort}/sha256/missing/tex.png`;
        const remoteRes = await fetch(`${baseUrl}/__asset_proxy?url=${encodeURIComponent(missingRemoteUrl)}`);
        assert.equal(remoteRes.status, 404);
        const issues = server.getAssetIssues();
        assert.equal(issues.length, 1);
        assert.equal(issues[0].type, 'remote_asset_error');
        assert.equal(issues[0].url, missingRemoteUrl);
        assert.equal(issues[0].status, 404);
    } finally {
        if (server) await new Promise(r => server.close(r));
        await new Promise(r => upstream.close(r));
        await rm(deployDir, {recursive: true, force: true});
    }
});

test('verify_webgpu_browser.mjs isolates Chrome sessions per mode and logs network URLs', async () => {
    const scriptPath = join(dirname(fileURLToPath(import.meta.url)), 'verify_webgpu_browser.mjs');
    const src = await readFile(scriptPath, 'utf8');
    assert.match(src, /runIsolatedModeSessions/);
    assert.match(src, /withIsolatedChromeSession/);
    assert.match(src, /entry\.url/);
});

test('shutdownVerifierResources closes sockets, kills lingering Chrome processes, closes server, and enforces unref hard-exit timeout', async () => {
    const events = [];
    const fakeSocket = {
        readyState: 1, // OPEN
        close() {
            events.push('socket.close');
            this.readyState = 3;
        },
    };
    const fakeChrome = {
        exitCode: null,
        stderr: {destroy() { events.push('chrome.stderr.destroy'); }},
        kill(sig) {
            events.push(`chrome.kill:${sig}`);
            if (sig === 'SIGKILL') {
                this.exitCode = 137;
            }
        },
        once() {},
        unref() {
            events.push('chrome.unref');
        },
    };
    const fakeServer = {
        closeIdleConnections() { events.push('server.closeIdleConnections'); },
        closeAllConnections() { events.push('server.closeAllConnections'); },
        close(cb) {
            events.push('server.close');
            if (cb) cb();
        },
    };

    let unrefCalled = false;
    let scheduledDelay = null;
    let scheduledFn = null;
    let exitCodeReceived = null;

    const result = await shutdownVerifierResources({
        server: fakeServer,
        sockets: new Set([fakeSocket]),
        chromeProcesses: new Set([fakeChrome]),
        exitCode: 1,
        hardTimeoutMs: 2500,
        sigkillGraceMs: 20,
        exitFn: code => { exitCodeReceived = code; },
        setTimeoutFn: (fn, ms) => {
            scheduledFn = fn;
            scheduledDelay = ms;
            return {
                unref() { unrefCalled = true; },
            };
        },
    });

    assert.equal(unrefCalled, true);
    assert.equal(scheduledDelay, 2500);
    assert.ok(events.includes('socket.close'));
    assert.ok(events.includes('chrome.stderr.destroy'));
    assert.ok(events.includes('chrome.kill:SIGTERM'));
    assert.ok(events.includes('chrome.kill:SIGKILL'));
    assert.ok(events.includes('chrome.unref'));
    assert.ok(events.includes('server.closeIdleConnections'));
    assert.ok(events.includes('server.closeAllConnections'));
    assert.ok(events.includes('server.close'));
    assert.equal(result.closedSockets, 1);
    assert.equal(result.killedProcesses, 1);
    assert.equal(result.serverClosed, true);

    // Triggering the unref'd hard timeout must force process exit with exitCode.
    assert.equal(typeof scheduledFn, 'function');
    scheduledFn();
    assert.equal(exitCodeReceived, 1);
});

test('shutdownVerifierResources forces exit when server.close hangs past hardTimeoutMs', async () => {
    const hangingServer = {
        closeAllConnections() {},
        close() {
            // Intentionally never invoke callback to simulate hung handle.
        },
    };
    let resolveExit;
    const exitCalled = new Promise(res => { resolveExit = res; });
    const result = await shutdownVerifierResources({
        server: hangingServer,
        sockets: [],
        chromeProcesses: [],
        exitCode: 0,
        hardTimeoutMs: 50,
        serverCloseTimeoutMs: 30,
        exitFn: code => { resolveExit(code); },
    });
    assert.equal(result.serverClosed, false);

    // Keep the event loop alive explicitly with a ref'd guard timer while waiting
    // for the unref'd hardTimeoutMs timer to fire exitFn.
    let guardTimer;
    const exitedWith = await Promise.race([
        exitCalled,
        new Promise((_, reject) => {
            guardTimer = setTimeout(() => reject(new Error('hardTimeoutMs did not fire')), 500);
        }),
    ]);
    clearTimeout(guardTimer);
    assert.equal(exitedWith, 0);
});

test('computeWebGPUBrowserBudget aligns with getModeTimeouts and workflow timeout-minutes', async () => {
    const swClass = classifyWebGPUAdapter({
        isFallbackAdapter: true,
        info: {vendor: 'google', description: 'Google SwiftShader'},
    });
    const hwClass = classifyWebGPUAdapter({
        isFallbackAdapter: false,
        info: {vendor: 'apple', description: 'Apple M4 Pro'},
    });
    const swBudget = computeWebGPUBrowserBudget({modeCount: 6, adapterClass: swClass, env: {}});
    const hwBudget = computeWebGPUBrowserBudget({modeCount: 6, adapterClass: hwClass, env: {}});

    assert.equal(swBudget.modeCount, 6);
    assert.ok(swBudget.perModeBudgetMs > swBudget.timeouts.probeTimeoutMs + swBudget.timeouts.reportTimeoutMs + swBudget.timeouts.liveTimeoutMs);
    assert.ok(swBudget.totalModesBudgetMs >= swBudget.initialProbeBudgetMs + 6 * swBudget.perModeBudgetMs);
    assert.ok(hwBudget.totalModesBudgetMs >= swBudget.totalModesBudgetMs);
    assert.ok(swBudget.recommendedJobTimeoutMinutes >= Math.ceil(swBudget.totalModesBudgetMs / 60000));

    const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
    const wfText = (await readFile(join(repoRoot, '.github', 'workflows', 'render-p0-baseline.yml'), 'utf8'))
        .replace(/\r\n/g, '\n');
    const webgpuSection = wfText.split('  webgpu-browser:')[1].split('  windows-gpu:')[0];
    const match = /timeout-minutes:\s*(\d+)/.exec(webgpuSection);
    assert.ok(match, 'webgpu-browser job must declare timeout-minutes');
    const configuredMinutes = Number(match[1]);
    assert.ok(
        configuredMinutes >= swBudget.recommendedJobTimeoutMinutes,
        `webgpu-browser timeout-minutes (${configuredMinutes}) must be >= software recommended (${swBudget.recommendedJobTimeoutMinutes})`,
    );
    assert.ok(
        configuredMinutes >= hwBudget.recommendedJobTimeoutMinutes,
        `webgpu-browser timeout-minutes (${configuredMinutes}) must be >= hardware recommended (${hwBudget.recommendedJobTimeoutMinutes})`,
    );
});

test('runIsolatedModeSessions persists completed modes and marks remaining modes on totalBudgetMs exhaustion', async () => {
    const modeRuns = buildModeRuns({modes: [12, 11], tiers: ['constrained', 'high']});
    let nowMs = 0;
    const persisted = [];
    const visited = [];

    const results = await runIsolatedModeSessions({
        modeRuns,
        totalBudgetMs: 1000,
        nowFn: () => nowMs,
        runSingleMode: async (runSpec, runKey) => {
            visited.push(runKey);
            nowMs += 600;
            return {
                mode: runSpec.mode,
                scene: runSpec.scene,
                tier: runSpec.tier,
                status: MODE_RUN_STATUS.SOFTWARE_ONLY,
                validationPassed: true,
                syncBoundary: {exceeded: false, reason: ''},
            };
        },
        onModeComplete: async (runKey, record) => {
            persisted.push({runKey, status: record.status, budgetExceeded: Boolean(record.budgetExceeded)});
        },
    });

    // Mode 1 runs at t=0 (ends t=600), Mode 2 runs at t=600 (ends t=1200 >= 1000),
    // Modes 3 and 4 must not run and must still be persisted with budgetExceeded=true.
    assert.deepEqual(visited, ['mode12_constrained', 'mode12_high']);
    assert.equal(persisted.length, 4);
    assert.equal(results.mode12_constrained.status, MODE_RUN_STATUS.SOFTWARE_ONLY);
    assert.equal(results.mode12_high.status, MODE_RUN_STATUS.SOFTWARE_ONLY);
    assert.equal(results.mode11_constrained.status, MODE_RUN_STATUS.FAILED);
    assert.equal(results.mode11_constrained.budgetExceeded, true);
    assert.equal(results.mode11_high.status, MODE_RUN_STATUS.FAILED);
    assert.equal(results.mode11_high.budgetExceeded, true);
});

test('verify_webgpu_browser.mjs uses shutdownVerifierResources and total budget guard', async () => {
    const scriptPath = join(dirname(fileURLToPath(import.meta.url)), 'verify_webgpu_browser.mjs');
    const src = await readFile(scriptPath, 'utf8');
    assert.match(src, /shutdownVerifierResources/);
    assert.match(src, /computeWebGPUBrowserBudget/);
    assert.match(src, /activeChromeProcesses/);
    assert.match(src, /activeSockets/);
});

test('Windows Chrome args never force SwiftShader and hardware probe disables fallback', async () => {
    const winArgs = buildChromeArgs({platform: 'win32', profile: 'C:\\Temp\\p'});
    assert.ok(!winArgs.some(a => /swiftshader|disable-gpu|software/i.test(a)));

    const strictExpr = buildAdapterProbeExpression(15000, {allowFallback: false});
    assert.match(strictExpr, /allowFallback = false/);

    const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
    const wfText = (await readFile(join(repoRoot, '.github', 'workflows', 'render-p0-baseline.yml'), 'utf8'))
        .replace(/\r\n/g, '\n');
    const webgpuSection = wfText.split('  webgpu-browser:')[1].split('  windows-gpu:')[0];
    const winGpuSection = wfText.split('  windows-gpu:')[1].split('  macos-gpu:')[0];
    const aggSection = wfText.split('  aggregate:')[1];
    assert.match(wfText, /run_webgpu_browser:\s*\n\s+description:.*\n\s+type:\s*boolean\s*\n\s+default:\s*false/);
    // P0 webgpu remains dispatch-gated; include_p0 keeps P1-only runs from occupying this job.
    assert.match(
        webgpuSection,
        /if:\s*always\(\) && !cancelled\(\) && needs\.build-wasm\.result == 'success' && needs\.prepare\.outputs\.include_p0 == 'true' && needs\.prepare\.outputs\.webgpu_browser_available == 'true'/,
    );
    assert.match(webgpuSection, /runs-on:\s*\[self-hosted,\s*Windows,\s*X64,\s*D3D12,\s*Vulkan\]/);
    assert.match(webgpuSection, /group:\s*d3d12-runner/);
    assert.match(webgpuSection, /cancel-in-progress:\s*false/);
    assert.match(webgpuSection, /--preflight/);
    assert.match(webgpuSection, /--require-hardware/);
    assert.match(webgpuSection, /needs: \[prepare, build-wasm, windows-gpu\]/);
    assert.match(wfText, /p1-windows-gpu:\n    needs: \[prepare, webgpu-browser\]/);
    assert.match(wfText, /p1-webgpu-browser:\n    needs: \[prepare, build-wasm, p1-windows-gpu\]/);
    assert.match(wfText, /PRIMAL_WEBGPU_SPONZA_WORLD_GI: '1'/);
    const p1 = wfText.split('  p1-webgpu-browser:')[1].split('  p1-windows-gpu:')[0];
    assert.ok(p1.includes('out/p1-wasm/${{ github.run_id }}-${{ github.run_attempt }}'));
    assert.ok(p1.indexOf('--verify-bundle-only') > 0 &&
        p1.indexOf('--verify-bundle-only') < p1.indexOf('& node Testing/DynamicGI/verify_webgpu_browser.mjs'));
    assert.ok(p1.includes('--wasm-manifest $manifest --p1'));
    assert.ok(!webgpuSection.includes('--verify-bundle-only'));
    assert.match(winGpuSection, /group:\s*d3d12-runner/);
    assert.match(winGpuSection, /cancel-in-progress:\s*false/);
    assert.match(aggSection, /if:\s*always\(\)/);
});

test('readDevToolsActivePort retries transient EBUSY/EACCES/EPERM/ENOENT and succeeds', async () => {
    assert.deepEqual([...DEVTOOLS_PORT_RETRYABLE_CODES], ['ENOENT', 'EBUSY', 'EACCES', 'EPERM']);
    const sequence = [
        Object.assign(new Error('ENOENT: no such file'), {code: 'ENOENT'}),
        Object.assign(new Error('EBUSY: resource busy or locked'), {code: 'EBUSY'}),
        Object.assign(new Error('EACCES: permission denied'), {code: 'EACCES'}),
        Object.assign(new Error('EPERM: operation not permitted'), {code: 'EPERM'}),
        '',
        '9222\n/devtools/browser/abc\n',
    ];
    let idx = 0;
    const delays = [];
    const port = await readDevToolsActivePort('C:\\Temp\\primal-webgpu-chrome-probe\\DevToolsActivePort', {
        readFileFn: async () => {
            const next = sequence[idx++];
            if (next instanceof Error) throw next;
            return next;
        },
        delayFn: async (ms) => { delays.push(ms); },
        maxAttempts: 10,
        retryDelayMs: 50,
        timeoutMs: 5000,
    });
    assert.equal(port, '9222');
    assert.equal(idx, 6);
    assert.equal(delays.length, 5);
});

test('readDevToolsActivePort rejects with EBUSY after exhausting maxAttempts', async () => {
    let attempts = 0;
    await assert.rejects(
        () => readDevToolsActivePort('C:\\Temp\\primal-webgpu-chrome-probe\\DevToolsActivePort', {
            readFileFn: async () => {
                attempts++;
                throw Object.assign(new Error('EBUSY: resource busy or locked'), {code: 'EBUSY'});
            },
            delayFn: async () => {},
            maxAttempts: 4,
            retryDelayMs: 25,
            timeoutMs: 5000,
        }),
        (err) => {
            assert.equal(err.code, 'EBUSY');
            assert.match(err.message, /after 4 attempt\(s\)/);
            assert.match(err.message, /EBUSY/);
            return true;
        },
    );
    assert.equal(attempts, 4);
});

test('readDevToolsActivePort does not retry non-transient filesystem errors', async () => {
    let attempts = 0;
    await assert.rejects(
        () => readDevToolsActivePort('/tmp/primal-webgpu-chrome-probe/DevToolsActivePort', {
            readFileFn: async () => {
                attempts++;
                throw Object.assign(new Error('EISDIR: illegal operation on a directory'), {code: 'EISDIR'});
            },
            delayFn: async () => {},
            maxAttempts: 5,
            retryDelayMs: 25,
            timeoutMs: 5000,
        }),
        (err) => err.code === 'EISDIR',
    );
    assert.equal(attempts, 1);
});

test('cleanupStaleChromeProfiles targets only primal-webgpu-chrome-* profiles and never blocks on failure', async () => {
    const killed = [];
    const posixResult = cleanupStaleChromeProfiles({
        platform: 'linux',
        currentPid: 100,
        execFileSyncFn: () => [
            '100 /usr/bin/node verify_webgpu_browser.mjs --user-data-dir=/tmp/primal-webgpu-chrome-probe-1',
            '201 /usr/bin/google-chrome --user-data-dir=/home/user/.config/google-chrome',
            '202 /usr/bin/google-chrome --headless=new --user-data-dir=/tmp/primal-webgpu-chrome-probe-abc about:blank',
            '203 /usr/bin/google-chrome --headless=new --user-data-dir=/tmp/primal-webgpu-chrome-mode12_high-xyz about:blank',
        ].join('\n'),
        killFn: (pid, sig) => { killed.push({pid, sig}); },
    });
    assert.equal(posixResult.error, null);
    assert.deepEqual(posixResult.killedPids, [202, 203]);
    assert.deepEqual(killed, [
        {pid: 202, sig: 'SIGKILL'},
        {pid: 203, sig: 'SIGKILL'},
    ]);

    let capturedPsCommand = '';
    const winResult = cleanupStaleChromeProfiles({
        platform: 'win32',
        currentPid: 100,
        execFileSyncFn: (file, args) => {
            assert.equal(file, 'powershell.exe');
            capturedPsCommand = args.join(' ');
            return '4120\r\n4128\r\n';
        },
    });
    assert.equal(winResult.error, null);
    assert.deepEqual(winResult.killedPids, [4120, 4128]);
    assert.match(capturedPsCommand, /primal-webgpu-chrome-/);
    assert.match(capturedPsCommand, /--user-data-dir=/);
    assert.match(capturedPsCommand, /chrome\|msedge/);

    const failResult = cleanupStaleChromeProfiles({
        platform: 'win32',
        execFileSyncFn: () => { throw new Error('powershell unavailable'); },
    });
    assert.equal(failResult.attempted, true);
    assert.deepEqual(failResult.killedPids, []);
    assert.match(failResult.error, /powershell unavailable/);

    const scriptPath = join(dirname(fileURLToPath(import.meta.url)), 'verify_webgpu_browser.mjs');
    const src = await readFile(scriptPath, 'utf8');
    assert.match(src, /readDevToolsActivePort/);
    assert.match(src, /cleanupStaleChromeProfiles/);
});
