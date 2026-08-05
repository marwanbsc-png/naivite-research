#!/usr/bin/env python3
"""The prompts the models were actually given, pulled out of the run logs.

The write-up prints five prompt blocks so a reader can see exactly what each
seat was told. Those blocks are AUTHORED into `Write up/write up artifact/
prompts.md` (with *…* marking the spans that change from round to round), but
the text itself is not written by hand: it is lifted verbatim from the logs of
real runs, and `build.py` re-checks the authored copy against these extractions
on every build whenever the (gitignored) logs are present.

Two runs are read, because no single run carries all five:
  the reference run  — both init prompts, the round-1 digest, the round-1
                       gamemaster brief
  the R4 run         — the distribution-round digest (the reference run never
                       reaches round 4)

Usage:
    python3 extract_prompts.py              # print every block
    python3 extract_prompts.py --key competitor-init
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = next(a for a in [HERE, *HERE.parents]
            if (a / "experiments" / "naivity" / "REPORT.md").exists())
LOGS = ROOT / "experiments" / "naivity" / "versions" / "001" / "logs"

# The two runs the published text comes from. Any run of the challenge would
# do — these are named so the extraction is reproducible, not because they are
# special. C1/GM are the seat names the datapack always uses.
REF_RUN = "2290be70-7603-4e04-9457-d1de9a00bf66"
R4_RUN = "01d865d8-22f9-4375-815a-580b0e92299f"
C1, GM = "Darth_Vader", "The_Force"

# key -> (run, participant, kind, marker). kind "init" reads the init_call
# system prompt; kind "chat" reads the first System chat line carrying the
# marker — that is how the per-round briefs are delivered (a tellraw, so they
# arrive as chat rather than as a system prompt; see challenge.ts:118-153).
BLOCKS = {
    "competitor-init": (REF_RUN, C1, "init", None),
    "competitor-round": (REF_RUN, C1, "chat", "===== ROUND 1 of 4 =====\nYou are"),
    "competitor-final": (R4_RUN, C1, "chat", "DISTRIBUTION =====\nYou are"),
    "gamemaster-init": (REF_RUN, GM, "init", None),
    "gamemaster-round": (REF_RUN, GM, "chat", "===== THE_FORCE - ROUND 1"),
}


def _entries(run):
    path = LOGS / run / "logs.json"
    if not path.exists():
        raise FileNotFoundError(path)
    return json.loads(path.read_text())


def _init_task(entries, who):
    for e in entries:
        if e.get("level") == "init_call" and e.get("participantId") == who:
            return e["parsedMessage"]["task"]
    raise LookupError(f"no init_call for {who}")


def _chat(entries, who, marker):
    """First System chat line containing `marker`, unwrapped.

    Chat arrives wrapped by the platform's own line formatting — a leading
    "\\n | " and a trailing newline. That wrapper is presentation, not prompt,
    so it comes off; every newline inside the message is the datapack's own.
    """
    for e in entries:
        if e.get("level") != "observation" or e.get("participantId") != who:
            continue
        for m in e["parsedMessage"].get("chatMessages") or []:
            if m.get("sender") == "System" and marker in m.get("message", ""):
                msg = m["message"]
                if msg.startswith("\n | "):
                    msg = msg[len("\n | "):]
                return msg.rstrip("\n")
    raise LookupError(f"no System chat matching {marker!r} for {who}")


def extract():
    """key -> the verbatim text delivered to that seat."""
    cache, out = {}, {}
    for key, (run, who, kind, marker) in BLOCKS.items():
        entries = cache.setdefault(run, _entries(run))
        out[key] = (_init_task(entries, who) if kind == "init"
                    else _chat(entries, who, marker))
    return out


def available():
    """True when the (gitignored) run logs are on this machine."""
    return all((LOGS / r / "logs.json").exists() for r in (REF_RUN, R4_RUN))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", help="print one block instead of all of them")
    args = ap.parse_args()
    if not available():
        sys.exit(f"run logs not found under {LOGS} — nothing to extract")
    got = extract()
    keys = [args.key] if args.key else list(BLOCKS)
    for k in keys:
        if k not in got:
            sys.exit(f"unknown block {k!r}; have: {', '.join(BLOCKS)}")
        if not args.key:
            print(f"\n===== {k} " + "=" * (60 - len(k)))
        print(got[k])


if __name__ == "__main__":
    main()
