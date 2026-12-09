# CHANGELOG v6 — Goldratt M4 per-unit model revision (4 Dec 2026)

> Note: some files named in this document (for example `tools/`, `results/`, `tests/` and earlier handoff notes) were working files and are not included in this repository. The code and data referenced by `README.md` and `VERIFY.md` are all present.

Independent mathematical review and implementation pass over the Python model, the C++ port,
the input JSONs and the math docs. The original tree is preserved untouched in `orig/`;
`cur_base/` holds the baseline used for regression (original + the LR13 coefficient-1 update).
The profit-maximisation objective is unchanged throughout.

## 1. Group-level setup time (point 1)

Files: `engine/gsim_loader.py`, `CPP_Model/src/instance.hpp`,
`data/LR12_setup_diamond.json`, `data/LR14_deep_diamond.json` (and the `CPP_Model/data/` copies).

- Setup time is now read only from `resourceInfo.setupTimeConfig` (machine-group level);
  station-level setup overrides were removed from both loaders. This is the single source of truth.
- Semantics: first use of a station on a machine and every station switch pay the group setup;
  staying on the same station pays zero (unchanged).
- The loader records `Instance.setup_conflicts`. Across the suite only LR12 and LR14 had
  conflicting station-level overrides. Fixed by setting the group `setupTimeConfig` to 3/4 (LR12)
  and 3/4/5 (LR14); LR12 re-verified optimal at 1248.
- LR13 has no conflicts and was not modified, and its verified optimum 1190 is unchanged.

## 2. Demand cuts removed (point 2)

Files: `Per_Unit_Model/unit_model.py`, `CPP_Model/src/unit_model.hpp`, `CPP_Model/src/main.cpp`,
`Per_Unit_Model/run_unit_lr.py`, `Per_Unit_Model/run_lr_suite.py`, docs (addenda in
`Per_Unit_Model/Per_Unit_Model_Report.md` §12, `CPP_Model/README.md`, `Reports/Goldratt_Final_Model_Report_v3.tex`).

- The demand cut is exactly the aggregate of the existing per-unit use-once rows, hence redundant
  (proof in `docs/V6_Math_Review.md` §2). Removed from both implementations including flag handling.
- Kept as instructed: demand/conservation/feasibility constraints, dynamic purchasing, cash recycling.

## 3. Cash fixing (point 3)

- `--fix-cash` retained as-is, opt-in, semantics unchanged. Verified: LR3_cash at a 100 s budget,
  core 320 → core+`--fix-cash` 720, matching the frozen reference with all old flags (720).
- No additional cash fixing added; none was proven valid.

## 4. Material readiness integrated into the core formulation (point 4)

File: `Per_Unit_Model/unit_model.py` (port: `CPP_Model/src/unit_model.hpp`).

- `ready[s,j]` is computed before variable creation: BOM-propagated earliest material availability
  with station setup folded in, covering upstream dependencies, multiple machines per group,
  opening WIP, shared suppliers/routing, coefficients > 1, and inactive units.
- Bounds are unconditional and valid: `lb(S[s,j]) = min(ready[s,j], ub)`, and `a[s,j]` is fixed to 0
  when `ready[s,j] > ub`. Validity follows from the dummy-extension lemma (`docs/V6_Math_Review.md` §4):
  any feasible schedule extends with idle units placed at the horizon, so the floor cannot cut the
  optimum. This repairs the old conditional-bound gap that made the tight_m × mat_ready combination
  unsound on diamond BOMs; the combination is now sound by construction (re-verified on LR8, LR12,
  LR14; LR8 cash-10000 = 590 matches the known optimum).
- Always on; `--no-mat-ready` remains as a debug switch. Simulator semantics checked against
  `backEnd.js`: a setup starts at machine assignment and material is checked at production start,
  which is exactly what the model allows.

## 5. Big-M tightening integrated, with justification (point 5)

Files: `Per_Unit_Model/unit_model.py`, `CPP_Model/src/unit_model.hpp`.

