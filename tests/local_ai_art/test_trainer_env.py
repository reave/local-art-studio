"""The LoRA trainer environment (the `training` group): where it lives and the checks that it works.
No GPU, no torch: the two subprocess probes (sdxl_train_network.py --help, torch's CUDA/bf16 flags) are faked."""
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

from lart_art.lora import trainer

VOCAB = trainer.VOCAB_SIZE


def write_vocab(folder, n, fmt="tokenizer.json"):
    folder.mkdir(parents=True, exist_ok=True)
    vocab = {f"t{i}": i for i in range(n)}
    if fmt == "tokenizer.json":
        (folder / "tokenizer.json").write_text(json.dumps({"model": {"type": "BPE", "vocab": vocab}}), encoding="utf-8")
    else:
        (folder / "vocab.json").write_text(json.dumps(vocab), encoding="utf-8")


def make_stack(tmp_path, vocab=VOCAB, env=True, script=True):
    """A stack folder shaped like the installer's result: <stack>/training/sd-scripts/{env,...}, tokenizer_cache."""
    cfg = {"stack_dir": str(tmp_path / "stack")}
    p = trainer.paths(cfg)
    if env:
        p.env_python.parent.mkdir(parents=True)
        p.env_python.write_bytes(b"")
    if script:
        p.sd_scripts.mkdir(parents=True, exist_ok=True)
        (p.sd_scripts / "sdxl_train_network.py").write_text("# stub", encoding="utf-8")
    if vocab is not None:
        for name in trainer.CACHE_NAMES:
            write_vocab(p.tokenizer_cache / name, vocab)
    return cfg, p


def fake_run(help_code=0, cuda=True, bf16=True, probe_code=0):
    calls = []

    def run(cmd, **kw):
        calls.append((list(cmd), kw))
        if "--help" in cmd:
            return types.SimpleNamespace(returncode=help_code, stdout="usage", stderr="")
        return types.SimpleNamespace(returncode=probe_code, stdout=json.dumps({"cuda": cuda, "bf16": bf16}) + "\n", stderr="")
    run.calls = calls
    return run


# ---------------------------------------------------------------- paths
def test_paths_follow_the_documented_layout(tmp_path):
    p = trainer.paths({"stack_dir": str(tmp_path / "stack")})
    root = tmp_path / "stack" / "training"
    assert p.root == root
    assert p.sd_scripts == root / "sd-scripts"
    assert p.env_python == root / "sd-scripts" / "env" / "python.exe"
    assert p.tokenizer_cache == root / "tokenizer_cache"


def test_paths_never_point_into_comfyuis_python(tmp_path):
    p = trainer.paths({"stack_dir": str(tmp_path / "stack")})
    assert "python_embeded" not in str(p.env_python)


def test_paths_need_a_stack_dir():
    with pytest.raises(KeyError):
        trainer.paths({})


# ---------------------------------------------------------------- vocabulary
@pytest.mark.parametrize("fmt", ["tokenizer.json", "vocab.json"])
def test_vocab_size_reads_both_cache_formats(tmp_path, fmt):
    write_vocab(tmp_path / "t", 7, fmt)
    assert trainer.vocab_size(tmp_path / "t") == 7


def test_vocab_size_none_when_nothing_to_read(tmp_path):
    (tmp_path / "t").mkdir()
    assert trainer.vocab_size(tmp_path / "t") is None
    assert trainer.vocab_size(tmp_path / "missing") is None


def test_vocab_size_none_for_unreadable_json(tmp_path):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "tokenizer.json").write_text("{not json", encoding="utf-8")
    assert trainer.vocab_size(tmp_path / "t") is None


def test_cache_ok_needs_both_tokenizers_at_full_size(tmp_path):
    cfg, p = make_stack(tmp_path)
    assert trainer.cache_ok(cfg)
    write_vocab(p.tokenizer_cache / trainer.CACHE_NAMES[0], 2)
    assert not trainer.cache_ok(cfg)
    assert not trainer.cache_ok({"stack_dir": str(tmp_path / "elsewhere")})


