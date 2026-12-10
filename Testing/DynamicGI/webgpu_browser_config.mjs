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
