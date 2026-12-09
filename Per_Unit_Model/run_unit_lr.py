"""Solve a (small) Params file with the per-unit non-time-indexed model.
   python run_unit_lr.py --params Toy_Test_Models/Params-LR1_base.json --horizon 62 --time 150
Run from the project root (needs engine/ on the path). SCIP only."""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.gsim_loader import load_param          # noqa: E402
from unit_model import build_unit_model, extract_and_verify  # noqa: E402
from ledger import ledger                                     # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--params", required=True)
ap.add_argument("--horizon", type=float, required=True)
ap.add_argument("--time", type=float, default=150)
ap.add_argument("--slack", type=int, default=0, help="add this many spare units per station (bound audit)")
ap.add_argument("--fixed", type=float, default=None, help="override fixed expense (default: inherited full-week rule)")
ap.add_argument("--plain", action="store_true", help="default SCIP settings (no aggressive heuristics / branching priority)")
ap.add_argument("--cash", type=float, default=None, help="override opening cash (cash sweep)")
ap.add_argument("--unpooled", action="store_true", help="original per-machine arc copies (A/B check)")
ap.add_argument("--no-mat-ready", action="store_true", help="reference/ablation only: disable the core material-ready variable bounds (also disables tight-m)")
ap.add_argument("--no-tight-m", action="store_true", help="reference/ablation only: use the plain big-M=H constants")
ap.add_argument("--fix-cash", action="store_true", help="fix provably-ordered cash indicators (exact, opt-in)")
ap.add_argument("--build-only", action="store_true", help="build the model, print its size and peak memory, then stop")
ap.add_argument("--prune-arcs", action="store_true", help="opt-in valid arc elimination (exact, not a relaxation) -- see unit_model.build_unit_model docstring")
ap.add_argument("--expect", type=float, default=None, help="independently derived optimum profit")
a = ap.parse_args()

inst = load_param(a.params)
if a.cash is not None:
    inst.init_cash = a.cash
t0 = time.time()
m, d = build_unit_model(inst, a.horizon, slack=a.slack, fixed_override=a.fixed, pooled=not a.unpooled, prune_arcs=a.prune_arcs,
                       mat_ready=not a.no_mat_ready, tight_m=not (a.no_tight_m or a.no_mat_ready), fix_cash=a.fix_cash)
nb = sum(1 for v in m.getVars() if v.vtype() == "BINARY")
print(f"{Path(a.params).name}  H={a.horizon:g}  init_cash={inst.init_cash:g}")
print(f"model: {len(m.getVars())} vars ({nb} binary), {m.getNConss()} constraints, built in {time.time()-t0:.1f}s")
from collections import Counter
_cat = Counter(v.name.split("_")[0] for v in m.getVars())
print("  variable breakdown by category:", dict(sorted(_cat.items(), key=lambda kv: -kv[1])))
if a.build_only:
    try:
        import resource
        print("peak memory after build: %.2f GB" % (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1048576))
    except ImportError:
        try:
            import psutil, os
            p = psutil.Process(os.getpid())
            try:
                # Windows-only field; same kernel value as GetProcessMemoryInfo().PeakWorkingSetSize,
                # which the C++ port reads directly -- use this so the two are actually comparable.
                peak = p.memory_full_info().peak_wset
                print("peak memory after build: %.2f GB (peak working set)" % (peak / (1024 ** 3)))
            except AttributeError:
                print("peak memory after build: %.2f GB (current RSS, NOT peak -- peak_wset unavailable here)"
                      % (p.memory_info().rss / (1024 ** 3)))
        except Exception:
            print("peak memory: unavailable on this platform (no resource module -- Windows -- and no psutil installed)")
    except Exception:
        pass
    print("build-only: stopping before solve")
    sys.exit(0)
print("unit counts U:", d["U"], "| lead L:", d["L"], "| tail T:", d["T"])
from pyscipopt import SCIP_PARAMSETTING
if not a.plain:                                 # search-order tuning only; never changes the optimum
    m.setHeuristics(SCIP_PARAMSETTING.AGGRESSIVE)
    for k, v in d["a"].items():                 # decide WHICH units exist first, then sequence them
        m.chgVarBranchPriority(v, 100)
print("SCIP settings:", "DEFAULT" if a.plain else "aggressive heuristics + branch priority on existence vars")
m.setParam("limits/time", a.time)
m.setParam("limits/gap", 0.0)
m.hideOutput()
t1 = time.time()
m.optimize()
el = time.time() - t1
print(f"status={m.getStatus()}  solve={el:.1f}s  nodes={m.getNNodes()}")
if m.getNSols() == 0:
    print("no solution found")
    print("Per-unit MILP result: no plan (status %s, %.1f s). %s" % (m.getStatus(), el, "The model has no feasible plan in this horizon." if m.getStatus() == "infeasible" else "No plan within the time limit."))
    sys.exit(1)
print(f"objective={m.getObjVal():.2f}  dual bound={m.getDualbound():.2f}  gap={m.getGap()*100:.2f}%")
print("Per-unit MILP result: status %s, profit %.2f, gap %.2f%%, %.1f s. %s." % (m.getStatus(), m.getObjVal(), m.getGap() * 100, el,
      "Proven optimal" if m.getStatus() == "optimal" else "Not proven optimal (time limit)"))
res = extract_and_verify(m, d)
print("sold units:", res["sold"], "| replayed profit:", round(res["profit"], 2),
      "| min cash seen:", round(res["min_cash"], 2), "| final cash:", round(res["final_cash"], 2))
for (g, mi), seq in sorted(res["seqs"].items()):
    cells = [f"{s}#{j+1}@{res['start'][(s, j)]:.0f}" for s, j in seq]
    print(f"  group {g} machine {mi}: " + (" ".join(cells) if cells else "(idle)"))
print("INDEPENDENT CHECK:", "PASS" if not res["problems"] else "FAIL")
for p in res["problems"][:20]:
    print("   -", p)
if a.expect is not None:
    print(f"expected optimum {a.expect:g}: {'MATCH' if abs(res['profit']-a.expect) < 1e-4 else 'DIFFERENT'}")

ledger(inst, a.horizon, d, res, m)
