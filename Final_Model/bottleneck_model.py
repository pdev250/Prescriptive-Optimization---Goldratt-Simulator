"""Bottleneck-first aggregate model (Goldratt drum-buffer-rope, layer 1 of the final architecture).

WHAT IT IS
  A tiny SCIP MILP over PRODUCTION QUANTITIES only -- no clock grid, no per-unit identity, no sequencing.
  One integer per station (units produced), one binary per station with a setup (station used at all),
  one integer per (product, source) pair (units sold). Size is ~tens of variables for any Params file,
  so it solves in milliseconds -- including the full Params-390.

WHAT IT PROVES
  Every constraint is a valid RELAXATION of the exact per-unit model, so its optimum is a PROVEN UPPER
  BOUND on the achievable profit. Whenever a feasible schedule reaches this bound (M8's 12,056 on
  Params-390; the per-unit model's optima on the toys), optimality of that schedule is CERTIFIED by a
  milliseconds-level computation instead of a 40-minute MILP. On toys where timing or cash-in-time bind
  (LR3, LR6, LR8@40), the bound stays above the true optimum -- closing that gap is exactly the job of
  the per-unit layer (layer 2), never of this one.

THE CONSTRAINTS (all valid relaxations)
  1. u[s] <= U[s]            data-derived per-station ceiling: MRP demand explosion netted for opening
                             WIP, machine-window capacity floor((H-L-T)/proc), and the input/absorption
                             consistency passes -- all reused verbatim from unit_model.unit_bounds.
  2. flow balance            consumers + direct sales of node i  <=  units produced at i + opening WIP.
  3. demand caps             sold(d) <= demand(d).
  4. group capacity (drum)   for each machine group g:
                                 sum_s proc_s*u_s + sum_s setup_s*y_s  <=  machines_g * W_g,
                             W_g = max_s(H - T_s) - min_s L_s: no unit of the group can run outside
                             this window (L = WIP-aware earliest start, T = downstream tail).
                             Every USED station needs >= one changeover somewhere in the group, so
                             sum setup_s*y_s is a valid lower bound on setup time spent.
  5. end-of-week cash        init + revenue - purchases - fixed >= 0  (cash WITHIN the week is layer 2's
                             job; adding only valid constraints keeps the bound a true bound).
  Objective: max  sum price*sold - sum raw_cost_s*u_s - fixed(H)   (raw paid per unit produced, zero salvage).

RELATION TO THE COURSE FRAMEWORK
  This is the drum of drum-buffer-rope: the binding machine group's capacity decides the mix and the
  profit ceiling; the rope (material release) and buffer are the per-unit layer's schedule. The model
  also answers "where does the number come from": U[s] and W_g are derived from the data, not guessed.

USAGE
  from bottleneck_model import solve_aggregate
  res = solve_aggregate(inst, H)   # dict: ub, u (units/station), sold, y, group load report, solve time
"""
import math
import time
from pyscipopt import Model, quicksum, SCIP_PARAMSETTING
from unit_model import unit_bounds
from engine.gsim_models import weeks_fixed


def release_times(inst, stations, U, L):
    """Valid lower bounds r[s][k-1] on the START time of the k-th unit of station s (units sorted by start).
    Two necessary conditions, both independent of the other stations sharing the machines:
      (a) pigeonhole on s's own machine group: some machine hosts >= ceil(k/M) of the first k starts, and
          consecutive starts of the same station on one machine are >= proc apart;
      (b) inputs: the first k units of s consume k*coef units of input i (minus opening WIP), so the
          (k*coef - wip)-th completion of i must already have happened.
    Recursive in topological order (upstream first). A bound of +inf means unit k cannot exist."""
    keep = set(stations)
    r = {}
    for s in stations:
        st = inst.stations[s]
        M = inst.groups[st.group].machines
        lst = []
        for k in range(1, U[s] + 1):
            v = L[s] + (math.ceil(k / M) - 1) * st.proc
            for i, coef in st.inputs.items():
                if i in inst.stations and i in keep:
                    n = k * coef - int(round(inst.stations[i].wip))
                    if n >= 1:
                        if n > len(r[i]):
                            v = float("inf")
                            break
                        v = max(v, r[i][n - 1] + inst.stations[i].proc)
            lst.append(v)
        r[s] = lst
    return r


