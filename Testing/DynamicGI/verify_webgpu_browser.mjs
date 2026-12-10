// Real Chrome WebGPU (§7.4) verification of World GI (offscreen bounce, door close/reopen,
// rotating spotlight, 4-type multi-light workset, adapter limits & interactive frame time).
import assert from 'node:assert/strict';
import http from 'node:http';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {createReadStream} from 'node:fs';
import {mkdtemp, mkdir, readFile, stat, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {extname, join, resolve} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {
    buildAdapterProbeExpression,
    buildChromeArgs,
    buildFailureSummary,
    buildSoftwareCompatSummary,
    buildUnavailableSummary,
    classifyWebGPUAdapter,
    detectFatalWebGPULog,
    formatDiagnosticsTail,
    hasDeviceInitializationEvidence,
    isSoftwareSyncBoundaryError,
    planAdapterModeRuns,
    resolveChromeExecutable,
    safeRemoveDirSync,
    validateSessionAndReport,
} from './webgpu_browser_config.mjs';

const args = process.argv.slice(2);
const deployDir = resolve(args[0] || '/tmp/agy-webgpu-deploy');
const outDir = resolve(args[1] || '/tmp/agy-webgpu-out');
const tiers = (args[2] || 'high,balanced,constrained').split(',').filter(Boolean);
const modes = (args[3] || '12,11').split(',').filter(Boolean).map(Number);
const strictAdapter = process.env.PRIMAL_WEBGPU_STRICT === '1';

await mkdir(outDir, {recursive: true});

const MIME = {
    '.html': 'text/html; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.mjs': 'application/javascript; charset=utf-8',
    '.wasm': 'application/wasm',
    '.json': 'application/json; charset=utf-8',
    '.png': 'image/png',
    '.css': 'text/css; charset=utf-8',
};

const server = http.createServer(async (req, res) => {
    const cleanPath = decodeURIComponent((req.url || '/').split('?')[0]);
    if (cleanPath === '/__probe.html') {
        res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8'});
        res.end('<!doctype html><html><head><meta charset="utf-8"><title>WebGPU Probe</title></head><body></body></html>');
        return;
    }
    const filePath = join(deployDir, cleanPath === '/' ? 'wasm.html' : cleanPath);
    try {
        const st = await stat(filePath);
        if (!st.isFile()) { res.writeHead(404); res.end('Not found'); return; }
        res.writeHead(200, {'Content-Type': MIME[extname(filePath)] || 'application/octet-stream'});
        createReadStream(filePath).pipe(res);
    } catch {
        res.writeHead(404); res.end('Not found');
    }
});

await new Promise(r => server.listen(0, '127.0.0.1', r));
const httpPort = server.address().port;
const baseUrl = `http://127.0.0.1:${httpPort}`;

const profile = await mkdtemp(join(tmpdir(), 'primal-webgpu-chrome-'));
const executable = resolveChromeExecutable();
const chrome = spawn(executable, buildChromeArgs({profile}), {stdio: ['ignore', 'ignore', 'pipe']});

let chromeStderr = '';
chrome.stderr.on('data', d => { chromeStderr += d.toString(); });
const exited = once(chrome, 'exit');

async function until(check, description, timeout = 120000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
        if (chrome.exitCode !== null) throw new Error('Chrome exited prematurely: ' + chrome.exitCode + '\n' + chromeStderr.slice(-1000));
        const val = await check();
        if (val) return val;
        await delay(150);
    }
    throw new Error('Timed out waiting for ' + description);
}

let socket;
const results = {};

