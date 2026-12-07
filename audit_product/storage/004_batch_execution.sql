ALTER TABLE batches ADD COLUMN execution_mode TEXT
    CHECK (execution_mode IS NULL OR execution_mode IN ('demo', 'live'));

CREATE INDEX batches_execution ON batches(execution_mode) WHERE execution_mode IS NOT NULL;
