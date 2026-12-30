ALTER TABLE xueqiu_posts RENAME TO xueqiu_posts_legacy;
DROP INDEX xq_time;
CREATE TABLE xueqiu_author_keys (
 id INTEGER PRIMARY KEY, version TEXT NOT NULL UNIQUE, updated_at TEXT NOT NULL
);
CREATE TABLE xueqiu_posts (
 ticker_id INTEGER NOT NULL, post_id INTEGER NOT NULL, revision INTEGER NOT NULL,
 created_ms INTEGER NOT NULL, author BLOB CHECK(author IS NULL OR (typeof(author)='blob' AND length(author)=32)),
 key_id INTEGER NOT NULL REFERENCES xueqiu_author_keys(id),
 kind INTEGER NOT NULL CHECK(kind IN (0,1,2)), original_id INTEGER,
 source_id INTEGER NOT NULL, batch_id INTEGER NOT NULL, updated_us INTEGER NOT NULL,
 PRIMARY KEY(ticker_id,post_id,revision),
 FOREIGN KEY(source_id,batch_id) REFERENCES collection_sources(id,batch_id)
) WITHOUT ROWID;
CREATE INDEX xq_time ON xueqiu_posts(ticker_id,created_ms);
