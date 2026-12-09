"""
gsim_models.py -- bound detection only: M2, the horizon-aggregate BOM MILP.

M2 ignores sequencing entirely (one setup per station, perfect batching, no cash timing) and
gives a fast, mathematically exact UPPER BOUND on what any schedulable plan could ever earn in
a given horizon -- it can only ever be too generous, never too strict.

An earlier, implementable, deadline-constrained schedule (M3/M4, a time-indexed MILP dividing
time into fixed periods) lived in engine/stepped_time_planner.py; it is not imported by any
current script (pipeline.py, run_m8.py, run_unit_lr.py) and was removed in the Dec 2026 cleanup
as dead code. See docs/Final_Model_Explained.md for its historical day 1-3 numbers (flagged there
as superseded).

Maximises  Z = revenue - raw-material purchases - fixed expense  (cash basis, closing stock worth 0).
Reported alongside: the "course-style" net profit  sales - COGS(of units sold) - fixed expense, which values
opening WIP and is the figure printed in the group's Param 390 report (10,566).

Formulation reference: Sections 5 and 6 of the report (Model Formulation and Code Preparation).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from pyscipopt import Model, quicksum, SCIP_PARAMSETTING

from .gsim_loader import Instance, MIN_PER_MACHINE_WEEK


# --------------------------------------------------------------------------- common
@dataclass
class SolveOptions:
    time_limit: float = 600.0     # seconds
    gap: float = 1e-4             # relative MIP gap
    seed: int = 0
    verbose: bool = False
    avail: str = "none"           # "none" -> 1.0 ; "auto" -> MTTF/(MTTF+MTTR) from the file
    int_x: bool = True            # whole-unit production and purchases (a plan must be typeable into the simulator)
    hold_rate: float = 0.0        # cost of capital / holding cost per DAY as a fraction of inventory value (objective O2)
    heur: str = "default"         # "aggressive" -> emphasise SCIP primal heuristics (better incumbents on tight horizons)


def _availability(inst: Instance, opts: SolveOptions) -> dict:
    if opts.avail == "auto":
        return {g: grp.availability for g, grp in inst.groups.items()}
    return {g: 1.0 for g in inst.groups}


def _configure(m: Model, opts: SolveOptions) -> None:
    if not opts.verbose:
        m.hideOutput()
    m.setParam("limits/time", opts.time_limit)
    m.setParam("limits/gap", opts.gap)
    m.setParam("randomization/randomseedshift", opts.seed)
    if opts.heur == "aggressive":
        # emphasise primal heuristics: finds much stronger incumbents on tight horizons,
        # where the default settings leave the solver stuck far below the optimum.
        m.setHeuristics(SCIP_PARAMSETTING.AGGRESSIVE)


def _x_bound(inst: Instance, sid: str, N: dict, A: dict, horizon_min: float) -> float:
    """Tight big-M for station `sid`: the smaller of what could ever be demanded and what its group can make."""
    demand_bound = sum(N[sid].get(d, 0.0) * inst.products[d].demand for d in inst.products)
    st = inst.stations[sid]
    grp = inst.groups[st.group]
    if st.proc > 0:
        cap_bound = A[st.group] * grp.machines * horizon_min / st.proc
        return min(demand_bound, cap_bound)
    return demand_bound


def _final_cogs(inst: Instance) -> dict:
    cu = inst.unit_material_cost()
    return {d: (cu[p.sources[0]] if p.sources else 0.0) for d, p in inst.products.items()}


# --------------------------------------------------------------------------- result container
@dataclass
class Result:
    model_name: str
    status: str
    gap: float | None
    z: float | None = None                 # cash-basis profit (objective)
    revenue: float = 0.0
    purchases_cost: float = 0.0
    fixed: float = 0.0
    net_profit_course: float | None = None  # sales - COGS(sold) - fixed
    end_cash: float | None = None
    production: dict = field(default_factory=dict)     # station -> units over the run
    purchases: dict = field(default_factory=dict)      # raw material -> units over the run
    sales: dict = field(default_factory=dict)          # product -> units
    release_limits: dict = field(default_factory=dict)  # station -> recommended limit (units, rounded up)
    group_load: dict = field(default_factory=dict)     # group -> {"run_min", "setup_min", "capacity_min"}
    # M3 only
    delta: float | None = None
    machines: dict = field(default_factory=dict)       # (station, t) -> machines
    switch_ins: dict = field(default_factory=dict)     # (station, t) -> machines switched in
    purchase_schedule: list = field(default_factory=list)  # (t, material, qty)
    production_by_period: dict = field(default_factory=dict)  # (station, t) -> units planned
    cash_path: list = field(default_factory=list)
    finish_min: float | None = None
    finish_lb_min: float | None = None     # rigorous lower bound on the finishing time (bottleneck), minutes
    capital_days: float | None = None
    objective_value: float | None = None
    holding_cost: float = 0.0
    best_bound: float | None = None
    notes: list = field(default_factory=list)


def horizon_minutes(inst: Instance, horizon_min: float | None) -> float:
    """The run length in minutes: the Param file's own weeks, or an explicit override."""
    return inst.horizon_minutes if horizon_min is None else float(horizon_min)


