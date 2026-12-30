// Everything that must pass before an install: the tests, then a fresh build of the right shape.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { ROOT, build } from './build.mjs';

const tests = fs.readdirSync(path.join(ROOT, 'test')).filter((f) => f.endsWith('.test.mjs')).map((f) => path.join('test', f));
if (spawnSync(process.execPath, ['--test', ...tests], { cwd: ROOT, stdio: 'inherit' }).status !== 0) process.exit(1);

const out = build(path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'wallpaper-')), 'dist'));
const problems = [];
for (const f of ['index.html', 'wallpaper.js', 'project.json']) {
  if (!fs.existsSync(path.join(out, f))) problems.push(`${f} is missing from the build`);
}
const page = fs.readFileSync(path.join(out, 'index.html'), 'utf8') + fs.readFileSync(path.join(out, 'wallpaper.js'), 'utf8');
if (/https?:\/\//.test(page)) problems.push('the build names a web address: a wallpaper should work offline');
const mb = fs.readdirSync(out).reduce((n, f) => n + fs.statSync(path.join(out, f)).size, 0) / 2 ** 20;
if (mb > 50) problems.push(`the build is ${mb.toFixed(0)} MB (limit 50)`);
fs.rmSync(path.dirname(out), { recursive: true, force: true });
if (problems.length) { console.error(problems.join('\n')); process.exit(1); }
console.log(`guard passed (${mb.toFixed(2)} MB)`);
