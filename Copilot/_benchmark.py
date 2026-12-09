import sys, json
from pathlib import Path
HERE = Path("Final_Model").resolve()
for p in (str(HERE), str(HERE.parent), str(HERE.parent / "Per_Unit_Model")):
    if p not in sys.path: sys.path.insert(0, p)
from engine.gsim_loader import load_param
from unit_model import unit_bounds
from bottleneck_model import solve_aggregate
from providers import seq_greedy
from executor import execute

SUITE = [
 ("Params-LR1_base.json",62,880),("Params-LR2_setup.json",60,800),
 ("Params-LR3_cash.json",62,800),("Params-LR4_fanout.json",40,450),
 ("Params-LR5_coef.json",50,990),("Params-LR6_sell_or_continue.json",40,595),
 ("Params-LR7_rates.json",30,300),("Params-LR8_diamond_cash.json",45,540),
 ("Params-LR9_edge.json",60,1170),("Params-LR10_wip.json",30,720),
 ("Params-LR11_changeover.json",45,540),("Params-LR12_setup_diamond.json",90,1248),
 ("Params-LR13_multi_setup_cash.json",78,1190),("Params-LR14_deep_diamond.json",80,708),
 ("Params-390_G50at80.json",2400,12056),
]
rows = []
for f, H, opt in SUITE:
    inst = load_param(str(HERE.parent / ("data" if f.startswith("Params-390") else "Toy_Test_Models") / f))
    drum = solve_aggregate(inst, H)
    Q = {s:int(v) for s,v in drum["u"].items()}
    quota = {}
    for (d,i),v in drum["sold"].items(): quota[i]=quota.get(i,0)+int(v)
    _,U,L,T = unit_bounds(inst, H)
    sc = {}
    for rule in ("balance","finish","drum"):
        r = execute(inst, H, seq_greedy(inst, H, Q, T, quota, rule=rule), sell_quota=quota)
        sc[rule] = (r["profit"], r["cash_ok"])
    # co-pilot = pipeline selection: best by (cash_ok, profit)
    best = max(sc, key=lambda k: (sc[k][1], sc[k][0]))
    copilot = sc[best][0]
    rows.append({"case": f.replace("Params-","").replace(".json",""), "H": H, "opt": opt,
                 "balance": round(sc["balance"][0]), "finish": round(sc["finish"][0]),
                 "drum": round(sc["drum"][0]), "copilot": round(copilot), "best_rule": best,
                 "recover_pct": round(100.0*copilot/opt,1)})
json.dump(rows, open("Copilot/benchmark.json","w"), indent=1)
hd = f"{'case':<20}{'opt':>7}{'balance':>9}{'finish':>8}{'drum':>7}{'CO-PILOT':>10}{'rec%':>7}"
print(hd); print("-"*len(hd))
for r in rows:
    print(f"{r['case']:<20}{r['opt']:>7}{r['balance']:>9}{r['finish']:>8}{r['drum']:>7}{r['copilot']:>10}{r['recover_pct']:>6}%")
avg = sum(r["recover_pct"] for r in rows)/len(rows)
# worst single-rule case (to show no single rule is safe)
for rule in ("balance","finish","drum"):
    worst = min(rows, key=lambda r: r[rule]/r["opt"])
    print(f"worst for '{rule}': {worst['case']} = {worst[rule]} vs opt {worst['opt']}")
print(f"\nco-pilot avg recovery of optimum: {avg:.1f}%   (full plant: {rows[-1]['copilot']} vs best-known {rows[-1]['opt']})")
