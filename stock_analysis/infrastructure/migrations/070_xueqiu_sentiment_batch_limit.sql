CREATE TABLE xueqiu_sentiment_batches_new (
 id INTEGER PRIMARY KEY, version_id INTEGER NOT NULL REFERENCES xueqiu_sentiment_versions(id),
 operation_id TEXT NOT NULL REFERENCES collection_operations(operation_id),
 request_key TEXT NOT NULL UNIQUE, response_id TEXT, resolved_model TEXT,
 status TEXT NOT NULL CHECK(status IN ('running','succeeded','failed','interrupted','cancelled')),
 item_count INTEGER NOT NULL CHECK(item_count BETWEEN 1 AND 48),
 input_tokens INTEGER, output_tokens INTEGER, started_us INTEGER NOT NULL, finished_us INTEGER,
 error_code TEXT, pause_until_us INTEGER, UNIQUE(id,version_id)
);
INSERT INTO xueqiu_sentiment_batches_new
 SELECT id,version_id,operation_id,request_key,response_id,resolved_model,status,item_count,
        input_tokens,output_tokens,started_us,finished_us,error_code,pause_until_us
 FROM xueqiu_sentiment_batches;
DROP TABLE xueqiu_sentiment_batches;
ALTER TABLE xueqiu_sentiment_batches_new RENAME TO xueqiu_sentiment_batches;
CREATE INDEX xq_sentiment_operation ON xueqiu_sentiment_batches(operation_id,id);
CREATE INDEX xq_sentiment_budget ON xueqiu_sentiment_batches(started_us);
