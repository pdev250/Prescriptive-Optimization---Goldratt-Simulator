# LR5 cross-check in the Process Simulator

`LR5_coef_simulator.json` is a hand-built network for the third-party **Process Simulator** tool
(`simulator/`), used to manually cross-check the per-unit MILP's result for
toy case LR5 (the 2:1 BOM-coefficient test).

**Why this file looks different from `Params-LR5_coef.json`:** that file is our own MILP's input
format and correctly encodes "A6 needs 2 units of A3" as a numeric coefficient. The Process Simulator's
engine (confirmed by reading its source, `backEnd.js`) has no coefficient/quantity field at all — every
connection consumes exactly 1 unit. So this file represents the same 2:1 requirement as **three separate
single-unit stations** feeding A6 (A3, a clone of A3, and B3), each contributing exactly 1 unit, instead
of a weighted edge.

**Network:** A3 (proc 2) + clone-A3 (proc 2) + B3 (proc 3), all sharing one 2-machine pool, each feed
A6 (proc 4, 1 machine) → A9 (proc 2, 1 machine) → sells as A10 @ price 120, demand cap 11. Opening cash
10,000, fixed expense 0.

**Expected result, already proven by SCIP and the hand derivation:** 11 units sold, profit 990, ending
cash 10,990 (bottleneck: A6's single machine, 11 × 4 min = 44 min of processing).

**To use:** open `simulator/simulator.html`, click Load, select this file, run to
minute 50, and compare against the numbers above.
