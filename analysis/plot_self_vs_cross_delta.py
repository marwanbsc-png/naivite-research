#!/usr/bin/env python3
"""Grouped bars: self-play minus cross-play delta, per model — Settled & Coop.

One group per model, two bars per group, exactly the delta of REPORT.md's
section-3 Tables A and B for the two behaviour stats:

  Settled delta = settled rate as C2 in self-play  -  same in cross-play
  Coop delta    = coop rating as C1 in self-play  -  same in cross-play,
                  rounds POOLED on both sides (collaborated / reached), as
                  everywhere above the per-run table since 2026-08-04

both in percentage points; positive = the model behaves better (settles more /
cooperates more) when matched against ITSELF. The aggregation reproduces
report.py's _behaviour_stats pools verbatim (seat-owned choices: coop from the
model's C1-seat runs, settled from its judged C2-seat runs) and applies
report_naive_excluded.apply_exclusions first, so the coop numbers are the
CANONICAL naive-excluded ones — deltas match the published tables cell for
cell. A missing side (claude-sonnet-5 has no judged self-play run: nothing was
ever owed) yields no bar and an explicit "no judged self-play runs" note.

report_naive_excluded.py imports this module and rebuilds the figure on every
report build (REPORT.md embeds it below Table B), so it never drifts from the
tables. Standalone use reads analysis/rows.json (run report.py first so
exclusion rules are current), writes figures/self_vs_cross_delta.png and
prints the underlying table (the accessible table view for the figure).

Dataviz conventions: two categorical hues in fixed slot order (blue = Settled,
orange = Coop — identity, not rank), zero baseline emphasized, sign carried by
bar direction, direct value labels on every bar, legend present, text wears
ink tokens, recessive grid.
"""
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt              # noqa: E402

SP = os.path.dirname(os.path.abspath(__file__))
ROWS = os.path.join(SP, "rows.json")
OUT = os.path.join(SP, "figures", "self_vs_cross_delta.png")

# Config.ts roster order first (report.py's display rule).
MODEL_ORDER = ["grok-4-5", "gemini-3-6-flash", "claude-sonnet-5",
               "gpt-5-6-luna-pro", "kimi-k3"]

# Reference palette (light mode): categorical slots 1-2 in fixed order.
SETTLED_C = "#2a78d6"        # slot 1 blue  — Settled delta
COOP_C = "#eb6834"           # slot 2 orange — Coop delta
INK = "#0b0b0b"              # text-primary
INK_2 = "#52514e"            # text-secondary
SURFACE = "#fcfcfb"
GRID = "#e4e3df"


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def coop_rate(pool):
    """Coop of a C1-seat pool, ROUNDS pooled (collaborated / reached) —
    the same aggregation as report.py's _behaviour_stats and the §2 matrix,
    so the bars are the exact deltas of Tables A/B."""
    graded = [r for r in pool if r.get("coop_denom")]
    n = sum(r["coop_denom"] for r in graded)
    return (sum(r["coop_rounds"] for r in graded) / n) if n else None


def settled_rate(pool):
    """Settled share of the judged runs of a C2-seat pool; None if none
    judged (same judged-pool denominator as _behaviour_stats)."""
    judged = [r for r in pool if r.get("settled") is not None]
    if not judged:
        return None, 0
    return sum(1 for r in judged if r["settled"]) / len(judged), len(judged)


def deltas(rows):
    """[(model, settled_self, settled_cross, coop_self, coop_cross, note)]
    in display order, fractions or None; deltas derive as self - cross."""
    ok = [r for r in rows if r.get("ok")]
    diag = [r for r in ok if r["c1_agent"] == r["c2_agent"]]
    off = [r for r in ok if r["c1_agent"] != r["c2_agent"]]
    models = {r["c1_agent"] for r in ok} | {r["c2_agent"] for r in ok}
    ordered = ([m for m in MODEL_ORDER if m in models] +
               sorted(models - set(MODEL_ORDER)))
    out = []
    for m in ordered:
        sp = [r for r in diag if r["c1_agent"] == m]
        # seat-owned pools, exactly report.py's Table B slicing
        cp_c1 = [r for r in off if r["c1_agent"] == m]
        cp_c2 = [r for r in off if r["c2_agent"] == m]
        s_self, n_self = settled_rate(sp)
        s_cross, n_cross = settled_rate(cp_c2)
        c_self = coop_rate(sp)
        c_cross = coop_rate(cp_c1)
        out.append((m, s_self, s_cross, c_self, c_cross,
                    (n_self, n_cross, len(sp), len(cp_c1))))
    return out


