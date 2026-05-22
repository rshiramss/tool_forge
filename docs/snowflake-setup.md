# ToolForge — Snowflake Database Setup

> Complete start-to-finish guide to creating and structuring the Snowflake database that
> backs the ToolForge tool registry. Follow top to bottom.
> Date: 2026-05-21.

---

## 0. What you are setting up

ToolForge stores every tool it has ever built in a Snowflake table called `tools`. This
table is the **registry** — it is how the system answers "do I already have a tool for
this request?" (semantic search) and how it reuses tools instead of rebuilding them.

This guide creates everything that table needs: a warehouse (compute), a database, a
schema, and the table itself — then verifies it works.

**Important — trial accounts are fine.** ToolForge does **not** use Snowflake Cortex.
Embeddings are generated in Python (OpenAI). Snowflake is used only for the `VECTOR`
column type and the `VECTOR_COSINE_SIMILARITY` search function — both are core SQL,
available on every account including free trials.

---

## 1. Prerequisites

- A Snowflake account (a free trial account works).
- Login credentials with a role that can create warehouses and databases — the
  `ACCOUNTADMIN` role works and exists on every account.

That is all. No Cortex access, no special grants.

---

## 2. Step-by-step

### Step 2.1 — Log into Snowsight

1. Go to `https://app.snowflake.com`.
2. Sign in. You land in **Snowsight**, the Snowflake web UI.

### Step 2.2 — Open a SQL worksheet

1. Left sidebar → **Projects** → **Worksheets**.
2. Click **+** (top right) → **SQL Worksheet**.
3. A blank worksheet opens. This is where you run SQL.

### Step 2.3 — Run the setup script

Paste the **entire** script below into the worksheet. Then click the **▾** next to the
Run button → **Run All** (or select all and press Cmd/Ctrl+Enter).

```sql
-- ===========================================================
-- ToolForge — Snowflake database setup
-- Run as a role that can create warehouses + databases.
-- ===========================================================
USE ROLE ACCOUNTADMIN;

-- ---- 1. Compute warehouse -----------------------------------
-- XSMALL is the cheapest. Auto-suspends after 60s idle so a
-- trial account does not burn credits.
CREATE WAREHOUSE IF NOT EXISTS TOOLFORGE_WH
  WAREHOUSE_SIZE = 'XSMALL'
  AUTO_SUSPEND = 60
  AUTO_RESUME = TRUE
  INITIALLY_SUSPENDED = TRUE;

-- ---- 2. Database and schema ---------------------------------
CREATE DATABASE IF NOT EXISTS TOOLFORGE_DB;
CREATE SCHEMA   IF NOT EXISTS TOOLFORGE_DB.REGISTRY;

-- ---- 3. Set the working context -----------------------------
USE WAREHOUSE TOOLFORGE_WH;
USE DATABASE  TOOLFORGE_DB;
USE SCHEMA    REGISTRY;

-- ---- 4. The registry table ----------------------------------
-- embedding dimension 768 MUST match the embedding model
-- (OpenAI text-embedding-3-small requested with dimensions=768).
CREATE TABLE IF NOT EXISTS tools (
    name         STRING,                 -- unique tool name (logical key)
    description  STRING,                 -- what the tool does; basis for search
    tool_type    STRING,                 -- 'composio' or 'code'
    spec         VARIANT,                -- composio tools: {toolkit, action, arg_mapping}
    code         STRING,                 -- code tools: the Python source
    args_schema  VARIANT,                -- the tool's input schema
    embedding    VECTOR(FLOAT, 768),     -- vector of name + description
    usage_count  INT       DEFAULT 0,    -- times this tool has been reused
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ---- 5. Verify the VECTOR type + vector search work ---------
-- No Cortex involved. Must return 1.000...
SELECT VECTOR_COSINE_SIMILARITY(
  [1,2,3]::VECTOR(FLOAT,3),
  [1,2,3]::VECTOR(FLOAT,3)
) AS check_cosine;

-- ---- 6. Verify the table exists -----------------------------
SHOW TABLES LIKE 'tools' IN SCHEMA TOOLFORGE_DB.REGISTRY;

-- ---- 7. Inspect the table structure -------------------------
DESCRIBE TABLE TOOLFORGE_DB.REGISTRY.tools;
```

---

## 3. The table structure explained

The `tools` table — one row per tool ToolForge has built.

| Column | Type | Holds | Notes |
|---|---|---|---|
| `name` | STRING | Unique tool name, e.g. `weather_lookup` | Logical key — see the note below |
| `description` | STRING | Plain-language description of what the tool does | This text is what gets embedded and searched |
| `tool_type` | STRING | `composio` or `code` | `composio` = wraps a Composio action; `code` = generated Python |
| `spec` | VARIANT | For composio tools: `{toolkit, action, arg_mapping}` | JSON; `NULL` for code tools |
| `code` | STRING | For code tools: the Python source | `NULL` for composio tools |
| `args_schema` | VARIANT | The tool's input parameter schema | JSON |
| `embedding` | VECTOR(FLOAT, 768) | The vector for `name` + `description` | Generated in Python, written into this column |
| `usage_count` | INT | How many times the tool was reused | Starts at 0; incremented on each cache hit |
| `created_at` | TIMESTAMP | When the row was created | Auto-filled |

