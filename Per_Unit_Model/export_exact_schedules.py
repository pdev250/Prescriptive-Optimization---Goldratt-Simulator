"""Solve one toy case with the per-unit MILP (SCIP) and write its exact schedule as JSON for the Co-Pilot panel.
   python Per_Unit_Model/export_exact_schedules.py [--params FILE.json | --case LR2_setup] --horizon 60 --out out.json [--time 300]
Run from the project root. The JSON carries raw purchases, the machine playbook (runs with start times and
setups), sales vs demand, the profit breakdown and the cash low point, all taken from the verified solution."""
import argparse, json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd())); sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine.gsim_loader import load_param
from unit_model import build_unit_model, extract_and_verify
from pyscipopt import SCIP_PARAMSETTING
ap = argparse.ArgumentParser(); ap.add_argument("--case"); ap.add_argument("--params", help="path to any plant JSON (alternative to --case)"); ap.add_argument("--horizon", type=float, required=True)
ap.add_argument("--out", required=True); ap.add_argument("--time", type=float, default=300); a = ap.parse_args()
src = a.params or f"Toy_Test_Models/Params-{a.case}.json"
a.case = a.case or Path(src).stem.replace("Params-", "")
inst = load_param(src)
m, d = build_unit_model(inst, a.horizon)
m.setHeuristics(SCIP_PARAMSETTING.AGGRESSIVE)
for k, v in d["a"].items(): m.chgVarBranchPriority(v, 100)
m.setParam("limits/time", a.time); m.setParam("limits/gap", 0.0); m.hideOutput(); t0 = time.time(); m.optimize()
res = extract_and_verify(m, d); ex, st = res["exists"], res["start"]
P = lambda s: inst.stations[s].proc
ev = []; buys = {}
for (s, j) in d["P"]:
    if ex[s, j] == 1:
        ev.append((st[s, j], 1, -d["cost_of"][s], s))
        for rn, coef in inst.stations[s].inputs.items():
            if rn in inst.raws:
                b = buys.setdefault(rn, dict(raw=rn, qty=0, cost=0.0, first=st[s, j])); b["qty"] += coef; b["cost"] += coef * inst.raws[rn].cost; b["first"] = min(b["first"], st[s, j])
sold = {}
for (i, qi, dd), v in d["sv"].items():
    if round(m.getVal(v)) == 1:
        q = d["supply"][i][qi]; t = 0.0 if q["wip"] else st[q["key"]] + P(i)
        ev.append((t, 0, inst.products[dd].price)); sold[dd] = sold.get(dd, 0) + 1
ev.sort(key=lambda e: (e[0], e[1])); cash = inst.init_cash; low = cash; rev = raw = 0.0; plog = []
for e_ in ev:
    t, k, amt = e_[:3]
    cash += amt
    if k:
        raw -= amt; low = min(low, cash)
        pl = plog[-1] if plog and plog[-1][0] == round(t, 2) and plog[-1][1] == e_[3] else None
        if pl: pl[2] += 1; pl[4] = cash
        else: plog.append([round(t, 2), e_[3], 1, -amt, cash])
    else: rev += amt
fixed = d["fixed"]; profit = rev - raw - fixed
mach = {}
for (g, mi), seq in sorted(res["seqs"].items()):
    runs = []
    for (s, j) in seq:
        if runs and runs[-1]["s"] == s: runs[-1]["n"] += 1; runs[-1]["end"] = st[s, j] + P(s)
        else: runs.append(dict(s=s, n=1, start=st[s, j], end=st[s, j] + P(s), setup=inst.stations[s].setup))
    mach[f"{g}-{mi}"] = runs
out = dict(case=a.case, limit=a.time, H=a.horizon, status=m.getStatus(), gap=m.getGap(), solve_s=round(time.time() - t0, 1), objective=m.getObjVal(),
           profit=profit, revenue=rev, raw=raw, fixed=fixed, fixed_rule=d["fixed_rule"], opening_cash=inst.init_cash, cash_low=low,
           closing_cash=cash - fixed, check_ok=(not res["problems"]), machines=mach, purchases=[[a_, b_, n_, round(c_ * n_, 2), round(cs_, 2)] for a_, b_, n_, c_, cs_ in plog],
           buys=sorted(buys.values(), key=lambda b: b["first"]), sold=[dict(product=p, price=inst.products[p].price, demand=inst.products[p].demand, sold=sold.get(p, 0)) for p in inst.products])
json.dump(out, open(a.out, "w"), indent=1); print(a.case, a.horizon, out["status"], round(profit, 2), "check", out["check_ok"], out["solve_s"], "s")
