// Smoke-test the deployed launcher, Worker/WASM, and real WebGL2 pipelines in Chrome.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtemp, mkdir, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';

const [url, screenshots] = process.argv.slice(2);
if (!url || !screenshots) throw new Error('Usage: node test-browser.mjs <site URL> <screenshot directory>');
await mkdir(screenshots, {recursive: true});
const profile = await mkdtemp(join(tmpdir(), 'primal-pages-chrome-'));
const executable = process.env.CHROME_BIN || (process.platform === 'darwin'
    ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : 'google-chrome');
const chrome = spawn(executable, ['--headless=new', '--no-sandbox', '--disable-dev-shm-usage',
    '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader',
    '--window-size=1152,900', '--remote-debugging-port=0', '--user-data-dir=' + profile, 'about:blank'],
    {stdio: ['ignore', 'ignore', 'inherit']});
const exited = once(chrome, 'exit');
let socket;

async function until(check, description, timeout = 60000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
        if (chrome.exitCode !== null) throw new Error('Chrome exited: ' + chrome.exitCode);
        const result = await check();
        if (result) return result;
        await delay(100);
    }
    throw new Error('Timed out waiting for ' + description);
}

try {
    const port = await until(async () => {
        try { return (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0]; }
        catch (err) { if (err.code !== 'ENOENT') throw err; }
    }, 'Chrome debugging port');
    const targets = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json();
    socket = new WebSocket(targets.find(target => target.type === 'page').webSocketDebuggerUrl);
    await once(socket, 'open');
    const pending = new Map();
    let sequence = 0;
    socket.addEventListener('message', event => {
        const response = JSON.parse(event.data);
        if (response.method === 'Runtime.exceptionThrown')
            console.error('Browser exception', response.params.exceptionDetails);
        if (pending.has(response.id)) {
            const {resolve, reject} = pending.get(response.id);
            pending.delete(response.id);
            if (response.error) reject(new Error(response.error.message)); else resolve(response.result);
        }
    });
    const command = (method, params = {}) => new Promise((resolve, reject) => {
        const id = ++sequence;
        pending.set(id, {resolve, reject});
        socket.send(JSON.stringify({id, method, params}));
    });
    async function evaluate(expression) {
        const r = await command('Runtime.evaluate', {expression, returnByValue: true});
        if (r.exceptionDetails) throw new Error(r.result.description || r.exceptionDetails.text);
        return r.result.value;
    }
    await command('Runtime.enable');
    await command('Page.enable');
    const entry = new URL(url);
    entry.hash = 'fluid';
    await command('Page.navigate', {url: entry.href});
    await until(() => evaluate("document.querySelector('#frame')?.contentDocument?.querySelector('[data-case]') != null"), '流体模拟 tab');
    const inside = script => evaluate("(() => { const doc = document.querySelector('#frame').contentDocument; " + script + " })()");
    const time = () => inside("return parseFloat(doc.querySelector('#time').textContent)");
    const cases = [
        ['water', 0.28], ['explosion', 2.25], ['floating-sphere', 2.0],
        ['fountain', 1.3], ['ocean', 1.0], ['dam-break', 0.53],
        ['trail-burst', 1.45], ['cluster-bloom', 1.60]
    ];
    assert.equal(await inside("return doc.querySelectorAll('button[data-case]').length"), cases.length);
    for (const [i, [name, sampleTime]] of cases.entries()) {
        await inside("doc.querySelector('button[data-case=\"" + i + "\"]').click()");
        await until(() => inside("if(doc.body.dataset.state==='error') throw Error(doc.querySelector('#message').textContent); return doc.body.dataset.state==='ready' && doc.body.dataset.case==='" + i + "'"), 'case ' + i);
        if (i === 6 || i === 7) {
            await until(async () => (await time()) >= 0.45, 'staged smoke prelude');
            await inside("doc.querySelector('#play').click()");
            const prelude = await command('Page.captureScreenshot', {format: 'png'});
            await writeFile(join(screenshots, name + '-prelude.png'), Buffer.from(prelude.data, 'base64'));
            await inside("doc.querySelector('#play').click()");
        }
        await until(async () => (await time()) >= sampleTime, 'native steps for case ' + i, 90000);
        assert.ok(await inside("return !!doc.querySelector('canvas').getContext('webgl2')"));
        assert.equal(await inside("return doc.querySelector('#speed').value"), '1');
        assert.equal(await inside("return doc.querySelector('#quality').value"), 'high');
        const volumeCase = i === 1 || i === 6 || i === 7;
        if (volumeCase) {
            assert.equal(await inside("return doc.querySelector('#grid').textContent"), '90 × 140 × 90');
        } else {
            assert.ok(await inside("return parseInt(doc.querySelector('#triangles').textContent.replace(/[^0-9]/g,'')) > 0"));
        }
        if (i === 2) {
            const beforePush = await time();
            await inside("doc.querySelector('#push').click()");
            await until(async () => (await time()) >= beforePush + 0.2, 'water response after the push');
            await until(() => inside("const f=parseFloat(doc.querySelector('#lift').textContent), r=parseFloat(doc.querySelector('#reaction').textContent); return Math.abs(f)>0.01 && Math.abs(f+r)<0.1"), 'opposite nonzero fluid/body forces');
        }
        await inside("doc.querySelector('#play').click()");
        await delay(250);
        const paused = await time();
        await delay(250);
        assert.equal(await time(), paused, 'the displayed simulation clock must stop');
        const shot = await command('Page.captureScreenshot', {format: 'png'});
        await writeFile(join(screenshots, name + '.png'), Buffer.from(shot.data, 'base64'));
        if (i === 0 || volumeCase) {
            const media = await inside("return doc.querySelector('#recording').href");
            const response = await fetch(media, {method:'HEAD'});
            assert.equal(response.status, 200);
            assert.match(response.headers.get('content-type') || '', /^video\/mp4/i);
        }
        await inside("doc.querySelector('#restart').click()");
        await until(async () => (await time()) < paused, 'restart case ' + i);
        if (i === 0 || volumeCase) {
            const selectQuality = value => inside("const q=doc.querySelector('#quality'); q.value='" + value + "'; q.dispatchEvent(new Event('change'));");
            const metric = () => inside(i === 0
                ? "return Number(doc.querySelector('#particles').textContent.replace(/[^0-9]/g,''))"
                : "return parseInt(doc.querySelector('#grid').textContent)");
            await until(async () => (await metric()) > 0, 'high resolution stats');
            const high = await metric();
            await selectQuality('standard');
            await until(async () => { const n = await metric(); return n > 0 && n < high; }, 'standard simulation resolution');
            await selectQuality('high');
            await until(async () => (await metric()) === high, 'restore high simulation resolution');
        }
        console.log('Verified interactive case', name, 'at', paused, 's');
    }
    const selectScene = i => inside("doc.querySelector('button[data-case=\"" + i + "\"]').click()");
    const readSpeed = () => inside("return doc.querySelector('#speed').value");
    await selectScene(6);
    await until(() => inside("return !doc.querySelector('#speed').disabled"), 'trail speed control');
    await inside("const speed=doc.querySelector('#speed'); speed.value='0.5'; speed.dispatchEvent(new Event('change'))");
    await selectScene(7);
    assert.equal(await readSpeed(), '1', 'cluster speed must be independent of trail speed');
    await selectScene(6);
    assert.equal(await readSpeed(), '0.5', 'the trail speed must survive scene switching');
    for (const [key, id] of [['trail-burst', 6], ['cluster-bloom', 7]]) {
        const direct = new URL('fluid/', url);
        direct.searchParams.set('case', key);
        await command('Page.navigate', {url: direct.href});
        await until(() => evaluate("document.body?.dataset.state==='ready' && document.body.dataset.case==='" + id + "'"), 'direct link ' + key);
        assert.equal(await evaluate("document.querySelector('nav button[aria-pressed=true]').dataset.case"), String(id));
    }
} finally {
    socket?.close();
    if (chrome.exitCode === null) chrome.kill('SIGTERM');
    await exited;
    await rm(profile, {recursive: true, force: true, maxRetries: 3});
}
