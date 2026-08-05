#!/usr/bin/env python3
"""DuckDB access for the beta-testing report pipeline (stdlib only).

Prefers the `duckdb` Python module when it is installed; otherwise shells out
to `kradle tools duckdb <db> -json -c "<sql>"`, which is a raw DuckDB CLI
passthrough. Either way, `query()` returns a list of dicts.

Conventions:
  * ONE SQL statement per query() call -- the CLI prints one JSON array per
    -c flag, so concatenating statements would break parsing.
  * JSON-typed columns come back as parsed objects from the CLI but as JSON
    *strings* from the Python module; callers normalise with as_json().
"""
import json
import os
import subprocess
import tempfile

try:  # optional fast path; the CLI fallback below needs nothing installed
    import duckdb as _duckdb
except ImportError:
    _duckdb = None


def as_json(v):
    """Normalise a JSON-typed column value to a Python object (or None)."""
    if v is None or isinstance(v, (dict, list)):
        return v
    if isinstance(v, str):
        s = v.strip()
        if not s or s == "null":
            return None
        return json.loads(s)
    return v


def query(db_path, sql):
    """Run one SELECT against db_path, return rows as a list of dicts."""
    if not os.path.exists(db_path):
        raise FileNotFoundError(
            f"DuckDB not found at {db_path} -- run `kradle experiment analyze` first")
    if _duckdb is not None:
        con = _duckdb.connect(db_path, read_only=True)
        try:
            cur = con.execute(sql)
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        finally:
            con.close()
    return _cli_query(db_path, sql)


def _cli_query(db_path, sql):
    """Run the query through the DuckDB CLI, spooling results to a temp file.

    `COPY (query) TO 'file' (FORMAT JSON)` writes one JSON object per line,
    bypassing stdout entirely -- the CLI occasionally interleaves its own
    chatter (update checks, download notices) into stdout, which corrupts an
    inline `-json` stream. KRADLE_SKIP_UPDATE_CHECK silences the worst of it
    anyway."""
    fd, out_path = tempfile.mkstemp(suffix=".ndjson", prefix="kradle-report-")
    os.close(fd)
    env = dict(os.environ, KRADLE_SKIP_UPDATE_CHECK="1")
    try:
        wrapped = (f"COPY ({sql}\n) TO '{out_path.replace(chr(39), chr(39) * 2)}'"
                   f" (FORMAT JSON)")
        proc = subprocess.run(
            ["kradle", "tools", "duckdb", db_path, "-readonly", "-c", wrapped],
            capture_output=True, text=True, env=env)
        if proc.returncode != 0:
            raise RuntimeError(
                f"duckdb query failed (rc={proc.returncode}):\n{sql}\n"
                f"--- stderr ---\n{proc.stderr[-2000:]}\n"
                f"--- stdout ---\n{proc.stdout[-2000:]}")
        with open(out_path) as f:
            return [json.loads(line) for line in f if line.strip()]
    finally:
        os.unlink(out_path)
