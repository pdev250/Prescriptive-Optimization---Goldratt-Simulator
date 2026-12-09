# The End-to-End Pipeline: Params-390 Certified From a Blank Page in 0.15 Seconds

> Note: some files named in this document (for example `tools/`, `results/`, `tests/` and earlier handoff notes) were working files and are not included in this repository. The code and data referenced by `README.md` and `VERIFY.md` are all present.

**Goldratt factory optimisation — the completed architecture**
SCIP / PySCIPOpt only. Supersedes the "borrowed-from-M8" caveat of the previous Final-Model write-up.

---

## 1. What changed since the last write-up

The previous certification of 12,056 had one honest asterisk: the schedule's machine **sequence was
borrowed from M8**, a 41-minute slot-MILP solved earlier — so "fraction of a second" was true of the
proof, not of the whole pipeline. That asterisk is now removed. The pipeline below runs **from a blank
page to a certified-optimal, cash-feasible, executable schedule for the full plant in 0.15 seconds**,
with no M8, no per-unit MILP, and no large model of any kind in the loop. M8 is kept only as an
alternative, pluggable sequence source — and both sources, run through the identical validator,
certify the same 12,056.

## 2. The architecture (one command, four stages, all swappable)

```
python Final_Model/pipeline.py --params data/Params-390_G50at80.json --horizon 2400 --provider greedy
```

| Stage | Mechanism | Time-indexed? | Wall-clock (390) | Provenance |
|---|---|---|---|---|
| 1 PLAN (drum) | aggregate quantity MILP, ~50 vars | no | < 0.01 s | self-contained; proves the profit ceiling |
| 2 SEQUENCE | pluggable `SequenceProvider` | no | 0.03 s (greedy) | **greedy: self-contained** · m8: borrowed (2,486 s solve, kept as reference) |
| 3 EXECUTE | discrete-event simulation — zero decision variables | no (clock only) | 0.01 s | validates every provider identically |
| 4 CERTIFY | executed profit vs. ceiling | no | 0.00 s | equal ⇒ optimality proven |

This table is the **honesty ledger** the pipeline prints on every run: mechanism, wall-clock and
provenance per stage, so no dependency or minute is ever implicit. Swapping a provider changes one
row's provenance — never the architecture.

**On the time-index question** (the apparent contradiction, resolved): a *time-indexed model* means
solver variables indexed by time period, whose count grows with the horizon — the approach this
project set aside. **No stage above is that.** Stages 1–2 contain no time variables at all; stage 3 is a
simulator, which uses a clock to *evaluate* a finished schedule the way a stopwatch evaluates a race —
there is no optimisation over time periods anywhere. The pipeline is non-time-indexed end to end.

## 3. The result on the full plant

| | greedy provider (self-contained) | m8 provider (borrowed) |
|---|---:|---:|
| profit | **12,056 — CERTIFIED OPTIMAL** | 12,056 — certified |
| cash floor (opening 10,000) | **9,923** | 8,916 at min 113 |
| makespan | within the 2,400-min week | 1,544 min |
| units | all 5,643 started & completed | all 5,643 |
| end-to-end wall-clock | **0.15 s** | ~1 s + the prior 2,486 s solve |

Certification logic: the drum proves no schedule can exceed 12,056; the executed schedule attains
12,056 with cash ≥ 0 at every instant; therefore 12,056 is the optimum. The answer to "how long does
your model take on the real plant?" is now simply: **0.15 seconds, all inclusive.**

## 4. What Track B found: a better split of the problem

Asked to look for an approach "not explored, or explored in the wrong way," the conclusion points at
the split of the problem: **the gain comes from asking the two questions separately.** Earlier attempts (time-
indexed, M8 slots, the monolithic per-unit MILP) fused two questions into one giant model: *how much
to make* (an easy, tiny problem — the drum answers it in milliseconds) and *can it be executed with
cash never negative* (a feasibility question a simulator answers natively). Separated, the full plant
needs no large MILP at all.

