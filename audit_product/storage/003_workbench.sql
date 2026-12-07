ALTER TABLE import_batches ADD COLUMN source_name TEXT;

ALTER TABLE batches ADD COLUMN workbench_mode TEXT
    CHECK (workbench_mode IS NULL OR (workbench_mode IN ('live', 'demo') AND kind = 'build'));

ALTER TABLE attempts ADD COLUMN result_json TEXT
    CHECK (result_json IS NULL OR status IN ('succeeded', 'failed'));
