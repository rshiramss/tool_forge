# ToolForge — Plain Overview

> What the system is, what tech it uses, and how the pieces connect. No code.
> Date: 2026-05-21.

---

## What ToolForge does

ToolForge is an agent that **builds its own tools on demand and remembers them**.

When a user asks for something, it first checks whether it already has a tool for that
job. If yes, it runs it. If no, it builds one, tests it, saves it, and runs it. Every new
request that fails the "do I have this?" check makes the system permanently smarter.

---

## Technology stack

| Technology | What it is | Why we use it |
|---|---|---|
| **Python** | Language | Everything is written in Python |
| **CrewAI** | Agent framework | Defines the agents (Planner, Builder, Validator) and the **Flow** — the wiring that decides what runs next |
| **Composio** | Tool/integration platform | Gives agents ready-made access to 500+ apps and APIs, handles all logins/credentials, and provides a **remote sandbox** to safely run new code |
| **Snowflake** | Cloud database | Stores the **tool registry** — every tool ToolForge has ever built — and does the "do I already have this?" semantic search |
| **An LLM** (e.g. OpenAI) | The "brain" | Powers the three agents — the actual thinking/decision-making |

That's the whole stack. Four moving parts: **CrewAI** orchestrates, **Composio** connects
to the outside world, **Snowflake** remembers, an **LLM** thinks.

---

## The three agents

| Agent | Job |
|---|---|
| **Planner** | Reads the user request. Decides: do we already have a tool, or must we build one? |
| **Builder** | Builds a new tool when none exists |
| **Validator** | Tests the new tool to make sure it actually works |

All three are CrewAI agents. All three are powered by the LLM.

---

## How everything connects

```
                          ┌──────────────┐
        user request ───▶ │   PLANNER    │
                          └──────┬───────┘
                                 │  asks: "do we have a tool for this?"
                                 ▼
                          ┌──────────────┐
                          │  SNOWFLAKE   │  ◀── the tool registry
                          │  (registry)  │      (every tool ever built)
                          └──────┬───────┘
                                 │
                  ┌──────────────┴───────────────┐
                  │                              │
            FOUND (cache hit)              NOT FOUND (cache miss)
                  │                              │
                  ▼                              ▼
            run the tool                   ┌──────────────┐
                  │                        │   BUILDER    │
                  │                        └──────┬───────┘
                  │                               │ uses COMPOSIO to
                  │                               │ build the new tool
                  │                               ▼
                  │                        ┌──────────────┐
                  │                        │  VALIDATOR   │
                  │                        └──────┬───────┘
                  │                               │ tests it in the
                  │                               │ COMPOSIO sandbox
                  │                    ┌──────────┴──────────┐
                  │                  FAILS                 PASSES
                  │                    │                     │
                  │                    │ send errors    save tool to
                  │                    │ back to        SNOWFLAKE,
                  │                    └──▶ BUILDER      then run it
                  │                       (try again)        │
                  │                                          │
                  └──────────────────┬───────────────────────┘
                                     ▼
                              result to user
```

### Walking the diagram

1. **User asks** for something.
2. **Planner** queries **Snowflake** — the registry of all tools built so far.
3. **Cache hit** — Snowflake has a matching tool → run it → return result. Done. Fast.
4. **Cache miss** — no matching tool → **Builder** builds one, using **Composio** to
   reach the right app/API.
5. **Validator** runs the new tool in **Composio's remote sandbox** to confirm it works.
6. **If it fails** — the error goes back to the **Builder**, which fixes and retries
   (capped at a few attempts).
7. **If it passes** — the tool is saved into **Snowflake** (so next time it's a cache
   hit) → run it → return result.

---

## Who owns what

| Concern | Owned by |
|---|---|
| Deciding what runs next (the branching, the retry loop) | **CrewAI Flow** |
| The three agents' reasoning | **CrewAI agents + the LLM** |
| Reaching real apps/APIs, handling all credentials | **Composio** |
| Safely running freshly built code | **Composio sandbox (Workbench)** |
| Remembering every tool + finding similar ones | **Snowflake** |

---

## One-line summary

> CrewAI runs the show, Composio talks to the outside world, Snowflake is the long-term
> memory, and an LLM does the thinking — together they make an agent that grows its own
> toolbox.
