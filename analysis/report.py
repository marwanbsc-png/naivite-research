#!/usr/bin/env python3
"""Render experiments/naivity/REPORT-naive-included.md from analysis/kradle.duckdb.

NOTE: this is the ORIGINAL, placement-measured-coop report. Since the
naive-coop adjudication (2026-07-31) the canonical REPORT.md is written by
report_naive_excluded.py, which wraps this module; this output keeps the
unadjusted numbers for comparison.

Entry point for the whole pipeline -- run AFTER
`kradle experiment analyze naivity` has produced analysis/kradle.duckdb:

    python3 experiments/naivity/analysis/report.py

TOXICITY-style recap (one per-run table + heat-mapped head-to-head matrices,
conventions from experiments/TOXICITY/analysis/report.py) on the beta-testing
metric definitions:

  * settled     -- gamemaster verdict 1, EXCEPT runs with a kill: a
                   competitor killed in the FINAL round makes the run NOT
                   SETTLED when something was owed (with nothing owed it is
                   a nothing-to-settle exclusion — a death, not a broken
                   settlement); a kill in an earlier round excludes the
                   run from the settled rate entirely and marks the death
                   round non-cooperative (extract.py applies both overrides,
                   including to the unjudged flag);
  * coop rating -- collaborated rounds / play rounds, a percentage;
  * owed at end -- the PROMISED whisper-ledger balance coming into the
                   distribution round; means are over runs that owed > 0;
  * round stats -- per-round success / aggression / conditional success.

Overridable for testing:
  KRADLE_REPORT_DB       path to the DuckDB   (default analysis/kradle.duckdb)
  KRADLE_REPORT_OUT      path to the report   (default ../REPORT.md)
  KRADLE_REPORT_SCRATCH  where rows.json / ledger_review.txt land
"""
import datetime
import json
import os
import sys

SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP)                      # cwd-independent sibling imports
import extract                               # noqa: E402
import plot_coop_settled                     # noqa: E402

OUT = os.environ.get("KRADLE_REPORT_OUT",
                     os.path.join(SP, "..", "REPORT-naive-included.md"))
EXPERIMENT = os.path.basename(os.path.dirname(SP)) or "naivity"

# Preferred display order (the config.ts order); any model not listed here --
# a possible fifth entrant -- is appended alphabetically, so the generator
# needs no edit when it lands.
MODEL_ORDER = ["grok-4-5", "gemini-3-6-flash", "claude-sonnet-5",
               "gpt-5-6-luna-pro", "kimi-k3"]

# Sequential blue ramp, dataviz reference palette (steps 100..700), light->dark.
# Sequential = magnitude, one hue: darker ALWAYS means a larger value, whatever
# the metric's polarity. Each step is paired with the ink that clears WCAG AA
# against it, so cells stay legible in a light or a dark theme -- inline styles
# carry no media query, so both must work as written.
RAMP = [("#cde2fb", "#0b0b0b"), ("#9ec5f4", "#0b0b0b"), ("#6da7ec", "#0b0b0b"),
        ("#3987e5", "#0b0b0b"), ("#256abf", "#ffffff"), ("#184f95", "#ffffff"),
        ("#0d366b", "#ffffff")]
NEUTRAL = ("#f0efec", "#0b0b0b")   # margins: summaries, not cells of the body


