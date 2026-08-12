"""B3 listed-companies portal — official share counts and cash events.

Uses the same CompanyCall endpoints as https://www.b3.com.br listed companies.
Join key: codeCVM (not name).
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, cast

import requests

LISTED_BASE = "https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/CompanyCall"


def parse_br_number(value: object) -> float | None:
    """Parse B3 pt-BR numbers: 1.234.567 or 1.234,56 or 0,018."""
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in {"nan", "none", "null"}:
        return None
    s = s.replace(" ", "")
    try:
        if "," in s:
            return float(s.replace(".", "").replace(",", "."))
        if s.count(".") > 1:
            return float(s.replace(".", ""))
        return float(s)
    except ValueError:
        return None


def parse_br_date(value: object) -> date | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.startswith("01/01/1900") or s.startswith("31/12/9999"):
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


@dataclass(frozen=True)
class B3Issuer:
    cvm_code: str
    issuing_company: str
    cnpj: str
    legal_name: str
    status: str


class B3ListedClient:
    def __init__(self, raw_dir: Path, *, timeout: int = 40, pause_s: float = 0.12) -> None:
        self.raw_dir = Path(raw_dir)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        (self.raw_dir / "supplement").mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.pause_s = pause_s
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": "B3Fund/0.1 (+local research backend)", "Accept": "application/json"}
        )

    def _get(self, method: str, payload: dict[str, object]) -> Any:
        token = base64.b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode(
            "ascii"
        )
        url = f"{LISTED_BASE}/{method}/{token}"
        last: Exception | None = None
        for _ in range(3):
            try:
                r = self.session.get(url, timeout=self.timeout)
                r.raise_for_status()
                if not r.text.strip():
                    return None
                data = r.json()
                if isinstance(data, str):
                    data = json.loads(data)
                return data
            except Exception as exc:  # noqa: BLE001
                last = exc
                time.sleep(0.4)
        assert last is not None
        raise last

    def fetch_initial_companies(self, *, force: bool = False) -> list[B3Issuer]:
        dest = self.raw_dir / "GetInitialCompanies.json"
        if dest.exists() and not force:
            data = json.loads(dest.read_text(encoding="utf-8"))
        else:
            data = self._get("GetInitialCompanies", {"language": "pt-br"})
            dest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        rows = data.get("results", []) if isinstance(data, dict) else []
        out: list[B3Issuer] = []
        for row in rows:
            cvm = "".join(ch for ch in str(row.get("codeCVM") or "") if ch.isdigit()).lstrip("0") or "0"
            if cvm == "0":
                continue
            out.append(
                B3Issuer(
                    cvm_code=cvm,
                    issuing_company=str(row.get("issuingCompany") or "").strip().upper(),
                    cnpj="".join(ch for ch in str(row.get("cnpj") or "") if ch.isdigit()),
                    legal_name=str(row.get("companyName") or "").strip(),
                    status=str(row.get("status") or "").strip(),
                )
            )
        return out

    def fetch_supplement(self, issuing_company: str, *, force: bool = False) -> dict[str, Any] | None:
        code = issuing_company.strip().upper()
        dest = self.raw_dir / "supplement" / f"{code}.json"
        if dest.exists() and not force:
            loaded = json.loads(dest.read_text(encoding="utf-8"))
            return cast(dict[str, Any], loaded) if isinstance(loaded, dict) else None
        time.sleep(self.pause_s)
        data = self._get(
            "GetListedSupplementCompany",
            {"issuingCompany": code, "language": "pt-br"},
        )
        if isinstance(data, list):
            payload = data[0] if data else {}
        elif isinstance(data, dict):
            payload = data
        else:
            payload = {}
        dest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return cast(dict[str, Any], payload) if isinstance(payload, dict) else None
