-- ToolForge tool registry schema.
--
-- The live table already exists in Snowflake (TOOLFORGE_DB.REGISTRY.TOOLS).
-- This file documents the schema and lets it be recreated if needed.
--
-- embedding dimension 1536 = OpenAI text-embedding-3-small default output size.

CREATE TABLE IF NOT EXISTS tools (
    name         STRING,                 -- unique tool name (logical key)
    description  STRING,                 -- what the tool does; basis for search
    tool_type    STRING,                 -- 'composio' or 'code'
    plan         VARIANT,                -- composio tools: ordered [{toolkit, action, arg_mapping, purpose}] steps
    code         STRING,                 -- code tools: the Python source
    args_schema  VARIANT,                -- the tool's input schema
    embedding    VECTOR(FLOAT, 1536),    -- vector of name + description
    usage_count  INT       DEFAULT 0,    -- times this tool has been reused
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Migration: the column was renamed spec -> plan and now holds an ordered list
-- of Composio action steps. Run this ONCE on a table created before the rename;
-- harmless to skip on a table created fresh from the CREATE TABLE above.
--   ALTER TABLE tools RENAME COLUMN spec TO plan;
