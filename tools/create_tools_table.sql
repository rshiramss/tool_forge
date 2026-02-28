CREATE TABLE IF NOT EXISTS tools (
    name STRING PRIMARY KEY,
    description STRING,
    code STRING,
    usage_count INT DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
