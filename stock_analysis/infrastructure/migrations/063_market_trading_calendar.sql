CREATE TABLE market_trading_calendar (
    trade_date TEXT PRIMARY KEY NOT NULL
) WITHOUT ROWID;

CREATE TABLE market_trading_calendar_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    date_count INTEGER NOT NULL,
    first_day TEXT NOT NULL,
    last_day TEXT NOT NULL,
    dates_sha256 TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    source_id INTEGER NOT NULL REFERENCES collection_sources(id),
    checked_source_id INTEGER NOT NULL REFERENCES collection_sources(id),
    published_at TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
