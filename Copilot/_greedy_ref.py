import sys, json
from pathlib import Path
HERE = Path("Final_Model").resolve()
for p in (str(HERE), str(HERE.parent), str(HERE.parent / "Per_Unit_Model")):
    if p not in sys.path:
        sys.path.insert(0, p)
from engine.gsim_loader import load_param
from unit_model import unit_bounds
from bottleneck_model import solve_aggregate
from providers import seq_greedy
from executor import execute

H = 2400
inst = load_param("data/Params-390_G50at80.json")
drum = solve_aggregate(inst, H)
Q = {s: int(v) for s, v in drum["u"].items()}
quota = {}
for (d, i), v in drum["sold"].items():
    quota[i] = quota.get(i, 0) + int(v)
_, U, L, T = unit_bounds(inst, H)
cand = {r: seq_greedy(inst, H, Q, T, quota, rule=r) for r in ("balance", "finish", "drum")}
scored = {r: execute(inst, H, q, sell_quota=quota, fixed_override=None) for r, q in cand.items()}
best = max(scored, key=lambda r: (scored[r]["cash_ok"], scored[r]["profit"]))
res, queues = scored[best], cand[best]
out = {
  "best_rule": best,
  "profit": res["profit"], "revenue": res["revenue"], "purchases": res["purchases"],
  "fixed": res["fixed"], "cash_floor": res["cash_floor"], "makespan": res["makespan"],
  "completed": res["completed"], "started": res["started"], "sold": res["sold"],
  "scored": {r: {"profit": round(scored[r]["profit"]), "cash_ok": scored[r]["cash_ok"]} for r in scored},
  "queues": {m: q for m, q in queues.items()},
}
json.dump(out, open("Copilot/greedy_ref.json", "w"), indent=1)
print("best_rule=%s  profit=%.0f  makespan=%.0f  completed=%d  cash_floor=%.0f"
      % (best, res["profit"], res["makespan"], res["completed"], res["cash_floor"]))
print("per-rule profit:", {r: round(scored[r]["profit"]) for r in scored})
print("machines in plan:", len(queues))
