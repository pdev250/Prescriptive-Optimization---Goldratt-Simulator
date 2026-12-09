"""Independent SCIP-ONLY cross-check: an aggregated TIME-INDEXED model on a 1-minute grid.
   python time_indexed_check.py --params Toy_Test_Models/Params-LR1_base.json --horizon 62 --time 120
Different method from unit_model.py on purpose (clock grid, no per-unit identity), so agreement is evidence.
  n[s,t]    integer: number of units of station s STARTED at minute t   (completes at t + proc_s)
  sell[d,t] integer: finished units of product d sold at minute t       (revenue at that minute)
Constraints: machines busy <= count each minute; cumulative consumption <= cumulative completion of the
input (materials); cumulative sales <= cumulative completions at the source stations and <= demand;
cash >= 0 at every minute (sales first, then purchases in the same minute); fixed expense at the end.
Valid ONLY for setup-free instances with integer times (LR1, LR3); it refuses otherwise.
It is also the time-indexed baseline: its variable count grows with H, the per-unit model's does not."""
import argparse, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from pyscipopt import Model, quicksum
from engine.gsim_loader import load_param
from engine.gsim_models import weeks_fixed

ap = argparse.ArgumentParser()
ap.add_argument("--params", required=True)
ap.add_argument("--horizon", type=int, required=True)
ap.add_argument("--time", type=float, default=120)
ap.add_argument("--fixed", type=float, default=None)
ap.add_argument("--cash", type=float, default=None, help="override opening cash (cash sweep)")
ap.add_argument("--expect", type=float, default=None)
a = ap.parse_args()
inst, H = load_param(a.params), a.horizon
if a.cash is not None:
    inst.init_cash = a.cash
keep = inst.reachable_stations()
st = [s for s in inst.topo if s in keep]
assert all(inst.stations[s].setup == 0 for s in st), "setups present: this aggregate check does not model them"
assert all(float(inst.stations[s].proc).is_integer() for s in st), "needs integer processing times"
assert all(rm.stock == 0 for rm in inst.raws.values()), "opening raw stock not supported in this check"
WIP = {s: int(round(inst.stations[s].wip)) for s in st}   # opening WIP: units already completed at t=0 (free)
P = {s: int(inst.stations[s].proc) for s in st}
m = Model("time_indexed_check")
n = {(s, t): m.addVar(f"n_{s}_{t}", vtype="I", lb=0) for s in st for t in range(0, H - P[s] + 1)}
sell = {(d, s, t): m.addVar(f"sell_{d}_{s}_{t}", vtype="I", lb=0)
        for d, p in inst.products.items() for s in p.sources if s in keep for t in range(H + 1)}
done = lambda s, tau: WIP[s] + quicksum(n[s, t] for t in range(0, tau - P[s] + 1) if (s, t) in n)  # completed by tau (WIP ready at 0)
began = lambda s, tau: quicksum(n[s, t] for t in range(0, tau + 1) if (s, t) in n)          # started by tau
cost = {s: sum(c * inst.raws[r].cost for r, c in inst.stations[s].inputs.items() if r in inst.raws) for s in st}

for g, gr in inst.groups.items():                                  # machines busy at minute tau
    ss = [s for s in st if inst.stations[s].group == g]
    for tau in range(H):
        m.addCons(quicksum(n[s, t] for s in ss for t in range(max(0, tau - P[s] + 1), tau + 1) if (s, t) in n) <= gr.machines)
# POOL per node: units a node has completed are shared by every consumer station AND by direct sales
for i in st:
    cons = [(c, coef) for c, coef in inst.consumers.get(i, {}).items() if c in keep]
    srcs = [(d, i) for d, p in inst.products.items() if i in p.sources]
    for tau in range(H + 1):
        m.addCons(quicksum(coef * began(c, tau) for c, coef in cons)
                  + quicksum(sell[d, s, t] for d, s in srcs for t in range(tau + 1)) <= done(i, tau))
for d, p in inst.products.items():                                 # demand ceiling
    m.addCons(quicksum(v for (dd, s, t), v in sell.items() if dd == d) <= p.demand)
# a station that is not a product source must not leave unusable output: no constraint needed (it only costs money)
fixed = weeks_fixed(inst, H) if a.fixed is None else a.fixed
for tau in range(H + 1):                                           # cash >= 0 after sales then purchases of minute tau
    m.addCons(inst.init_cash + quicksum(inst.products[d].price * v for (d, s, t), v in sell.items() if t <= tau)
              - quicksum(cost[s] * n[s, t] for s in st for t in range(tau + 1) if (s, t) in n) >= 0)
rev = quicksum(inst.products[d].price * v for (d, s, t), v in sell.items())
buy = quicksum(cost[s] * n[s, t] for (s, t) in n)
m.addCons(inst.init_cash + rev - buy - fixed >= 0)
m.setObjective(rev - buy - fixed, "maximize")
m.setParam("limits/time", a.time); m.setParam("limits/gap", 0.0); m.hideOutput()
print(f"{Path(a.params).name} H={H} | SCIP default settings | {len(m.getVars())} integer vars, {m.getNConss()} constraints")
t0 = time.time(); m.optimize()
print(f"status={m.getStatus()} solve={time.time()-t0:.1f}s")
if m.getNSols():
    obj = m.getObjVal()
    print(f"objective={obj:.2f} dual bound={m.getDualbound():.2f}")
    made = {s: round(sum(m.getVal(n[s, t]) for t in range(H) if (s, t) in n)) for s in st}
    print("units started per station:", made, "| sold:", {d: round(sum(m.getVal(v) for (dd, s, t), v in sell.items() if dd == d)) for d in inst.products})
    if a.expect is not None:
        print(f"expected {a.expect:g}: {'MATCH' if abs(obj - a.expect) < 1e-4 else 'DIFFERENT'}")
