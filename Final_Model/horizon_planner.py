"""HORIZON-AWARE PLANNING -- what can be achieved when the week is NOT fully available (3 or 4 days).

PROBLEM IT SOLVES. The pipeline's dispatcher pins the full-demand plan and releases material for all of
it; on a short horizon it buys raw material for work that can never reach a sale (3 days: profit -2,508).
Zero salvage makes every such unit a pure loss.

METHOD (no new optimisation model; three parts)
  1. BASE SCHEDULE  a complete full-demand schedule on the full week from any sequence source (greedy
                    dispatch = self-contained, or the borrowed M8 sequence), played through the executor.
  2. PRUNE          choose how many units of each finished product to KEEP (those that sell by H); net out
                    opening WIP with the same MRP explosion the simulator uses; keep, at every station, the
                    EARLIEST-completing units that the kept sales need; drop the rest (their raw material is
                    never bought). Units of a station are interchangeable, so this is a valid sub-schedule.
  3. REPLAY         play the pruned queues through the SAME cash-pulled executor at horizon H. Dropping work
                    can only let remaining jobs start earlier, and the executor re-checks cash, inputs and
                    completion -- so the reported profit is an EXECUTED result, never an estimate.
  A coordinate-ascent over the kept-sales vector (+/-1, +/-3 per product) then raises profit while the
  replay stays valid (cash >= 0, every queued job starts).

WHAT IT CERTIFIES. The proven ceiling is min(drum with release-time cuts, cumulative relaxation) -- both
valid upper bounds. If the replay attains it, optimality is certified; otherwise the honest output is a
BRACKET [executed profit, ceiling].
"""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
for p in (str(HERE), str(HERE.parent), str(HERE.parent / "Per_Unit_Model")):
    if p not in sys.path:
        sys.path.insert(0, p)
from executor import execute


def prune_rows(inst, rows, served):
    """rows: executor rows (machine, station, start, setup, end) of a full schedule. served: {product: units
    kept}. Returns (queues, sell_quota)."""
    by = {}
    for r in rows:
        by.setdefault(r[1], []).append(r)
    for s in by:
        by[s].sort(key=lambda r: r[4])
    prod = inst.mrp_netting(dict(served))["production"]
    keep = set()
    for s, lst in by.items():
        for r in lst[:int(round(prod.get(s, 0)))]:
            keep.add(id(r))
    queues = {}
    for r in sorted(rows, key=lambda r: (r[0], r[2])):
        if id(r) in keep:
            queues.setdefault(r[0], []).append(r[1])
    quota = {p.sources[0]: int(served.get(d, 0)) for d, p in inst.products.items()}
    return queues, quota


def _eval(inst, H, rows, served, fixed=None):
    q, quota = prune_rows(inst, rows, served)
    r = execute(inst, H, q, sell_quota=quota, fixed_override=fixed)
    ok = r["cash_ok"] and r["unstarted"] == 0 and r["makespan"] <= H + 1e-6
    return (r["profit"] if ok else float("-inf")), r


def plan_from_base(inst, H, rows, fixed=None, max_evals=800):
    """Prune + climb on one base schedule. Returns dict(profit, result, served, evals)."""
    by_src = {p.sources[0]: d for d, p in inst.products.items()}
    done = {}
    for r in rows:
        d = by_src.get(r[1])
        if d is not None and r[4] <= H + 1e-9:
            done[d] = done.get(d, 0) + 1
    served = {d: min(done.get(d, 0), p.demand) for d, p in inst.products.items()}
    best, res = _eval(inst, H, rows, served, fixed)
    evals = 1
    improved = True
    while improved and evals < max_evals:
        improved = False
        for d, p in inst.products.items():
            for step in (3, 1, -1, -3):
                n = served[d] + step
                if n < 0 or n > p.demand:
                    continue
                trial = dict(served)
                trial[d] = n
                val, r2 = _eval(inst, H, rows, trial, fixed)
                evals += 1
                if val > best + 1e-9:
                    best, res, served, improved = val, r2, trial, True
                    break
    return dict(profit=best, result=res, served=served, evals=evals)


