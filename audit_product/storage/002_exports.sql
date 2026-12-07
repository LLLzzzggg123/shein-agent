CREATE INDEX attempts_recovery ON attempts(batch_id, status, worker_id);
CREATE INDEX version_events_target ON version_events(pointer_name, artifact_id);

CREATE TABLE batch_exports (
    export_id TEXT PRIMARY KEY NOT NULL,
    batch_id TEXT NOT NULL REFERENCES batches(batch_id),
    directory TEXT NOT NULL UNIQUE,
    manifest_sha256 TEXT NOT NULL CHECK (length(manifest_sha256) = 64),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
