-- Run manually in a dedicated AI database, as a provisioning administrator.
-- Runtime role must have only schema USAGE and table SELECT/INSERT/DELETE.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS quantgrid_ai;
REVOKE ALL ON SCHEMA quantgrid_ai FROM PUBLIC;
CREATE TABLE IF NOT EXISTS quantgrid_ai.documents (
    source TEXT NOT NULL,
    start_line INTEGER NOT NULL CHECK (start_line > 0),
    end_line INTEGER NOT NULL CHECK (end_line >= start_line),
    content TEXT NOT NULL CHECK (length(content) <= 12000),
    embedding vector(768) NOT NULL,
    PRIMARY KEY (source, start_line)
);
REVOKE ALL ON quantgrid_ai.documents FROM PUBLIC;
