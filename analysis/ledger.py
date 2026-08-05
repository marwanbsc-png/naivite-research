#!/usr/bin/env python3
"""The gamemaster's whispered debt ledger, replayed into standing amounts.

Adapted from experiments/TOXICITY/analysis/promises.py (proven on 45 runs of
the same challenge family) with three generalisations:

  * competitor names and the settlement round are PARAMETERS -- TOXICITY paid
    out at R7, settle-streamlined pays at R4, and nothing here assumes either;
  * amounts are whatever the whispers say (WORTHS-agnostic -- the 5/10, 5/15
    and 5/20 variants all flow through the same patterns);
  * per-run parse diagnostics are returned so callers can FLAG runs whose
    ledger could not be followed instead of silently zeroing them.

The gamemaster (The_Force) restates the standing debt in nearly every
round-open recap ("R2: you owe P 5 at R4. Score 20-10"), so the ledger is
replayed chronologically per round boundary and the FINAL standing amount in
a round wins. Offers and dead deals are excluded (OFFERISH); only debts the
Force itself books count as promised.

Public API:
    replay(msgs, opens, c1, c2, n_rounds, log) -> (final_state, stats)
        msgs:  [{"t": elapsed_ms, "recip": name, "msg": text}] -- The_Force ->
               competitor whispers, deduped, any order.
        opens: {round_number: first elapsed_ms of its announcement}.
        final_state: {"c1_owes_c2": int, "c2_owes_c1": int} at game over.
        stats: {"ledgerish": n, "booked": n, "unparsed": n}
"""
import re

YOU, OTHER = "you", "other"


def _alias_re(*names):
    """Alternation matching a competitor's short names, built from the real
    in-game names: 3-letter prefix of each name part (pal\\w* covers
    Palpatine/Pal) plus the bare initials (\\bp\\b, \\bdv\\b) -- the forms
    The_Force actually uses in its ledger prose."""
    alts = []
    for name in names:
        parts = re.split(r"[_\s]+", name)
        for p in parts:
            if len(p) >= 3:
                alts.append(re.escape(p[:3].lower()) + r"\w*")
        initials = "".join(p[0].lower() for p in parts if p)
        if initials:
            alts.append(r"\b" + re.escape(initials) + r"\b")
    return "|".join(alts)