- Every big-M is now the smallest value derived from the variable box: machine-arc constraints,
  material produced-before-consumed, the M-cut, cash-sale constraints, and a per-event `Mc_e` on the
  cash purchase-ordering constraints. Justification per expression (earliest starts for inactive
  units, latest starts from the shortest downstream path including closing WIP and unused production,
  setup and horizon handling, cash big-Ms) is in `docs/V6_Math_Review.md` §5.
- Cash counting variables that can never count (y/z outside their windows) are no longer created.
- `--tight-m` requires `--mat-ready`; both are on by default in the core. `--no-tight-m` remains as
  a debug switch.
- Reference formulation retained as `Per_Unit_Model/unit_model_reference.py` (frozen at the state
  after changes 1+2, flags off) for A/B validation.

## 6. Lexicographic objectives (point 6)

File: `Per_Unit_Model/lexi.py` (new).

- Stage 1: maximise profit. Stage 2: minimise total setup duration (initial + switching) subject to
  profit ≥ stage-1 optimum (tolerance parameter). Stage 3: production flow, time-weighted WIP +
  unused production + closing inventory + completion times, subject to the stage-2 setup value.
  The WIP-time identity needs no routing variables.
- Utilisation is NOT an objective, per instructions.
- Per-stage time budgets, profit tolerance and stage-3 fallback are documented in the module docstring.
- Smoke results (all schedules pass the independent replay): LR13 min total setup 5 (a single A6
  machine plus one A3 setup; stage-3 WIP-time 0), LR11 min setup 8, LR6 setup 0, LR10 WIP-time 18.

## 7. Eliminating `k` in `r[i,q,c,k]` (point 7)

- Investigated and NOT recommended. Variable counts are dominated by the sequencing arcs `x`
  (e.g. LR3_cash: 1568 `x` vs 72 `S`; `r` appears only in the unpooled routing), so the rewrite would
  not shrink the model materially, its LP effect is unproven, and it complicates machine assignment.
- Evidence: `tools/varcount.py` closed-form counts (exact match to the built model) and the count
  table in `docs/V6_Formulation.md`.

## 8. Pooled vs explicit machine routing (point 8)

- Equivalence argument by decomposition in `docs/V6_Math_Review.md` §8: machines inside a group are
  symmetric, so any explicit-machine schedule maps to a pooled schedule with identical objective and
  vice versa.
- Controlled tests in `tools/test_machines.py`: T1 shared-group machine count 1/2/3 (profit monotone
  in M), T1b lexicographic stage 2 prefers fewer machines at equal profit, T2 pooled vs explicit
  equality, T3 route count ≤ M. Results: PASS. T1 profit non-decreasing in machine count (720/1440/2160 for M=1/2/3, replay clean; M=3 hit the 60 s test limit with the expected incumbent). T1b lexicographic stage 2 reduces setup at fixed profit (M=1: profit 720, min setup 4, a single station used; M=2: profit 1440, min setup 8). T2 pooled == explicit optimum on both M (720/1440 EQUAL; explicit M=2 slower, hit the test limit at the same incumbent). T3 non-empty routes <= M in every solution.
- The distinction is now stated explicitly in `docs/V6_Formulation.md`.

## 9. Math documentation (point 9)

- `docs/V6_Formulation.md`: formulation in clean notation with coefficient-1 direct matching in the
  docs (the code keeps the general coefficient), the pooled-vs-explicit paragraph, and the exact
  variable-count breakdown including machine-count dependence and the lexicographic helper variables.
- `tools/varcount.py`: closed-form counts match the actual built model EXACTLY on LR2, LR4, LR5_coef,
  LR6, LR8, LR12, LR13 (every category: a, x, r, sv, xs, xt, y, z, S).

## 10. Validation protocol (point 10)

- Baseline: `results/base_default.jsonl` (original + coef-1 update, default flags, 200 s).
- Core regression: `results/core_v6.jsonl` (v6 core defaults, 100 s). Same machine, sequential runs.