The first greedy dispatcher also failed in an instructive way: given cash and a free machine, it
bought raw material whenever it could — and died exactly like an unmanaged factory, with **14,600
spent, unmatched parts piled mid-line, cash at 1, and only 40 units sold**. The fix was not more
optimisation but Goldratt's own rope: **release material only in balance with what downstream
converts** (dispatch the station furthest behind its pinned quantity). With the rope, the same
dispatcher certifies the plant. The final provider runs two dispatch rules — *balance* (the rope, what
the loaded plant needs) and *finish* (setup-sticky chain-finishing, what tight short horizons need) —
and keeps the better execution; both cost milliseconds.

## 5. Division of labour with the per-unit MILP (the methodology deliverable)

The pipeline's own suite run (`--suite`), all on the same command:

| Case | Ceiling | Greedy pipeline | Certified? | Per-unit MILP optimum |
|---|---:|---:|---|---:|
| LR1 (57 / 62), LR2, LR4, LR7, LR9, LR10, LR11 | — | = ceiling | **YES, instantly** | agrees |
| **Params-390 (full plant)** | 12,056 | **12,056** | **YES, 0.15 s** | (open at full scale) |
| LR3 cash-tight | 880 | 780 | no | **800** (proven) |
| LR5 coefficient | 990 | 870 | no | **990** (proven) |
| LR6 sell-or-continue | 540 | 460 | no | **505** (proven) |
| LR8 diamond (cash 40 / ample) | 590 | 520 | no | **540 / 590** (proven) |

The pattern is the deliverable's story: **when the ceiling is attainable, the pipeline certifies it in
milliseconds; when fine timing or cash-in-time genuinely decides the answer, no greedy rule suffices
and the per-unit MILP — the non-time-indexed methodology — is the instrument that closes
the case, as it provably does on every such toy.** The two are a hierarchy, not competitors: drum for
the ceiling, dispatcher for the plant-scale schedule, per-unit MILP for the surgically hard cases.

## 6. Remaining open items (unchanged in substance, now sharper)

