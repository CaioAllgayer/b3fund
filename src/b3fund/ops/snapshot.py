"""Last-update snapshot (JSON) so the API can report freshness without RW."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from b3fund.config import Settings


def snapshot_path(settings: Settings) -> Path:
    return settings.canonical_identity.parent / "ops" / "last_update.json"


def write_update_snapshot(settings: Settings, payload: dict[str, Any]) -> Path:
    path = snapshot_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        **payload,
        "finished_at": payload.get("finished_at")
        or datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds"),
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(body, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)
    return path


def read_update_snapshot(settings: Settings) -> dict[str, Any] | None:
    path = snapshot_path(settings)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None
