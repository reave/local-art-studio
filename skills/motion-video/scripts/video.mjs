// motion-video: turn local art into a finished video with HyperFrames, on this PC.
//
//   node video.mjs setup --plan | --install   show / do the one-time install (pinned packages plus a headless Chrome)
//   node video.mjs status                     what is installed; exit 2 when something is missing
//   node video.mjs new DIR (--scenes S.json | MEDIA...) [--size WxH] [--fps N] [--seconds N] [--music FILE] [--commercial]
//   node video.mjs lint|check|snapshot|preview|render|info|compositions|beats DIR [HyperFrames options]
//   node video.mjs docs [TOPIC]
//
// HyperFrames' cloud, sharing, sign-in and paid commands are refused, and its telemetry and self-update are off.
// Exit codes: 0 done, 1 a message or a failed check, 2 not set up, 5 a restricted model in a commercial video.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SKILL = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const LOCK = path.join(SKILL, 'assets', 'hyperframes');
const PINS = JSON.parse(fs.readFileSync(path.join(LOCK, 'package.json'), 'utf8')).dependencies;
const HOME = process.env.LOCAL_ART_STUDIO_HOME || path.join(os.homedir(), '.claude', 'local-art-studio');
const BASE = path.join(HOME, 'motion-video');
const TOOLS = path.join(BASE, `hyperframes-${PINS.hyperframes}`);
const CLI = path.join(TOOLS, 'node_modules', 'hyperframes', 'bin', 'hyperframes.mjs');
const PROJECT_FILE = 'motion-video.json';
const MIN_NODE = [22, 19];
const PASS = ['lint', 'check', 'snapshot', 'preview', 'render', 'info', 'compositions', 'beats'];
const IMAGES = ['.png', '.jpg', '.jpeg', '.webp'];
const VIDEOS = ['.mp4', '.webm', '.mov'];
const AUDIO = ['.mp3', '.wav', '.m4a', '.ogg', '.flac'];
const MOTIONS = ['in', 'out', 'left', 'right', 'none'];
const FITS = ['cover', 'contain', 'pixel'];
const GET_FFMPEG = 'winget install Gyan.FFmpeg   (then open a new terminal, so PATH is read again)';
const GET_NODE = 'winget install OpenJS.NodeJS.LTS   (then open a new terminal)';

class Stop extends Error {
  constructor(message, code = 1) { super(message); this.code = code; }
}

// ---------------------------------------------------------------- running tools
function toolEnv() {
  return {
    ...process.env,
    HYPERFRAMES_NO_TELEMETRY: '1', DO_NOT_TRACK: '1', HYPERFRAMES_SKIP_SKILLS: '1',
    HYPERFRAMES_NO_UPDATE_CHECK: '1', HYPERFRAMES_NO_AUTO_INSTALL: '1', HYPERFRAMES_NO_OPTIONAL_INSTALL: '1',
    HYPERFRAMES_CONFIG_DIR: path.join(BASE, 'config'), // its own settings: never a HeyGen sign-in made elsewhere
    HYPERFRAMES_CACHE_DIR: path.join(BASE, 'cache'), // with the downloaded Chrome: deleting BASE removes everything
  };
}

function hyperframes(args, opts = {}) {
  const r = spawnSync(process.execPath, [CLI, ...args], { stdio: 'inherit', env: toolEnv(), ...opts });
  if (r.error) throw new Stop(`could not run HyperFrames: ${r.error.message}`);
  return r;
}

function nodeOk() {
  const [a, b] = process.versions.node.split('.').map(Number);
  return a > MIN_NODE[0] || (a === MIN_NODE[0] && b >= MIN_NODE[1]);
}

function ffTool(name) { // name: ffmpeg | ffprobe. The command that works, or null.
  const cmd = process.env[`HYPERFRAMES_${name.toUpperCase()}_PATH`] || name;
  const r = spawnSync(cmd, ['-version'], { encoding: 'utf8' });
  return r.status === 0 ? { cmd, version: (r.stdout.match(/version (\S+)/) || [])[1] || '?' } : null;
}

