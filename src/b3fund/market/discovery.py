"""Discover local COTAHIST annual ZIP files (source of truth for years)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

_YEARLY_RE = re.compile(r"^COTAHIST_A(\d{4})\.ZIP$", re.IGNORECASE)


@dataclass(frozen=True)
class CotahistFile:
    path: Path
    year: int
    file_size: int

    @property
    def name(self) -> str:
        return self.path.name


def discover_yearly_cotahist(raw_dir: Path) -> list[CotahistFile]:
    """
    Scan raw_dir for COTAHIST_AYYYY.ZIP and return sorted by year ascending.

    Does not mutate files. Ignores non-matching names.
    """
    raw_dir = Path(raw_dir)
    if not raw_dir.is_dir():
        return []

    found: list[CotahistFile] = []
    for p in raw_dir.iterdir():
        if not p.is_file():
            continue
        m = _YEARLY_RE.match(p.name)
        if not m:
            continue
        year = int(m.group(1))
        found.append(CotahistFile(path=p.resolve(), year=year, file_size=p.stat().st_size))

    found.sort(key=lambda x: x.year)
    return found


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA-256 hex digest of a file (read-only)."""
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().upper()
