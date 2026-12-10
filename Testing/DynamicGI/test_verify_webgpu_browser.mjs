import assert from 'node:assert/strict';
import test from 'node:test';
import {
    EXPECTED_MODE12_SPP,
    buildAdapterProbeExpression,
    buildChromeArgs,
    buildFailureSummary,
    buildModeRuns,
    buildSoftwareCompatSummary,
    buildUnavailableSummary,
    classifyWebGPUAdapter,
    detectFatalWebGPULog,
    formatDiagnosticsTail,
    isSoftwareSyncBoundaryError,
    planAdapterModeRuns,
    resolveChromeExecutable,
    safeRemoveDirSync,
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