function chromePath() {
  if (!fs.existsSync(CLI)) return null;
  const r = hyperframes(['browser', 'path'], { stdio: 'pipe', encoding: 'utf8' });
  const last = (r.stdout || '').trim().split(/\r?\n/).pop();
  return r.status === 0 && last && fs.existsSync(last) ? last : null;
}

function npmCli() { // npm's own JS file: Node refuses to spawn npm.cmd without a shell on Windows
  const dir = path.dirname(process.execPath);
  return [path.join(dir, 'node_modules'), path.join(dir, '..', 'lib', 'node_modules')]
    .map((d) => path.join(d, 'npm', 'bin', 'npm-cli.js')).find((p) => fs.existsSync(p));
}

// ---------------------------------------------------------------- setup and status
function facts() {
  return { node: nodeOk(), ffmpeg: ffTool('ffmpeg'), ffprobe: ffTool('ffprobe'),
    tools: fs.existsSync(CLI), chrome: chromePath() };
}

function report(f) {
  const line = (ok, name, text) => console.log(`${ok ? 'ok     ' : 'MISSING'}  ${name.padEnd(12)} ${text}`);
  line(f.node, 'Node.js', f.node ? process.versions.node
    : `${process.versions.node} is too old, ${MIN_NODE.join('.')} or newer is needed: ${GET_NODE}`);
  line(f.ffmpeg, 'FFmpeg', f.ffmpeg ? f.ffmpeg.version : GET_FFMPEG);
  line(f.ffprobe, 'FFprobe', f.ffprobe ? f.ffprobe.version : 'comes with FFmpeg');
  line(f.tools, 'HyperFrames', f.tools ? `${PINS.hyperframes} in ${TOOLS}` : 'run: setup --plan');
  line(f.chrome, 'Chrome', f.chrome || 'setup --install gets the headless one HyperFrames pins');
  return f.node && f.ffmpeg && f.ffprobe && f.tools && f.chrome;
}

function setup(args) {
  const install = args.includes('--install');
  const bad = args.find((a) => a !== '--install' && a !== '--plan');
  if (bad) throw new Stop(`setup takes --plan or --install, not ${bad}`);
  const f = facts();
  report(f);
  if (!install) {
    console.log(`
== Plan (nothing was changed)
Install into   ${TOOLS}   (about 130 MB)
From npm       hyperframes ${PINS.hyperframes} (Apache-2.0), gsap ${PINS.gsap} (GSAP standard "no charge" licence,
               https://gsap.com/standard-license), @fontsource/inter ${PINS['@fontsource/inter']} (OFL-1.1), and what they
               need, at the exact versions and hashes in ${path.join(LOCK, 'package-lock.json')}
Chrome         ${f.chrome ? `already here: ${f.chrome}` : 'the headless Chrome this HyperFrames version pins, from Google (a few hundred MB on disk)'}
Not installed  Node.js and FFmpeg: use the lines above if one is missing
Free, and no account is used. After the user's yes: setup --install`);
    return 0;
  }
  if (!f.node) throw new Stop(`Node.js ${MIN_NODE.join('.')} or newer is needed: ${GET_NODE}`, 2);
  if (!f.tools) {
    const npm = npmCli();
    if (!npm) throw new Stop(`npm was not found beside ${process.execPath}. Install Node.js from nodejs.org: ${GET_NODE}`, 2);
    fs.mkdirSync(BASE, { recursive: true });
    const tmp = fs.mkdtempSync(path.join(BASE, 'installing-'));
    try {
      for (const n of ['package.json', 'package-lock.json']) fs.copyFileSync(path.join(LOCK, n), path.join(tmp, n));
      const r = spawnSync(process.execPath, [npm, 'ci', '--ignore-scripts', '--no-audit', '--no-fund'],
        { cwd: tmp, stdio: 'inherit' });
      if (r.status !== 0) throw new Stop('npm could not install the packages (see above). Nothing was kept; run it again.');
      fs.rmSync(TOOLS, { recursive: true, force: true }); // only ever a half-made copy: f.tools was false
      fs.renameSync(tmp, TOOLS);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  }
  if (!f.chrome && hyperframes(['browser', 'ensure']).status !== 0) throw new Stop('the Chrome download failed; run setup --install again.');
  console.log('');
  if (!report(facts())) throw new Stop('Not finished: install what is marked MISSING, then run status.', 2);
  console.log('Setup complete.');
  return 0;
}

function requireSetup() {
  if (!nodeOk()) throw new Stop(`Node.js ${MIN_NODE.join('.')} or newer is needed: ${GET_NODE}`, 2);
  if (!fs.existsSync(CLI)) throw new Stop('motion-video is not set up on this PC yet. Run: setup --plan', 2);
}

// ---------------------------------------------------------------- what made a file (the commercial gate)
// ComfyUI writes its graph into the PNG, WebP or MP4 it saves, so the model file names can be read back out of the
// bytes. A picture saved again by another program usually has no record: that is reported, never treated as clean.
function readJson(file) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')); } catch { return null; }
}

