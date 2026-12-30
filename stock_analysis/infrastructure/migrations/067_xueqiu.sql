CREATE TABLE xueqiu_rankings (
 day TEXT NOT NULL, rank INTEGER NOT NULL CHECK(rank>0), ticker TEXT NOT NULL, name TEXT NOT NULL,
 official INTEGER NOT NULL CHECK(official IN (0,1)), obtained_at TEXT NOT NULL,
 source_id INTEGER NOT NULL, batch_id INTEGER NOT NULL,
 PRIMARY KEY(source_id,rank), UNIQUE(source_id,ticker),
 FOREIGN KEY(source_id,batch_id) REFERENCES collection_sources(id,batch_id)
);
CREATE UNIQUE INDEX xq_official ON xueqiu_rankings(day,rank) WHERE official=1;
CREATE TABLE xueqiu_posts (
 ticker TEXT NOT NULL, post_id INTEGER NOT NULL, revision INTEGER NOT NULL,
 created_ms INTEGER NOT NULL, author TEXT, key_version TEXT NOT NULL,
 kind TEXT NOT NULL, original_id INTEGER, source_id INTEGER NOT NULL, batch_id INTEGER NOT NULL,
 updated_at TEXT NOT NULL, PRIMARY KEY(ticker,post_id,revision),
 FOREIGN KEY(source_id,batch_id) REFERENCES collection_sources(id,batch_id)
);
CREATE INDEX xq_time ON xueqiu_posts(ticker,created_ms);
CREATE TABLE xueqiu_coverage (
 ticker TEXT NOT NULL, day TEXT NOT NULL, batch_id INTEGER NOT NULL REFERENCES collection_batches(id),
 complete INTEGER NOT NULL, followed INTEGER NOT NULL, oldest_ms INTEGER, newest_ms INTEGER,
 reason TEXT, updated_at TEXT NOT NULL, PRIMARY KEY(ticker,day,batch_id)
);
CREATE INDEX xq_days ON xueqiu_coverage(day,complete,ticker);