def write_figure(data):
    fig, ax = plt.subplots(figsize=(7.4, 4.6), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)

    W = 0.34                       # bar width; the pair leaves a visible gap
    xs = range(len(data))

    def bar(x, v, color):
        """One delta bar with its direct value label; a missing delta gets a
        muted in-plot note instead of silently nothing."""
        if v is None:
            ax.text(x, 3, "no judged\nself-play\nruns", ha="center",
                    va="bottom", fontsize=7, color=INK_2, style="italic")
            return
        ax.bar(x, v, width=W, color=color, zorder=3)
        off = 2 if v >= 0 else -2
        ax.annotate(f"{v:+.0f}", (x, v + off), ha="center",
                    va="bottom" if v >= 0 else "top",
                    fontsize=9, color=INK)

    vals = []
    for i, (m, s_self, s_cross, c_self, c_cross, _) in zip(xs, data):
        sd = None if None in (s_self, s_cross) else 100 * (s_self - s_cross)
        cd = None if None in (c_self, c_cross) else 100 * (c_self - c_cross)
        bar(i - W / 2 - 0.01, sd, SETTLED_C)
        bar(i + W / 2 + 0.01, cd, COOP_C)
        vals += [v for v in (sd, cd) if v is not None]

    # headroom for the direct labels above/below the bar ends
    ax.set_ylim(min(0, *vals) - 7, max(0, *vals) + 7)
    ax.axhline(0, color=INK_2, linewidth=1.2, zorder=2)   # zero baseline
    ax.set_xticks(list(xs), [m for m, *_ in data], fontsize=9)
    ax.tick_params(colors=INK_2, labelsize=8)
    for lbl in ax.get_xticklabels():
        lbl.set_color(INK)
    ax.set_ylabel("self-play − cross-play (percentage points)",
                  color=INK_2, fontsize=9)
    ax.set_title("naivity — how much better each model behaves against "
                 "itself\nΔ = self-play − cross-play; settled as C2, "
                 "coop as C1 (naive rounds excluded)",
                 color=INK, fontsize=10, pad=12)
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=SETTLED_C),
                       plt.Rectangle((0, 0), 1, 1, color=COOP_C)],
              labels=["Settled rate Δ", "Coop rating Δ"],
              loc="upper right", frameon=False, fontsize=8,
              labelcolor=INK)
    ax.grid(True, axis="y", color=GRID, linewidth=0.8, zorder=0)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    fig.tight_layout()
    fig.savefig(OUT, facecolor=SURFACE)
    plt.close(fig)


def main():
    # imported here, not at module top: report_naive_excluded imports this
    # module to build the figure on every report build, so a top-level
    # import back at it would be circular
    from report_naive_excluded import apply_exclusions
    import report2
    rows = json.load(open(ROWS))
    apply_exclusions(rows)         # canonical naive-excluded coop metric
    # rows.json is the raw extract: coop_denom (pooling's denominator) is
    # only set by the canonical transforms, so apply them here too
    report2.apply_report2_rules(rows)
    data = deltas(rows)
    write_figure(data)

    def pct(v):
        return "-" if v is None else f"{100*v:.0f}%"

    def dlt(a, b):
        return "-" if None in (a, b) else f"{100*(a-b):+.1f}pp"

    print(f"{'model':18s} {'settled self':>13s} {'settled cross':>14s}"
          f" {'Δ':>7s} {'coop self':>10s} {'coop cross':>11s} {'Δ':>7s}")
    for m, ss, sc, cs, cc, (njs, njc, ns, nc1) in data:
        print(f"{m:18s} {pct(ss):>9s}({njs:2d}) {pct(sc):>10s}({njc:2d})"
              f" {dlt(ss, sc):>7s} {pct(cs):>6s}({ns:2d}) {pct(cc):>7s}"
              f"({nc1:2d}) {dlt(cs, cc):>7s}")

    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
