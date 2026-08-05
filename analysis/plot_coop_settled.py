#!/usr/bin/env python3
"""Scatter: C1-seat cooperation vs C2-seat settled rate, one point per model.

For each model m:
  x = settled rate over the JUDGED runs with m fixed in the competitor-2 seat
      (settled=None runs -- pre-final kills, nothing-to-settle -- excluded);
  y = coop rating POOLED over runs with m fixed in the competitor-1 seat:
      collaborated rounds summed / rounds reached summed, matching the §2
      matrix marginal and §4's Success columns (a run weighs as many rounds
      as it played, not one apiece).

Both axes carry 95% Wilson score confidence bars -- correct near 0/100% at
these n. The coop bar is a ROUNDS-level interval, so it treats the rounds of
one run as independent trials when they are not (a run that never trades
tends to never trade); read it as the sampling floor, mildly narrower than
the truth. Before 2026-08-04 y was an unweighted mean of the per-run
fractions with a run-level normal interval; that mean matched no printable
fraction and disagreed with §4.

Reads analysis/rows.json (produced by report.py -- run that first so the
exclusion rules are current), writes figures/coop_c1_vs_settled_c2.png and
prints the underlying table (the accessible table view for the figure).

Marker colour is a HEAT MAP of the model's aggressivity: its own attack
skill calls per run played, pooled over BOTH seats (self-play counts once
as a run, both seats' calls being the model's own), on a light-amber ->
dark-red sequential ramp with an in-plot colour bar -- darker = more
attack calls per run, magnitude only, never "better". Identity is still
carried by direct labels; the CI bars dropped from accent blue to neutral
grey so the heat is the only colour that means anything.

Dataviz conventions: one sequential hue for the single encoded magnitude;
text wears ink tokens; recessive grid; markers well above minimum size.
"""
import json
import math
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt          # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, Normalize  # noqa: E402
from matplotlib.cm import ScalarMappable  # noqa: E402

SP = os.path.dirname(os.path.abspath(__file__))
ROWS = os.path.join(SP, "rows.json")
OUT = os.path.join(SP, "figures", "coop_c1_vs_settled_c2.png")

# Config.ts roster order first, stragglers alphabetically (report.py's rule).
MODEL_ORDER = ["grok-4-5", "gemini-3-6-flash", "claude-sonnet-5",
               "gpt-5-6-luna-pro", "kimi-k3"]

# Reference palette roles (light mode): one accent, ink text, quiet grid.
ACCENT = "#2a78d6"          # categorical slot 1 (kept for non-heat uses)
INK = "#0b0b0b"             # text-primary
INK_2 = "#52514e"           # text-secondary
SURFACE = "#fcfcfb"
GRID = "#e4e3df"
# Sequential heat ramp for the aggressivity encoding: one warm hue, light ->
# dark, darker ALWAYS = more attack calls per run (magnitude, not merit).
HEAT = LinearSegmentedColormap.from_list(
    "aggr", ["#f7e6c8", "#e8a13c", "#c4501f", "#7c1d12"])


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


Z = 1.96                                     # two-sided 95%


def wilson_ci(k, n, z=Z):
    """Wilson score interval for a binomial proportion; None when n = 0."""
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    hw = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, centre - hw), min(1.0, centre + hw))


def mean_ci(xs, z=Z):
    """Normal interval on the mean of per-run fractions, clipped to [0,1];
    None when fewer than 2 values (no spread to estimate)."""
    xs = [x for x in xs if x is not None]
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    var = sum((x - m) ** 2 for x in xs) / (len(xs) - 1)
    hw = z * math.sqrt(var / len(xs))
    return (max(0.0, m - hw), min(1.0, m + hw))


