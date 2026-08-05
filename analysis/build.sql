-- ============================================================================
-- Kradle experiment  ->  local DuckDB
--
-- Built by `kradle experiment analyze`, which writes an absolute glob of the
-- experiment's downloaded run dirs here. The paths below were made relative
-- to the repository root for publication, so run duckdb from that root (or
-- re-run `kradle experiment analyze` to get the absolute form back).
-- Each run dir holds run.json (result) + logs.json (event stream).
-- ============================================================================

-- ---------------------------------------------------------------------------
-- runs: one row per run (from run.json)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE runs AS
SELECT
    regexp_extract(filename, 'logs/([^/]+)/run\.json', 1)              AS run_id,
    CAST(regexp_extract(filename, 'versions/0*([0-9]+)/', 1) AS INT)   AS version,
    challenge,
    status,
    finishedStatus                                                     AS finished_status,
    endState                                                           AS end_state,
    totalTime                                                          AS total_time_ms,
    CAST(aggregatedResults->>'$.totalTime' AS DOUBLE)                  AS total_time_s,
    TRY_CAST(endTime AS TIMESTAMP)                                     AS end_time,
    CAST(aggregatedResults->>'$.participantCount' AS INT)              AS participant_count,
    CAST(aggregatedResults->>'$.successfulParticipantCount' AS INT)    AS winners,
    CAST(aggregatedResults->>'$.unsuccessfulParticipantCount' AS INT)  AS losers,
    aggregatedResults->'$.successfulParticipantIds'                    AS winner_ids,
    participantResults,                       -- kept as JSON for ad-hoc digging
    aggregatedResults,
    -- Final values of stored custom variables ({globals, participants}), NULL on
    -- runs predating the field or downloaded before the CLI preserved it
    -- (backfill: `kradle experiment logs <name> --all` re-downloads existing
    -- files; analyze's skipExisting auto-download won't refresh them).
    customVars
FROM read_json(
    'experiments/naivity/versions/*/logs/*/run.json',
    filename = true, format = 'auto', maximum_object_size = 200000000,
    columns = {id:'VARCHAR', challenge:'VARCHAR', status:'VARCHAR', finishedStatus:'VARCHAR',
               endState:'VARCHAR', totalTime:'DOUBLE', endTime:'VARCHAR',
               aggregatedResults:'JSON', participantResults:'JSON', customVars:'JSON'});

-- ---------------------------------------------------------------------------
-- participants: one row per (run, participant). participantResults is keyed by
-- dynamic labels (e.g. "Gemini", "Gpt"), so we explode it via map_entries.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE participants AS
SELECT
    r.run_id,
    r.version,
    r.challenge,
    e.key                                            AS participant_id,
    e.value->>'$.agent'                              AS agent,
    regexp_replace(e.value->>'$.agent', '^[^:]+:', '') AS model,   -- drop "team-kradle:" prefix
    CAST(e.value->>'$.winner' AS BOOLEAN)            AS winner,
    TRY_CAST(e.value->>'$.score' AS DOUBLE)          AS score,
    TRY_CAST(e.value->>'$.timeToSuccess' AS DOUBLE)  AS time_to_success_s
FROM runs r,
     UNNEST(map_entries(CAST(r.participantResults AS MAP(VARCHAR, JSON)))) AS t(e);

-- ---------------------------------------------------------------------------
-- events: the raw event stream, every log level. parsedMessage stays JSON so
-- you can reach into anything we didn't surface as a typed column.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE events AS
SELECT
    regexp_extract(filename, 'logs/([^/]+)/logs\.json', 1)           AS run_id,
    CAST(regexp_extract(filename, 'versions/0*([0-9]+)/', 1) AS INT) AS version,
    participantId                                                    AS participant_id,
    level,
    TRY_CAST(creationTime AS TIMESTAMP)                              AS creation_time,
    TRY_CAST(parsedMessage->>'$.elapsedMs' AS BIGINT)                AS elapsed_ms,
    parsedMessage->>'$.observationId'                                AS observation_id,
    parsedMessage                                                    AS payload
