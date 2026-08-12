"""Metadata schema for ingestion tracking."""

from __future__ import annotations

METADATA_DDL = """
CREATE TABLE IF NOT EXISTS ingestion_metadata (
    source_file VARCHAR NOT NULL,
    year INTEGER NOT NULL,
    sha256 VARCHAR NOT NULL,
    file_size BIGINT NOT NULL,
    processed_at TIMESTAMP NOT NULL,
    provider VARCHAR NOT NULL,
    provider_version VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    row_count BIGINT NOT NULL,
    first_date DATE,
    last_date DATE,
    notes VARCHAR,
    PRIMARY KEY (year)
);
"""

DAILY_METADATA_DDL = """
CREATE TABLE IF NOT EXISTS daily_update_metadata (
    trade_date DATE PRIMARY KEY,
    source VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    provider_version VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    download_status VARCHAR,
    process_status VARCHAR,
    canonical_status VARCHAR,
    sha256 VARCHAR,
    row_count BIGINT NOT NULL DEFAULT 0,
    source_file VARCHAR,
    updated_at TIMESTAMP NOT NULL,
    error VARCHAR
);
"""

# status values for daily_update_metadata.status:
#   processed     — downloaded, parsed, published to canonical
#   no_session    — not a B3 trading day (weekend/holiday)
#   not_available — session day but B3 file not published yet (e.g. HTTP 404)
#   failed        — hard failure (parser/IO/etc.); canonical unchanged for that day
#   skipped       — already processed successfully (idempotent re-run)
