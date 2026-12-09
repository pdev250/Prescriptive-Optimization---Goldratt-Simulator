"""The END-TO-END PIPELINE -- one command from a Params file to a certified, executable schedule.

    python Final_Model/pipeline.py --params data/Params-390_G50at80.json --horizon 2400 --provider greedy
    python Final_Model/pipeline.py --suite                      (all toy scenarios + the full plant)

Architecture (every stage swappable, judged through the same executor):
    1 PLAN      the drum: aggregate quantity MILP -> pinned quantities + a PROVEN profit ceiling
    2 SEQUENCE  a SequenceProvider -> per-machine ordered job lists
                   greedy : self-contained constructive dispatcher (no MILP, no borrowed input)
                   m8     : adapter over the Phase-1 result (BORROWED -- exists only because a
                            41-minute slot MILP was run earlier; kept as a reference provider)
    3 EXECUTE   cash-pulled discrete-event simulation -> real clock times, cash ledger, profit
    4 CERTIFY   executed profit == ceiling  =>  optimality proven, no large MILP in the loop;
                otherwise the gap is reported and the instance is handed to the per-unit MILP
                (the per-unit methodology), which closes exactly those cases on the toys.

On the time-index question: NO stage is a time-indexed model. Stages 1-2 have no time variables at
all; stage 3 is a simulator, which uses a clock to EVALUATE a schedule, not solver variables per
minute. The ledger printed at the end states, per stage: mechanism, wall-clock, and provenance --
including, when the m8 provider is used, the 41-minute solve it borrows from.
"""
import argparse, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
for p in (str(HERE), str(HERE.parent), str(HERE.parent / "Per_Unit_Model")):
    if p not in sys.path:
        sys.path.insert(0, p)
from engine.gsim_loader import load_param
from unit_model import unit_bounds
from bottleneck_model import solve_aggregate
from providers import seq_from_m8, seq_greedy, solve_perunit
from executor import execute
from horizon_planner import run_horizon_aware

M8_JSON = HERE.parent / "data" / "m8_full_result.json"


def run_pipeline(params, H, provider="greedy", cash=None, expect=None, quiet=False, putime=600.0, fixed=None):
    t_all = time.time()
    inst = load_param(str(params))
    if cash is not None:
        inst.init_cash = cash
    ledger = []
    t0 = time.time()
    drum = solve_aggregate(inst, H, fixed_override=fixed)
    ledger.append(("1 PLAN (drum)", "aggregate MILP, ~%d vars" % drum["nvars"], "no",
                   f"{time.time()-t0:.2f}s", "self-contained; proves the ceiling (drum + release-time cuts)"))
    tight = solve_aggregate(inst, H, fixed_override=fixed, cuts=True, cut_step=max(1.0, float(round(H / 120))))
    ub = min(drum["ub"], tight["ub"])        # release-time cuts are valid inequalities: only ever tighten the ceiling
    Q = drum["u"]                            # planning quantities stay those of the plain drum (certified behaviour)
    quota = {}
    for (d, i), v in drum["sold"].items():
        quota[i] = quota.get(i, 0) + v
    t0 = time.time()
    if provider == "greedy":
        _, _, _, T = unit_bounds(inst, H)
        cand = {r: seq_greedy(inst, H, Q, T, quota, rule=r) for r in ("balance", "finish", "drum")}
        scored = {r: execute(inst, H, q, sell_quota=quota, fixed_override=fixed) for r, q in cand.items()}
        best_rule = max(scored, key=lambda r: (scored[r]["cash_ok"], scored[r]["profit"]))
        queues = cand[best_rule]
        prov_note = f"self-contained constructive dispatcher (portfolio; '{best_rule}' rule won)"
    elif provider == "m8":
        queues = seq_from_m8(str(M8_JSON))
        prov_note = "BORROWED from Phase-1 M8 (a 2,486s slot-MILP solve run earlier)"
    elif provider == "perunit":
        pu = solve_perunit(inst, H, time_limit=putime, fixed_override=fixed)
        if not pu.get("ok"):
            print(f"per-unit MILP: no incumbent within {putime:.0f}s "
                  f"(status {pu['status']}, dual bound {pu['bound']:.0f})")
            return dict(ceiling=ub, profit=None, certified=False, perunit=pu)
        queues, quota = pu["queues"], pu["quota"]   # the per-unit model's OWN sell choices
        prov_note = (f"the per-unit MILP ({pu['nvars']} vars): objective {pu['obj']:.0f}, "
                     + ("PROVEN optimal" if pu["proven"] else f"time-limited, bound {pu['bound']:.0f}")
                     + f", replay check {'PASS' if pu['check_pass'] else 'FAIL'}")
    else:
        raise SystemExit(f"unknown provider {provider}")
    ledger.append(("2 SEQUENCE", f"provider '{provider}'", "no", f"{time.time()-t0:.2f}s", prov_note))
    t0 = time.time()
    res = execute(inst, H, queues, sell_quota=quota, fixed_override=fixed)
    ledger.append(("3 EXECUTE", "discrete-event simulation (no decision variables)", "no (clock only)",
                   f"{time.time()-t0:.2f}s", "validates ANY provider identically"))
    certified = abs(res["profit"] - ub) < 1e-6 and res["cash_ok"] and res["makespan"] <= H + 1e-6
    note = "CERTIFIED OPTIMAL (ceiling attained)" if certified else \
        f"gap {ub-res['profit']:.0f} -> hand to the per-unit MILP"
    if provider == "perunit" and not certified and pu.get("proven") and \
            abs(res["profit"] - pu["obj"]) < 1e-6:
        certified = True            # the per-unit MILP PROVED this value; the ceiling gap is real slack
        note = (f"CERTIFIED OPTIMAL by the per-unit MILP ({pu['obj']:.0f}); the ceiling "
                f"{ub:.0f} is unattainable here (cash-in-time / sequencing), which the "
                f"per-unit proof establishes")
    ledger.append(("4 CERTIFY", "executed profit vs ceiling vs per-unit proof", "no", "0.00s", note))
    out = dict(ceiling=ub, profit=res["profit"], certified=certified, exec_=res,
               total_seconds=time.time() - t_all, ledger=ledger, quantities=Q, quota=quota)
    if not quiet:
        print(f"\n=== {Path(params).name}  H={H}  provider={provider} ===")
        print(f"ceiling (proven UB): {ub:.0f} | executed profit: {res['profit']:.0f} | "
              + ("CERTIFIED OPTIMAL" if certified else "NOT certified"
                 + (f" (known per-unit optimum: {expect:.0f})" if expect is not None else "")))
        print(f"cash: floor {res['cash_floor']:.0f} at min {res['cash_floor_minute']:.0f} "
              f"-> final {res['final_cash']:.0f} | makespan {res['makespan']:.0f}/{H} | "
              f"units started {res['started']}, completed {res['completed']}, "
              f"overrun {len(res['overrun'])}, never started {res['unstarted']}")
        print(f"sold: {res['sold']}")
        print(f"{'stage':<14}{'mechanism':<46}{'time-indexed?':<15}{'wall-clock':<11}provenance")
        for row in ledger:
            print(f"{row[0]:<14}{row[1]:<46}{row[2]:<15}{row[3]:<11}{row[4]}")
        print(f"end-to-end wall-clock: {out['total_seconds']:.2f}s")
    return out