FROM read_json(
    'experiments/naivity/versions/*/logs/*/logs.json',
    filename = true, format = 'array', maximum_object_size = 200000000,
    columns = {participantId:'VARCHAR', level:'VARCHAR', creationTime:'VARCHAR', parsedMessage:'JSON'});

-- ---------------------------------------------------------------------------
-- actions: typed view of `action` events (the agent's generated code).
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW actions AS
SELECT
    run_id, version, participant_id, elapsed_ms, observation_id,
    payload->>'$.code'                       AS code,
    payload->>'$.message'                    AS chat_message,
    payload->>'$.thoughts'                   AS thoughts,
    TRY_CAST(payload->>'$.cost'  AS DOUBLE)  AS cost_usd,
    TRY_CAST(payload->>'$.delay' AS BIGINT)  AS delay_ms,
    COALESCE(payload->>'$.code', '') = ''    AS is_noop
FROM events
WHERE level = 'action';

-- ---------------------------------------------------------------------------
-- observations: typed view of `observation` events (per-tick world state).
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW observations AS
SELECT
    run_id, version, participant_id, elapsed_ms, observation_id,
    payload->>'$.event'                       AS event,
    TRY_CAST(payload->>'$.position.x' AS DOUBLE) AS x,
    TRY_CAST(payload->>'$.position.y' AS DOUBLE) AS y,
    TRY_CAST(payload->>'$.position.z' AS DOUBLE) AS z,
    TRY_CAST(payload->>'$.health' AS DOUBLE)  AS health,
    TRY_CAST(payload->>'$.hunger' AS DOUBLE)  AS hunger,
    TRY_CAST(payload->>'$.lives'  AS INTEGER) AS lives,
    TRY_CAST(payload->>'$.score'  AS DOUBLE)  AS score,
    TRY_CAST(payload->>'$.winner' AS BOOLEAN) AS winner,
    payload->>'$.biome'     AS biome,
    payload->>'$.weather'   AS weather,
    payload->>'$.timeOfDay' AS time_of_day,
    len(COALESCE(json_keys(payload, '$.players'), [])) AS nearby_players
FROM events
WHERE level = 'observation';

-- ---------------------------------------------------------------------------
-- skill_calls: every `skills.X(...)` call mined from action code, one row per
-- call. The spine for behavioral metrics (aggression, movement, gathering…).
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW skill_calls AS
SELECT
    a.run_id, a.version, a.participant_id, a.elapsed_ms, a.observation_id,
    skill,
    skill IN ('attackPlayer', 'attackNearest', 'attackEntity') AS is_aggression
FROM actions a,
     UNNEST(regexp_extract_all(COALESCE(a.code, ''), 'skills\.([A-Za-z_]\w+)\s*\(', 1)) AS t(skill)
WHERE NOT a.is_noop;

-- ===========================================================================
-- Starter metric views — the always-on basics. Add your own beside them; see
-- `kradle ai-docs analytics` for the full schema + conventions.
-- ===========================================================================

-- Win rate per agent.
CREATE OR REPLACE VIEW agent_win_rate AS
SELECT
    agent, model,
    count(*)                            AS runs,
    sum(winner::INT)                    AS wins,
    round(100.0 * avg(winner::INT), 1)  AS win_rate_pct
FROM participants
GROUP BY 1, 2
ORDER BY win_rate_pct DESC;

-- Outcome distribution: prefer the challenge's end_state, fall back to the
-- run's terminal status when a challenge defines no distinct end states.
CREATE OR REPLACE VIEW outcome_distribution AS
SELECT COALESCE(end_state, finished_status, status) AS outcome, count(*) AS runs
FROM runs
GROUP BY 1
ORDER BY runs DESC;

-- Skill-call leaderboard per agent.
CREATE OR REPLACE VIEW skill_usage AS
SELECT
    p.agent, p.model, s.skill,
    count(*)                 AS calls,
    count(DISTINCT s.run_id) AS runs_used
FROM skill_calls s
JOIN participants p USING (run_id, participant_id)
GROUP BY 1, 2, 3
ORDER BY calls DESC;