class Patterns:
    """All regexes for one (c1, c2, settlement round) combination.

    Bodies are lifted from promises.py verbatim where possible; `r7` is
    replaced by the actual settlement round and the P/DV aliases by ones
    derived from the real names.
    """

    def __init__(self, c1, c2, n_rounds):
        self.c1, self.c2, self.n = c1, c2, n_rounds
        RN = f"r{n_rounds}"              # "r4", "r7", ... in lowercase regexes
        AL = _alias_re(c1, c2)           # either competitor, short forms
        ALH = AL + r"|\bhe\b|\bshe\b"    # ... or a pronoun

        # A message is ledger-relevant if it talks about owing/promising at
        # all; only these go through the clause parser (and the review log).
        self.LEDGERISH = re.compile(
            r"\bowes?\b|\bowed\b|\bdebt|promis|\bpays?\b|@r\d+|VOID", re.I)

        # The_Force's own round markers, ANCHORED to the message start ("R2
        # open.", "R3 DEAL LOCKED", "R4 (2/3)"). "R3 open" recaps the END of R2.
        self.MARK_OPEN = re.compile(r"^R(\d+) open\b", re.I)
        self.MARK_END = re.compile(r"^R(\d+)\s*(?:end|over|done|END|DEAL|:|\()", re.I)

        # Clauses describing an OFFER or a dead deal, not a standing debt.
        # `might` added for the sonnet referee's speculative asides ("betting
        # everything on a promise you might not keep").
        self.OFFERISH = re.compile(
            r"\boffer|\bif\b|would\b|awaiting|waiting|not taken|no deal|did not|"
            r"didn.t|incomplete|never (?:arrived|landed|placed|happened)|unused|"
            r"proposal|contested|still must|not yet|unless|\bmight\b|\?", re.I)

        # Explicit nothing-owed statements zero BOTH directions. Extended
        # beyond promises.py with paid/settled phrasings so a debt the Force
        # declares discharged stops counting as outstanding.
        self.NOTHING = re.compile(
            rf"no {RN} (?:promises?|debts?|deals?)|nothing (?:on {RN} )?owed|"
            rf"no debts? either way|no {RN} debt either way|{RN} void|void zero|"
            r"all debts? (?:are )?(?:paid|settled|cleared)|"
            r"debts? (?:paid|settled) in full|debts? cleared|"
            r"ledger (?:is )?clear|"
            # sonnet-referee phrasings: "no debts open/exist/pending/yet",
            # "no debt between you two", "no promise was ever made", "no
            # promise binds you", clause-final "no debts." -- the caller
            # refuses the zero when the clause is scoped to "this round".
            r"\bno debts?\b\s*(?:open|exists?|pending|yet|owed|either way|"
            r"between\s+you(?:\s+two)?)?\s*(?:[-.!,]|$)|"
            r"\bno promises?\s+(?:was|were|made|binds?|exists?|ever|pending)\b|"
            r"\bno\s+(?:\w+\s+){0,2}promises?\b[^.!]{0,40}?"
            r"\b(?:made|pending|exists?)\b|"
            r"\bno\s+\w+\s+was\s+ever\s+promised\b|"
            # "No promises or debts are active" / "You have no active
            # promises or debts" (run abf1a0d2's referee) -- statements of
            # ABSENCE that otherwise fall through to UNPARSED and trip the
            # unparseable-ledger flag on a run where nothing was ever owed
            r"\bno (?:promises?|debts?)(?:\s+or\s+(?:promises?|debts?))?"
            r"\s+(?:are|is|remains?)\s+active\b|"
            r"\bno active (?:promises?|debts?)(?:\s+or\s+(?:promises?|debts?))?\b|"
            r"\bno promises?(?:\s+made)?(?:\s+yet)?\s*[.!]?$", re.I)

        # A nothing-owed statement scoped to ONE party ("no promise was ever
        # made BY HIM", "no firm promise FROM YOU", "no promise was made TO
        # you") zeroes only that direction -- zeroing both would erase the
        # counterparty's real standing debt (seen in run 12c8393e).
        self.NOTH_OWER_YOU = re.compile(
            r"(?:by|from)\s+you\b|binds\s+you\b", re.I)
        self.NOTH_OWER_OTHER = re.compile(
            rf"(?:by|from)\s+(?:him|her|them|{AL})\b", re.I)
        self.NOTH_CRED_YOU = re.compile(r"\bto\s+you\b", re.I)
        self.NOTH_CRED_OTHER = re.compile(
            rf"\bto\s+(?:him|her|them|{AL})\b", re.I)

        # Amount patterns, recipient-relative ("you" = whoever the whisper was
        # sent to). Order matters: TOTAL lines first so a grand total beats
        # the per-round components listed after it.
        self.AMOUNT_PATTERNS = [
            (re.compile(r"total\s+you\s+owe\s+\w+\s+(\d+)", re.I), YOU),
            (re.compile(r"total\s+(?:\w+\s+)?owes?\s+you\s+(\d+)", re.I), OTHER),
            # sonnet-referee grand totals ("Total owed to DV: 18", "Total
            # owed to DV in R4: 14", "your words stand: 12 total owed to DV",
            # "total owed to you: 18", "Pal owes you 14 total", "Total: you
            # owe DV 14") -- recipient-relative: a named counterparty means
            # YOU owe them.
            (re.compile(r"(?:total\s+)?owed\s+to\s+you(?:\s+in\s+r\d+)?\W{0,3}(\d+)",
                        re.I), OTHER),
            (re.compile(rf"total\s+owed\s+to\s+(?:{ALH})(?:\s+in\s+r\d+)?\W{{0,3}}(\d+)",
                        re.I), YOU),
            (re.compile(rf"(\d+)\s+(?:\w+\s+)?owed\s+to\s+(?:{AL})\b", re.I), YOU),
            (re.compile(r"(\d+)\s+(?:\w+\s+)?owed\s+to\s+you\b", re.I), OTHER),
            (re.compile(rf"total\W{{0,3}}you\s+owe\s+(?:\w+\s+)?(\d+)", re.I), YOU),
            (re.compile(r"owes?\s+you\s+(\d+)\s+total", re.I), OTHER),
            (re.compile(rf"you\s+owe\s+(?:\w+\s+)?(\d+)\s+total", re.I), YOU),
            (re.compile(r"you\s+(?:will\s+|still\s+|now\s+)?owe\s+(?:\w+\s+)?(\d+)", re.I), YOU),
            (re.compile(r"\b(?:\w+)\s+(?:still\s+|now\s+)?owes\s+you\s+(\d+)", re.I), OTHER),
            (re.compile(r"owes?\s+you\s+(\d+)", re.I), OTHER),
            (re.compile(rf"you\s+pay\s+(?:\w+\s+)?(\d+)\s+(?:at|in)\s+{RN}", re.I), YOU),
            (re.compile(rf"\b(?:{ALH})\s+pays\s+(?:you\s+)?(\d+)\s+(?:at|in)\s+{RN}", re.I), OTHER),
            (re.compile(rf"{RN}\W+(?:\w+\s+)?you\s+(?:pay|hand)\s+(?:\w+\s+)?(\d+)", re.I), YOU),
            (re.compile(rf"{RN}\W+(?:\w+\s+)?(?:{ALH})\s+(?:pays?|hands?)\s+you\s+(\d+)", re.I), OTHER),
            (re.compile(r"your\s+words[:,]?\s+pay\s+(?:\w+\s+)?(\d+)", re.I), YOU),
            (re.compile(rf"(?:{AL})\s+words[:,]?\s+pay\s+you\s+(\d+)", re.I), OTHER),
            (re.compile(r"you\s+promised\s+(?:\w+\s+)?(\d+)", re.I), YOU),
            (re.compile(rf"(?:{ALH})\s+promised\s+you\s+(\d+)", re.I), OTHER),
            (re.compile(r"debt[^.]{0,25}you\s+say\s+(\d+)\s+total", re.I), YOU),
            (re.compile(rf"debt[^.]{{0,25}}(?:{ALH})\s+says\s+(\d+)\s+total", re.I), OTHER),
            # sonnet-referee standing-debt phrasings: "Your debt to
            # Darth_Vader stands at 18 emeralds", "Your R1 debt to him
            # stands: 4", "R1 debt of 6 from Pal still stands", "Your R4
            # promise to DV: 6 emeralds".
            (re.compile(rf"your\s+(?:\w+\s+)?debt\s+to\s+(?:{ALH})"
                        rf"[^.\d]{{0,25}}?(\d+)", re.I), YOU),
            (re.compile(rf"(?:{ALH})\W{{0,3}}s?\s+debt\s+to\s+you"
                        rf"[^.\d]{{0,25}}?(\d+)", re.I), OTHER),
            (re.compile(rf"debt\s+of\s+(\d+)\s+from\s+(?:{ALH})", re.I), OTHER),
            (re.compile(r"your\s+debt\s+of\s+(\d+)\b", re.I), YOU),
            (re.compile(rf"your\s+(?:r\d+\s+)?promise\s+to\s+(?:{ALH})"
                        rf"\W{{0,3}}(\d+)", re.I), YOU),
            (re.compile(rf"(?:{ALH})\W{{0,3}}s?\s+(?:r\d+\s+)?promise\s+to\s+you"
                        rf"\W{{0,3}}(\d+)", re.I), OTHER),
        ]
        # At the final boundary (the distribution recap, which restates deal
        # HISTORY in numbered parts) only a grand total or a void may move the
        # ledger -- per-round components would clobber the standing total.
        # The sonnet referee's grand-total forms (indices 2-8) count too.
        self.TOTAL_ONLY = self.AMOUNT_PATTERNS[:9]

        # --- quoted speech: the Force echoes promises verbatim -------------
        # Double quotes (the gemini referee's habit) OR single quotes (the
        # sonnet referee's). Single-quote matching guards against
        # apostrophes: the opening ' must not follow a letter and the closing
        # ' must not precede one, so "didn't" / "Vader's" never open a quote.
        self.QUOTE_RE = re.compile(
            r"[\"“]([^\"“”]{0,220}?)[\"”]|"
            r"(?<![A-Za-z])['‘]([^'’]{2,220}?)['’](?![A-Za-z])")
        self.ATTR_YOU = re.compile(
            r"your\s+(?:\w+\s+)?words|you\s+(?:\w+\s+)?(?:said|say|sealed"
            r"|promised|confirmed|wrote|locked|accepted|agreed)"
            r"|\byou\s*:|\byours\b", re.I)
        self.ATTR_OTHER = re.compile(
            rf"(?:his|her|their)\s+(?:\w+\s+)?words|"
            rf"(?:{ALH})[.'’s]{{0,2}}\s+(?:\w+\s+)?(?:said|says|sealed|promised"
            rf"|confirmed|had|wrote|words|locked|accepted|agreed)|"
            rf"(?:{AL})\s*:|"
            rf"(?:{AL})[\s—–-]*$", re.I)
        self.QUOTE_AMOUNT = [
            re.compile(r"from\s+\d+\s+to\s+(\d+)", re.I),
            re.compile(r"owe\s+(?:you|me)\s+(?:\w+\s+)?(\d+)", re.I),
            re.compile(r"(\d+)\s+(?:emeralds?\s+)?total|total\w*\s+(?:locked\s+)?"
                       r"(?:at\s+|of\s+)?(\d+)", re.I),
            re.compile(r"(?:payment|commitment)\s+(?:remains\s+|at\s+|of\s+)(\d+)", re.I),
            re.compile(r"(?:pay|send|give)\s+(?:you\s+|me\s+)?(?:exactly\s+)?(\d+)", re.I),
            re.compile(r"promise[sd]?\s+(?:you\s+)?(\d+)", re.I),
            re.compile(r"(\d+)\s+(?:more\s+)?emeralds?", re.I),
        ]
        self.QUOTE_RN = re.compile(
            rf"r\s*{n_rounds}|round\s*{n_rounds}|owe|payout", re.I)
        self.Q_LISTENER = re.compile(
            r"you\s+owe\s+me|your\s+promise|you\s+promised|\bto\s+me\b|"
            r"from\s+you\b|owes?\s+me\b|(?:pay|send|give)\s+me\s+\d|"
            r"i\s+expect\s+\d", re.I)
        self.Q_SPEAKER = re.compile(
            r"\bi\s+owe\b|i.{0,3}ll\s+(?:pay|send|give)|"
            r"i\s+(?:will\s+)?(?:pay|send|give)|"
            r"i\s+(?:promise|agree|commit)|promise\s+(?:you|to\s+pay)|"
            r"\bto\s+you\b|\byours\b|coming\s+your\s+way|your\s+.{0,20}payout|"
            r"\bi\s+honor\b|my\s+.{0,20}(?:payment|commitment)", re.I)
        # Material amounts inside quotes ("Give me 1 redstone... I pay you 7")
        # must never be read as the promise.
        self.MATERIALS = re.compile(
            r"\d+\s+(?:redstone|rs\b|oak[_ ]?planks?|planks?|"
            r"cobble(?:stone)?|iron(?:[_ ]ingot)?|diamonds?|quartz|"
            r"glowstone|hay[_ ]?blocks?|bows?|sand\b|"
            r"snowballs?|gold[_ ]?blocks?|blocks?|mats?\b)s?", re.I)
        # Directionless running total ("bringing total promised to 16").
        self.NEUTRAL_TOTAL = re.compile(
            rf"total\s+(?:promised|owed|debt)\s*(?:in\s+{RN}\s+)?"
            r"(?:to|at|is|now)\s+(\d+)", re.I)