def weeks_fixed(inst: Instance, horizon_min: float | None) -> float:
    """Fixed expense owed over the run: one week's charge for each (partial) week operated in."""
    if horizon_min is None:
        return inst.total_fixed
    weeks = max(1, math.ceil(round(horizon_min) / MIN_PER_MACHINE_WEEK - 1e-9))
    return weeks * inst.fixed_expense


def _finish_result(inst, m, res: Result, x_tot, q_tot, y_tot, setup_min, horizon_min=None) -> Result:
    cogs = _final_cogs(inst)
    H = horizon_minutes(inst, horizon_min)
    res.production = {s: v for s, v in x_tot.items() if v > 1e-6}
    res.purchases = {k: v for k, v in q_tot.items() if v > 1e-6}
    res.sales = {d: v for d, v in y_tot.items() if v > 1e-6}
    res.revenue = sum(inst.products[d].price * v for d, v in y_tot.items())
    res.purchases_cost = sum(inst.raws[k].cost * v for k, v in q_tot.items())
    res.fixed = weeks_fixed(inst, horizon_min)
    res.z = res.revenue - res.purchases_cost - res.fixed
    res.net_profit_course = res.revenue - sum(cogs[d] * v for d, v in y_tot.items()) - res.fixed
    res.end_cash = inst.init_cash + res.z
    res.release_limits = {s: math.ceil(v - 1e-6) for s, v in x_tot.items() if v > 1e-6}
    for g, grp in inst.groups.items():
        run = sum(inst.stations[s].proc * x_tot.get(s, 0.0) for s in inst.stations if inst.stations[s].group == g)
        res.group_load[g] = {"run_min": run, "setup_min": setup_min.get(g, 0.0),
                             "capacity_min": grp.machines * H}
    return res


