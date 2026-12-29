// Writes the wallpaper to dist/: index.html, wallpaper.js, project.json, and art/preview.jpg if there is one.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const SCRIPTS = ['settings.js', 'core.js', 'scene.js', 'main.js'];
const PLATES = { 'plate.png': 'image/png', 'plate.jpg': 'image/jpeg', 'plate.webp': 'image/webp' };

// serve.mjs passes extra scripts that stand in for Wallpaper Engine; a real build has none.
export function build(out = path.join(ROOT, 'dist'), extra = []) {
  const src = (f) => fs.readFileSync(path.join(ROOT, 'src', f), 'utf8');
  fs.rmSync(out, { recursive: true, force: true });
  fs.mkdirSync(out, { recursive: true });
  const art = (f) => path.join(ROOT, 'art', f);
  const hasPreview = fs.existsSync(art('preview.jpg'));
  if (hasPreview) fs.copyFileSync(art('preview.jpg'), path.join(out, 'preview.jpg'));
  // The painting goes inside the script: a page on file:// may not hand an image file to WebGL.
  const plate = Object.keys(PLATES).find((f) => fs.existsSync(art(f)));
  const url = plate ? `data:${PLATES[plate]};base64,${fs.readFileSync(art(plate), 'base64')}` : '';
  // One plain script: the page runs from file://, where browsers refuse to load ES modules.
  fs.writeFileSync(path.join(out, 'wallpaper.js'),
    [`globalThis.PLATE = ${JSON.stringify(url)};`, ...extra, ...SCRIPTS.map(src)].join('\n'));
  fs.writeFileSync(path.join(out, 'index.html'),
    src('index.html').replace('<!--scripts-->', '<script src="wallpaper.js"></script>'));
  (0, eval)(src('settings.js')); // our own file, read above
  const project = globalThis.Settings.projectJson();
  if (hasPreview) project.preview = 'preview.jpg';
  fs.writeFileSync(path.join(out, 'project.json'), `${JSON.stringify(project, null, 2)}\n`);
  return out;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) console.log(`built ${build()}`);
