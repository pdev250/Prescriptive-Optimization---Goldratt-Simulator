"""Cumulative (fluid) relaxation -- a TIGHTER PROVEN CEILING for short horizons.

NOT a scheduling model and NOT used to build schedules. It is a valid relaxation: every real schedule
induces cumulative start-counts x[s,k] (units of station s started by time t_k = k*delta) that satisfy
every constraint below, so its optimum is an upper bound on achievable profit. Its size is
(stations x H/delta) -- independent of the number of units, so it stays small on the full plant
(~1,300 variables at delta = 30) where the per-unit model needs 23 million.

WHY IT TIGHTENS THE DRUM: the plain drum only knows that a group's total work fits in the horizon. This
model also knows (a) work can only have been DONE by time t if it was started by t - proc, so a group's
completed work by t is capped by machines * t, and (b) a unit can only start once its inputs have been
COMPLETED (pipeline fill / shared upstream capacity), at every point in time, not just at the end.

VALIDITY (every rounding goes in the relaxing direction)
  - x is nondecreasing, x[s,0] = 0, x[s,k] <= #units whose release-time bound is < t_k (release_times).
  - capacity: sum_s in g proc_s * x[s, floor((t_k - proc_s)/delta)] <= M_g * t_k   (floor index => smaller x)
  - precedence: sum_c coef_c * x[c,k] <= wip_i + x[i, ceil((t_k - proc_i)/delta)]   (ceil index => larger rhs)
  - usefulness (WLOG: an unused unit only costs money): x[s,K] = x[s, idx of H - T_s - proc_s], rounded up.
  - end of horizon: consumption + sales of node i <= wip_i + completed units of i.
Setup times are ignored (valid: they only add load), so the bound is loosest on setup-heavy groups.
"""
import math, time
from pyscipopt import Model, quicksum
from unit_model import unit_bounds
from bottleneck_model import release_times
from engine.gsim_models import weeks_fixed


def solve_cumulative(inst, H, delta=30.0, integer=False, time_limit=120.0, fixed_override=None, verbose=False):
    stations, U, L, T = unit_bounds(inst, H)
    keep = set(stations)
    rel = release_times(inst, stations, U, L)
    K = int(math.ceil(H / delta - 1e-9))
    tk = [min(k * delta, H) if k < K else H for k in range(K + 1)]
    cost_of = {s: sum(c * inst.raws[r].cost for r, c in inst.stations[s].inputs.items() if r in inst.raws)
               for s in stations}
    m = Model("cumulative_relaxation")
    vt = "I" if integer else "C"
    x = {}
    for s in stations:
        for k in range(K + 1):
            Nk = sum(1 for v in rel[s] if v <= tk[k] + 1e-9) if k > 0 else 0   # x counts starts <= t_k (inclusive)
            x[s, k] = m.addVar(f"x_{s}_{k}", lb=0.0, ub=float(min(U[s], Nk)), vtype=vt)
            if k > 0:
                m.addCons(x[s, k] >= x[s, k - 1])
    def fl(t):                                    # grid index at or BELOW time t (floor) ; x(t<=0) = 0
        return max(0, int(math.floor(t / delta + 1e-9))) if t > 0 else 0
    def cl(t):                                    # grid index at or ABOVE time t (ceil), capped at K
        return min(K, max(0, int(math.ceil(t / delta - 1e-9)))) if t > 0 else 0
    groups = {}
    for s in stations:
        groups.setdefault(inst.stations[s].group, []).append(s)
    for g, ss in groups.items():                  # capacity of work COMPLETED by t_k
        M = inst.groups[g].machines
        for k in range(1, K + 1):
            m.addCons(quicksum(inst.stations[s].proc * x[s, fl(tk[k] - inst.stations[s].proc)] for s in ss)
                      <= M * tk[k])
    for i in stations:                            # precedence at every grid time
        cons = [(c, coef) for c, coef in inst.consumers.get(i, {}).items() if c in keep]
        if not cons:
            continue
        wip = float(inst.stations[i].wip)
        for k in range(1, K + 1):
            m.addCons(quicksum(coef * x[c, k] for c, coef in cons)
                      <= wip + x[i, cl(tk[k] - inst.stations[i].proc)])
    sold = {(d, i): m.addVar(f"sold_{d}_{i}", lb=0.0, vtype=vt)
            for d, p in inst.products.items() for i in p.sources if i in keep}
    for d, p in inst.products.items():
        sv = [sold[d, i] for i in p.sources if (d, i) in sold]
        if sv:
            m.addCons(quicksum(sv) <= p.demand)
    for i in stations:                            # end of horizon: everything used <= everything completed
        uses = [coef * x[c, K] for c, coef in inst.consumers.get(i, {}).items() if c in keep]
        uses += [sold[d, i] for d, p in inst.products.items() if (d, i) in sold]
        if uses:
            m.addCons(quicksum(uses) <= float(inst.stations[i].wip) + x[i, cl(H - inst.stations[i].proc)])
    for s in stations:                            # usefulness: nothing worth starting after H - T - proc
        m.addCons(x[s, K] <= x[s, cl(H - T[s] - inst.stations[s].proc)])
    fixed = weeks_fixed(inst, H) if fixed_override is None else float(fixed_override)
    rev = quicksum(inst.products[d].price * v for (d, i), v in sold.items())
    buy = quicksum(cost_of[s] * x[s, K] for s in stations)
    m.addCons(inst.init_cash + rev - buy - fixed >= 0)
    m.setObjective(rev - buy - fixed, "maximize")
    m.setParam("limits/gap", 0.0)
    m.setParam("limits/time", time_limit)
    if not verbose:
        m.hideOutput()
    t0 = time.time()
    m.optimize()
    dt = time.time() - t0
    st = m.getStatus()
    ub = m.getObjVal() if st == "optimal" else m.getDualbound()      # dual bound is valid even if timelimit
    return dict(ub=ub, status=st, seconds=dt, nvars=len(m.getVars()), ncons=m.getNConss(),
                u={s: m.getVal(x[s, K]) for s in stations} if m.getNSols() else {},
                sold={k: m.getVal(v) for k, v in sold.items()} if m.getNSols() else {})
