"""_make_brains.py -- build co-pilot brains for every built-in simulator plant + the G50@80 study plant.

A brain is the deterministic, mean-time projection of one plant that simulator/copilot/engine.js re-plans from:
per-station Q (aggregate drum-plan quantities), quota per sellable station, T (downstream time-to-sell),
setup/proc per station, opening WIP, raw inputs (for purchase advice) and a plant signature so the
simulator can recognise the loaded plant regardless of how it was loaded (built-in or upload).

Outputs:
  Copilot/copilot_brain.json          (the study plant, extended format; superset of the old schema)
  simulator/copilot/brains.js         (var COPILOT_BRAINS = {sig: {...brain, plant_key}} for the page)
"""
import sys, json, hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT / "Final_Model"), str(ROOT), str(ROOT / "Per_Unit_Model")):
    if p not in sys.path:
        sys.path.insert(0, p)
from engine.gsim_loader import load_param
from engine.gsim_models import weeks_fixed
from unit_model import unit_bounds
from bottleneck_model import solve_aggregate

MIN_PER_WEEK = 2400

# (plant_key, source json, H override or None = file's own weeks)
PLANTS = [
    ("Params-101", "simulator/default/Params-101.json", None),
    ("Params-310", "simulator/default/Params-310.json", None),
    ("Params-312", "simulator/default/Params-312.json", None),
    ("Params-350", "simulator/default/Params-350.json", None),
    ("Params-360", "simulator/default/Params-360.json", None),
    ("Params-390", "simulator/default/Params-390.json", None),
    ("Params-390_G50at80", "data/Params-390_G50at80.json", None),
    ("LR1_base", "Toy_Test_Models/Params-LR1_base.json", None),
    ("LR2_setup", "Toy_Test_Models/Params-LR2_setup.json", None),
    ("LR3_cash", "Toy_Test_Models/Params-LR3_cash.json", None),
    ("LR4_fanout", "Toy_Test_Models/Params-LR4_fanout.json", None),
    ("LR5_coef", "Toy_Test_Models/Params-LR5_coef.json", None),
    ("LR6_sell_or_continue", "Toy_Test_Models/Params-LR6_sell_or_continue.json", None),
    ("LR7_rates", "Toy_Test_Models/Params-LR7_rates.json", None),
    ("LR8_diamond_cash", "Toy_Test_Models/Params-LR8_diamond_cash.json", None),
    ("LR9_edge", "Toy_Test_Models/Params-LR9_edge.json", None),
    ("LR10_wip", "Toy_Test_Models/Params-LR10_wip.json", None),
    ("LR11_changeover", "Toy_Test_Models/Params-LR11_changeover.json", None),
    ("LR12_setup_diamond", "Toy_Test_Models/Params-LR12_setup_diamond.json", None),
    ("LR13_multi_setup_cash", "Toy_Test_Models/Params-LR13_multi_setup_cash.json", None),
    ("LR14_deep_diamond", "Toy_Test_Models/Params-LR14_deep_diamond.json", None),
]


def _mean_time(cfg):
    if cfg is None or cfg == 0:
        return 0.0
    if isinstance(cfg, (int, float)):
        return float(cfg)
    if cfg.get("code", 0) == 0:
        return float(cfg.get("time", 0))
    return float(cfg.get("mean", 0))


def _norm(v):
    """Numbers serialise identically in Python and JS: integral floats become ints.
    Some plant files store numbers as strings (e.g. "units": "25"); coerce those so the
    browser fingerprint matches regardless of the source file's quoting."""
    if isinstance(v, str) and v.lstrip("-").isdigit():
        return int(v)
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def _pad_ragged(raw):
    """Simulator grids must be rectangular; the browser pads short columns with inert dummy
    nodes on load (simulator.html:padRaggedGrid). Mirror that here so signatures match."""
    import copy
    cols = raw["processInfo"]
    if not cols:
        return raw
    max_len = max(len(c) for c in cols)
    template = next((nd for c in cols for nd in c if nd and nd.get("isDummy")), None)
    for c in cols:
        while len(c) < max_len:
            if template is not None:
                d = copy.deepcopy(template)
                d["childNodes"] = []
            else:
                d = {"type": 0, "status": 0, "units": 0, "setupConfig": 0, "procConfig": 0,
                     "setupTime": 0, "displaySetupTime": 0, "timeSinceSetup": 0, "procTime": 0,
                     "displayProcTime": 0, "timeSinceProduction": 0, "isDummy": True,
                     "childNodes": [], "productionMode": False}
            c.append(d)
    return raw


