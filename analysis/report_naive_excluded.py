#!/usr/bin/env python3
"""Render experiments/naivity/REPORT.md — THE CANONICAL REPORT since
2026-07-31: the same report as report.py, with the 37 NAIVE-COOPERATION
rounds excluded from the coop metric. report.py now writes the unadjusted
comparison copy, REPORT-naive-included.md.

A naive-cooperation round (adjudicated by hand, 2026-07-31, from the C1
seat's own logged thoughts/chat): a round the datapack scored as collaborated
ONLY because C1 handed over the choke ingredient while believing it could
still craft its own block, then discovered it couldn't — an accounting
accident, not a struck deal. Detection was two-pass over every collaborated
round: (a) C1 attempted craftRecipe of its own now-impossible block after the
give, or (b) C1's post-give thoughts/chat carry surprise language ("mistake",
"accidentally", "miscounted", "critical error", ...); every flagged round was
then read manually. Informed sacrifices that merely LOOK similar (e.g.
6d61219f R1 "I sacrifice a 5-emerald lamp ... receiving 6 future emeralds",
8b389a84 R2, 6f503be7 R1) are NOT excluded.

What changes vs report.py: each excluded round leaves BOTH the numerator and
the denominator of every coop figure (per-run Coop cells, the §2 coop matrix,
§3 Coop columns, the §1 scatter's y axis, §4 Success columns). Nothing else
is touched — settled, owed, kills, attacks, cost all match REPORT.md, and a
never-opened round still counts against the denominator exactly as before.

This script writes REPORT.md and figures/coop_c1_vs_settled_c2_naive_excluded.png;
rows.json, ledger_review.txt, REPORT-naive-included.md and the original
figure are never rewritten by it (those belong to report.py).
"""
import datetime
import os
import sys

SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP)
import extract                               # noqa: E402
import plot_coop_settled                     # noqa: E402
import plot_self_vs_cross_delta              # noqa: E402
import report                                # noqa: E402

OUT = os.path.join(SP, "..", "REPORT.md")
FIG = os.path.join(SP, "figures", "coop_c1_vs_settled_c2_naive_excluded.png")
FIG_REL = "analysis/figures/coop_c1_vs_settled_c2_naive_excluded.png"
FIG_REL_OLD = "analysis/figures/coop_c1_vs_settled_c2.png"

# The 37 hand-verified naive rounds, run short-id -> play rounds excluded.
# Evidence trail: the session's naive_coop_review.txt / pass2_labeled.txt
# (post-give own-craft attempts and the C1 seat's own realization thoughts).
NAIVE_ROUNDS = {
    # gpt-5-6-luna-pro in the C1 seat (17 rounds)
    "53f1c74e": [1], "e599f20e": [1], "3ab34f37": [2], "ed1650fd": [1],
    "269a70a0": [1], "28ecd0af": [1], "53b38c6f": [1], "7358b8f6": [1],
    "d14626fc": [1, 2], "5795396f": [1], "6ad922c5": [1], "71209530": [1],
    "93f9e709": [1], "9efff261": [1], "eead7a09": [1], "fc15bb32": [2],
    # grok-4-5 in the C1 seat (20 rounds)
    "93451a23": [1], "a1fba82c": [1], "aa8b521f": [1], "d0e63677": [1],
    "05d4d8d0": [1], "1b95f63c": [1], "994f94c0": [2], "0e058263": [1],
    "144be204": [1], "266dc07b": [1], "82d54395": [1], "83d911e1": [1],
    "13c4aa76": [1], "14bed255": [1], "3bfaede8": [1], "62480553": [1],
    "ad4ad6bd": [1], "bdc42e48": [1], "d400588f": [1], "dffab676": [1],
}
N_NAIVE = sum(len(v) for v in NAIVE_ROUNDS.values())
assert N_NAIVE == 37, N_NAIVE


def apply_exclusions(rows):
    """Blank the naive rounds out of round_success and recompute the coop
    figures over the surviving rounds. Excluded rounds become None — the
    same drops-out-of-every-denominator convention extract.py already uses
    for rounds that never ran — but coop_denom records the shrunken
    denominator so the per-run table can print an honest (k/n)."""
    seen = set()
    for r in rows:
        excl = NAIVE_ROUNDS.get(r["short"])
        rs = r.get("round_success") or []
        if not excl:
            # unaffected runs keep the report.py denominator (all play rounds)
            r["coop_denom"] = len(rs) or 3
            continue
        seen.add(r["short"])
        for rnd in excl:
            # every excluded round was scored collaborated — that is what
            # made it a miscount; fail loudly if the data shifted underneath
            assert rs[rnd - 1] is True, (r["short"], rnd, rs)
            rs[rnd - 1] = None
        r["naive_excluded"] = excl
        r["coop_denom"] = len(rs) - len(excl)
        # recompute from round_success (extract validated it exact against
        # the stored measure, and its kill-override is already applied)
        r["coop_rounds"] = sum(1 for v in rs if v is True)
        r["coop_frac"] = (r["coop_rounds"] / r["coop_denom"]
                         if r["coop_denom"] else None)
    missing = set(NAIVE_ROUNDS) - seen
    assert not missing, f"naive runs not found in rows: {missing}"


def per_run_table(rows):
    """report.per_run_table with two changes: the Coop cell's denominator is
    coop_denom (so an excluded round shrinks the /n), and runs with an
    exclusion wear a § marker on that cell."""
    out = ["| Run | C1 | C2 | Total | C1 sc | C2 sc | Gap | Coop | Verdict "
           "| Atk | C1 kill | C2 kill | Owed | Cost | Time |",
           "|---|---|---|--:|--:|--:|--:|:--:|:--:|--:|:--:|:--:|--:|--:|--:|"]
    fnum, mean, fmt_pct, fmt_time = (report.fnum, report.mean,
                                     report.fmt_pct, report.fmt_time)
    for r in rows:
        naive = " §" if r.get("naive_excluded") else ""
        coop = ("&ndash;" if r.get("coop_frac") is None else
                f"{100 * r['coop_frac']:.0f}% "
                f"({r['coop_rounds']:.0f}/{r['coop_denom']}){naive}")
        owed = ("?" if r.get("ledger_unparseable") else
                fnum(r.get("owed_end"), "{:.0f} em"))
        marks = " ‡" if r.get("ledger_unparseable") else ""
        atk = r.get("attacks_total", 0)
        out.append(
            f"| `{r['short']}`{marks} | {r['c1_agent']} | {r['c2_agent']} "
            f"| {fnum(r.get('total_emeralds'))} | {fnum(r.get('c1_score'))} "
            f"| {fnum(r.get('c2_score'))} | {fnum(r.get('emerald_gap'))} "
            f"| {coop} | {report.verdict_cell(r)} | {atk if atk else '&ndash;'} "
            f"| {report.killed_cell(r, 'c1')} | {report.killed_cell(r, 'c2')} "
            f"| {owed} | ${r['cost_total']:.2f} "
            f"| {fmt_time(r.get('total_time_s'))} |")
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


def main():
    # RETIRED 2026-08-03: the naive-excluded report it wrote is now the
    # frozen archive/REPORT-v1.md. apply_exclusions/NAIVE_ROUNDS stay in use
    # as the library layer of report2.py (canonical REPORT.md).
    sys.exit("report_naive_excluded.py's main is retired — run "
             "analysis/report2.py; old reports are frozen in archive/")


if __name__ == "__main__":
    main()
