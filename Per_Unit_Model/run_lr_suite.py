"""Run the whole LR suite with BOTH SCIP models and print one comparison table.
   python Per_Unit_Model/run_lr_suite.py [--unit-time 300] [--skip-unit]      (run from the project root)
Expected values are hand-derived (see Toy_Test_Models/README_LR_expected_answers.md). The time-indexed model cannot handle setups (LR2 skipped there)."""
import argparse, re, subprocess, sys, time
from pathlib import Path
SUITE = [  # file, horizon, cash override, expected profit
    ("LR1_base", 57, None, 800), ("LR1_base", 62, None, 880), ("LR2_setup", 60, None, 800),
    ("LR3_cash", 62, None, 800), ("LR4_fanout", 40, None, 450), ("LR5_coef", 50, None, 990),
    ("LR6_sell_or_continue", 40, None, 595), ("LR7_rates", 30, None, 300),
    ("LR8_diamond_cash", 45, None, 540), ("LR8_diamond_cash", 45, 10000, 590), ("LR9_edge", 60, None, 1170),
    ("LR10_wip", 30, None, 720), ("LR11_changeover", 45, None, 540),
    ("LR12_setup_diamond", 90, None, 1248), ("LR13_multi_setup_cash", 78, None, 1190),
    ("LR14_deep_diamond", 80, None, 708)]
# LR11 has setups, so the time-indexed check cannot model it (shown as n/a).
ap = argparse.ArgumentParser(); ap.add_argument("--unit-time", type=float, default=300); ap.add_argument("--skip-unit", action="store_true")
ap.add_argument("--prune-arcs", action="store_true", help="pass --prune-arcs through to every per-unit run (A/B validation)")
ap.add_argument("--no-mat-ready", action="store_true", help="reference/ablation only")
ap.add_argument("--no-tight-m", action="store_true", help="reference/ablation only")
ap.add_argument("--fix-cash", action="store_true")
a = ap.parse_args(); here = Path(__file__).resolve().parent
def run(script, f, H, cash, extra=()):
    cmd = [sys.executable, str(here / script), "--params", f"Toy_Test_Models/Params-{f}.json", "--horizon", str(H), *extra]
    if cash is not None: cmd += ["--cash", str(cash)]
    t = time.time(); out = subprocess.run(cmd, capture_output=True, text=True).stdout
    mm = re.search(r"objective=(-?[\d.]+)", out); st = re.search(r"status=(\w+)", out)
    return (float(mm.group(1)) if mm else None), (st.group(1) if st else "no-run"), time.time() - t, out
print(f"{'case':<26}{'H':>4}{'cash':>7}{'expect':>8} | {'time-indexed':>18} | {'per-unit (non-time-indexed)':>34}")
for f, H, cash, exp in SUITE:
    ti = ("n/a (setup)", "", 0) if f in ("LR2_setup", "LR11_changeover", "LR12_setup_diamond", "LR13_multi_setup_cash", "LR14_deep_diamond") else run("time_indexed_check.py", f, H, cash)[:3]
    un = ("skipped", "", 0) if a.skip_unit else run("run_unit_lr.py", f, H, cash, ["--time", str(a.unit_time)] + (["--prune-arcs"] if a.prune_arcs else []) + (["--no-mat-ready"] if a.no_mat_ready else []) + (["--no-tight-m"] if a.no_tight_m else []) + (["--fix-cash"] if a.fix_cash else []))[:3]
    fmt = lambda r: r[0] if isinstance(r[0], str) else (f"{r[0]:g} {'OK' if abs(r[0]-exp)<1e-4 else 'DIFF'} {r[2]:.0f}s" if r[0] is not None else "no solution")
    unf = fmt(un) + ("" if un[1] in ("optimal", "") else f" [{un[1]}]")
    print(f"{f:<26}{H:>4}{('' if cash is None else cash):>7}{exp:>8} | {fmt(ti):>18} | {unf:>34}")