# ---------------------------------------------------------------- check
def test_check_clean_when_everything_works(tmp_path):
    cfg, _ = make_stack(tmp_path)
    assert trainer.check(cfg, run=fake_run()) == []


def test_check_runs_help_from_the_sd_scripts_folder_without_isolated_mode(tmp_path):
    cfg, p = make_stack(tmp_path)
    run = fake_run()
    trainer.check(cfg, run=run)
    cmd, kw = next(c for c in run.calls if "--help" in c[0])
    assert cmd[0] == str(p.env_python)
    assert "sdxl_train_network.py" in cmd
    assert "-I" not in cmd  # -I would drop the script folder from sys.path and `library` would not import
    assert Path(kw["cwd"]) == p.sd_scripts


def test_two_token_vocabulary_is_broken(tmp_path):
    """An earlier use's incident: a 2-token cache made every caption identical, so no text was learned."""
    cfg, _ = make_stack(tmp_path, vocab=2)
    problems = trainer.check(cfg, run=fake_run())
    assert any("vocabulary" in x and "2" in x and "49408" in x for x in problems)


def test_vocab_must_be_exactly_49408(tmp_path):
    cfg, _ = make_stack(tmp_path, vocab=VOCAB + 1)
    assert any("vocabulary" in x for x in trainer.check(cfg, run=fake_run()))


def test_both_tokenizers_are_checked(tmp_path):
    cfg, p = make_stack(tmp_path)
    write_vocab(p.tokenizer_cache / trainer.CACHE_NAMES[1], 2)
    problems = [x for x in trainer.check(cfg, run=fake_run()) if "vocabulary" in x]
    assert len(problems) == 1 and trainer.CACHE_NAMES[1] in problems[0]


def test_missing_tokenizer_cache_is_reported(tmp_path):
    cfg, _ = make_stack(tmp_path, vocab=None)
    assert any("tokenizer cache" in x for x in trainer.check(cfg, run=fake_run()))


def test_missing_env_python_reported_and_nothing_launched(tmp_path):
    cfg, _ = make_stack(tmp_path, env=False)
    run = fake_run()
    problems = trainer.check(cfg, run=run)
    assert any("environment" in x.lower() and "python" in x.lower() for x in problems)
    assert run.calls == []


def test_missing_training_script_reported(tmp_path):
    cfg, _ = make_stack(tmp_path, script=False)
    assert any("sdxl_train_network.py" in x for x in trainer.check(cfg, run=fake_run()))


def test_help_failure_reported(tmp_path):
    cfg, _ = make_stack(tmp_path)
    assert any("--help" in x for x in trainer.check(cfg, run=fake_run(help_code=1)))


def test_no_cuda_reported(tmp_path):
    cfg, _ = make_stack(tmp_path)
    assert any("CUDA" in x for x in trainer.check(cfg, run=fake_run(cuda=False, bf16=False)))


def test_no_bf16_reported(tmp_path):
    cfg, _ = make_stack(tmp_path)
    problems = trainer.check(cfg, run=fake_run(bf16=False))
    assert any("bf16" in x for x in problems) and not any("CUDA" in x for x in problems)


def test_probe_that_cannot_run_is_reported(tmp_path):
    cfg, _ = make_stack(tmp_path)
    assert any("torch" in x for x in trainer.check(cfg, run=fake_run(probe_code=1)))


# sd-scripts' real --help text mixes English and Japanese. On a Windows pipe a child Python writes cp1252 unless told
# otherwise (UnicodeEncodeError, exit 1), and a parent decoding with text=True reads the UTF-8 bytes as cp1252
# (UnicodeDecodeError in subprocess's reader thread). "の" is E3 81 AE in UTF-8, and 0x81 is undefined in cp1252.
JAPANESE_HELP = 'import sys\nprint("usage: sdxl_train_network.py / \\u5b66\\u7fd2\\u306e\\u958b\\u59cb")\nsys.exit(0)\n'


