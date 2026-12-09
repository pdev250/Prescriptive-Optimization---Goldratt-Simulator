"""Certified minimum-makespan study: how fast can the full-demand (profit-12,056) plan be completed?

LOWER BOUND (a proof, milliseconds): for every machine group g, all of its units must run inside the
window [earliest start of the group, M - tail of the group], where M is the completion time of the
last sale. So    M  >=  L_min(g) + (processing + one-setup-per-used-station load of g)/machines_g + T_min(g)
for every group, with L (WIP-aware earliest starts) and T (downstream tails) taken from the per-unit
model's own data-derived bounds. The largest right-hand side is a makespan no schedule can beat.

UPPER BOUND (schedules): the same executor replays five candidate sequences -- the four greedy dispatch
rules and the M8 reference -- and keeps the fastest one that completes ALL units, sells full demand,
and keeps cash >= 0 throughout. Best makespan vs the bound = the certified bracket.

    python Final_Model/min_makespan.py        (from the project root)
"""
import math, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
for p in (str(HERE), str(HERE.parent), str(HERE.parent / "Per_Unit_Model")):
    sys.path.insert(0, p)
from engine.gsim_loader import load_param
from unit_model import unit_bounds
from bottleneck_model import solve_aggregate
from providers import seq_from_m8, seq_greedy
from executor import execute

H = 2400
inst = load_param(str(HERE.parent / "data" / "Params-390_G50at80.json"))
drum = solve_aggregate(inst, H)
Q = drum["u"]
quota = {}
for (d, i), v in drum["sold"].items():
    quota[i] = quota.get(i, 0) + v
stations, U, L, T = unit_bounds(inst, H)
full_rev = sum(inst.products[d].price * v for (d, i), v in drum["sold"].items())

print("=== CERTIFIED LOWER BOUND on completion time of the full-demand plan ===")
groups = {}
for s, q in Q.items():
    groups.setdefault(inst.stations[s].group, []).append(s)
LB = 0.0
for g, ss in sorted(groups.items()):
    load = sum(inst.stations[s].proc * Q[s] for s in ss) \
         + sum(inst.stations[s].setup for s in ss if Q[s] > 0)
    lmin = min(L[s] for s in ss)
    tmin = min(T[s] for s in ss)
    lb_g = lmin + load / inst.groups[g].machines + tmin
    LB = max(LB, lb_g)
    print(f"  group {g}: load {load:7.0f} min on {inst.groups[g].machines} machines, "
          f"earliest start {lmin:4.0f}, tail {tmin:4.0f}  ->  M >= {lb_g:7.1f}")
LB = math.ceil(LB)
print(f"  PROVEN: no cash-safe (or even cash-free) schedule finishes before minute {LB}\n")

print("=== CANDIDATE SCHEDULES (same executor, full week available) ===")
cands = {}
for rule in ("balance", "finish", "batch", "sticky", "drum"):
    t0 = time.time()
    q = seq_greedy(inst, H, Q, T, quota, rule=rule)
    cands[f"greedy-{rule}"] = (q, time.time() - t0)
cands["m8-sequence"] = (seq_from_m8(str(HERE.parent / "data" / "m8_full_result.json")), 0.0)
best = None
for name, (q, tgen) in cands.items():
    r = execute(inst, H, q, sell_quota=quota)
    complete = (r["started"] == r["completed"] == sum(len(x) for x in q.values())
                and abs(r["revenue"] - full_rev) < 1e-6 and r["cash_ok"])
    print(f"  {name:<16} makespan {r['makespan']:7.1f} | last sale {r['last_sale']:7.1f} | "
          f"profit {r['profit']:6.0f} | cash floor {r['cash_floor']:6.0f} | "
          f"{'VALID' if complete else 'incomplete/cash-fail'} | gen {tgen:.2f}s")
    if complete and (best is None or r["makespan"] < best[1]["makespan"]):
        best = (name, r, q)
name, r, q = best
gap = 100 * (r["makespan"] - LB) / LB
print(f"\nBEST: {name} finishes the entire 12,056-profit plan at minute {r['makespan']:.0f}")
print(f"CERTIFIED BRACKET: minimum completion time is in [{LB}, {r['makespan']:.0f}]  "
      f"(within {gap:.1f}% of the proven bound)")
import csv
rows = sorted(r["rows"], key=lambda x: (x[0], x[2]))
with open(HERE / "fastest_schedule_390.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["machine", "station", "start_min", "setup_min", "end_min"]); w.writerows(rows)
print(f"fastest schedule written to Final_Model/fastest_schedule_390.csv ({len(rows)} unit rows)")