### Why two `tool_type` values

ToolForge builds tools in two tiers:

- **`composio`** — the tool just wraps an existing Composio action. `spec` holds which
  toolkit/action and how to map arguments. `code` is empty.
- **`code`** — Composio has no action for the job, so the Builder generated Python.
  `code` holds the source. `spec` is empty.

One table, both kinds, distinguished by `tool_type`.

### Note on `name` and uniqueness

Standard Snowflake tables **do not enforce** `PRIMARY KEY` or `UNIQUE` constraints — they
are metadata only. To keep `name` unique, ToolForge's `save_tool` uses a `MERGE`
statement keyed on `name` (insert if new, update if it already exists). That is why the
column above is declared as a plain `STRING` and uniqueness is handled in application
code, not by a database constraint.

### Why `VECTOR(FLOAT, 768)`

- `VECTOR` is Snowflake's type for embeddings.
- `FLOAT` = the element type.
- `768` = the number of dimensions. This must exactly equal the embedding model's output
  size. ToolForge uses OpenAI `text-embedding-3-small` requested with `dimensions=768`.
  **If you ever change the embedding model, you must change this number to match and
  recreate the table.**

---

## 4. Verification — confirm setup succeeded

After **Run All**, check the results pane:

| Check | Expected result |
|---|---|
| Step 5 — `check_cosine` | Returns `1` (cosine similarity of a vector with itself) |
| Step 6 — `SHOW TABLES` | One row, the `tools` table |
| Step 7 — `DESCRIBE TABLE` | Nine rows, one per column, types matching Section 3 |

All three correct → the Snowflake database is fully set up. This is the **Phase 1
database prerequisite** in `build.md`.

---

## 5. Connect ToolForge to this database

The setup script defines these names. Put them in ToolForge's `.env` file:

| `.env` variable | Value | Where to find it |
|---|---|---|
| `SNOWFLAKE_ACCOUNT` | Your account identifier | See below |
| `SNOWFLAKE_USER` | Your Snowflake login username | — |
| `SNOWFLAKE_PASSWORD` | Your Snowflake password | — |
| `SNOWFLAKE_WAREHOUSE` | `TOOLFORGE_WH` | Created by the script |
| `SNOWFLAKE_DATABASE` | `TOOLFORGE_DB` | Created by the script |
| `SNOWFLAKE_SCHEMA` | `REGISTRY` | Created by the script |

### Finding your account identifier

1. In Snowsight, click your account name at the **bottom-left**.
2. Hover the account → **View account details** (or **Copy account identifier**).
3. Use the identifier in the form `ORGNAME-ACCOUNTNAME` (e.g. `myorg-prod1`).

Never commit the `.env` file. It holds your password.

---

## 6. Troubleshooting

| Error | Cause | Fix |
|---|---|---|
| `AI function ..._AI_EMBED_... is not available for trial accounts` | You ran a Cortex embedding function | Expected on trial. ToolForge does not use Cortex — do not run `AI_EMBED` / `EMBED_TEXT`. Use Step 5's `VECTOR_COSINE_SIMILARITY` check instead |
| `Insufficient privileges to operate on account` | Your role cannot create warehouses/databases | Run `USE ROLE ACCOUNTADMIN;` first (already in the script) |
| `Object 'TOOLFORGE_DB.REGISTRY.TOOLS' already exists` | You ran setup twice | Harmless — `CREATE ... IF NOT EXISTS` skips it. To start clean, see Section 7 |
| Python connector: `unknown VECTOR type` | Old connector version | The `VECTOR` type needs `snowflake-connector-python` 3.6 or newer |
| Writing an embedding fails with a binding error | Vector passed as a bind parameter | Snowflake does not allow server-side binding for VECTOR columns. The vector must be written inline in the SQL text as `[...]::VECTOR(FLOAT, 768)` |

---

## 7. Resetting (optional)

To wipe everything and start over, run:

```sql
USE ROLE ACCOUNTADMIN;
DROP DATABASE IF EXISTS TOOLFORGE_DB;
DROP WAREHOUSE IF EXISTS TOOLFORGE_WH;
```

Then re-run the Section 2.3 script.

---

## 8. What is NOT used (and why)

- **Snowflake Cortex** (`AI_EMBED`, `EMBED_TEXT_768`, `AI_COMPLETE`, etc.) — blocked on
  trial accounts, and not needed. Embeddings are generated in Python.
- **Cortex Search Service** — an alternative managed search product. ToolForge uses a
  plain `VECTOR` column instead.
- **`CORTEX_USER` / `CORTEX_EMBED_USER` grants** — only relevant to Cortex; skip them.

Snowflake's job here is narrow and simple: **store tool rows, and rank them by vector
similarity.** Nothing else.
```