try {
    const dbgPort = await until(async () => {
        try { return (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0]; }
        catch (e) { if (e.code !== 'ENOENT') throw e; }
    }, 'Chrome DevToolsActivePort');

    const targets = await (await fetch(`http://127.0.0.1:${dbgPort}/json/list`)).json();
    const pageTarget = targets.find(t => t.type === 'page');
    socket = new WebSocket(pageTarget.webSocketDebuggerUrl);
    await once(socket, 'open');

    const pending = new Map();
    let seq = 0;
    const consoleLines = [];
    const validationErrors = [];
    const pageExceptions = [];
    const fatalErrors = [];

    socket.addEventListener('message', event => {
        const msg = JSON.parse(event.data);
        if (msg.method === 'Runtime.consoleAPICalled') {
            const text = (msg.params.args || []).map(a => a.value ?? a.description ?? '').join(' ');
            consoleLines.push(`[${msg.params.type}] ${text}`);
            if (/Device error \(Validation\)|WebGPU validation error|\[Invalid /i.test(text)) {
                validationErrors.push(text);
            }
            const fatal = detectFatalWebGPULog(text);
            if (fatal) {
                fatalErrors.push(fatal);
            }
        } else if (msg.method === 'Runtime.exceptionThrown') {
            const txt = msg.params.exceptionDetails?.exception?.description || msg.params.exceptionDetails?.text || 'exception';
            pageExceptions.push(txt);
        } else if (msg.method === 'Log.entryAdded') {
            const entry = msg.params.entry || {};
            const line = `[log:${entry.level || 'info'}:${entry.source || 'browser'}] ${entry.text || ''}`;
            consoleLines.push(line);
            if (entry.level === 'error') {
                pageExceptions.push(line);
            }
            if (/Device error \(Validation\)|WebGPU validation error|\[Invalid /i.test(entry.text || '')) {
                validationErrors.push(entry.text || line);
            }
            const fatal = detectFatalWebGPULog(entry.text || '');
            if (fatal) {
                fatalErrors.push(fatal);
            }
        }
        if (pending.has(msg.id)) {
            const {resolve: res, reject: rej} = pending.get(msg.id);
            pending.delete(msg.id);
            if (msg.error) rej(new Error(msg.error.message)); else res(msg.result);
        }
    });

    const command = (method, params = {}) => new Promise((res, rej) => {
        const id = ++seq;
        pending.set(id, {resolve: res, reject: rej});
        socket.send(JSON.stringify({id, method, params}));
    });
    const evaluate = async (expression) => {
        const r = await command('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
        if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
        return r.result.value;
    };

    await command('Runtime.enable');
    await command('Page.enable');
    await command('Log.enable');

    const ua = await evaluate('navigator.userAgent');
    let adapterInfo = null;
    let currentRunKey = null;

    // Probe navigator.gpu & requestAdapter() on a lightweight same-origin secure page
    // before loading the heavy WASM bundle so GPU-less runners fail fast as 'unavailable'.
    await command('Page.navigate', {url: `${baseUrl}/__probe.html`});
    await until(() => evaluate('document.readyState === "complete"'), 'probe page load', 15000);

    const probeTimeoutMs = Number(process.env.PRIMAL_WEBGPU_PROBE_TIMEOUT_MS || 15000);
    const probe = await evaluate(buildAdapterProbeExpression(probeTimeoutMs));
    if (!probe || !probe.available || !probe.adapter) {
        const reason = probe?.reason || 'navigator.gpu.requestAdapter() returned null';
        if (strictAdapter) {
            assert.ok(false, `Chrome WebGPU adapter unavailable on 127.0.0.1: ${reason}`);
        }
        const summary = buildUnavailableSummary({
            platform: process.platform,
            userAgent: ua,
            reason,
            consoleLogs: consoleLines,
            pageErrors: pageExceptions,
            validationErrors,
            runs: results,
        });
        await writeFile(join(outDir, 'browser-webgpu-summary.json'), JSON.stringify(summary, null, 2) + '\n');
        console.log(JSON.stringify(summary, null, 2));
    } else {
        adapterInfo = probe.adapter;
        const adapterClass = classifyWebGPUAdapter(adapterInfo);
        const {runs: modeRuns, allowSoftwareCompatBoundary} = planAdapterModeRuns({
            adapterClass,
            modes,
            tiers,
        });
        const softwareBoundaryRuns = [];
        try {
            for (const runSpec of modeRuns) {
                const {mode, tier, scene, expectedSpp} = runSpec;
                const runKey = `mode${mode}_${tier}`;
                currentRunKey = runKey;
                const errStart = validationErrors.length;
                const excStart = pageExceptions.length;
                const fatalStart = fatalErrors.length;
                const url = `${baseUrl}/wasm.html?mode=${mode}&tier=${tier}`;
                try {
                    await command('Page.navigate', {url});

                    const report = await until(async () => {
                        if (fatalErrors.length > fatalStart) throw new Error('Fatal WebGPU init error: ' + fatalErrors.slice(fatalStart).join('; '));
                        if (pageExceptions.length > excStart) throw new Error('Browser exception: ' + pageExceptions.slice(excStart).join('; '));
                        return await evaluate('window.__PRIMAL_WEBGPU_GI_REPORT || window.__PRIMAL_WEBGPU_REPORT || null');
                    }, `WebGPU report (mode=${mode}, tier=${tier})`, 120000);

                    const live = await until(async () => {
                        if (fatalErrors.length > fatalStart) throw new Error('Fatal WebGPU init error: ' + fatalErrors.slice(fatalStart).join('; '));
                        if (pageExceptions.length > excStart) throw new Error('Browser exception: ' + pageExceptions.slice(excStart).join('; '));
                        return await evaluate('window.__PRIMAL_WEBGPU_LIVE || null');
                    }, `WebGPU live frames (mode=${mode}, tier=${tier})`, 60000);

                    const sessionState = await evaluate(`(() => {
                        const c = document.querySelector('canvas');
                        return {
                            visibilityState: document.visibilityState,
                            canvasWidth: c ? c.width : 0,
                            canvasHeight: c ? c.height : 0,
                        };
                    })()`);

                    const shot = await command('Page.captureScreenshot', {format: 'png'});
                    const shotPath = join(outDir, `browser-webgpu-mode${mode}-${tier}.png`);
                    await writeFile(shotPath, Buffer.from(shot.data, 'base64'));

                    const tierValErrors = validationErrors.slice(errStart);
                    const validation = validateSessionAndReport(runSpec, {
                        sessionState,
                        report,
                        validationErrors: tierValErrors,
                    });
                    results[runKey] = {
                        mode,
                        scene,
                        tier,
                        expectedSpp,
                        actualSpp: validation.actualSpp,
                        sessionState,
                        timings: {
                            rafMs: live?.rafMs ?? null,
                            cpuMs: live?.cpuMs ?? null,
                            gpuMs: live?.gpuMs ?? null,
                        },
                        report,
                        live,
                        validationErrors: tierValErrors,
                        validationPassed: validation.valid,
                        validationFailures: validation.errors,
                        screenshot: shotPath,
                    };
                    assert.equal(validation.valid, true, `WebGPU verification failed in ${runKey}: ${validation.errors.join('; ')}`);
                } catch (runErr) {
                    const runReason = runErr && runErr.message ? String(runErr.message) : String(runErr);
                    const tierValErrors = validationErrors.slice(errStart);
                    if (
                        allowSoftwareCompatBoundary &&
                        tierValErrors.length === 0 &&
                        isSoftwareSyncBoundaryError(runReason)
                    ) {
                        console.warn(`[verify_webgpu_browser] Software adapter sync boundary in ${runKey}: ${runReason}`);
                        softwareBoundaryRuns.push({
                            runKey,
                            mode,
                            tier,
                            expectedSpp,
                            reason: runReason,
                        });
                        results[runKey] = {
                            mode,
                            scene,
                            tier,
                            expectedSpp,
                            actualSpp: null,
                            validationErrors: tierValErrors,
                            validationPassed: false,
                            softwareBoundaryExceeded: true,
                            failureReason: runReason,
                        };
                        continue;
                    }
                    throw runErr;
                }
            }

            const mode12VerifiedTiers = new Set(
                Object.values(results)
                    .filter(r => r.mode === 12 && r.validationPassed)
                    .map(r => r.tier),
            );
            const mode11VerifiedRuns = Object.values(results)
                .filter(r => r.mode === 11 && r.validationPassed);

            if (allowSoftwareCompatBoundary && softwareBoundaryRuns.length > 0) {
                const deviceInitialized = hasDeviceInitializationEvidence(consoleLogs);
                if (validationErrors.length > 0 || (!deviceInitialized && mode12VerifiedTiers.size === 0 && mode11VerifiedRuns.length === 0)) {
                    throw new Error(
                        `Software adapter ${adapterClass.adapterName} failed without device/tier evidence: ` +
                        softwareBoundaryRuns.map(r => `${r.runKey}(${r.reason})`).join('; '),
                    );
                }
                const summary = buildSoftwareCompatSummary({
                    platform: process.platform,
                    userAgent: ua,
                    adapterInfo,
                    runs: results,
                    softwareBoundaryRuns,
                    deviceInitialized,
                    consoleLogs,
                    pageErrors: pageExceptions,
                    validationErrors,
                });
                await writeFile(join(outDir, 'browser-webgpu-summary.json'), JSON.stringify(summary, null, 2) + '\n');
                console.log(JSON.stringify(summary, null, 2));
            } else {
                const summary = {
                    passed: true,
                    status: 'passed',
                    platform: process.platform,
                    userAgent: ua,
                    browserAdapter: adapterInfo,
                    adapterKind: adapterClass.adapterKind,
                    adapterName: adapterClass.adapterName,
                    qualificationStatus: adapterClass.qualificationStatus,
                    mode12TiersVerified: mode12VerifiedTiers.size,
                    mode11SponzaVerified: mode11VerifiedRuns.length,
                    runs: results,
                };
                await writeFile(join(outDir, 'browser-webgpu-summary.json'), JSON.stringify(summary, null, 2) + '\n');
                console.log(JSON.stringify(summary, null, 2));
            }
        } catch (err) {
            const reason = err && err.message ? String(err.message) : String(err);
            const diag = formatDiagnosticsTail({
                consoleLogs: consoleLines,
                pageErrors: pageExceptions,
                validationErrors,
            });
            console.error(`[verify_webgpu_browser] FAILED in ${currentRunKey || 'startup'}: ${reason}\n${diag}`);
            const summary = buildFailureSummary({
                platform: process.platform,
                userAgent: ua,
                adapterInfo,
                reason,
                failedRun: currentRunKey,
                consoleLogs: consoleLines,
                pageErrors: pageExceptions,
                validationErrors,
                runs: results,
            });
            await writeFile(join(outDir, 'browser-webgpu-summary.json'), JSON.stringify(summary, null, 2) + '\n');
            console.log(JSON.stringify(summary, null, 2));
            process.exitCode = 1;
        }
    }
} finally {
    if (socket && socket.readyState === WebSocket.OPEN) socket.close();
    chrome.kill('SIGTERM');
    await Promise.race([exited, delay(3000)]);
    if (chrome.exitCode === null) chrome.kill('SIGKILL');
    server.close();
    safeRemoveDirSync(profile);
}