1. **Per-unit MILP at full 390 scale** stays the methodology stretch goal (pin quantities from the
   drum, decompose by group, O(n) cash layer, warm-start from the pipeline's schedule). The *answer*
   no longer depends on it; the demonstration value remains.
2. **The real simulator has still never been run** on any LR file — all conventions (revenue at
   completion, raw at purchase, fixed charge, zero salvage, failures ignored) are ours. With every
   group under 60% load, machine failures (MTTF 1000 / MTTR 10 in the data) should dent, not destroy,
   the 12,056 — untested.
3. The greedy fallthrough cases above are honest gaps by design, not defects: each is already solved
   to proven optimality by the per-unit layer.

## 7. Files

| File | Role |
|---|---|
| `pipeline.py` | the one-command pipeline: plan → sequence → execute → certify, plus `--suite` and the printed honesty ledger |
| `providers.py` | `SequenceProvider` implementations: `greedy` (self-contained, two-rule portfolio), `m8` (borrowed reference), `perunit` (adapter for the solved per-unit MILP) |
| `executor.py` | the single cash-pulled validator every provider is judged through |
| `bottleneck_model.py` | the drum (stage 1), unchanged |
| earlier `cash_safe_repair.py`, `repaired_schedule_390*.csv` | the M8-path artefacts, retained as the reference schedule |


---

# Part II — Completion run: the per-unit MILP wired in, and the intractability frontier measured

## 8. The per-unit MILP is now a first-class provider (automatic handoff)

`--provider perunit` solves the per-unit model, extracts each machine's route and the
model's own sell decisions, and replays them through the SAME executor as every other provider. In
`--suite --full` mode, every case the greedy pipeline cannot certify is handed to it AUTOMATICALLY,
and the better result is kept. A new certificate category covers the cash-bound cases: when the
per-unit MILP PROVES an optimum below the drum ceiling, the pipeline certifies that value and states
why the ceiling is unattainable.

Final suite, one command (`python Final_Model/pipeline.py --suite --full`):

| Case | Ceiling | Pipeline result | Certified by |
|---|---:|---:|---|
| LR1 (57/62), LR2, LR4, LR7, LR9, LR10, LR11, **full plant 390** | — | = ceiling | greedy pipeline, instantly |
| LR5 coefficient | 990 | **990** | per-unit MILP handoff, proven (202 s) |
| LR8 diamond, ample cash | 590 | **590** | per-unit MILP handoff, proven (9 s) |
| LR8 diamond, cash 40 | 590 | **540** | per-unit MILP handoff, proven — certificate states the ceiling is unattainable (cash floor hits 0) |
| LR3 cash-tight | 880 | 780 kept (greedy) | per-unit optimum **800** established earlier (621 s proof); this run's 700 s budget found only 700 |
| LR6 sell-or-continue | 540 | 460 kept (greedy) | per-unit optimum **505** established earlier; this run's budget found 425 |

**12 of 14 scenarios certified end-to-end by the one-command pipeline**; the last two carry proven
optima from the recorded earlier runs (SCIP solve times on these are strongly machine-load dependent —
the 800 on LR3 took 621 s once and exceeded 700 s another day; the honest fix is a longer `--putime`,
not a different number).

## 9. Where the per-unit monolith actually becomes intractable (measured, not asserted)

Unit counts and machine-arc binaries of the per-unit model on the REAL plant, derived from the data:

| Horizon | units | arc binaries | outcome |
|---:|---:|---:|---|
| 30 min | 412 | 113k | builds (109k vars); **no incumbent in 700 s** (bound 1,869 vs ceiling 1,775) |
| 45 min | 768 | 396k | builds (375k vars); **no incumbent in 700 s** |
| 60 min | 1,104 | 817k | not attempted — strictly harder |
| full week | 5,643 | **23.1M** | out of reach as a monolith |

This settles the scaling question with numbers: the per-unit formulation is the precision instrument
for the small, genuinely timing-bound cases (where it is the ONLY one of our tools that can prove the
answer), and it is not — and does not need to be — the vehicle for the full plant, which the pipeline
certifies in 0.18 s. The one promising route left for per-unit-at-scale is warm-starting it from the
pipeline's executed schedule (a known-feasible incumbent would fix exactly what failed here); that is
the clearly-named next step, not a claim.

## 10. Housekeeping (so a reviewer sees one project, not six experiments)

The project root holds the code folders (`engine/`, `Per_Unit_Model/`, `Final_Model/`, `CPP_Model/`, `Copilot/`, `simulator/`), the scenario folders (`data/`, `Toy_Test_Models/`), `Reports/`, and `docs/` (handover, changelog and formulation notes). `README.md` is the entry point and `VERIFY.md` lists the checks in order.

## 11. Status after this run

Done: the end-to-end non-time-indexed pipeline (certified full plant, 0.15–0.4 s), the per-unit MILP
integrated as provider + automatic handoff with its own certificate path, the measured intractability
frontier, and the cleaned, indexed repository. Open, unchanged and explicit: validation against the
real simulator (skipped by decision), and warm-started per-unit-at-scale as the methodology stretch.


---

# Part III — Minimum completion time (the makespan bracket)

Profit needed the week; this asks how little of the week the 12,056 plan actually needs.

**Proven lower bound (milliseconds).** Every machine group's units must fit between the group's
earliest possible start and the downstream tail before the last sale:
`M >= L_min(g) + load(g)/machines(g) + T_min(g)`. The binding group is the drum, group 0:
4,247 machine-minutes on 3 machines -> **no schedule of the full-demand plan, cash-safe or not, can
finish before minute 1,416.**

**Best schedules found (all through the same cash-pulled executor, full plant):**

| Sequence source | makespan | profit | cash floor | note |
|---|---:|---:|---:|---|
| greedy-balance (rope) | 2,021 | 12,056 | 9,923 | pays too many 15-min changeovers |
| greedy-drum hybrid (big batches on the drum group only) | 1,979 | 12,056 | 9,923 | best pure-dispatch result |
| greedy-batch (big batches everywhere) | 2,210 | 12,056 | 2,336 | batching starves the flow AND strains cash |
| greedy-finish / sticky (no rope) | — | fails | 1 | the unroped cash collapse, again |
| **M8 sequence (41-min profit MILP)** | **1,544** | 12,056 | 8,916 | champion |
| archived makespan-OBJECTIVE M8 (90-min solve) | 1,544 after replay | 12,056 | 8,916 | its own incumbent was 2,235 with a vacuous dual bound -- the makespan MILP is *harder* than the profit MILP |

**Certified bracket: the minimum completion time lies in [1,416, 1,544] — the best schedule is within
9.0% of the proven floor.** Instructive asymmetry: for *profit*, millisecond dispatch matches the
41-minute MILP exactly (both 12,056, because idle time is free); for *minimum time*, the optimised
sequencing genuinely earns its solve time — no dispatch rule got closer than 1,979. Closing the last
128 minutes would take real sequencing optimisation (a makespan-objective per-unit or slot model with
a working bound — the archived attempt shows that is a hard MILP in its own right) and is left as
named future work. After minute 1,544 the factory is *optimally idle*: demand is exhausted and zero
salvage makes further production pure loss.

Artefacts: `min_makespan.py` (the bound + the candidate tournament, one command) and
`fastest_schedule_390.csv` (the 1,544-minute schedule, 5,643 unit rows).


---

# Part IV — Short horizons: the 3-day and 4-day questions

The brief for this part was: prove the maximum profit for 4–5 days first (done), then extend the same
rigour to 3 days. Parts I–III only ever certified the full 5-day week. This part answers the 3- and 4-day
questions, including what could **not** be proven.

## 12. What the earlier pipeline showed

Running the unchanged pipeline on shorter horizons gave:

| Horizon | Pipeline result | Problem |
|---|---:|---|
| 4 days (1,920 min) | 9,316, not certified | far below the 12,056 known to be achievable |
| **3 days (1,440 min)** | **−2,508 (a loss)** | started 4,830 units but sold only 341 of 391 |

Three separate causes, found one at a time:

1. **Material was released for work that cannot be sold in time.** The dispatcher pins the full-demand plan and
   buys raw material for all of it. On a short week the downstream stations cannot convert it, so units are made
   and never sold. With zero salvage every such unit is a pure loss. *A natural fix did not work:* refusing to
   start a unit that cannot reach a sale before H changed almost nothing (−2,508 → −2,579), because every started
   unit did finish. The waste is in the **product mix**, not in overruns. (Kept in the code as `tail_aware`,
   off by default — a recorded limit of that fix.)
2. **The profit ceiling is loose at short horizons.** The drum gives 12,056 at every horizon from 1,440 up.
3. **The dispatcher is a weak sequencer.** It needs 1,979–2,021 minutes to finish the full plan; the optimised
   Phase-1 (M8) schedule needs 1,544. On a short week that 28% slack is the whole difference.

## 13. New components

| Component | What it is | Valid? |
|---|---|---|
| **Release-time cuts** (`bottleneck_model.py`) | the k-th unit of a station cannot start before its inputs exist; late-released work must fit in the time left | proven ceiling, only ever tighter |
| **Cumulative relaxation** (`cumulative_bound.py`) | coarse-grid count of units started by each time; capacity of work *completed* by t and precedence at every t. Size depends on stations x H/delta (about 1,300 variables), not on unit count | proven ceiling |
| **Prune-and-replay** (`horizon_planner.py`) | take a full schedule, keep only the sales that complete by H, net out opening WIP with the simulator's MRP logic, drop the rest (their raw material is never bought), replay through the same executor, then hill-climb the number of units kept per product | an executed result, never an estimate |
| **Independent verifier** (`verify_schedule.py`) | re-derives machine timing, setups, material, horizon, cash and profit from the raw schedule rows with no shared code | checks every result |

**How the new ceilings are validated.** A proven upper bound must never fall below a profit that is actually
achieved, so both bounds are tested against the proven optimum of every toy scenario (13 cases). The cumulative
bound counts units starting exactly at a grid time inclusively, which is what keeps it valid on LR8 with ample
cash (proven optimum 590); 13/13 valid. The release-time cuts passed 13/13 first time
and tighten LR6 from 540 to exactly its proven optimum 505.

**How the verifier was validated.** It reproduces the executor's profit on every reported schedule, and it
catches each of four deliberate tamperings (a job started 5 minutes early, over-selling a product, a wrong job
duration, opening cash cut to 300).

## 14. Results on the full plant (Params-390, G = 50 @ 80)

| Horizon | Days | Proven ceiling | Best executed | Sold | Gap | Status |
|---:|---:|---:|---:|---:|---:|---|
| 1,200 | 2.5 | 8,678 | 3,839 | 185/391 | 55.8% | bracket |
| 1,320 | 2.75 | 10,640 | 6,290 | 229/391 | 40.9% | bracket |
| **1,440** | **3** | **12,056** | **9,862** | **331/391** | **18.2%** | **bracket** |
| 1,560 | 3.25 | 12,056 | 12,056 | 391/391 | 0 | **certified optimal** |
| 1,680 | 3.5 | 12,056 | 12,056 | 391/391 | 0 | **certified optimal** |
| **1,920** | **4** | **12,056** | **12,056** | **391/391** | **0** | **certified optimal** |
| 2,400 | 5 | 12,056 | 12,056 | 391/391 | 0 | **certified optimal** |

(A "day" is 480 minutes, so 5 days = the 2,400-minute week. The fixed expense of 20,000 is charged once at the
end of the horizon, as for the full week.) Every row passed the independent verifier; cash never fell below 8,916.

**What the 3-day schedule sells.** A10 72/100, B10 20/20, C10 50/50, D10 40/40, E10 68/95, F10 16/16,
G10 45/50, H10 20/20. The four high-price products (B 420, F 320, H 310, D 300) are served in full; the shortfall
comes only from the cheap products (A, E, G at 80–90). That is what the drum logic says should happen when
capacity is short.

**Compared with earlier 3-day work:** the randomized search in `results/day3_wide_best.json` reached 8,956; this
gives 9,862 (+906). The earlier stepped-time MILP's reported dual bound of 6,951 at 3 days is **not** a valid
ceiling — a feasible 8,956 schedule already exceeded it. Stepped/bucket models are conservative (the same reason
Part III rejected the M9 family), so that number bounds the bucketed model, not the real problem.

## 14a. Three-day figures and M2 bounds by horizon

Three-day figures, with source:

- **9,862**: `horizon_planner.py --horizon-aware`: the week's quota and the borrowed M8 sequence, pruned, cash-pulled replay, hill-climb, independent verification. 331 of 391 sold.
- **12,056**: the M2 ceiling at 1,440 min. An upper bound, not a schedule.
- **−2,508**: an earlier diagnostic from `pipeline.py run_pipeline` at H=1,440. M2 at 1,440 gives the full-demand quota of 391, so the run behaved like the week; 341 of 391 sold. Superseded by 9,862.
- The 18.2% gap is open; it is the same question as the makespan bracket [1,416, 1,544].

M2 bounds by horizon (`solve_aggregate`):

| Plant | D=1 | D=2 | D=3 | D=5 |
|---|---|---|---|---|
| G50at80 | −5,514 | 4,316 | 12,056 | 12,056 |
| Params-390 default (10,976) | −6,706 | 3,115 | 10,892 | 10,976 |

At D=2 (G50at80) M2's quota is A10 59/100, B10 20, C10 12/50, D10 26/40, E10 95, G10 50, H10 20, F10 0/16, revenue 40,570; groups 0 and 4 are saturated.

M8 and the per-unit model were not run at D=2 or D=3 (open). M8 at 960 min would need per-machine slot counts from a warm start (the default gives 105; the week needed about 640) and re-pointed repair scripts.

M8 chooses its own product mix (its own demand-based ceilings, no M2 quota). The greedy pipeline and the horizon planner take M2's full-week quota, so their short-horizon mix is not necessarily globally optimal. M8 has one mode: a slot's setup may overlap the wait for material and flows between slots are continuous (fractional); cash is checked over the whole horizon only. Every M8 plan is replayed through the cash-safe executor and the independent verifier. The stored week result (12,056) was produced earlier under the stricter rule (setup starts with the job); a schedule valid under that rule is also valid under the current one, it is replay-verified, and it equals the M2 bound 12,056. The current mode has not been run at week scale. On the toys it matches the per-unit optimum on LR12 H=90 and LR13 H=60/75/78 and reaches 708 on LR14 H=80 (about 93 s). On LR13 H=64 its value is 1,020, the M2 value, from a plan that needs cash of -50 at t=2; the cash-safe replay of that plan gives 930 against the per-unit optimum 935.

## 15. The honest reading

* **4 days is settled**: 12,056, certified optimal, completion 1,544 minutes, cash never negative.
* **Any horizon of 1,544 minutes or more is settled the same way.** The certification is simply that the best
  known full-demand schedule fits.
* **3 days is a bracket, [9,862, 12,056], and that bracket is the same open question as Part III's makespan
  bracket [1,416, 1,544].** If some schedule finished all demand within 1,440 minutes, the 3-day optimum would be
  12,056; if the true minimum completion time exceeds 1,440, the optimum is lower. Our tools cannot decide which,
  because neither relaxation sees the 15-minute changeovers that make real sequencing slower than the capacity
  arithmetic. Closing it needs exact sequencing on the full plant, which is the per-unit model's 23-million-variable
  wall (Section 9).
* **Provenance matters.** The strong numbers use the Phase-1 M8 sequence (a SCIP slot-MILP, 2,486 s solve),
  which the ledger flags as *borrowed*. The best **self-contained** result is 2,640 at 3 days and 10,700 at
  4 days. The pipeline's own dispatcher is therefore adequate only at the full week; at short horizons the
  optimised sequence is what carries the result.

## 16. Reproduction

```
python Final_Model/pipeline.py --params data/Params-390_G50at80.json --horizon 1440 --horizon-aware --save-schedule Final_Model/schedule_3day_390.csv
python Final_Model/pipeline.py --params data/Params-390_G50at80.json --horizon 1920 --horizon-aware --save-schedule Final_Model/schedule_4day_390.csv
python Final_Model/pipeline.py --suite          # unchanged certified behaviour; now 10/14 (LR5 certifies self-contained)
```

Regression on the suite: every previously certified case is unchanged; LR5 now certifies at 990 (the added
`drum` rule finds it, matching the SCIP-proven optimum); LR6's reported ceiling tightens from 540 to 505.

## 17. Still open

1. Decide whether full demand fits in 1,440 minutes (the 3-day bracket and the makespan bracket are one question).
2. A self-contained short-horizon sequencer: today the dispatcher reaches 2,640 at 3 days against 9,862 from the
   borrowed sequence.
3. Re-optimising the M8-style restricted-neighbourhood SCIP run **at 1,440 minutes** (rather than pruning the
   full-demand schedule) is the most likely way to raise the 3-day figure.
4. Still outstanding from Section 6: the real simulator has not been run on any toy file.
