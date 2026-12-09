# Per_Unit_Model/  —  Phase 3: the non-time-indexed per-unit model

The scheduling model behind the Phase-3 approach: every produced unit is its own object with a
continuous completion time (no clock grid), machines are vehicles routed between stations, setup = travel time.

> **This file's "Update 24 Nov" / "Update 25 Nov" sections below are a historical record of the pooled-arcs and
> arc-pruning work as it happened -- still accurate for what they describe, but not the current model. A 4 Dec
> 2026 review ("v6") folded material-readiness and tightened big-M into the core model (on by default), removed
> `--demand-cuts` as redundant, and added `lexi.py` and `unit_model_reference.py` (below). See
> `docs/CHANGELOG_v6.md` for the full v6 account, `docs/V6_Formulation.md` for the current clean-notation
> formulation, and `VERIFY.md` / `RUN_LIST.txt` at the project root for current expected numbers.

## Files
| File | What it is |
|---|---|
| `unit_model.py` | the v6 core model: data-derived sizing (`unit_bounds`), the MILP (`build_unit_model`) with material-readiness and tightened big-M built in by default, and the independent replay checker (`extract_and_verify`) |
| `unit_model_reference.py` | frozen pre-v6 reference build (points 1+2 of the v6 review applied, tightening flags off) kept for A/B validation -- see `docs/CHANGELOG_v6.md` |
| `ledger.py` | reconciliation: cash event stream, per-sold-unit trace back to raw purchases, per-station balance and leftovers |
| `lexi.py` | 3-stage lexicographic driver (maximise profit, then minimise setup, then minimise WIP-time/flow) -- v6, see `docs/CHANGELOG_v6.md` Sec. 6 |
| `run_unit_lr.py` | solve one Params file and print the schedule, the replay check and the ledger |
| `time_indexed_check.py` | a *different* SCIP model (1-minute grid) used only as an independent cross-check; handles WIP, not setups |
| `run_lr_suite.py` | run the whole toy suite through both models and print one comparison table |
| `export_exact_schedules.py` / `build_exact_schedules_js.py` | export a solved toy's schedule for the simulator Co-Pilot panel (`simulator/copilot/exact/json/`) |
| `Per_Unit_Model_Report.(md/pdf)` | the formal write-up: inspiration, variables, constraints, sizing proof, audit, weaknesses, path forward |
| `Comparison_Analysis.(md/pdf)` | the full results table and read-across |

## How to run (from the project root, so `engine/` is importable)
```
python Per_Unit_Model\run_unit_lr.py --params Toy_Test_Models\Params-LR1_base.json --horizon 62 --expect 880
python Per_Unit_Model\time_indexed_check.py --params Toy_Test_Models\Params-LR3_cash.json --horizon 62 --expect 800
python Per_Unit_Model\run_lr_suite.py                # whole suite, both models
python Per_Unit_Model\run_lr_suite.py --skip-unit    # time-indexed column only (seconds)
```
Flags on `run_unit_lr.py`: `--time` (solver seconds), `--cash` (override opening cash), `--slack N`
(add N spare units per station — a bound audit), `--fixed` (override the fixed expense), `--plain`
(default SCIP settings instead of the tuned search order).

SCIP / PySCIPOpt only. (Pre-v6 state: 13 of the then 14 LR scenarios solved to proven optimality; see `docs/CHANGELOG_v6.md` Sec. 3 and 10, and `VERIFY.md`, for the current post-v6 toy-suite status.)

## Update 24 Nov: pooled machine arcs (model is smaller AND faster)
`unit_model.py` used to build the whole arc set once per machine (`x[g, m, u, v]` for every machine `m`). Identical machines
are interchangeable, so those copies were pure symmetry. Now (`pooled=True`, default) there is **one arc set per group**, at
most M route starts, in-degree = out-degree = a[v]; because time strictly increases along an arc the arcs decompose into at
most M machine routes -- identical feasible schedules.
A first pooled version was *slower* (LR1: 130 s vs 15 s; LP weaker without the per-machine structure). Fix = one valid cut
(`mcut=True`): with M machines, unit j of a station cannot start before unit j-M of the same station has finished.
Validation (all hand-derived optima, independent check PASS): LR1 x2, LR2, LR4, LR5, LR6, LR7, LR8 (both cash cases),
LR9, LR10, LR11 -> all MATCH; LR3 not yet closed within 165 s (old model: 621 s) -- run in own terminal.
Solve times old -> new: LR8 235 s -> 31 s, LR5 305 s -> 24 s (file also changed), LR1 15 s -> 17 s, LR4 3.8 s -> 1.1 s.
Full plant (H=1920): machine arcs 20.7M -> 7.3M. Original available with `--unpooled` (A/B). `--build-only` prints size/memory.