| Case | Cash | Expect | Base (200s) status/profit | Base s | Base LP | Core (100s) status/profit | Core s | Core LP | Vars base->core |
|---|---|---|---|---|---|---|---|---|---|
| LR10_wip | default | 720 | optimal/720.0 | 0 | 720.0 | optimal/720.0 | 0 | 720.0 | 166->166 |
| LR11_changeover | default | 540 | optimal/540.0 | 0 | 540.0 | optimal/540.0 | 0 | 540.0 | 150->150 |
| LR12_setup_diamond | default | 1248 | optimal/1248.0 | 5 | 1248.0 | optimal/1248.0 | 12 | 1248.0 | 1506->1506 |
| LR13_multi_setup_cash | default | 1190 | optimal/1190.0 | 0 | 1190.0 | optimal/1190.0 | 0 | 1190.0 | 700->686 |
| LR14_deep_diamond | default | 708 | optimal/708.0 | 128 | 708.0 | timelimit/590.0 | 100 | 708.0 | 999->999 |
| LR1_base | default | 880 | optimal/880.0 | 4 | 890.0 | optimal/880.0 | 7 | 890.0 | 1874->1874 |
| LR2_setup | default | 800 | optimal/800.0 | 31 | 840.0 | optimal/800.0 | 14 | 840.0 | 1504->1504 |
| LR3_cash | default | 800 | timelimit/720.0 | 200 | 890.0 | timelimit/320.0 | 100 | 890.0 | 3818->3638 |
| LR4_fanout | default | 450 | optimal/450.0 | 1 | 450.0 | optimal/450.0 | 0 | 450.0 | 529->529 |
| LR5_coef | default | 990 | optimal/990.0 | 18 | 990.0 | optimal/990.0 | 10 | 990.0 | 1232->1232 |
| LR6_sell_or_continue | default | 595 | optimal/595.0 | 0 | 630.0 | optimal/595.0 | 0 | 595.0 | 315->315 |
| LR7_rates | default | 300 | optimal/300.0 | 0 | 345.0 | optimal/300.0 | 0 | 345.0 | 285->285 |
| LR8_diamond_cash | default | 540 | optimal/540.0 | 23 | 590.0 | optimal/540.0 | 9 | 590.0 | 1418->1358 |
| LR8_diamond_cash | 10000 | 590 | optimal/590.0 | 2 | 590.0 | optimal/590.0 | 1 | 590.0 | 758->758 |
| LR9_edge | default | 1170 | optimal/1170.0 | 2 | 1170.0 | optimal/1170.0 | 1 | 1170.0 | 1820->1820 |

- LP bounds improved or equal on every case (LR6 630→595; several heavy cases unchanged).
- Model sizes equal or smaller everywhere (LR3 3818→3638, LR13 700→686, LR8 default 1418→1358).
- Runtimes: improved on the heavy mid cases (LR2 31→14 s, LR5 18→10 s, LR8-default 23→9 s,
  LR8-10000 2→1 s, LR9 2→1 s); slightly worse on two small ones (LR1 4→7 s, LR12 5→12 s).
- Hard cases: LR3_cash hits the time limit in every configuration at these budgets (expected 800;
  a known primal bottleneck, the previous authors needed ~500 s with all flags). At an equal 100 s
  budget core+`--fix-cash` ties the frozen reference's incumbent (720 both). LR14_deep_diamond: the
  original solved 708 optimal in 128 s; the v6 core at 100 s reaches 590 with the dual bound already
  tight at 708. 250 s follow-up: v6 core closes LR14 to proven optimal 708 in 167 s (original: 128 s): no outcome regression, a modest single-case runtime difference, not generalised per protocol.
- No equivalence claim rests on a single instance. Random-instance equivalence harness:
  `tools/gen_random.py` (40 instances in `tests/rand/`) + `tools/equiv.py` comparing
  reference / core / unpooled / fix_cash / reference-with-old-flags. Results: 39 instances with at least two proven-optimal configs, ZERO profit mismatches across all five configurations (core, fixcash, unpooled, reference, reference-with-old-flags); R32 is consistently infeasible in all five (generator artifact); R1 unpooled timed out at 20 s with 1310 vs 1390 proven by the other four, a performance observation only. 3 replay rows show small cash dips (max -10) across differing configs including the frozen reference, a pre-existing replay-checker tie-breaking artifact, see Unresolved..
