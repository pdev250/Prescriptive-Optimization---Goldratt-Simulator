"""
exact_scheduler.py -- the real-timing achievability engine.

WHY THIS FILE EXISTS
---------------------
The earlier version of this project answered "can we fill 100% of demand by
time T?" using a model that chops time into one fixed-size global bucket
(e.g. every 48-60 minutes counts as "one step," for every station). That's a
bad fit here: your stations run anywhere from 1 to 42 minutes per unit, and
parts are 5 levels deep in the bill of materials. Forcing everything onto one
global clock-tick added artificial waiting that doesn't exist on the real
factory floor -- about 240 minutes of it, just from the BOM depth (5 levels x
a ~48 min bucket), before any real constraint even bites.

This file replaces that global-bucket approach for the achievability
question. It wraps a discrete-event scheduler (gsim_m81.py) that uses each
station's ACTUAL time -- 1 minute, 42 minutes, whatever it really is -- and
lets a finished part become usable by the next step the instant it's done,
with no artificial delay.

WHAT IT PROVES, AND WHAT IT DOESN'T
-------------------------------------
This is a heuristic dispatcher, not an exact solver. Every schedule it
produces is REAL and VALIDATED (machine-by-machine, minute-by-minute, via
m81_validate.py) -- so every time it reports is a genuine, achievable upper
bound. It does not mathematically PROVE that time is the smallest possible;
proving that is a much harder search (see README/project notes). What it
gives you instead: a found-and-checked schedule, far better than either the
old grid model or the original manual benchmark, at a fraction of the
compute cost of trying to prove optimality.

BEST_KNOWN below was found by trying several hundred random priority
orderings (different "which job goes next" tie-breaks) and keeping the best
one that still sold every unit of demand -- then independently replaying
that exact schedule through the event-level validator to confirm it breaks
no rule (no machine double-booked, every kit complete before a unit starts,
cash never negative, totals reconcile). The search itself ran on your own
machine, not in the cloud.

NOTE (this copy): moved into the engine/ package so factory_optimizer.py's
`from engine.exact_scheduler import ...` resolves, and so it uses the FIXED
(engine/) gsim_m81.py / m81_validate.py -- the versions with the setup-skip
validator blind spot closed -- rather than the stale root-level copies.
"""
from __future__ import annotations

from .gsim_m81 import simulate
from .m81_validate import validate as _validate_schedule

# Found via a 1,500-trial search (4 priority-weight configurations x several
# hundred random seeds each) run on the user's own machine, then independently
# validated event-by-event. No machine breakdowns are included here -- same
# "machines never fail" basis as every other number in this project; that is
# the agreed next stage, not an omission.
BEST_KNOWN = dict(
    time_min=1544.0,
    seed=154,
    balance_strength=3.0,
    urgency_strength=5.0,
    flow_strength=0.5,
    search_trials=1500,
)


def full_demand_target(inst) -> dict:
    return {d: p.demand for d, p in inst.products.items()}


def full_demand_result(inst, horizon_min: float | None = None):
    """Return the validated, real-timing schedule that sells 100% of demand.
    Raises if it somehow fails validation -- a safety net, not expected behavior."""
    H = max(horizon_min or 0.0, BEST_KNOWN["time_min"])
    r = simulate(
        inst, horizon=H, target=full_demand_target(inst), seed=BEST_KNOWN["seed"],
        balance_strength=BEST_KNOWN["balance_strength"],
        urgency_strength=BEST_KNOWN["urgency_strength"],
        flow_strength=BEST_KNOWN["flow_strength"],
    )
    report = _validate_schedule(inst, r)
    if not report["ok"]:
        raise RuntimeError(f"cached best-known schedule failed validation: {report['issues']}")
    return r


def group_load(inst, result, horizon_min: float) -> dict:
    """Machine-group utilization for a schedule produced by this engine, in the same
    {group_index: {"run_min", "setup_min", "capacity_min"}} shape the other models use,
    so the same reporting code in factory_optimizer.py works for either kind of plan."""
    run_min = {g: 0.0 for g in inst.groups}
    for sid, units in result.production.items():
        st = inst.stations.get(sid)
        if st is not None:
            run_min[st.group] = run_min.get(st.group, 0.0) + units * st.proc
    setup_min = {g: 0.0 for g in inst.groups}
    for e in result.events:
        if e.get("kind") == "setup_start" and e.get("machine"):
            g = e["machine"][0]
            setup_min[g] = setup_min.get(g, 0.0) + e.get("duration", 0.0)
    return {
        g: dict(run_min=run_min.get(g, 0.0), setup_min=setup_min.get(g, 0.0),
                capacity_min=grp.machines * horizon_min)
        for g, grp in inst.groups.items()
    }


def search_min_time(inst, seeds=range(500), configs=None, horizon_cap: float = 1700.0,
                     verbose: bool = True):
    """Re-run the search (more seeds, more configs, more time) to try to beat
    BEST_KNOWN. Returns (time_min, seed, config, Result) for the fastest
    full-demand schedule found, independently validated -- or None if nothing
    in this search beat the horizon_cap. Cheap per trial (a fraction of a
    second), so this is meant to be run generously, including on your own
    machine rather than in the cloud."""
    configs = configs or [
        dict(balance_strength=2.0, urgency_strength=5.0, flow_strength=1.0),
        dict(balance_strength=2.5, urgency_strength=4.0, flow_strength=0.0),
        dict(balance_strength=1.5, urgency_strength=6.0, flow_strength=2.0),
        dict(balance_strength=3.0, urgency_strength=5.0, flow_strength=0.5),
    ]
    target = full_demand_target(inst)
    best = None
    for cfg in configs:
        for seed in seeds:
            r = simulate(inst, horizon=horizon_cap, target=target, seed=seed, **cfg)
            if r is None:
                continue
            full = all(r.sales.get(d, 0) >= p.demand - 1e-6 for d, p in inst.products.items())
            if not full:
                continue
            if best is not None and r.completion_min >= best[0]:
                continue
            report = _validate_schedule(inst, r)
            if report["ok"]:
                best = (r.completion_min, seed, cfg, r)
                if verbose:
                    print(f"  new best: {r.completion_min:.0f} min (seed {seed}, {cfg})")
    return best
