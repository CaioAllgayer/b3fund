"""HTTP error helpers."""

from __future__ import annotations

from fastapi import HTTPException


def http_resolve(code: str, message: str) -> HTTPException:
    status = 404 if code in {"not_found", "identity_empty"} else 409 if code in {
        "conflict",
        "ambiguous",
    } else 422
    return HTTPException(status_code=status, detail={"code": code, "message": message})
