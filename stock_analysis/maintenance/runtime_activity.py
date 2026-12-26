"""Inspect persisted work without launching jobs or changing recovery state."""
from stock_analysis.infrastructure.process_coordination import process_lock


def activity_counts(db):
    with db.connection() as conn:
        row = conn.execute("""SELECT
            (SELECT count(*) FROM collection_operations WHERE status='running'),
            (SELECT count(*) FROM sync_runs WHERE status='running'),
            (SELECT count(*) FROM ai_analysis_runs WHERE status IN ('queued','running','validating'))""").fetchone()
        return dict(zip(('collection', 'sync', 'analysis'), row))


def has_background_work(db):
    return bool(background_reason(db))


def background_reason(db):
    with db.connection() as conn:
        for table, states, reason in (
            ('sync_runs', "'running'", 'sync'),
            ('collection_operations', "'running'", 'collection'),
            ('ai_analysis_runs', "'queued','running','validating'", 'analysis'),
        ):
            if conn.execute(f'SELECT 1 FROM {table} WHERE status IN ({states}) LIMIT 1').fetchone():
                return reason
    return ''


def release_blocker(db):
    for name, reason in [('automatic-backup', 'backup'), ('stock-workers', 'worker')]:
        try:
            with process_lock(db.path, name, timeout=0):
                pass
        except TimeoutError:
            return reason
    return background_reason(db)


def cancel_collections(db):
    with db.connection() as conn:
        if not conn.execute("SELECT 1 FROM collection_operations WHERE status='running'").fetchone():
            return
    with db.connection(write=True) as conn:
        conn.execute("UPDATE collection_operations SET cancel_requested=1 WHERE status='running'")