def plant_signature(raw):
    """Canonical fingerprint of a simulator plant JSON; the browser recomputes this exact string
    on load (see simulator/copilot/copilot.js:plantSignature) and looks the brain up by it."""
    sig = []
    for g in raw["resourceInfo"]:
        sig.append(["g", _norm(g["type"]), _norm(g["num"]), _norm(_mean_time(g.get("setupTimeConfig")))])
    for c, col in enumerate(raw["processInfo"]):
        for r, nd in enumerate(col):
            if not nd or nd.get("isDummy"):
                continue
            ch = sorted([list(x) for x in (nd.get("childNodes") or [])])
            sig.append([_norm(c), _norm(r), _norm(nd.get("type")), _norm(_mean_time(nd.get("procConfig"))),
                        _norm(_mean_time(nd.get("setupConfig"))), _norm(nd.get("units", 0)),
                        _norm(nd.get("cost")), _norm(nd.get("sellingPrice")),
                        (nd.get("isDemand") is True) or r == len(col) - 1, ch])
    meta = raw["metadata"]
    sig.append(["m", _norm(meta.get("fixedExp")), _norm(meta.get("initCash")), _norm(meta.get("weeks"))])
    blob = json.dumps(sig, separators=(",", ":"))
    return blob, sig


def build_brain(key, path, H_override):
    raw = json.load(open(ROOT / path))
    _pad_ragged(raw)
    inst = load_param(str(ROOT / path))
    H = float(H_override) if H_override else float(inst.horizon_minutes)
    cash_relaxed = False
    closing_relaxed = False
    orig_cash = inst.init_cash
    try:
        drum = solve_aggregate(inst, H)
    except AssertionError:
        try:
            # v37: first drop only the closing-balance-after-fixed-expense requirement; purchases must still be
            # payable from opening cash + revenue (in-run aggregate cash check unchanged). Still a valid ceiling.
            drum = solve_aggregate(inst, H, closing_floor=False)
            closing_relaxed = True
        except AssertionError:
            # Deficit plants (e.g. Params-101): the cash floor in the aggregate model is
            # unsatisfiable no matter the plan, so relax it (opening cash -> huge) and take the
            # margin-maximising drum plan. The executor still reports the true cash trajectory.
            inst.init_cash = 1e9
            drum = solve_aggregate(inst, H)
            cash_relaxed = True
    Q = {s: int(v) for s, v in drum["u"].items()}
    quota = {}
    for (d, i), v in drum["sold"].items():
        quota[i] = quota.get(i, 0) + int(v)
    _stations, U, L, T = unit_bounds(inst, H)
    cost_of = {s: sum(c * inst.raws[r].cost for r, c in inst.stations[s].inputs.items() if r in inst.raws)
               for s in inst.stations}
    price_of = {}
    for d, p in inst.products.items():
        for s in p.sources:
            price_of[s] = inst.products[d].price
    sig_blob, _sig = plant_signature(raw)
    brain = {
        "meta": {"params": Path(path).name, "plant_key": key, "H": H,
                 "init_cash": orig_cash, "min_per_day": 480, "days_per_week": 5,
                 "weeks": raw["metadata"].get("weeks", 1),
                 "cash_relaxed": cash_relaxed,
                 "closing_cash_row_relaxed": closing_relaxed,
                 "fixed_expense": weeks_fixed(inst, H),
                 # how this plan's quantities were produced (shown as the panel's Method label)
                 "method": "aggregate_dispatch",
                 "bound": (None if cash_relaxed else round(float(drum["ub"]), 2)),
                 "bound_source": "SCIP aggregate (drum) model, a valid relaxation of the per-unit model"},
        "groups": {str(g.index): {"machines": g.machines, "setup": g.setup, "colour": g.colour}
                   for g in inst.groups.values()},
        "raws": {r: {"cost": rw.cost} for r, rw in inst.raws.items()},
        "stations": {s: {
            "group": st.group, "proc": st.proc, "setup": st.setup, "wip": st.wip,
            "station_inputs": {i: c for i, c in st.inputs.items() if i in inst.stations},
            "raw_inputs": {i: c for i, c in st.inputs.items() if i in inst.raws},
            "raw_cost": round(cost_of.get(s, 0.0), 4),
            "price": price_of.get(s),
            "T": round(T.get(s, 0.0), 4),
            "Q": Q.get(s, 0),
            "quota": quota.get(s, 0),
        } for s, st in inst.stations.items()},
        "signature": sig_blob,
        # q_order: dispatch order used by the pipeline drum variable order; station ids in
        # loader (topo) order is the deterministic fallback the JS engine already uses.
        "q_order": [s for s in inst.topo if s in inst.stations],
    }
    # The simulator charges each workstation's OWN setupConfig on assignment (backEnd.js),
    # while the MILP loader reads only the group setupTimeConfig (v6 single source of truth).
    # The co-pilot must predict the simulator it advises: override station setup with the node's.
    overridden = 0
    for c, col in enumerate(raw["processInfo"]):
        for r, nd in enumerate(col):
            if not nd or nd.get("isDummy") or r == 0 or r == len(col) - 1:
                continue
            name = f"{chr(65 + c)}{r}"
            if name in brain["stations"]:
                node_setup = _mean_time(nd.get("setupConfig"))
                if brain["stations"][name]["setup"] != node_setup:
                    brain["stations"][name]["setup"] = node_setup
                    overridden += 1
    if overridden:
        print(f"   ({key}: {overridden} station setups taken from the node's own setupConfig to match the simulator)")
    n_q = sum(1 for s in brain["stations"].values() if s["Q"] > 0)
    print(f"{key:24s} H={H:6.0f} stations={len(brain['stations']):3d} Q>0={n_q:3d} "
          f"raws={len(brain['raws'])} drum_ub={drum['ub']:.0f} siglen={len(sig_blob)}")
    return brain


