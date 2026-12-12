# End-to-end trace of one tactical question

Answers the Milestone 1 feedback: *trace one tactical question from match data or scouting notes
through retrieval to an answer, and show how you will verify its accuracy.*

Reproduce it (Ollama running, `qwen3.5:9b` pulled, data generated):

```powershell
python -m src.agent "How does Liverpool build up when pressed high, and which midfielder has the most turnovers under pressure?" --team Liverpool --date 2015-11-01 --save docs/traces/liverpool_build_up_turnovers.json
```

The full machine-readable trace is in [`traces/liverpool_build_up_turnovers.json`](traces/liverpool_build_up_turnovers.json).

## 1. Input

| | |
|---|---|
| Question | How does Liverpool build up when pressed high, and which midfielder has the most turnovers under pressure? |
| Simulated matchday | 2015-11-01 → only the 107 matches played before this date are visible (of 380) |
| Opponent | Liverpool |
| Model | `qwen3.5:9b` via Ollama, thinking off, temperature 0.2 |

## 2. Context injection (MCP server → agent)

Before the first LLM call the agent asks the MCP server for `get_matchday_context` and
`get_database_schema`. The schema includes the exact category spellings and notes such as
*"Losing the ball (turnover) = event_type 'Dispossessed' or 'Miscontrol'"*.

## 3. Retrieval

**Path B — scouting reports (RAG).** The agent called

```
search_scouting_reports(query="build-up play when pressed high", team="Liverpool", n_results=3)
```

Top result (`scouting_liverpool_2015_10_31.pdf`, report dated 2015-10-31, before the matchday):

> *When pressed high, Liverpool center-backs bypass the midfield pivot with direct, long passes to the wings.*

**Path A — match data (Text-to-SQL).** The agent generated and ran

```sql
SELECT p.player_name, COUNT(*) AS turnovers_under_pressure
FROM events e
JOIN players p ON e.player_id = p.player_id
WHERE e.event_type IN ('Dispossessed', 'Miscontrol')
  AND e.under_pressure = 1
  AND p.team_id = (SELECT team_id FROM teams WHERE team_name = 'Liverpool')
GROUP BY p.player_name
ORDER BY turnovers_under_pressure DESC
LIMIT 5
```

Returned rows: Milner 32, Coutinho 27, Benteke 23, Firmino 18, Emre Can 17.

The SQL has **no date filter**, yet the result only covers matches before 2015-11-01: the MCP
server replaced `events` with a date-filtered view. The same SQL over the whole season returns
Milner 90.

## 4. Synthesis (final answer)

> When pressed high, Liverpool bypass their midfield pivot with direct, long passes from
> center-backs to the wings. [...] Regarding turnovers under pressure, James Milner has the most
> turnovers (32), followed by Philippe Coutinho (27) and Christian Benteke (23).

2 tool calls, 2 LLM calls, 25 s on an RTX 4060 laptop GPU.

## 5. Verification

Each step is checked against a reference written by hand, which is what the Golden Dataset stores
for every question:

| Step | Reference | Agent | Check | Verdict |
|---|---|---|---|---|
| Retrieval (RAG) | expected source `scouting_liverpool_2015_10_31.pdf`, paragraph containing "bypass the midfield pivot" | rank 1 = that paragraph | context precision: expected chunk in top-k | ✅ |
| Date safety | only data before 2015-11-01 | report dated 2015-10-31; SQL ran on 107 matches | no future source used | ✅ |
| SQL (EX) | reference SQL below → **Milner 29**, Can 16, Lallana 14 | Milner 32, Coutinho 27, Benteke 23 | execution accuracy: same rows as the reference | ❌ |
| Answer | "Milner, 29 turnovers under pressure" | "Milner, 32" | top player and number match the reference rows | ⚠️ right player, wrong count |

Reference SQL (turnovers by players who played that match in a midfield position):

```sql
SELECT p.player_name, COUNT(*) AS turnovers
FROM events e
JOIN players p ON e.player_id = p.player_id
JOIN teams t ON e.team_id = t.team_id
WHERE t.team_name = 'Liverpool'
  AND e.under_pressure = 1
  AND e.event_type IN ('Dispossessed', 'Miscontrol')
  AND e.position LIKE '%Midfield%'
GROUP BY p.player_name
ORDER BY turnovers DESC
LIMIT 3
```

**What the failed EX check tells us.** The generated SQL runs without errors and the answer sounds
convincing, but it ignored "midfielder" (Coutinho and Benteke are listed; Benteke is a forward).
This is exactly the silent failure mode an execution-accuracy check catches and a text-similarity
metric would not. Over three runs while developing the agent, the model also:

1. counted `'Ball Recovery'` (balls *won*) as turnovers → fixed by adding the turnover definition
   to the schema notes;
2. counted only Liverpool's away matches → fixed by a schema note on filtering `events.team_id`;
3. forgot the date filter → made irrelevant by enforcing the date in the MCP server.

The remaining errors are model errors, which the Golden Dataset evaluation will quantify for
Qwen3.5-9B vs Nemotron, and which fine-tuning targets. The Golden Dataset should also fix one
definition of "midfielder" (the position in that match vs. the player's usual position): the two
give 29 vs. 32 for Milner.
