from __future__ import annotations

from pathlib import Path

from b3fund.config import load_settings, project_root


def test_project_root_has_pyproject() -> None:
    root = project_root()
    assert (root / "pyproject.toml").is_file()


def test_load_settings_paths(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("B3FUND_ROOT", str(tmp_path))
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    s = load_settings(tmp_path)
    assert s.brasa_data == (tmp_path / "data" / "brasa").resolve()
    assert s.canonical_market == (tmp_path / "data" / "canonical" / "market_daily").resolve()
    assert "LOCALAPPDATA" not in str(s.brasa_data).upper() or "b3fund" in str(s.brasa_data).lower()
