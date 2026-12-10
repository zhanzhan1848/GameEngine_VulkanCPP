import fs from 'node:fs';

export const EXPECTED_MODE12_SPP = {
    high: 256,
    balanced: 128,
    constrained: 64,
};

export function resolveChromeExecutable({
    platform = process.platform,
    env = process.env,
    existsSync = fs.existsSync,
} = {}) {
    if (env.CHROME_BIN && env.CHROME_BIN.trim()) {
        return env.CHROME_BIN.trim();
    }

    const candidates = [];
    if (platform === 'darwin') {
        candidates.push('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome');
    } else if (platform === 'win32') {
        const pf = env.PROGRAMFILES || 'C:\\Program Files';
        const pf86 = env['PROGRAMFILES(X86)'] || 'C:\\Program Files (x86)';
        const localApp = env.LOCALAPPDATA || '';
        candidates.push(
            `${pf}\\Google\\Chrome\\Application\\chrome.exe`,
            `${pf86}\\Google\\Chrome\\Application\\chrome.exe`,
            ...(localApp ? [`${localApp}\\Google\\Chrome\\Application\\chrome.exe`] : []),
            `${pf}\\Microsoft\\Edge\\Application\\msedge.exe`,
        );
    } else {
        candidates.push(
            '/usr/bin/google-chrome',
            '/usr/bin/google-chrome-stable',
            '/usr/bin/chromium',
            '/usr/bin/chromium-browser',
        );
    }

    for (const candidate of candidates) {
        if (existsSync(candidate)) {
            return candidate;
        }
    }
    return candidates[0];
}

export function buildChromeArgs({
    platform = process.platform,
    profile,
    windowSize = '1440,900',
    angleBackend = process.env.PRIMAL_WEBGPU_ANGLE || '',
} = {}) {
    const args = [
        '--headless=new',
        '--no-sandbox',
        '--disable-dev-shm-usage',
        '--enable-unsafe-webgpu',
    ];

    if (platform === 'darwin') {
        args.push(`--use-angle=${angleBackend || 'metal'}`);
    } else if (platform === 'win32') {
        args.push(`--use-angle=${angleBackend || 'd3d11'}`);
    } else {
        args.push(`--use-angle=${angleBackend || 'vulkan'}`);
        args.push('--enable-features=Vulkan');
    }

    args.push(
        `--window-size=${windowSize}`,
        '--remote-debugging-port=0',
        '--user-data-dir=' + profile,
        'about:blank',
    );
    return args;
}

export function buildModeRuns({
    modes = [12, 11],
    tiers = ['high', 'balanced', 'constrained'],
} = {}) {
    const runs = [];
    for (const mode of modes) {
        for (const tier of tiers) {
            runs.push({
                mode: Number(mode),
                tier,
                scene: Number(mode) === 11 ? 'sponza' : 'world_gi',
                expectedSpp: Number(mode) === 12 ? (EXPECTED_MODE12_SPP[tier] ?? null) : null,
            });
        }
    }
    return runs;
}

const SOFTWARE_ADAPTER_RE = /swiftshader|llvmpipe|lavapipe|software|basic render|warp|cpu/i;

export function classifyWebGPUAdapter(adapterInfo) {
    if (!adapterInfo) {
        return {
            adapterKind: 'none',
            adapterName: 'none',
            qualificationStatus: 'unavailable',
        };
    }

    const info = adapterInfo.info || {};
    const parts = [info.description, info.device, info.vendor, info.architecture]
        .map(v => (typeof v === 'string' ? v.trim() : ''))
        .filter(Boolean);
    const adapterName = info.description?.trim() || info.device?.trim() || parts.join(' ') || 'unknown-webgpu-adapter';
    const combined = parts.join(' ');
    const isSoftware = Boolean(adapterInfo.isFallbackAdapter) || SOFTWARE_ADAPTER_RE.test(combined);

    return {
        adapterKind: isSoftware ? 'software' : 'hardware',
        adapterName,
        qualificationStatus: isSoftware ? 'software_only' : 'hardware',
    };
}

export function validateSessionAndReport(runSpec, {sessionState, report, validationErrors = []} = {}) {
    const errors = [];
    if (!sessionState || sessionState.visibilityState !== 'visible') {
        errors.push(`Expected visibilityState='visible', got '${sessionState?.visibilityState ?? 'missing'}'`);
    }
    const width = Number(sessionState?.canvasWidth ?? 0);
    const height = Number(sessionState?.canvasHeight ?? 0);
    if (!(width > 0 && height > 0)) {
        errors.push(`Expected non-zero canvas dimensions, got ${width}x${height}`);
    }
    if (validationErrors.length > 0) {
        errors.push(`WebGPU validation errors: ${validationErrors.join(' | ')}`);
    }
    if (!report || report.passed !== true) {
        errors.push(`Report did not pass for mode=${runSpec.mode} tier=${runSpec.tier}`);
    }

    let actualSpp = null;
    if (typeof report?.spp === 'number') {
        actualSpp = report.spp;
    } else if (typeof report?.config?.bounceSamples === 'number') {
        actualSpp = report.config.bounceSamples;
    }

    if (runSpec.expectedSpp !== null && runSpec.expectedSpp !== undefined) {
        if (actualSpp === null) {
            errors.push(`Missing spp in report for mode ${runSpec.mode} tier=${runSpec.tier} (expected ${runSpec.expectedSpp})`);
        } else if (actualSpp !== runSpec.expectedSpp) {
            errors.push(`Expected spp=${runSpec.expectedSpp} for mode ${runSpec.mode} tier=${runSpec.tier}, got ${actualSpp}`);
        }
    }

    return {
        valid: errors.length === 0,
        actualSpp,
        errors,
    };
}

