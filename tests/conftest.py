"""Global test hygiene: keep background watchers off unless explicitly tested."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _disable_bg_codex_watcher(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DUAL_AI_DISABLE_CODEX_WATCHER", "1")
