import sys, json
from pathlib import Path
HERE = Path("Final_Model").resolve()
for p in (str(HERE), str(HERE.parent), str(HERE.parent / "Per_Unit_Model")):
    if p not in sys.path:
        sys.path.insert(0, p)
from engine.gsim_loader import load_param
from unit_model import unit_bounds
from bottleneck_model import solve_aggregate

H = 2400
inst = load_param("data/Params-390_G50at80.json")
drum = solve_aggregate(inst, H)
Q = {s: int(v) for s, v in drum["u"].items()}
quota = {}
for (d, i), v in drum["sold"].items():
    quota[i] = quota.get(i, 0) + int(v)
_stations, U, L, T = unit_bounds(inst, H)

cost_of = {s: sum(c * inst.raws[r].cost for r, c in inst.stations[s].inputs.items() if r in inst.raws)
           for s in inst.stations}
price_of = {}
for d, p in inst.products.items():
    for s in p.sources:
        price_of[s] = inst.products[d].price

brain = {
  "meta": {"params": "Params-390_G50at80.json", "H": H, "init_cash": inst.init_cash,
           "min_per_day": 480, "days_per_week": 5},
  "groups": {str(g.index): {"machines": g.machines, "setup": g.setup, "colour": g.colour}
             for g in inst.groups.values()},
  "stations": {s: {
        "group": st.group, "proc": st.proc, "setup": st.setup, "wip": st.wip,
        "station_inputs": {i: c for i, c in st.inputs.items() if i in inst.stations},
        "raw_cost": round(cost_of.get(s, 0.0), 4),
        "price": price_of.get(s),
        "T": round(T.get(s, 0.0), 4),
        "Q": Q.get(s, 0),
        "quota": quota.get(s, 0),
     } for s, st in inst.stations.items()},
}
out = Path("Copilot"); out.mkdir(exist_ok=True)
json.dump(brain, open(out / "copilot_brain.json", "w"), indent=1)
nstation_with_Q = sum(1 for s in brain["stations"].values() if s["Q"] > 0)
print("OK: stations=%d  Q>0=%d  quota_nodes=%d  groups=%d"
      % (len(brain["stations"]), nstation_with_Q, len(quota), len(brain["groups"])))
print("drum ceiling ub = %.0f  (should be ~12056 at full horizon)" % drum["ub"])
print("sample Q:", dict(list(Q.items())[:6]))
