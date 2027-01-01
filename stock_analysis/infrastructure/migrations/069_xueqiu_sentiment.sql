CREATE TABLE xueqiu_sentiment_versions (
 id INTEGER PRIMARY KEY, model TEXT NOT NULL, prompt_version TEXT NOT NULL,
 input_version TEXT NOT NULL, output_version TEXT NOT NULL, created_us INTEGER NOT NULL,
 UNIQUE(model,prompt_version,input_version,output_version)
);
CREATE TABLE xueqiu_sentiment_batches (
 id INTEGER PRIMARY KEY, version_id INTEGER NOT NULL REFERENCES xueqiu_sentiment_versions(id),
 operation_id TEXT NOT NULL REFERENCES collection_operations(operation_id),
 request_key TEXT NOT NULL UNIQUE, response_id TEXT, resolved_model TEXT,
 status TEXT NOT NULL CHECK(status IN ('running','succeeded','failed','interrupted','cancelled')),
 item_count INTEGER NOT NULL CHECK(item_count BETWEEN 1 AND 16),
 input_tokens INTEGER, output_tokens INTEGER, started_us INTEGER NOT NULL, finished_us INTEGER,
 error_code TEXT, pause_until_us INTEGER, UNIQUE(id,version_id)
);
CREATE INDEX xq_sentiment_operation ON xueqiu_sentiment_batches(operation_id,id);
CREATE INDEX xq_sentiment_budget ON xueqiu_sentiment_batches(started_us);
CREATE TABLE xueqiu_post_sentiment (
 ticker_id INTEGER NOT NULL, post_id INTEGER NOT NULL, post_revision INTEGER NOT NULL,
 version_id INTEGER NOT NULL REFERENCES xueqiu_sentiment_versions(id),
 input_sha256 BLOB NOT NULL CHECK(typeof(input_sha256)='blob' AND length(input_sha256)=32),
 first_source_id INTEGER NOT NULL REFERENCES collection_sources(id),
 last_source_id INTEGER NOT NULL REFERENCES collection_sources(id),
 batch_id INTEGER, status TEXT NOT NULL CHECK(status IN (
   'queued','running','classified','no_text','failed','expired','cancelled')),
 content_type INTEGER CHECK(content_type BETWEEN 1 AND 4), stance INTEGER CHECK(stance BETWEEN 1 AND 4),
 reason TEXT, flags INTEGER NOT NULL CHECK(flags BETWEEN 0 AND 3), updated_us INTEGER NOT NULL,
 PRIMARY KEY(ticker_id,post_id,post_revision,version_id,input_sha256),
 FOREIGN KEY(ticker_id,post_id,post_revision) REFERENCES xueqiu_posts(ticker_id,post_id,revision),
 FOREIGN KEY(batch_id,version_id) REFERENCES xueqiu_sentiment_batches(id,version_id),
 CHECK((status='classified' AND batch_id IS NOT NULL AND content_type IS NOT NULL
        AND stance IS NOT NULL AND reason IS NOT NULL AND length(reason) BETWEEN 1 AND 80)
       OR (status<>'classified' AND content_type IS NULL AND stance IS NULL AND reason IS NULL))
) WITHOUT ROWID;
CREATE TABLE xueqiu_sentiment_inputs (
 ticker_id INTEGER NOT NULL, post_id INTEGER NOT NULL, post_revision INTEGER NOT NULL,
 version_id INTEGER NOT NULL, input_sha256 BLOB NOT NULL,
 operation_id TEXT NOT NULL REFERENCES collection_operations(operation_id),
 body TEXT NOT NULL CHECK(length(body) BETWEEN 1 AND 2200),
 quoted_text TEXT CHECK(length(quoted_text)<=1000),
 queued_us INTEGER NOT NULL, ready_us INTEGER NOT NULL, expires_us INTEGER NOT NULL,
 attempt_count INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(ticker_id,post_id,post_revision,version_id,input_sha256),
 FOREIGN KEY(ticker_id,post_id,post_revision,version_id,input_sha256)
   REFERENCES xueqiu_post_sentiment(ticker_id,post_id,post_revision,version_id,input_sha256)
) WITHOUT ROWID;
CREATE INDEX xq_sentiment_ready ON xueqiu_sentiment_inputs(ready_us);
CREATE INDEX xq_sentiment_expiry ON xueqiu_sentiment_inputs(expires_us);
