# The Per-Unit (Non-Time-Indexed) Scheduling Model

**Goldratt factory optimisation — Params-390**
Phase 3 write-up. SCIP / PySCIPOpt only. Companion to the Phase 1 (M8 slot-sequencing) write-up.

---

## 1. Why this model exists (inspiration)

The brief for this phase was to **move away from the time-indexed formulation**. The reason is size. A time-indexed model puts a decision on every (job, minute) pair, so its variable count grows with the horizon. Params-390 runs a 2,400-minute week, which makes a minute-grid model enormous for the full 8-product, 27-station plant.

Phase 1 (the M8 model) avoided a clock grid by using **position slots** on each machine, but it needs a slots-per-machine budget fixed in advance, and the slot count (36) had no proven source — it was inherited from a heuristic.

This model answers that question in a different way, through per-unit identity:

Every physical unit that could be produced is its own object with its own *continuous* completion time. There is no clock grid, so the size does not depend on the horizon.
- **Stations are customers, machines are vehicles.** A machine is routed from one station to the next; the setup (changeover) time is the "travel time" between two customers. Several vehicles (machines in a group) can serve the queue.
- **Flow, not path enumeration.** Material is matched unit-to-unit as it moves up the lines, instead of enumerating full product routes.
- **Transfer batch of one**, setup charged only on a real changeover (never for a machine that merely idles), revenue at the instant a finished unit completes, raw paid at purchase with zero lead time, zero salvage at the horizon.

The model's size comes only from **data-derived unit counts**, never a guessed budget. That is the direct answer to "where does the number come from": it is a proof from the demand, the bill of materials, and the machine capacity, shown in Section 6.

---

## 2. Sets and data

| Symbol | Meaning |
|---|---|
| `s` | a station (node), named column-letter + row, e.g. `A3`, `A6`, `A9`. Row 3 = first processing line (blue), row 6 = second (cyan), row 9 = last (red). |
| `(s, j)` | the j-th production unit of station `s` (j = 0,1,2,…) |
| `g` | a machine group (blue, cyan, red, …); `machines[g]` identical machines |
| `d` | a demand node / finished product, e.g. `A10` |
| `proc(s)` | processing minutes for one unit of `s` |
| `setup(s)` | changeover minutes to switch a machine onto station `s` |
| `wip(s)` | opening work-in-process: units of `s` already finished at time 0 |
| `coef` | units of an input consumed to make one unit of the consumer |
| `H` | the planning horizon in minutes (an MILP-side parameter; the simulator itself always runs a full 2,400-minute week) |

---

## 3. Decision variables

| Variable | Type | Meaning |
|---|---|---|
| `a[s,j]` | binary | unit `(s,j)` is produced |
| `S[s,j]` | continuous ≥ 0 | its start time; it completes at `Z = S + proc(s)` |
| `r[i,q,c,k]` | binary | supply unit `q` of node `i` is consumed by consumer unit `(c,k)` *(only for nodes with several consumers or that are also sold)* |
| `sv[i,q,d]` | binary | supply unit `q` of node `i` is sold as finished product `d` |
| `x[g,m,u,v]` | binary | on machine `m` of group `g`, unit `v` is processed immediately after unit `u` |
| `xs[g,m,v]`, `xt[g,m,v]` | binary | `v` is the first / last unit on machine `m` |
| `y[·], z[·]` | binary | cash-timing indicators (Section 5.6) |

A "supply unit" of a node is its opening WIP (available at time 0) followed by its production units `(s,j)`.

---

## 4. The objective

Maximise profit over the horizon:

```
maximise   Σ price(d)·(units of d sold)      [revenue, at completion]
         − Σ raw_cost(s)·a[s,j]              [raw paid at purchase, every unit made]
         − fixed_expense                     [one full week per started week]
```

Raw cost is charged on **every unit produced**, sold or not, so unsold units are a pure loss (zero salvage).

---

## 5. Constraints

### 5.1 Existence and symmetry
Same-station units are interchangeable, so we force the first units to come first and to be time-ordered. This removes a large amount of symmetry.
```
a[s,j] ≤ a[s,j-1]
S[s,j] ≥ S[s,j-1]
```

### 5.2 Lead time (valid earliest start)
`L[s]` is the earliest minute the first unit of `s` could possibly start, derived from the chain of upstream processing. **An input that already has enough opening WIP for the first unit imposes no lead** — the unit can consume that WIP at time 0.
```
S[s,j] ≥ L[s]·a[s,j]
```

