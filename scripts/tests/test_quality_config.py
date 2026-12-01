"""Garde-fou : les outils de qualité ne parcourent jamais `data/`."""

import re
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def test_quality_tools_exclude_the_data_folder() -> None:
    tool = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]

    assert "data" in tool["ruff"]["extend-exclude"]
    assert any(re.search(pattern, "data/") for pattern in tool["mypy"]["exclude"])
    for folder in (*tool["mypy"]["files"], *tool["pytest"]["ini_options"]["testpaths"]):
        assert folder != "." and Path(folder).parts[:1] != ("data",), folder
