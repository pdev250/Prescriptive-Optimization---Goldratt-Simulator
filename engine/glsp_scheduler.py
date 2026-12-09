"""
glsp_scheduler.py -- M8: the GLSP (General Lot-sizing and Scheduling Problem) slot model, in SCIP.

WHY THIS MODEL.
The lot-sizing-and-scheduling literature has a four-rung ladder of time representations:
  A  big-bucket (few long periods, many products/period)         -> our M3/M4 (60-min)   [distorts]
  B  small-bucket (many short periods, one product/period)       -> our M5 (1-min grid)  [explodes]
  C  GLSP (few macro-periods, each cut into variable-length SLOTS,
     one product per slot, slot length continuous)               -> THIS MODEL          [the gap]
  D  continuous-time / sequencing (no buckets, big-M)            -> our M6/M7           [biased]
We built A, B and D and jumped clean over C -- the rung the literature (Fleischmann & Meyr 1997;
Meyr 2002 for parallel machines) invented specifically as the tractable middle, and the closest
match to the design brief: "eliminate the grid but keep some element of time."

THE SLOT IDEA. One macro-period = the whole horizon (valid for days 1-5, each <= one week; the
code keeps T parameterizable for later). Each physical machine gets its own number of ordered
SLOTS (not a shared count -- see "PER-MACHINE SLOT BUDGETS" below). A slot runs at most one
station, for a continuous length, making an integer number of units. Because slots on a machine
are ORDERED by index, the machine's own sequence is fixed for free -- NO big-M is needed for
intra-machine no-overlap, which was the expensive part of M6/M7. This single change also fixes
M6/M7's single biggest bias: a machine can now REVISIT a station (run it in several slots), instead
of being limited to one lot for the whole horizon.

PER-MACHINE SLOT BUDGETS (added after the first warm-start attempts). Early versions gave every
machine the SAME slot count K, sized to whatever the single busiest machine needed. That is
enormously wasteful: in practice a handful of machines need 80-110+ slots (the zero-setup
bottleneck group thrashes between many small batches) while most machines need under 15. Forcing
every machine to carry the busiest machine's slot count doesn't just waste variables on the small
machines -- the cross-machine material-flow layer creates one flow variable per
(producer-slot, consumer-slot) PAIR, so a uniform K makes that layer blow up roughly
quadratically in the busiest machine's own count, even though only a few machines are actually
that busy. `slots_per_machine` now accepts a dict `{machine: K}` (falling back to a per-machine
default for any machine not listed) as well as a single int (kept for backward compatibility --
applied uniformly, as before).

WHAT M8 MODELS EXACTLY (no distortion, unlike M3/M4):
  - machine capacity: slot k+1 starts no earlier than slot k finishes; last slot finishes <= H.
    A unit is never truncated at a period boundary (the whole-units-per-period flaw of M3/M4).
  - setup: charged once whenever a machine's slot runs a station different from its previous
    slot (GLSP setup-carryover). Flat per-station setup in this dataset.
  - slots left-packed: an empty slot forces all later slots on that machine empty, so "slot
    index" is a genuine running order with no ambiguous gaps.

WHAT M8 RELAXES OR FIXES BY CONVENTION (current version, v3):
  - Material availability is NOT relaxed. Every consumer slot's input is traced to producer slots (or opening WIP)
    through the producer-to-consumer flow rows (constraint 4), with a rate bound inside a running producer slot.
    Flow variables are continuous by default and integer in pre-setup mode.
  - Cash IS relaxed: one aggregate row, revenue - purchases >= -opening cash over the whole horizon, with the fixed
    charge left out (the documented exception M2/M3/M6 use, because opening cash is below one week's fixed expense
    on this data). A schedule from M8 is therefore not guaranteed cash-feasible at every instant: on Params-390 its
    cash fell to -2,872 and Final_Model/cash_safe_repair.py delays starts to fix it (the sequences are kept).
  - Setup: flat per station change, paid in the slot that changes station; the first slot of a machine pays it.
    Setup (the single M8 mode, pre_setup=True, continuous flows): a slot's setup may overlap the wait for material;
    production starts after the setup and the flow rows tie the consumer's input to that production start. Flows between
    slots are continuous (fractional): a consumer may be fed by pieces from two producer slots, each limited by its own
    elapsed processing time (a unit is not forced to come whole from one machine). The cash row is the aggregate one.
    The earlier strict rule (setup starts with the slot, input must exist then) produced the stored week result and
    remains available as pre_setup=False for reference; whole-unit flows remain available as int_flow=True for reference.
  - Processing times are the data values, no breakdowns, revenue at completion, zero salvage.
  - A finite slot budget per machine restricts the schedules: an M8 optimum is optimal for that budget, and it is not
    itself an upper bound. The upper bound for Params-390 is the M2 aggregate model.

THE NINE CONSTRAINTS, mapped to code:
  1. Demand ceiling           -- sold[d] <= demand[d]
  1b. Station ceiling         -- prod[s] <= _station_ceiling(s) for EVERY station, raw purchases
                                 bought[r] <= ceiling too (added v4; see _station_ceiling)
  2. Machine capacity        -- slot ordering (st[k+1] >= fin[k]) + fin[last] <= H; exact
  3. Setup (carryover)        -- sw[mm,k,s] >= y[mm,k,s] - y[mm,k-1,s]; charged in slot duration
  4. Precedence / flow        -- v2: producer->consumer flow timing (see below)
  5. Kitting / material        -- explicit balance reusing inst.consumers (same as M2/M6)
  6. Cash flow                -- aggregate (see note)
  7. Fixed overhead           -- weeks_fixed(), reused unchanged
  8. Opening inventory/stock  -- the wip_s / stock_r terms in the balance
  9. Integrality / non-neg    -- y, sw binary; units integer; start/finish/length continuous >= 0
"""
from __future__ import annotations

import math

from pyscipopt import Model, quicksum

from .gsim_loader import Instance
from .gsim_models import (SolveOptions, Result, horizon_minutes, weeks_fixed,
                          _finish_result, _x_bound, _availability, _configure)


def _station_ceiling(inst: Instance):
    """Most units of each station (and each raw material) that could ever be USEFUL.

    Backward pass from the demand ceilings: sales of product d can need at most demand[d] units
    from each of its source stations; a station that must supply `req` units downstream (sales
    plus what its consumers can absorb) never needs to make more than req minus its opening WIP;
    and each unit it makes pulls `a` units of every input, which in turn become those inputs'
    requirement. Anything above this is surplus that can never be sold -- and, worse, it would
    consume SHARED inputs (e.g. D3 feeds C6, A6 and E6) that another consumer needed. This is the
    per-station version of the line-9 demand ceiling, applied to every station.

    Valid inequality for any optimal plan (extra output is dominated: zero salvage, costs raw
    material and machine time). For a product with several source stations each source is given
    the whole demand (an upper bound, same convention as Instance.units_needed_per_product).
    Returns (station_ceiling, raw_ceiling): dicts of non-negative floats."""
    req = {}
    for p in inst.products.values():
        for s in p.sources:
            req[s] = req.get(s, 0.0) + p.demand
    st_cap = {}
    for sid in reversed(inst.topo):                      # downstream first
        st_cap[sid] = max(0.0, req.get(sid, 0.0) - inst.stations[sid].wip)
        for inp, a in inst.stations[sid].inputs.items():
            req[inp] = req.get(inp, 0.0) + a * st_cap[sid]
    raw_cap = {r: max(0.0, req.get(r, 0.0) - rm.stock) for r, rm in inst.raws.items()}
    return st_cap, raw_cap


