# Goldratt Params-390: factory scheduling and profit optimisation

**Question:** given a working week (5 days, 480 min each), what is the most cash profit the
Params-390 plant can make, and how fast could it deliver all demand?

**Start here:** `VERIFY.md` (what each folder is, and the checks to run in order with the expected numbers), then `Reports/Goldratt_Final_Model_Report.pdf` (method, results, limits) and `Reports/Goldratt_Master_Report.pdf` (the deeper per-unit-model writeup the final report draws on).

## Background and aim
The Goldratt production simulator is a browser-based factory exercise. The user releases material, sets station release limits and assigns machines across a plant with several products, several stations and multiple routings, under demand, cost and capacity data in a scenario file. Product-mix and release decisions are normally made by hand, from bottleneck minutes and margins.

This project adds a prescriptive optimisation layer that reads the same scenario file (floor layout, routing, machine counts, processing and setup times, costs, revenues, demand) and computes the profit-maximising production mix, machine allocation with changeovers, and raw-material purchase plan. The formulation is generic over station count, product count and routing structure; no layout is hard-coded. The simulator in `simulator/` is based on the upstream project https://github.com/process-simulator-v2/process-simulator-v2.github.io (see `THIRD_PARTY.md`), with the Co-Pilot panel added.

## Objectives and status
1. Generic mathematical program for a simulator plant (stations, machines, routings, processing and setup times, capacities, demand, revenues, raw-material costs). Delivered: the aggregate model (M2, `Final_Model/bottleneck_model.py`) and the per-unit model (`Per_Unit_Model/unit_model.py`). Tested on the 14 toy cases and Params-390.
2. Implement and solve it in Python with PySCIPOpt. Delivered. Tested: LR1 H=62 gives 880 and LR13 H=78 gives 1,190, both proven optimal, in a clean copy of the folder.
3. Validate on base cases, then on tighter ones. Delivered for the toys: 14 cases with hand-derived optima, each proven optimal over its own short horizon (30 to 90 min). For the full plant the aggregate bound and the verified schedule both give 12,056 for the full week (Params-390 G50 at 80). Three days is a bracket [9,862, 12,056], not closed. Exact per-unit solves are not available at full plant scale.
4. Debug and improve the simulator (secondary). Partly: the Co-Pilot panel is added to the simulator and the load, verify and run paths are documented (`docs/CHANGELOG_v6.md`). Not tested here: the browser steps of `VERIFY.md` in a clean copy.
5. Port the solver to C++ (secondary, not the main deliverable). Delivered for model building (`CPP_Model/`, SCIP C API) as a faster-build experiment alongside the Python model, which remains the validated, authoritative implementation. The C++ port is not validated to the same completeness as Python -- some of its documented numbers did not reproduce on retest (see `CPP_Model/README.md`'s status note) -- and it is not being tested further going forward.

## Scope and limits
The plan is for one chosen horizon (default one week, 2,400 min). Results for different horizons are not comparable. The week figure 12,056 equals the upper bound, so it is optimal under the stated conventions (cash basis, fixed expense per started week, zero salvage, no breakdowns). Proven optima for the per-unit model exist for the toy cases only. The schedule solver (M8) works on a relaxed model with fractional flows between slots; its plans are replayed in whole units, cash-repaired and verified before they are reported.

## Current results (cash basis, fixed expense 20,000 per started week)

| Horizon | Best known value | Note |
|---|---|---|
| Full week (2,400 min) | **₹12,056** | verified executed schedule: 56,020 revenue − 23,964 raw − 20,000 fixed, all 5,643 units; the aggregate ceiling model returns the same number |
| 3 days (1,440 min) | bracket [9,862, 12,056] | not closed (exact sequencing at this size exhausts memory) |
| 1 and 2 days | brackets [-9,432, -5,514] and [-631, 4,316] | contribution-before-fixed numbers are in the report |

The 14 toy scenarios in `Toy_Test_Models/` have **MILP-proven optima** (per-unit model, SCIP);
see `Toy_Test_Models/README_LR_expected_answers.md` for the hand derivations and checks.

## What's here (high level)

- **The method** (academic deliverable): the per-unit non-time-indexed MILP in `Per_Unit_Model/`,
  driven by `Final_Model/pipeline.py` (plan → sequence → execute → verify → certify).
- **A secondary C++ port** of that model (`CPP_Model/`) against SCIP's C API — a build-speed experiment,
  not the main deliverable. The Python per-unit model is the validated, authoritative implementation;
  the C++ port is partially cross-checked against it but not validated for everything, and is not
  under active test going forward.
- **The Co-Pilot** (`Copilot/` + the panel inside `simulator/simulator.html`): opens any plant JSON
  and shows stored solve results: the M2 upper bound, Route 1 (per-unit MILP, toys) and Route 2
  (M2 + M8 + cash-safe repair, Params-390 G50at80), each labelled with its method, plus the M2
  quantities and sell quota. The browser builds no schedule of its own; a plant with no stored
  solve shows "not solved yet" and the command to run. See the section "What the Co-Pilot panel
  shows" below.
- **The simulator** (`simulator/`): the course factory simulator the Co-Pilot plugs into.

## What the Co-Pilot panel shows (solve first)

The browser never builds a schedule of its own. For every plant the panel reads stored solve results and shows, in this order:

1. **Upper bound** (M2: the aggregate model, SCIP): the profit no schedule can exceed. Stored per plant in its solution file in `simulator/copilot/solved/`.
2. **Route 1: per-unit MILP (SCIP).** Shown only where it was solved: the 14 LR toys, each proven optimal at its short horizon, from the `exact` part of each solution file in `simulator/copilot/solved/` (sources: `simulator/copilot/exact/json/<case>.json`). Shows raw bought, machine playbook with setups, sales vs demand, profit breakdown and cash low point, with the solve time. Full plants: "not run" (the per-unit MILP does not scale to them).
3. **Route 2: M2 + M8 + cash-safe repair.** For Params-390 G50at80 this is a stored result (the `m8_repair` part of `Params-390_G50at80.solution.json`, built from `data/m8_full_result.json` and `Final_Model/repaired_schedule_390*.csv` by `Final_Model/build_m8_repair_js.py`, which replays the schedule with the independent verifier). Profit 12,056 equals the M2 bound, so it is optimal under the stated model conventions; the machine order is M8's solver sequence, repaired for cash, and is not itself proven optimal. The stored week result above comes from the M8 record plus `Final_Model/cash_safe_repair.py` (hardcoded to Params-390 G50at80, no `--params` flag). Any other plant gets Route 2 too, generically, through `Copilot/_make_brains.py`, which runs `Final_Model/run_m8.py --params <file>` (fully generic) and that script itself replays the solve through `Final_Model/executor.py` and checks it with `Final_Model/verify_schedule.py` -- shown in the panel as "Route 2, schedule solver + repair" too, with its own KPIs, purchases and playbook.
4. **M2 aggregate solution**: units to make per station and the sell quota. These are quantities, not a timed schedule.

**Solved plants today:** 22 files in `simulator/copilot/solved/` -- 8 built-in dropdown plants (101, 310, 312, 350, 360, 365_variant, 390, 390_G50at80) + the 14 LR toys. `Reports/Goldratt_Solved_Status.xlsx` lists all 22 with their status (proven optimal / plan found, not proven / bound only).

A plant with neither route solved shows "Machine schedule: not solved yet" and no playbook, timing or achieved profit. A plant file with no entry at all (for example `Toy_Test_Models/Params-LR15_unsolved.json`) shows only "not solved yet" and the solve command.

### Time budget for Route 1
One command solves a new plant for one chosen horizon: `python Copilot/_make_brains.py Params-NAME.json` (just the file name; it is looked up in the project root, `untested files demo`, `Toy_Test_Models`, `data` and `simulator/default`). The horizon is the file's `metadata.copilotHorizonMin` if present, else 480 min; override with `--days 1` (1, 2 or 3 working days of 480 min) or `--minutes 60`. A result written by the earlier two-step flow (`solved/<name>.json`) is converted automatically on any run, so no separate convert step exists. The M2 bound, the M8 + cash-safe repair plan (cap `--m8-limit`, default 300 s) and the per-unit MILP (cap `--per-unit-limit`, default 900 s; `--no-m8` and `--no-per-unit` skip a route) all use that same horizon, and the result is written to one file per plant, `simulator/copilot/solved/<Params file name>.solution.json` (for example `Params-365_variant.solution.json`). The Co-Pilot loads the solution file with the same name as the Params file you load (a double-clicked page cannot list a folder or read a file by fetch, so the solution file is JSON wrapped in one function call and loaded with a script tag). No such file: "not solved yet". Delete the file and reload: the plant shows unsolved, nothing else to run. Built-in plants use the stored results and need no file. `solved/solved_index.js` is retired and empty. If the per-unit run ends without a plan inside its cap, the panel says "not solved within the limit" and shows no plan; if M8 finds none, the panel shows the bound and the U table only. A short-horizon plan is labelled with its horizon and is never comparable with a week figure. M8 slot budget: engine default for plants with 60 demand units or fewer, sized from the greedy dispatch for larger plants. `--exact-horizon MIN` still works and means `--minutes MIN`.

### Route 2 for a new plant
M8 (`engine/glsp_scheduler.py`, slot MILP) took 2,486 s (about 41 min) on Params-390, then `Final_Model/cash_safe_repair.py` repairs the cash timing in about a second. `Final_Model/cash_safe_repair.py` and `Final_Model/build_m8_repair_js.py` are hardcoded to Params-390 G50at80's own files (`data/m8_full_result.json`, `data/Params-390_G50at80.json`); that pair is kept only because it predates the generic path below and its result is already stored -- it is not a limit of the MILP or the repair method. For any other plant, run `python Copilot/_make_brains.py NewPlant.json` (no extra flags needed): it calls `Final_Model/run_m8.py --params NewPlant.json`, which is fully generic, and that script replays the solve through `Final_Model/executor.py` and verifies it with `Final_Model/verify_schedule.py`. The panel shows this as "Route 2, schedule solver + repair" with the same KPIs, purchases and playbook as the Params-390 block.

Week run note: M8 has one mode (pre-setup, continuous flows). Cold week runs in the earlier strict mode ended at the time limit with no feasible plan at 652 slots (2,770 s) and at 988 slots (7,335 s); the current mode has not been run at week scale. Items not run, with commands: see RUN_LIST.txt. All M8 runs are cold (no warm start). `Final_Model/run_m8.py` runs M8 cold (`--slots default|greedy|stored`), then replays the plan through the cash-safe executor and the verifier.

M8 notes: M8's cash constraint covers the whole horizon only, so its schedules are not guaranteed cash-feasible. On Params-390 its schedule fell to −2,872 and was repaired by delaying starts, then replay-verified. The real simulator has not been run on it. M8 has one mode: a slot's setup may overlap the wait for material and flows between slots are continuous (fractional); cash is checked over the whole horizon only. Every M8 plan is replayed through the cash-safe executor and the independent verifier. The stored week result (12,056) was produced earlier under the stricter rule (setup starts with the job); a schedule valid under that rule is also valid under the current one, it is replay-verified, and it equals the M2 bound 12,056. The current mode has not been run at week scale. On the toys it matches the per-unit optimum on LR12 H=90 and LR13 H=60/75/78 and reaches 708 on LR14 H=80 (about 93 s). On LR13 H=64 its value is 1,020, the M2 value, from a plan that needs cash of -50 at t=2; the cash-safe replay of that plan gives 930 against the per-unit optimum 935. M8 chooses its own product mix (its own demand-based ceilings, no M2 quota). The greedy pipeline and the horizon planner take M2's full-week quota, so their short-horizon mix is not necessarily globally optimal. M8 is not an exact solver on the toys (LR4 510 against 450, LR6 560 against 505); its role is to supply sequences. M8 and the per-unit model were not run at D=2 or D=3 (open). M8 at 960 min would need per-machine slot counts from a warm start (the default gives 105; the week needed about 640) and re-pointed repair scripts.

**What M8 relaxes, and how the plan becomes whole units.** In `engine/glsp_scheduler.py` (`build_m8`) the units a slot makes (`u`), the slot's station (`y`) and its setup (`sw`) are integer or binary. The flows of a part from a producer slot to a consumer slot are continuous by default (`int_flow=True` makes them integer; that option is a reference setting and has not been tested against the default). Cash is one aggregate row over the horizon. So the "Schedule solver model value, relaxed flows" in the Co-Pilot is the value of this relaxed model: it is not a bound and not a plan, and it can be above the upper bound. The plan itself is made by replaying the slot order and the integer unit counts through `Final_Model/executor.py` (one whole unit at a time, starting only when the machine is free and the input units exist), then `Final_Model/cash_safe_repair.py` delays starts where cash would go negative, and `Final_Model/verify_schedule.py` checks the result independently. The replayed profit can be lower than the model value (LR13 at H = 64: 1,020 against a replayed 930).

Short horizons: each bound is for the run's own horizon. G50at80 M2 bounds for D=1, 2, 3, 5: −5,514; 4,316; 12,056; 12,056.

Conventions: flat setup per station change, first use pays the setup, processing at the fixed data value, no breakdowns, revenue at completion, zero salvage, one fixed charge per started week.

## Run it (from this folder; needs `pip install -r requirements.txt` (or just `pip install pyscipopt`))

```
# pipeline (greedy, fast; reproduces 12,056)
python Final_Model/pipeline.py --params data/Params-390_G50at80.json --horizon 2400 --provider greedy
python Final_Model/pipeline.py --suite                              # greedy vs known optimum, whole suite
python Final_Model/pipeline.py --params data/Params-390_G50at80.json --horizon 1440 --horizon-aware

# per-unit MILP (toys solve to proven optimum; the real plant runs out of memory beyond small horizons)
python Per_Unit_Model/run_unit_lr.py --params Toy_Test_Models/Params-LR1_base.json --horizon 62 --time 60

# C++ port — Linux/macOS only for this one-liner (`make` builds a Unix-style .so/-rpath binary):
cd CPP_Model && make && ./unit_lr --params ../Toy_Test_Models/Params-LR1_base.json --horizon 62 --time 60
# On Windows, `make` does NOT work as-is. Follow the manual MSYS2 UCRT64 build in CPP_Model/README.md
# (gendef/dlltool to make an import library from the pyscipopt .dll, then two g++ calls), which builds
# unit_lr.exe; run it with the same --params/--horizon/--time flags as above.

# Co-Pilot page: open Copilot/index.html in any browser.
# Co-Pilot panel: open simulator/simulator.html, Load a plant (built-in or upload a scenario JSON).

# regenerate the Co-Pilot brains + benchmark
python Copilot/_make_brains.py ; python Copilot/_benchmark.py
```

### Other scripts and writeups in `Final_Model/`

Beyond the four pipeline stages above, `Final_Model/` has:

- **`cumulative_bound.py`** -- a tighter proven ceiling for short horizons (a time-bucketed "fluid"
  relaxation), imported by `horizon_planner.py` to certify the 3-day/4-day brackets quoted above; not
  a scheduling model itself.
- **`min_makespan.py`** -- standalone: certifies a fastest-possible-completion bracket for the
  full-demand plan (`python Final_Model/min_makespan.py`).
- **`run_bottleneck_suite.py`** -- standalone regression test: runs `bottleneck_model.py` over all 14
  toys + Params-390 and checks the bound against the known optima
  (`python Final_Model/run_bottleneck_suite.py`).
- **`utilisation_check.py`** -- standalone, no solve: per-machine-group load vs. capacity from the
  plant data alone (`python Final_Model/utilisation_check.py <Params file> --minutes N`); see
  "Utilisation hint" in `Copilot/README.md` for the G50at80 numbers it reproduces.
- **`schedule_3day_390.csv` / `schedule_4day_390.csv`** -- the saved minute-by-minute schedules behind
  the 3-day and 4-day brackets above (from `horizon_planner.py`); not re-read by any script, kept as
  the concrete evidence for those numbers.
- **`repaired_schedule_390_runs.csv`** -- run-grouped (not per-unit) view of the Route 2 repair, read
  by `build_m8_repair_js.py` to build the Co-Pilot's machine-playbook display.
- **`Final_Model_Writeup.md`/`.pdf`** and **`Pipeline_Writeup.md`/`.pdf`** -- two longer per-stage
  explainers. `Pipeline_Writeup.md` is the current one (the self-contained greedy pipeline, 0.15 s
  end to end); `Final_Model_Writeup.md` is the earlier version it supersedes (its schedule still
  borrows M8's sequence) and is kept for the certificate's derivation detail.

## Important conventions

- Profit is **cash basis**: revenue − raw spend − fixed expense. Fixed expense is 20,000 per started week.
- Always use **`data/Params-390_G50at80.json`** (the shipped Params-390.json has G's demand/price swapped).
- Solver is **SCIP / PySCIPOpt only** (no CP-SAT, no time-indexed models).
- All toy scenario files live in **`Toy_Test_Models/`** (one folder; generators, network diagrams and
  hand-derived expected answers included).

## Folder map

| Folder | What it is |
|---|---|
| `Reports/` | The two reports (PDF + LaTeX source) -- `Goldratt_Final_Model_Report.pdf` (open first) and `Goldratt_Master_Report.pdf` (deeper per-unit-model writeup) -- and the presentation deck (`Goldratt_Presentation_Deck.pdf`, 47 landscape slides, with LaTeX source `Goldratt_Presentation_Deck.tex` and its two figures, built with pdflatex and the beamer class; it supersedes all earlier decks), a brief overview deck (`Goldratt_Overview_Presentation.pdf`, 25 slides, PDF only -- no LaTeX source in this repo), plus `Goldratt_Solved_Status.xlsx` (a status table of all 22 shipped solution files: which are proven optimal, which are plan-found-not-proven, which are bound-only). |
| `Per_Unit_Model/` | The per-unit MILP (the method) and its runners. |
| `Final_Model/` | The pipeline (plan, sequence, execute, verify) and the greedy dispatcher, plus diagnostics and two per-stage writeups -- see "Other scripts and writeups in `Final_Model/`" above. |
| `CPP_Model/` | Secondary C++ port of the per-unit MILP (SCIP C API) -- a build-speed experiment, not validated to the same completeness as the Python model, and not under active test. |
| `Copilot/` | The Co-Pilot page (`index.html`), its engine and benchmark. |
| `simulator/` | The course simulator with the Co-Pilot panel built in. |
| `Toy_Test_Models/` | The 14 toy scenarios, hand-derived answers, generators, diagrams. |
| `data/` | The full plant scenario (`Params-390_G50at80.json`). |
| `engine/` | Shared Python loader and scheduler code. |
| `docs/` | v6 changelog, Co-Pilot panel changelog, v6 formulation and math review. Reference only. |

Code depends on these names; do not rename them.

## History

`docs/CHANGELOG_v6.md` lists the v6 model changes; `docs/CHANGELOG_copilot.md` lists the Co-Pilot panel's v23-v41 feature history.

## Unsolved test case: Toy_Test_Models/Params-LR15_unsolved.json

A small valid toy (LR4 fan-out layout with a slower first station and opening cash 7,000) that is deliberately not solved. Load it and open the Co-Pilot: it shows "This plant has not been solved yet" and the solve command. Run `python Copilot/_make_brains.py Params-LR15_unsolved.json --exact-horizon 40` and reload: the panel then shows the M2 bound (420), Route 1 (420 over 40 min, proven optimal, equals the bound) and Route 2 (M8 optimal over 40 min, model value 450; cash-safe replay profit 180, lowest cash 6,970, verifier PASS). The panel after the solve is `docs/LR15_panel_after_solve.png` (made in the previous panel layout). Delete `simulator/copilot/solved/Params-LR15_unsolved.solution.json` and run `python Copilot/_make_brains.py` to return to the unsolved state.


## untested files demo/
Five plants with no solution, toy to mid size: Params-D1_two_products_shared.json, Params-D2_assembly_coef2.json, Params-D3_scarce_machine_mix.json (toys, horizons 70 to 90 min) and Params-D4_mid_plant_360like.json, Params-D5_mid_plant_310like.json (mid size, 960 min). Load one in simulator.html: the Co-Pilot shows "not solved yet" with the exact command for that file, for example `python Copilot/_make_brains.py Params-D1_two_products_shared.json`. Run it from the project root, then reload the page and load the same file. D4 and D5 are large for the offline solvers: M8 or the per-unit run may end at a time cap with no plan, and the panel then says so.

## Co-Pilot panel version history

The simulator Co-Pilot panel (`simulator/simulator.html` + `simulator/copilot/`) was built up through a
long series of small changes (v23 through v41: solution-file layout, solve-command suggestions, purchases
timelines, panel labelling, playbook simplification). That history is in `docs/CHANGELOG_copilot.md`; the
"What the Co-Pilot panel shows" section above already describes the end state, which is what the panel
does today.
