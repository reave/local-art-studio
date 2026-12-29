// Shows the wallpaper in a browser on this PC, with a stand-in for Wallpaper Engine: pretend music and a settings panel.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { build } from './build.mjs';

const STAND_IN = `
window.wallpaperRegisterAudioListener = (hear) => setInterval(() => {
  const s = performance.now() / 1000;
  const beat = Math.pow(1 - (s * 1.8) % 1, 3);
  hear(Array.from({ length: 128 }, (_, i) => (i % 64 < 8 ? beat * 0.03 : 0.004 * (1 + Math.sin(s * 5 + i)))));
}, 33);
addEventListener('load', () => {
  const box = document.createElement('div');
  box.style.cssText = 'position:fixed;right:12px;bottom:12px;padding:12px;background:#0008;color:#fff;font:13px system-ui';
  for (const [key, s] of Object.entries(Settings.SETTINGS)) {
    if (s.type === 'color') continue;
    const input = Object.assign(document.createElement('input'), s.type === 'bool'
      ? { type: 'checkbox', checked: s.value } : { type: 'range', min: s.min, max: s.max, value: s.value });
    input.oninput = () => wallpaperPropertyListener.applyUserProperties(
      { [key]: { value: s.type === 'bool' ? input.checked : Number(input.value) } });
    const label = document.createElement('label');
    label.style.display = 'block';
    label.append(input, ' ' + s.text);
    box.append(label);
  }
  if (!new URLSearchParams(location.search).has('clean')) document.body.append(box);
});`;
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp' };
const port = Number(process.env.PORT) || 8080;
const out = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'wallpaper-')), 'preview');

http.createServer((req, res) => {
  const name = path.basename(new URL(req.url, 'http://x').pathname) || 'index.html';
  if (name === 'index.html') build(out, [STAND_IN]); // a reload shows your last change
  const file = path.join(out, name);
  if (!fs.existsSync(file)) { res.writeHead(404).end(); return; }
  res.writeHead(200, { 'content-type': TYPES[path.extname(file)] || 'application/octet-stream', 'cache-control': 'no-store' });
  res.end(fs.readFileSync(file));
}).listen(port, '127.0.0.1', () => console.log(`http://127.0.0.1:${port}  (reload after a change, Ctrl+C to stop)`));