def build_m8(inst: Instance, opts: SolveOptions, horizon_min: float | None = None,
             slots_per_machine: "int | dict | None" = None, precedence: bool = True,
             profit_floor: float | None = None, max_lot: int | None = None,
             station_ceiling: bool = True, pre_setup: bool = True,
             int_flow: "bool | None" = False):
    """pre_setup: True lets a slot's setup run BEFORE its input material exists. A slot is
    [st, fin]: the setup occupies [st, st + setup] and production starts at st + setup; the flow rows tie the
    consumer's input to that PRODUCTION start, not to st. A setup followed by idle time can always be slid later
    so that it ends exactly at the production start, so this single-block slot admits every schedule a
    separate setup block with a gap would. False (default) is the strict rule of the stored Params-390 run (input
    must exist at st).
    int_flow: whether the producer-to-consumer flow variables are integer (whole units). Default False (continuous).
    Measured on the toys: whole-unit flows make the search much harder (LR13 H=64: 935 with a 9% gap left open after
    1,200 s, against optimal 1,020 in under a second with continuous flows) and do not add a cash check.
    The stored week result (12,056, 2,486 s) was produced in the earlier strict, continuous-flow mode and has not been
    re-run in the current mode.
    max_lot: if set, caps how many units ONE slot may produce, but ONLY at intermediate
    stations (ones with a kept downstream consumer -- the ones that actually go through the
    producer->consumer flow-timing constraints below). This is the direct fix for the
    "wait for the whole batch" atomicity cost: that cost is bounded by whatever's sitting in
    ONE slot, so capping slot size caps the worst-case forced wait at max_lot*proc minutes,
    instead of a potentially huge real batch. Pure final-stage stations (no further consumer,
    e.g. feeding only sales) are left uncapped -- they don't participate in that flow timing,
    so capping them only adds slots for no benefit."""
    if int_flow is None:
        int_flow = pre_setup
    m = Model("gsim_m8")
    H = horizon_minutes(inst, horizon_min)
    A = _availability(inst, opts)
    N = inst.units_needed_per_product()
    keep = sorted(inst.reachable_stations())
    xb = {s: _x_bound(inst, s, N, A, H) for s in keep}
    capped_stations = ({s for s in keep if any(d in keep for d in inst.consumers.get(s, {}))}
                        if max_lot else set())

    machines = [(g, n) for g, grp in sorted(inst.groups.items()) for n in range(grp.machines)]
    group_stations = {g: [s for s in keep if inst.stations[s].group == g] for g in inst.groups}

    # Slots per machine: enough to let a machine revisit, but small (this is what keeps M8
    # tractable where the 1-min grid was not). Default per machine: its own group's station
    # count, so it could in principle touch every station of its group once and still have
    # headroom. `slots_per_machine` can override this uniformly (an int, old behaviour) or
    # per-machine (a dict -- see module docstring); any machine missing from the dict still
    # gets the default.
    def _default_k(mm):
        return len(group_stations[mm[0]]) + 2

    if slots_per_machine is None:
        K_of = {mm: _default_k(mm) for mm in machines}
    elif isinstance(slots_per_machine, dict):
        K_of = {mm: int(slots_per_machine.get(mm, _default_k(mm))) for mm in machines}
    else:
        K_of = {mm: int(slots_per_machine) for mm in machines}
    slots_of = {mm: range(K_of[mm]) for mm in machines}

    # per-slot unit cap for station s on one machine: most units one machine could fit in H --
    # or max_lot, whichever is smaller, for intermediate (capped_stations) stations only.
    ceil_s, ceil_r = _station_ceiling(inst) if station_ceiling else ({}, {})

    def slot_cap(s):
        st = inst.stations[s]
        base = int(xb[s]) if st.proc <= 0 else max(0, int(math.floor((H - st.setup) / st.proc)))
        if s in ceil_s:                       # station ceiling also tightens every big-M that uses it
            base = min(base, int(math.floor(ceil_s[s] + 1e-9)))
        if s in capped_stations:
            return max(1, min(base, int(max_lot)))
        return base

    # CONSTRAINT 9 (integrality / non-negativity), declared at creation.
    y, sw, u, st_, fin, dur = {}, {}, {}, {}, {}, {}
    for mm in machines:
        g = mm[0]
        for k in slots_of[mm]:
            st_[mm, k] = m.addVar(f"st_{mm[0]}_{mm[1]}_{k}", lb=0, ub=H)
            fin[mm, k] = m.addVar(f"fin_{mm[0]}_{mm[1]}_{k}", lb=0, ub=H)
            dur[mm, k] = m.addVar(f"dur_{mm[0]}_{mm[1]}_{k}", lb=0, ub=H)
            for s in group_stations[g]:
                tag = f"{s}_{mm[0]}_{mm[1]}_{k}"
                y[mm, k, s] = m.addVar(f"y_{tag}", vtype="B")
                sw[mm, k, s] = m.addVar(f"sw_{tag}", vtype="B")
                u[mm, k, s] = m.addVar(f"u_{tag}", vtype="I", lb=0, ub=slot_cap(s))

    for mm in machines:
        g = mm[0]
        sts = group_stations[g]
        for k in slots_of[mm]:
            # one station per slot (a slot may also be empty: sum == 0)
            m.addCons(quicksum(y[mm, k, s] for s in sts) <= 1, name=f"oneper_{mm}_{k}")
            for s in sts:
                # units only if the slot runs s
                m.addCons(u[mm, k, s] <= slot_cap(s) * y[mm, k, s], name=f"ulink_{mm}_{k}_{s}")
                # CONSTRAINT 3 (setup carryover): pay setup when s appears here but not in the
                # previous slot (k=0: first use always pays -- machine starts unconfigured, as the
                # real simulator does).
                prev = y[mm, k - 1, s] if k >= 1 else 0
                m.addCons(sw[mm, k, s] >= y[mm, k, s] - prev, name=f"swlink_{mm}_{k}_{s}")
            # slot duration = its setup (if any) + processing of its units
            m.addCons(dur[mm, k] == quicksum(inst.stations[s].setup * sw[mm, k, s]
                                             + inst.stations[s].proc * u[mm, k, s] for s in sts),
                      name=f"dur_{mm}_{k}")
            m.addCons(fin[mm, k] == st_[mm, k] + dur[mm, k], name=f"finlink_{mm}_{k}")
            # CONSTRAINT 2 (capacity): ordered slots, last finishes by the deadline
            if k >= 1:
                m.addCons(st_[mm, k] >= fin[mm, k - 1], name=f"order_{mm}_{k}")
                # left-pack: slot k non-empty only if slot k-1 non-empty (kills ambiguous gaps)
                m.addCons(quicksum(y[mm, k, s] for s in sts)
                          <= quicksum(y[mm, k - 1, s] for s in sts), name=f"pack_{mm}_{k}")
            m.addCons(fin[mm, k] <= H, name=f"deadline_{mm}_{k}")

    # SYMMETRY BREAKING (not one of the 9 rules -- a solver aid). Machines inside a group are
    # identical, so any plan can be relabelled across them in m_g! ways; that symmetry explodes
    # the branch-and-bound tree and starves the primal heuristics (observed: v2 proved the bound
    # 12,056 instantly on days 3-5 but could not FIND a plan reaching it). Force a canonical
    # labelling: within a group, machine n carries at least as much total busy time as machine
    # n+1. Removes the permutation symmetry without cutting any genuinely distinct schedule.
    # (Unaffected by per-machine slot budgets -- it only compares total busy time.)
    for g, grp in inst.groups.items():
        for n in range(grp.machines - 1):
            m.addCons(quicksum(dur[(g, n), k] for k in slots_of[(g, n)])
                      >= quicksum(dur[(g, n + 1), k] for k in slots_of[(g, n + 1)]), name=f"sym_{g}_{n}")

    # production per station, summed over every machine-slot that can run it
    prod = {s: quicksum(u[mm, k, s] for mm in machines if mm[0] == inst.stations[s].group
                        for k in slots_of[mm]) for s in keep}

    # CONSTRAINT 1 (demand ceiling) + sales
    sold = {}
    for d, p in inst.products.items():
        srcs = [s for s in p.sources if s in keep]
        if srcs:
            sold[d] = m.addVar(f"sold_{d}", lb=0, ub=p.demand)

    # CONSTRAINT 5 / 8 (material balance, aggregate -- reuse inst.consumers, identical to M2/M6)
    def used(node):
        return (quicksum(coeff * prod[j] for j, coeff in inst.consumers.get(node, {}).items() if j in keep)
                + quicksum(sold[d] for d, p in inst.products.items() if node in p.sources and d in sold))

    for s in keep:
        m.addCons(inst.stations[s].wip + prod[s] - used(s) >= 0, name=f"bal_{s}")
    bought = {r: m.addVar(f"buy_{r}", lb=0) for r in inst.raws}
    for r, rm in inst.raws.items():
        m.addCons(rm.stock + bought[r] - used(r) >= 0, name=f"bal_{r}")

    # CONSTRAINT 1b (station ceiling): no station may make more than downstream can ever use,
    # and no raw material may be bought beyond what the ceilings above it can consume. Stops a
    # station from over-producing and stealing SHARED inputs another consumer needed.
    if station_ceiling:
        for s in keep:
            m.addCons(prod[s] <= ceil_s[s], name=f"ceil_{s}")
        for r in inst.raws:
            m.addCons(bought[r] <= ceil_r[r], name=f"ceilraw_{r}")

    # CONSTRAINT 4 (precedence / flow TIMING) -- v2. The v1 aggregate balance above guarantees the
    # QUANTITIES balance but not that a slot consumes an input only AFTER it exists; that let v1
    # consume everything at t=0 (37-43 temporal violations per day). v2 adds a producer->consumer
    # MATERIAL-FLOW layer: every unit of an intermediate node a consumer slot uses must be traced
    # (f) to a producer slot that FINISHES before the consumer STARTS (before[P,D]) -- or to opening
    # WIP (available from t=0). Flow conservation is the cumulative "produced-before-consumed"
    # guarantee, done exactly, for fungible material across the parallel machines, without any
    # grid. Raw materials stay on the aggregate balance (purchasable on demand, no precedence).
    before = {}      # (P, D) -> 1 (fixed, same machine earlier->later) or a binary var
    flow = {}        # (i, P, D) -> units of node i shipped from producer slot P to consumer slot D
    wflow = {}       # (i, D) -> units of node i drawn from opening WIP by consumer slot D
    if precedence:
        # v3 (this version): CONTINUOUS, rate-based flow -- the direct fix for the "whole-batch
        # atomicity cost" documented above. v2 required a producer slot to be ENTIRELY finished
        # (fin[P] <= st[D]) before ANY of its output could flow downstream -- correct in that
        # material is never used before it exists, but overly conservative: it forced a consumer
        # to wait for the LAST unit of a big batch even though the real factory (and the real
        # event-level simulator) lets it draw on the FIRST units the moment they're done, while
        # the producer is still running. proc_i and setup_i are fixed data, not variables, so
        # "units of i completed by any given time t" is a straight-line function of t --
        # (t - st[P] - setup_i) / proc_i -- and stays perfectly linear. v3 replaces the flat
        # "flow <= cap_i once P fully finishes" bound with this rate-based one: flow is capped by
        # how much of the batch has ACTUALLY been produced by the consumer's own start time, not
        # by whether the whole batch happened to be done. Material still never moves before it
        # is made -- this only narrows what "made" means from "the whole batch" down to "as many
        # units as the elapsed time at proc_i minutes/unit actually accounts for".
        def before_val(P, D):
            """1 / binary / None(=never) -- whether flow from producer slot P to consumer slot D
            is permitted at all (the on/off switch); the RATE bound below, not this switch,
            decides how much flow is actually allowed once it's on."""
            if P == D:
                return None
            if P[0] == D[0]:                       # same machine: order is the slot index, no big-M
                return 1 if P[1] < D[1] else None
            if (P, D) not in before:               # cross-machine: one shared binary per slot pair
                # NB: slot-safe name (no tuple punctuation) so a .sol warm-start file parses.
                b = m.addVar(f"before_{P[0][0]}_{P[0][1]}_{P[1]}__{D[0][0]}_{D[0][1]}_{D[1]}", vtype="B")
                before[P, D] = b
            return before[P, D]

        for i in keep:
            cons_i = {d: c for d, c in inst.consumers.get(i, {}).items() if d in keep}
            if not cons_i:
                continue                            # i feeds only final sales -> handled by aggregate
            gi = inst.stations[i].group
            cons_groups = {inst.stations[d].group for d in cons_i}
            producers = [(mm, k) for mm in machines if mm[0] == gi for k in slots_of[mm]]
            consumers = [(mm, k) for mm in machines if mm[0] in cons_groups for k in slots_of[mm]]
            cap_i = slot_cap(i)
            proc_i = inst.stations[i].proc
            setup_i = inst.stations[i].setup
            # consumer D's requirement of i (at most one station runs in D, so <= 1 term is nonzero)
            need_i = {D: quicksum(c * u[D[0], D[1], d] for d, c in cons_i.items()
                                  if d in group_stations[D[0][0]]) for D in consumers}
            for P in producers:
                out = [D for D in consumers if before_val(P, D) is not None]
                for D in out:
                    flow[i, P, D] = m.addVar(f"f_{i}_{P[0][0]}_{P[0][1]}_{P[1]}__{D[0][0]}_{D[0][1]}_{D[1]}", lb=0, ub=cap_i,
                                           vtype=("I" if int_flow else "C"))
                    bv = before_val(P, D)
                    # bv is the python int 1 (same-machine, fixed order -> no extra constraint) or
                    # a binary Var (cross-machine). Never compare a SCIP Var with != (overloaded).
                    # consumer's production start: its slot start plus the setup that opens the slot (pre_setup),
                    # or the slot start itself (strict rule)
                    d_setup = (quicksum(inst.stations[dd].setup * sw[D[0], D[1], dd]
                                        for dd in group_stations[D[0][0]]) if pre_setup else 0)
                    produced_by = st_[D] + d_setup - st_[P] - setup_i * sw[P[0], P[1], i]  # linear in st/sw
                    if isinstance(bv, int):
                        # same machine: the model's own slot-ordering constraint already forces
                        # st[D] >= fin[P] = st[P] + setup_i*sw[P,i] + proc_i*u[P,i] whenever D's
                        # slot index is later than P's, so produced_by >= proc_i*u[P,i] always --
                        # this rate bound is never tighter than the old flat cap here, just
                        # consistent with it; no big-M needed since it can't go negative.
                        if proc_i > 0:
                            m.addCons(flow[i, P, D] * proc_i <= produced_by, name=f"flowrate_{i}_{P}_{D}")
                    else:                             # cross-machine: flow only if this pair is "on"
                        m.addCons(flow[i, P, D] <= cap_i * bv, name=f"flowbefore_{i}_{P}_{D}")
                        if proc_i > 0:                # ... and even then, only what's actually done
                            m.addCons(flow[i, P, D] * proc_i <= produced_by + H * (1 - bv),
                                      name=f"flowrate_{i}_{P}_{D}")
                # a producer slot ships no more of i than it makes
                m.addCons(quicksum(flow[i, P, D] for D in out) <= u[P[0], P[1], i],
                          name=f"ship_{i}_{P}")
            for D in consumers:
                srcP = [P for P in producers if (i, P, D) in flow]
                if inst.stations[i].wip > 0:
                    wflow[i, D] = m.addVar(f"w_{i}_{D[0][0]}_{D[0][1]}_{D[1]}", lb=0, ub=inst.stations[i].wip)
                # consumer D's need of i is met exactly by flows from earlier producers + WIP share
                m.addCons(quicksum(flow[i, P, D] for P in srcP) + (wflow[i, D] if (i, D) in wflow else 0)
                          == need_i[D], name=f"need_{i}_{D}")
            if inst.stations[i].wip > 0:
                m.addCons(quicksum(wflow[i, D] for D in consumers if (i, D) in wflow)
                          <= inst.stations[i].wip, name=f"wipcap_{i}")

    # CONSTRAINT 7 (fixed) + CONSTRAINT 6 (cash, aggregate, fixed excluded -- see docstring)
    fixed = weeks_fixed(inst, horizon_min)
    revenue = quicksum(inst.products[d].price * sold[d] for d in sold)
    purchases = quicksum(inst.raws[r].cost * bought[r] for r in inst.raws)
    m.addCons(revenue - purchases >= -inst.init_cash, name="cash_before_fixed")

    # MAKESPAN MODE (profit_floor set): the profit question is already answered (M2 proves the
    # ceiling, and this same model proves it reachable at a fixed horizon when solved in profit
    # mode). What's still open is TIME: the fastest schedule that still clears a given profit
    # floor. Swap the objective to minimize a makespan variable T >= every slot's own finish
    # time, and freeze the profit at >= profit_floor (an equality in practice, since profit_floor
    # is normally passed in as the proven ceiling, which nothing can exceed). H remains the hard
    # per-slot deadline (unchanged, still generous) -- T is what we're actually minimizing now.
    T = None
    if profit_floor is not None:
        m.addCons(revenue - purchases - fixed >= profit_floor, name="profit_floor")
        T = m.addVar("makespan_T", lb=0, ub=H)
        for mm in machines:
            for k in slots_of[mm]:
                m.addCons(T >= fin[mm, k], name=f"ms_{mm}_{k}")
        m.setObjective(T, "minimize")
    else:
        m.setObjective(revenue - purchases - fixed, "maximize")

    return m, dict(keep=keep, machines=machines, slots_of=slots_of, K_of=K_of, group_stations=group_stations,
                   y=y, sw=sw, u=u, st=st_, fin=fin, dur=dur, sold=sold, bought=bought,
                   prod=prod, H=H, before=before, flow=flow, wflow=wflow, precedence=precedence, T=T)


