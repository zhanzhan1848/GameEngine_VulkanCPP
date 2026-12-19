// Optional end-to-end test with actual WebGPU and Sponza. Use Node 22+ with
// Playwright installed, then pass a staged Pages directory and a screenshot folder.
const assert = require('node:assert/strict');
const {createServer} = require('node:http');
const {createReadStream} = require('node:fs');
const {stat, mkdir} = require('node:fs/promises');
const {join, extname, resolve, sep} = require('node:path');
const {chromium} = require('playwright');

async function test() {
  const root = resolve(process.argv[2]);
  const output = resolve(process.argv[3]);
  await mkdir(output, {recursive: true});
  const types = {'.html':'text/html; charset=utf-8', '.js':'text/javascript', '.css':'text/css', '.wasm':'application/wasm'};
  const server = createServer(async (req, res) => {
    const {pathname} = new URL(req.url, 'http://localhost');
    const path = join(root, decodeURIComponent(pathname === '/' ? '/index.html' : pathname));
    if (pathname === '/favicon.ico') return res.writeHead(204).end();
    const info = await stat(path).catch(() => null);
    if (!path.startsWith(root + sep) || !info?.isFile()) return res.writeHead(404).end();
    res.writeHead(200, {'Content-Type': types[extname(path)] || 'application/octet-stream', 'Content-Length':info.size});
    createReadStream(path).pipe(res);
  });
  await new Promise(done => server.listen(0, '127.0.0.1', done));
  let browser;
  try {
    browser = await chromium.launch({channel: 'chrome', headless: true,
      args: process.platform === 'darwin' ? ['--use-angle=metal'] : []});
    const page = await browser.newPage({viewport: {width: 1440, height: 940}});
    const faults = [];
    page.on('pageerror', error => { faults.push(error.message); console.error(error); });
    page.on('console', message => {
      const text = message.text();
      if (/validation error|device error|invalid (bind|command|render|compute|shader)|compilation error|uncaptured error/i.test(text))
        faults.push(text);
      if (faults.length || /DawnPlay|WorldLights|Initialized|error|fail|fps/i.test(text)) console.log(text.slice(0, 1400));
    });
    await page.goto('http://127.0.0.1:' + server.address().port + '/#play');
    const tab = page.locator('[data-tab=play]');
    assert.equal(await tab.getAttribute('aria-pressed'), 'true');
    const frame = page.frame({url: /play\.html/});
    assert.ok(frame, 'no play iframe, check WebGPU availability');
    console.log('WebGPU', await frame.evaluate(async () => {
      const adapter = await navigator.gpu.requestAdapter();
      return [adapter?.info?.vendor, adapter?.info?.architecture, adapter?.info?.isFallbackAdapter];
    }));
    const wait = (fn, arg) => frame.waitForFunction(fn, arg, {timeout: 90000});
    const state = () => frame.evaluate(() => window.primalPlay.state);
    const shot = async name => {
      console.log(name, await state());
      await page.screenshot({path: join(output, name + '.png')});
    };
    await wait(() => window.primalPlay?.state?.frame >= 5 || !document.getElementById('retry').hidden);
    assert.equal(await frame.locator('#retry').isVisible(), false, await frame.locator('#message').textContent());
    assert.equal((await state()).lamp, 1);
    assert.equal((await state()).mana, 100);
    await shot('spawn');
    const start = await state();
    await page.waitForTimeout(2500);
    console.log('Idle FPS', ((await state()).frame - start.frame) / 2.5);
    for (const level of [2, 0, 1]) {
      await page.keyboard.press('e');
      await wait(level => window.primalPlay.state.lamp === level, level);
    }
    await page.keyboard.down('s');
    await wait(() => window.primalPlay.state.x < -.1);
    await page.keyboard.up('s');
    await page.keyboard.press('e');
    await wait(() => window.primalPlay.state.lamp === 2);
    await shot('headlights');
    await page.keyboard.down('e');
    await page.keyboard.down('e'); // Chrome auto-repeat must not re-toggle.
    await wait(() => window.primalPlay.state.lamp === 0);
    await page.keyboard.up('e');
    await shot('lights-off');
    await page.keyboard.press('e');
    await wait(() => window.primalPlay.state.lamp === 1);
    await page.keyboard.press('Space');
    await wait(() => window.primalPlay.state.y > .3);
    await wait(() => window.primalPlay.state.grounded);
    for (let i = 1; i <= 6; ++i) {
      const before = (await state()).frame;
      await page.keyboard.press('q');
      await wait(n => window.primalPlay.state.frame >= n + 2, before);
      assert.equal((await state()).count, Math.min(5, i));
      assert.equal(await frame.locator('#mp').evaluate(e => e.value), Math.max(100 - 20*i, 0));
    }
    await shot('orbs');
    await page.keyboard.down('d');
    await wait(() => window.primalPlay.state.z >= 1.9);
    await page.keyboard.up('d');
    await shot('curtain');
    await page.keyboard.down('a');
    await wait(() => window.primalPlay.state.z <= .1);
    await page.keyboard.up('a');
    await page.keyboard.down('w');
    await wait(() => window.primalPlay.state.x >= .3);
    await page.keyboard.up('w');
    const beforeTurn = await state();
    await page.mouse.move(420, 480);
    await page.mouse.down();
    await page.mouse.move(944, 480, {steps: 6});
    await page.mouse.up();
    await page.keyboard.down('w');
    await wait(z => window.primalPlay.state.z > z + .25, beforeTurn.z);
    await page.keyboard.up('w');
    assert.ok(Math.abs((await state()).x - beforeTurn.x) < .1, 'W should follow the rotated camera');
    await page.setViewportSize({width: 420, height: 780});
    await page.waitForTimeout(200);
    const bounds = await frame.evaluate(() => {
      const box = id => document.getElementById(id).getBoundingClientRect();
      return [box('canvas').bottom <= box('keys').top + 1, box('hud').left > box('canvas').left,
              box('hud').bottom < box('canvas').bottom, document.body.scrollWidth <= innerWidth];
    });
    assert.ok(bounds.every(Boolean), 'HUD and external controls should fit a narrow viewport');
    assert.equal((await state()).mana, 0);
    assert.deepEqual(faults, []);
  } finally {
    await browser?.close();
    server.close();
  }
}
test().catch(error => { console.error(error); process.exitCode = 1; });
