"""Opt-in marks: tests marked ``share`` (slow, they build a share zip and run it in two PowerShells) are skipped
unless the run asks for them with ``-m share``. The skip reason says so."""
import pytest


def pytest_collection_modifyitems(config, items):
    expr = (config.getoption("markexpr") or "").strip()
    if expr and "share" in expr and "not share" not in expr:
        return
    skip = pytest.mark.skip(reason="opt-in: run `pytest -m share` (builds a share zip and checks it in pwsh 7 and powershell.exe 5.1)")
    for item in items:
        if "share" in item.keywords:
            item.add_marker(skip)
