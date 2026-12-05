import json
import sys
from pathlib import Path

import pytest

import lart_art

MANIFEST = Path(__file__).resolve().parents[2] / "skills" / "local-ai-art" / "assets" / "models.json"


def test_exits_6_and_prints_the_install_hint_when_cv2_is_missing(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "cv2", None)  # makes `import cv2` raise ImportError
    with pytest.raises(SystemExit) as e:
        lart_art.require_cv2()
    assert e.value.code == 6
    pkg = json.loads(MANIFEST.read_text(encoding="utf-8"))["python_packages"][0]
    mb = round(pkg["bytes_approx"] / 1e6)
    assert capsys.readouterr().err.strip() == ("loop-repick needs opencv-python-headless; run Install-Stack.ps1 "
                                               f"-Plan then -Install (adds ~{mb} MB)")


def test_returns_the_module_when_present(monkeypatch):
    fake = type(sys)("cv2")
    monkeypatch.setitem(sys.modules, "cv2", fake)
    assert lart_art.require_cv2() is fake
