# Kradle experiment analytics — schema & conventions (for LLMs)

`kradle experiment analyze <name>` turns a downloaded experiment's logs into a
local **DuckDB** (`experiments/<name>/analysis/kradle.duckdb`) plus an
**Evidence.dev** dashboard (`experiments/<name>/analysis/evidence/`). Everything
is local — your data never leaves your machine.

This is the contract for working with that database. Read it before writing SQL
or adding charts.

## How to query

Run SQL through the CLI (it manages the DuckDB engine for you):

```bash
kradle tools duckdb experiments/<name>/analysis/kradle.duckdb -c "select * from agent_win_rate"
```

`kradle tools duckdb` is a passthrough — any DuckDB CLI args work (`-json`,
`-csv`, `-f file.sql`, etc.). Use `-json` when you want machine-readable output.

## How to add a chart (the edit→view loop)

The dashboard is **BI-as-code**: each chart is a SQL block + a component in a
Markdown page.

1. Add a query at `analysis/evidence/sources/kradle/<name>.sql` — a `select`
   against the views below. It materializes as `kradle.<name>`.
2. In a page (`analysis/evidence/pages/*.md`) add a fenced ` ```sql my_query `
   block selecting from `kradle.<name>`, then a component:
   `<BarChart data={my_query} x=... y=... />` (also `<LineChart>`, `<BigValue>`,
   `<DataTable>`).
3. Re-running `kradle experiment analyze` refreshes the data and your source
   queries but never overwrites pages you've edited.

## Schema

### Tables

**`runs`** — one row per run.
`run_id, version, challenge, status, finished_status, end_state, total_time_ms, total_time_s, end_time, participant_count, winners, losers, winner_ids, participantResults (JSON), aggregatedResults (JSON), customVars (JSON)`

`customVars` holds the final values of variables the challenge stored via `Actions.log_variable(..., store: true)`, as `{globals: {name: value}, participants: {participantId: {name: value}}}` — participant keys are the in-game names, the same key space as the `participants` table's `participant_id` (e.g. `customVars->'$.participants.Gemini'->>'$.max_height'`). NULL on runs predating the field (July 2026) or on `run.json` files downloaded before the CLI preserved it; backfill with `kradle experiment logs <name> --all` (which re-downloads existing files — `analyze`'s auto-download skips them) and re-run `analyze`.

**`participants`** — one row per (run, agent).
`run_id, version, challenge, participant_id, agent, model, winner (bool), score, time_to_success_s`

**`events`** — one row per log entry, all levels. The full per-event payload is
kept as JSON so you can reach anything not surfaced as a column.
`run_id, version, participant_id, level, creation_time, elapsed_ms, observation_id, payload (JSON)`
`level` ∈ `observation | action | external_log | info | init_call | init_response | connection_status_change`.

### Views

- **`actions`** (`level='action'`): `code, chat_message, thoughts, cost_usd, delay_ms, is_noop` — the agent's generated code each turn. ~half are empty-code no-ops.
- **`observations`** (`level='observation'`): `x, y, z, health, hunger, lives, score, winner, event, biome, weather, time_of_day, nearby_players` — per-tick world state.
- **`skill_calls`**: one row per `skills.X(...)` call mined from `actions.code`; `skill, is_aggression`. The spine for behavioral metrics.
- **`agent_win_rate`**: `agent, model, runs, wins, win_rate_pct`.
- **`outcome_distribution`**: `outcome, runs` (end_state when the challenge has one, else terminal status).
- **`skill_usage`**: `agent, model, skill, calls, runs_used`.

Digging into the raw payload, e.g.: `payload->>'$.health'`, `payload->'$.players'`,
`payload->>'$.inventory'`.

## Conventions (important)

- **Evidence `_pct` columns expect a FRACTION.** A column named `*_pct` is
  rendered as a percentage, so feed it `0.825` to show "82.5%". (The `build.sql`
  views keep the human-readable `82.5` for CLI use; the Evidence *source*
  queries divide by 100. Match the side you're editing.)
- **`outcome_distribution` falls back to terminal status** when a challenge
  defines no distinct `end_state` — for such challenges it may be a single bar.
- **Re-running `analyze` is safe**: it rebuilds the DB and refreshes source
  `.sql`, but never clobbers pages you authored.

## Rule of thumb for analysis

**Surface the basics first, then lean into the data.** Always start with the
generic overview — win rate, outcome distribution, run count, durations (the
generated `pages/index.md` already does this). *Then* dig into what's specific
to this experiment.

### Worked examples (from a battle-royale: Gemini 2.5 Flash vs GPT-5.4 nano)

```sql
-- Does striking first predict the win? Build "first attack time" from skill_calls
-- (no dedicated view needed — this is how you turn the spine into a custom metric).
with first_strike as (
  select run_id, participant_id, min(elapsed_ms) as first_attack_ms
  from skill_calls where is_aggression
  group by 1, 2),
ranked as (
  select run_id, participant_id,
         row_number() over (partition by run_id order by first_attack_ms) as rn
  from first_strike)
select round(100.0 * avg(p.winner::int), 1) as first_striker_win_pct
from ranked r join participants p using (run_id, participant_id)
where r.rn = 1;   -- → 85% in that experiment (caveat: confounded with agent identity)

-- Economy of action: real actions vs no-ops, per model
select model,
       count(*) filter (where not is_noop) as real_actions,
       round(avg(is_noop::int), 2) as noop_rate
from actions a join participants p using (run_id, participant_id)
group by 1;

-- Health over time (10s buckets), winner vs loser
select case when p.winner then 'Winner' else 'Loser' end as outcome,
       (floor(o.elapsed_ms/10000)*10)::int as t_sec,
       round(avg(o.health), 2) as avg_health
from observations o join participants p using (run_id, participant_id)
where o.health is not null group by 1, 2 order by 2, 1;
```
