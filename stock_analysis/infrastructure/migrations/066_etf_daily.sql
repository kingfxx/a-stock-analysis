CREATE TABLE etf_pcf_snapshots (
 id INTEGER PRIMARY KEY,
 exchange TEXT NOT NULL CHECK(exchange IN ('sh','sz')),
 code TEXT NOT NULL, trade_date TEXT NOT NULL, previous_date TEXT NOT NULL,
 creation_unit INTEGER NOT NULL CHECK(creation_unit>0),
 nav TEXT, unit_nav TEXT, cash_difference TEXT, estimated_cash TEXT,
 component_count INTEGER NOT NULL CHECK(component_count>0),
 source TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
 definition_version TEXT NOT NULL, content_hash TEXT NOT NULL, updated_at TEXT NOT NULL,
 source_id INTEGER NOT NULL, batch_id INTEGER NOT NULL,
 FOREIGN KEY(source_id,batch_id) REFERENCES collection_sources(id,batch_id),
 UNIQUE(exchange,code,trade_date,source,definition_version,revision)
);
CREATE INDEX etf_pcf_date ON etf_pcf_snapshots(trade_date,exchange,code);
CREATE INDEX etf_pcf_source ON etf_pcf_snapshots(source_id,batch_id);
CREATE TABLE etf_pcf_components (
 snapshot_id INTEGER NOT NULL REFERENCES etf_pcf_snapshots(id),
 line_no INTEGER NOT NULL, market_code TEXT NOT NULL, security_code TEXT NOT NULL,
 security_name TEXT NOT NULL, is_cash INTEGER NOT NULL CHECK(is_cash IN (0,1)),
 quantity INTEGER NOT NULL CHECK(quantity>=0), substitution_flag TEXT NOT NULL,
 premium TEXT, discount TEXT, creation_cash TEXT, redemption_cash TEXT,
 PRIMARY KEY(snapshot_id,line_no)
) WITHOUT ROWID;
CREATE INDEX etf_component_security ON etf_pcf_components(market_code,security_code,snapshot_id);
CREATE TABLE etf_daily_shares (
 exchange TEXT NOT NULL CHECK(exchange IN ('sh','sz')), code TEXT NOT NULL,
 trade_date TEXT NOT NULL, source TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
 total_shares INTEGER NOT NULL CHECK(total_shares>=0), original_unit TEXT NOT NULL,
 precision_shares INTEGER NOT NULL, updated_at TEXT NOT NULL,
 source_id INTEGER NOT NULL, batch_id INTEGER NOT NULL,
 FOREIGN KEY(source_id,batch_id) REFERENCES collection_sources(id,batch_id),
 PRIMARY KEY(exchange,code,trade_date,source,revision)
) WITHOUT ROWID;
CREATE INDEX etf_shares_day ON etf_daily_shares(trade_date,exchange,code);
CREATE INDEX etf_shares_source ON etf_daily_shares(source_id,batch_id);