SOLVED_DIR = ROOT / "simulator" / "copilot" / "solved"


def resolve_params(name):
    """A bare file name is looked up in the usual folders, so `python Copilot/_make_brains.py Params-X.json` is enough."""
    p = Path(name)
    cands = [p, ROOT / p] + [ROOT / d / p.name for d in ("untested files demo", "Toy_Test_Models", "data", "simulator/default")]
    for c in cands:
        if c.is_file():
            return c.resolve()
    raise SystemExit("Params file not found: %s (looked in the current folder, 'untested files demo', Toy_Test_Models, data, simulator/default)" % name)


def convert_old_solved():
    """Older builds wrote solved/<key>.json; turn each into <Params file name>.solution.json once, automatically."""
    for f in sorted(SOLVED_DIR.glob("*.json")):
        if f.name.endswith(".solution.json"):
            continue
        try:
            b = json.load(open(f))
        except Exception:
            continue
        src = b.get("meta", {}).get("solved_from")
        if not src or "signature" not in b:
            continue
        out = SOLVED_DIR / (Path(src).stem + ".solution.json")
        write_solution(out, src, b)
        f.rename(f.with_suffix(".json.old"))
        print("converted earlier result:", f.name, "->", out.name)


def write_solution(out, params_name, brain):
    with open(out, "w") as fh:
        # JSON wrapped in one call so a page opened by double-click (file://) can load it with a <script> tag
        fh.write("/* Co-Pilot solution for " + params_name + ". Delete this file to make the plant show 'not solved yet'. */\n")
        fh.write("COPILOT_SOLUTION_LOAD(")
        json.dump(brain, fh, indent=1)
        fh.write(");\n")