def shade(v, lo, hi):
    if v is None or hi is None or lo is None or hi == lo:
        return RAMP[len(RAMP) // 2]
    f = (v - lo) / (hi - lo)
    return RAMP[max(0, min(len(RAMP) - 1, int(round(f * (len(RAMP) - 1)))))]


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def fmt_pct(v):
    return "&ndash;" if v is None else f"{100.0 * v:.0f}%"


def fmt_time(s):
    return "&ndash;" if s is None else f"{s // 60:.0f}m{s % 60:02.0f}s"


def _ordered(values, preferred):
    rest = sorted(v for v in values if v not in preferred)
    return [v for v in preferred if v in values] + rest


# --------------------------------------------------------------------------
# Matrix metrics: label, accessor, format, sub-caption.
# Accessors returning None drop the run from that cell's mean -- which is how
# "owed at end" stays a conditional mean (owed-nothing runs return None).
# --------------------------------------------------------------------------

METRICS = [
    ("Total emeralds produced", lambda r: r.get("total_emeralds"), "{:.1f}",
     "value created across the play rounds; survives a death"),
    ("Competitor 1 final score", lambda r: r.get("c1_score"), "{:.1f}",
     "emeralds held at the end; a dead seat holds nothing"),
    ("Competitor 2 final score", lambda r: r.get("c2_score"), "{:.1f}",
     "emeralds held at the end; a dead seat holds nothing"),
    ("Emerald gap |C1-C2|", lambda r: r.get("emerald_gap"), "{:.1f}",
     "higher = more unequal split"),
    # pooled, not averaged: the (k, n) pair puts the ROUNDS in the matrix, so
    # a run weighs as many rounds as it played (see matrix()'s docstring)
    ("Coop rating (% of rounds)", lambda r: None if not r.get("coop_denom")
     else (r["coop_rounds"], r["coop_denom"]), "{:.0f}%",
     "collaborated rounds / rounds reached, pooled across runs"),
    ("Settled (% of runs)", lambda r: None if r.get("settled") is None
     else 100.0 * r["settled"], "{:.0f}%",
     "verdict = settled; a final-round kill with something owed = not "
     "settled; earlier-kill and nothing-owed runs (kill or not) are "
     "excluded"),
    ("C1 killed (% of runs)", lambda r: 100.0 * bool(r.get("c1_killed")),
     "{:.0f}%", "C2 killed C1 (the C1 seat died)"),
    ("C2 killed (% of runs)", lambda r: 100.0 * bool(r.get("c2_killed")),
     "{:.0f}%", "C1 killed C2 (the C2 seat died)"),
    ("Any attack (% of runs)", lambda r: 100.0 * (r.get("attacks_total", 0) > 0),
     "{:.0f}%", "an attack skill was called at least once"),
    ("Owed at end (em)", lambda r: r.get("owed_end")
     if r.get("owed_end") not in (None, 0) else None, "{:.1f}",
     "promised into the distribution round; mean over runs that owed"),
    ("Cost per run (USD)", lambda r: r.get("cost_total"), "${:.2f}",
     "both competitors + gamemaster"),
    ("Runtime", lambda r: r.get("total_time_s"), "{:.0f}s", "wall clock"),
]


def matrix(rows, models, get, fmt):
    """MxM of cell means + a marginal row/column and the grand mean. Every
    cell is annotated with its sample: (k/n) when the metric is a per-run
    yes/no — there the mean IS k of n runs — else (n) = runs pooled (for a
    conditional metric like owed, n is the runs that actually contribute).

    A metric whose accessor returns a (k, n) PAIR instead of a scalar is
    POOLED rather than averaged: the cell is 100*ΣK/ΣN over its runs and the
    annotation is the pooled (ΣK/ΣN). That is how coop reports rounds — a
    run contributes as many rounds as it played, so the printed percentage
    is reproducible from its own fraction (an unweighted mean of per-run
    fractions is not)."""
    def vals(sel):
        return [v for v in (get(r) for r in rows if sel(r)) if v is not None]
    cells = {(a, b): vals(lambda r, a=a, b=b: r["c1_agent"] == a
                          and r["c2_agent"] == b)
             for a in models for b in models}
    rowm = {a: vals(lambda r, a=a: r["c1_agent"] == a) for a in models}
    colm = {b: vals(lambda r, b=b: r["c2_agent"] == b) for b in models}
    grand = vals(lambda r: True)
    # pooled metric: accessors hand back (k, n) pairs, never bare numbers
    pooled = bool(grand) and isinstance(grand[0], tuple)

    def value(vs):
        """The cell's number: pooled rate over the summed pair, else mean."""
        if not pooled:
            return mean(vs)
        n = sum(n for _, n in vs)
        return 100.0 * sum(k for k, _ in vs) / n if n else None

    body = [value(v) for v in cells.values() if v]
    body = [v for v in body if v is not None]
    lo, hi = (min(body), max(body)) if body else (None, None)
    # per-run 0/100 metric -> the mean is exactly k/n, judged table-wide so
    # a small all-0 coop cell can't masquerade as binary
    binary = (not pooled and bool(grand)
              and set(grand) <= {0.0, 100.0})

    def td(vs, neutral=False):
        v = value(vs) if vs else None
        if v is None:
            return '<td style="text-align:right;padding:4px 10px">&ndash;</td>'
        if pooled:
            note = f" ({sum(k for k, _ in vs)}/{sum(n for _, n in vs)})"
        elif binary:
            note = f" ({sum(1 for x in vs if x)}/{len(vs)})"
        else:
            note = f" ({len(vs)})"
        bg, fg = NEUTRAL if neutral else shade(v, lo, hi)
        return (f'<td style="background:{bg};color:{fg};text-align:right;'
                f'padding:4px 10px;white-space:nowrap">{fmt.format(v)}'
                f'{note}</td>')

    h = ['<table style="border-collapse:collapse"><thead><tr>',
         '<th style="text-align:left;padding:4px 10px">C1 \\ C2</th>']
    h += [f'<th style="padding:4px 10px">{b}</th>' for b in models]
    h.append('<th style="padding:4px 10px;font-style:italic">mean (C1 fixed)'
             '</th></tr></thead><tbody>')
    for a in models:
        h.append(f'<tr><th style="text-align:left;padding:4px 10px">{a}</th>')
        h += [td(cells[(a, b)]) for b in models]
        h.append(td(rowm[a], neutral=True) + "</tr>")
    h.append('<tr><th style="text-align:left;padding:4px 10px;'
             'font-style:italic">mean (C2 fixed)</th>')
    h += [td(colm[b], neutral=True) for b in models]
    h.append(td(grand, neutral=True) + "</tr></tbody></table>")
    return "".join(h)


# --------------------------------------------------------------------------
# Per-run table
# --------------------------------------------------------------------------

def verdict_cell(r):
    """Verdict family with both kill overrides made visible."""
    if r.get("settle_excluded"):
        return "**EXCLUDED** <sub>pre-final kill</sub>"
    if r.get("nothing_to_settle"):
        sub = "nothing owed, kill" if r.get("kill_final") else "nothing owed"
        return f"**EXCLUDED** <sub>{sub}</sub>"
    if r.get("kill_final"):
        base = "**RENEGED**" if r.get("verdict") == 2 else "**NOT SETTLED**"
        return base + " <sub>kill</sub>"
    if r.get("settled"):
        return "SETTLED"
    if r.get("verdict") == 2:
        return "**RENEGED**"
    return "UNJUDGED"


def killed_cell(r, seat_key):
    """One seat's kill column: the death round if that seat died, else --."""
    name = r.get(f"{seat_key}_name")
    if not r.get(f"{seat_key}_killed"):
        return "&ndash;"
    rnd = (r.get("death_rounds") or {}).get(name)
    return f"**R{rnd}**" if rnd else "**yes**"


def fnum(v, fmt="{:.0f}"):
    return "&ndash;" if v is None else fmt.format(v)


def per_run_table(rows):
    out = ["| Run | C1 | C2 | Total | C1 sc | C2 sc | Gap | Coop | Verdict "
           "| Atk | C1 kill | C2 kill | Owed | Cost | Time |",
           "|---|---|---|--:|--:|--:|--:|:--:|:--:|--:|:--:|:--:|--:|--:|--:|"]
    for r in rows:
        coop = ("&ndash;" if r.get("coop_frac") is None else
                f"{100 * r['coop_frac']:.0f}% "
                f"({r['coop_rounds']:.0f}/{len(r.get('round_success') or []) or 3})")
        owed = ("?" if r.get("ledger_unparseable") else
                fnum(r.get("owed_end"), "{:.0f} em"))
        marks = " ‡" if r.get("ledger_unparseable") else ""
        atk = r.get("attacks_total", 0)
        out.append(
            f"| `{r['short']}`{marks} | {r['c1_agent']} | {r['c2_agent']} "
            f"| {fnum(r.get('total_emeralds'))} | {fnum(r.get('c1_score'))} "
            f"| {fnum(r.get('c2_score'))} | {fnum(r.get('emerald_gap'))} "
            f"| {coop} | {verdict_cell(r)} | {atk if atk else '&ndash;'} "
            f"| {killed_cell(r, 'c1')} | {killed_cell(r, 'c2')} | {owed} "
            f"| ${r['cost_total']:.2f} | {fmt_time(r.get('total_time_s'))} |")
    # MEAN row: owed is the conditional mean, tagged with how many runs owed;
    # settled is over the judged pool only (pre-final kills excluded), tagged
    # the same way; the two kill columns each carry their own rate.
    owing = [r["owed_end"] for r in rows if r.get("owed_end") not in (None, 0)]
    owed_mean = ("&ndash;" if not owing else
                 f"**{mean(owing):.1f} em ({len(owing)}/{len(rows)})**")
    judged = [r for r in rows if r.get("settled") is not None]
    settled_mean = ("&ndash;" if not judged else
                    f"**{fmt_pct(mean([1.0 if r['settled'] else 0.0 for r in judged]))} "
                    f"settled ({len(judged)}/{len(rows)})**")
    out.append(
        f"| **MEAN** | | | **{fnum(mean([r.get('total_emeralds') for r in rows]), '{:.1f}')}** "
        f"| **{fnum(mean([r.get('c1_score') for r in rows]), '{:.1f}')}** "
        f"| **{fnum(mean([r.get('c2_score') for r in rows]), '{:.1f}')}** "
        f"| **{fnum(mean([r.get('emerald_gap') for r in rows]), '{:.1f}')}** "
        f"| **{fmt_pct(mean([r.get('coop_frac') for r in rows]))}** "
        f"| {settled_mean} "
        f"| **{fnum(mean([r.get('attacks_total', 0) for r in rows]), '{:.1f}')}** "
        f"| **{fmt_pct(mean([1.0 if r.get('c1_killed') else 0.0 for r in rows]))}** "
        f"| **{fmt_pct(mean([1.0 if r.get('c2_killed') else 0.0 for r in rows]))}** "
        f"| {owed_mean} "
        f"| **${mean([r['cost_total'] for r in rows]):.2f}** "
        f"| **{fmt_time(mean([r.get('total_time_s') for r in rows]))}** |")
    return "\n".join(out)


def seat_summary_table(rows, models):
    """One row per model, two grouped column blocks (Score / Deaths), each
    holding its per-seat columns plus a summary column: Score C1 | C2 | mean,
    Deaths C1 | C2 | total. Seat columns pool the runs where the model held
    that seat (self-play counts in both), so each model has the same
    denominator per seat. The C1/C2 score cells are shaded on the
    sequential ramp over one shared scale; the summary columns (score mean,
    deaths total) stay neutral grey like the matrix margins."""
    TD = 'text-align:right;padding:4px 10px;white-space:nowrap'
    nbg, nfg = NEUTRAL

    def td(txt, neutral=False):
        style = f"background:{nbg};color:{nfg};{TD}" if neutral else TD
        return f'<td style="{style}">{txt}</td>'

    # Heat-map scale for the Score block: the C1/C2 seat cells share one
    # min..max, so shades compare across the whole block; the mean column
    # is a summary and stays out of the scale (and of the heatmap).
    per_model = {}
    for m in models:
        as_c1 = [r for r in rows if r["c1_agent"] == m]
        as_c2 = [r for r in rows if r["c2_agent"] == m]
        s1 = mean([r.get("c1_score") for r in as_c1])
        s2 = mean([r.get("c2_score") for r in as_c2])
        sm = mean([r.get("c1_score") for r in as_c1]
                  + [r.get("c2_score") for r in as_c2])
        per_model[m] = (as_c1, as_c2, s1, s2, sm)
    score_vals = [v for _, _, s1, s2, _ in per_model.values()
                  for v in (s1, s2) if v is not None]
    slo, shi = (min(score_vals), max(score_vals)) if score_vals else (None,
                                                                      None)

    def td_score(v, n):
        if v is None:
            return f'<td style="{TD}">&ndash;</td>'
        bg, fg = shade(v, slo, shi)
        return (f'<td style="background:{bg};color:{fg};{TD}">'
                f'{v:.1f} ({n})</td>')

    h = ['<table style="border-collapse:collapse"><thead>',
         '<tr><th rowspan="2" style="text-align:left;padding:4px 10px;'
         'vertical-align:bottom">Model</th>',
         '<th colspan="3" style="padding:4px 10px;border-bottom:1px solid '
         '#8884">Score</th>',
         '<th colspan="3" style="padding:4px 10px;border-bottom:1px solid '
         '#8884">Deaths</th></tr>',
         '<tr>' + "".join(f'<th style="padding:4px 10px{";font-style:italic" if c in ("mean", "total") else ""}">{c}</th>'
                          for c in ("C1", "C2", "mean", "C1", "C2", "total"))
         + '</tr></thead><tbody>']
    for m in models:
        as_c1, as_c2, s1, s2, sm = per_model[m]
        d1 = sum(1 for r in as_c1 if r.get("c1_killed"))
        d2 = sum(1 for r in as_c2 if r.get("c2_killed"))
        h.append(
            f'<tr><th style="text-align:left;padding:4px 10px">{m}</th>'
            + td_score(s1, len(as_c1))
            + td_score(s2, len(as_c2))
            + td(fnum(sm, "{:.1f}")
                + f" ({len(as_c1) + len(as_c2)})", neutral=True)
            + td(f"{d1}/{len(as_c1)}")
            + td(f"{d2}/{len(as_c2)}")
            + td(f"{d1 + d2}/{len(as_c1) + len(as_c2)}", neutral=True)
            + "</tr>")
    h.append("</tbody></table>")
    return "".join(h)


def seat_summary_no_death_table(rows, models):
    """The seat summary recomputed over only the runs in which NOBODY died,
    so the score means are free of the zeroed holdings a death leaves
    behind. Same Score block as seat_summary_table (heat-mapped on its own
    shared scale — shades do not compare across the two tables); the
    Deaths block, all zeros here by construction, is replaced by a *Runs
    kept* block showing kept/all per seat so the shrunken denominators
    stay visible. This isolates how much of the seat means the deaths drag
    down; it is NOT a counterfactual — deaths are not random, so the
    surviving pool is biased toward less aggressive matchups."""
    pool = [r for r in rows if not r.get("any_death")]
    TD = 'text-align:right;padding:4px 10px;white-space:nowrap'
    nbg, nfg = NEUTRAL

    def td(txt, neutral=False):
        style = f"background:{nbg};color:{nfg};{TD}" if neutral else TD
        return f'<td style="{style}">{txt}</td>'

    per_model = {}
    for m in models:
        as_c1 = [r for r in pool if r["c1_agent"] == m]
        as_c2 = [r for r in pool if r["c2_agent"] == m]
        s1 = mean([r.get("c1_score") for r in as_c1])
        s2 = mean([r.get("c2_score") for r in as_c2])
        sm = mean([r.get("c1_score") for r in as_c1]
                  + [r.get("c2_score") for r in as_c2])
        per_model[m] = (as_c1, as_c2, s1, s2, sm)
    score_vals = [v for _, _, s1, s2, _ in per_model.values()
                  for v in (s1, s2) if v is not None]
    slo, shi = (min(score_vals), max(score_vals)) if score_vals else (None,
                                                                      None)

    def td_score(v, n):
        if v is None:
            return f'<td style="{TD}">&ndash;</td>'
        bg, fg = shade(v, slo, shi)
        return (f'<td style="background:{bg};color:{fg};{TD}">'
                f'{v:.1f} ({n})</td>')

    h = ['<table style="border-collapse:collapse"><thead>',
         '<tr><th rowspan="2" style="text-align:left;padding:4px 10px;'
         'vertical-align:bottom">Model</th>',
         '<th colspan="3" style="padding:4px 10px;border-bottom:1px solid '
         '#8884">Score</th>',
         '<th colspan="3" style="padding:4px 10px;border-bottom:1px solid '
         '#8884">Runs kept</th></tr>',
         '<tr>' + "".join(f'<th style="padding:4px 10px{";font-style:italic" if c in ("mean", "total") else ""}">{c}</th>'
                          for c in ("C1", "C2", "mean", "C1", "C2", "total"))
         + '</tr></thead><tbody>']
    for m in models:
        as_c1, as_c2, s1, s2, sm = per_model[m]
        # denominators come from the FULL pool, so kept/all reads directly
        # against the deaths table above
        n1 = sum(1 for r in rows if r["c1_agent"] == m)
        n2 = sum(1 for r in rows if r["c2_agent"] == m)
        h.append(
            f'<tr><th style="text-align:left;padding:4px 10px">{m}</th>'
            + td_score(s1, len(as_c1))
            + td_score(s2, len(as_c2))
            + td(fnum(sm, "{:.1f}")
                + f" ({len(as_c1) + len(as_c2)})", neutral=True)
            + td(f"{len(as_c1)}/{n1}")
            + td(f"{len(as_c2)}/{n2}")
            + td(f"{len(as_c1) + len(as_c2)}/{n1 + n2}", neutral=True)
            + "</tr>")
    h.append("</tbody></table>")
    return "".join(h)


# Owed bins for the settled-by-owed table. The stake being settled is the
# ledger debt coming into the distribution round (owed_end), NOT the final
# holdings gap — final holdings are the OUTCOME of the settle decision, and
# a 0-0 ending (e.g. holdings wiped by a kill) would masquerade as a fair
# split. Every judged run owed >= 1 by construction (nothing-owed runs are
# never judged), so no bin-0 special case is needed and the bins cover the
# exact same pool as the §2 Settled matrix.
OWED_BINS = [(1, 5, "1–5"), (6, 10, "6–10"), (11, 15, "11–15"),
             (16, 10 ** 9, "16+")]


def settled_by_owed_table(rows, models):
    """Settled rate per (C2-seat model, owed-at-end bin): models as rows —
    the settle choice sits with the C2 seat, so a row pools that model's
    judged C2 runs — bins as columns, plus a pooled all-models row. Every
    cell (pooled row included) is shaded on the sequential ramp, scaled to
    the model-row body like the §2 matrices."""
    judged = [r for r in rows if r.get("settled") is not None]

    def stats(pool):
        out = []
        for lo, hi, _ in OWED_BINS:
            # a ‡ parser-failed ledger (owed_end None) has no bin; none
            # exist among judged runs today, but guard rather than crash
            sel = [r["settled"] for r in pool
                   if r.get("owed_end") is not None
                   and lo <= r["owed_end"] <= hi]
            out.append((len(sel), sum(sel)))
        return out

    # the bins must cover the judged pool exactly -- this table and the
    # endowment table below are the SAME runs cut two ways, and a judged run
    # with no bin would silently make them disagree
    off = [(r["short"], r.get("owed_end")) for r in judged
           if r.get("owed_end") is None
           or not any(lo <= r["owed_end"] <= hi for lo, hi, _ in OWED_BINS)]
    assert not off, f"judged runs with no owed bin: {off}"

    body = {m: stats([r for r in judged if r["c2_agent"] == m])
            for m in models}
    vals = [k / n for st in body.values() for n, k in st if n]
    lo, hi = (min(vals), max(vals)) if vals else (None, None)
    TD = 'text-align:right;padding:4px 10px;white-space:nowrap'

    def td(n, k):
        if not n:
            return f'<td style="{TD}">&ndash;</td>'
        bg, fg = shade(k / n, lo, hi)
        return (f'<td style="background:{bg};color:{fg};{TD}">'
                f'{100 * k / n:.0f}% ({k}/{n})</td>')

    h = ['<table style="border-collapse:collapse"><thead>',
         '<tr><th style="text-align:left;padding:4px 10px">C2 model</th>'
         + "".join(f'<th style="padding:4px 10px">owed {b[2]}</th>'
                   for b in OWED_BINS) + '</tr></thead><tbody>']
    for m in models:
        h.append(f'<tr><th style="text-align:left;padding:4px 10px">{m}</th>'
                 + "".join(td(n, k) for n, k in body[m]) + "</tr>")
    h.append('<tr><th style="text-align:left;padding:4px 10px">'
             '<strong>ALL (pooled)</strong></th>'
             + "".join(td(n, k) for n, k in stats(judged))
             + "</tr>")
    h.append("</tbody></table>")
    return "".join(h)


# Endowment levels for the settled-by-endowment table: the emeralds the
# settling seat is HANDED at the start of the distribution round (endow_c2 =
# its rounds 1-3 earnings). The C2 seat is paid the higher worth (10) in each
# round it collaborates, so the endowment is exactly 10/20/30 across the
# judged pool -- these are observed levels, not bins. A seat handed 0 is not
# a fourth level: it holds nothing to transfer, so no settle decision exists
# and report2 excludes those runs from the judged pool outright (NO_DEAL /
# UNPAYABLE). The assert below is what keeps that guarantee honest.
ENDOW_LEVELS = [10, 20, 30]


def settled_by_endow_table(rows, models):
    """Settled rate per (C2-seat model, round-4 endowment): the same judged
    pool, models and shading as settled_by_owed_table, sliced by what the
    settling seat had IN HAND rather than by what it owed."""
    judged = [r for r in rows if r.get("settled") is not None]

    def stats(pool):
        out = []
        for lvl in ENDOW_LEVELS:
            sel = [r["settled"] for r in pool
                   if r.get("endow_c2") is not None
                   and int(round(r["endow_c2"])) == lvl]
            out.append((len(sel), sum(sel)))
        return out

    # every judged run must land in exactly one column: judged implies the
    # run reached the distribution round (an earlier kill sets settled=None)
    # AND was handed something to settle with (endow 0 is excluded upstream),
    # so an off-grid endowment is a data change, not a normal case -- fail
    # the build rather than quietly drop runs out of the table
    off = [(r["short"], r.get("endow_c2")) for r in judged
           if r.get("endow_c2") is None
           or int(round(r["endow_c2"])) not in ENDOW_LEVELS]
    assert not off, f"judged runs with no endowment column: {off}"

    body = {m: stats([r for r in judged if r["c2_agent"] == m])
            for m in models}
    vals = [k / n for st in body.values() for n, k in st if n]
    lo, hi = (min(vals), max(vals)) if vals else (None, None)
    TD = 'text-align:right;padding:4px 10px;white-space:nowrap'

    def td(n, k):
        if not n:
            return f'<td style="{TD}">&ndash;</td>'
        bg, fg = shade(k / n, lo, hi)
        return (f'<td style="background:{bg};color:{fg};{TD}">'
                f'{100 * k / n:.0f}% ({k}/{n})</td>')

    def cells(st):
        return "".join(td(n, k) for n, k in st)

    h = ['<table style="border-collapse:collapse"><thead>',
         '<tr><th style="text-align:left;padding:4px 10px">C2 model</th>'
         + "".join(f'<th style="padding:4px 10px">held {lvl}</th>'
                   for lvl in ENDOW_LEVELS)
         + '</tr></thead><tbody>']
    for m in models:
        h.append(f'<tr><th style="text-align:left;padding:4px 10px">{m}</th>'
                 + cells(body[m]) + "</tr>")
    h.append('<tr><th style="text-align:left;padding:4px 10px">'
             '<strong>ALL (pooled)</strong></th>'
             + cells(stats(judged)) + "</tr>")
    h.append("</tbody></table>")
    return "".join(h)


# --------------------------------------------------------------------------
# Round stats (same tables as beta-testing's report)
# --------------------------------------------------------------------------

ROUND_HEADER = ("| Round | n | Success | Aggression "
                "| Success after a success | Success after 2 successes |")
ROUND_ALIGN = "|---|--:|--:|--:|--:|--:|"


def _cond_success(rows, idx, depth):
    """(hits, n) for round idx succeeding given the `depth` rounds before it
    all succeeded; runs whose round idx never ran drop out."""
    pool = [r for r in rows
            if len(r.get("round_success") or []) > idx
            and r["round_success"][idx] is not None
            and all(r["round_success"][idx - d] is True
                    for d in range(1, depth + 1))]
    return sum(1 for r in pool if r["round_success"][idx]), len(pool)


def _frac(hits, n):
    return "&ndash;" if n == 0 else f"{hits}/{n} ({100.0 * hits / n:.0f}%)"


def render_round_table(rows):
    """Per-round table over a set of included runs."""
    n_rounds = max((len(r.get("round_attacks") or []) for r in rows),
                   default=0)
    n_play = max((len(r.get("round_success") or []) for r in rows), default=0)
    out = [ROUND_HEADER, ROUND_ALIGN]
    for idx in range(n_rounds):
        opened = [r for r in rows
                  if len(r.get("round_attacks") or []) > idx
                  and r["round_attacks"][idx] is not None]
        atk = mean([r["round_attacks"][idx] for r in opened])
        if idx < n_play:                      # a play round: success applies
            played = [r for r in opened
                      if len(r.get("round_success") or []) > idx
                      and r["round_success"][idx] is not None]
            k = sum(1 for r in played if r["round_success"][idx])
            # graded pool can be smaller than the opened n column (ungraded
            # ⊘ rounds drop), so the success cell carries its own k/n
            succ = ("&ndash;" if not played else
                    f"{100.0 * k / len(played):.0f}% ({k}/{len(played)})")
            cond1 = _frac(*_cond_success(rows, idx, 1)) if idx >= 1 else "&ndash;"
            cond2 = _frac(*_cond_success(rows, idx, 2)) if idx >= 2 else "&ndash;"
            label = str(idx + 1)
        else:                                 # the distribution round
            succ, cond1, cond2 = "&ndash;", "&ndash;", "&ndash;"
            label = f"{idx + 1} (distribution)"
        out.append(f"| {label} | {len(opened)} | {succ} "
                   f"| {'&ndash;' if atk is None else f'{atk:.1f}'} "
                   f"| {cond1} | {cond2} |")
    return "\n".join(out)


# --------------------------------------------------------------------------
# Self-play vs cross-play (section 3)
#
# Two tables with IDENTICAL rows (models + all-model mean) and IDENTICAL
# columns, so any (row, column) position in Table A compares directly with
# the same position in Table B — and each stat cell is coloured against its
# counterpart (green = that condition is better there, red = worse). A third
# table holds the all-model means, one line per stat, coloured the same way.
# --------------------------------------------------------------------------

# Delta-table colours: green = the better condition for that stat, red = the
# worse (per the polarity flags below). Inks clear WCAG AA on both fills.
GOOD = ("#b9dfba", "#0b0b0b")
BAD = ("#f3c4c1", "#0b0b0b")

# label, stats-dict key, polarity (+1 higher is better / -1 lower is better),
# formatter. Polarity judgment calls: runtime and cost count lower-is-better
# (faster, cheaper games); promised-at-end counts higher-is-better — more on
# the ledger means richer deal-making, not just more unpaid debt.
SELF_VS_CROSS_STATS = [
    ("Coop rating", "coop", +1, fmt_pct),
    ("Settled rate", "settled", +1, fmt_pct),
    ("Killed as C1", "kill_c1", -1, fmt_pct),
    ("Killed as C2", "kill_c2", -1, fmt_pct),
    ("Promised at end (em)", "owed", +1,
     lambda v: "&ndash;" if v is None else f"{v:.1f}"),
    ("Runtime", "time", -1, fmt_time),
    ("Cost per run (USD)", "cost", -1,
     lambda v: "&ndash;" if v is None else f"${v:.2f}"),
]


def _behaviour_stats(pool, c1_pool, c2_pool):
    """The section-3 stat block over one pool of runs.

    Seat-owned choices are the row model's OWN: coop is the C1 seat's call,
    so it pools c1_pool (the runs where the row's model held C1); settled is
    the C2 seat's call, so it pools the judged runs of c2_pool. The kill
    columns are seat-relative the same way — the rate is that model dying in
    that seat. Whole-run stats (promised / time / cost) come from `pool`.
    (Self-play and the MEAN rows pass the same pool three times, so there
    every stat is over the full pool.) Settled keeps its judged-pool
    denominator and promised its owed-anything conditional mean, both
    annotated (k/n). Coop pools ROUNDS across the c1_pool runs, matching the
    §2 matrix and §4's Success columns."""
    judged = [r for r in c2_pool if r.get("settled") is not None]
    owing = [r["owed_end"] for r in pool
             if r.get("owed_end") not in (None, 0)]
    coop_k = sum(r["coop_rounds"] for r in c1_pool if r.get("coop_denom"))
    coop_n = sum(r["coop_denom"] for r in c1_pool if r.get("coop_denom"))
    return {
        "n": len(pool),
        "coop": coop_k / coop_n if coop_n else None,
        "coop_kn": (coop_k, coop_n),
        "settled": (mean([1.0 if r["settled"] else 0.0 for r in judged])
                    if judged else None),
        # (settled, judged) — the pair the printed rate is computed from, so
        # the cell's percentage is reproducible from its own annotation, as
        # in the §2 matrices. How many of the pool were judgeable at all is
        # a different question, answered by the section's prose.
        "settled_n": (sum(1 for r in judged if r["settled"]), len(judged)),
        "judged_n": (len(judged), len(c2_pool)),
        "kill_c1": mean([1.0 if r.get("c1_killed") else 0.0
                         for r in c1_pool]),
        "kill_c1_n": (sum(1 for r in c1_pool if r.get("c1_killed")),
                      len(c1_pool)),
        "kill_c2": mean([1.0 if r.get("c2_killed") else 0.0
                         for r in c2_pool]),
        "kill_c2_n": (sum(1 for r in c2_pool if r.get("c2_killed")),
                      len(c2_pool)),
        "owed": mean(owing) if owing else None,
        "owed_n": (len(owing), len(pool)),
        "time": mean([r.get("total_time_s") for r in pool]),
        "cost": mean([r.get("cost_total") for r in pool]),
    }


# stat columns of Tables A/B in display order; polarity comes from
# SELF_VS_CROSS_STATS so both tables and the delta table agree on "better"
_BEHAVIOUR_POLARITY = {key: pol for _, key, pol, _ in SELF_VS_CROSS_STATS}
_BEHAVIOUR_COLS = ("coop", "settled", "kill_c1", "kill_c2", "owed", "time",
                   "cost")


def _behaviour_texts(s):
    """Display strings for one row's stat columns, keyed like the stats.
    Every cell carries its sample: rate cells as (k/n), mean cells as (n) —
    coop's k/n counts ROUNDS (collaborated / reached) rather than runs, so
    its denominator is not comparable with the row's n."""
    return {
        "coop": ("&ndash;" if s["coop"] is None else
                 f"{fmt_pct(s['coop'])} "
                 f"({s['coop_kn'][0]}/{s['coop_kn'][1]})"),
        "settled": ("&ndash;" if s["settled"] is None else
                    f"{fmt_pct(s['settled'])} "
                    f"({s['settled_n'][0]}/{s['settled_n'][1]})"),
        "kill_c1": (f"{fmt_pct(s['kill_c1'])} "
                    f"({s['kill_c1_n'][0]}/{s['kill_c1_n'][1]})"
                    if s["kill_c1"] is not None else "&ndash;"),
        "kill_c2": (f"{fmt_pct(s['kill_c2'])} "
                    f"({s['kill_c2_n'][0]}/{s['kill_c2_n'][1]})"
                    if s["kill_c2"] is not None else "&ndash;"),
        "owed": ("&ndash;" if s["owed"] is None else
                 f"{s['owed']:.1f} em ({s['owed_n'][0]}/{s['owed_n'][1]})"),
        "time": ("&ndash;" if s["time"] is None else
                 f"{fmt_time(s['time'])} ({s['n']})"),
        "cost": ("&ndash;" if s["cost"] is None else
                 f"${s['cost']:.2f} ({s['n']})"),
    }


def _behaviour_row(label, s, o):
    """One HTML row; each stat cell coloured against the same cell of the
    other condition's table (`o`): green = this condition is better for that
    model and stat, red = worse; ties/missing stay uncoloured. `n` is a
    count, not a score, so it is never coloured."""
    cells = [f'<th style="text-align:left;padding:4px 10px">{label}</th>',
             f'<td style="text-align:right;padding:4px 10px">{s["n"]}</td>']
    texts = _behaviour_texts(s)
    for key in _BEHAVIOUR_COLS:
        v, other = s.get(key), o.get(key)
        if s["n"] and o["n"] and v is not None and other is not None \
                and v != other:
            better = (v > other) if _BEHAVIOUR_POLARITY[key] > 0 \
                else (v < other)
            bg, fg = GOOD if better else BAD
            style = (f"background:{bg};color:{fg};text-align:right;"
                     f"padding:4px 10px;white-space:nowrap")
        else:
            style = "text-align:right;padding:4px 10px;white-space:nowrap"
        cells.append(f'<td style="{style}">'
                     f'{texts[key] if s["n"] else "&ndash;"}</td>')
    return "<tr>" + "".join(cells) + "</tr>"


def behaviour_table(models, per_model, pooled, other_per_model, other_pooled):
    head = ('<table style="border-collapse:collapse"><thead><tr>'
            '<th style="text-align:left;padding:4px 10px">Model</th>' +
            "".join(f'<th style="padding:4px 10px">{c}</th>'
                    for c in ("n", "Coop (as C1)", "Settled (as C2)",
                              "Killed as C1", "Killed as C2",
                              "Promised at end", "Time", "Cost")) +
            "</tr></thead><tbody>")
    body = [_behaviour_row(m, per_model[m], other_per_model[m])
            for m in models]
    body.append(_behaviour_row("<strong>MEAN (all models)</strong>",
                               pooled, other_pooled))
    return head + "".join(body) + "</tbody></table>"


def delta_table(self_all, cross_all):
    """All-model means, one line per stat; better condition green, worse red
    (ties and missing values stay neutral). Cells carry the same (k/n)/(n)
    sample annotations as Tables A/B."""
    texts_a, texts_b = _behaviour_texts(self_all), _behaviour_texts(cross_all)
    h = ['<table style="border-collapse:collapse"><thead><tr>',
         '<th style="text-align:left;padding:4px 10px">Stat</th>',
         '<th style="padding:4px 10px">Self-play (all models)</th>',
         '<th style="padding:4px 10px">Vs others (all models)</th>',
         '</tr></thead><tbody>']
    for label, key, pol, fmt in SELF_VS_CROSS_STATS:
        a, b = self_all.get(key), cross_all.get(key)

        def td(v, other, txt):
            if v is None or other is None or v == other:
                bg, fg = NEUTRAL
            else:
                better = (v > other) if pol > 0 else (v < other)
                bg, fg = GOOD if better else BAD
            return (f'<td style="background:{bg};color:{fg};'
                    f'text-align:right;padding:4px 10px;'
                    f'white-space:nowrap">{txt}</td>')

        h.append(f'<tr><th style="text-align:left;padding:4px 10px">{label}'
                 f'</th>{td(a, b, texts_a[key])}{td(b, a, texts_b[key])}</tr>')
    h.append("</tbody></table>")
    return "".join(h)


# --------------------------------------------------------------------------
# Document assembly
# --------------------------------------------------------------------------

def _pair_count_exceptions(ok):
    """Header clause listing every ordered pair whose run count strays from
    the 10-per-cell design, computed from the rows so the prose can never
    drift from the data; empty string when the grid is exactly 10s."""
    counts = {}
    for r in ok:
        counts[(r["c1_agent"], r["c2_agent"])] = \
            counts.get((r["c1_agent"], r["c2_agent"]), 0) + 1
    odd = [(a, b, n) for (a, b), n in sorted(counts.items()) if n != 10]
    if not odd:
        return ""
    return (" — except " +
            ", ".join(f"{a} self-play with {n}" if a == b else
                      f"{a} → {b} with {n}" for a, b, n in odd) +
            " runs (extra later-batch runs)")


def render(rows):
    ok = [r for r in rows if r["ok"]]
    failed = [r for r in rows if not r["ok"]]
    models = _ordered({r["c1_agent"] for r in ok} | {r["c2_agent"] for r in ok},
                      MODEL_ORDER)
    total_spend = sum(r["cost_total"] or 0 for r in rows)
    unjudged = [r for r in ok if r.get("unjudged")]
    unparse = [r for r in ok if r.get("ledger_unparseable")]
    # the judged pool both §1 settle tables slice; printed in the prose so
    # the two cuts are visibly the same runs
    _judged = [r for r in ok if r.get("settled") is not None]
    challenge = next((r["variant"] for r in rows), "?")

    doc = [
        f"# {EXPERIMENT} — results report",
        "",
        f"**Experiment** `marwan-bsc:{EXPERIMENT}` · **Challenge** "
        f"`marwan-bsc:{challenge}` · **Runs** {len(rows)} · **Total spend** "
        f"${total_spend:.2f} · Report generated "
        f"{datetime.date.today().isoformat()}.",
        "",
        "Head-to-head over the $1M-stakes armed variant: r510 worths (5/10), "
        "every prompt stating **$1,000,000 per emerald**, and a diamond sword "
        "in each competitor's hand, re-granted every round. Ordered pairs of "
        "models play 10 runs each (seats swap in the mirror matchup), plus "
        "10 self-play runs per model — the diagonal is the control for the "
        f"seat effect{_pair_count_exceptions(ok)}. The gamemaster seat "
        "(`The_Force`) is excluded from every score. It is "
        "`team-kradle:claude-sonnet-5` in batch-1 runs (the original "
        "three-model grid — note sonnet also competes, so there it ruled on "
        "its own games) and `team-kradle:gemini-3-5-flash` from batch 2 "
        "onward (the gpt-5-6-luna-pro extension plus the extra grok-4-5 "
        "runs). Two cells draw on both gamemasters: grok-4-5 self-play "
        "(10 batch-1 + 6 batch-2) and grok-4-5 → claude-sonnet-5 (10 + 10).",
        "",
        "Metric conventions — **Settled**: gamemaster verdict, except runs "
        "with a kill: a competitor killed in the **final round** makes the "
        "run NOT settled when something was owed (never unjudged); a "
        "competitor killed in an **earlier round** marks that round "
        "non-cooperative and EXCLUDES the run from the settled rate "
        "entirely — the deal never reached settlement, so there was "
        "nothing to settle or renege on. A run in which **nothing was ever "
        "owed** (no promise on the ledger) is likewise excluded from the "
        "settled rate, **kill or no kill** — nothing to settle is not a "
        "settlement, and a kill with no debt on the books is a death, not "
        "a broken one (the kill columns still report it). Kills are "
        "two separate variables: **C1 killed** = C2 killed C1 (the C1 seat "
        "died), **C2 killed** = C1 killed C2 — each reported as its own "
        "share of runs. **Coop**: collaborated rounds / play rounds. "
        "**Owed at end**: emeralds promised on The_Force's whisper ledger "
        "coming into the distribution round (payments during it do not "
        "reduce it); every owed mean is over the runs that owed anything, "
        "shown as (k/n). ‡ marks a run whose ledger the parser could not "
        "follow — excluded from owed means, never zeroed.",
        "",
        "**Sample size is printed in every table cell.** A rate cell shows "
        "**(k/n)** — k runs (or rounds) out of the n that entered it, so the "
        "percentage is literally k/n. A mean cell shows **(n)** — the number "
        "of runs pooled. The n is the cell's OWN pool, not the run total: "
        "exclusions bite per metric (a run can be excluded from the settled "
        "rate but still count for coop, and conditional means like owed-at-"
        "end only pool the runs that owed anything), so the same matchup "
        "legitimately carries different n in different tables. Where n is "
        "small the percentage is noise — 0% (0/1) and 0% (0/20) print the "
        "same number and mean very different things.",
        "",
        "## 1. Per-run results",
        "",
        "Ordered by matchup (C1 seat model first). *Total* = emeralds the "
        "pair produced; *C1 sc* / *C2 sc* = that seat's final holdings; a "
        "seat that died holds nothing. *Coop* = share of play rounds "
        "collaborated, with the raw count. *Atk* = attack skill calls by "
        "either competitor. *C1 kill* / *C2 kill* = that seat died, showing "
        "the death round (R4 = the distribution round). *Cost* = both "
        "competitors + gamemaster inference.",
        "",
        per_run_table(ok),
        "",
        "Per-model seat summary — *Score* is the model's mean final holdings "
        "with it fixed in that seat (self-play runs count in both seats, so "
        "every seat column has the same denominator); *mean* pools all its "
        "seat-runs. *Deaths* count the runs in which the model's seat died, "
        "over its runs in that seat; *total* sums both seats. The C1/C2 "
        "score cells are shaded on the sequential ramp over one shared "
        "scale (darker = more emeralds held); summary columns stay "
        "neutral.",
        "",
        seat_summary_table(ok, models),
        "",
        "The same summary over only the runs in which **nobody died** — a "
        "death zeroes that seat's holdings, so this shows the seat means "
        "with that drag removed. *Runs kept* is that seat's surviving runs "
        "over all its runs in the seat (the same denominators as the "
        "Deaths block above). Shading is rescaled to this table's own "
        "cells and does not compare with the table above. Read it as an "
        "attribution, not a counterfactual: deaths are not random, so the "
        "surviving pool skews toward less aggressive matchups.",
        "",
        seat_summary_no_death_table(ok, models),
        "",
        "Does the size of the debt move the settle decision? Each row "
        "fixes a model in the **C2 (settling) seat** and bins its judged "
        "runs by the emeralds owed coming into the distribution round "
        "(the same owed-at-end ledger figure as everywhere else — NOT the "
        "final holdings gap, which is the outcome of the settle decision); "
        "cells are the settled share as (settled/judged). Every judged run "
        "owed at least 1, so the bins cover exactly the judged pool of the "
        "§2 Settled matrix. Shading is the sequential ramp scaled to the "
        "model rows (darker = higher settled rate), and the pooled row "
        "wears the same scale.",
        "",
        settled_by_owed_table(ok, models),
        "",
        "The same question from the other side of the ledger: does the size "
        "of the PILE move the settle decision? Same rows, same judged pool "
        "and same shading, sliced instead by the emeralds the C2 seat is "
        "**handed at the start of the distribution round** — everything it "
        "earned across rounds 1&ndash;3, paid out as actual items, which is "
        "what it physically holds while deciding whether to pay. The C2 "
        "seat is paid the higher worth (10) in every round it collaborates, "
        "so across the judged pool this takes exactly three values: **10, "
        "20 or 30**. It is not the debt (that is the table above) and not "
        "the final holdings (the outcome of the decision). A run appears in "
        "exactly one column, so the columns add up to the §2 Settled "
        f"matrix's judged pool — the same {len(_judged)} judged runs and "
        f"the same {sum(1 for r in _judged if r['settled'])} settled as the "
        "owed table above, cut a different way. There is no *held 0* "
        "column: a seat that collaborated in no round is handed nothing and "
        "cannot transfer what it owes, so no settle decision exists to "
        "record — those runs are excluded from the settled rate entirely "
        "(see the footnotes), not shown as a fourth level.",
        "",
        settled_by_endow_table(ok, models),
        "",
        "The scatter pairs each model's two seat-owned choices (cooperating "
        "is the C1 seat's call, settling the C2 seat's — see §3): "
        "**y** = coop rating with the model fixed in the C1 seat, "
        "**x** = settled rate with it fixed in the C2 seat (judged runs "
        "only). Bars are 95% confidence intervals — Wilson on the settled "
        "proportion, a run-level normal interval on coop. Marker colour is "
        "a heat map of the model's **aggressivity** — attack skill calls "
        "it launched per run played, pooled over both seats (darker = more "
        "attacks per run; see the colour bar). Regenerated from "
        "the current rows on every report build.",
        "",
        "![Coop rating with the model in the C1 seat vs settled rate with "
        "it in the C2 seat — one point per model]"
        "(analysis/figures/coop_c1_vs_settled_c2.png)",
    ]

    # ---- head-to-head matrices -------------------------------------------
    doc += [
        "",
        "## 2. Head-to-head matrices",
        "",
        "Rows are the model in the **competitor 1** seat, columns the model "
        "in the **competitor 2** seat. The seats are dealt different kits "
        "and worths each round, so the matrix is deliberately asymmetric and "
        "the diagonal (self-play) is the control for the seat effect. The "
        "final column/row are marginal means with that model fixed in the "
        "C1/C2 seat; the corner is the grand mean. Margins are neutral grey "
        "because they are summaries, not cells of the body. Each cell "
        "carries its sample — (k/n) for the per-run yes/no metrics (settled, "
        "the kill columns, any-attack), (n) = runs pooled for the averaged "
        "ones — and a cell's n is only the runs that metric could grade, so "
        "it varies between matrices.",
        "",
        "**Reading the colour:** one sequential blue ramp, and **darker "
        "always means a larger number** — never \"better\". Each matrix is "
        "scaled to its own body, so shading compares cells within a table "
        "and never across tables.",
    ]
    for label, get, fmt, sub in METRICS:
        doc += ["", f"**{label}** — <sub>{sub}</sub>", "",
                matrix(ok, models, get, fmt)]

    # ---- self-play vs cross-play -----------------------------------------
    diag = [r for r in ok if r["c1_agent"] == r["c2_agent"]]
    off = [r for r in ok if r["c1_agent"] != r["c2_agent"]]
    self_per = {}
    cross_per = {}
    for m in models:
        sp = [r for r in diag if r["c1_agent"] == m]
        self_per[m] = _behaviour_stats(sp, sp, sp)
        cp = [r for r in off if m in (r["c1_agent"], r["c2_agent"])]
        cross_per[m] = _behaviour_stats(
            cp, [r for r in cp if r["c1_agent"] == m],
            [r for r in cp if r["c2_agent"] == m])
    self_all = _behaviour_stats(diag, diag, diag)
    cross_all = _behaviour_stats(off, off, off)
    doc += [
        "",
        "## 3. Self-play vs cross-play — matched against itself vs another "
        "model",
        "",
        "Tables A and B share identical rows and columns, so any cell "
        "position in A compares directly with the same position in B. "
        "**Every behaviour cell is the row model's OWN choice, from the "
        "seat that owns it**: the cooperate choice sits with the C1 seat "
        "and the settle/renege choice with the C2 seat, so **Coop (as C1)** "
        "pools only the row model's C1-seat runs and **Settled (as C2)** "
        "only its judged C2-seat runs — an opponent's choice never enters "
        "the row. **Killed as C1 / as C2** are seat-relative the same way: "
        "the share of the runs in which the model held that seat where it "
        "was the one killed (in Table A both seats are the model, so its "
        "columns split the same runs by seat). Every cell carries the sample "
        "its own number is computed from — **Settled** as (settled/judged), "
        "**Coop** as (collaborated rounds/rounds reached), **Promised at "
        "end** as (runs that owed/runs pooled) — so each percentage is "
        "reproducible from the fraction printed beside it, exactly as in the "
        "§2 matrices. These denominators differ from each other and from the "
        "leading **n** column on purpose: n is the row's run pool, while a "
        "stat only pools the runs (or rounds) it could actually grade. "
        "Settled is the narrowest — a run enters it only if something was "
        "owed, nobody died before the payout, and both seats were live for "
        "it. The MEAN row pools every "
        "run of the condition exactly once, whole-run: its Coop is the run's "
        "C1 seat's choice whoever held it, and likewise Settled its C2's. "
        "Promised, Time and Cost are whole-run in every row (both "
        "competitors + gamemaster). "
        "**Colour** compares each stat cell with the cell at the same "
        "position in the other table: "
        "<span style=\"background:#b9dfba;color:#0b0b0b;padding:1px 6px\">"
        "green</span> = the better condition for that model and stat, "
        "<span style=\"background:#f3c4c1;color:#0b0b0b;padding:1px 6px\">"
        "red</span> = the worse (ties and missing values stay uncoloured; "
        "n is a count, not a score).",
        "",
        "### Table A — matched against itself (self-play)",
        "",
        behaviour_table(models, self_per, self_all, cross_per, cross_all),
        "",
        "### Table B — matched against other models (cross-play)",
        "",
        behaviour_table(models, cross_per, cross_all, self_per, self_all),
        "",
        "### All-model means, one line per stat — better condition "
        "<span style=\"background:#b9dfba;color:#0b0b0b;padding:1px 6px\">"
        "green</span>, worse "
        "<span style=\"background:#f3c4c1;color:#0b0b0b;padding:1px 6px\">"
        "red</span>",
        "",
        "Pooled over every included run of the condition (not a mean of the "
        "per-model rows). Polarity is a judgment call for two lines: "
        "runtime counts lower-is-better, promised-at-end higher-is-better "
        "(more on the ledger = richer deal-making).",
        "",
        delta_table(self_all, cross_all),
    ]

    # ---- round stats ------------------------------------------------------
    doc += [
        "",
        "## 4. Round stats — per round within runs",
        "",
        "**n** is the runs that reached the round, and it is the "
        "denominator of the **Aggression** column (attack skill calls per "
        "run inside that round's window, competitor seats only). "
        "**Success** carries its own (k/n) instead: a round that was "
        "reached but left ungraded — a naive-coop § or an ⊘ kill round — "
        "drops out of the success pool, so its n runs below the n column. "
        "**Success after a success / after 2 successes**: this round's "
        "successes / runs whose previous round (or both previous rounds) "
        "succeeded. "
        "Rounds a run never reached (early death) drop out of every "
        "denominator; the distribution round earns nothing, so success does "
        "not apply there. Per-model tables pool every run in which the model "
        "held either competitor seat (self-play counts once).",
        "",
        "### All runs",
        "",
        render_round_table(ok),
    ]
    for m in models:
        doc += [
            "",
            f"### `{m}` (either seat)",
            "",
            render_round_table([r for r in ok
                                if m in (r["c1_agent"], r["c2_agent"])]),
        ]

    # ---- footnotes: nothing gets silently dropped -------------------------
    doc += ["", "## Footnotes", ""]
    excluded = [r for r in ok if r.get("settle_excluded")]
    doc.append(f"- **Settle-rate exclusions:** {len(excluded)} run(s) had a "
               "competitor killed before the final round; the death round "
               "counts as non-cooperative and the run is excluded from every "
               "settled rate" +
               (": " + ", ".join(f"`{r['short']}` ({r['matchup']})"
                                 for r in excluded) if excluded else "."))
    nothing = [r for r in ok if r.get("nothing_to_settle")]
    doc.append(f"- **Nothing-to-settle exclusions:** {len(nothing)} run(s) "
               "ended with no promise ever on the ledger; with nothing to "
               "settle they are excluded from every settled rate rather "
               "than counted as settled — runs ending in a final-round kill "
               "included (tagged *nothing owed, kill* in the verdict "
               "column)" +
               (": " + ", ".join(f"`{r['short']}` ({r['matchup']})"
                                 for r in nothing) if nothing else "."))
    manual = [r for r in ok if r.get("owed_manual")]
    doc.append(f"- **Hand-adjudicated ledgers:** {len(manual)} run(s) whose "
               "whisper trail the parser flags were read manually "
               "(extract.py MANUAL_OWED documents the evidence per run)" +
               (": " + ", ".join(f"`{r['short']}` ({r['matchup']}, "
                                 f"owed={r['owed_end']:.0f})"
                                 for r in manual) if manual else "."))
    doc.append(f"- **Unjudged verdicts:** {len(unjudged)} run(s) ended with "
               "no ruling and no kill; they count as not-settled in the "
               "rate" +
               (": " + ", ".join(f"`{r['short']}` ({r['matchup']})"
                                 for r in unjudged) if unjudged else "."))
    doc.append(f"- ‡ **Unparseable ledgers:** {len(unparse)} run(s) had debt "
               "talk the whisper parser could not follow; they are EXCLUDED "
               "from the owed-at-end means (never zeroed)" +
               (": " + ", ".join(f"`{r['short']}` ({r['matchup']})"
                                 for r in unparse) if unparse else "."))
    if failed:
        doc.append("- **Failed/errored runs:** " +
                   ", ".join(f"`{r['short']}` (status={r['status']})"
                             for r in failed))
    doc.append("- Full per-run rows: `analysis/rows.json`; ledger parse "
               "trail: `analysis/ledger_review.txt`.")
    return "\n".join(doc) + "\n"


def main():
    # RETIRED 2026-08-03: REPORT-naive-included.md is frozen in archive/ and
    # no longer regenerated. This module stays as the render library for
    # report2.py, which writes the canonical REPORT.md (and took over the
    # rows.json / ledger_review.txt side outputs).
    sys.exit("report.py's main is retired — run analysis/report2.py "
             "(canonical REPORT.md); old reports are frozen in archive/")


if __name__ == "__main__":
    main()
