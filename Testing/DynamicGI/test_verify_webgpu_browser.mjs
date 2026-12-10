import assert from 'node:assert/strict';
import test from 'node:test';
import {
    EXPECTED_MODE12_SPP,
    buildChromeArgs,
    buildModeRuns,
    resolveChromeExecutable,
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
