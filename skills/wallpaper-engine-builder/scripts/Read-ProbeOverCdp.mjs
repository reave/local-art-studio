#!/usr/bin/env node
// Reads the probe wallpaper's results (window.__probe) from a running Wallpaper Engine over its CEF
// devtools port, read-only, with no dependencies (Node 22+: global fetch and WebSocket).
//
//   node Read-ProbeOverCdp.mjs [--port 8080] [--match probe] [--out probe.json] [--expr "<js>"] [--list]
//
// Needs Wallpaper Engine's "CEF devtools port" (Settings > General, bottom; the docs suggest 8080) to be
// set by the user, and the probe applied. --match picks the page whose URL contains the text (default:
// the first page that has window.__probeJSON). --expr evaluates another read-only expression instead,
// e.g. --expr "JSON.stringify({w: innerWidth, dpr: devicePixelRatio})" for any wallpaper.
// --list prints the debuggable pages and exits. Nothing is changed in the page or in Wallpaper Engine.
import { writeFileSync } from 'node:fs';

const args = process.argv.slice(2);
const opt = (name, def) => { const i = args.indexOf(name); return i >= 0 && i + 1 < args.length ? args[i + 1] : def; };
const port = Number(opt('--port', '8080'));
const match = opt('--match', '');
const out = opt('--out', '');
const expr = opt('--expr', "typeof window.__probeJSON === 'function' ? window.__probeJSON() : null");

async function evaluate(wsUrl, expression) {
  const ws = new WebSocket(wsUrl);
  await new Promise((ok, fail) => { ws.onopen = ok; ws.onerror = () => fail(new Error('websocket failed: ' + wsUrl)); });
  const reply = new Promise((ok, fail) => {
    const timer = setTimeout(() => fail(new Error('no reply in 10 s')), 10000);
    ws.onmessage = (m) => {
      const msg = JSON.parse(m.data);
      if (msg.id !== 1) return;
      clearTimeout(timer);
      if (msg.error) fail(new Error(msg.error.message));
      else if (msg.result.exceptionDetails) fail(new Error(msg.result.exceptionDetails.text));
      else ok(msg.result.result.value);
    };
  });
  ws.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: { expression, returnByValue: true } }));
  try { return await reply; } finally { ws.close(); }
}

let list;
try {
  list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
} catch (e) {
  console.error(`No devtools endpoint on 127.0.0.1:${port}. Set "CEF devtools port" in Wallpaper Engine (Settings > General), ` +
    `apply the wallpaper, and pass --port. (${e.message})`);
  process.exit(2);
}
const pages = list.filter((t) => t.type === 'page' && t.webSocketDebuggerUrl);
if (args.includes('--list')) {
  for (const p of pages) console.log(p.url);
  process.exit(0);
}
const candidates = match ? pages.filter((p) => p.url.includes(match)) : pages;
for (const p of candidates) {
  let value;
  try { value = await evaluate(p.webSocketDebuggerUrl, expr); } catch (e) { console.error(`${p.url}: ${e.message}`); continue; }
  if (value === null || value === undefined) continue;
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2);
  if (out) { writeFileSync(out, text); console.error(`wrote ${out} from ${p.url}`); }
  else console.log(text);
  process.exit(0);
}
console.error(`No page answered. Pages seen:\n${pages.map((p) => '  ' + p.url).join('\n') || '  (none)'}`);
process.exit(1);