function modelFacts() {
  const catalogue = readJson(path.join(SKILL, '..', 'local-ai-art', 'assets', 'models.json'));
  if (!catalogue) return null;
  const files = new Map();
  const ids = new Map(catalogue.models.map((m) => [m.id, m.commercial_output]));
  for (const m of catalogue.models) if (m.dest) files.set(path.posix.basename(m.dest).toLowerCase(), m.commercial_output);
  const prof = readJson(path.join(HOME, 'local-ai-art.json')) || {};
  const models = prof.models_dir || (prof.stack_dir && path.join(prof.stack_dir, 'models'));
  const loras = new Map();
  let names = [];
  try { names = models ? fs.readdirSync(path.join(models, 'loras')) : []; } catch { /* no LoRA folder */ }
  for (const n of names) {
    const lora = readJson(path.join(models, 'loras', n, 'lora.json'));
    if (lora) loras.set(n.toLowerCase(), lora.commercial_output === 'yes' && ids.get(lora.base) === 'yes' ? 'yes' : 'restricted');
  }
  return { files, loras };
}

function fileText(file) {
  const size = fs.statSync(file).size;
  const part = 32 * 1024 * 1024; // the record is at the start or the end of a file
  if (size <= 2 * part) return fs.readFileSync(file, 'latin1');
  const fd = fs.openSync(file, 'r');
  try {
    return [0, size - part].map((at) => {
      const b = Buffer.alloc(part);
      fs.readSync(fd, b, 0, part, at);
      return b.toString('latin1');
    }).join('\n');
  } finally { fs.closeSync(fd); }
}

// {restricted: [model...], unknown: [model...], recorded: bool}
function madeWith(file, known) {
  const names = new Set();
  for (const m of fileText(file).matchAll(/"([^"\r\n]{1,300}\.(?:safetensors|ckpt|gguf|sft|pth?))\\?"/gi)) names.add(m[1]);
  const out = { restricted: [], unknown: [], recorded: names.size > 0 };
  for (const n of names) {
    const parts = n.split(/[\\/]+/);
    const state = known.files.get(parts.at(-1).toLowerCase()) || (parts.length > 1 && known.loras.get(parts.at(-2).toLowerCase()));
    if (!state) out.unknown.push(parts.at(-1));
    else if (state !== 'yes') out.restricted.push(parts.at(-1));
  }
  return out;
}

