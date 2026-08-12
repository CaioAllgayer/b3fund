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