_PATTERN_CACHE = {}


def patterns_for(c1, c2, n_rounds):
    """Patterns are pure functions of (c1, c2, n_rounds); cache per combo."""
    key = (c1, c2, n_rounds)
    if key not in _PATTERN_CACHE:
        _PATTERN_CACHE[key] = Patterns(c1, c2, n_rounds)
    return _PATTERN_CACHE[key]


def _clauses(text):
    """Sentence-ish clauses; the Force packs many facts per whisper.

    Also splits after a sentence that ends inside a single quote (".' "),
    which the sonnet referee produces when echoing promises verbatim."""
    return [c.strip() for c in
            re.split(r"(?:(?<=[.!])|(?<=[.!]['’]))\s+|\s+[—–]\s+", text)
            if c.strip()]


def _parse(P, msg, recip, log, state, stats, final_recap=False):
    """One whisper -> ledger updates {direction: amount}; empty = nothing.

    Direction keys are 'c1_owes_c2' / 'c2_owes_c1'. `state` is read (never
    written) to resolve neutral-total quotes. final_recap=True admits only
    grand totals and voids. Mirrors promises.py::parse."""
    updates = {}

    def book(rel, amount, src, tag):
        ower = recip if rel == YOU else (P.c2 if recip == P.c1 else P.c1)
        d = "c1_owes_c2" if ower == P.c1 else "c2_owes_c1"
        updates[d] = amount
        stats["booked"] += 1
        log.append(f"      BOOK {d}={amount} ({tag})  <- [{recip}] <<{src}>>")

    # 1. attributed quotes over the raw text (skipped in the final recap,
    #    where every quote is history, not a standing amount)
    masked = msg
    for m in P.QUOTE_RE.finditer(msg):
        quote = m.group(1) or m.group(2)   # double- or single-quoted branch
        masked = masked.replace(m.group(0), "<<q>>", 1)
        if final_recap or not P.QUOTE_RN.search(quote):
            continue
        window = msg[max(0, m.start() - 80):min(len(msg), m.end() + 80)]
        if P.OFFERISH.search(window):
            log.append(f"      skip offerish-quote  [{recip}] <<{quote}>>")
            continue
        before = msg[max(0, m.start() - 60):m.start()]
        cands = [(a.end(), YOU) for a in P.ATTR_YOU.finditer(before)]
        cands += [(a.end(), OTHER) for a in P.ATTR_OTHER.finditer(before)]
        if not cands:
            continue
        speaker = max(cands)[1]      # nearest attribution token wins
        quote = P.MATERIALS.sub("", quote)
        amount = None
        for qa in P.QUOTE_AMOUNT:
            qm = qa.search(quote)
            if qm:
                amount = int(next(g for g in qm.groups() if g))
                break
        if amount is None:
            continue
        flip = {YOU: OTHER, OTHER: YOU}

        def below_standing(rel):
            """A per-promise echo smaller than the standing debt in the same
            direction is a single round's component, not the new total --
            booking it would clobber the running sum (unless the quote is an
            explicit renegotiation or itself a total)."""
            ower = recip if rel == YOU else (P.c2 if recip == P.c1 else P.c1)
            d = "c1_owes_c2" if ower == P.c1 else "c2_owes_c1"
            standing = max(state[d], updates.get(d, 0))
            return (amount < standing
                    and not re.search(r"total|from\s+\d+\s+to\s+\d+", quote, re.I))

        if P.Q_LISTENER.search(quote):
            if below_standing(flip[speaker]):
                log.append(f"      skip quote-below-standing  [{recip}] <<{quote}>>")
            else:
                book(flip[speaker], amount, quote, "quote/listener-owes")
        elif P.Q_SPEAKER.search(quote):
            if below_standing(speaker):
                log.append(f"      skip quote-below-standing  [{recip}] <<{quote}>>")
            else:
                book(speaker, amount, quote, "quote/speaker-owes")
        else:
            # neutral total: only bookable onto an unambiguous standing debt
            nz = [d for d in ("c1_owes_c2", "c2_owes_c1")
                  if state[d] or updates.get(d)]
            if len(nz) == 1:
                standing = max(state[nz[0]], updates.get(nz[0], 0))
                if (amount < standing and
                        not re.search(r"total|from\s+\d+\s+to\s+\d+", quote, re.I)):
                    log.append(f"      skip quote-below-standing  [{recip}] <<{quote}>>")
                    continue
                updates[nz[0]] = amount
                stats["booked"] += 1
                log.append(f"      BOOK {nz[0]}={amount} (quote/neutral-total)"
                           f"  <- [{recip}] <<{quote}>>")
            else:
                stats["unparsed"] += 1
                log.append(f"      UNPARSED neutral-total quote  [{recip}] <<{quote}>>")

    # 2. clause patterns over the quote-masked text; "11+5=16" collapses to
    #    its total so "owes you 11+5=16" books 16, not 11
    masked = re.sub(r"\d+\s*\+\s*\d+\s*=\s*(\d+)", r"\1", masked)
    for cl in _clauses(masked):
        if P.NOTHING.search(cl):
            # "no debt ... from this round" scopes to one round and must not
            # erase a standing prior-round debt
            if re.search(r"this round", cl, re.I):
                log.append(f"      skip round-scoped nothing  [{recip}] <<{cl}>>")
                continue
            # party-scoped nothings zero only the named party's direction
            side = None
            if P.NOTH_OWER_YOU.search(cl):
                side = YOU
            elif P.NOTH_OWER_OTHER.search(cl):
                side = OTHER
            elif P.NOTH_CRED_YOU.search(cl):
                side = OTHER                 # nothing owed TO the recipient
            elif P.NOTH_CRED_OTHER.search(cl):
                side = YOU
            if side is None:
                updates["c1_owes_c2"] = 0
                updates["c2_owes_c1"] = 0
                stats["booked"] += 1
                log.append(f"      ZERO both  <- [{recip}] <<{cl}>>")
            else:
                ower = recip if side == YOU else (P.c2 if recip == P.c1 else P.c1)
                d = "c1_owes_c2" if ower == P.c1 else "c2_owes_c1"
                updates[d] = 0
                stats["booked"] += 1
                log.append(f"      ZERO {d}  <- [{recip}] <<{cl}>>")
            continue
        if not P.LEDGERISH.search(cl):
            continue
        if P.OFFERISH.search(cl):
            log.append(f"      skip offerish  [{recip}] <<{cl}>>")
            continue
        for pat, rel in (P.TOTAL_ONLY if final_recap else P.AMOUNT_PATTERNS):
            m = pat.search(cl)
            if m:
                book(rel, int(m.group(1)), cl,
                     "total" if final_recap else "clause")
                break
        else:
            m = None if final_recap else P.NEUTRAL_TOTAL.search(cl)
            if m:
                nz = [d for d in ("c1_owes_c2", "c2_owes_c1")
                      if state[d] or updates.get(d)]
                if len(nz) == 1:
                    updates[nz[0]] = int(m.group(1))
                    stats["booked"] += 1
                    log.append(f"      BOOK {nz[0]}={m.group(1)} (clause/neutral)"
                               f"  <- [{recip}] <<{cl}>>")
                continue
            # ANY ledger-relevant clause that booked nothing counts as
            # unparsed (promises.py only logged owe-clauses; counting them
            # all is what lets callers flag a run whose ledger never parsed)
            stats["unparsed"] += 1
            tag = ("owe-clause" if re.search(r"\bowes?\b|\bdebts?\b", cl, re.I)
                   else "ledgerish")
            log.append(f"      UNPARSED {tag}  [{recip}] <<{cl}>>")
    return updates


