"""Run M8 (slot MILP) on one plant and horizon. One mode: a slot's setup may overlap the wait for material, flows
between slots are continuous. The plan is then replayed through the cash-safe executor and the independent verifier.
   python Final_Model/run_m8.py --params FILE --horizon MIN [--time SEC] [--gap REL] [--slots default|greedy|stored] [--seed N] [--out FILE.json]
Always cold (no warm start). Prints status, objective, gap and seconds (the M8 value is a model value, cash is checked
over the whole horizon only), then the replay: profit, lowest cash and the verifier result. Run from the project root."""
import argparse, json, sys, time, ast
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "Final_Model"))
from engine.gsim_loader import load_param
from engine.gsim_models import SolveOptions, horizon_minutes
from engine.glsp_scheduler import solve_m8, _greedy_runs, _canonicalize_group_labels
from executor import execute
from verify_schedule import verify
ap = argparse.ArgumentParser()
ap.add_argument("--params", required=True); ap.add_argument("--horizon", type=float, required=True)
ap.add_argument("--time", type=float, default=600.0)
ap.add_argument("--slots", default="default", choices=["default", "greedy", "stored"],
                help="per-machine slot budgets: engine default, sized from the greedy dispatch, or the 652-slot budget of the stored week run")
ap.add_argument("--gap", type=float, default=1e-4, help="relative MIP gap")
ap.add_argument("--seed", type=int, default=0)
ap.add_argument("--out")
a = ap.parse_args()
inst = load_param(a.params)
K = None
if a.slots == "greedy":
    runs, _ = _greedy_runs(inst, horizon_minutes(inst, a.horizon))
    K = {m: len(r) + 1 for m, r in _canonicalize_group_labels(inst, runs).items()}
elif a.slots == "stored":
    _p = json.load(open(ROOT / "data" / "m8_full_result.json"))["production_by_period"]
    _p = ast.literal_eval(_p) if isinstance(_p, str) else _p
    K = {tuple(int(x) for x in k.split("-")): len(v) + 1 for k, v in _p.items()}
if K:
    print("slot budget per machine:", K, "total", sum(K.values()))
t = time.time()
r = solve_m8(inst, SolveOptions(time_limit=a.time, gap=a.gap, seed=a.seed), horizon_min=a.horizon,
             slots_per_machine=K, warm=False)
el = time.time() - t
out = dict(params=a.params, horizon=a.horizon, mode="pre-setup, continuous flows", status=r.status,
           objective_profit=r.objective_value, gap=r.gap, seconds=round(el, 1))
if r.production_by_period:
    queues, fracs = {}, 0
    for mach, slots in r.production_by_period.items():
        q = []
        for slot in sorted(slots, key=lambda x: (x[3], x[0])):
            if abs(slot[2] - round(slot[2])) > 1e-6: fracs += 1
            q += [slot[1]] * round(slot[2])
        if q: queues[f"m8:{mach}"] = q
    quota = {}
    for d, n in (r.sales or {}).items():
        for s_ in inst.products[d].sources: quota[s_] = quota.get(s_, 0) + n
    ex = execute(inst, a.horizon, queues, sell_quota=quota, pre_setup=True)
    sold = {d: n for d, n in (r.sales or {}).items()}
    rev_by_station = ex["sold"]
    probs, num = verify(inst, a.horizon, ex["rows"], rev_by_station, ex["fixed"], strict=False)
    pur = {}
    for (t_, st_, c_, cash_) in ex["buy_log"]:                      # group units started at the same minute at the same station
        k_ = (t_, st_)
        if k_ in pur: pur[k_][2] += 1; pur[k_][3] += c_; pur[k_][4] = cash_
        else: pur[k_] = [t_, st_, 1, c_, cash_]
    def _key(mach):
        return "%s-%s" % tuple(mach) if isinstance(mach, (tuple, list)) else str(mach)
    def _merge(items):                                   # items: (station, units, start, end, setup); merge neighbours on the same station
        runs = []
        for st_, n_, t0_, t1_, su_ in items:
            if runs and runs[-1]["s"] == st_:
                runs[-1]["n"] = round(runs[-1]["n"] + n_, 2); runs[-1]["end"] = round(t1_, 2)
            else:
                runs.append({"s": st_, "n": round(n_, 2), "start": round(t0_, 2), "end": round(t1_, 2), "setup": su_})
        return runs
    plan_pb = {}                                         # the solver's own plan, before the executor: slot station, units, start, end
    for mach, slots in r.production_by_period.items():
        its = [(sl[1], sl[2], sl[3], sl[4], 0) for sl in sorted(slots, key=lambda x: (x[3], x[0])) if sl[2] > 1e-6]
        plan_pb[_key(mach)] = _merge(its)
    name_of = {f"m8:{mach}": _key(mach) for mach in r.production_by_period}
    replay_pb = {}                                       # the replayed plan: executor rows, one unit per row, merged into runs
    for mach_name, key_ in name_of.items():
        rows_ = sorted([x for x in ex["rows"] if x[0] == mach_name], key=lambda x: x[2])
        its, last = [], None
        for (_, st_, t0_, su_, fin_) in rows_:
            its.append((st_, 1, t0_, fin_, su_ if last != st_ else 0)); last = st_
        replay_pb[key_] = _merge(its)
    out["replay"] = dict(solver_plan=plan_pb, replay_plan=replay_pb, profit=ex["profit"], lowest_cash=ex["cash_floor"], cash_ok=ex["cash_ok"], purchases=list(pur.values()),
                         verifier="PASS" if not probs else "FAIL: " + "; ".join(map(str, probs[:3])),
                         fractional_slots=fracs)
_rp = out.get("replay")
if _rp:
    print("Schedule solver result: status %s, model value %g (relaxed flows, not a plan), gap %.1f%%, %.1f s. Replayed plan after cash repair: profit %g, verifier %s." % (
        out["status"], out["objective_profit"], 100 * (out["gap"] or 0), out["seconds"], _rp["profit"], _rp["verifier"]))
else:
    print("Schedule solver result: no plan produced (solver status %s, %.1f s): no runnable plan within the limit or horizon." % (out.get("status"), out.get("seconds", 0)))
print(json.dumps(out))
if a.out:
    Path(a.out).write_text(json.dumps(out, indent=1))
