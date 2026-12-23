"""Run exactly one pre-registered stock operation in a fresh interpreter."""

import json
import os
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path
from threading import Thread

from stock_analysis.infrastructure.app_settings import AppSettings
from stock_analysis.infrastructure.memory_reclaim import memory_state
from stock_analysis.infrastructure.process_coordination import process_lock
from stock_analysis.infrastructure.runtime_settings import require_collection
from stock_analysis.infrastructure.storage import Database


def _watch_parent(pipe):
    os.read(pipe.fileno(), 1)
    os._exit(1)


def main():
    require_collection()
    pipe = sys.stdin.buffer
    raw = pipe.readline(65537)
    if not raw or len(raw) > 65536 or not raw.endswith(b'\n'):
        return 2
    command = json.loads(raw)
    ref = command['ref']
    if not re.fullmatch(r'stock:[0-9a-f]{32}', ref):
        return 2
    if os.name != 'nt':
        Thread(target=_watch_parent, args=(pipe,), daemon=True).start()
    settings = AppSettings(**{name: Path(value) for name, value in command['settings'].items()})
    db = Database(settings.DATABASE_PATH, journal_mode=command['journal_mode'],
                  busy_timeout_ms=command['busy_timeout_ms'])
    from stock_analysis.domains.stocks.collection_operations import StockCollections
    from stock_analysis.domains.stocks.data_service import StockDataService

    with process_lock(db.path, 'stock-workers', shared=True), redirect_stdout(sys.stderr):
        data = StockDataService(settings, initialized_db=db)
        StockCollections(db, data).run(ref)
    try:
        memory = memory_state()
    except OSError:
        memory = None
    if memory:
        print(f"working_mib={memory['working_bytes']/2**20:.1f} private_mib={memory['private_bytes']/2**20:.1f}",
              flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