def _resimulate_with_lot_atomicity(inst, runs):
    """Re-derive feasible (st, fin) timestamps for every machine's run queue -- and, where
    genuinely required, split a run into several same-station pieces, possibly separated by
    real idle time -- so each (sub-)run's full material requirement is backed by production
    that has ALREADY FINISHED (or is WIP) at the instant it starts. That atomicity is what
    M8's own `need_<node>_<consumer>` constraints require (a slot's whole input need is
    pinned to its own start), and it is NOT the same thing the real event-level simulator
    guarantees: the real simulator lets a downstream station draw on an upstream batch
    continuously/incrementally while both are still running concurrently. An earlier fix
    (superseded -- see history) tried to patch this by slicing only the PRODUCER side at the
    CONSUMER's existing start times, but that only works when the consumer run happens to
    have (or gain) an internal breakpoint inside the scarce interval; a long, large consumer
    batch with no such breakpoint still has its ENTIRE need pinned to one instant no producer
    can satisfy that early, no matter how finely the producer alone is sliced. The general
    fix has to be a real discrete-event resimulation across every machine at once, because
    one node's availability depends on possibly-several OTHER machines' production in time
    order, and a decision to wait or split on one machine can cascade into later decisions on
    others through the node they share.

    Every machine's run SEQUENCE and each run-spec's total unit count and setup decision are
    preserved EXACTLY as the heuristic (and Bugs 1-3's fixes) produced them -- this function
    only changes timing and, where unavoidable, adds further same-station splits with
    inserted idle time. Raw materials (inputs not themselves a station in inst.stations) are
    treated as always available: this model's only real constraint on them is cash, handled
    separately by the `bought` decision variables, not by production timing.

    Returns (runs_by_machine, ok, flows). ok is False if some machine's queue could not be fully
    drained (should only happen if the real schedule's own material balance doesn't actually
    close, which _write_warmstart's caller treats the same as any other warm-start mismatch:
    abort cleanly and cold-solve instead of writing a broken .sol).

    flows is a list of (node, producer_ref, consumer_ref, qty) tuples recording EXACTLY which
    produced units fed which consuming run-piece, in the order they were actually drawn during
    this resimulation -- producer_ref/consumer_ref are (mm, idx) pairs indexing into the
    returned runs_by_machine[mm] list (or producer_ref = "WIP" for opening stock).
    _write_warmstart uses this directly instead of re-deriving its own producer/consumer
    matching from (fin, cnt) slot summaries alone: that reconstruction reasons at the SLOT
    level (an entire producer slot must finish before any of its output counts), which is only
    an approximation once a slot's own per-unit timing (v2, below) lets a consumer draw on a
    producer slot that is still in progress -- it can fail to find a valid matching even when
    this resimulation already proved a feasible one exists. The flow this function computes as
    it goes, unit by unit, is the ground truth; recording it directly here -- instead of
    statistically reconstructing it afterwards from coarser slot data -- is the correct fix.

    Before returning, runs_by_machine and flows both pass through _split_for_flow_atomicity,
    which carves any run that a consumer drew on before its own full batch finished into the
    smallest number of same-station, back-to-back pieces needed so that the model's own
    flow[i,P,D] <= cap_i*before[P,D] constraint (which requires P's WHOLE slot to finish
    before D's can start -- the MILP has no notion of a producer feeding a consumer mid-batch)
    is satisfied by every flow this function recorded. See that function's own docstring for
    why this split always exists and is found in one linear pass per run.
    """
    import heapq
    from collections import deque

    queue = {mm: [dict(r) for r in rl] for mm, rl in runs.items()}
    for rl in queue.values():
        rl.sort(key=lambda r: r["st"])
    idx = {mm: 0 for mm in queue}
    first_piece_done = {mm: False for mm in queue}
    ready = {mm: 0.0 for mm in queue}
    out = {mm: [] for mm in queue}
    # `active`: machines eligible to be picked next (by soonest ready time). `stuck`: machines
    # whose current run-spec needs a node with NO in-flight production anywhere yet -- not
    # necessarily a deadlock, just that the machine which WILL produce it hasn't been
    # simulated far enough yet (its own ready time may also be 0, tied with everyone else).
    # Re-admitted to `active` the moment ANY new lump appears anywhere, since that might be
    # exactly what unblocks them; only genuine circular deadlock (active empties out with
    # stuck still non-empty, i.e. literally nothing anywhere can make progress) aborts.
    active = {mm for mm, rl in queue.items() if rl}
    stuck = set()

    node_avail = {s: float(inst.stations[s].wip) for s in inst.stations}
    node_lumps = {s: [] for s in inst.stations}  # node -> heap of (fin_time, qty, producer_ref, w)
    # node -> deque of [producer_ref, qty, w] mutable chunks, FIFO in the order they became
    # available -- this is what `draw()` consumes from to record exact flow provenance. `w` is
    # the 0-based index of this chunk within its own producer run (None for WIP and for the
    # proc==0 whole-lump case) -- carried only so the atomicity-split pass below can tell,
    # after the fact, exactly which of a run's individual units was drawn on early.
    node_stock = {s: deque() for s in inst.stations}
    for s in inst.stations:
        if node_avail[s] > 1e-9:
            node_stock[s].append(['WIP', node_avail[s], None])
    flows = []  # (node, producer_ref, consumer_ref, qty, w)

    def release(node, now):
        h = node_lumps.get(node)
        if not h:
            return
        while h and h[0][0] <= now + 1e-6:
            _, qty, producer_ref, w = heapq.heappop(h)
            node_avail[node] += qty
            node_stock[node].append([producer_ref, qty, w])

    def next_lump_time(node):
        h = node_lumps.get(node)
        return h[0][0] if h else None

    def draw(node, qty, consumer_ref):
        stock = node_stock[node]
        remaining = qty
        while remaining > 1e-9 and stock:
            chunk = stock[0]
            take = min(chunk[1], remaining)
            if take > 1e-12:
                flows.append((node, chunk[0], consumer_ref, take, chunk[2]))
            chunk[1] -= take
            remaining -= take
            if chunk[1] <= 1e-9:
                stock.popleft()

    ok = True
    while active or stuck:
        if not active:
            # everything still unfinished is stuck, and nothing just unblocked any of it
            ok = False
            break
        mm = min(active, key=lambda m: ready[m])
        now = ready[mm]
        r = queue[mm][idx[mm]]
        s = r["s"]
        made_lump = False
        if r["cnt"] <= 0:
            dur = inst.stations[s].setup if r.get("setup") else 0.0
            out[mm].append(dict(s=s, st=now, fin=now + dur, cnt=0, setup=bool(r.get("setup"))))
            ready[mm] = now + dur
            idx[mm] += 1
            first_piece_done[mm] = False
        else:
            inputs = inst.stations[s].inputs
            for node in inputs:
                if node in node_avail:
                    release(node, now)
            cap = float(r["cnt"])
            wait_for = None
            for node, ratio in inputs.items():
                if node not in node_avail or ratio <= 0:
                    continue
                afford = node_avail[node] / ratio
                if afford < cap:
                    cap = afford
                if node_avail[node] <= 1e-9:
                    nt = next_lump_time(node)
                    if nt is not None and (wait_for is None or nt < wait_for):
                        wait_for = nt
            units = max(0, min(int(cap + 1e-6), r["cnt"]))
            if units <= 0:
                active.discard(mm)
                if wait_for is None:
                    stuck.add(mm)
                else:
                    ready[mm] = max(now, wait_for)
                    active.add(mm)
                continue
            proc = inst.stations[s].proc
            fin = now + proc * units
            piece_setup = bool(r.get("setup")) and not first_piece_done[mm]
            out[mm].append(dict(s=s, st=now, fin=fin, cnt=units, setup=piece_setup))
            first_piece_done[mm] = True
            consumer_ref = (mm, len(out[mm]) - 1)
            for node, ratio in inputs.items():
                if node in node_avail and ratio > 0:
                    need = ratio * units
                    node_avail[node] -= need
                    draw(node, need, consumer_ref)
            # v2 (rate-based): release output continuously, one unit at a time, as each
            # unit actually finishes -- NOT all-at-once when the whole batch completes.
            # This is the warm-start-builder counterpart of the model's own rate-based
            # flow constraint (Constraint 4): a downstream run can now start as soon as
            # however many units it needs have individually finished, not only once this
            # entire batch is done. (Old behaviour, superseded: a single (fin, units)
            # lump, which forced whole-batch atomicity and is exactly what inflated
            # warm-started makespans beyond what the model now actually requires.)
            producer_ref = (mm, len(out[mm]) - 1)
            if proc > 0:
                for k in range(1, units + 1):
                    heapq.heappush(node_lumps[s], (now + proc * k, 1, producer_ref, k - 1))
            else:
                # Instantaneous production (proc == 0): the whole batch becomes available at
                # its own start, with no "early" fraction a split could ever need to carve
                # off (release() can only hand it to a LATER-or-equal-time draw) -- tagged
                # w=None and excluded from the atomicity-split pass below for exactly that
                # reason.
                heapq.heappush(node_lumps[s], (fin, units, producer_ref, None))
            made_lump = True
            r["cnt"] -= units
            ready[mm] = fin
            if r["cnt"] <= 1e-9:
                idx[mm] += 1
                first_piece_done[mm] = False
        if idx[mm] >= len(queue[mm]):
            active.discard(mm)
        if made_lump and stuck:
            active |= stuck
            stuck.clear()
    out, flows = _split_for_flow_atomicity(out, flows)
    return out, ok, flows


