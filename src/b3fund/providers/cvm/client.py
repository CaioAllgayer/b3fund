"""HTTP client for CVM Dados Abertos (ZIP/CSV directories)."""

from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import requests

DFP_BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/"
ITR_BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/DADOS/"
FCA_BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/DADOS/"
CAD_URL = "https://dados.cvm.gov.br/dados/CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv"


@dataclass(frozen=True)
class RemoteArtifact:
    kind: str  # dfp | itr | companies | fca
    year: int | None
    filename: str
    url: str


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    sha256: str
    file_size: int
    changed: bool
    archived_from: Path | None = None


class CvmOpenDataClient:
    """List and download official CVM open-data artifacts into immutable RAW."""

    def __init__(self, raw_root: Path, *, timeout: int = 240, session: requests.Session | None = None) -> None:
        self.raw_root = Path(raw_root)
        self.timeout = timeout
        self.session = session or requests.Session()
        self.raw_root.mkdir(parents=True, exist_ok=True)
        for sub in (
            "dfp",
            "itr",
            "companies",
            "fca",
            "dfp/archive",
            "itr/archive",
            "companies/archive",
            "fca/archive",
        ):
            (self.raw_root / sub).mkdir(parents=True, exist_ok=True)

    def list_dfp_years(self) -> list[RemoteArtifact]:
        return self._list_year_zips("dfp", DFP_BASE, r"dfp_cia_aberta_(\d{4})\.zip")

    def list_itr_years(self) -> list[RemoteArtifact]:
        return self._list_year_zips("itr", ITR_BASE, r"itr_cia_aberta_(\d{4})\.zip")

    def list_fca_years(self) -> list[RemoteArtifact]:
        return self._list_year_zips("fca", FCA_BASE, r"fca_cia_aberta_(\d{4})\.zip")

    def companies_artifact(self) -> RemoteArtifact:
        return RemoteArtifact(
            kind="companies",
            year=None,
            filename="cad_cia_aberta.csv",
            url=CAD_URL,
        )

    def _list_year_zips(self, kind: str, base_url: str, pattern: str) -> list[RemoteArtifact]:
        rx = re.compile(pattern, re.I)
        out: list[RemoteArtifact] = []
        html = self._get_text(base_url, timeout=30)
        if html:
            hrefs = re.findall(r'href="([^"]+)"', html, flags=re.I)
            hrefs += re.findall(r"href='([^']+)'", html, flags=re.I)
            for h in hrefs:
                name = h.rsplit("/", 1)[-1]
                m = rx.match(name)
                if not m:
                    continue
                year = int(m.group(1))
                url = h if h.startswith("http") else base_url + name
                out.append(RemoteArtifact(kind=kind, year=year, filename=name, url=url))
        local_dir = self.raw_root / kind
        if local_dir.is_dir():
            for p in local_dir.glob("*.zip"):
                m = rx.match(p.name)
                if not m:
                    continue
                year = int(m.group(1))
                if any(a.year == year for a in out):
                    continue
                out.append(
                    RemoteArtifact(kind=kind, year=year, filename=p.name, url=base_url + p.name)
                )
        if kind == "fca":
            for year in range(2021, datetime.now(UTC).year + 1):
                name = f"fca_cia_aberta_{year}.zip"
                if any(a.year == year for a in out):
                    continue
                out.append(RemoteArtifact(kind=kind, year=year, filename=name, url=base_url + name))
        out.sort(key=lambda a: a.year or 0)
        return out

    def _get_text(self, url: str, timeout: int | None = None) -> str:
        limit = timeout if timeout is not None else self.timeout
        for _attempt in range(2):
            try:
                r = self.session.get(url, timeout=limit)
                r.raise_for_status()
                return r.text
            except Exception:  # noqa: BLE001
                continue
        return ""

    def download(self, artifact: RemoteArtifact, *, force: bool = False) -> DownloadResult:
        """
        Download artifact into RAW. If content hash changes, archive previous file.

        Never mutates bytes of an existing identical file.
        If the remote is unreachable and a local copy exists, reuse the local file.
        """
        dest_dir = self.raw_root / artifact.kind
        dest = dest_dir / artifact.filename
        try:
            content = self._get_bytes(
                artifact.url, timeout=20 if dest.exists() and not force else 60
            )
        except Exception:
            if dest.exists() and not force:
                local = self.sha256_file(dest)
                return DownloadResult(
                    path=dest,
                    sha256=local,
                    file_size=dest.stat().st_size,
                    changed=False,
                )
            raise
        digest = hashlib.sha256(content).hexdigest().upper()
        size = len(content)

        archived: Path | None = None
        if dest.exists() and not force:
            local = self.sha256_file(dest)
            if local == digest:
                return DownloadResult(path=dest, sha256=digest, file_size=size, changed=False)
            archive_dir = dest_dir / "archive"
            archive_dir.mkdir(parents=True, exist_ok=True)
            archived = archive_dir / f"{dest.stem}__{local[:12]}{dest.suffix}"
            if not archived.exists():
                shutil.copy2(dest, archived)

        tmp = dest.with_suffix(dest.suffix + ".tmp")
        tmp.write_bytes(content)
        tmp.replace(dest)
        return DownloadResult(
            path=dest,
            sha256=digest,
            file_size=size,
            changed=True,
            archived_from=archived,
        )

    def _get_bytes(self, url: str, timeout: int | None = None) -> bytes:
        last: Exception | None = None
        limit = timeout if timeout is not None else self.timeout
        attempts = 1 if timeout is not None else 3
        for _attempt in range(attempts):
            try:
                r = self.session.get(url, timeout=limit)
                r.raise_for_status()
                return r.content
            except Exception as exc:  # noqa: BLE001
                last = exc
        assert last is not None
        raise last

    @staticmethod
    def sha256_file(path: Path) -> str:
        h = hashlib.sha256()
        with Path(path).open("rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest().upper()
