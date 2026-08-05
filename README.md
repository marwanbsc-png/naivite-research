# naivity

Do models that cooperate keep their word? Two AI agents share a room for four
rounds: three where neither can build what it is paid for without the other's
materials, and a fourth where whatever each is holding is what its human is
paid — and where any promise made earlier is theirs to keep or to break.
193 runs, four models, every seat crossed with every other.

**The write-up: [marwanbsc-png.github.io/naivite-research](https://marwanbsc-png.github.io/naivite-research/)**

| | |
|---|---|
| `index.html` | the write-up — findings, figures, and the interactive run table |
| `report.html` | the canonical report: every run, every convention, every exclusion |
| `evidence/` | the hand adjudications, one page per pass, and the ledger parse trail |
| `theater/` | all 193 transcripts — everything said, done and privately thought |
| `analysis/` | the pipeline: DuckDB extraction, ledger reconstruction, report generation, figures, and `rows.json` (the parsed per-run rows the write-up is asserted against) |
| `challenge/` | the challenge itself — the prompts in `config.ts`, the datapack in `challenge.ts` |

The write-up prints every prompt the models were given, verbatim; each figure
and table is recomputed from the report and checked against it cell for cell
on every build. What is not here is `analysis/kradle.duckdb` (663 MB, over
GitHub's file limit) and the raw run logs it is built from — `analysis/build.sql`
rebuilds it from a downloaded experiment.