### 5.3 Material — ordered matching (single-consumer nodes)
If a produced node feeds exactly one station and is not itself sold, both its supply units and the consumer units are time-ordered, so matching the k-th consumer with the next `coef` supply units in order is optimal (exchange argument). No routing variable is needed:
```
for the t-th of the coef inputs of (c,k):   idx = k·coef + t
   a[c,k] ≤ a[supply idx]                         (that input unit must exist)
   Z(supply idx) ≤ S[c,k]                         (produced before consumed)
   if idx is beyond the supply list            →  a[c,k] = 0
```

### 5.4 Material — routing (shared or sold nodes)
A node that feeds **several** stations (e.g. `D3 → C6, A6, E6` in Params-390) or is also sold directly needs an explicit choice of where each of its units goes:
```
Σ_q r[i,q,c,k] = coef · a[c,k]                   (each consumer unit gets its coef inputs)
Σ (uses of supply unit q) ≤ (q exists)           (each unit used at most once)
r[i,q,c,k] = 1  ⇒  Z(q) ≤ S[c,k]                 (produced before consumed)
```

### 5.5 Machines as vehicles
Each machine is a route through the units it processes.
```
first use pays setup:   S[v] ≥ setup(v) − H·(1 − xs[g,m,v])
arc timing:             S[v] ≥ S[u] + proc(u) + setup(u→v) − H·(1 − x[g,m,u,v])
                        setup(u→v) = 0 if u, v are the same station, else setup(v)
one start per machine:  Σ_v xs[g,m,v] ≤ 1
flow conservation:      in(v) = out(v) on each machine
each existing unit on exactly one route across the machines of its group
```
Because time strictly increases along a route, no sub-tour elimination is needed. Idle time is never charged a setup; a changeover is charged only when the station actually changes.

Identical machines in a group are symmetric, so we order them by busy time:
```
load[g,0] ≥ load[g,1] ≥ …
```

### 5.6 Cash (time-resolved, not just end-of-horizon)
Cash falls at a purchase and rises at a sale. For every purchase event `e` that happens, cash just after it must be ≥ 0:
```
init_cash + Σ(revenue of sales completed by S_e) − Σ(cost of purchases made by S_e) ≥ −Mc·(1 − a_e)
```
A sale completing at the same instant counts first. The indicators `y` (a sale is counted only if it completed by `S_e`) and `z` (a purchase is counted if it was made by `S_e`) linearise "by `S_e`". A final aggregate check adds the fixed expense:
```
init_cash + revenue − purchases − fixed ≥ 0
```
When opening cash already covers every purchase that could ever be made, the per-event cash constraints are dropped (they cannot bind), leaving only the final check.

---

## 6. Where the unit count comes from (the sizing proof)

For each station the model derives an upper bound `U[s]` on how many units are worth producing, from the data alone:

1. **Station ceiling** — explode the demand back through the bill of materials and net out opening WIP (the same MRP logic the simulator uses). A station is never asked to make more than its consumers plus its own direct demand can absorb.
2. **Lead time `L[s]` and tail time `T[s]`** — the earliest a unit can start and the time still needed downstream after it finishes.
3. **Machine capacity** — at most `machines · ⌊(H − L − T) / proc⌋` units of a station fit in its usable window.
4. Two consistency passes: a station cannot out-produce its inputs, and cannot out-produce what its consumers plus demand will absorb.

On LR1 at H = 62 this gives `U = 11` for the left chain, and 11 is exactly the optimum — a proof, not a guess. That is the point of the model: every number has a proven source.

---

## 7. How every answer is checked (independent verification)

Two independent checks run on every result, both SCIP-only:

1. **Replay checker** (`extract_and_verify`): a separate pass that re-derives the schedule from the solved variables — machine overlaps and setups, material timing, the ordered-matching re-derivation, sold ≤ demand, a minute-by-minute cash replay with sales-first-on-ties, and the profit reconciliation. It never trusts the model's own objective.
2. **Time-indexed cross-check** (`time_indexed_check.py`): a *different* formulation (1-minute grid, no per-unit identity) solved by SCIP. When the two formulations agree, that agreement is the evidence. It handles opening WIP but cannot model setups, so setup cases are cross-checked by the replay checker and hand derivation instead.

The **ledger** (`ledger.py`) prints, for any solved case, the cash event stream, each sold unit traced back through its matching/routing choices to the raw purchases, and a per-station balance (made + WIP − consumed − sold = left over), with the left-over count computed, not assumed.

---

## 8. Code audit — refinements folded in this round

| # | Finding | Class | Status |
|---|---|---|---|
| 1 | **Lead time respects opening WIP.** With opening WIP the first unit can start at time 0, so `L[s]` treats an input with enough opening WIP as imposing no lead. This matters for Params-390, which carries 94 units of opening WIP. | Correctness | Adopted; validated by the new LR10 toy. |
| 2 | **Cash big-M is tight.** `Mc = max(0, Σcost·U − init_cash)` is the tightest valid value; a larger `Mc` weakens the linear relaxation and slows the solver on cash-binding cases. | Performance | Adopted. |
| 3 | The ledger computes leftovers and traces every sold unit generically, with no hard-coded tables. | Reporting | Adopted (previous round). |
| 4 | Verification uses a SCIP time-indexed cross-check, keeping the toolchain SCIP-only. | Process | Adopted (previous round). |

