// capture.mjs URL OUT_DIR [WIDTH HEIGHT]
// Opens the page in a separate, headless Chrome and, through the DevTools protocol, saves:
//   screenshot.png   Chrome's own screenshot (for comparison)
//   skp/layer_N.skp  the drawing commands of every layer (Skia pictures), dumped by Chrome itself
//   layers.json      where every layer sits on screen (paint order)
//   chars.txt        every character on the page (to cut web fonts down)
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';

const [url, outArg, width = '1280', height = '900'] = process.argv.slice(2);
if (!url || !outArg) { console.error('usage: node capture.mjs URL OUT_DIR [WIDTH HEIGHT]'); process.exit(2); }
const outDir = path.resolve(outArg);
fs.mkdirSync(path.join(outDir, 'skp'), { recursive: true });
const chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'skpshot-'));
const port = 9300 + Math.floor(Math.random() * 600);
const proc = spawn(chrome, ['--headless=new', `--user-data-dir=${profile}`, '--no-first-run', '--enable-gpu-benchmarking',
  '--no-sandbox', `--remote-debugging-port=${port}`, `--window-size=${width},${height}`, '--force-device-scale-factor=1',
  '--hide-scrollbars', 'about:blank'], { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const cleanup = async () => {
  const gone = new Promise(r => proc.once('exit', r));
  try { proc.kill(); } catch {}
  await Promise.race([gone, sleep(5000)]);
  fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 300 });
};

try {
  let targets;
  for (let i = 0; i < 50 && !targets; i++) { try { targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); } catch { await sleep(200); } }
  if (!targets) throw new Error('Chrome did not start (set CHROME to its path)');
  const ws = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl);
  let id = 0; const pending = new Map(); let layers = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.method === 'LayerTree.layerTreeDidChange' && m.params.layers) layers = m.params.layers;
    if (pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  };
  await new Promise(r => ws.onopen = r);
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async expr => (await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })).result.result.value;

  await send('Page.enable');
  await send('Page.navigate', { url });
  await sleep(Number(process.env.WAIT_MS || 6000));
  await send('LayerTree.enable');
  await sleep(1000);
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(outDir, 'screenshot.png'), Buffer.from(shot.result.data, 'base64'));
  const ok = await ev(`typeof chrome !== 'undefined' && !!(chrome.gpuBenchmarking && chrome.gpuBenchmarking.printToSkPicture)`);
  if (!ok) throw new Error('this Chrome has no chrome.gpuBenchmarking.printToSkPicture');
  await ev(`chrome.gpuBenchmarking.printToSkPicture(${JSON.stringify(path.join(outDir, 'skp'))})`);
  const chars = await ev(`(() => {
    let s = document.documentElement.innerText || '';
    for (const e of document.querySelectorAll('input,textarea')) s += e.value + (e.placeholder || '');
    for (const e of document.querySelectorAll('*')) for (const p of ['::before', '::after']) {
      const c = getComputedStyle(e, p).content; if (c && c !== 'none' && c !== 'normal') s += c;
    }
    return [...new Set(s)].join('');
  })()`);
  fs.writeFileSync(path.join(outDir, 'chars.txt'), chars);
  fs.writeFileSync(path.join(outDir, 'layers.json'), JSON.stringify(layers.map(l => ({
    id: l.layerId, parent: l.parentLayerId, x: l.offsetX, y: l.offsetY, w: l.width, h: l.height,
    transform: l.transform, draws: l.drawsContent, invisible: !!l.invisible })), null, 1));
  console.log(JSON.stringify({ layers: layers.filter(l => l.drawsContent).length, skp: fs.readdirSync(path.join(outDir, 'skp')).length }));
  ws.close();
} finally { await cleanup(); }