@pytest.mark.parametrize("inherited", [None, "utf-8"])
def test_check_reads_a_japanese_help_text_through_a_real_pipe(tmp_path, monkeypatch, inherited):
    """A real child Python prints Japanese to stdout, run through trainer.check: no problem, no thread traceback."""
    import threading
    cfg, p = make_stack(tmp_path)
    (p.sd_scripts / trainer.TRAIN_SCRIPT).write_text(JAPANESE_HELP, encoding="utf-8")
    real = p._replace(env_python=Path(sys.executable))
    monkeypatch.setattr(trainer, "paths", lambda c: real)
    for k in ("PYTHONIOENCODING", "PYTHONUTF8", "PYTHONDONTWRITEBYTECODE"):
        monkeypatch.delenv(k, raising=False)
    if inherited:
        monkeypatch.setenv("PYTHONIOENCODING", inherited)
    thread_errors = []
    monkeypatch.setattr(threading, "excepthook", lambda a: thread_errors.append(a.exc_value))
    seen = {}
    probe = fake_run()

    def run(cmd, **kw):
        if "--help" in cmd:  # the real subprocess, as check() calls it
            r = subprocess.run(cmd, **kw)
            seen["out"] = r.stdout
            return r
        return probe(cmd, **kw)
    assert trainer.check(cfg, run=run) == []
    assert thread_errors == []
    assert "学習" in (seen["out"] or "")


def test_check_passes_a_utf8_environment_and_decoding_to_both_probes(tmp_path):
    cfg, p = make_stack(tmp_path)
    run = fake_run()
    trainer.check(cfg, run=run)
    assert len(run.calls) == 2
    for cmd, kw in run.calls:
        assert cmd[1] == "-B"  # no __pycache__ in the shared sd-scripts checkout
        assert kw["env"]["PYTHONIOENCODING"] == "utf-8" and kw["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
        assert kw["encoding"] == "utf-8" and kw["errors"] == "replace" and "text" not in kw


def test_timeout_is_a_problem_not_a_crash(tmp_path):
    cfg, _ = make_stack(tmp_path)

    def run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)
    assert any("timed out" in x for x in trainer.check(cfg, run=run))


# ---------------------------------------------------------------- status line (cheap: no subprocess)
@pytest.fixture
def no_subprocess(monkeypatch):
    """Any attempt to launch a process fails the test: `status` must not create a CUDA context."""
    def boom(*a, **k):
        raise AssertionError("status launched a subprocess")
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)


def test_status_not_installed_when_nothing_is_there(tmp_path, no_subprocess):
    assert trainer.status_line({"stack_dir": str(tmp_path / "stack")}) == "training: not installed"


def test_status_not_installed_without_a_profile_stack(no_subprocess):
    assert trainer.status_line({}) == "training: not installed"


def test_status_ready_launches_nothing(tmp_path, no_subprocess):
    cfg, _ = make_stack(tmp_path)
    assert trainer.status_line(cfg) == "training: ready"


def test_status_broken_names_the_first_problem(tmp_path, no_subprocess):
    cfg, _ = make_stack(tmp_path, vocab=2)
    line = trainer.status_line(cfg)
    assert line.startswith("training: broken: ")
    assert "vocabulary" in line


def test_status_half_installed_is_broken_not_missing(tmp_path, no_subprocess):
    cfg, _ = make_stack(tmp_path, env=False)
    assert trainer.status_line(cfg).startswith("training: broken: ")


def test_quick_check_matches_full_check_on_files_and_vocab(tmp_path):
    cfg, _ = make_stack(tmp_path, vocab=2)
    quick = trainer.quick_check(cfg)
    full = trainer.check(cfg, run=fake_run())
    assert quick == full


