"""Stage 2 of the pipeline: SEQUENCE PROVIDERS.

The pipeline is deliberately modular here. A provider's whole contract is:
    input : the instance, horizon, and the drum's pinned quantities Q[station]
    output: {machine_name: [station, station, ...]}  -- ordered job lists, one entry per unit
Everything downstream (the executor, the certificate, the ledger) treats every provider identically,
so swapping one for another changes provenance and wall-clock time, never the architecture.

Providers in this file:
  seq_from_m8   -- adapter over the Phase-1 M8 result JSON. A BORROWED sequence: it exists only because
                   a 41-minute slot MILP was run earlier. Allowed as a stub; the ledger must say so.
  seq_greedy    -- the self-contained constructive dispatcher (no MILP, no M8): whenever a machine goes
                   idle it picks, among stations of its group with remaining quantity, available inputs,
                   affordable raw cost and a completion inside the horizon, the one closest to revenue
                   (smallest downstream tail T), preferring the station it is already set up for.
                   Runs in well under a second on the full plant.
  seq_from_perunit -- adapter over a solved per-unit MILP (the per-unit methodology): extracts each
                   machine's route from the solved arc variables. Exact on the toys; full-390 remains
                   the open per-unit scaling question and is flagged, not hidden.
"""
import heapq
import json


def seq_from_m8(json_path):
    d = json.load(open(json_path))
    queues = {}
    for mach, slots in d["production_by_period"].items():
        q = []
        for slot in sorted(slots, key=lambda x: (x[3], x[0])):
            q += [slot[1]] * round(slot[2])
        if q:
            queues[f"m8:{mach}"] = q
    return queues


def seq_greedy(inst, H, Q, T, quota=None, rule="balance", tail_aware=False):
    """Constructive dispatch. Q: units to make per station (from the drum). T: downstream tail times.
    quota: units sellable per source station (from the drum) -- completions beyond it stay as inputs.
    rule: 'balance' keeps every station at the same fraction of its pinned quantity (the rope -- what
    the full plant needs); 'finish' sticks to the current setup and drives each chain to revenue
    (what tight short-horizon maps need). The pipeline runs BOTH and keeps the better execution."""
    quota = quota or {}
    sold = {}
    cost_of = {s: sum(c * inst.raws[r].cost for r, c in inst.stations[s].inputs.items() if r in inst.raws)
               for s in inst.stations}
    price_of = {s: inst.products[d].price for d, p in inst.products.items() for s in p.sources}
    remaining = {s: int(q) for s, q in Q.items() if q > 0}
    by_group = {}
    for s in remaining:
        by_group.setdefault(inst.stations[s].group, []).append(s)
    machines = [(g, i) for g in by_group for i in range(inst.groups[g].machines)]
    gload = {g: sum(inst.stations[s].proc * remaining[s] for s in ss) / inst.groups[g].machines
             for g, ss in by_group.items()}
    drum_group = max(gload, key=gload.get)
    avail = {s: float(inst.stations[s].wip) for s in inst.stations}
    need = {s: {i: c for i, c in inst.stations[s].inputs.items() if i in inst.stations} for s in inst.stations}
    cash = inst.init_cash
    mach_free = {m: 0.0 for m in machines}
    mach_last = {m: None for m in machines}
    queues = {m: [] for m in machines}
    evts, seq, t = [], 0, 0.0

    Q0 = {s: max(1, int(q)) for s, q in Q.items() if q > 0}

    def pick(m):
        # THE ROPE: dispatch by line balance. Always advance the feasible station FURTHEST BEHIND its
        # pinned quantity (in 10% bands), so raw release stays tied to what downstream converts into
        # sales -- never a flood of unmatched parts. Within a band, prefer the station closest to
        # revenue (smallest tail T, pulls cash forward), then the one needing no changeover.
        g = m[0]
        best = None
        for s in by_group.get(g, []):
            if remaining.get(s, 0) <= 0:
                continue
            if any(avail[i] < c for i, c in need[s].items()):
                continue
            c = cost_of.get(s, 0.0)
            if cash < c - 1e-9:
                continue
            setup = inst.stations[s].setup if mach_last[m] != s else 0.0
            tail = T.get(s, 0.0) if tail_aware else 0.0   # tail_aware: must also be able to REACH a sale by H
            if t + setup + inst.stations[s].proc + tail > H + 1e-9:
                continue                               # would overrun: paying raw for nothing
            frac_done = (Q0[s] - remaining[s]) / Q0[s]
            if rule == "balance":
                key = (int(frac_done * 10), T.get(s, 0.0), 0 if setup == 0 else 1)
            elif rule == "batch":    # coarse bands -> long same-station runs, few changeovers (makespan)
                key = (int(frac_done * 2), 0 if setup == 0 else 1, T.get(s, 0.0))
            elif rule == "drum":     # hybrid: big batches on the heaviest-loaded (drum) group only,
                band = 2 if g == drum_group else 10     # fine-grained balanced flow everywhere else
                key = (int(frac_done * band), 0 if setup == 0 else 1, T.get(s, 0.0))
            elif rule == "sticky":   # never change over while the current station has feasible work
                key = (0 if setup == 0 else 1, int(frac_done * 10), T.get(s, 0.0))
            else:  # 'finish'
                key = (0 if setup == 0 else 1, T.get(s, 0.0), -remaining[s])
            if best is None or key < best[0]:
                best = (key, s)
        return best[1] if best else None

    def try_starts():
        nonlocal cash, seq
        prog = True
        while prog:
            prog = False
            for m in machines:
                if mach_free[m] > t:
                    continue
                s = pick(m)
                if s is None:
                    continue
                for i, cc in need[s].items():
                    avail[i] -= cc
                cash -= cost_of.get(s, 0.0)
                setup = inst.stations[s].setup if mach_last[m] != s else 0.0
                fin = t + setup + inst.stations[s].proc
                mach_last[m] = s
                mach_free[m] = fin
                remaining[s] -= 1
                queues[m].append(s)
                seq += 1
                heapq.heappush(evts, (fin, seq, s))
                prog = True

    try_starts()
    while evts:
        t, _, s = heapq.heappop(evts)
        if s in price_of and sold.get(s, 0) < quota.get(s, 0):
            cash += price_of[s]            # sold the instant it completes; never enters inventory
            sold[s] = sold.get(s, 0) + 1
        else:
            avail[s] += 1                  # kept as input for downstream stations
        try_starts()
    return {f"g{m[0]}-{m[1]}": q for m, q in queues.items() if q}


