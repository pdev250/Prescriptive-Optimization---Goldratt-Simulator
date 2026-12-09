"""Run the aggregate bottleneck model over the whole toy suite + Params-390 and compare against the
known optima. Run from the project root (needs engine/ and the per-unit folder on sys.path).
   python Final_Model/run_bottleneck_suite.py
"""
import sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
for p in (str(HERE), str(HERE.parent), str(HERE.parent / "Per_Unit_Model")):
    if p not in sys.path:
        sys.path.insert(0, p)
from engine.gsim_loader import load_param
from bottleneck_model import solve_aggregate

# (file, H, cash override, known true optimum or None, note)
SUITE = [
    ("Params-LR1_base.json", 57, None, 800, ""),
    ("Params-LR1_base.json", 62, None, 880, ""),
    ("Params-LR2_setup.json", 60, None, 800, "setup"),
    ("Params-LR3_cash.json", 62, None, 800, "cash-in-time binds"),
    ("Params-LR4_fanout.json", 40, None, 450, "routing"),
    ("Params-LR5_coef.json", 50, None, 990, "coef 2:1"),
    ("Params-LR6_sell_or_continue.json", 40, None, 595, "sequencing binds"),
    ("Params-LR7_rates.json", 30, None, 300, "mix decision"),
    ("Params-LR8_diamond_cash.json", 45, None, 540, "cash-in-time binds"),
    ("Params-LR8_diamond_cash.json", 45, 10000, 590, ""),
    ("Params-LR9_edge.json", 60, None, 1170, "edge chains"),
    ("Params-LR10_wip.json", 30, None, 720, "opening WIP"),
    ("Params-LR11_changeover.json", 45, None, 540, "changeover"),
    ("Params-390_G50at80.json", 2400, None, 12056, "FULL PLANT (M8 feasible = 12056)"),
]

print(f"{'case':<28}{'H':>5} {'true opt':>9} {'aggregate UB':>13} {'tight?':>7} {'solve':>8}  note")
tight = total = 0
for f, H, cash, true, note in SUITE:
    inst = load_param(str(HERE.parent / ("data" if f.startswith("Params-390") else "Toy_Test_Models") / f))
    if cash is not None:
        inst.init_cash = cash
    r = solve_aggregate(inst, H)
    ok = true is not None and abs(r["ub"] - true) < 1e-6
    valid = true is None or r["ub"] >= true - 1e-6
    tight += ok; total += 1
    flag = "TIGHT" if ok else ("ok-UB" if valid else "**INVALID**")
    print(f"{f.replace('Params-','').replace('.json',''):<28}{H:>5} {true if true is not None else '?':>9} "
          f"{r['ub']:>13.0f} {flag:>7} {r['seconds']:>7.2f}s  {note}")
    if f.startswith("Params-390"):
        print(f"    model size: {r['nvars']} vars, {r['ncons']} constraints | fixed charged: {r['fixed']:.0f}")
        print("    group loads (min used / min available):")
        for g, d in sorted(r["groups"].items()):
            pct = 100 * d["load"] / d["cap"] if d["cap"] else 0
            print(f"      group {g}: {d['load']:>8.0f} / {d['cap']:>8.0f}  ({pct:5.1f}%)  "
                  f"[{d['machines']} machines, window {d['window']:.0f}]  {'<-- DRUM' if pct > 99 else ''}")
        print("    sold:", {d: v for (d, i), v in sorted(r["sold"].items())})
print(f"\n{tight}/{total} cases tight (UB == true optimum). Gaps are the cash-in-time / fine-sequencing "
      f"cases, which belong to the per-unit layer by design.")
