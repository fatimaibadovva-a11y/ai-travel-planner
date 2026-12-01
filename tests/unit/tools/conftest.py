from pathlib import Path

import pytest

from tests.conftest import METEO, OSRM, use_seeded_env

__all__ = ["METEO", "OSRM"]


@pytest.fixture(autouse=True)
def tool_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    use_seeded_env(tmp_path, monkeypatch)
    return tmp_path