def solve_perunit(inst, H, time_limit=600.0, fixed_override=None):
    """Run the per-unit MILP (unit_model.build_unit_model) and package it as a provider:
    returns its machine routes, its own sell choices, its objective, and whether optimality was PROVEN
    within the time limit. The pipeline then replays the routes through the shared executor, so the
    per-unit model is judged by the exact same validator as greedy and m8."""
    from pyscipopt import SCIP_PARAMSETTING
    from unit_model import build_unit_model, extract_and_verify
    m, d = build_unit_model(inst, H, fixed_override=fixed_override)
    m.setHeuristics(SCIP_PARAMSETTING.AGGRESSIVE)
    for v in d["a"].values():
        m.chgVarBranchPriority(v, 100)
    m.setParam("limits/time", time_limit)
    m.setParam("limits/gap", 0.0)
    m.hideOutput()
    m.optimize()
    if m.getNSols() == 0:
        return dict(ok=False, status=m.getStatus(), bound=m.getDualbound())
    check = extract_and_verify(m, d)
    quota = {}
    for (i, qi, dd), v in d["sv"].items():
        if round(m.getVal(v)) == 1:
            quota[i] = quota.get(i, 0) + 1
    return dict(ok=True, obj=m.getObjVal(), bound=m.getDualbound(), status=m.getStatus(),
                proven=m.getStatus() == "optimal", queues=seq_from_perunit(m, d), quota=quota,
                check_pass=not check["problems"], nvars=len(m.getVars()))


def seq_from_perunit(m, d):
    """Extract per-machine routes from a SOLVED per-unit model (build_unit_model's (m, data))."""
    queues, n_route = {}, {}
    for (g, mi, v), var in d["xs"].items():
        if m.getVal(var) > 0.5:
            route, cur = [v], v
            moved = True
            while moved:
                moved = False
                for (gg, mm, u, w), a in d["x"].items():
                    if (gg, mm) == (g, mi) and u == cur and m.getVal(a) > 0.5:
                        route.append(w)
                        cur = w
                        moved = True
                        break
            k = n_route.get(g, 0)                                  # pooled arcs: mi is always 0, so number routes per group
            queues[f"pu:g{g}-{k}"] = [s for (s, j) in route]
            n_route[g] = k + 1
    return queues