# --------------------------------------------------------------------------------------------- driver
def run_horizon_aware(params, H, cash=None, save=None, quiet=False, fixed=None):
    """One command for a horizon shorter than the full week. Returns dict(profit, ceiling, certified, ...)."""
    import csv
    import time
    from engine.gsim_loader import load_param
    from unit_model import unit_bounds
    from bottleneck_model import solve_aggregate
    from cumulative_bound import solve_cumulative
    from providers import seq_from_m8, seq_greedy
    from verify_schedule import verify
    t_all = time.time()
    inst = load_param(str(params))
    if cash is not None:
        inst.init_cash = cash
    H0 = max(int(inst.horizon_minutes), int(H))
    # ---- proven ceiling at H: drum + release-time cuts, and the cumulative relaxation; both are valid
    cut = solve_aggregate(inst, H, fixed_override=fixed, cuts=True, cut_step=max(1.0, float(round(H / 120))))
    cum = solve_cumulative(inst, H, delta=max(1.0, float(round(H / 48))), fixed_override=fixed, time_limit=60)
    ceiling = min(cut["ub"], cum["ub"])
    # ---- base schedules on the full week (pinned quantities from the full-week drum)
    full = solve_aggregate(inst, H0, fixed_override=fixed)
    Q = full["u"]
    quota = {}
    for (d, i), v in full["sold"].items():
        quota[i] = quota.get(i, 0) + v
    _, _, _, T = unit_bounds(inst, H0)
    bases = {}
    for rule in ("balance", "drum", "batch"):
        r = execute(inst, H0, seq_greedy(inst, H0, Q, T, quota, rule=rule), sell_quota=quota, fixed_override=fixed)
        if r["cash_ok"]:
            bases[f"greedy-{rule}"] = (r["rows"], False)
    m8 = HERE.parent / "data" / "m8_full_result.json"
    if m8.exists() and inst.name.startswith("Params-390"):
        r = execute(inst, H0, seq_from_m8(str(m8)), sell_quota=quota, fixed_override=fixed)
        if r["cash_ok"]:
            bases["m8-sequence"] = (r["rows"], True)
    cands = {}
    for name, (rows, borrowed) in bases.items():
        c = plan_from_base(inst, H, rows, fixed=fixed)
        c["borrowed"] = borrowed
        cands[name] = c
    best_name = max(cands, key=lambda k: cands[k]["profit"])
    best = cands[best_name]
    res = best["result"]
    sold = {p.sources[0]: best["served"][d] for d, p in inst.products.items()}
    probs, num = verify(inst, H, res["rows"], sold, res["fixed"])
    self_best = max((k for k in cands if not cands[k]["borrowed"]), key=lambda k: cands[k]["profit"], default=None)
    certified = (not probs) and res["profit"] >= ceiling - 1e-6
    out = dict(H=H, ceiling=ceiling, ceiling_drum_cuts=cut["ub"], ceiling_cumulative=cum["ub"],
               profit=res["profit"], certified=certified, best=best_name, borrowed=best["borrowed"],
               served=best["served"], verifier_problems=probs, cash_floor=res["cash_floor"],
               candidates={k: v["profit"] for k, v in cands.items()}, result=res,
               total_seconds=time.time() - t_all)
    if save:
        with open(save, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["machine", "station", "start_min", "setup_min", "end_min"])
            for row in sorted(res["rows"], key=lambda r: (r[0], r[2])):
                w.writerow(row)
    if not quiet:
        print(f"\n=== {Path(params).name}  H={H} (horizon-aware) ===")
        print(f"proven ceiling: {ceiling:.0f}   (drum+cuts {cut['ub']:.0f}, cumulative relaxation {cum['ub']:.0f})")
        print(f"best executed : {res['profit']:.0f}   via {best_name}"
              + ("  [BORROWED M8 sequence]" if best["borrowed"] else "  [self-contained]")
              + f"   sold {sum(best['served'].values())}/{sum(p.demand for p in inst.products.values()):.0f}"
              + f"   cash floor {res['cash_floor']:.0f}   makespan {res['makespan']:.0f}/{H}")
        for k, v in sorted(cands.items(), key=lambda kv: -kv[1]["profit"]):
            print(f"    candidate {k:14} {v['profit']:>8.0f}  {'(borrowed)' if v['borrowed'] else '(self-contained)'}")
        print(f"independent verifier: {'PASS' if not probs else 'FAIL ' + str(probs[:3])}   "
              f"(recomputed profit {num['profit']:.0f})")
        if certified:
            print("RESULT: CERTIFIED OPTIMAL -- the executed schedule attains the proven ceiling.")
        else:
            gap = ceiling - res["profit"]
            print(f"RESULT: BRACKET [{res['profit']:.0f}, {ceiling:.0f}]  gap {gap:.0f} ({100*gap/ceiling:.1f}% of ceiling) "
                  f"-- the true optimum lies inside it; not proven.")
        if self_best and best["borrowed"]:
            print(f"        best self-contained alone: {cands[self_best]['profit']:.0f}")
        print(f"end-to-end wall-clock: {out['total_seconds']:.2f}s")
    return out
