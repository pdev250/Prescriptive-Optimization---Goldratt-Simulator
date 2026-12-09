# Co-Pilot

An in-browser prescriptive plan for the factory simulator. `index.html` loads the single engine file `../simulator/copilot/engine.js`, so keep the folder layout:
open it in any browser for the Recommended Plan (machine playbook, products, expected profit) and
the Benchmark (co-pilot vs single fixed rules vs the reference values on 15 scenarios). Inside
`simulator/simulator.html`, loading any plant - built-in or a scenario JSON uploaded through Load -
opens a Co-Pilot drawer with the plan for that plant: machine playbook in order (runs as station ×units (time), changeover minutes on the arrows), raw material to
buy at the start, expected profit with its revenue / raw / fixed breakdown, demand vs planned
sales, and cash at the start of each day.

M8 note: M8 has one mode: a slot's setup may overlap the wait for material and flows between slots are continuous (fractional); cash is checked over the whole horizon only. Every M8 plan is replayed through the cash-safe executor and the independent verifier. The stored week result (12,056) was produced earlier under the stricter rule (setup starts with the job); a schedule valid under that rule is also valid under the current one, it is replay-verified, and it equals the M2 bound 12,056. The current mode has not been run at week scale. On the toys it matches the per-unit optimum on LR12 H=90 and LR13 H=60/75/78 and reaches 708 on LR14 H=80 (about 93 s). On LR13 H=64 its value is 1,020, the M2 value, from a plan that needs cash of -50 at t=2; the cash-safe replay of that plan gives 930 against the per-unit optimum 935.

Utilisation hint: for every plant with a stored brain the panel also lists, per machine group, the processing load for the units the stored upper-bound plan sells in the horizon (the stated demand when no solved file is loaded), the minutes available (machines x minutes per machine-week x weeks) and U = load / available, with and without credit for opening WIP. Setups, breakdowns and waiting are excluded. It is a read-out of the plant data and changes no plan or bound. `Final_Model/utilisation_check.py <Params file> --minutes N` prints the full-demand version from the plant data alone (no solve); for G50at80 it gives U with WIP 59.0 / 43.6 / 47.7 / 37.3 / 57.3 % (Blue, Cyan, Red, Magenta, Brown).

Status in the simulator panel: the panel shows stored solve results only (M2 bound, Route 1 per-unit MILP for the toys, Route 2 M2 + M8 + cash-safe repair for Params-390 G50at80, and the M2 quantities); it builds no schedule in the browser. The standalone page `Copilot/index.html` still shows a dispatch replay of the G50at80 plant, which reproduces the verified numbers (profit, units, makespan, cash floor) but is not a solved schedule; the verified schedule is `Final_Model/repaired_schedule_390.csv`. The panel and replay are not a replay of the simulator: random draws in a run (breakdowns,
sampled times) shift the actual numbers, and the plan is the reference to steer back to.

## Who it is for, and how a manager uses it

The user is a plant or production-line manager. His scenario - demand and prices, the plant
layout, machines, processing and setup times, starting cash - arrives as one JSON file from his
engineering or architecture team, or he builds it himself. The flow is:

1. **Solve.** He loads the JSON in the simulator (Load → upload). The co-pilot solves the
   scenario offline (`python Copilot/_make_brains.py --params FILE.json`); the panel reads the
   stored result. No solver runs in the browser, and an unsolved plant shows "not solved yet".
2. **Read the prescription.** The panel states the plan directly: which machine runs which
   station in what order, what raw material to buy at the start (e.g. 20 units of A in the first
   hour), the expected profit with its revenue / raw / fixed breakdown, demand vs planned sales,
   and cash at the start of each day with the lowest point flagged.
3. **Rehearse.** He runs the scenario in the simulator and watches the plan play out visually
   against the plant on screen: throughput against the plan's expected profit (best known,
   heuristic - no proven optimum exists at full-plant scale), and the cash position as the week
   progresses.
4. **Run the line.** The same prescription - machine allocations by day, purchase quantities,
   production order - transfers to the real line.

Stated limitation: the plan is computed at mean processing and setup times. Variation in times
and machine failures (breakdowns) are not modelled; the simulator run remains useful as a
rehearsal of the sequence and the cash profile, not as a guarantee of the numbers.

## Intended use alongside the course

The simulator accompanies the Manufacturing Design and Strategy course, where each assignment is
set on a Params file. The co-pilot is intended to sit alongside that assignment as a teaching
aid: load the assignment's Params file, see a plan for it, and rehearse the plan in the
simulator. The Benchmark tab shows the same solver against single fixed dispatch rules on the 14
toy scenarios (with MILP-proven optima) and the full plant (best-known heuristic value), which is
a compact way to show in class what a solver adds over fixed rules.

## Live re-planning: explored, not taken forward

An earlier version re-planned from the live game state on every event; it was explored and not taken
forward (setup churn: the plan treats machine moves as free while the simulator charges setup time on
every move). The shipped behaviour is the fixed prescription for the starting state.

Two simulator bugs surfaced by this work and were fixed in `simulator/backEnd.js`: removing a
machine from a station matched the wrong extra machine (it compared a parking-pixel coordinate
against the resource index, so the match always failed), and promoting an extra machine to the
base slot overwrote the station's finished-goods buffer with zero. Both corrupted any run with
mid-week machine moves, manual or advised. A third fix is in
`simulator/simulator.html`: loading a scenario whose columns have different lengths (the
deep-diamond toy, LR14) crashed the loader and the run loop, which index the grid as a rectangle;
short columns are now padded with inert dummy nodes on load. No plant data is changed by the
padding.

## Regenerating

```
python Copilot/_make_brains.py     # rebuild brains (the 21 built-in solution files in simulator/copilot/solved/ + Copilot/copilot_brain.json)
python Copilot/_benchmark.py       # rebuild Copilot/benchmark.json (15 scenarios vs proven / best-known references)
```
