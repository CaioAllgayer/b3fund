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
#   processed         — downloaded/parsed/published (or recovered into canonical)
#   no_session        — known non-session inside B3 calendar coverage
#   not_available     — known session day but B3 file not published yet (HTTP 404)
#   calendar_unknown  — outside known calendar coverage (no Mon–Fri assumption)
#   failed            — hard failure; canonical unchanged for that day
#   skipped           — already present in canonical (idempotent / yearly absorption)
#
# IMPORTANT: status=processed alone is NOT source of truth for skip.
# Skip only when metadata says processed AND the date is still in canonical.

CVM_INGESTION_METADATA_DDL = """
CREATE TABLE IF NOT EXISTS cvm_ingestion_metadata (
    artifact_key VARCHAR PRIMARY KEY,
    kind VARCHAR NOT NULL,
    year INTEGER,
    filename VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL,
    file_size BIGINT NOT NULL,
    status VARCHAR NOT NULL,
    processed_at TIMESTAMP NOT NULL,
    row_count_filings BIGINT,
    row_count_lines BIGINT,
    notes VARCHAR
);
"""

