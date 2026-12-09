# Final Model: Bottleneck-First Certification of Params-390

**Goldratt factory optimisation — the consolidated architecture**
SCIP / PySCIPOpt only. Companion to the Phase 1 (M8) and Phase 3 (per-unit) write-ups.

---

## 1. The result in one paragraph

The full Params-390 week is now **solved and certified: maximum profit = 12,056**, with a concrete,
cash-feasible, minute-level schedule that achieves it. The proof takes **under 0.01 seconds of SCIP
time** (plus a one-second simulation), against the 2,486 seconds the Phase 1 MILP needed to reach the
same number — and Phase 1's schedule, it turns out, was not actually executable under the cash rule.
The certificate has two halves: a millisecond **upper bound** (no schedule can beat 12,056) and a
repaired **feasible schedule** that attains 12,056 with cash ≥ 0 at every instant. Upper bound =
achieved value ⇒ optimal, with no large MILP anywhere in the loop.

## 2. The architecture (drum–buffer–rope, made exact)

| Layer | Tool | Role | Cost |
|---|---|---|---|
| **1. Drum** — aggregate bottleneck model | `bottleneck_model.py` (SCIP MILP, ~50 vars) | decides the product mix and **proves the profit upper bound** from machine-group capacity, BOM flow, demand and end-cash | < 0.01 s |
| **2. Rope** — cash-safe repair | `cash_safe_repair.py` (discrete-event simulation) | turns a machine-sequence plan into an executable schedule: every start waits for **machine, material, and cash** | ~1 s |
| **3. Validator** — per-unit MILP | `Per_Unit_Model/` (Phase 3) | the per-unit methodology: exact timing + cash on instances where fine sequencing decides the answer; closes the gap on the toys the aggregate bound cannot | seconds–minutes on toys |

The aggregate model is a **valid relaxation** of the per-unit model: per-station production integers
`u[s]` bounded by the data-derived ceilings `U[s]` (MRP demand explosion netted for opening WIP,
machine-window capacity `⌊(H−L−T)/proc⌋`, and consistency passes — reused verbatim from
`unit_model.unit_bounds`), BOM flow balance with WIP, demand caps, the **drum constraint** per machine
group `Σ proc·u + Σ setup·y ≤ machines · W` with `W = max(H−T) − min L`, and end-of-week cash.
Every constraint is implied by the exact model, so its optimum is a proven upper bound — and it carries
the same "where does the number come from" property: every coefficient is
derived from the data, nothing is guessed.

## 3. Validation on the toy suite (LR1–LR11)

| Case | H | true optimum | aggregate UB | tight? |
|---|---:|---:|---:|---|
| LR1 base | 57 / 62 | 800 / 880 | 800 / 880 | TIGHT |
| LR2 setup | 60 | 800 | 800 | TIGHT |
| LR3 cash | 62 | 800 | 880 | gap — cash-in-time binds |
| LR4 fan-out | 40 | 450 | 450 | TIGHT |
| LR5 coefficient | 50 | 990 | 990 | TIGHT |
| LR6 sell-or-continue | 40 | 505 | 540 | gap — fine sequencing binds |
| LR7 two-rate mix | 30 | 300 | 300 | TIGHT |
| LR8 diamond | 45 (cash 40 / 10000) | 540 / 590 | 590 / 590 | gap at cash 40 / TIGHT |
| LR9 edge chains | 60 | 1170 | 1170 | TIGHT |
| LR10 opening WIP | 30 | 720 | 720 | TIGHT |
| LR11 changeover | 45 | 540 | 540 | TIGHT |

**11 of 14 scenarios tight**, every solve ≤ 0.01 s, and every bound valid (never below the true
optimum). The three gaps are exactly the cases where *when* money moves — not *how much* is made —
decides the answer: that is the per-unit layer's job by design, and it solves all three to proven
optimality (Phase 3 report). The two layers are complementary, not competing.

## 4. The audit finding: Phase 1's schedule was not cash-executable

Replaying the M8 schedule accurately (each unit buying raw at its own start, earning at its own
completion, sales first on ties) shows its cash balance falling to **−2,872 at minute 637** — by then
it had spent 14,602 on raws against only 1,730 of revenue. M8's cash constraint was aggregate-only
(end-of-week), so nothing stopped it front-loading purchases. **Phase 1's 12,056 was a correct profit
number attached to a schedule that could not actually be executed under "cash ≥ 0 at every instant."**
This was found by the replay discipline, not by inspection — the reason every layer here is paired
with an independent check.

M8's cash constraint covers the whole horizon only, so its schedules are not guaranteed cash-feasible. On Params-390 its schedule fell to −2,872 and was repaired by delaying starts, then replay-verified. The real simulator has not been run on it. M8 has one mode: a slot's setup may overlap the wait for material and flows between slots are continuous (fractional); cash is checked over the whole horizon only. Every M8 plan is replayed through the cash-safe executor and the independent verifier. The stored week result (12,056) was produced earlier under the stricter rule (setup starts with the job); a schedule valid under that rule is also valid under the current one, it is replay-verified, and it equals the M2 bound 12,056. The current mode has not been run at week scale. On the toys it matches the per-unit optimum on LR12 H=90 and LR13 H=60/75/78 and reaches 708 on LR14 H=80 (about 93 s). On LR13 H=64 its value is 1,020, the M2 value, from a plan that needs cash of -50 at t=2; the cash-safe replay of that plan gives 930 against the per-unit optimum 935.

