"""`status` reports the optional Python packages (OpenCV) as ok or missing."""
import comfy
import pytest

PKGS = [{"name": "opencv-python-headless", "version": "5.1.0.95"}]


def test_package_state_ok_when_pinned_version_installed():
    assert comfy.package_states(PKGS, {"opencv-python-headless": "5.1.0.95"}) == [("opencv-python-headless", "ok")]


def test_package_state_missing_when_absent():
    assert comfy.package_states(PKGS, {}) == [("opencv-python-headless", "missing")]


def test_package_state_missing_when_version_differs():
    assert comfy.package_states(PKGS, {"opencv-python-headless": "4.0"}) == [("opencv-python-headless", "missing")]


def test_package_state_normalises_names():
    assert comfy.package_states(PKGS, {"opencv_python_headless": "5.1.0.95"}) == [("opencv-python-headless", "ok")]


def _status(monkeypatch, installed):
    # Independent of other tests having called comfy.init(): no profile, no models folder.
    monkeypatch.setattr(comfy, "CONFIG", {})
    monkeypatch.setattr(comfy, "STACK", "no-such-stack")
    monkeypatch.setattr(comfy, "MODELS", "no-such-models")
    monkeypatch.setattr(comfy, "is_up", lambda: False)
    monkeypatch.setattr(comfy, "gpu_apps", lambda: [])
    monkeypatch.setattr(comfy, "catalogue_status", lambda m, d: [])
    monkeypatch.setattr(comfy, "load_manifest", lambda: {"models": [], "python_packages": PKGS})
    monkeypatch.setattr(comfy, "installed_python_packages", lambda: installed)
    comfy.cmd_status(None)


def test_status_prints_ok(monkeypatch, capsys):
    _status(monkeypatch, {"opencv-python-headless": "5.1.0.95"})
    assert "python packages: opencv-python-headless ok" in capsys.readouterr().out


def test_status_prints_missing(monkeypatch, capsys):
    _status(monkeypatch, {})
    assert "python packages: opencv-python-headless missing" in capsys.readouterr().out


# ---------------------------------------------------------------- the training group's line
def _status_with_training(monkeypatch, line):
    from lart_art.lora import trainer
    monkeypatch.setattr(trainer, "status_line", lambda cfg, run=None: line)
    _status(monkeypatch, {"opencv-python-headless": "5.1.0.95"})


@pytest.mark.parametrize("line", ["training: ready", "training: not installed", "training: broken: tokenizer cache missing"])
def test_status_prints_each_training_state(monkeypatch, capsys, line):
    _status_with_training(monkeypatch, line)
    assert line in capsys.readouterr().out.splitlines()


def test_status_training_line_comes_before_the_gpu_apps_line(monkeypatch, capsys):
    _status_with_training(monkeypatch, "training: ready")
    out = capsys.readouterr().out.splitlines()
    assert out.index("training: ready") < next(i for i, x in enumerate(out) if x.startswith("other GPU apps"))


def test_status_without_training_installed_says_not_installed(monkeypatch, capsys):
    # The real trainer module with this test's empty profile: no stack folder, so nothing to check.
    _status(monkeypatch, {"opencv-python-headless": "5.1.0.95"})
    assert "training: not installed" in capsys.readouterr().out