## Update 25 Nov: arc pruning tried, measured, ruled out (for this plant's structure)
Tried `--prune-arcs` (opt-in, `unit_model.build_unit_model(prune_arcs=True)`): skip creating `x[u,v]` when
u's earliest possible finish (+ setup) already exceeds v's latest possible start -- a valid, exact elimination
(never discards a feasible/optimal arc), not a relaxation.
**Validated:** all 12 solvable toy cases (LR1 x2, LR2, LR4-LR11) still MATCH their hand-derived optima exactly
with it on (LR3 excluded -- separately known not to close in reasonable time, with or without this).
**Measured on the real plant (H=120, build-only):** x count 1,033,544 -> 1,033,544. **Zero arcs pruned.**
Why: every machine group here is one process STAGE across product lines (group 0 = {A9..H9}, group 4 =
{B3..G3}, etc. -- see the group listing in `engine`/`data`), so every station sharing a group has a near-identical
L/T window by construction. There is no cross-station time separation for this kind of bound to exploit.
Kept in the code (opt-in, off by default, zero behaviour change unless passed) since it's correct and may help a
differently-structured instance later; not worth pursuing further for *this* plant's group structure.
**If revisited:** the more promising lever is a PER-UNIT (not per-station) bound using unit index + machine
count, the same idea behind `mcut` (unit j of a station can't start before unit j-M has finished) -- that
creates separation WITHIN a group's same-stage stations based on queueing position, which this attempt did not
use. Not yet built; would need its own toy validation before trusting it.

## Update 25 Nov (cont'd): queue-position refinement -- small real gain, not the fix
Built the "queue position" follow-up flagged above: `--prune-arcs` now computes each unit's earliest-ready
time from its OWN position in its station's queue -- `ready[s,j] = L[s] + floor(j/M)*proc[s]` (M = machines
in that station's group) -- instead of the flat `L[s]` used before. This is exact, not a heuristic: it's the
same bound the existing `mcut` cut already enforces as a hard constraint (unit j can't start before unit
j-M of the same station finishes), just reused here as a tighter number for the arc-pruning test. Verified
it's sound to use even when a unit doesn't end up existing in the final schedule -- existence is "nested"
(`a[s,j] <= a[s,j-1]`: later units existing forces all earlier ones to exist too), so the chain behind this
bound is never vacuous when it's actually needed. A mirror "latest finish" tightening for the OTHER side of
the pair (v's latest start) was considered and dropped: existence is NOT nested in that direction, so it
would silently assume later units exist when they might not, which is not valid -- only the earliest-ready
(forward) side was tightened; the v-side bound is unchanged.
**Validated:** the toy cases current at the time all still MATCH exactly with `--prune-arcs` on (the suite has since grown to LR1-LR14).
**Measured on the real plant (H=120, build-only):** x count 1,033,544 -> 1,010,795 -- **22,749 arcs
pruned (2.2%)**. Non-zero this time, unlike the first attempt, because this bound separates units by their
own queue position WITHIN a station rather than by station-level window (which the first attempt showed
doesn't exist here). Build time did not improve (18.0s -> 28.5s) -- the per-pair check itself costs more
than the 2.2% fewer variables saves during the BUILD phase; peak memory dropped slightly (2.53GB -> 2.49GB).
Whether this helps the actual bottleneck (SOLVE time on a full-size, full-horizon model) is unmeasured --
the real plant doesn't solve to completion in a quick test at any horizon tried so far, with or without this.
**Bottom line:** real but modest. Not a fix for the full-plant build/solve cost, which is still dominated by
the sheer number of (station, unit, candidate-successor) triples at full horizon -- that's a sizing property
of this exact formulation, and pruning arcs further would need a materially different idea
(e.g. the cumulative/"energetic" OR-theory bound mentioned below) to move the needle more.

## Update 25 Nov (cont'd, PM): same pruning technique applied to material routing (`r`) -- tiny, real
Pranav specifically flagged the material side ("one mapping, converges into the final product") as a
place to look. Investigated a full reformulation first (replace `r[i,q,c,k]` for fan-out nodes with a
coarser per-(supply-unit, destination-STATION) binary, dropping the consumer-index dimension entirely)
but found a genuine subtlety: unlike single-consumer nodes (where the exchange-argument pairing is
forced, no real choice), a fan-out node's allocation across destinations is a real economic decision
(different downstream products, different prices) and exact timing feasibility across interleaved
destinations needs more machinery than the existing per-(q,c,k) indicator already provides. Didn't trust
that enough to ship it today, so built the safe version instead: the SAME exact, already-validated
pruning technique as the machine-arc work, applied to `r[i,q,c,k]` -- skip creating it when the supply
unit's position-tightened ready time already exceeds the destination station's flat latest-start bound
(same two bounds as the `x` pruning, same soundness argument). All-or-nothing per (q, c) pair (not
per-k), for the same reason the `x` pruning couldn't tighten both sides: existence isn't monotonic
upward, so only the supply (`q`) side gets position-tightened, the destination side stays flat.
**One guard the pruning requires:** the downstream demand-equality constraint
(`sum_qi r[i,qi,c,k] == coef*a[c,k]`) must skip pruned keys, so it carries a membership test
(`if (i,qi,c,k) in r`). LR6_sell_or_continue exercises exactly this path and re-validated.
**Validated:** all 12 solvable toy cases match exactly, including the two structurally relevant ones
(LR4_fanout, LR8_diamond_cash -- both exercise multi-consumer nodes directly).
**Measured on the real plant (H=120, build-only):** `r` count 112,351 -> 111,493 -- **858 pruned
(0.76%)**. Traced exactly why it's this small: pruning only fires where a destination station has a
genuinely tight window -- the slow, low-volume stage-9 products (B9, D9, F9, H9: proc 30-42 min, so few
units fit and the window is squeezed to roughly the last third of the horizon) -- and only for the
late-indexed (high position-count) supply units of their stage-6 feeders (A6, E6, G6). Every other
destination (the fast, high-volume stage-9 products, which hold most of the `r` variables) has a window
wide enough that no supply unit's tightened ready time ever exceeds it. Same root cause as the `x`-side
finding: this plant's structure doesn't offer much separation for a bound of this kind to exploit, except
at its few genuine bottleneck products.
**Bottom line:** real and correctly validated -- but negligible next to the 1.15M-variable model
(`r` is already only 10% of variables; this removes well under 1% of that 10%). Does not change the
build/solve-cost picture. The deeper reformulation flagged above (coarser per-destination-station
allocation with a proper cumulative/Hall-style timing argument) remains the one idea that could matter
materially here, and remains unbuilt -- it needs careful construction, not a rushed version, before
trusting it on a submission.