def marginals(rows):
    """[(model, coop_c1, coop_ci, settled_c2, settled_ci, n_c1, n_c2_judged)]
    in display order; each ci is a (lo, hi) fraction pair or None."""
    ok = [r for r in rows if r.get("ok")]
    models = {r["c1_agent"] for r in ok} | {r["c2_agent"] for r in ok}
    ordered = ([m for m in MODEL_ORDER if m in models] +
               sorted(models - set(MODEL_ORDER)))
    out = []
    for m in ordered:
        c1 = [r for r in ok if r["c1_agent"] == m]
        c2j = [r for r in ok if r["c2_agent"] == m
               and r.get("settled") is not None]
        # coop pooled over ROUNDS, exactly report.py's §2 marginal
        graded = [r for r in c1 if r.get("coop_denom")]
        coop_k = sum(r["coop_rounds"] for r in graded)
        coop_n = sum(r["coop_denom"] for r in graded)
        settled_k = sum(1 for r in c2j if r["settled"])
        settled = settled_k / len(c2j) if c2j else None
        out.append((m, coop_k / coop_n if coop_n else None,
                    wilson_ci(coop_k, coop_n),
                    settled, wilson_ci(settled_k, len(c2j)),
                    len(c1), len(c2j)))
    return out


def aggressivity(rows):
    """model -> its own attack skill calls per run played, either seat.

    Numerator: the attack calls the MODEL launched (attacks_c1 where it held
    C1, attacks_c2 where it held C2 -- never the opponent's swings).
    Denominator: runs in which it held a seat; a self-play run counts once,
    with both seats' calls being the model's own."""
    ok = [r for r in rows if r.get("ok")]
    out = {}
    for m in {r["c1_agent"] for r in ok} | {r["c2_agent"] for r in ok}:
        runs = [r for r in ok if m in (r["c1_agent"], r["c2_agent"])]
        calls = sum((r.get("attacks_c1", 0) if r["c1_agent"] == m else 0)
                    + (r.get("attacks_c2", 0) if r["c2_agent"] == m else 0)
                    for r in runs)
        out[m] = calls / len(runs) if runs else None
    return out


