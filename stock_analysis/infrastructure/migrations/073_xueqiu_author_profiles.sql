CREATE TABLE xueqiu_author_profiles (
    user_id INTEGER PRIMARY KEY CHECK(user_id > 0),
    screen_name TEXT NOT NULL CHECK(length(screen_name) BETWEEN 1 AND 128),
    source_id INTEGER NOT NULL REFERENCES collection_sources(id)
);