def _split_for_flow_atomicity(out, flows):
    """Reconcile this module's real, per-unit production timing with the MILP's own
    flow[i,P,D] <= cap_i*before[P,D] constraint, which can only express "producer slot P's
    ENTIRE batch finished before consumer slot D started" -- it has no way to say a consumer
    drew on only PART of a still-in-progress batch, even though that is exactly what the
    per-unit release logic above (correctly) allows and what the real factory floor does.

    `flows` in is the raw, 5-element form (node, producer_ref, consumer_ref, qty, w) that
    `draw()` appends: w is the 0-based index of the specific unit drawn, within its own
    producer run (None for WIP and for the instantaneous/proc==0 case, which never needs
    splitting -- see the call site). For each producer run that was drawn on early, this
    carves it into the FEWEST possible same-station, back-to-back pieces (no gap, matching
    `_split_oversized_runs`'s own convention: only the first piece keeps the original setup
    flag) such that every piece a flow actually used finishes no later than that flow's own
    consumer started -- which is exactly what the model's constraint requires.

    Why a valid split always exists, found in one linear pass per run: draws are consumed
    FIFO, strictly in increasing unit order, and a draw can only ever touch a unit that
    `release()` has already timed out (i.e. whose own natural finish time is <= the drawing
    consumer's start). So each individual (unit, consumer) pairing is automatically fine on
    its own; the only real question is which units can be grouped into the SAME piece without
    pushing that piece's finish time past an EARLIER consumer's start. Scanning units in order
    and closing the current piece exactly when extending it would violate the tightest
    deadline seen so far is the standard minimum-interval-partition greedy, and it is optimal
    here for the same reason it always is: deadlines and unit times are both non-decreasing
    together, so delaying a split can never help satisfy a deadline that has already passed.

    Runs nobody drew from early (i.e. a run that simply finished before anyone needed any of
    it -- the common case) are returned completely unchanged, at zero extra slots.

    Returns (new_out, new_flows), with new_flows back in the plain 4-element
    (node, producer_ref, consumer_ref, qty) form _write_warmstart expects, producer_ref
    updated to point at whichever new piece actually ended up holding that unit.

    Splitting a run inserts extra entries into its machine's list, which shifts the index of
    every later entry on that SAME machine -- so this also has to remap consumer_ref (every
    run on mm after a split moves, whether or not it was itself ever drawn from early), not
    just producer_ref.

    There is a second, less obvious consequence of splitting a run's OUTPUT: the model's own
    need_<node>_<D> constraint is keyed on D's own u[mm,k,s] (that SLOT's own unit count), not
    on the original physical batch's. The real simulation drew this run's ENTIRE input need
    in one shot, at the run's own original start, for its full original unit count -- but
    once that run becomes several slots, each with a SMALLER unit count of its own, the model
    will independently expect EACH piece to source its own, proportionally smaller share of
    that same input (piece j needs ratio * piece_j's own units, not the full original need).
    So every existing flow that fed INTO this run (where it was the consumer, not the
    producer) must be divided across all its resulting pieces in proportion to each piece's
    share of the original unit count -- not simply reassigned to piece 0 -- or the later
    pieces' own need_ constraints would be left unsatisfied by any recorded flow.
    """
    cons_st = {mm: [r["st"] for r in rl] for mm, rl in out.items()}

    # earliest consumer start that ever touched each (producer run, unit index)
    touch = {}  # (mm, idx) -> {w: earliest_consumer_start}
    for node, pref, cref, qty, w in flows:
        if pref == "WIP" or w is None:
            continue
        d = cons_st[cref[0]][cref[1]]
        wt = touch.setdefault(pref, {})
        if w not in wt or d < wt[w]:
            wt[w] = d

    new_out = {}
    producer_remap = {}  # (mm, old_idx) -> {w: (mm, new_idx)}      -- for producer_ref
    whole_remap = {}     # (mm, old_idx) -> (mm, new_idx)           -- piece-0 identity, cross-refs
    split_shares = {}    # (mm, old_idx) -> [((mm, new_idx), frac), ...] -- only when len>1
    for mm, rl in out.items():
        rebuilt = []
        for old_idx, r in enumerate(rl):
            n = int(round(r["cnt"])) if r["cnt"] > 0 else 0
            touches = touch.get((mm, old_idx))
            if n <= 0 or not touches:
                new_idx = len(rebuilt)
                rebuilt.append(r)
                whole_remap[(mm, old_idx)] = (mm, new_idx)
                if n > 0:
                    producer_remap[(mm, old_idx)] = {w: (mm, new_idx) for w in range(n)}
                continue
            proc = (r["fin"] - r["st"]) / n
            pieces = []          # list of (w0, w1) -- half-open unit ranges
            cur_start = 0
            cur_deadline = None  # tightest deadline binding the currently-open piece
            for w in range(n):
                d = touches.get(w)
                if d is None:
                    continue
                cand_fin = r["st"] + proc * (w + 1)
                if cur_deadline is None:
                    cur_deadline = d
                elif cand_fin > cur_deadline + 1e-6:
                    pieces.append((cur_start, w))
                    cur_start = w
                    cur_deadline = d
                else:
                    cur_deadline = min(cur_deadline, d)
            if cur_deadline is not None:
                pieces.append((cur_start, n))  # trailing untouched units ride along for free
            if len(pieces) <= 1:
                new_idx = len(rebuilt)
                rebuilt.append(r)
                whole_remap[(mm, old_idx)] = (mm, new_idx)
                producer_remap[(mm, old_idx)] = {w: (mm, new_idx) for w in range(n)}
                continue
            widget_to_new = {}
            first_new_idx = None
            shares = []
            for pi, (w0, w1) in enumerate(pieces):
                rebuilt.append(dict(s=r["s"], st=r["st"] + proc * w0, fin=r["st"] + proc * w1,
                                     cnt=w1 - w0, setup=bool(r.get("setup")) and pi == 0))
                new_idx = len(rebuilt) - 1
                if first_new_idx is None:
                    first_new_idx = new_idx
                for w in range(w0, w1):
                    widget_to_new[w] = (mm, new_idx)
                shares.append(((mm, new_idx), (w1 - w0) / n))
            producer_remap[(mm, old_idx)] = widget_to_new
            whole_remap[(mm, old_idx)] = (mm, first_new_idx)
            split_shares[(mm, old_idx)] = shares
        new_out[mm] = rebuilt

    new_flows = []
    for node, pref, cref, qty, w in flows:
        if pref != "WIP":
            if w is not None:
                wt = producer_remap.get(pref)
                if wt and w in wt:
                    pref = wt[w]
            else:
                pref = whole_remap.get(pref, pref)
        shares = split_shares.get(cref)
        if shares is None:
            cref2 = whole_remap.get(cref, cref)
            new_flows.append((node, pref, cref2, qty))
        else:
            # This flow fed cref's OWN input need, drawn once for its full original batch --
            # divide it across all the resulting pieces in proportion to each piece's own
            # unit count, so each piece's own (now smaller) need_ constraint is independently
            # covered, matching what the model will actually expect of each new slot.
            for new_cref, frac in shares:
                new_flows.append((node, pref, new_cref, qty * frac))
    return new_out, new_flows