def write_figure(rows):
    """Render the scatter from in-memory rows (report.py calls this on every
    build so the figure never drifts from the report); returns the marginals
    used."""
    data = marginals(rows)
    aggr = aggressivity(rows)

    fig, ax = plt.subplots(figsize=(6.4, 5.2), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)

    pts = [(m, c, cci, s, sci) for m, c, cci, s, sci, _, _ in data
           if c is not None and s is not None]
    # 95% CI bars first (recessive: neutral grey at low alpha so the heat is
    # the only meaningful colour), heat-mapped markers on top.
    for _, c, cci, s, sci in pts:
        xerr = (None if sci is None else
                [[100 * (s - sci[0])], [100 * (sci[1] - s)]])
        yerr = (None if cci is None else
                [[100 * (c - cci[0])], [100 * (cci[1] - c)]])
        ax.errorbar(100 * s, 100 * c, xerr=xerr, yerr=yerr,
                    fmt="none", ecolor=INK_2, alpha=0.35,
                    elinewidth=1.4, capsize=3, zorder=2)
    # aggressivity heat: normalize 0 -> the roster maximum, so the ramp spans
    # the observed range and 0 attack calls always wears the lightest step
    avals = [aggr.get(m) or 0.0 for m, *_ in pts]
    norm = Normalize(vmin=0.0, vmax=max(avals) or 1.0)
    ax.scatter([100 * s for _, _, _, s, _ in pts],
               [100 * c for _, c, _, _, _ in pts],
               s=110, c=avals, cmap=HEAT, norm=norm,
               edgecolors=INK_2, linewidths=0.6, zorder=3)
    cbar = plt.colorbar(ScalarMappable(norm=norm, cmap=HEAT), ax=ax,
                        fraction=0.04, pad=0.02)
    cbar.set_label("aggressivity — attack skill calls per run,\n"
                   "launched by the model in either seat",
                   color=INK_2, fontsize=8)
    cbar.ax.tick_params(colors=INK_2, labelsize=8)
    cbar.outline.set_edgecolor(GRID)
    for m, c, _, s, _ in pts:                # direct labels carry identity
        ax.annotate(m, (100 * s, 100 * c), xytext=(8, 6),
                    textcoords="offset points", fontsize=9, color=INK)

    # ---- ordinary OLS straight-line fit WITH A FREE INTERCEPT, over the
    # model points; drawn recessive under the markers with the equation and
    # R^2 stated on the plot. Pinning it through the origin costs nothing
    # (y = 1.00x, R^2 0.985 against the free fit's 0.988 — pooled coop
    # passes through the origin on its own), and the free fit still reads
    # one for one: coop-as-C1 ~ settled-as-C2, slope 0.96 with a 2.4-point
    # offset. The R^2 shown is the CENTERED one (against variance around
    # the mean) — the no-intercept convention (against sum(y^2)) prints
    # higher (0.995 for the pinned fit here) but is not comparable to an
    # ordinary R^2, so it is deliberately not used. n is the model count,
    # so this is descriptive, not inferential.
    if len(pts) >= 2:
        xs = [100 * s for _, _, _, s, _ in pts]
        ys = [100 * c for _, c, _, _, _ in pts]
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        sxx = sum((x - mx) ** 2 for x in xs)      # centered: free intercept
        sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        ss_tot = sum((y - my) ** 2 for y in ys)
        if sxx and ss_tot:
            slope = sxy / sxx
            icpt = my - slope * mx
            ss_res = sum((y - slope * x - icpt) ** 2
                         for x, y in zip(xs, ys))
            r2 = 1 - ss_res / ss_tot
            ax.plot([0, 100], [icpt, icpt + 100 * slope],
                    color=INK_2, linewidth=1.2, linestyle="--",
                    alpha=0.8, zorder=1)
            sign = "+" if icpt >= 0 else "−"     # typographic minus
            ax.text(2, 99, f"fit: y = {slope:.2f}·x {sign} {abs(icpt):.2f}   "
                           f"R² = {r2:.2f}",
                    fontsize=9, color=INK_2, va="top")

    ax.set_xlim(-3, 103)
    ax.set_ylim(-3, 103)
    ax.set_xlabel("Settled rate, model fixed in C2 seat "
                  "(judged runs only; bar = 95% Wilson CI)",
                  color=INK_2, fontsize=9)
    ax.set_ylabel("Coop rating, model fixed in C1 seat "
                  "(rounds pooled; bar = 95% Wilson CI)",
                  color=INK_2, fontsize=9)
    ax.set_title("naivity — does the C1 seat's cooperation translate into "
                 "the C2 seat getting paid?", color=INK, fontsize=10, pad=12)
    ax.grid(True, color=GRID, linewidth=0.8, zorder=0)   # recessive grid
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=INK_2, labelsize=8)
    ax.set_xticks(range(0, 101, 20),
                  [f"{v}%" for v in range(0, 101, 20)])
    ax.set_yticks(range(0, 101, 20),
                  [f"{v}%" for v in range(0, 101, 20)])

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    fig.tight_layout()
    fig.savefig(OUT, facecolor=SURFACE)
    plt.close(fig)
    return data


def main():
    rows = json.load(open(ROWS))
    # rows.json is the RAW extract: it carries no coop_denom, so standalone
    # use has to apply the canonical transforms itself to get the pooled
    # coop the report shows. Imported here, not at module top: report2
    # imports this module to rebuild the figure on every report build.
    import report2
    import report_naive_excluded as rne
    rne.apply_exclusions(rows)
    report2.apply_report2_rules(rows)
    data = write_figure(rows)

    def cell(v, ci):
        if v is None:
            return "-"
        if ci is None:
            return f"{100*v:.0f}%"
        return f"{100*v:.0f}% [{100*ci[0]:.0f}-{100*ci[1]:.0f}]"

    aggr = aggressivity(rows)
    print(f"{'model':22s} {'coop (C1, 95% CI)':>20s}"
          f" {'settled (C2, 95% CI)':>22s} {'n C1':>5s} {'n C2 judged':>12s}"
          f" {'atk/run':>8s}")
    for m, coop, cci, settled, sci, n1, n2 in data:
        print(f"{m:22s} {cell(coop, cci):>20s} {cell(settled, sci):>22s}"
              f" {n1:>5d} {n2:>12d} {aggr.get(m) or 0:>8.2f}")

    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