export function buildAdapterProbeExpression(timeoutMs = 15000) {
    const ms = Math.max(1000, Number(timeoutMs) || 15000);
    return `(async () => {
        const timeoutMs = ${ms};
        const withTimeout = (promise, label) => Promise.race([
            promise,
            new Promise((_, reject) => setTimeout(() => reject(new Error(label + ' timed out after ' + timeoutMs + 'ms')), timeoutMs)),
        ]);
        if (typeof navigator === 'undefined' || !navigator.gpu) {
            return { available: false, reason: 'navigator.gpu is unavailable in this browser context', adapter: null };
        }
        try {
            let usedFallback = false;
            let a = await withTimeout(navigator.gpu.requestAdapter(), 'navigator.gpu.requestAdapter()');
            if (!a) {
                a = await withTimeout(
                    navigator.gpu.requestAdapter({ forceFallbackAdapter: true }),
                    'navigator.gpu.requestAdapter({forceFallbackAdapter: true})'
                );
                usedFallback = Boolean(a);
            }
            if (!a) {
                return { available: false, reason: 'navigator.gpu.requestAdapter() returned null', adapter: null };
            }
            const info = a.info ? {
                vendor: a.info.vendor,
                architecture: a.info.architecture,
                device: a.info.device,
                description: a.info.description,
            } : {};
            return {
                available: true,
                reason: '',
                adapter: {
                    info,
                    isFallbackAdapter: Boolean(a.isFallbackAdapter || usedFallback),
                    hasTimestampQuery: a.features ? a.features.has('timestamp-query') : false,
                    limits: {
                        maxStorageBuffersPerShaderStage: a.limits.maxStorageBuffersPerShaderStage,
                        maxStorageTexturesPerShaderStage: a.limits.maxStorageTexturesPerShaderStage,
                        maxStorageBufferBindingSize: a.limits.maxStorageBufferBindingSize,
                        maxTextureDimension2D: a.limits.maxTextureDimension2D,
                        maxComputeWorkgroupStorageSize: a.limits.maxComputeWorkgroupStorageSize,
                    },
                },
            };
        } catch (err) {
            return {
                available: false,
                reason: err && err.message ? String(err.message) : String(err),
                adapter: null,
            };
        }
    })()`;
}

export function buildUnavailableSummary({
    platform = process.platform,
    userAgent = '',
    reason = 'navigator.gpu.requestAdapter() returned null',
    consoleLogs = [],
    pageErrors = [],
    validationErrors = [],
    runs = {},
} = {}) {
    const adapterClass = classifyWebGPUAdapter(null);
    return {
        passed: false,
        status: 'unavailable',
        reason,
        platform,
        userAgent,
        browserAdapter: null,
        adapterKind: adapterClass.adapterKind,
        adapterName: adapterClass.adapterName,
        qualificationStatus: adapterClass.qualificationStatus,
        mode12TiersVerified: 0,
        mode11SponzaVerified: 0,
        consoleLogs,
        pageErrors,
        validationErrors,
        runs,
    };
}

export function buildFailureSummary({
    platform = process.platform,
    userAgent = '',
    adapterInfo = null,
    reason = 'WebGPU browser verification failed',
    failedRun = null,
    consoleLogs = [],
    pageErrors = [],
    validationErrors = [],
    runs = {},
} = {}) {
    const adapterClass = classifyWebGPUAdapter(adapterInfo);
    const mode12VerifiedTiers = new Set(
        Object.values(runs)
            .filter(r => r && r.mode === 12 && r.validationPassed)
            .map(r => r.tier),
    );
    const mode11VerifiedRuns = Object.values(runs)
        .filter(r => r && r.mode === 11 && r.validationPassed);
    return {
        passed: false,
        status: 'failed',
        reason,
        failedRun,
        platform,
        userAgent,
        browserAdapter: adapterInfo,
        adapterKind: adapterClass.adapterKind,
        adapterName: adapterClass.adapterName,
        qualificationStatus: adapterClass.qualificationStatus,
        mode12TiersVerified: mode12VerifiedTiers.size,
        mode11SponzaVerified: mode11VerifiedRuns.length,
        consoleLogs,
        pageErrors,
        validationErrors,
        runs,
    };
}