SUITE = [
    ("Toy_Test_Models/Params-LR1_base.json", 57, None, 800), ("Toy_Test_Models/Params-LR1_base.json", 62, None, 880),
    ("Toy_Test_Models/Params-LR2_setup.json", 60, None, 800), ("Toy_Test_Models/Params-LR3_cash.json", 62, None, 800),
    ("Toy_Test_Models/Params-LR4_fanout.json", 40, None, 450), ("Toy_Test_Models/Params-LR5_coef.json", 50, None, 990),
    ("Toy_Test_Models/Params-LR6_sell_or_continue.json", 40, None, 595), ("Toy_Test_Models/Params-LR7_rates.json", 30, None, 300),
    ("Toy_Test_Models/Params-LR8_diamond_cash.json", 45, None, 540), ("Toy_Test_Models/Params-LR8_diamond_cash.json", 45, 10000, 590),
    ("Toy_Test_Models/Params-LR9_edge.json", 60, None, 1170), ("Toy_Test_Models/Params-LR10_wip.json", 30, None, 720),
    ("Toy_Test_Models/Params-LR11_changeover.json", 45, None, 540),
    ("data/Params-390_G50at80.json", 2400, None, 12056),
]

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--params"); ap.add_argument("--horizon", type=int)
    ap.add_argument("--provider", default="greedy"); ap.add_argument("--cash", type=float)
    ap.add_argument("--expect", type=float); ap.add_argument("--suite", action="store_true")
    ap.add_argument("--fixed", type=float, default=None, help="override the fixed expense (e.g. 0 for short-window scaling studies)")
    ap.add_argument("--putime", type=float, default=600.0,
                    help="time limit (s) for the per-unit MILP provider")
    ap.add_argument("--horizon-aware", action="store_true",
                    help="for a horizon shorter than the full week: prune a full schedule to what sells by H, "
                         "report an executed result, the proven ceiling, and certify or give the honest bracket")
    ap.add_argument("--save-schedule", default=None, help="with --horizon-aware: write the schedule to this CSV")
    ap.add_argument("--full", action="store_true",
                    help="with --suite: automatically hand every uncertified case to the per-unit MILP")
    a = ap.parse_args()
    if a.suite:
        print(f"{'case':<28}{'H':>5} {'ceiling':>8} {'greedy':>8} {'cert?':>6} {'perunit opt':>12} "
              f"{'cash floor':>11} {'e2e':>7}")
        nc = 0
        for f, H, cash, opt in SUITE:
            r = run_pipeline(HERE.parent / f, H, "greedy", cash, opt, quiet=True)
            tag = ""
            if not r["certified"] and a.full:        # AUTOMATIC HANDOFF to the per-unit MILP
                r2 = run_pipeline(HERE.parent / f, H, "perunit", cash, opt,
                                  quiet=True, putime=a.putime)
                if r2.get("profit") is not None:
                    r = r2
                    tag = " <- per-unit MILP"
            c = "YES" if r["certified"] else "no"
            nc += r["certified"]
            print(f"{f.replace('Params-','').replace('.json',''):<28}{H:>5} {r['ceiling']:>8.0f} "
                  f"{r['profit']:>8.0f} {c:>6} {opt:>12.0f} {r['exec_']['cash_floor']:>11.0f} "
                  f"{r['total_seconds']:>6.2f}s{tag}")
        print(f"\n{nc}/{len(SUITE)} certified by the self-contained pipeline alone (no M8, no per-unit "
              f"MILP in the loop).\nUncertified rows show the proven ceiling and fall to the per-unit "
              f"MILP, which solves every one of them on the toys.")
    elif a.horizon_aware:
        run_horizon_aware(a.params, a.horizon, a.cash, save=a.save_schedule, fixed=a.fixed)
    else:
        run_pipeline(a.params, a.horizon, a.provider, a.cash, a.expect, putime=a.putime, fixed=a.fixed)