Solver settings (`aggressive` heuristics + a branching priority on the existence variables) change only the **search order**, never the optimum. A `--plain` flag runs default SCIP so the two can be compared; a formal ablation has not been done.

---

## 9. Results on the toy suite

Eleven toy maps (LR1–LR11, thirteen scenarios with the horizon/cash variants), each with a hand-derived optimum, run through both SCIP models. **Every per-unit result is proven optimal, matches the hand answer, and passes the independent replay check.** The detailed table is in `Comparison_Analysis.md`.

*(Superseded by the 26 November round — Section 12. The suite now has 13 maps / 15 scenarios, LR1–LR13, and solves end to end under the recommended flags with no cross-checks still open.)*

The single most important result this round: **LR3 now solves.** Before the cash big-M tightening (correction #2) the per-unit model could not even find the optimal incumbent on LR3 — it was stuck at a profit of 400 against a bound of 880. With the tighter `Mc` it proves the optimum of 800 (621 s). The startup cash lag you questioned is real and the model captures it exactly: opening cash of 40 lets only two units be bought before the first sale, which costs one unit over the horizon (10 units, not 11).

(LR3, LR5, LR8 solve in a few hundred seconds, so their times are from the cloud; the device caps a single solve at ~120 s and reaps background jobs, so those three cannot run there. Everything else ran on your device.)

What each map was built to exercise:

- **LR1** pure flow + precedence, cash never binds.
- **LR2** a setup (first use pays, same-station carry-over free).
- **LR3** cash binds hard (opening cash 40) — the startup lag you flagged.
- **LR4** one shared intermediate feeding **three** customers (routing variables).
- **LR5** a coefficient > 1 (one unit needs 2× an input).
- **LR6** an intermediate that can be **sold directly or finished** (sale + routing on the same node).
- **LR7** two raw materials and a fixed expense, reconciled in the ledger.
- **LR8** a diamond (two lines converge, then fan out) with cash binding — the first case where the per-unit cash constraint actually bites (minimum cash reaches 0).
- **LR9** an edge map: a profitable chain, a money-losing chain, and a chain that cannot finish in time.
- **LR10** opening WIP (validates correction #1).
- **LR11** a real A→B→A changeover on one machine (setup charged only on the switch; the optimiser batches same-station runs).

---

## 10. Weaknesses and shortcomings (honest list)

1. **The cash layer is the performance bottleneck.** It uses on the order of (purchases)² ordering binaries with big-M. It is correct and — after the big-M tightening, and again after the tightening round (Section 12) — now solves every cash case, but it is still heavy: LR3_cash (~500 s with `--fix-cash` on the core model) is by far the slowest case in the suite, while every non-cash case solves in seconds. The 26 November round also established *why* it's still slow — LR3 is primal-bottlenecked, not dual-bottlenecked, which points squarely at warm-starting (Section 12) rather than further relaxation-tightening as the next lever. This remains the part most likely to block the full-plant run.
3. **Scaling to Params-390 is unproven.** The full plant is ~5,600 units; the machine-arc variables alone would run to tens of millions. No mid-size scaling study has been done.
4. **Opening raw stock and zero-processing-time stations are not supported** (guarded by an assertion). No current data needs them, so this is a documented limitation.
5. **Setups are tested only on small maps** (LR2, LR11). Params-390 has real setups (15 / 15 / 5 minutes).
6. **Machine failures are ignored.** The LR files carry the simulator's failure settings (mean time to failure 1000, to repair 10), so a simulator run may apply them.
7. **The ground truth shares my conventions.** The expected answers were hand-derived by me and the two cross-checks use the same accounting rules. The real simulator has **not** been run on any LR file, so the conventions themselves are not yet independently confirmed.
8. **Solver settings are tuned but unmeasured** (no ablation).

---

## 11. What is needed before this is production-grade

1. **Make the cash layer light enough to scale** — the (purchases)² ordering binaries are the slowest part. Options: a tighter cash formulation, or warm-start the per-unit model from the fast time-indexed solution (a legitimate speed-up that does not change the optimum). This is the top priority for the full-plant run.
2. **A scaling study** — sweep the horizon on a mid-size instance and measure how the per-unit model grows, then decide whether the full Params-390 needs a decomposition (e.g. solve the bottleneck group first).
3. **Run the real simulator on the LR files** to confirm the conventions (revenue at completion, raw at purchase, one fixed charge, zero salvage) independently of my hand derivations.
4. **Settle node-unit identity** (one object per produced unit) versus raw-unit identity (one object per purchased raw).
5. Support opening raw stock; re-time M8 Phase 1 with the station ceiling on vs off.

---

## 12. The tightening round and the v6 core — exact big-M tightening, routing-safe windows, and two harder toys

This round followed a design review that raised several reformulation ideas (station-level routing with a material check, a station×machine allocation matrix, branch-and-price, a no-cash conditional solve). A literature pass placed the model in the unit-specific event-based continuous-time scheduling family (Ierapetritou–Floudas lineage) and pointed at big-M tightening as the standard, highest-leverage fix for exactly this kind of indicator-constraint MILP — lighter-weight than a reformulation, and the one adopted first.

The round produced four exact controls — none changes what the true optimum is, each is either a redundant-decision fix or a provably valid tightening. In v6 the two tightenings are part of the core model, derived from unconditional variable bounds so they are valid by construction:

| Control | What it does | Status |
|---|---|---|
| Material readiness | Propagates a material-aware readiness floor through the BOM and folds station setup into it; applied as an unconditional lower bound on `S` (a unit whose floor exceeds its latest feasible start is fixed off). Tightens the *earliest*-start side of the model. | Core model |
| Tightened big-M | Replaces the global-horizon big-M on the machine-arc, material, and cash-sale constraints with a per-instance bound built from earliest/latest-start windows (`_est()`/`_lst()`). The single biggest lever of the round — this is what finally closes LR3_cash on its own. | Core model |
| `--fix-cash` | For a same-station purchase pair where time-ordering already fixes the sequence, pins the ordering indicator directly instead of adding a redundant big-M constraint. | Opt-in, verified |
| `--prune-arcs` | Exact arc pruning from the same earliest/latest windows. | Opt-in |
| Demand cuts | A supply-side cut (sales of a source station ≤ its existing units). It is the aggregate of the per-unit use-once rows, so it adds no strength to the relaxation. | Removed |

**The tightened big-M's earliest-start window uses the base lead time, not the material-propagated floor.** This decoupling of the two controls is deliberate and is required on diamond-shaped BOMs (two chains converging then diverging): an early unit on a shared node can be routed to *either* downstream consumer, so a value tied to one consumer is not a safe bound for the other, while the base lead time is valid for every routing. `LR8_diamond_cash` at cash 10000 (optimum 590) and `LR12_setup_diamond` exercise exactly this structure and keep it under permanent test.

**Two new toy cases** were built specifically because the existing suite under-tested setup + cash together: `LR12_setup_diamond` (a diamond BOM with setups at every stage, hand-derived optimum 1248) and `LR13_multi_setup_cash` (a linear chain with every input coefficient 1, setup, and a binding cash constraint (opening cash 10), hand-derived optimum 1190). Both solve to their proven optima under the recommended flags.

**An extended version of the tightening** — applying the same per-instance bound to the M-cut, the material produced-before-consumed constraints, and the cash purchase-ordering constraint (all previously left at the global horizon) — was evaluated and not adopted: it is a net performance *negative*, and specifically does not help the one case it targets (LR3_cash sits at the same primal value with a *looser* dual bound). The diagnosis: LR3's bottleneck is primal, not dual — SCIP already proves the correct bound, it just can't find a good feasible schedule — so further relaxation-tightening, which only sharpens the dual side, cannot help and only perturbs the search. Recorded here so it is not re-attempted.

**Current validated state** (supersedes Section 9's table): running
```
python run_lr_suite.py --fix-cash --unit-time 700
```
from the project root solves the toy suite (LR1–LR13 at the time; LR14 was added later and closes at 708) to their proven, hand-derived optima — zero DIFFs. **LR3_cash — the project's longest-standing open item — now closes cleanly in ~500 s under the core model with `--fix-cash`**, so this is the first clean, unambiguous closure.

**Recommended next step (not yet built):** an MIP warm start seeded from the pipeline's own greedy schedule. It is the correct lever for a primal-bottlenecked case like LR3, and — per Section 11's note — likely the same lever needed to make the cash layer scale to the full Params-390 plant. Branch-and-price (one column per machine route, built incrementally) and a running-balance cash reformulation remain longer-range roadmap items, documented but not started.

---

*Files: `unit_model.py` (model + sizing + replay checker + the four 26 Nov flags), `ledger.py` (reconciliation), `run_unit_lr.py` (single-case runner), `time_indexed_check.py` (independent SCIP cross-check), `run_lr_suite.py` (whole-suite table), `make_toy.py` (toy-case generator, new this round). Run from the project root so `engine/` and `data/` are on the path.*