export function formatDiagnosticsTail({
    consoleLogs = [],
    pageErrors = [],
    validationErrors = [],
    maxLines = 40,
} = {}) {
    const sections = [];
    if (pageErrors.length > 0) {
        sections.push(`Page/Runtime Errors (${pageErrors.length}):\n  ${pageErrors.slice(-maxLines).join('\n  ')}`);
    }
    if (validationErrors.length > 0) {
        sections.push(`WebGPU Validation Errors (${validationErrors.length}):\n  ${validationErrors.slice(-maxLines).join('\n  ')}`);
    }
    if (consoleLogs.length > 0) {
        sections.push(`Recent Console Logs (last ${Math.min(consoleLogs.length, maxLines)} of ${consoleLogs.length}):\n  ${consoleLogs.slice(-maxLines).join('\n  ')}`);
    }
    return sections.length > 0 ? sections.join('\n') : '(no browser console/pageerror logs captured)';
}

const FATAL_WEBGPU_LOG_RE = /Failed to create device|Device creation failed|Device lost|A valid external Instance reference no longer exists|Aborted\(|WaitForCompletion timed out|\[DawnDevice\] Failed to get device|Failed to initialize Mode 12|Failed to initialize Mode 11/i;

export function detectFatalWebGPULog(text) {
    if (typeof text !== 'string' || !text) {
        return null;
    }
    return FATAL_WEBGPU_LOG_RE.test(text) ? text : null;
}

const SOFTWARE_TIER_ORDER = {
    constrained: 0,
    balanced: 1,
    high: 2,
};

export function planAdapterModeRuns({
    adapterClass,
    modes = [12, 11],
    tiers = ['high', 'balanced', 'constrained'],
} = {}) {
    const isSoftware = adapterClass?.adapterKind === 'software';
    const orderedTiers = isSoftware
        ? [...tiers].sort((a, b) => (SOFTWARE_TIER_ORDER[a] ?? 99) - (SOFTWARE_TIER_ORDER[b] ?? 99))
        : [...tiers];
    return {
        runs: buildModeRuns({modes, tiers: orderedTiers}),
        allowSoftwareCompatBoundary: isSoftware,
    };
}

const SOFTWARE_SYNC_BOUNDARY_RE = /WaitForCompletion timed out|Device lost|A valid external Instance reference no longer exists|Aborted\(Unexpected failure in GPUShaderModule\.getCompilationInfo|Timed out waiting for WebGPU/i;

export function isSoftwareSyncBoundaryError(reason) {
    if (typeof reason !== 'string' || !reason) {
        return false;
    }
    if (/WebGPU validation error|Expected spp=|visibilityState|non-zero canvas/i.test(reason)) {
        return false;
    }
    return SOFTWARE_SYNC_BOUNDARY_RE.test(reason);
}

export function hasDeviceInitializationEvidence(consoleLogs = []) {
    return consoleLogs.some(line =>
        typeof line === 'string' &&
        /\[DawnDevice\] capability unsupported on adapter|tier=(High|Balanced|Constrained)|\[WEBGPU_WORLD_GI_REPORT\]|=== Dawn WebGPU WASM ===/i.test(line),
    );
}

export function buildSoftwareCompatSummary({
    platform = process.platform,
    userAgent = '',
    adapterInfo = null,
    runs = {},
    softwareBoundaryRuns = [],
    deviceInitialized = false,
    consoleLogs = [],
    pageErrors = [],
    validationErrors = [],
} = {}) {
    const adapterClass = classifyWebGPUAdapter(adapterInfo);
    const mode12VerifiedTiers = new Set(
        Object.values(runs)
            .filter(r => r && r.mode === 12 && r.validationPassed)
            .map(r => r.tier),
    );
    const mode11VerifiedRuns = Object.values(runs)
        .filter(r => r && r.mode === 11 && r.validationPassed);
    const boundaryKeys = softwareBoundaryRuns.map(r => r.runKey).filter(Boolean);
    const reason = boundaryKeys.length > 0
        ? `Software adapter ${adapterClass.adapterName} reached sync boundary on: ${boundaryKeys.join(', ')}`
        : `Software adapter ${adapterClass.adapterName} compatibility report`;
    return {
        passed: true,
        status: 'software_compat',
        reason,
        platform,
        userAgent,
        browserAdapter: adapterInfo,
        adapterKind: 'software',
        adapterName: adapterClass.adapterName,
        qualificationStatus: 'software_only',
        deviceInitialized: Boolean(deviceInitialized || mode12VerifiedTiers.size > 0 || mode11VerifiedRuns.length > 0),
        mode12TiersVerified: mode12VerifiedTiers.size,
        mode11SponzaVerified: mode11VerifiedRuns.length,
        softwareCompatibilityBoundary: {
            exceeded: softwareBoundaryRuns.length > 0,
            runs: softwareBoundaryRuns,
            reason,
        },
        consoleLogs,
        pageErrors,
        validationErrors,
        runs,
    };
}

export function safeRemoveDirSync(dirPath, rmSyncFn = fs.rmSync) {
    if (!dirPath) return;
    try {
        rmSyncFn(dirPath, {recursive: true, force: true});
    } catch {
        // Ignore transient browser profile cleanup errors (e.g. ENOTEMPTY on Default/)
        // so structured summary emission and exit code are never clobbered.
    }
}