def solve_aggregate(inst, H, verbose=False, fixed_override=None, eta=1.0, cuts=False, cut_step=20.0, closing_floor=True):
    """eta < 1 DERATES every group's capacity (planning only -- the result is then a plan, NOT a proven
    ceiling). cuts=True adds the release-time inequalities (valid -> the optimum stays a proven ceiling,
    only tighter at short horizons)."""
    stations, U, L, T = unit_bounds(inst, H)
    keep = set(stations)
    cost_of = {s: sum(c * inst.raws[r].cost for r, c in inst.stations[s].inputs.items() if r in inst.raws)
               for s in stations}
    m = Model("bottleneck_aggregate")
    u = {s: m.addVar(f"u_{s}", vtype="I", lb=0, ub=U[s]) for s in stations}
    y = {s: m.addVar(f"y_{s}", vtype="B") for s in stations if inst.stations[s].setup > 0}
    sold = {(d, i): m.addVar(f"sold_{d}_{i}", vtype="I", lb=0)
            for d, p in inst.products.items() for i in p.sources if i in keep}
    for s in y:                                                   # setup-station linking
        m.addCons(u[s] <= U[s] * y[s])
    for i in stations:                                            # flow: uses of node i <= made + WIP
        uses = [coef * u[c] for c, coef in inst.consumers.get(i, {}).items() if c in keep]
        uses += [sold[d, i] for d, p in inst.products.items() if (d, i) in sold]
        if uses:
            m.addCons(quicksum(uses) <= u[i] + inst.stations[i].wip)
    for d, p in inst.products.items():                            # demand
        sv = [sold[d, i] for i in p.sources if (d, i) in sold]
        if sv:
            m.addCons(quicksum(sv) <= p.demand)
    groups = {}
    for s in stations:
        groups.setdefault(inst.stations[s].group, []).append(s)
    gload = {}
    for g, ss in groups.items():                                  # the drum constraint
        W = max(H - T[s] for s in ss) - min(L[s] for s in ss)
        cap = eta * inst.groups[g].machines * max(0.0, W)
        load = quicksum(inst.stations[s].proc * u[s] for s in ss) \
            + quicksum(inst.stations[s].setup * y[s] for s in ss if s in y)
        m.addCons(load <= cap)
        gload[g] = (ss, W, cap, load)
    ncut = 0
    if cuts:                                                      # release-time (late-work) inequalities
        rel = release_times(inst, stations, U, L)
        taus = [k * cut_step for k in range(int(H // cut_step) + 1)]
        for g, ss in groups.items():
            M = inst.groups[g].machines
            Dl = {s: H - T[s] for s in ss}
            deltas = sorted(set(Dl.values()))
            for tau in taus:
                # N[s] = most units of s that can START before tau
                N = {s: sum(1 for x in rel[s] if x < tau) for s in ss}
                active = [s for s in ss if N[s] < U[s]]
                if not active:
                    continue
                w = {}
                for s in active:
                    w[s] = m.addVar(f"w_{s}_{int(tau)}", lb=0.0, vtype="C")
                    m.addCons(w[s] >= u[s] - N[s])               # units of s starting at/after tau
                for delta in deltas:
                    if delta <= tau:
                        continue
                    mem = [s for s in active if Dl[s] <= delta]
                    if mem:
                        m.addCons(quicksum(inst.stations[s].proc * w[s] for s in mem) <= M * (delta - tau))
                        ncut += 1
    fixed = weeks_fixed(inst, H) if fixed_override is None else float(fixed_override)
    rev = quicksum(inst.products[d].price * v for (d, i), v in sold.items())
    buy = quicksum(cost_of[s] * u[s] for s in stations)
    if closing_floor:
        m.addCons(inst.init_cash + rev - buy - fixed >= 0)        # end-of-week cash (valid relaxation)
    else:
        # option (v37): only the closing balance after the fixed charge may go below 0 (the simulator allows it);
        # purchases must still be payable from opening cash + revenue, i.e. the in-run aggregate cash check is unchanged
        m.addCons(inst.init_cash + rev - buy >= 0)
    m.setObjective(rev - buy - fixed, "maximize")
    m.setParam("limits/gap", 0.0)
    if not verbose:
        m.hideOutput()
    t0 = time.time()
    m.optimize()
    dt = time.time() - t0
    assert m.getStatus() == "optimal", m.getStatus()
    gl = {g: dict(window=W, cap=cap,
                  load=sum(inst.stations[s].proc * round(m.getVal(u[s])) for s in ss)
                  + sum(inst.stations[s].setup * round(m.getVal(y[s])) for s in ss if s in y),
                  machines=inst.groups[g].machines)
          for g, (ss, W, cap, load) in gload.items()}
    return dict(ub=m.getObjVal(), seconds=dt, fixed=fixed,
                u={s: round(m.getVal(v)) for s, v in u.items() if m.getVal(v) > 0.5},
                sold={k: round(m.getVal(v)) for k, v in sold.items() if m.getVal(v) > 0.5},
                used_setups={s: round(m.getVal(v)) for s, v in y.items()},
                groups=gl, nvars=len(m.getVars()), ncons=m.getNConss(), ncuts=ncut)
