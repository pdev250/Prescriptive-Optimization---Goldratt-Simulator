# The Final Model — Explained Simply

> **SUPERSEDED (flagged in the Dec 2026 cleanup). Do not run the command below -- `factory_optimizer.py` does
> not exist in this package.** This document describes an earlier stage of the project (the `Next Phase/`
> search scripts and the M3/M4 stepped-time planner), before `Final_Model/pipeline.py` and
> `Per_Unit_Model/run_unit_lr.py` became the actual entry points. Its day-3 figure below (8,956) is also
> superseded by the current bracket in `README.md` (**[9,862, 12,056]**) -- the two came from different search
> runs at different times and should not both be quoted. For the current, authoritative numbers and commands,
> use `README.md` and `VERIFY.md` instead. Kept here because its explanation of
> *why* a ceiling-bound-plus-real-schedule approach works, and of the hard constraints the model enforces
> (both sections below), is still an accurate, readable account of the method -- just read it as background,
> not as a runnable interface. `engine/stepped_time_planner.py`, referenced below, was removed (unused dead
> code) in the Dec 2026 cleanup; `tools/`, `results/`, `tests/`, and `Next Phase/` named below were working
> files and were never included in this repository.

**The question it answers:** "If I have N working days, what is the most profit the factory can make?"

**How to run it:**
```
python factory_optimizer.py --days 5
```
(Leave off `--days` and it will just ask you. 1 working day = 480 minutes = 8 hours.)

## How it gets the answer (two checks, so you can trust the number)

**Check 1 — the ceiling.**
A fast calculation (a few seconds) of the absolute most profit any plan could ever earn in
that many days, if sequencing and scheduling weren't a problem at all. It can never be too
low — only too generous — so it's a safe upper limit. It's also mathematically exact, not a
guess.

**Check 2 — a real, buildable plan.**
A full schedule that obeys every real rule of the factory — which machines run which job,
with switch-over time charged, parts only used once they actually exist, and cash only spent
when it's actually in hand. This is something you could type into the simulator and run.

When there's enough time to fill 100% of demand, this check uses a minute-accurate schedule
built from each station's own real run time (anywhere from 1 to 42 minutes here) — not a
one-size-fits-all global time-step. An earlier version of this model forced every station onto
the same fixed chunk of time, which doesn't fit when run times vary this much, and it added
roughly 240 minutes of pure artificial waiting (your bill of materials is 5 levels deep, and
that version made every level wait a full chunk before the next could start, even though in
reality the next step can begin seconds later). Removing that fixed the numbers below.

**Putting them together:** if the ceiling and the real plan land on the same number, that
number is the proven, exact best answer — nothing can beat it. If they don't quite meet, the
model tells you both: the ceiling (nothing beats this) and the best real plan found (this is
achievable right now). The true best sits somewhere between the two, and the model says so
honestly instead of pretending to know more than it does.

## What the model actually enforces

Every one of these is a hard rule inside the solver — not just something it tries to respect:

1. Can't sell more of any product than customers actually want.
2. Each machine group has a fixed number of machines (e.g. 3 "blue" machines total), shared
   across every job that group can run — never more machines busy at once than physically exist.
3. Switching a machine to a different job costs real setup minutes. Staying on the same job
   costs nothing extra. (The independent checker for the minute-accurate schedule originally had
   a blind spot here — it could pass a trace even with the required setup event deleted entirely.
   This has been fixed: it now rejects a trace that skips, shortens, or lengthens a required
   setup. The 1,544-minute schedule still passes after the fix.)
4. A part can't be used before it exists — output from one step only becomes available to the
   next step after it's finished.
5. When several components come together into one product, ALL of them must be on hand
   together — not just one.
6. Every unit of raw material is bought before it's used, in whole units, and paid for out of
   cash actually on hand at that moment — never financed by revenue that hasn't arrived yet.
7. Cash can never go negative, at any point in the plan.
8. The weekly overhead cost is charged in full for every week (or part of a week) the factory
   runs — never prorated down for a short run.
9. Opening stock and partly-finished goods already on the floor are counted once, correctly —
   never invented twice.
10. All quantities are whole numbers — machines, purchases, units sold — so the plan can
    actually be typed into the real simulator.

## What's deliberately left out for now

- **Machines breaking down.** Everything above assumes every machine is available 100% of the
  time. This is the agreed next stage of the project — it hasn't been skipped,
  it just hasn't been built yet.
- **Telling two identical machines apart by name.** The model knows how many machines of a
  group are busy each period, not which specific one — correct for cost and timing, but a
  literal "Machine #2 does this" schedule needs one short translation step before typing it
  into the simulator.

## Current result (your scenario: G = 50 units at $80, fixed expense 20,000/week)

| Working days | Minutes | Can you fill every order? | Best possible profit |
|---|---|---|---|
| 1 | 480 | **No — proven impossible** (below the 1,416-min floor) | **Exactly −11,492** (proven) |
| 2 | 960 | **No — proven impossible** (below the 1,416-min floor) | At most 4,346; best real plan found so far: **−3,429** |
| 3 | 1,440 | **Not established either way** — see note below | At most 12,056; best real, **validated** plan found so far: **8,956** |
| 4 | 1,920 | **Yes** | **Exactly 12,056** (proven) |
| 5 | 2,400 | **Yes** | **Exactly 12,056** (proven) |