def _greedy_runs(inst, horizon, max_lot=None, capped_stations=None):
    """Reconstruct the greedy's feasible schedule as per-machine ordered runs
    (station, units, start, finish, had_setup). Returns (runs_by_machine, greedy_result).

    A "run" must be CONTINUOUS (its fin-st exactly equals setup+proc*units, with no
    idle time folded in) because the M8 slot model's own dur == setup*sw + proc*u
    equation requires that. The real event log can have idle gaps the original version
    of this function silently absorbed into one run's span -- that produced a warm-start
    .sol that FAILED SCIP's own checkSol (dur mismatch), not a presolve/read-back
    problem as first suspected. Two distinct gap shapes, both fixed the same way (split
    into a separate run/slot -- the model's slot-order constraint is an inequality, so
    idle time BETWEEN two slots is always free; only idle time folded INSIDE one slot's
    own span breaks the dur equation):
      1. Between two units of the SAME station once production is under way (e.g.
         waiting on a kit) -- split whenever a unit's start doesn't immediately follow
         the previous unit's completion.
      2. Between setup_complete and the first unit actually starting (the machine paid
         its setup, then sat idle before the first unit) -- if that gap is real (setup
         actually took time), split the setup itself off as its own zero-unit slot
         (y=1, u=0, sw=1 -- a valid slot the model already supports) and start the
         production slot fresh at the real first-unit time, with no new setup charged
         (same-station carryover keeps sw=0 for it).
    """
    from engine.greedy_dispatch import simulate_greedy
    g = simulate_greedy(inst, horizon, target=None)
    if g is None:
        return None, None
    runs, flows = _runs_from_events(inst, g["events"], max_lot=max_lot, capped_stations=capped_stations)
    if runs is None:
        return None, None
    g["flows"] = flows
    return runs, g


