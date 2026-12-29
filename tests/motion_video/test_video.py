"""motion-video's script, run with Node against a stand-in HyperFrames: nothing is installed, downloaded or rendered."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "motion-video"
SCRIPT = SKILL / "scripts" / "video.mjs"
LOCK = SKILL / "assets" / "hyperframes"
PINS = json.loads((LOCK / "package.json").read_text(encoding="utf-8"))["dependencies"]
NODE = shutil.which("node")


def _node_ok():
    if not NODE:
        return False
    v = subprocess.run([NODE, "--version"], capture_output=True, text=True).stdout.strip().lstrip("v").split(".")
    return tuple(map(int, v[:2])) >= (22, 19)


needs_node = pytest.mark.skipif(not _node_ok(), reason="needs Node.js 22.19 or newer")

# Replaces ffmpeg and ffprobe: a file named x-3s.mp4 is 3 s long, x-16x24.png is 16x24 pixels.
SHIM = r"""
const cp = require('node:child_process');
const real = cp.spawnSync;
cp.spawnSync = (cmd, args, opts) => {
  if (!/^ff(mpeg|probe)$/.test(cmd)) return real(cmd, args, opts);
  if (process.env.TEST_NO_FFMPEG) return { status: null, error: new Error('ENOENT') };
  if (args[0] === '-version') return { status: 0, stdout: `${cmd} version 8.1 Copyright` };
  const file = args.at(-1);
  if (args.join(' ').includes('stream=width')) return { status: 0, stdout: /-(\d+x\d+)\./.exec(file)[1].replace('x', ',') };
  return { status: 0, stdout: /-([\d.]+)s\./.exec(file)[1] };
};
require('node:module').syncBuiltinESMExports();
"""
CLI = """
import fs from 'node:fs';
const args = process.argv.slice(2);
if (args[0] === 'browser') console.log(process.execPath);
else fs.writeFileSync(process.env.TEST_CALL, JSON.stringify({ args, env: process.env }));
process.exitCode = Number(process.env.TEST_EXIT || 0);
"""


class Kit:
    def __init__(self, tmp):
        self.tmp, self.home, self.call = tmp, tmp / "las home", tmp / "call.json"
        self.shim = tmp / "shim.cjs"
        self.shim.write_text(SHIM, encoding="utf-8")
        self.home.mkdir()

    def install(self):
        mods = self.home / "motion-video" / f"hyperframes-{PINS['hyperframes']}" / "node_modules"
        for rel, text in {"hyperframes/bin/hyperframes.mjs": CLI, "gsap/dist/gsap.min.js": "// gsap",
                          "@fontsource/inter/files/inter-latin-600-normal.woff2": "font"}.items():
            (mods / rel).parent.mkdir(parents=True)
            (mods / rel).write_text(text, encoding="utf-8")
        return self

    def run(self, *args, **env):
        self.call.unlink(missing_ok=True)
        full = {**os.environ, "LOCAL_ART_STUDIO_HOME": str(self.home), "TEST_CALL": str(self.call),
                "NODE_OPTIONS": f'--require "{self.shim.as_posix()}"', **env}
        for name in ("HYPERFRAMES_FFMPEG_PATH", "HYPERFRAMES_FFPROBE_PATH"):
            full.pop(name, None)
        return subprocess.run([NODE, str(SCRIPT), *map(str, args)], cwd=self.tmp, env=full, capture_output=True,
                              text=True, encoding="utf-8", timeout=60)

    def called(self):
        return json.loads(self.call.read_text(encoding="utf-8")) if self.call.exists() else None

    def art(self, name, *models):
        """A stand-in for a file ComfyUI saved: its graph, with the model names, is readable in the bytes."""
        graph = json.dumps({str(i): {"inputs": {"name": m}} for i, m in enumerate(models)})
        (self.tmp / name).write_bytes(b"\x89PNG\x00\xff" + (graph.encode() if models else b"") + b"\x00")
        return name

    def scenes(self, *scenes, **top):
        path = self.tmp / "scenes.json"
        path.write_text(json.dumps({"scenes": list(scenes), **top}), encoding="utf-8")
        return path

    def page(self, name="film"):
        return (self.tmp / name / "index.html").read_text(encoding="utf-8")


@pytest.fixture
def kit(tmp_path):
    return Kit(tmp_path)


SAFE = "sd_xl_base_1.0.safetensors"
RESTRICTED = "NoobAI-XL-v1.1.safetensors"


# ------------------------------------------------------------ the pinned packages
def test_the_lock_file_matches_the_pins_and_hashes_every_package():
    lock = json.loads((LOCK / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    assert lock[""]["dependencies"] == PINS
    for name, version in PINS.items():
        assert re.fullmatch(r"\d+\.\d+\.\d+", version), f"{name} is not pinned to one version"
        assert lock[f"node_modules/{name}"]["version"] == version
    for name, entry in lock.items():
        if name:
            assert entry["resolved"].startswith("https://registry.npmjs.org/") and entry["integrity"], name


def test_the_notices_name_the_pinned_versions():
    text = (ROOT / "THIRD-PARTY.md").read_text(encoding="utf-8")
    assert f"HyperFrames {PINS['hyperframes']}" in text and f"GSAP {PINS['gsap']}" in text
    assert f"@fontsource/inter {PINS['@fontsource/inter']}" in text


# ------------------------------------------------------------ setup
@needs_node
def test_nothing_runs_before_setup_and_the_plan_writes_nothing(kit):
    kit.art("a.png", SAFE)
    assert kit.run("status").returncode == 2
    r = kit.run("new", "film", "a.png")
    assert r.returncode == 2 and "setup --plan" in r.stderr and not (kit.tmp / "film").exists()
    plan = kit.run("setup", "--plan")
    assert plan.returncode == 0 and PINS["hyperframes"] in plan.stdout and "Apache-2.0" in plan.stdout
    assert list(kit.home.iterdir()) == []
    assert kit.run("setup").stdout == plan.stdout  # without --install it only plans
    assert kit.run("setup", "--instal").returncode == 1


@needs_node
def test_status_after_setup_and_without_ffmpeg(kit):
    kit.install()
    assert kit.run("status").returncode == 0
    r = kit.run("status", TEST_NO_FFMPEG="1")
    assert r.returncode == 2 and "winget install Gyan.FFmpeg" in r.stdout


# ------------------------------------------------------------ what may run
@needs_node
@pytest.mark.parametrize("cmd", ["share", "publish", "cloud", "auth", "billing", "media-use", "feedback", "telemetry", "init", "update"])
def test_online_and_paid_commands_are_refused(kit, cmd):
    r = kit.install().run(cmd, "x")
    assert r.returncode == 1 and "not available" in r.stderr and kit.called() is None


@needs_node
def test_a_command_gets_the_folder_its_options_and_no_telemetry(kit):
    kit.install().art("a.png", SAFE)
    kit.run("new", "film", "a.png")
    assert kit.run("snapshot", "film", "--at", "1,2", TEST_EXIT="3").returncode == 3  # its exit code is kept
    call = kit.called()
    assert call["args"] == ["snapshot", str(kit.tmp / "film"), "--at", "1,2"]
    for key in ("HYPERFRAMES_NO_TELEMETRY", "DO_NOT_TRACK", "HYPERFRAMES_NO_UPDATE_CHECK", "HYPERFRAMES_NO_AUTO_INSTALL",
                "HYPERFRAMES_NO_OPTIONAL_INSTALL", "HYPERFRAMES_SKIP_SKILLS"):
        assert call["env"][key] == "1"
    for key in ("HYPERFRAMES_CONFIG_DIR", "HYPERFRAMES_CACHE_DIR"):
        assert Path(call["env"][key]).is_relative_to(kit.home)
    kit.run("check", "film")
    assert "--no-faces" in kit.called()["args"]  # the face search downloads a library
    kit.run("check", "film", "--faces")
    assert "--no-faces" not in kit.called()["args"]
    for bad in (["snapshot", "film", "--describe"], ["snapshot", "film", "--describe=x"], ["check", "--strict", "film"], ["check", "."]):
        assert kit.run(*bad).returncode == 1 and kit.called() is None, bad


# ------------------------------------------------------------ new
@needs_node
def test_scenes_overlap_by_the_fade_and_a_loop_fills_its_scene(kit):
    kit.install()
    kit.art("a b.png", SAFE), kit.art("loop-2s.mp4"), kit.art("song-60s.mp3")
    spec = kit.scenes({"media": "a b.png", "seconds": 4, "caption": '<b>&"x"\nend'},
                      {"media": "loop-2s.mp4", "seconds": 5, "loop": True}, fade=0.5, music="song-60s.mp3", size="1280x720", fps=24)
    r = kit.run("new", "film", "--scenes", spec)
    assert r.returncode == 0, r.stderr
    page = kit.page()
    assert 'data-duration="8.5" data-fps="24" data-width="1280" data-height="720"' in page  # 4 + 5 - 0.5
    clips = re.findall(r'<video [^>]*src="([^"]+)"[^>]*data-start="([\d.]+)" data-duration="([\d.]+)"', page)
    assert [c[1:] for c in clips] == [("3.5", "2"), ("5.5", "2"), ("7.5", "1")]
    assert '&lt;b&gt;&amp;&quot;x&quot;\nend</div>' in page and "<b>" not in page
    assert re.search(r'<audio [^>]*data-duration="8.5"', page)
    for src in re.findall(r'(?:src="|url\(")(assets/[^"]+)', page):
        assert (kit.tmp / "film" / src).is_file() and " " not in src
    assert "http" not in page  # a render needs no network


@needs_node
def test_pixel_art_grows_by_whole_numbers(kit):
    kit.install().art("sprite-48x50.png", SAFE)
    assert kit.run("new", "film", "--scenes", kit.scenes({"media": "sprite-48x50.png", "fit": "pixel"}, size="640x360")).returncode == 0
    assert "width: 336px; height: 350px; left: 152px; top: 5px" in kit.page()
    kit.art("big-900x50.png", SAFE)
    r = kit.run("new", "big", "--scenes", kit.scenes({"media": "big-900x50.png", "fit": "pixel"}, size="640x360"))
    assert r.returncode == 1 and "larger than" in r.stderr


@needs_node
@pytest.mark.parametrize("scene, top, message", [
    ({"media": "gone.png"}, {}, "no such file"),
    ({"media": "clip-2s.mp4", "seconds": 5}, {}, '"loop": true'),
    ({"media": "a.png", "sceonds": 5}, {}, "unknown key sceonds"),
    ({"media": "a.png", "motion": "spin"}, {}, "motion must be"),
    ({"media": "a.png", "seconds": "x"}, {}, "seconds must be a number"),
    ({"media": "a.png"}, {"size": "1281x720"}, "even pixels"),
    ({"media": "a.png"}, {"commercial": "no"}, "commercial must be"),
    ({"media": "a.png", "seconds": 0.5}, {}, "too short"),
])
def test_a_bad_scenes_file_is_named_and_nothing_is_written(kit, scene, top, message):
    kit.install()
    kit.art("a.png", SAFE), kit.art("clip-2s.mp4")
    r = kit.run("new", "film", "--scenes", kit.scenes(scene, {"media": "a.png"}, **top))
    assert r.returncode == 1 and message in r.stderr and not (kit.tmp / "film").exists()


@needs_node
def test_new_never_writes_into_a_folder_with_files(kit):
    kit.install().art("a.png", SAFE)
    (kit.tmp / "film").mkdir()
    (kit.tmp / "film" / "mine.txt").write_text("x")
    assert kit.run("new", "film", "a.png").returncode == 1
    assert [p.name for p in (kit.tmp / "film").iterdir()] == ["mine.txt"]


# ------------------------------------------------------------ licences
@needs_node
def test_a_commercial_video_refuses_restricted_art(kit):
    kit.install()
    kit.art("ok.png", SAFE), kit.art("no.png", RESTRICTED), kit.art("resaved.png"), kit.art("other.png", "someones.ckpt")
    r = kit.run("new", "film", "ok.png", "no.png", "--commercial")
    assert r.returncode == 5 and "no.png" in r.stderr and "ok.png" not in r.stderr and not (kit.tmp / "film").exists()
    personal = kit.run("new", "mine", "no.png")
    assert personal.returncode == 0 and "personal use only" in personal.stdout
    unsure = kit.run("new", "film", "ok.png", "resaved.png", "other.png", "--commercial")
    assert unsure.returncode == 0
    assert "resaved.png: no record" in unsure.stdout and "someones.ckpt is not in the model list" in unsure.stdout
    assert "ok.png" not in unsure.stdout


@needs_node
def test_a_lora_is_judged_by_its_registration(kit):
    kit.install()
    for name, base, out in (("mine", "sdxl_base", "yes"), ("anime", "noobai", "yes"), ("bought", "sdxl_base", "restricted")):
        d = kit.tmp / "stack" / "models" / "loras" / name
        d.mkdir(parents=True)
        (d / "lora.json").write_text(json.dumps({"name": name, "base": base, "commercial_output": out}))
        kit.art(f"{name}.png", SAFE, f"{name}\\{name}.safetensors")
    (kit.home / "local-ai-art.json").write_text(json.dumps({"stack_dir": str(kit.tmp / "stack")}), encoding="utf-8-sig")
    assert [kit.run("new", f"f-{n}", f"{n}.png", "--commercial").returncode for n in ("mine", "anime", "bought")] == [0, 5, 5]


@needs_node
def test_render_checks_the_project_again(kit):
    kit.install().art("ok.png", SAFE)
    kit.run("new", "film", "ok.png", "--commercial")
    r = kit.run("render", "film", "--format=webm")
    args = kit.called()["args"]
    assert r.returncode == 0 and "--refuse-outside-files" in args
    out = args[args.index("--output") + 1]
    assert out.endswith(".webm") and f"output {out}" in r.stdout
    kit.art("film/assets/later.png", RESTRICTED)  # added by hand after `new`
    assert kit.run("render", "film").returncode == 5 and kit.called() is None
    kit.run("new", "mine", "ok.png")
    assert kit.run("render", "mine", "-o", "x.mp4").returncode == 0
    assert kit.called()["args"] == ["render", str(kit.tmp / "mine"), "-o", "x.mp4"]
    kit.art("mine/assets/later.png", RESTRICTED)
    r = kit.run("render", "mine", "--commercial")
    assert r.returncode == 5 and kit.called() is None
    assert kit.run("render", "film", TEST_NO_FFMPEG="1").returncode == 2