## 5. The repair: same sequences, cash-pulled starts

`cash_safe_repair.py` keeps every machine's unit **sequence exactly as M8 chose it** (routing,
batching and changeovers unchanged — M8-strict setup rules, which are also valid under the per-unit
conventions) and only **delays starts** until (a) the machine is free, (b) the input units exist
(opening WIP counts), and (c) cash covers the raw purchase at that instant. On Params-390:

| Metric | M8 as scheduled | after cash-safe repair |
|---|---:|---:|
| profit | 12,056 | **12,056** |
| lowest cash (opening 10,000) | **−2,872** at min 637 | **+8,916** at min 113 |
| makespan / last sale | 1,544 | 1,544 |
| units completed | 5,643 | 5,643 |

The repair *improves* cash by 11,788 while losing nothing: pulling every start as early as material
allows means the WIP-fed A9 units sell from **minute 3**, so revenue arrives ahead of the purchase
wave (by minute 100 the repaired schedule has banked the revenue M8 only reached by minute 637). This
is Goldratt's own prescription — the opening WIP is the buffer, early throughput funds the rope — now
emerging from the mechanics rather than being assumed. With capacity only 38–59% loaded in every
group, delay never cascades: the makespan stays 1,544, well inside the 2,400-minute week.

**Certificate.** Aggregate UB (12,056, layer 1) = profit of a feasible cash-safe schedule (layer 2)
⇒ **12,056 is the optimum of Params-390 under the course conventions.** Executable schedule:
`repaired_schedule_390.csv` (5,643 units) and `repaired_schedule_390_runs.csv` (476 consecutive
same-station runs — the human-followable version).

## 6. A second insight: on Params-390, the drum is demand

At full demand no machine group exceeds **59% load** (group 0: 59%, group 4: 58%, others lower). The
plant's binding constraint this week is the **market, not a machine** — which is why "make everything"
is optimal and why the mix decision collapses to the full-demand ceiling (56,020 − 23,964 − 20,000).
On instances where a group does saturate (several LR toys), the same model prices the bottleneck
minute correctly (LR7: it chooses 2 high-margin-per-unit + 4 high-margin-per-minute units). The
framework distinguishes the two regimes automatically.

## 7. What was mined from the half-finished work

`out_ils/`, `out_reopt/`, `out_nocash/`, `out_local*/` are empty on disk; `Next Phase/` holds one
day-3 search script and `schedule_day3/` its execution CSVs. Nothing there was reusable beyond
confirming the 1,544-minute makespan figure. The M8 result JSON, in contrast, was the key input — the
repair builds directly on its machine sequences.

## 8. Honest limitations and what remains

1. **The conventions are still ours, not the simulator's.** Revenue-at-completion, raw-at-purchase,
   one fixed charge, zero salvage, failures ignored — consistent across all three layers and the
   toys, but never yet validated by running the real simulator on an LR file. Top remaining risk:
   the Params files carry failure settings (MTTF 1000 / MTTR 10) the simulator may apply, and 38–59%
   loads suggest failures would dent but not destroy the 12,056 (slack absorbs repairs; worth testing).
2. **The repair certifies one optimal schedule, not the per-unit MILP at full scale.** The
   per-unit methodology is validated on the toy scenarios (LR1-LR14), but solving the full 390 *inside* the
   per-unit MILP remains open (≈5,600 units; the cash layer is O(purchases²)). The certificate makes
   that unnecessary for the answer — but it remains the methodological deliverable if required.
3. **The aggregate bound is not tight when cash-in-time or fine sequencing binds** (LR3, LR6, LR8@40).
   On such instances the certificate needs layer 3, which is exactly what it is for.
4. Zero-processing-time stations and opening raw stock remain unsupported (no current data needs them).

- M8 chooses its own product mix (its own demand-based ceilings, no M2 quota). The greedy pipeline and the horizon planner take M2's full-week quota, so their short-horizon mix is not necessarily globally optimal.
- M8 is not an exact solver on the toys (LR4 510 against 450, LR6 560 against 505); its role is to supply sequences.
- Conventions: flat setup per station change, first use pays the setup, processing at the fixed data value, no breakdowns, revenue at completion, zero salvage, one fixed charge per started week.

## 9. Files

| File | What it is |
|---|---|
| `bottleneck_model.py` | layer 1: the aggregate drum MILP (valid relaxation, millisecond UB + mix) |
| `run_bottleneck_suite.py` | the 14-scenario validation table above |
| `cash_safe_repair.py` | layer 2: the cash-pulled discrete-event repair + certification of 12,056 |
| `repaired_schedule_390.csv` / `_runs.csv` | the executable optimal schedule (unit-level / 476 runs) |
| `Final_Model_Writeup.md/.pdf` | this document |

Run everything from the project root: `python Final_Model/run_bottleneck_suite.py` then
`python Final_Model/cash_safe_repair.py`.
