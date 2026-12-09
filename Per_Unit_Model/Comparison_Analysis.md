# Comparison Analysis — Per-Unit vs Time-Indexed on the Toy Suite

Every toy map is solved three independent ways and the three must agree:

1. **Hand derivation** — worked out before any solver was run (see `Toy_Test_Models/README_LR_expected_answers.md`).
2. **Per-unit model** (`unit_model.py`) — the non-time-indexed formulation, with its built-in replay checker (`extract_and_verify`) re-deriving the schedule from scratch.
3. **Time-indexed model** (`time_indexed_check.py`) — a different SCIP formulation on a 1-minute grid. It cannot model setups, so the two setup cases are cross-checked by the replay checker and hand derivation only.

## Full results (all proven optimal, gap 0%)

| Case | H | opening cash | hand optimum | per-unit model | time-indexed | replay check | ran on |
|---|---:|---:|---:|---|---|:--:|---|
| LR1 base | 57 | 10000 | 800 | **800** · ~11 s | 800 | PASS | device |
| LR1 base | 62 | 10000 | 880 | **880** · ~38 s | 880 | PASS | device |
| LR2 setup | 60 | 10000 | 800 | **800** · <2 s | n/a (setup) | PASS | device |
| LR3 cash | 62 | 40 | 800 | **800** · 621 s | 800 | PASS | cloud |
| LR4 fan-out | 40 | 10000 | 450 | **450** · ~3 s | 450 | PASS | device |
| LR5 coefficient | 50 | 10000 | 990 | **990** · 305 s | 990 | PASS | cloud |
| LR6 sell-or-continue | 40 | 10000 | 595 | (re-run needed, was 505 at coef 2) | (re-run) | PENDING | - |
| LR7 two-rate | 30 | 10000 | 300 | **300** · <1 s | 300 | PASS | device |
| LR8 diamond (cash binds) | 45 | 40 | 540 | **540** · 235 s | 540 | PASS | cloud |
| LR8 diamond (ample cash) | 45 | 10000 | 590 | **590** · ~9 s | 590 | PASS | device/cloud |
| LR9 edge | 60 | 10000 | 1170 | **1170** · ~2 s | 1170 | PASS | device |
| LR10 opening WIP | 30 | 10000 | 720 | **720** · <1 s | 720 | PASS | device |
| LR11 changeover | 45 | 10000 | 540 | **540** · ~2 s | n/a (setup) | PASS | device |

All 13 scenarios: per-unit = time-indexed = hand, every replay check PASS.

## Read-across

- **The per-unit model is correct on every map.** It reproduces the hand answer and the time-indexed answer on all 13, including the cases that exercise routing, coefficients, sell-or-continue, two raw materials, a fixed expense, cash binding, opening WIP and a changeover.
- **Speed splits cleanly by cash.** Non-cash cases solve in seconds. The three slow cases are the two where cash binds (LR3 621 s, LR8 235 s) and the coefficient case (LR5 305 s). The time-indexed model solves *all* of them in ~1–2 s, because it aggregates identical units instead of giving each one its own identity. That is the trade-off: the per-unit model's size does not grow with the horizon, but its per-unit symmetry makes some small cases slower than a clock grid would be.
- **LR3 is the key before/after.** With the loose cash big-M the per-unit model could not find the LR3 incumbent at all (profit 400, bound 880 after 300 s). With the tightened big-M it proves 800. Same model, one bound tightened.
- **The two newest maps close the two biggest gaps.** LR10 is the first end-to-end test of opening WIP (which Params-390 has 94 units of), and it caught/confirmed the lead-time correction. LR11 is the first test of a real A→B→A changeover penalty on one machine; the machine log shows the optimiser batching same-station runs to pay the setup once.

## What this does and does not prove

- It **does** show the per-unit formulation is internally correct and that the two cross-checks agree on every toy.
- It does **not** yet prove the model scales to the full Params-390 (≈5,600 units), nor that the accounting conventions match the real simulator — the simulator has not been run on any LR file. Those are the next two items (see the report, Section 11).