function licenceGate(files, commercial) {
  const known = modelFacts();
  if (!known) {
    if (commercial) throw new Stop('a commercial video needs the local-ai-art skill beside this one: its model list says which art may be sold.', 5);
    return;
  }
  const refused = [];
  const unsure = [];
  for (const f of files) {
    const made = madeWith(f, known);
    if (made.restricted.length) refused.push(`${path.basename(f)}: made with ${made.restricted.join(', ')}`);
    else if (made.unknown.length) unsure.push(`${path.basename(f)}: ${made.unknown.join(', ')} is not in the model list`);
    else if (!made.recorded) unsure.push(`${path.basename(f)}: no record of what made it`);
  }
  if (refused.length && commercial) {
    throw new Stop(`this video is marked commercial, but some of its art is restricted (an accepted licence does not change that):\n  ${refused.join('\n  ')}\nRemake that art with a commercial-safe model such as sdxl_base.`, 5);
  }
  if (refused.length) console.log(`note: personal use only, because of restricted models:\n  ${refused.join('\n  ')}`);
  if (unsure.length && commercial) console.log(`CHECK the licence of these yourself before selling the video:\n  ${unsure.join('\n  ')}`);
}

function projectMedia(dir) {
  const skip = new Set(['node_modules', '.hyperframes', 'renders']);
  const found = [];
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) { if (!skip.has(e.name)) found.push(...projectMedia(p)); }
    else if ([...IMAGES, ...VIDEOS, ...AUDIO, '.gif', '.avif'].includes(path.extname(e.name).toLowerCase())) found.push(p);
  }
  return found;
}

