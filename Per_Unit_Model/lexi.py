"""Lexicographic optimisation for the per-unit model.
   python Per_Unit_Model/lexi.py --params Toy_Test_Models/Params-LR2_setup.json --horizon 60 --time 120
Stage 1  maximise net profit (the existing business objective, unchanged).
Stage 2  minimise total setup duration (initial + switching)   s.t. profit >= P1 - tol.
Stage 3  minimise time-integrated WIP incl. closing stock       s.t. profit >= P1 - tol, setup <= S2 + tol.
Each stage is a fresh solve of the SAME core model plus the preserved-value constraints (no warm start is relied upon).
Tolerance policy: if all money coefficients (prices, raw costs, fixed expense) are integers, profit is an integer, so
tol = 0.5 (exactly 'profit >= P1'); likewise for setups when all group setups are integers. Otherwise tol = 1e-6*max(1,|value|).
If a stage hits its time limit, the incumbent value (not a proven optimum) is preserved and the stage is reported
as NOT PROVEN, so the user can see that the lexicographic guarantee is relative to that incumbent."""
from __future__ import annotations
import argparse, math, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd())); sys.path.insert(0, str(Path(__file__).resolve().parent))
from pyscipopt import SCIP_PARAMSETTING
from engine.gsim_loader import load_param
import unit_model as um


def _all_integer(vals):
    return all(abs(v - round(v)) < 1e-12 for v in vals)


def tolerances(inst, P1=None, S2=None):
    money = [p.price for p in inst.products.values()] + [r.cost for r in inst.raws.values()] + [inst.fixed_expense, inst.init_cash]
    t_profit = 0.5 if _all_integer(money) else 1e-6 * max(1.0, abs(P1 or 0))
    setups = [g.setup for g in inst.groups.values()]
    t_setup = 0.5 if _all_integer(setups) else 1e-6 * max(1.0, abs(S2 or 0))
    return t_profit, t_setup


def _verify(m, d):
    """Independent replay of the schedule. The replay compares profit with the model objective, which is only the profit in
    stage 1; in stages 2/3 that one comparison is meaningless, so it is dropped. Every other check (machines, setups, material,
    cash, demand, horizon) is kept."""
    res = um.extract_and_verify(m, d)
    res["problems"] = [p for p in res["problems"] if not p.startswith("replayed profit")]
    return res


def _solve(m, d, tlimit, gap=0.0):
    m.setHeuristics(SCIP_PARAMSETTING.AGGRESSIVE)
    for v in d["a"].values():
        m.chgVarBranchPriority(v, 100)
    m.setParam("limits/time", tlimit); m.setParam("limits/gap", gap); m.hideOutput()
    t = time.time(); m.optimize(); el = time.time() - t
    return m.getStatus(), el


def lexicographic(inst, H, time_limits=(120, 120, 120), build_kwargs=None, stages=3, log=print):
    build_kwargs = build_kwargs or {}
    out = dict(stages=[])
    # ---- stage 1
    m, d = um.build_unit_model(inst, H, **build_kwargs)
    st, el = _solve(m, d, time_limits[0])
    if m.getNSols() == 0:
        out["error"] = f"stage 1: no solution ({st})"; return out
    P1 = m.getObjVal(); res1 = um.extract_and_verify(m, d)
    out["stages"].append(dict(stage=1, status=st, proven=(st == "optimal"), value=P1, dual=m.getDualbound(), solve_s=el, check=res1["problems"]))
    out["schedule1"] = res1
    tp, ts = tolerances(inst, P1=P1)
    if stages < 2:
        return out
    # ---- stage 2: min setup
    m, d = um.build_unit_model(inst, H, **build_kwargs)
    setup_expr, wip_expr = um.stage_objective_exprs(m, d)
    m.addCons(d["profit_expr"] >= P1 - tp, name="keep_profit")
    m.setObjective(setup_expr, "minimize")
    st, el = _solve(m, d, time_limits[1])
    if m.getNSols() == 0:
        out["error"] = f"stage 2: no solution ({st}) -- preserved-profit constraint infeasible (tolerance/numerics?)"; return out
    S2 = m.getObjVal(); res2 = _verify(m, d)
    out["stages"].append(dict(stage=2, status=st, proven=(st == "optimal"), value=S2, dual=m.getDualbound(), solve_s=el,
                              profit=res2["profit"], check=res2["problems"]))
    out["schedule2"] = res2
    if stages < 3:
        return out
    # ---- stage 3: min WIP time
    _, ts = tolerances(inst, P1=P1, S2=S2)
    m, d = um.build_unit_model(inst, H, **build_kwargs)
    setup_expr, wip_expr = um.stage_objective_exprs(m, d)
    m.addCons(d["profit_expr"] >= P1 - tp, name="keep_profit")
    m.addCons(setup_expr <= S2 + ts, name="keep_setup")
    m.setObjective(wip_expr, "minimize")
    st, el = _solve(m, d, time_limits[2])
    if m.getNSols() == 0:
        out["error"] = f"stage 3: no solution ({st})"; return out
    W3 = m.getObjVal(); res3 = _verify(m, d)
    out["stages"].append(dict(stage=3, status=st, proven=(st == "optimal"), value=W3, dual=m.getDualbound(), solve_s=el,
                              profit=res3["profit"], setup=m.getVal(setup_expr), check=res3["problems"]))
    out["schedule3"] = res3
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--params", required=True); ap.add_argument("--horizon", type=float, required=True)
    ap.add_argument("--time", type=float, default=120, help="time limit per stage"); ap.add_argument("--cash", type=float, default=None)
    ap.add_argument("--stages", type=int, default=3)
    a = ap.parse_args()
    inst = load_param(a.params)
    if a.cash is not None: inst.init_cash = a.cash
    r = lexicographic(inst, a.horizon, (a.time,) * 3, stages=a.stages)
    for s in r["stages"]:
        print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in s.items()})
    if "error" in r: print("ERROR:", r["error"])