# --------------------------------------------------------------------------- M2
def build_m2(inst: Instance, opts: SolveOptions, horizon_min: float | None = None):
    m = Model("gsim_m2")
    A = _availability(inst, opts)
    N = inst.units_needed_per_product()
    keep = inst.reachable_stations()
    H = horizon_minutes(inst, horizon_min)

    # ---------------------------------------------------------------- DECISION VARIABLES
    # x[s] : units produced at station s over the whole horizon   (q_s in the brief)
    # z[s] : 1 if station s is used at all (triggers its one setup charge) -- a modeling
    #        device, not one of the 9 real-world rules; see the "link" constraint below
    # q[r] : units of raw material r purchased over the whole horizon   (b_r in the brief)
    # y[(d,s)] : units of product d sold, sourced from station s   (q_d in the brief)
    x = {s: m.addVar(f"x_{s}", vtype="I" if opts.int_x else "C", lb=0) for s in keep}
    z = {s: m.addVar(f"z_{s}", vtype="B") for s in keep}
    q = {r: m.addVar(f"q_{r}", vtype="I" if opts.int_x else "C", lb=0) for r in inst.raws}
    y = {(d, s): m.addVar(f"y_{d}_{s}", vtype="I" if opts.int_x else "C", lb=0) for d, p in inst.products.items() for s in p.sources if s in keep}

    def used(node):
        return (quicksum(a * x[j] for j, a in inst.consumers.get(node, {}).items() if j in keep)
                + quicksum(y[(d, node)] for d in inst.products if (d, node) in y))

    # CONSTRAINT 4/5/8 (aggregate form -- no time index, so no precedence LAG is enforced,
    # only that total production over the whole horizon covers total consumption; opening
    # WIP/stock is the one-time credit): "can't use more of a node than was ever on hand."
    for s in keep:
        m.addCons(inst.stations[s].wip + x[s] - used(s) >= 0, name=f"bal_{s}")
    for r, rm in inst.raws.items():
        m.addCons(rm.stock + q[r] - used(r) >= 0, name=f"bal_{r}")

    # CONSTRAINT 2 + 3 (aggregate form): shared machine-group capacity, with ONE setup
    # charge per station that runs at all (z[s]) rather than per switch-in -- this model
    # ignores sequencing entirely, which is exactly what makes it a safe UPPER BOUND, not
    # an implementable plan (the old sequencing-aware M3/M4 model was removed as dead code,
    # Dec 2026 cleanup -- see docs/Final_Model_Explained.md, flagged there as superseded).
    for g, grp in inst.groups.items():
        sts = [s for s in keep if inst.stations[s].group == g]
        if not sts:
            continue
        m.addCons(quicksum(inst.stations[s].proc * x[s] + inst.stations[s].setup * z[s] for s in sts)
                  <= A[g] * grp.machines * H, name=f"cap_g{g}")

    # Fixed-charge LINK (not one of the 9 real-world rules -- a standard MILP device):
    # forces z[s] = 1 whenever x[s] > 0, with the tightest possible big-M, so the setup-time
    # term above only applies to stations actually used.
    xbar = {}
    for s in keep:
        xbar[s] = _x_bound(inst, s, N, A, H)
        m.addCons(x[s] <= xbar[s] * z[s], name=f"link_{s}")

    # CONSTRAINT 1: demand ceiling -- can't sell more of any product than customers want.
    for d, p in inst.products.items():
        edges = [y[(d, s)] for s in p.sources if (d, s) in y]
        if edges:
            m.addCons(quicksum(edges) <= p.demand, name=f"dem_{d}")

    revenue = quicksum(inst.products[d].price * y[(d, s)] for (d, s) in y)
    purchases = quicksum(inst.raws[r].cost * q[r] for r in inst.raws)
    # CONSTRAINT 6/7 (aggregate form -- checked once for the whole horizon, not period by
    # period): total purchases must be payable from opening cash plus total sales revenue.
    # (the last week's fixed charge may push the closing balance below zero, which the
    # simulator allows; a true period-by-period cash floor needs M3's time index)
    m.addCons(inst.init_cash + revenue - purchases >= 0, name="cash_before_fixed")

    # OBJECTIVE (Type 1 from the brief): maximize cash profit = revenue - purchases - fixed,
    # for this fixed horizon H. weeks_fixed() applies CONSTRAINT 7 (full charge per
    # part-week operated in).
    m.setObjective(revenue - purchases - weeks_fixed(inst, horizon_min), "maximize")
    return m, dict(x=x, z=z, q=q, y=y)


def solve_m2(inst: Instance, opts: SolveOptions | None = None, horizon_min: float | None = None) -> Result:
    opts = opts or SolveOptions()
    m, v = build_m2(inst, opts, horizon_min=horizon_min)
    _configure(m, opts)
    m.optimize()
    status = m.getStatus()
    if m.getNSols() == 0:
        return Result("M2", status, None, notes=["no feasible solution found"])
    val = m.getVal
    x_tot = {s: val(var) for s, var in v["x"].items()}
    q_tot = {r: val(var) for r, var in v["q"].items()}
    y_tot = {}
    for (d, s), var in v["y"].items():
        y_tot[d] = y_tot.get(d, 0.0) + val(var)
    setup_min = {}
    for s, var in v["z"].items():
        g = inst.stations[s].group
        setup_min[g] = setup_min.get(g, 0.0) + inst.stations[s].setup * round(val(var))
    res = Result("M2", status, m.getGap())
    return _finish_result(inst, m, res, x_tot, q_tot, y_tot, setup_min, horizon_min=horizon_min)