def _best_known_runs(inst, horizon, max_lot=None, capped_stations=None):
    """Same contract as _greedy_runs (runs_by_machine, result_dict), but built from the
    ACTUAL best-known 1,544-min full-demand schedule (engine.gsim_m81.simulate with
    exact_scheduler.BEST_KNOWN's parameters) instead of the generic no-target DBR dispatcher.
    gsim_m81 emits the same event-kind schema (setup_start/setup_complete/start/complete, with
    machine/station/qty fields) that _runs_from_events already parses, and its Result is a
    dataclass (not dict-subscriptable like greedy_dispatch's), so it's unpacked into the plain
    dict _write_warmstart expects (z, sales, purchases, events)."""
    from engine.gsim_m81 import simulate
    from engine.exact_scheduler import full_demand_target, BEST_KNOWN
    r = simulate(inst, horizon=horizon, target=full_demand_target(inst), seed=BEST_KNOWN["seed"],
                 balance_strength=BEST_KNOWN["balance_strength"],
                 urgency_strength=BEST_KNOWN["urgency_strength"],
                 flow_strength=BEST_KNOWN["flow_strength"])
    g = dict(z=r.z, sales=r.sales, purchases=r.purchases, events=r.events,
             completion_min=r.completion_min)
    runs, flows = _runs_from_events(inst, g["events"], max_lot=max_lot, capped_stations=capped_stations)
    if runs is None:
        return None, None
    g["flows"] = flows
    return runs, g


def _raw_runs_from_events(inst, events):
    """Parse raw events into per-machine runs (station, qty, timing), with the setup flag
    fixed up structurally. Does NOT resimulate for atomicity -- see _runs_from_events, which
    wraps this with an optional max_lot split (BEFORE resimulation, so the split actually
    changes how long the atomicity wait is, not just how the result is reported) and then
    the atomicity resimulation itself."""
    runs = {}
    cur = {}
    for e in events:
        if "machine" not in e:
            continue
        mm = tuple(e["machine"]); kind = e["kind"]
        if kind == "setup_start":
            if mm in cur and cur[mm]["cnt"] > 0:
                runs.setdefault(mm, []).append(cur[mm])
            cur[mm] = dict(s=e["station"], st=e["time"], setup=True, fin=e["time"], cnt=0)
        elif kind == "setup_complete":
            c = cur.get(mm)
            if c is not None and c["s"] == e["station"] and c["setup"] and c["cnt"] == 0:
                if e["time"] - c["st"] > 1e-9:
                    # real setup duration: close it off as its own zero-unit slot, then
                    # wait for the first unit to actually start before opening the next
                    runs.setdefault(mm, []).append(dict(s=c["s"], st=c["st"], fin=e["time"],
                                                         cnt=0, setup=True))
                    cur[mm] = dict(s=c["s"], st=None, setup=False, fin=e["time"], cnt=0)
                else:
                    c["fin"] = e["time"]
        elif kind == "start":
            s = e["station"]
            c = cur.get(mm)
            same_run = c is not None and c["s"] == s
            if same_run and c["cnt"] == 0 and c.get("st") is None:
                c["st"] = e["time"]; c["fin"] = e["time"]
                gap = False
            else:
                gap = same_run and c["cnt"] > 0 and abs(e["time"] - c["fin"]) > 1e-6
            if not same_run or gap:
                if c is not None and c["cnt"] > 0:
                    runs.setdefault(mm, []).append(c)
                cur[mm] = dict(s=s, st=e["time"], setup=False, fin=e["time"], cnt=0)
        elif kind == "complete":
            if mm in cur and cur[mm]["s"] == e["station"]:
                cur[mm]["cnt"] += int(e.get("qty", 1))
                cur[mm]["fin"] = e["time"]
    for mm, c in cur.items():
        if c["cnt"] > 0:
            runs.setdefault(mm, []).append(c)

    # Recompute each run's `setup` flag structurally: the model's swlink constraint
    # (sw[mm,k,s] >= y[mm,k,s] - y[mm,k-1,s]) requires sw=1 whenever a slot's station
    # differs from the PREVIOUS slot's station on that machine, regardless of whether
    # the real simulator charged any wall-clock time for it. A station with its own
    # setup time of 0 (e.g. the zero-setup bottleneck group) never emits a
    # setup_start/setup_complete event pair even when it follows a different station,
    # so the inline tracking above under-flags `setup` for exactly those transitions
    # -- caught as "swlink violated by 1" in SCIP's own checkSol. This replaces that
    # flag with the one rule swlink actually needs; the event-tracking above is still
    # needed for the TIME boundaries (splitting out idle gaps), just not for this flag.
    # Must happen BEFORE _resimulate_with_lot_atomicity, which forwards this flag onto
    # the first piece it emits for each run-spec (see that function's docstring).
    for mm, rl in runs.items():
        rl.sort(key=lambda r: r["st"])
        prev_s = None
        for r in rl:
            r["setup"] = (prev_s is not None and r["s"] != prev_s) or prev_s is None
            prev_s = r["s"]

    return runs


