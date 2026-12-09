"""Collect the per-case JSON files written by export_exact_schedules.py into simulator/copilot/exact/exact_schedules.js.
   python Per_Unit_Model/build_exact_schedules_js.py DIR_WITH_JSON      (run from the project root)"""
import json, sys
from pathlib import Path
src = Path(sys.argv[1]); out = {}
for f in sorted(src.glob("LR*.json")):
    d = json.load(open(f)); out[d["case"]] = {k: d[k] for k in d if k in ("solve_s", "gap", "limit")}; out[d["case"]].update({k: d[k] for k in ("H", "status", "profit", "revenue", "raw", "fixed", "opening_cash", "cash_low", "closing_cash", "machines", "buys", "sold")})
Path("simulator/copilot/exact").mkdir(parents=True, exist_ok=True)
Path("simulator/copilot/exact/exact_schedules.js").write_text("window.EXACT_SCHEDULES=" + json.dumps(out, separators=(",", ":")) + ";\n")
print(len(out), "cases:", ", ".join(f"{k}={v['profit']:g}/{v['status']}" for k, v in out.items()))
