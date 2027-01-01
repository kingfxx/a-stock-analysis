ALTER TABLE xueqiu_posts ADD COLUMN author_user_id INTEGER
    CHECK(author_user_id IS NULL OR (typeof(author_user_id)='integer' AND author_user_id>0));
ALTER TABLE xueqiu_posts ADD COLUMN link_source_id INTEGER REFERENCES collection_sources(id);