def stored_has_route_result(out):
    """True if the stored solution file holds a Route 1 or Route 2 result (same test as the panel's 'solved')."""
    try:
        t = Path(out).read_text()
        d = json.loads(t[t.index("COPILOT_SOLUTION_LOAD(") + 22:].rsplit(");", 1)[0])
    except Exception:
        return True            # unreadable file: do not touch it without --force
    rp = (d.get("m8_short") or {}).get("replay") or {}
    plan = rp.get("replay_plan") or rp.get("solver_plan") or {}
    return bool(d.get("exact")) or bool(d.get("m8_repair")) or any(plan.values())


def solve_new(params, key, horizon, exact_horizon=None, exact_time=600, run_m8=False, m8_time=300, per_unit=False):
    """Solve a NEW plant JSON and write its solved file. One horizon is used for everything:
    the M2 bound, the M8 + cash-safe repair plan and the per-unit MILP all cover the same `horizon` minutes."""
    import subprocess, tempfile
    params = Path(params).resolve()
    key = key or params.stem.replace("Params-", "")
    if exact_horizon and not horizon:
        horizon = exact_horizon
    brain = build_brain(key, str(params), horizon)
    H = brain["meta"]["H"]
    brain["meta"]["solved_from"] = params.name
    # settings of this run, so the panel can offer an exact copy of it (v33)
    brain["meta"]["solve_settings"] = {"minutes": H, "m8": bool(run_m8), "m8_limit": m8_time if run_m8 else None,
                                       "per_unit": bool(per_unit), "per_unit_limit": exact_time if per_unit else None}
    print("M2 (aggregate ceiling, SCIP) over %g min: upper bound =" % H, brain["meta"].get("bound"))
    if brain["meta"].get("bound") is None:
        print("   No upper bound for %g min: the cash floor (opening cash minus fixed expense) cannot be met in this horizon, usually because no unit can finish in it. Try a longer horizon." % H)
    try:
        from pipeline import run_pipeline
        r = run_pipeline(params, H, "greedy", None, None, quiet=True)
        brain["meta"]["pipeline"] = {"executed_profit": round(float(r["profit"]), 2),
                                     "ceiling": round(float(r["ceiling"]), 2),
                                     "optimal_equal_to_bound": bool(r["certified"])}
    except Exception as e:                      # keep the solved file even if the executor step fails
        print("   (pipeline executor check skipped:", e, ")")
    if run_m8:
        print("Route 2: M8 (slot MILP, SCIP) over %g min, time cap %g s, then cash-safe replay and verifier ..." % (H, m8_time))
        _inst = load_param(str(params))
        _units = sum(p.demand for p in _inst.products.values())
        slots = "default" if _units <= 60 else "greedy"   # small plants: engine slot budget; large: sized from the greedy dispatch
        ms = {"H": H, "cap_s": m8_time, "status": "no plan within the limit", "slots": slots}
        try:
            res = subprocess.run([sys.executable, str(ROOT / "Final_Model" / "run_m8.py"), "--params", str(params), "--horizon", str(H),
                                  "--time", str(m8_time), "--slots", slots], cwd=str(ROOT), capture_output=True, text=True, timeout=m8_time + 300)
            line = [l for l in res.stdout.splitlines() if l.startswith("{")]
            if line:
                o = json.loads(line[-1])
                ms.update(status=o["status"], gap=o["gap"], m8_profit=o["objective_profit"], seconds=o["seconds"])
                if o.get("replay"):
                    ms["replay"] = o["replay"]
                else:
                    ms["status"] = "no plan within the limit"
        except Exception as e:
            ms["status"] = "no plan within the limit (%s)" % type(e).__name__
        brain["m8_short"] = ms
        print("   M8:", ms)
    if per_unit:
        tmp = Path(tempfile.mkdtemp()) / "exact.json"
        print("Route 1: per-unit MILP (SCIP) over %g min, time cap %g s ..." % (H, exact_time))
        try:
            subprocess.run([sys.executable, str(ROOT / "Per_Unit_Model" / "export_exact_schedules.py"), "--params", str(params),
                            "--horizon", str(H), "--time", str(exact_time), "--out", str(tmp)], cwd=str(ROOT), check=True,
                           capture_output=True, text=True, timeout=exact_time + 600)
            ex = json.load(open(tmp))
            if ex["status"] != "optimal" and not (ex.get("revenue") or 0) > 0:
                raise RuntimeError("no incumbent with sales within the limit")
            brain["exact"] = {k: ex[k] for k in ("limit", "solve_s", "gap", "H", "status", "profit", "revenue", "raw", "fixed", "opening_cash", "cash_low", "closing_cash", "machines", "buys", "sold", "purchases")}
            brain["meta"]["stage2"] = "per-unit MILP (SCIP), H=%g, status=%s" % (H, ex["status"])
            _bd = brain["meta"].get("bound")
            _ceil = _bd if (_bd is not None) else None
            if ex["status"] == "optimal":
                _note = "proven optimal for the per-unit model" + ("; equals the upper bound: bound reached" if _ceil is not None and abs(ex["profit"] - _ceil) < 0.5 else ("; below the upper bound %g: bound not reached (the upper bound is not attainable here)" % _ceil if _ceil is not None else ""))
            else:
                _note = "time limit, not proven optimal" + ("; upper bound %g, bound not reached" % _ceil if _ceil is not None else "")
            print("   Route 1 result: status %s, profit %g, gap %s, %g s. %s." % (ex["status"], ex["profit"],
                  ("%.1f%%" % (100 * ex["gap"])) if ex.get("gap") is not None and ex["gap"] < 1e9 else "n/a", ex.get("solve_s") or 0, _note))
        except Exception as e:
            brain["meta"]["stage2"] = "per-unit MILP not solved within the limit"
            brain["meta"]["per_unit_note"] = "not solved within the limit (%g s cap, %g min horizon); no plan" % (exact_time, H)
            print("   Route 1 result: no plan within the %g s limit (%g min horizon); upper bound %s, bound not reached." % (exact_time, H, brain["meta"].get("bound")))
    else:
        brain["meta"]["stage2"] = "per-unit MILP not requested"
    SOLVED_DIR.mkdir(parents=True, exist_ok=True)
    out = SOLVED_DIR / (params.stem + ".solution.json")
    # a single-route run keeps the other route's stored result when it was solved for the same horizon (v34)
    if out.exists() and (not run_m8 or not per_unit):
        try:
            _t = out.read_text()
            _old = json.loads(_t[_t.index("COPILOT_SOLUTION_LOAD(") + 22:].rsplit(");", 1)[0])
            if not run_m8 and _old.get("m8_short") and abs(float(_old["m8_short"].get("H", -1)) - H) < 1e-6:
                brain["m8_short"] = _old["m8_short"]
                brain["meta"]["solve_settings"].update(m8=True, m8_limit=_old["m8_short"].get("cap_s"))
                print("   Route 2: kept the stored result for the same %g min (not re-run)" % H)
            if not per_unit and _old.get("exact") and abs(float(_old["exact"].get("H", -1)) - H) < 1e-6:
                brain["exact"] = _old["exact"]
                brain["meta"]["solve_settings"].update(per_unit=True, per_unit_limit=_old["exact"].get("limit"))
                brain["meta"]["stage2"] = _old.get("meta", {}).get("stage2", brain["meta"].get("stage2"))
                print("   Route 1: kept the stored result for the same %g min (not re-run)" % H)
        except Exception as e:
            print("   (could not read the existing file to keep the other route:", type(e).__name__, ")")
    # v35: a run that produced no usable route result must not replace a stored file that has one
    def _has_result(b):
        m8 = (b.get("m8_short") or {}).get("replay") or {}
        plan = m8.get("replay_plan") or m8.get("solver_plan") or {}
        return bool(b.get("exact")) or any(plan.values())
    if (run_m8 or per_unit) and not _has_result(brain) and out.exists():
        print("   No plan was found for %g min within the limits. The existing solution file was NOT changed:" % H)
        print("  ", out)
        print("   (Use a longer horizon or longer limits; or delete that file first if you want it replaced by this result.)")
        return
    write_solution(out, params.name, brain)
    print("solution file written:", out)
    print("Reload simulator.html and load the file again; the Co-Pilot panel now shows this plant's results for %g min." % H)


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Solve a plant for the Co-Pilot: python Copilot/_make_brains.py Params-X.json  (writes solved/Params-X.solution.json). With no file name: rebuild the built-in brains.")
    ap.add_argument("file", nargs="?", help="Params file name, e.g. Params-LR16_reentrant.json (looked up in the usual folders)")
    ap.add_argument("--params", help="same as the file name argument")
    ap.add_argument("--key", help="name for the solved plant (default: file name)")
    ap.add_argument("--days", type=float, help="horizon in working days of 480 min; default: the file's own horizon (metadata copilotHorizonMin), else 1 day")
    ap.add_argument("--minutes", type=float, help="horizon in minutes")
    ap.add_argument("--exact-horizon", type=float, help="older option: same as --minutes")
    ap.add_argument("--force", action="store_true", help="solve again even if the solution file exists")
    ap.add_argument("--no-m8", action="store_true", help="skip M8 + cash-safe repair")
    ap.add_argument("--no-per-unit", action="store_true", help="skip the per-unit MILP")
    ap.add_argument("--m8-limit", type=float, default=300, help="M8 time cap in s (default 300)")
    ap.add_argument("--per-unit-limit", "--exact-time", dest="exact_time", type=float, default=900,
                    help="per-unit MILP time cap in s (default 900 = 15 min); past it the panel says not solved within the limit")
    a = ap.parse_args()
    target = a.file or a.params
    if target:
        convert_old_solved()
        params = resolve_params(target)
        out = SOLVED_DIR / (params.stem + ".solution.json")
        if out.exists() and not a.force and stored_has_route_result(out):
            _cmd = ["python Copilot/_make_brains.py", a.file or a.params]
            if a.days: _cmd.append("--days %g" % a.days)
            elif a.minutes or a.exact_horizon: _cmd.append("--minutes %g" % (a.minutes or a.exact_horizon))
            else: _cmd.append("--minutes <horizon in minutes>")
            _cmd.append("--m8-limit %g --per-unit-limit %g" % (a.m8_limit, a.exact_time))
            if a.no_m8: _cmd.append("--no-m8")
            if a.no_per_unit: _cmd.append("--no-per-unit")
            _cmd.append("--force")
            print("already solved:", out.name, "- nothing was changed. To solve it again and replace the file, run this from the project root:")
            print("   " + " ".join(_cmd))
            print("Then reload simulator.html and load", params.name)
            return
        if a.days:
            hz = a.days * 480.0
        elif a.minutes or a.exact_horizon:
            hz = a.minutes or a.exact_horizon
        else:
            md = json.load(open(params)).get("metadata", {})
            builtin = any(Path(pp).name == params.name for _k, pp, _h in PLANTS)
            # built-in plants keep their own horizon (the plant's weeks); other files default to 480 min unless they name one
            hz = float(md["copilotHorizonMin"]) if "copilotHorizonMin" in md else (None if builtin else 480.0)
        solve_new(params, a.key, hz, None, a.exact_time, run_m8=not a.no_m8, m8_time=a.m8_limit, per_unit=not a.no_per_unit)
        return
    out_sim = ROOT / "simulator" / "copilot"
    out_sim.mkdir(parents=True, exist_ok=True)
    brains = {}
    for key, path, H in PLANTS:
        brains[key] = build_brain(key, path, H)
    # study plant keeps its canonical JSON home (extended schema is a superset; old readers are safe)
    json.dump(brains["Params-390_G50at80"], open(ROOT / "Copilot" / "copilot_brain.json", "w"), indent=1)
    # built-in plants are solution files like every other plant; keep the stored per-unit / M8 parts of an existing file
    for key, b in brains.items():
        out = SOLVED_DIR / (Path(b["meta"]["params"]).stem + ".solution.json")
        if out.exists():
            try:
                old = json.loads(out.read_text()[out.read_text().index("COPILOT_SOLUTION_LOAD(") + 22:].rsplit(");", 1)[0])
                for k in ("exact", "m8_repair", "m8_short"):
                    if k in old:
                        b[k] = old[k]
            except Exception:
                pass
        write_solution(out, b["meta"]["params"], b)
    print("wrote", len(brains), "built-in solution files in", SOLVED_DIR, "and Copilot/copilot_brain.json")


if __name__ == "__main__":
    main()