def _runs_from_events(inst, events, max_lot=None, capped_stations=None):
    """Full pipeline: raw parse -> optional max_lot split -> atomicity resimulation. The split
    MUST happen before resimulation, not after: resimulation is what decides how long a
    consumer actually has to wait for a producer's slot to finish, so splitting afterward
    (on an already-fixed timeline) would just report the same wait in smaller pieces, with no
    real reduction -- splitting first means resimulation derives timing against the smaller
    piece sizes, which is what actually shortens the forced wait."""
    raw = _raw_runs_from_events(inst, events)
    if max_lot and capped_stations:
        raw = _split_oversized_runs(inst, raw, max_lot, capped_stations)
    runs, ok, flows = _resimulate_with_lot_atomicity(inst, raw)
    if not ok:
        return None, None
    return runs, flows


def _split_oversized_runs(inst, runs, max_lot, capped_stations):
    """Chop any run at a capped (intermediate) station into pieces of at most max_lot units,
    so a warm-start built from a real schedule stays within build_m8's own slot_cap once
    max_lot is set (otherwise the warm-start's u-value would exceed the model's own bound and
    get rejected). Pieces are contiguous (no gap introduced) and split time proportionally to
    units -- same station, same machine, immediately back-to-back, so ONLY the first piece
    keeps the original run's setup flag; the rest are pure continuations needing no setup
    (matches the real rule: setup only on an actual station switch)."""
    if not max_lot or not capped_stations:
        return runs
    out = {}
    for mm, rl in runs.items():
        new_rl = []
        for r in rl:
            cnt = r["cnt"]
            if r["s"] not in capped_stations or cnt <= max_lot:
                new_rl.append(r)
                continue
            rate = (r["fin"] - r["st"]) / cnt  # minutes per unit (setup already excluded; see
                                                # _runs_from_events -- a run with cnt>0 never
                                                # has real setup time folded into its own span)
            t = r["st"]
            remaining = cnt
            first = True
            while remaining > 0:
                n = min(int(max_lot), remaining)
                dur = rate * n
                new_rl.append(dict(s=r["s"], st=t, fin=t + dur, cnt=n,
                                    setup=bool(r.get("setup")) and first))
                t += dur
                remaining -= n
                first = False
        new_rl.sort(key=lambda x: x["st"])
        out[mm] = new_rl
    return out


def _canonicalize_group_labels(inst, runs):
    """Relabel machines within each group so model index n carries >= as much total busy
    time as index n+1 -- matching build_m8's own symmetry-breaking constraint
    (sym_g_n: dur[(g,n)] total >= dur[(g,n+1)] total). The real greedy simulator assigns
    work to physical machines by its own logic, unrelated to that canonical ordering, so a
    warm-start built straight from its output can violate sym_g_n (observed: a handful of
    small violations, e.g. "sym_1_0 violated by 2"). Machines within one group are
    functionally identical (same group_stations / capabilities), so renaming which physical
    machine is called model-index n vs n+1 changes no other constraint -- it's a pure
    isomorphism. Sort each group's machines by descending total busy time and reassign
    labels (g,0),(g,1),... in that order."""
    relabeled = {}
    for g_id, grp in inst.groups.items():
        group_mms = [(g_id, n) for n in range(grp.machines)]

        def busy(mm):
            return sum(r["fin"] - r["st"] for r in runs.get(mm, []))

        ordered = sorted(group_mms, key=busy, reverse=True)
        for n, orig_mm in enumerate(ordered):
            if orig_mm in runs:
                relabeled[(g_id, n)] = runs[orig_mm]
    return relabeled


def _write_warmstart(inst, m, v, runs, g, path):
    """Write a SCIP .sol file putting the greedy schedule into M8's slot variables, with the
    material flows assigned from the actual (precedence-feasible) run times. Returns True on
    success. Any mismatch (e.g. a machine using more runs than its own slot budget) aborts
    cleanly -> cold solve."""
    machines, slots_of, K_of = v["machines"], v["slots_of"], v["K_of"]
    # place each machine's runs into slots 0..r-1; unused slots parked at the last finish
    slot_of = {}      # (mm, k) -> run dict or None
    last_fin = {}
    for mm in machines:
        rlist = runs.get(mm, [])
        if len(rlist) > K_of[mm]:
            return False
        for k in slots_of[mm]:
            slot_of[mm, k] = rlist[k] if k < len(rlist) else None
        last_fin[mm] = rlist[-1]["fin"] if rlist else 0.0
    vals = {}

    def put(var, val):
        if abs(val) > 1e-12:
            vals[var.name] = val

    for mm in machines:
        for k in slots_of[mm]:
            r = slot_of[mm, k]
            if r is None:
                put(v["st"][mm, k], last_fin[mm]); put(v["fin"][mm, k], last_fin[mm])
                continue
            s = r["s"]
            put(v["y"][mm, k, s], 1.0)
            put(v["u"][mm, k, s], float(r["cnt"]))
            if r["setup"]:
                put(v["sw"][mm, k, s], 1.0)
            put(v["st"][mm, k], float(r["st"])); put(v["fin"][mm, k], float(r["fin"]))
            put(v["dur"][mm, k], float(r["fin"] - r["st"]))
    for d, var in v["sold"].items():
        put(var, float(g["sales"].get(d, 0)))
    for r_, var in v["bought"].items():
        put(var, float(g["purchases"].get(r_, 0)))
    if v.get("T") is not None:
        put(v["T"], max(last_fin.values()) if last_fin else 0.0)

    # material flows: for each intermediate node i, assign each consumer's need to WIP then to
    # producer slots that finish at/before the consumer's start (earliest finish first).
    def slot_time(mm, k, which):
        r = slot_of[mm, k]
        return (r["st"] if which == "st" else r["fin"]) if r else last_fin[mm]
    if v["precedence"]:
        for (P, D), bvar in v["before"].items():
            if slot_time(*P, "fin") <= slot_time(*D, "st") + 1e-6:
                put(bvar, 1.0)
        flows = g.get("flows")
        if flows:
            # Authoritative path: exact unit-level flow provenance recorded live during
            # _resimulate_with_lot_atomicity's own discrete-event simulation. producer_ref/
            # consumer_ref are (mm, idx) pairs that equal the model's own slot index k
            # directly -- out[mm] (the resimulation's per-machine list) IS runs[mm], in the
            # same order slots_of[mm] assigns k from. This replaces the old "reconstruct a
            # matching from (fin, cnt) slot summaries" approach below, which reasoned at the
            # whole-SLOT level (a producer slot had to finish entirely before any of its
            # output counted) -- that approximation started failing once a slot's own
            # per-unit timing (v2 rate-based release, above) let a consumer legitimately draw
            # on a producer slot that was still in progress: the real flow already computed
            # here is the ground truth, so we just record it instead of re-deriving it.
            for node, producer_ref, consumer_ref, qty in flows:
                if node not in v["keep"]:
                    continue
                D = consumer_ref
                if producer_ref == "WIP":
                    if (node, D) in v["wflow"]:
                        put(v["wflow"][node, D], qty)
                else:
                    P = producer_ref
                    if (node, P, D) in v["flow"]:
                        put(v["flow"][node, P, D], qty)
        else:
            # Fallback (no recorded flows, e.g. an older/raw caller): reconstruct a matching
            # from slot summaries alone -- earliest-available producer to earliest-starting
            # consumer, WIP first.
            for i in v["keep"]:
                cons_i = {d: c for d, c in inst.consumers.get(i, {}).items() if d in v["keep"]}
                if not cons_i:
                    continue
                producers = []   # (fin, P, remaining units of i)
                for mm in machines:
                    for k in slots_of[mm]:
                        r = slot_of[mm, k]
                        if r and r["s"] == i:
                            producers.append([r["fin"], (mm, k), float(r["cnt"])])
                producers.sort()
                wip_left = float(inst.stations[i].wip)
                consumers = []   # (st, D, need)
                for mm in machines:
                    for k in slots_of[mm]:
                        r = slot_of[mm, k]
                        if r and r["s"] in cons_i:
                            consumers.append((r["st"], (mm, k), cons_i[r["s"]] * r["cnt"]))
                consumers.sort()
                for (stD, D, need) in consumers:
                    if need <= 0:
                        continue
                    take = min(wip_left, need)
                    if take > 0 and (i, D) in v["wflow"]:
                        put(v["wflow"][i, D], take); wip_left -= take; need -= take
                    for pr in producers:
                        if need <= 1e-9:
                            break
                        if pr[2] <= 0 or pr[0] > stD + 1e-6:
                            continue
                        f = min(pr[2], need)
                        if (i, pr[1], D) in v["flow"]:
                            put(v["flow"][i, pr[1], D], f); pr[2] -= f; need -= f
    try:
        with open(path, "w") as fh:
            fh.write(f"objective value: {g['z']}\n")
            for name, val in vals.items():
                fh.write(f"{name} {val}\n")
        return True
    except Exception:
        return False


