"""HTTP client for CVM Dados Abertos (ZIP/CSV directories)."""

from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import requests

DFP_BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/"
ITR_BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/DADOS/"
CAD_URL = "https://dados.cvm.gov.br/dados/CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv"


@dataclass(frozen=True)
class RemoteArtifact:
    kind: str  # dfp | itr | companies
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

    def __init__(self, raw_root: Path, *, timeout: int = 180, session: requests.Session | None = None) -> None:
        self.raw_root = Path(raw_root)
        self.timeout = timeout
        self.session = session or requests.Session()
        self.raw_root.mkdir(parents=True, exist_ok=True)
        for sub in ("dfp", "itr", "companies", "dfp/archive", "itr/archive", "companies/archive"):
            (self.raw_root / sub).mkdir(parents=True, exist_ok=True)

    def list_dfp_years(self) -> list[RemoteArtifact]:
        return self._list_year_zips("dfp", DFP_BASE, r"dfp_cia_aberta_(\d{4})\.zip")

    def list_itr_years(self) -> list[RemoteArtifact]:
        return self._list_year_zips("itr", ITR_BASE, r"itr_cia_aberta_(\d{4})\.zip")

    def companies_artifact(self) -> RemoteArtifact:
        return RemoteArtifact(
            kind="companies",
            year=None,
            filename="cad_cia_aberta.csv",
            url=CAD_URL,
        )

    def _list_year_zips(self, kind: str, base_url: str, pattern: str) -> list[RemoteArtifact]:
        r = self.session.get(base_url, timeout=self.timeout)
        r.raise_for_status()
        hrefs = re.findall(r'href="([^"]+)"', r.text, flags=re.I)
        hrefs += re.findall(r"href='([^']+)'", r.text, flags=re.I)
        out: list[RemoteArtifact] = []
        rx = re.compile(pattern, re.I)
        for h in hrefs:
            name = h.rsplit("/", 1)[-1]
            m = rx.match(name)
            if not m:
                continue
            year = int(m.group(1))
            url = h if h.startswith("http") else base_url + name
            out.append(RemoteArtifact(kind=kind, year=year, filename=name, url=url))
        out.sort(key=lambda a: a.year or 0)
        return out

    def download(self, artifact: RemoteArtifact, *, force: bool = False) -> DownloadResult:
        """
        Download artifact into RAW. If content hash changes, archive previous file.

        Never mutates bytes of an existing identical file.
        """
        dest_dir = self.raw_root / artifact.kind
        dest = dest_dir / artifact.filename
        r = self.session.get(artifact.url, timeout=self.timeout)
        r.raise_for_status()
        content = r.content
        digest = hashlib.sha256(content).hexdigest().upper()
        size = len(content)

        archived: Path | None = None
        if dest.exists() and not force:
            local = hashlib.sha256(dest.read_bytes()).hexdigest().upper()
            if local == digest:
                return DownloadResult(path=dest, sha256=digest, file_size=size, changed=False)

            # content changed — archive previous immutable copy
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
