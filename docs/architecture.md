# GPTinho — System Architecture

This diagram reflects the implemented system (`src/agent`, `src/mcp_server`, `src/tools`, `src/rag`).
It shows the LLM agent, the MCP server, both data stores, the labelled tool calls and the two
retrieval paths. GitHub renders the diagram directly; to export it as an image for the
deliverable, paste the code block into <https://mermaid.live> and download PNG/SVG.

```mermaid
flowchart TB
    coach(["Coach / analyst"])

    subgraph FE["Frontend (Weeks 13-14)"]
        ui["Simulated Matchday UI<br/>select fixture = simulated date + opponent"]
    end

    subgraph CORE["Core AI — src/agent"]
        agent["Agent loop<br/>local SLM via Ollama<br/>(Qwen3.5-9B / Nemotron)"]
    end

    subgraph MW["Middleware — src/mcp_server (MCP over stdio)"]
        mcp{{"GPTinho MCP server<br/>matchday context fixed at startup"}}
        guard["Guards<br/>read-only DB · SELECT only · 50-row cap · 10 s timeout<br/>date filter: only data BEFORE the simulated date"]
    end

    subgraph TOOLS["Tools — src/tools"]
        t0["get_matchday_context()"]
        t1["get_database_schema()"]
        t2["query_match_database(sql)"]
        t3["search_scouting_reports(query, team)"]
    end

    subgraph DATA["Local data storage"]
        sql[("SQLite — StatsBomb 2015/16 EPL<br/>teams · players · matches · events")]
        vec[("ChromaDB — scouting report chunks<br/>metadata: team, opponent, match_date")]
    end

    coach -- "tactical question" --> ui
    ui -- "question + simulated date + opponent" --> agent
    agent -- "starts server with context (env vars)" --> mcp

    agent -. "1 · list_tools + context injection" .-> mcp
    mcp -.-> t0
    mcp -.-> t1

    agent -- "2a · call_tool: query_match_database" --> mcp
    agent -- "2b · call_tool: search_scouting_reports" --> mcp
    mcp --- guard
    guard --> t2
    guard --> t3

    t2 -- "Path A · Text-to-SQL<br/>date-filtered TEMP views" --> sql
    t3 -- "Path B · semantic search<br/>team pre-filter + date filter" --> vec
    t1 -- "schema + category values" --> sql

    sql -- "rows" --> t2
    vec -- "top-k paragraphs" --> t3
    t2 -- "rows or {error} → agent fixes SQL and retries" --> agent
    t3 -- "paragraphs or {error}" --> agent

    agent -- "3 · synthesised briefing (numbers only from tools)" --> ui
    ui -- "answer" --> coach
```

## Request flow

1. **Context injection.** The agent starts the MCP server as a subprocess, passing the simulated
   date and opponent. Before the first LLM call it lists the tools and calls
   `get_matchday_context` and `get_database_schema`; both go into the system prompt.
2. **Tool calls.** The LLM decides which tools a question needs:
   - **Path A — Text-to-SQL:** `query_match_database(sql)` for statistics. If the SQL fails, the
     error text is returned to the LLM, which corrects it and calls the tool again
     (error-correction loop, max 8 LLM calls per question).
   - **Path B — RAG:** `search_scouting_reports(query, team)` for qualitative insights, always
     pre-filtered on the team so notes about other clubs are never mixed in.
3. **Synthesis.** When the LLM answers without requesting a tool, that text is the final briefing.

## Guarantees enforced by the server (not by the prompt)

| Guarantee | How |
|---|---|
| The agent cannot modify data | SQLite opened with `mode=ro`; only one `SELECT`/`WITH` statement accepted |
| No data from the future | `matches` and `events` are shadowed by TEMP views limited to `match_date < simulated date`; `main.` prefixes are rejected; scouting chunks dated on/after the matchday are dropped. The date is fixed when the server starts and no tool has a date parameter |
| Bounded cost | 50-row cap, 10 s query timeout, max 8 LLM calls |
| Notes about the right team only | ChromaDB metadata pre-filter on `team` |
