# How to verify everything (about 15 minutes for the Python/main-model steps; the C++ step, step 7, is optional and secondary)

## What is where

| Folder | One line |
|---|---|
| `Reports/` | The two reports (PDF) -- `Goldratt_Final_Model_Report.pdf` and `Goldratt_Master_Report.pdf` -- and the presentation deck `Goldratt_Presentation_Deck.pdf` (source `.tex` and figures alongside; 47 slides, numbers match the reports and the app), plus a brief overview deck (`Goldratt_Overview_Presentation.pdf`, 25 slides, PDF only). Open `Goldratt_Final_Model_Report.pdf` first, then `Goldratt_Master_Report.pdf` for the per-unit-model depth. |
| `simulator/` | The course simulator with the Co-Pilot panel. Open `simulator.html`. |
| `Copilot/` | The standalone Co-Pilot page (`index.html`) and its benchmark. |
| `Toy_Test_Models/` | The 14 toy scenarios (LR1 to LR14) with hand-derived answers. |
| `data/` | The full plant scenario. |
| `Per_Unit_Model/`, `Final_Model/`, `engine/` | The Python model, pipeline and shared code. |
| `CPP_Model/` | Secondary C++ port of the per-unit model -- optional, not validated to the same completeness as the Python model. |
| `docs/` | Handover, changelog, formulation notes. Reference only. |

Python steps need `pip install -r requirements.txt` once (or just `pip install pyscipopt`). Run every command from the folder that contains this file.

## Steps, with the expected result

1. **Simulator, full plant.** Open `simulator/simulator.html`. Click Load, pick 390, load it. The Co-Pilot panel shows the M2 bound ₹10,976 for this plant, "Route 1: not run", "Route 2: not solved yet" and the M2 quantities, with no console errors. Load `data/Params-390_G50at80.json` instead to see the Route 2 block (₹12,056).
2. **Simulator, toys.** Click Load, tick upload, choose `Toy_Test_Models/Params-LR13_multi_setup_cash.json`. Expect the M2 bound ₹1,190 and Route 1 "proven optimal over 78 min: ₹1,190" with its machine playbook; Route 2 reads "not solved yet". Repeat with LR14 (₹708 over 80 min), LR12 (₹1,248 over 90 min) and LR2 (₹800 over 60 min). Every node should show a number and every arrow should start and end on a node.
3. **Co-Pilot page.** Open `Copilot/index.html`. Expect ₹12,056 and 5,643 units, lowest cash ₹9,923; the playbook on this page is a dispatch replay that reproduces the verified numbers, not a solved schedule (the verified schedule is `Final_Model/repaired_schedule_390.csv`). The Benchmark tab lists all 15 scenarios.
4. **Python pipeline.** `python Final_Model/pipeline.py --suite`. Expect "10/14 certified" ("certified" is the pipeline status: executed profit equals the bound and the independent replay passed; the defined phrase is "optimal under the stated model conventions") and the plant row 12056. LR3, LR6 and LR8 are the uncertified rows (the per-unit model solves them).
5. **Python benchmark.** `python Copilot/_benchmark.py`. Expect "avg recovery 97.7%" and the plant 12056 / 12056.
6. **Per-unit MILP on toys (proven optima).**
   `python Per_Unit_Model/run_unit_lr.py --params Toy_Test_Models/Params-LR1_base.json --horizon 62 --time 60` gives 880.
   `python Per_Unit_Model/run_unit_lr.py --params Toy_Test_Models/Params-LR13_multi_setup_cash.json --horizon 78 --time 60` gives 1190.
   LR14 (`--horizon 80 --time 250`) is a known-hard case: on retest it did not reach 708 -- it hit the
   time limit at 472.00 (50% gap) at 250s, and at 590.00 (20% gap) even at 500s. The dual bound stays
   pinned at 708 (so that is the true optimum), but the primal side can't find/prove it in reasonable
   time without a warm start (not built). Treat 708 as the known target value, not as something this
   command currently reproduces -- do not re-claim "gives 708 in about three minutes" without rerunning it.
7. **C++ port -- optional, secondary (the only step that needs SCIP installed; steps 1-6 and 8 do not).** Python (steps 1-6) is the main, validated model; this step is a build-speed extension, not validated for everything, and not kept under active test. Install SCIP 10.0.x first (all proofs used SCIP 10.0, headers v10.0.2, via PySCIPOpt 6.3.0; install options for Windows, Linux and macOS are in `CPP_Model/README.md`, section "Installing SCIP"). On Linux/macOS: `cd CPP_Model`, run `make` and `make smoketest`. On Windows, `make` does not work (the Makefile targets a Unix-style build only) -- instead follow the manual MSYS2 UCRT64 build steps in `CPP_Model/README.md` (one-time toolchain + import-library setup, then two g++ calls) to produce `unit_lr.exe`, and run that on the same cases. Expect objectives 880, 720 and 708 (the 708 case takes about three minutes; I checked 880 and 720 on this tree and 708 in the earlier build, not rerun here).
8. **Reports.** Open both PDFs in `Reports/`. The final report's Co-Pilot table ends at LR14 and the plant; its recovery figure is 97.7%.

## Things to know

- ₹12,056 is the best known value for the full plant (verified schedule). Proven optima are for the toys only.
- The Co-Pilot plan is a fixed prescription for the starting state. Live re-planning was explored and not taken forward.

**Co-Pilot panel (solve first).** The panel shows, in order: the M2 upper bound; Route 1 (per-unit MILP, toys only: exact schedule with its solve time); Route 2 (M2 + M8 + cash-safe repair -- for Params-390 G50at80 this is the stored week result: profit 12,056 = bound, lowest cash 8,916, finish minute 1,544, replay verified; any other plant gets Route 2 too, generically, via `Copilot/_make_brains.py`, which runs M8 and replays it through `executor.py` + `verify_schedule.py`); then the M2 quantities and sell quota. Check: load `Toy_Test_Models/Params-LR2_setup.json` (Route 1: 800 over 60 min), `data/Params-390_G50at80.json` (Route 2 block, "Route 1: not run") and `simulator/default/Params-350.json` (bound -6,710, "Machine schedule: not solved yet", no playbook). Params-350 loses money because fixed expense is 34,000 over two weeks and even the bound is negative. For a new plant run `python Copilot/_make_brains.py --params NewPlant.json --exact-horizon MIN [--per-unit-limit SEC]`; see README.md for budgets and for Route 2. `Toy_Test_Models/Params-LR15_unsolved.json` has no solved file and shows only "not solved yet" plus the command. Rebuild Route 2 data with `python Final_Model/build_m8_repair_js.py`, and Route 1 data with `python Per_Unit_Model/export_exact_schedules.py --case LR2_setup --horizon 60 --out X.json` then `python Per_Unit_Model/build_exact_schedules_js.py DIR`.

M8 note: M8 has one mode: a slot's setup may overlap the wait for material and flows between slots are continuous (fractional); cash is checked over the whole horizon only. Every M8 plan is replayed through the cash-safe executor and the independent verifier. The stored week result (12,056) was produced earlier under the stricter rule (setup starts with the job); a schedule valid under that rule is also valid under the current one, it is replay-verified, and it equals the M2 bound 12,056. The current mode has not been run at week scale. On the toys it matches the per-unit optimum on LR12 H=90 and LR13 H=60/75/78 and reaches 708 on LR14 H=80 (about 93 s). On LR13 H=64 its value is 1,020, the M2 value, from a plan that needs cash of -50 at t=2; the cash-safe replay of that plan gives 930 against the per-unit optimum 935.