// ---------------------------------------------------------------- new: a project from art
function seconds(file) {
  const ff = ffTool('ffprobe');
  if (!ff) throw new Stop(`FFprobe is needed to read ${path.basename(file)}. Install FFmpeg: ${GET_FFMPEG}`, 2);
  const r = spawnSync(ff.cmd, ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', file], { encoding: 'utf8' });
  const n = Number((r.stdout || '').trim());
  if (r.status !== 0 || !(n > 0)) throw new Stop(`cannot read the length of ${file}`);
  return n;
}

function pixelBox(file, w, h) { // pixel art grows by whole numbers only, so every pixel stays the same size
  const ff = ffTool('ffprobe');
  if (!ff) throw new Stop(`FFprobe is needed to read ${path.basename(file)}. Install FFmpeg: ${GET_FFMPEG}`, 2);
  const r = spawnSync(ff.cmd, ['-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'csv=p=0', file], { encoding: 'utf8' });
  const [iw, ih] = (r.stdout || '').trim().split(',').map(Number);
  if (!(iw > 0 && ih > 0)) throw new Stop(`cannot read the size of ${file}`);
  const scale = Math.floor(Math.min(w / iw, h / ih));
  if (scale < 1) throw new Stop(`${path.basename(file)} is ${iw}x${ih}, larger than the ${w}x${h} video, so it cannot stay pixel-exact: use "fit": "contain" or a larger size`);
  return { w: iw * scale, h: ih * scale };
}

const escapeHtml = (s) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const num = (n) => String(Math.round(n * 1000) / 1000);

function number(value, name, min, max) {
  const n = Number(value);
  if (value === '' || value === null || typeof value === 'boolean' || !Number.isFinite(n) || n < min || n > max) {
    throw new Stop(`${name} must be a number from ${min} to ${max}, not ${JSON.stringify(value)}`);
  }
  return n;
}

function oneOf(value, name, list) {
  if (!list.includes(value)) throw new Stop(`${name} must be ${list.join(', ')}, not ${JSON.stringify(value)}`);
  return value;
}

function onlyKeys(obj, name, keys) {
  const bad = Object.keys(obj).filter((k) => !keys.includes(k));
  if (bad.length) throw new Stop(`${name}: unknown key ${bad.join(', ')} (use ${keys.join(', ')})`);
}

function parseNew(args) {
  const o = { media: [] };
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (a === '--commercial') o.commercial = true;
    else if (['--scenes', '--size', '--fps', '--seconds', '--music'].includes(a)) {
      if (i + 1 >= args.length) throw new Stop(`${a} needs a value`);
      o[a.slice(2)] = args[++i];
    } else if (a.startsWith('--')) throw new Stop(`unknown option ${a} for new`);
    else if (!o.dir) o.dir = a;
    else o.media.push(a);
  }
  if (!o.dir) throw new Stop('usage: new DIR (--scenes SCENES.json | MEDIA...) [--size WxH] [--fps N] [--seconds N] [--music FILE] [--commercial]');
  if (!o.scenes === !o.media.length) throw new Stop('give new either --scenes SCENES.json or a list of images and clips');
  return o;
}

function loadPlan(o) {
  let spec = { scenes: o.media.map((media) => ({ media })) };
  let base = process.cwd();
  if (o.scenes) {
    let text;
    try { text = fs.readFileSync(o.scenes, 'utf8').replace(/^\uFEFF/, ''); } catch { throw new Stop(`cannot read ${o.scenes}`); }
    try { spec = JSON.parse(text); } catch (e) { throw new Stop(`${o.scenes} is not valid JSON: ${e.message}`); }
    base = path.dirname(path.resolve(o.scenes));
  }
  if (!spec || !Array.isArray(spec.scenes) || !spec.scenes.length) throw new Stop('the scenes file needs a "scenes" list with at least one scene');
  onlyKeys(spec, 'scenes file', ['size', 'fps', 'seconds', 'fade', 'music', 'music_volume', 'commercial', 'scenes']);
  if (spec.commercial !== undefined && typeof spec.commercial !== 'boolean') throw new Stop('commercial must be true or false');
  const size = /^(\d{2,4})x(\d{2,4})$/.exec(o.size ?? spec.size ?? '1920x1080');
  if (!size || size[1] % 2 || size[2] % 2) throw new Stop('the size must be WIDTHxHEIGHT in even pixels, such as 1920x1080');
  const file = (name, where, kinds, from = base) => {
    if (typeof name !== 'string' || !name) throw new Stop(`${where} needs a file`);
    const p = path.resolve(from, name);
    if (!fs.existsSync(p) || !fs.statSync(p).isFile()) throw new Stop(`${where}: no such file: ${p}`);
    if (!kinds.includes(path.extname(p).toLowerCase())) throw new Stop(`${where}: ${path.basename(p)} is not one of ${kinds.join(' ')}`);
    return p;
  };
  const plan = {
    width: Number(size[1]), height: Number(size[2]), fps: number(o.fps ?? spec.fps ?? 30, 'fps', 1, 120),
    fade: number(spec.fade ?? 0.6, 'fade', 0, 5), commercial: Boolean(o.commercial || spec.commercial),
    music: o.music ? file(o.music, 'music', AUDIO, process.cwd()) : spec.music ? file(spec.music, 'music', AUDIO) : null,
    volume: number(spec.music_volume ?? 0.7, 'music_volume', 0, 1),
  };
  const usual = number(o.seconds ?? spec.seconds ?? 4, 'seconds', 0.2, 600);
  let at = 0;
  plan.scenes = spec.scenes.map((s, i) => {
    const where = `scene ${i + 1}`;
    if (!s || typeof s !== 'object') throw new Stop(`${where} must be an object with "media"`);
    onlyKeys(s, where, ['media', 'seconds', 'caption', 'motion', 'fit', 'loop']);
    const media = file(s.media, where, [...IMAGES, ...VIDEOS]);
    const video = VIDEOS.includes(path.extname(media).toLowerCase());
    if (s.caption !== undefined && typeof s.caption !== 'string') throw new Stop(`${where}: caption must be text`);
    const fit = oneOf(s.fit ?? 'cover', `${where}: fit`, FITS);
    const motion = oneOf(s.motion ?? (video || fit !== 'cover' ? 'none' : i % 2 ? 'out' : 'in'), `${where}: motion`, MOTIONS);
    const length = video ? seconds(media) : null;
    const long = s.seconds === undefined ? (length ?? usual) : number(s.seconds, `${where}: seconds`, 0.2, 600);
    if (video && long > length + 0.05 && !s.loop) {
      throw new Stop(`${where}: ${path.basename(media)} is ${num(length)} s long, but the scene is ${num(long)} s. Shorten the scene, or add "loop": true for a seamless loop.`);
    }
    const box = fit === 'pixel' ? pixelBox(media, plan.width, plan.height) : null;
    const scene = { box, media, video, length, long, at, caption: (s.caption || '').trim(), fit, motion };
    at += long - (i < spec.scenes.length - 1 ? plan.fade : 0);
    return scene;
  });
  plan.scenes.forEach((s, i) => {
    const fades = (i > 0) + (i < plan.scenes.length - 1);
    if (s.long < plan.fade * fades + 0.1) throw new Stop(`scene ${i + 1} is ${num(s.long)} s, too short for its ${num(plan.fade)} s fades: make it longer or lower "fade"`);
  });
  plan.total = at;
  return plan;
}

function page(plan) {
  const { width: w, height: h, total } = plan;
  const body = [];
  const moves = [];
  plan.scenes.forEach((s, i) => {
    const id = `s${i + 1}`;
    const cls = `media ${s.fit}`;
    const style = s.box ? ` style="width: ${s.box.w}px; height: ${s.box.h}px; left: ${Math.floor((w - s.box.w) / 2)}px; top: ${Math.floor((h - s.box.h) / 2)}px"` : '';
    let inner = '';
    if (s.video) { // a loop is the same clip placed again and again
      const step = Math.min(s.length, s.long);
      for (let t = 0, n = 1; t < s.long - 0.02; t += step, n++) {
        inner += `\n        <video id="${id}-v${n}" class="clip ${cls}" src="assets/${s.asset}" muted playsinline${style} data-start="${num(s.at + t)}" data-duration="${num(Math.min(step, s.long - t))}"></video>`;
      }
    } else {
      inner = `\n        <img id="${id}-img" class="clip ${cls}" src="assets/${s.asset}" alt=""${style} data-start="${num(s.at)}" data-duration="${num(s.long)}" />`;
    }
    body.push(`      <div id="${id}" class="scene" style="z-index: ${i + 1}">\n        <div id="${id}-move" class="move">${inner}\n        </div>\n      </div>`);
    if (i > 0 && plan.fade > 0) moves.push(`tl.fromTo("#${id}", { opacity: 0 }, { opacity: 1, duration: ${num(plan.fade)}, ease: "none" }, ${num(s.at)});`);
    const shift = { in: ['scale: 1', 'scale: 1.08'], out: ['scale: 1.08', 'scale: 1'],
      left: ['scale: 1.1, xPercent: 3', 'scale: 1.1, xPercent: -3'], right: ['scale: 1.1, xPercent: -3', 'scale: 1.1, xPercent: 3'] }[s.motion];
    if (shift) moves.push(`tl.fromTo("#${id}-move", { ${shift[0]} }, { ${shift[1]}, duration: ${num(s.long)}, ease: "sine.inOut" }, ${num(s.at)});`);
    if (s.caption) {
      const lead = i > 0 ? plan.fade : 0;
      const tail = i < plan.scenes.length - 1 ? plan.fade : 0;
      const from = s.at + lead;
      const long = s.long - lead - tail;
      const ease = Math.min(0.4, long / 4);
      body.push(`      <div id="${id}-text" class="clip caption" style="z-index: ${plan.scenes.length + 1}" data-start="${num(from)}" data-duration="${num(long)}">${escapeHtml(s.caption)}</div>`);
      moves.push(`tl.fromTo("#${id}-text", { opacity: 0, y: 24 }, { opacity: 1, y: 0, duration: ${num(ease)}, ease: "power2.out" }, ${num(from)});`);
    }
  });
  if (plan.music) body.push(`      <audio id="music" src="assets/${plan.musicAsset}" data-start="0" data-duration="${num(plan.musicLong)}" data-volume="${num(plan.volume)}" data-fade-in="0.5" data-fade-out="${num(Math.min(1.5, plan.musicLong / 3))}"></audio>`);
  const text = Math.round(Math.min(w, h) * 0.05);
  return `<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=${w}, height=${h}" />
    <script src="assets/gsap.min.js"></script>
    <style>
      @font-face { font-family: "Inter"; font-weight: 600; src: url("assets/inter-600.woff2") format("woff2"); }
      * { margin: 0; padding: 0; box-sizing: border-box; }
      html, body { width: ${w}px; height: ${h}px; overflow: hidden; background: #000; }
      #root { position: relative; width: ${w}px; height: ${h}px; overflow: hidden; background: #000; }
      .scene, .move, .media { position: absolute; inset: 0; width: 100%; height: 100%; }
      .scene { background: #000; }
      .cover { object-fit: cover; }
      .contain { object-fit: contain; }
      .pixel { inset: auto; image-rendering: pixelated; }
      .caption { position: absolute; left: 0; right: 0; bottom: 8%; width: fit-content; max-width: 88%; margin: 0 auto;
        padding: 0.4em 0.8em; border-radius: 0.35em; background: rgba(0, 0, 0, 0.72); color: #fff;
        font: 600 ${text}px/1.3 "Inter"; text-align: center; text-wrap: balance; white-space: pre-line; }
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-start="0" data-duration="${num(total)}" data-fps="${num(plan.fps)}" data-width="${w}" data-height="${h}">
${body.join('\n')}
    </div>
    <script>
      const tl = gsap.timeline({ paused: true });
      ${moves.join('\n      ')}
      window.__timelines = window.__timelines || {};
      window.__timelines["main"] = tl;
    </script>
  </body>
</html>
`;
}

function create(args) {
  const o = parseNew(args);
  const dir = path.resolve(o.dir);
  if (fs.existsSync(dir) && (!fs.statSync(dir).isDirectory() || fs.readdirSync(dir).length)) throw new Stop(`${dir} already exists and is not an empty folder`);
  requireSetup();
  const plan = loadPlan(o);
  licenceGate([...new Set([...plan.scenes.map((s) => s.media), ...(plan.music ? [plan.music] : [])])], plan.commercial);
  if (plan.music) {
    const long = seconds(plan.music);
    plan.musicLong = Math.min(long, plan.total);
    if (long < plan.total - 0.05) console.log(`note: the music is ${num(long)} s and the video ${num(plan.total)} s, so the end is silent`);
  }
  const assets = path.join(dir, 'assets');
  fs.mkdirSync(assets, { recursive: true });
  const copied = new Map(); // one copy per source file, under a name safe in a URL
  const copy = (file) => {
    if (!copied.has(file)) {
      const ext = path.extname(file).toLowerCase();
      const stem = path.basename(file, path.extname(file)).replace(/[^A-Za-z0-9_-]+/g, '-').slice(0, 60);
      const name = `${String(copied.size + 1).padStart(2, '0')}-${stem}${ext}`;
      fs.copyFileSync(file, path.join(assets, name));
      copied.set(file, name);
    }
    return copied.get(file);
  };
  for (const s of plan.scenes) s.asset = copy(s.media);
  if (plan.music) plan.musicAsset = copy(plan.music);
  const mods = path.join(TOOLS, 'node_modules');
  fs.copyFileSync(path.join(mods, 'gsap', 'dist', 'gsap.min.js'), path.join(assets, 'gsap.min.js'));
  fs.copyFileSync(path.join(mods, '@fontsource', 'inter', 'files', 'inter-latin-600-normal.woff2'), path.join(assets, 'inter-600.woff2'));
  const write = (name, data) => fs.writeFileSync(path.join(dir, name), typeof data === 'string' ? data : `${JSON.stringify(data, null, 2)}\n`);
  write('index.html', page(plan));
  write('meta.json', { id: 'main', name: path.basename(dir) });
  write('hyperframes.json', { paths: { blocks: 'compositions', components: 'compositions/components', assets: 'assets' }, media: { autoProxy: true } });
  write(PROJECT_FILE, { commercial: plan.commercial, hyperframes: PINS.hyperframes });
  console.log(`output ${path.join(dir, 'index.html')}`);
  console.log(`${plan.scenes.length} scene(s), ${num(plan.total)} s, ${plan.width}x${plan.height} at ${num(plan.fps)} fps${plan.commercial ? ', commercial' : ''}. Next: check, snapshot, then render.`);
  return 0;
}

// ---------------------------------------------------------------- HyperFrames' own local commands
function pass(cmd, args) {
  const [first, ...rest] = args;
  if (args.includes('-h') || args.includes('--help')) { requireSetup(); return hyperframes([cmd, '--help']).status ?? 1; }
  if (!first || first.startsWith('-')) throw new Stop(`${cmd} needs the project folder first: ${cmd} DIR [options]`);
  const dir = path.resolve(first);
  if (!fs.existsSync(path.join(dir, 'index.html'))) throw new Stop(`${dir} has no index.html, so it is not a video project`);
  if (rest.some((a) => /^--describe(=|$)/.test(a))) throw new Stop('--describe sends the frames to Google; look at the PNGs with the Read tool instead');
  requireSetup();
  // its search for faces under text downloads a vision library and a model; ask for it with --faces
  if (cmd === 'check' && !rest.includes('--faces') && !rest.includes('--no-faces')) rest.push('--no-faces');
  if (cmd !== 'render') return hyperframes([cmd, dir, ...rest]).status ?? 1;

  if (!ffTool('ffmpeg')) throw new Stop(`FFmpeg is needed to render. Install it: ${GET_FFMPEG}`, 2);
  const commercial = rest.includes('--commercial') || (readJson(path.join(dir, PROJECT_FILE)) || {}).commercial === true;
  const options = rest.filter((a) => a !== '--commercial');
  licenceGate(projectMedia(dir), commercial);
  if (commercial) options.push('--refuse-outside-files'); // the gate only read this folder
  const value = (long, short) => {
    const i = options.findIndex((a) => a === long || a === short || a.startsWith(`${long}=`));
    return i < 0 ? null : options[i].startsWith(`${long}=`) ? options[i].slice(long.length + 1) : options[i + 1];
  };
  let out = value('--output', '-o');
  if (!out) {
    const format = value('--format') || 'mp4';
    const stamp = new Date().toISOString().replace(/[-:]/g, '').slice(0, 15);
    out = path.join(dir, 'renders', `${path.basename(dir)}-${stamp}${['png-sequence', 'hls'].includes(format) ? '' : `.${format}`}`);
    options.push('--output', out);
  }
  const status = hyperframes(['render', dir, ...options]).status ?? 1;
  if (status === 0 && !options.includes('--background')) console.log(`output ${path.resolve(out)}`);
  return status;
}

function main([cmd, ...args]) {
  if (!cmd || cmd === '-h' || cmd === '--help' || cmd === 'help') {
    const text = fs.readFileSync(fileURLToPath(import.meta.url), 'utf8').split('\nimport ')[0];
    console.log(text.replace(/^\/\/ ?/gm, ''));
    return 0;
  }
  if (cmd === 'setup') return setup(args);
  if (cmd === 'status') return report(facts()) ? 0 : 2;
  if (cmd === 'new') return create(args);
  if (cmd === 'docs') { requireSetup(); return hyperframes(['docs', ...args]).status ?? 1; }
  if (PASS.includes(cmd)) return pass(cmd, args);
  throw new Stop(`${cmd} is not available here. This skill runs only HyperFrames' free, local commands: setup, status, new, docs, ${PASS.join(', ')}`);
}

try {
  process.exitCode = main(process.argv.slice(2));
} catch (e) {
  if (!(e instanceof Stop)) throw e;
  console.error(e.message);
  process.exitCode = e.code;
}
