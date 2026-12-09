"""Store the verified M2 + M8 + cash-safe-repair schedule of Params-390 (G50at80) for the Co-Pilot panel.
   python Final_Model/build_m8_repair_js.py        (from the project root)
Reads data/m8_full_result.json (M8 solve record), Final_Model/repaired_schedule_390*.csv, replays the schedule with the
independent verifier (verify_schedule.py) and writes simulator/copilot/exact/m8_repair_schedules.js."""
import csv, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "Final_Model"))
from engine.gsim_loader import load_param
from verify_schedule import verify
inst = load_param(str(ROOT / "data" / "Params-390_G50at80.json"))
m8 = json.load(open(ROOT / "data" / "m8_full_result.json"))
rows = []; rev_by_station = {}
for r in csv.DictReader(open(ROOT / "Final_Model" / "repaired_schedule_390.csv")):
    rows.append((r["machine"], r["station"], float(r["start_min"]), float(r["setup_min"]), float(r["end_min"])))
    if float(r["revenue_at_end"]) > 0: rev_by_station[r["station"]] = rev_by_station.get(r["station"], 0) + 1

prod_of = {st: dd for dd, p in inst.products.items() for st in p.sources}
sold = {}
for st, n in rev_by_station.items(): sold[prod_of[st]] = sold.get(prod_of[st], 0) + n
H = 2400.0; fixed = 20000.0
probs, num = verify(inst, H, rows, rev_by_station, fixed)
assert not probs, probs[:5]
runs = {}
for r in csv.DictReader(open(ROOT / "Final_Model" / "repaired_schedule_390_runs.csv")):
    runs.setdefault(r["machine"], []).append(dict(s=r["station"], n=int(r["units_in_run"]), start=float(r["run_start_min"]), end=float(r["run_end_min"]), setup=float(r["setup_min"])))
fin = max(r[4] for r in rows)
# purchases timeline: raw is bought at each unit start (cost column), revenue is banked at the unit end; sales first at equal times
ev = []
for r in csv.DictReader(open(ROOT / "Final_Model" / "repaired_schedule_390.csv")):
    c = float(r["raw_cost_paid_at_start"]); rv = float(r["revenue_at_end"])
    if c > 0: ev.append((float(r["start_min"]), 1, r["station"], c))
    if rv > 0: ev.append((float(r["end_min"]), 0, r["station"], rv))
ev.sort(key=lambda e: (e[0], e[1])); cash = inst.init_cash; purchases = []; low = cash
for t, k, st_, a in ev:
    if k == 0: cash += a; continue
    cash -= a; low = min(low, cash)
    if purchases and purchases[-1][0] == round(t, 2) and purchases[-1][1] == st_: purchases[-1][2] += 1; purchases[-1][3] += a; purchases[-1][4] = cash
    else: purchases.append([round(t, 2), st_, 1, a, cash])
assert abs(low - num["cash_floor"]) < 1e-6, (low, num["cash_floor"])
out = {"Params-390_G50at80": dict(H=H, profit=num["profit"], revenue=num["revenue"], raw=num["purchases"], fixed=fixed, cash_low=num["cash_floor"],
        finish=fin, units=len(rows), m8_seconds=m8["elapsed_sec"], m8_status=m8["status"], m8_gap=m8["gap"], m8_profit=m8["objective_profit"],
        verified=True, purchases=purchases, machines=runs, sold=[dict(product=d, price=inst.products[d].price, demand=inst.products[d].demand, sold=sold.get(d, 0)) for d in inst.products])}
Path(ROOT / "simulator/copilot/exact").mkdir(parents=True, exist_ok=True)
(ROOT / "simulator/copilot/exact/m8_repair_schedules.js").write_text("window.M8_REPAIR=" + json.dumps(out, separators=(",", ":")) + ";\n")
print("verified PASS; profit", num["profit"], "cash low", num["cash_floor"], "finish", fin, "units", len(rows), "sold", sold)