def test_quick_check_reads_the_git_commit_from_the_head_file(tmp_path, no_subprocess):
    cfg, p = make_stack(tmp_path)
    (p.sd_scripts / ".git").mkdir()
    (p.sd_scripts / ".git" / "HEAD").write_text("0" * 40 + chr(10), encoding="utf-8")
    problems = trainer.quick_check(cfg)
    assert any("commit" in x and "0" * 40 in x for x in problems)
    pinned = trainer.pinned_commit()
    assert pinned and len(pinned) == 40
    (p.sd_scripts / ".git" / "HEAD").write_text(pinned + chr(10), encoding="utf-8")
    assert trainer.quick_check(cfg) == []


def test_quick_check_ignores_a_branch_head(tmp_path, no_subprocess):
    cfg, p = make_stack(tmp_path)
    (p.sd_scripts / ".git").mkdir()
    (p.sd_scripts / ".git" / "HEAD").write_text("ref: refs/heads/main" + chr(10), encoding="utf-8")
    assert trainer.quick_check(cfg) == []


def test_comfy_status_launches_no_trainer_subprocess(tmp_path, monkeypatch, capsys, no_subprocess):
    import comfy
    cfg, _ = make_stack(tmp_path)
    monkeypatch.setattr(comfy, "CONFIG", cfg)
    monkeypatch.setattr(comfy, "STACK", cfg["stack_dir"])
    monkeypatch.setattr(comfy, "MODELS", str(tmp_path / "models"))
    monkeypatch.setattr(comfy, "is_up", lambda: False)
    monkeypatch.setattr(comfy, "gpu_apps", lambda: [])
    monkeypatch.setattr(comfy, "catalogue_status", lambda m, d: [])
    monkeypatch.setattr(comfy, "load_manifest", lambda: {"models": []})
    comfy.cmd_status(None)
    assert "training: ready" in capsys.readouterr().out


# ---------------------------------------------------------------- building the cache (install step)
class _Tok:
    def __init__(self, n):
        self.n = n
        self.model_max_length = 8192

    def save_pretrained(self, dst):
        assert self.model_max_length == 77, "the cache must be saved with model_max_length 77"
        write_vocab(Path(dst), self.n)


def _fake_transformers(monkeypatch, n):
    mod = types.ModuleType("transformers")
    mod.CLIPTokenizer = types.SimpleNamespace(from_pretrained=lambda src: _Tok(n))
    monkeypatch.setitem(sys.modules, "transformers", mod)


def test_build_cache_writes_both_tokenizers_from_comfyuis_copy(tmp_path, monkeypatch):
    _fake_transformers(monkeypatch, VOCAB)
    cfg = {"stack_dir": str(tmp_path / "stack")}
    src = tmp_path / "sd1_tokenizer"
    src.mkdir()
    trainer.build_tokenizer_cache(cfg, src)
    p = trainer.paths(cfg)
    for name in trainer.CACHE_NAMES:
        assert trainer.vocab_size(p.tokenizer_cache / name) == VOCAB


def test_build_cache_refuses_a_bad_vocabulary(tmp_path, monkeypatch):
    _fake_transformers(monkeypatch, 2)
    cfg = {"stack_dir": str(tmp_path / "stack")}
    src = tmp_path / "sd1_tokenizer"
    src.mkdir()
    with pytest.raises(RuntimeError, match="49408"):
        trainer.build_tokenizer_cache(cfg, src)


def test_build_cache_needs_the_source_folder(tmp_path):
    with pytest.raises(FileNotFoundError):
        trainer.build_tokenizer_cache({"stack_dir": str(tmp_path / "stack")}, tmp_path / "nope")


def test_cli_check_returns_1_and_prints_problems(tmp_path, capsys):
    assert trainer.cli_check(str(tmp_path / "stack")) == 1
    assert "environment" in capsys.readouterr().out.lower()
