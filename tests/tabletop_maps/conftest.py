import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "tabletop-maps" / "scripts"))


@pytest.fixture(autouse=True)
def _isolated_profile(tmp_path_factory, monkeypatch):
    """Keep every test away from the real profiles (tabletop-maps.json and local-ai-art.json)."""
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path_factory.mktemp("tmaps-home")))