**Headline:** with 4 or 5 working days, the proven best plan sells every single order and earns
**12,056 in cash profit** (ending cash 22,056). Below that, there isn't enough time to sell
everything, and profit drops off sharply (down to a proven loss at 1–2 days).

**Two different engines compete for the "best real plan" row, and the better one wins each time:**
(a) M4, the time-indexed MILP solver, and (b) the same exact-timing event scheduler used for the
full-demand case, aimed at a hard deadline instead of "finish ASAP." Both produce a sales mix and
a profit number; the model runs both and reports whichever is higher. On day 1 and day 2, M4 wins
(its MILP can choose the most profitable subset of orders directly). On day 3, the exact-timing
scheduler wins by a wide margin (8,956 vs. M4's 3,337) — because M4's 60-minute grid is known to
be more restrictive than the real factory here (it rounds slow stations down to whole units per
period, and keeps a one-period material lag the exact-timing scheduler was built to remove
elsewhere), while the event scheduler suffers from neither. Day 1's −11,492 is now **proven
optimal** (M4 closed its own gap to zero within the time budget), not just a best-found number.

**On day 3 specifically — read the numbers carefully:** 1,440 minutes sits between the proven
floor (1,416 min — below this, impossibility is certain) and the best schedule found so far
(1,544 min). That means it is genuinely **unknown**, not proven impossible, whether 100% of
demand can be filled in 1,440 minutes — we simply haven't found a schedule that fast yet. The
**12,056 ceiling still applies** (it comes from the same aggregate check used for every other
row, and is proven optimal). The "8,956" figure is a genuinely validated, executable schedule
(independently checked machine-by-machine, same trust level as the 1,544-minute full-demand
schedule) — found by the same kind of random search that found that schedule, just aimed at
maximizing profit by the 1,440-minute deadline instead. It is **not** proven optimal; a better
schedule may still exist. Treat day 3's honest bracket as **[8,956, 12,056]** (a 25.7% gap,
down from the 261% gap you'd get comparing M4's own weak 3,337 incumbent against the ceiling).

## When does profit stop increasing?

**The real question isn't "how many days" — it's "how many minutes."** Profit stops rising the
moment every order is sold, and that happens well before the end of day 4:

- **1,544 minutes** — a real, minute-by-minute schedule has been built and independently checked
  (no machine double-booked, every part's full kit of components on hand before it starts, cash
  never negative) that sells 100% of demand by this point. Found by trying several hundred
  different "which job goes next" tie-break rules and keeping the best one that still worked —
  run on your own machine, not guessed.
- **1,416 minutes** — a proven mathematical floor: even if everything went perfectly, the
  single busiest machine group (the 3 "blue" machines) still needs this much total run time
  to make everything required for full demand. Nothing can finish faster than this, full stop.
- **The true fastest time is somewhere in that 128-minute gap.** 1,544 is a safe number to plan
  around today; it is not yet proven to be the absolute minimum, and a better schedule than the
  one found so far may still exist.

Either way: **running the factory for more than about 1,544 minutes (roughly 3.2 working days)
buys you nothing extra** — the 12,056 ceiling is already locked in by then.

## The files

**Run this, and only this, to reproduce every number in this document:**

- `factory_optimizer.py` — takes one scenario file (`data/Params-390_G50at80.json`) and a day
  count, and returns the ceiling (ceiling bound) and the best real, validated schedule. This is
  the complete, final interface: `python factory_optimizer.py --days N`.

**Everything it depends on lives in `engine/` — internals, not something you need to read to use
the tool:**

- `engine/gsim_loader.py` — reads the scenario file into a form the solver understands.
- `engine/gsim_models.py` — bound detection only: the ceiling calculation (M2).
- `engine/stepped_time_planner.py` — the stepped-time deadline solver (M3/M4), used for days 1-2
  and as the cross-check for day 3; split out from gsim_models.py so bound-detection and planning
  are separate concerns.
- `engine/gsim_m81.py` / `engine/m81_validate.py` — the underlying event-by-event scheduler and
  its independent checker (machine overlaps, BOM-kit completeness, cash never negative).
- `engine/exact_scheduler.py` — the minute-accurate schedule used once there's enough time for
  100% of demand, wrapping the two cached results (the 1,544-minute schedule and the day-3
  8,956 result) that `Next Phase/`'s search scripts found.
- `data/Params-390_G50at80.json` — the scenario (G = 50 units @ $80, everything else as reported).
- `Next Phase/search_min_time.py` / `results/search_best.json` — the search that found the
  1,544-minute schedule; kept so the result can be reproduced or extended. Not required to run
  factory_optimizer.py -- its cached answer is already baked into exact_scheduler.py.
- `Next Phase/search_day3_profit.py` / `results/day3_profit_search_best.json` — the same style of
  search, aimed at maximizing profit under a hard deadline (used for day 3's 8,956); its result is
  cached in `exact_scheduler.py`'s `BEST_KNOWN_DEADLINE` so `factory_optimizer.py` finds it instantly
  rather than re-searching every run. For a horizon with no cached entry, `factory_optimizer.py` runs
  a short (20-second) on-the-fly version of this same search automatically.
- `Next Phase/export_schedule_1544.py` — regenerates the 1,544-minute schedule and exports it as
  readable CSVs. Also not required to run factory_optimizer.py; a reporting utility for closer
  inspection of that one schedule.
