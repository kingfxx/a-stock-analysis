ALTER TABLE sync_runs ADD COLUMN operation_id TEXT REFERENCES collection_operations(operation_id);

CREATE INDEX sync_runs_active_operation ON sync_runs(operation_id)
WHERE operation_id IS NOT NULL AND status='running';
