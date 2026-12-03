-- Track only committed facts used by the portfolio performance report.
CREATE TABLE portfolio_performance_revision (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    revision INTEGER NOT NULL CHECK (revision >= 0),
    updated_at TEXT NOT NULL
);
INSERT INTO portfolio_performance_revision VALUES (1, 0, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));

CREATE TRIGGER portfolio_perf_portfolio_accounts_insert
AFTER INSERT ON portfolio_accounts
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_accounts_update
AFTER UPDATE ON portfolio_accounts
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_accounts_delete
AFTER DELETE ON portfolio_accounts
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_snapshots_insert
AFTER INSERT ON portfolio_snapshots
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_snapshots_update
AFTER UPDATE ON portfolio_snapshots
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_snapshots_delete
AFTER DELETE ON portfolio_snapshots
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_snapshot_positions_insert
AFTER INSERT ON portfolio_snapshot_positions
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_snapshot_positions_update
AFTER UPDATE ON portfolio_snapshot_positions
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_snapshot_positions_delete
AFTER DELETE ON portfolio_snapshot_positions
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_ledger_entries_insert
AFTER INSERT ON portfolio_ledger_entries
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_ledger_entries_update
AFTER UPDATE ON portfolio_ledger_entries
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_ledger_entries_delete
AFTER DELETE ON portfolio_ledger_entries
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_revaluation_snapshots_insert
AFTER INSERT ON portfolio_revaluation_snapshots
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_revaluation_snapshots_update
AFTER UPDATE ON portfolio_revaluation_snapshots
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_revaluation_snapshots_delete
AFTER DELETE ON portfolio_revaluation_snapshots
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_historical_closes_insert
AFTER INSERT ON portfolio_historical_closes
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_historical_closes_update
AFTER UPDATE ON portfolio_historical_closes
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_portfolio_historical_closes_delete
AFTER DELETE ON portfolio_historical_closes
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_etf_daily_prices_insert
AFTER INSERT ON etf_daily_prices
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_etf_daily_prices_update
AFTER UPDATE ON etf_daily_prices
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_etf_daily_prices_delete
AFTER DELETE ON etf_daily_prices
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_etf_cash_dividend_events_insert
AFTER INSERT ON etf_cash_dividend_events
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_etf_cash_dividend_events_update
AFTER UPDATE ON etf_cash_dividend_events
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_etf_cash_dividend_events_delete
AFTER DELETE ON etf_cash_dividend_events
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_instruments_insert
AFTER INSERT ON instruments
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_instruments_update
AFTER UPDATE OF id, exchange, code ON instruments
WHEN OLD.id IS NOT NEW.id OR OLD.exchange IS NOT NEW.exchange OR OLD.code IS NOT NEW.code
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_instruments_delete
AFTER DELETE ON instruments
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_raw_daily_prices_insert
AFTER INSERT ON raw_daily_prices
WHEN NEW.source = 'tencent'
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_raw_daily_prices_update
AFTER UPDATE OF instrument_id, source, trade_date, close ON raw_daily_prices
WHEN (OLD.source = 'tencent' OR NEW.source = 'tencent') AND (OLD.instrument_id IS NOT NEW.instrument_id OR OLD.source IS NOT NEW.source OR OLD.trade_date IS NOT NEW.trade_date OR OLD.close IS NOT NEW.close)
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;

CREATE TRIGGER portfolio_perf_raw_daily_prices_delete
AFTER DELETE ON raw_daily_prices
WHEN OLD.source = 'tencent'
BEGIN
    UPDATE portfolio_performance_revision
    SET revision = revision + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1;
END;
