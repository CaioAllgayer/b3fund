from __future__ import annotations

from pathlib import Path

from b3fund.market.discovery import discover_yearly_cotahist, sha256_file


def test_discover_yearly_cotahist(tmp_path: Path) -> None:
    (tmp_path / "COTAHIST_A2020.ZIP").write_bytes(b"aaa")
    (tmp_path / "COTAHIST_A2019.ZIP").write_bytes(b"bb")
    (tmp_path / "readme.txt").write_text("x")
    (tmp_path / "COTAHIST_D02012024.ZIP").write_bytes(b"daily")

    found = discover_yearly_cotahist(tmp_path)
    assert [f.year for f in found] == [2019, 2020]
    assert found[0].name.upper() == "COTAHIST_A2019.ZIP"


def test_sha256_file(tmp_path: Path) -> None:
    p = tmp_path / "f.bin"
    p.write_bytes(b"hello")
    # echo -n hello | sha256sum
    assert sha256_file(p) == "2CF24DBA5FB0A30E26E83B2AC5B9E29E1B161E5C1FA7425E73043362938B9824"
