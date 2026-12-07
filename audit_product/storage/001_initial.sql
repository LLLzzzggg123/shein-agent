CREATE TABLE rule_versions (
    rule_id TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    source_path TEXT NOT NULL,
    source_line INTEGER NOT NULL CHECK (source_line > 0),
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    PRIMARY KEY (rule_id, rule_version)
);

CREATE TABLE import_batches (
    import_id TEXT PRIMARY KEY NOT NULL,
    source_path TEXT NOT NULL,
    source_sha256 TEXT NOT NULL CHECK (length(source_sha256) = 64),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE bad_rules (
    import_id TEXT NOT NULL REFERENCES import_batches(import_id),
    source_line INTEGER NOT NULL CHECK (source_line > 0),
    error_code TEXT NOT NULL,
    detail TEXT NOT NULL,
    PRIMARY KEY (import_id, source_line, error_code)
);

CREATE TABLE artifacts (
    artifact_id TEXT PRIMARY KEY NOT NULL,
    artifact_version TEXT NOT NULL,
    directory TEXT NOT NULL UNIQUE,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    parent_artifact_id TEXT REFERENCES artifacts(artifact_id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (parent_artifact_id IS NULL OR parent_artifact_id <> artifact_id)
);

CREATE TABLE version_pointers (
    name TEXT PRIMARY KEY NOT NULL,
    artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE version_events (
    event_id INTEGER PRIMARY KEY,
    pointer_name TEXT NOT NULL REFERENCES version_pointers(name),
    action TEXT NOT NULL CHECK (action IN ('activate', 'rollback')),
    previous_artifact_id TEXT REFERENCES artifacts(artifact_id),
    artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE batches (
    batch_id TEXT PRIMARY KEY NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('build', 'infer')),
    input_path TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK (length(input_sha256) = 64),
    artifact_id TEXT REFERENCES artifacts(artifact_id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((kind = 'infer') = (artifact_id IS NOT NULL))
);

CREATE TABLE batch_units (
    batch_id TEXT NOT NULL REFERENCES batches(batch_id),
    unit_key TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position >= 0),
    rule_id TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    PRIMARY KEY (batch_id, unit_key),
    UNIQUE (batch_id, position),
    FOREIGN KEY (rule_id, rule_version) REFERENCES rule_versions(rule_id, rule_version)
);

CREATE TABLE attempts (
    attempt_id INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL,
    unit_key TEXT NOT NULL,
    attempt_no INTEGER NOT NULL CHECK (attempt_no > 0),
    retry_of INTEGER UNIQUE,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    worker_id TEXT,
    claim_token TEXT,
    result_ref TEXT,
    error_code TEXT,
    recovery_count INTEGER NOT NULL DEFAULT 0 CHECK (recovery_count >= 0),
    recovered_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TEXT,
    finished_at TEXT,
    UNIQUE (batch_id, unit_key, attempt_no),
    UNIQUE (batch_id, unit_key, attempt_id),
    FOREIGN KEY (batch_id, unit_key) REFERENCES batch_units(batch_id, unit_key),
    FOREIGN KEY (batch_id, unit_key, retry_of) REFERENCES attempts(batch_id, unit_key, attempt_id),
    CHECK (retry_of IS NOT NULL OR attempt_no = 1),
    CHECK (
        (status = 'queued' AND worker_id IS NULL AND claim_token IS NULL
            AND started_at IS NULL AND finished_at IS NULL AND result_ref IS NULL AND error_code IS NULL)
        OR (status = 'running' AND worker_id IS NOT NULL AND claim_token IS NOT NULL
            AND started_at IS NOT NULL AND finished_at IS NULL AND result_ref IS NULL AND error_code IS NULL)
        OR (status = 'succeeded' AND worker_id IS NOT NULL AND claim_token IS NULL
            AND started_at IS NOT NULL AND finished_at IS NOT NULL AND result_ref IS NOT NULL AND error_code IS NULL)
        OR (status = 'failed' AND worker_id IS NOT NULL AND claim_token IS NULL
            AND started_at IS NOT NULL AND finished_at IS NOT NULL AND error_code IS NOT NULL)
    )
);