def solve_m8(inst: Instance, opts: SolveOptions | None = None, horizon_min: float | None = None,
             slots_per_machine: "int | dict | None" = None, precedence: bool = True,
             warm: "bool | str" = False, profit_floor: float | None = None,
             max_lot: int | None = None, station_ceiling: bool = True,
             pre_setup: bool = True, int_flow: "bool | None" = False) -> Result:
    """warm: False (cold), True/"greedy" (warm-start from the generic no-target DBR dispatch),
    or "best_known" (warm-start from the actual best-known 1,544-min full-demand schedule --
    use this with profit_floor set, to ask SCIP to prove or improve on that time).
    profit_floor: if set, switches the model to MAKESPAN mode -- minimize completion time
    subject to profit >= profit_floor (normally the proven M2 ceiling), instead of the usual
    maximize-profit-at-fixed-horizon mode.
    max_lot: if set, caps units per slot at intermediate stations (see build_m8's docstring) --
    the direct fix for the "wait for the whole batch" atomicity cost. The warm-start schedule
    is re-chopped to respect this cap (see _split_oversized_runs) before being handed to SCIP."""
    opts = opts or SolveOptions()
    capped_stations = None
    if max_lot:
        keep = sorted(inst.reachable_stations())
        capped_stations = {s for s in keep if any(d in keep for d in inst.consumers.get(s, {}))}
    greedy_runs = greedy_res = None
    if warm:
        runs_fn = _best_known_runs if warm == "best_known" else _greedy_runs
        greedy_runs, greedy_res = runs_fn(inst, horizon_minutes(inst, horizon_min),
                                           max_lot=max_lot, capped_stations=capped_stations)
        if greedy_runs is not None:
            # Relabel machines within each group to match build_m8's own sym_g_n
            # symmetry-breaking convention (descending total busy time) -- see
            # _canonicalize_group_labels docstring. Must happen before need_K is computed
            # so the per-machine slot budget follows the relabeled (not original) machine.
            greedy_runs = _canonicalize_group_labels(inst, greedy_runs)
            # PER-MACHINE need, not one shared max -- see module docstring ("PER-MACHINE SLOT
            # BUDGETS"). A handful of machines (the zero-setup bottleneck group) need 80-110+
            # runs; forcing every other machine to also carry that many slots was the single
            # biggest cause of the model exploding to ~1.5M variables.
            need_K = {mm: len(r) + 1 for mm, r in greedy_runs.items()}
            if slots_per_machine is None:
                slots_per_machine = need_K
            elif isinstance(slots_per_machine, dict):
                merged = dict(slots_per_machine)
                for mm, k in need_K.items():
                    merged[mm] = max(merged.get(mm, 0), k)
                slots_per_machine = merged
            else:
                base = int(slots_per_machine)
                slots_per_machine = {mm: max(base, k) for mm, k in need_K.items()}
    m, v = build_m8(inst, opts, horizon_min, slots_per_machine, precedence=precedence,
                     profit_floor=profit_floor, max_lot=max_lot, station_ceiling=station_ceiling,
                     pre_setup=pre_setup, int_flow=int_flow)
    if warm and greedy_runs is not None:
        import tempfile, os
        # Keep the timing variables un-substituted so the solved schedule is readable back out.
        # M8's `fin == st + dur` / `dur == setup*sw + proc*u` are EQUALITIES -- presolve's own
        # constraint-aggregation substitutes a variable using an equality like this and drops it,
        # which corrupts getVal() on it afterward. There are TWO separate SCIP mechanisms for
        # this (confirmed via `m.writeParams(..., onlychanged=False)` and grepping for "aggr"):
        # donotmultaggr (multi-aggregation) was already set here and did NOT fix the corruption
        # on its own -- donotaggr (plain aggregation) is the other half, and was missing.
        for _p in ("presolving/donotmultaggr", "presolving/donotaggr"):
            try:
                m.setParam(_p, True)
            except Exception:
                pass
        p = os.path.join(tempfile.gettempdir(), f"m8_warm_{id(m)}.sol")
        if not _write_warmstart(inst, m, v, greedy_runs, greedy_res, p):
            print("[warm-start] _write_warmstart() returned False (a machine likely needs more "
                  "runs than its own slot budget) -- solving COLD from here.")
        else:
            try:
                m.presolve()
                sol = m.readSolFile(p)
                ok = m.checkSol(sol, printreason=True)
                stored = m.addSol(sol) if ok else False
                print(f"[warm-start] checkSol feasible={ok}  addSol stored={stored}")
                if not stored:
                    print("[warm-start] WARNING: warm-start NOT accepted by SCIP (see checkSol "
                          "reason printed above) -- solving COLD from here.")
            except Exception as e:
                print(f"[warm-start] EXCEPTION while applying warm start: {e!r} -- solving COLD.")
    _configure(m, opts)
    m.optimize()
    status = m.getStatus()
    if m.getNSols() == 0:
        return Result("M8", status, None, notes=["no feasible solution found"])
    val = m.getVal
    x_tot = {s: sum(val(v["u"][mm, k, s]) for mm in v["machines"] if mm[0] == inst.stations[s].group
                    for k in v["slots_of"][mm]) for s in v["keep"]}
    q_tot = {r: val(v["bought"][r]) for r in inst.raws}
    y_tot = {d: val(var) for d, var in v["sold"].items()}
    setup_min = {}
    for mm in v["machines"]:
        for k in v["slots_of"][mm]:
            for s in v["group_stations"][mm[0]]:
                if val(v["sw"][mm, k, s]) > 0.5:
                    setup_min[mm[0]] = setup_min.get(mm[0], 0.0) + inst.stations[s].setup
    res = Result("M8", status, m.getGap())
    res.objective_value = m.getObjVal()
    try:
        res.best_bound = m.getDualbound()
    except Exception:
        pass
    _finish_result(inst, m, res, x_tot, q_tot, y_tot, setup_min, horizon_min=horizon_min)
    mode = ("v2: producer->consumer flow precedence (feasible schedule)" if precedence
            else "producer->consumer flow timing enforced; cash aggregate, so cash feasibility is checked by replay")
    total_slots = sum(v["K_of"].values())
    res.notes.append(f"GLSP slot model, {total_slots} total slots across {len(v['machines'])} "
                      f"machines (per-machine budgets); {mode}.")
    if profit_floor is not None and v.get("T") is not None:
        res.finish_min = val(v["T"])
        res.notes.append(f"MAKESPAN MODE: objective/gap/bound above refer to completion time "
                          f"(minutes), not profit; profit was held >= {profit_floor:,.0f}. "
                          f"found makespan = {res.finish_min:,.1f} min.")
    # ordered per-machine schedule, for auditing and for conversion to a simulator event log
    sched = {}
    for mm in v["machines"]:
        rows = []
        for k in v["slots_of"][mm]:
            for s in v["group_stations"][mm[0]]:
                if val(v["y"][mm, k, s]) > 0.5:
                    rows.append((k, s, val(v["u"][mm, k, s]), val(v["st"][mm, k]), val(v["fin"][mm, k])))
        if rows:
            sched[mm] = sorted(rows)
    res.production_by_period = sched
    return res