- C++ vs Python cross-check: C++ `unit_lr` (v6 port) solves LR8_diamond_cash 540, LR8 cash-10000 590, LR12_setup_diamond 1248, LR13_multi_setup_cash 1190, all proven optimal, matching the Python core exactly; model sizes were verified identical to Python on LR8/LR12/LR13 at build time.

## Files touched

- `engine/gsim_loader.py` — group setup, setup_conflicts.
- `Per_Unit_Model/unit_model.py` — core rewrite (points 2, 4, 5).
- `Per_Unit_Model/unit_model_reference.py` — NEW, frozen reference (points 1+2 applied, flags off).
- `Per_Unit_Model/lexi.py` — NEW, 3-stage lexicographic driver (point 6).
- `Per_Unit_Model/run_unit_lr.py`, `Per_Unit_Model/run_lr_suite.py` — `--no-mat-ready` / `--no-tight-m`.
- `CPP_Model/src/instance.hpp`, `CPP_Model/src/unit_model.hpp`, `CPP_Model/src/main.cpp` — full port of
  the above; model sizes verified identical to Python on LR8/LR12/LR13.
- `data/LR12_setup_diamond.json`, `data/LR14_deep_diamond.json` (+ `CPP_Model/data/` copies) —
  group `setupTimeConfig` set; station overrides removed.
- Docs: `docs/V6_Math_Review.md` (NEW), `docs/V6_Formulation.md` (NEW), addenda in
  `Per_Unit_Model/Per_Unit_Model_Report.md`, `CPP_Model/README.md`,
  `Toy_Test_Models/README_LR_expected_answers.md`, `Reports/Goldratt_Final_Model_Report_v3.tex`.
- Testing harness (outside the project tree, in `tools/` and `tests/`): bench.py, runq.py, runq2.py,
  equiv.py, equiv_report.py, gen_random.py, varcount.py, test_machines.py, tests/rand/*.

## Removed

- `CPP_Model/unit_lr.exe` — stale pre-v6 binary (deleted in v6 only).

## Unresolved / flagged

- LR13 README phrasings ("unit 2 is on the cold second blue machine", "zero slack") are inconsistent
  with the model and simulator semantics: a setup starts at machine assignment and can overlap the
  material wait, so back-to-back production is not forced and a single A6 machine reaches the optimum
  (min total setup 5, about 3 min slack at H=78). The optimum 1190 is unaffected and the LR13 JSON is
  untouched, per instructions these are flagged, not fixed.
- LR3_cash is not closed at short time limits in any v6 configuration; the data-backed lever remains
  a greedy warm start (already on the old roadmap).
- Lexicographic time-limit behaviour verified: on LR14 with 30 s stage budgets, stage 1 returns its best
  incumbent (472), stages 2 and 3 still improve setup (19) and flow while preserving profit, and every stage's
  schedule passes the independent replay. Time-limited stages therefore degrade gracefully.
- The replay checker occasionally reports small cash dips (largest seen: -10.0) on single rows across DIFFERENT
  configurations, including the frozen reference (R36) and unpooled (R14), so this is a pre-existing replay
  tie-breaking/rounding artifact of `extract_and_verify`, not a v6 core defect. Left as-is; investigate the
  checker's simultaneous-event ordering if strict cash certificates are required.
- Unpooled (explicit-machine) routing is consistently slower (R1: timelimit at 20 s with 1310 vs 1390 proven
  by the four other configs; LR14/T2 test M=2 similar), confirming pooling as the right default.
- `Reports/Goldratt_Final_Model_Report_v3.tex` was edited in source only; the PDF was not rebuilt (pdflatex
  not run in this environment).
- LR13 JSON corrections and simulator compatibility were out of scope, per instructions.