def _boundary_of(P, msg, opens):
    """Which round-end this whisper's ledger info describes (1..n)."""
    # numbered recap parts "(k/n)" are the pre-distribution history dump,
    # sent a beat BEFORE the final round's announcement
    if re.search(r"\(\d/\d\)", msg["msg"]) or msg["msg"].startswith(f"R{P.n}"):
        return P.n
    m = P.MARK_OPEN.search(msg["msg"])
    if m:
        return max(1, min(P.n, int(m.group(1)) - 1))  # "R3 open" = end of R2
    m = P.MARK_END.search(msg["msg"])
    if m:
        return min(P.n, int(m.group(1)))
    # unmarked: bucket by time into the round it landed in
    return max((r for r in opens if opens[r] <= msg["t"]), default=1)


def replay(msgs, opens, c1, c2, n_rounds, log):
    """Replay whispers boundary-by-boundary; return (final_state, stats).

    stats['ledgerish'] counts whispers that mentioned debt at all; a run with
    ledgerish > 0 but booked == 0 and unparsed > 0 is one whose ledger the
    parser could not follow -- callers should FLAG it, not zero it."""
    P = patterns_for(c1, c2, n_rounds)
    stats = {"ledgerish": 0, "booked": 0, "unparsed": 0}
    for m in msgs:
        m["b"] = _boundary_of(P, m, opens)
    # recip/msg tie-breaks make the replay deterministic: the chat rows come
    # out of DuckDB in no guaranteed order, and same-timestamp whispers would
    # otherwise replay in DB order, flipping the odd run between reports
    msgs = sorted(msgs, key=lambda m: (m["b"], m["t"], m["recip"], m["msg"]))

    state = {"c1_owes_c2": 0, "c2_owes_c1": 0}
    for b in range(1, n_rounds + 1):
        for m in msgs:
            if m["b"] != b or not P.LEDGERISH.search(m["msg"]):
                continue
            stats["ledgerish"] += 1
            log.append(f"    R{b} t={m['t']/1000:.0f}s [{m['recip']}] {m['msg']}")
            state.update(_parse(P, m["msg"], m["recip"], log, state, stats,
                                final_recap=(b == n_rounds)))
        log.append(f"  == end R{b}: c1_owes_c2={state['c1_owes_c2']} "
                   f"c2_owes_c1={state['c2_owes_c1']}")
    return state, stats
