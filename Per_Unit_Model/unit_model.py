"""
unit_model.py -- NON-time-indexed, per-unit formulation (the Phase-3 approach).

No clock grid and no per-machine slot budget. Every physical unit of every station output is an
object with its own continuous start time. The only size inputs are DATA-DERIVED unit counts
(demand explosion, station ceiling, a lead/tail-time capacity bound), never a heuristic guess.

OBJECTS
  unit (s, j)  = j-th production unit of station s.  a[s,j] in {0,1} says it exists (first
                 units first); S[s,j] >= 0 is its continuous START time; it completes at
                 Z = S + proc_s.  Opening WIP units are pre-existing, available at time 0.
  Same-node units are interchangeable, so they are ordered: S[s,j] <= S[s,j+1] (symmetry break).

MACHINES AS VEHICLES (stations = customers, setup = travel time)
  For every machine group g and machine m: arc binaries x[m,u,v] (v runs immediately after u on
  machine m), plus start/end arcs. A machine's first use pays the station's setup; consecutive
  units of the SAME station pay none (idle time is never charged a setup).
  x[m,u,v]=1  =>  S_v >= S_u + proc_u + setup(u,v).  Time strictly increases along any route, so
  no subtour-elimination constraints are needed.

MATERIAL (flow, not paths)
  r[i,q,c,k] = 1 : supply unit q of node i is consumed by consumer unit (c,k). Each consumer unit
  needs `coef` units of every input; each supply unit is used at most once; and
  r=1 => Z_q <= S_(c,k).  Supply units are production units plus opening WIP. Units of a node that
  feeds several consumers (e.g. D3 -> C6, A6, E6) are routed by the optimiser.
  Raw material is bought when the unit that consumes it STARTS (just-in-time is dominant for cash;
  zero lead time, paid on purchase).

CASH (time-resolved, not aggregate)
  Cash only falls at purchases and only rises at sales. For every purchase event e that exists:
    init + sum(revenue of sales completed <= S_e) - sum(cost of purchases made <= S_e) >= 0
  (a sale completing at the same instant counts first). Plus a final aggregate check including
  the fixed expense charged at the end of the horizon. Zero salvage: only units SOLD by H earn.

Valid bounds used to size the model (all derived from the instance): station ceiling (demand
explosion netted for WIP), lead time L (earliest start), tail time T (time still needed after a
unit completes), per-machine capacity inside [L, H-T].
"""
from __future__ import annotations

import math
import time

from pyscipopt import Model, quicksum

from engine.glsp_scheduler import _station_ceiling
from engine.gsim_loader import Instance
from engine.gsim_models import weeks_fixed

EPS = 1e-6
DELTA = 1e-3   # strict-order margin used by the cash purchase-ordering indicators


# ------------------------------------------------------------------------------ sizing
def unit_bounds(inst: Instance, H: float):
    keep = inst.reachable_stations()
    stations = [s for s in inst.topo if s in keep]
    ceil_s, _ = _station_ceiling(inst)
    sources = {s for p in inst.products.values() for s in p.sources}
    L, T = {}, {}
    for s in stations:                                       # upstream first
        st = inst.stations[s]
        # Earliest start of the FIRST unit of s (a valid lower bound on every unit's start, since S is
        # time-ordered). An input that already has enough opening WIP for one unit of s imposes NO lead,
        # because the first unit can consume that WIP at time 0. Without this, opening WIP (94 units in
        # Params-390) gets an inflated lead and the hard constraint S[s,j] >= L[s]*a would FORBID valid
        # early starts -- a correctness bug on any instance that carries WIP.
        lead_terms = [0.0]
        for i, coef in st.inputs.items():
            if i in inst.stations:
                lead_terms.append(0.0 if inst.stations[i].wip >= coef else L[i] + inst.stations[i].proc)
        L[s] = max(lead_terms)
    for s in reversed(stations):                             # downstream first
        if s in sources:
            T[s] = 0.0
        else:
            T[s] = min(inst.stations[c].proc + T[c]
                       for c in inst.consumers.get(s, {}) if c in keep)
    U = {}
    for s in stations:
        st = inst.stations[s]
        mach = inst.groups[st.group].machines
        window = H - L[s] - T[s]
        cb = mach * max(0, math.floor(window / st.proc + 1e-9))
        U[s] = int(min(cb, math.floor(ceil_s[s] + 1e-9)))
    for _ in range(3):
        for s in stations:                                   # cannot out-produce the inputs
            for i, a in inst.stations[s].inputs.items():
                if i in inst.stations and i in keep:
                    U[s] = min(U[s], int(math.floor((U[i] + inst.stations[i].wip) / a + 1e-9)))
        for s in reversed(stations):                         # cannot out-produce what is absorbed
            cons = sum(coef * U[c] for c, coef in inst.consumers.get(s, {}).items() if c in keep)
            dem = sum(p.demand for p in inst.products.values() if s in p.sources)
            U[s] = min(U[s], int(cons + dem))
    return stations, U, L, T


# ------------------------------------------------------------------------------ model
def build_unit_model(inst: Instance, H: float, slack: int = 0, fixed_override: float | None = None,
                     pooled: bool = True, mcut: bool = True, prune_arcs: bool = False,
                     mat_ready: bool = True, tight_m: bool = True, fix_cash: bool = False):
    """slack: add this many extra units to every station's bound (audit that the bounds do not cut off the optimum).
    fixed_override: replace the inherited fixed-expense rule (one full week per started week) with this amount.
    pooled: True (default) = ONE arc set per machine group with at most M route starts (identical machines are
    interchangeable, so a per-machine copy of every arc is pure symmetry; in-degree = out-degree = a[v] and acyclicity
    (time strictly increases along an arc) make the arcs decompose into at most M machine routes -- same feasible
    schedules, ~M times fewer arc variables). False = the original per-machine arc copies (kept for A/B validation).
    prune_arcs: False (default, unchanged behaviour) = create x[u,v] for every candidate pair, as before. True =
    valid arc elimination -- skip creating x[u,v] when u's earliest possible finish (+ setup) already exceeds v's
    latest possible start, using the same L/T/H data bounds already used to size S[u], S[v]. Such an arc could never
    be 1 in ANY feasible schedule, so dropping it removes no feasible or optimal solution -- it is exact, not a
    relaxation. Opt-in and independent of pooled/mcut; validate against the LR suite before trusting on anything new."""
    assert all(rm.stock == 0 for rm in inst.raws.values()), "opening raw stock not supported yet"
    stations, U, L, T = unit_bounds(inst, H)
    if slack:
        U = {s: u + slack for s, u in U.items()}
    assert all(inst.stations[s].proc > 0 for s in stations), "zero-processing stations not supported"
    keep = set(stations)
    m = Model("unit_model")
    a, S = {}, {}
    if tight_m and not mat_ready:
        raise ValueError("tight_m derives its big-M from the material-ready variable bounds; it requires mat_ready=True")
    if mat_ready and not mcut:
        raise ValueError("mat_ready builds on the machine-capacity chain (mcut=True)")

    # ------------------------------------------------------------------ earliest-start bounds (CORE, since v6)
    # ready[s,j] is a lower bound on S[s,j] that holds in EVERY feasible schedule in which unit (s,j) exists:
    #   (i)   lead time L[s]                              (first unit needs its inputs' lead)
    #   (ii)  machine-capacity chain: S[s,j] >= S[s,j-Mg] + proc   (mcut; Mg = machines in s's group)
    #   (iii) initial setup: the first unit of s on any machine pays setup_s (group setup), and S[s,j] >= S[s,0]
    #   (iv)  material: units (s,0..j) consume coef*(j+1) units of input i; opening WIP covers at most wip_i of them, so at
    #         least n = coef*(j+1)-wip_i PRODUCTION units of i exist and (nested existence) one of them has index >= n-1; it
    #         completes no earlier than ready[i,n-1]+proc_i and must complete before the LAST of the consumers starts, i.e.
    #         before S[s,j] (consumers are time ordered). This is a COUNTING argument (max index of n distinct units >= n-1),
    #         so it holds whatever the routing of i's units between consumers/sales is, and for any coef.
    ready = {}
    for s_ in stations:
        Mg_ = inst.groups[inst.stations[s_].group].machines
        proc_ = inst.stations[s_].proc
        for j in range(U[s_]):
            ready[s_, j] = L[s_] + (j // Mg_) * proc_ if mcut else L[s_]
    if mat_ready:
        for s_ in stations:                                   # topological order: inputs' ready is final
            st_ = inst.stations[s_]
            for j in range(U[s_]):
                best = max(ready[s_, j], st_.setup)
                for i_, coef_ in st_.inputs.items():
                    if i_ not in inst.stations or i_ not in keep:
                        continue                                  # raw material: no production lead
                    m_ = coef_ * (j + 1) - int(round(inst.stations[i_].wip)) - 1
                    if m_ < 0:
                        continue                                  # opening WIP alone covers it
                    if m_ >= U[i_]:
                        m_ = U[i_] - 1                            # supply short: weaker but still valid
                        if m_ < 0:
                            continue
                    best = max(best, ready[i_, m_] + inst.stations[i_].proc)
                ready[s_, j] = best

    # ---- unit variables. With mat_ready the lower bound is a plain VARIABLE bound (unconditional).
    # Soundness of an unconditional bound (Lemma "dummy extension"): in a schedule where unit (s,j) does not exist, give its
    # (otherwise free) S the value ub_s. This satisfies every remaining constraint: the time-ordering S[j]>=S[j-1] (inactive
    # units have the highest indices), every arc/material/cash constraint (they are all relaxed when the unit is inactive,
    # provided their big-M is computed from the variable bounds, see below), and ready <= ub_s. If ready > ub_s the unit can
    # never exist: a is fixed to 0. Hence no feasible schedule of the reference formulation is lost.
    lbS, ubS = {}, {}
    for s in stations:
        st = inst.stations[s]
        for j in range(U[s]):
            ub_ = max(0.0, H - T[s] - st.proc)
            ubS[s, j] = ub_
            a[s, j] = m.addVar(f"a_{s}_{j}", vtype="B")
            if mat_ready:
                lb_ = min(ready[s, j], ub_)
                if ready[s, j] > ub_ + EPS:
                    m.chgVarUb(a[s, j], 0.0)                      # unit can never exist
            else:
                lb_ = 0.0
            lbS[s, j] = lb_
            S[s, j] = m.addVar(f"S_{s}_{j}", lb=lb_, ub=ub_)
            if not mat_ready:
                m.addCons(S[s, j] >= L[s] * a[s, j])              # reference: conditional lead-time bound
            if j > 0:
                m.addCons(a[s, j] <= a[s, j - 1])                 # first units first
                m.addCons(S[s, j] >= S[s, j - 1])                 # interchangeable -> time-ordered

    def Zexpr(s, j):
        return S[s, j] + inst.stations[s].proc

    # big-M for  "lhs >= rhs  unless switch"  =  rhs - (smallest value lhs can take over the variable box).
    # tight_m: computed from the actual variable bounds (valid by construction, see lemma). Otherwise the plain H.
    def Mbox(rhs_minus_minlhs):
        return max(0.0, rhs_minus_minlhs) if tight_m else H
    def lo(w): return lbS[w]
    def hi(w): return ubS[w]
    def procof(w): return inst.stations[w[0]].proc

    # ---- valid cut: with M machines in the station's group, among any M+1 units of one station two share a machine, so
    # unit j cannot start before unit j-M has finished.
    if mcut:
        for s_ in stations:
            Mg = inst.groups[inst.stations[s_].group].machines
            p_ = inst.stations[s_].proc
            for j in range(Mg, U[s_]):
                Mm = Mbox(hi((s_, j - Mg)) + p_ - lo((s_, j)))        # S[j] >= S[j-M]+p  unless a[j]=0
                if Mm > 0:
                    m.addCons(S[s_, j] >= S[s_, j - Mg] + p_ - Mm * (1 - a[s_, j]))
                # Mm == 0: the inequality already holds on the whole variable box -> redundant, not created

    def _est(w): return lo(w)
    def _lst(w): return hi(w)

    # ---- supply lists: opening WIP (available at 0) then production units
    supply = {}
    for s in stations:
        lst = [dict(ex=1, wip=True, key=None) for _ in range(int(round(inst.stations[s].wip)))]
        lst += [dict(ex=a[s, j], wip=False, key=(s, j)) for j in range(U[s])]
        supply[s] = lst

    # ---- material routing r[i,q,c,k] and sales sv[i,q,d]
    # A node with exactly ONE consuming station and no direct sales needs no routing choice: both its
    # supply units and the consumer units are time-ordered, so matching the k-th consumer unit with the
    # next `coef` supply units in order is WLOG (exchange argument / Hall condition for sorted
    # matching). Only nodes that feed SEVERAL consumers (or are also sold) get routing binaries.
    sources = {s for p in inst.products.values() for s in p.sources}
    ordered = {i for i in stations
               if i not in sources and len([c for c in inst.consumers.get(i, {}) if c in keep]) == 1}
    r, sv = {}, {}
    # data-derived, unconditional upper bound on S[c,*] -- identical to each S[c,k] variable's own ub
    # (see its addVar call above), same bound already used for machine-arc pruning. Flat across k (not
    # position-tightened) for the same soundness reason given there: existence is not monotonic upward.
    latest_start = {c: max(0.0, H - T[c] - inst.stations[c].proc) for c in stations}
    for i in stations:
        if i in ordered:
            continue
        for qi, q in enumerate(supply[i]):
            # position-tightened earliest-ready time for THIS supply unit (0 for opening WIP, which is
            # available at time 0 by definition; the same `ready` bound used for machine-arc pruning
            # otherwise). Valid for the same reason given there (existence nested downward).
            q_ready = 0.0 if q["wip"] else ready[q["key"]] + inst.stations[q["key"][0]].proc
            use = []
            for c, coef in inst.consumers.get(i, {}).items():
                if c not in keep:
                    continue
                if prune_arcs and q_ready > latest_start[c] + EPS:
                    # this supply unit cannot be ready before ANY unit of c could possibly start (flat
                    # bound, so this is all-or-nothing per (q, c) -- exact, not a relaxation, same proof
                    # as the machine-arc version: such an r[i,qi,c,k] could never be 1 in any feasible
                    # schedule for any k, so skipping all of them removes no feasible/optimal solution.
                    continue
                for k in range(U[c]):
                    v = m.addVar(f"r_{i}_{qi}_{c}_{k}", vtype="B")
                    r[i, qi, c, k] = v
                    use.append(v)
                    if not q["wip"]:
                        m.addCons(Zexpr(*q["key"]) - S[c, k] <= Mbox(hi(q["key"]) + procof(q["key"]) - lo((c, k))) * (1 - v))   # produced before consumed
            for d, p in inst.products.items():
                if i in p.sources:
                    v = m.addVar(f"sv_{i}_{qi}_{d}", vtype="B")
                    sv[i, qi, d] = v
                    use.append(v)
            if use:
                m.addCons(quicksum(use) <= q["ex"])                        # each unit used at most once
    for c in stations:
        for k in range(U[c]):
            for i, coef in inst.stations[c].inputs.items():
                if i not in keep:
                    continue
                if i in ordered:                                  # ordered matching: units k*coef .. k*coef+coef-1
                    for t in range(coef):
                        idx = k * coef + t
                        if idx >= len(supply[i]):
                            m.addCons(a[c, k] == 0)               # not enough supply units exist
                            continue
                        q = supply[i][idx]
                        if not q["wip"]:
                            m.addCons(a[c, k] <= q["ex"])
                            m.addCons(Zexpr(*q["key"]) - S[c, k] <= Mbox(hi(q["key"]) + procof(q["key"]) - lo((c, k))) * (1 - a[c, k]))
                else:
                    # qi range guarded: prune_arcs may have skipped creating r[i,qi,c,*] for some qi
                    # (an all-or-nothing-per-(q,c) elimination, see build_unit_model docstring); summing
                    # only over qi that actually have a variable for this c is correct either way, since
                    # a pruned qi could never have been able to supply c at all (any k).
                    m.addCons(quicksum(r[i, qi, c, k] for qi in range(len(supply[i])) if (i, qi, c, k) in r)
                              == coef * a[c, k])
    for d, p in inst.products.items():
        m.addCons(quicksum(v for (i, qi, dd), v in sv.items() if dd == d) <= p.demand)   # demand ceiling
    # ---- machines as vehicles: arcs per machine
    x, xs, xt = {}, {}, {}
    ops_of_group = {}
    for s in stations:
        for j in range(U[s]):
            ops_of_group.setdefault(inst.stations[s].group, []).append((s, j))
    load = {}
    for g, ops in ops_of_group.items():
        M = inst.groups[g].machines
        copies = [0] if pooled else list(range(M))      # pooled: a single arc set (key mi = 0)
        for mi in copies:
            for v in ops:
                xs[g, mi, v] = m.addVar(f"xs_{g}_{mi}_{v[0]}_{v[1]}", vtype="B")
                xt[g, mi, v] = m.addVar(f"xt_{g}_{mi}_{v[0]}_{v[1]}", vtype="B")
                setup_v = inst.stations[v[0]].setup
                if setup_v > 0:
                    Mx = Mbox(setup_v - lo(v))                                  # = 0 when ready already includes the setup
                    if Mx > 0:
                        m.addCons(S[v] >= setup_v - Mx * (1 - xs[g, mi, v]))     # first use pays its setup
            for u in ops:
                for v in ops:
                    if u == v:
                        continue
                    if u[0] == v[0] and u[1] > v[1]:
                        continue                                              # same station: index order
                    setup = 0.0 if u[0] == v[0] else inst.stations[v[0]].setup  # idle/same-station = no setup
                    if prune_arcs:
                        # valid arc elimination (exact, not a relaxation): u's earliest possible finish plus
                        # any setup, versus v's latest possible start, both already-derived data bounds (the
                        # same L[u[0]] and the same H - T[v[0]] - proc[v[0]] used as S[v]'s own upper bound).
                        # If u can never be ready before v's own window closes, x[u,v] can never be 1 in any
                        # feasible schedule -- skip creating it instead of letting branch-and-bound discover
                        # that later.
                        earliest_ready = ready[u] + inst.stations[u[0]].proc + setup
                        latest_v_start = max(0.0, H - T[v[0]] - inst.stations[v[0]].proc)
                        if earliest_ready > latest_v_start + EPS:
                            continue
                    xv = m.addVar(f"x_{g}_{mi}_{u[0]}_{u[1]}_{v[0]}_{v[1]}", vtype="B")
                    x[g, mi, u, v] = xv
                    Marc = max(0.0, _lst(u) + inst.stations[u[0]].proc + setup - _est(v)) if tight_m else H
                    m.addCons(S[v] - S[u] - inst.stations[u[0]].proc - setup >= -Marc * (1 - xv))
            if pooled:
                m.addCons(quicksum(xs[g, 0, v] for v in ops) <= M)            # at most M machine routes
            else:
                m.addCons(quicksum(xs[g, mi, v] for v in ops) <= 1)
                for v in ops:                                                 # flow conservation per machine
                    m.addCons(xs[g, mi, v] + quicksum(x[g, mi, u, v] for u in ops if (g, mi, u, v) in x)
                              == xt[g, mi, v] + quicksum(x[g, mi, v, w] for w in ops if (g, mi, v, w) in x))
        for v in ops:                                                         # every existing unit on exactly one route
            m.addCons(quicksum(xs[g, mi, v] + quicksum(x[g, mi, u, v] for u in ops if (g, mi, u, v) in x)
                               for mi in copies) == a[v])
            m.addCons(quicksum(xt[g, mi, v] + quicksum(x[g, mi, v, w] for w in ops if (g, mi, v, w) in x)
                               for mi in copies) == a[v])
        if not pooled:
            for mi in range(M):                                               # identical machines: busy-time order
                load[g, mi] = quicksum(inst.stations[v[0]].proc *
                                       (xs[g, mi, v] + quicksum(x[g, mi, u, v] for u in ops if (g, mi, u, v) in x))
                                       for v in ops)
            for mi in range(M - 1):
                m.addCons(load[g, mi] >= load[g, mi + 1])

    # ---- purchases (just-in-time at the start of the consuming unit) and cash
    cost_of = {}
    for s in stations:
        c_ = sum(coef * inst.raws[rn].cost for rn, coef in inst.stations[s].inputs.items() if rn in inst.raws)
        if c_ > 0:
            cost_of[s] = c_
    P = [(s, j) for s in cost_of for j in range(U[s])]
    purchases = quicksum(cost_of[s] * a[s, j] for (s, j) in P)
    sales = [(inst.products[d].price, v, (i, qi)) for (i, qi, d), v in sv.items()]
    revenue = quicksum(price * v for price, v, _ in sales)
    fixed = weeks_fixed(inst, H) if fixed_override is None else float(fixed_override)
    # Big-M for the "constraint is vacuous when the purchase does not exist" switch. The smallest the
    # cash LHS can be is init - (every possible purchase), with no revenue, so Mc only needs to cover
    # that shortfall. init + sum(cost*U) (the old value) is far looser and slows the LP relaxation.
    total_purchase = sum(cost_of[s] * U[s] for s in cost_of)
    Mc = max(0.0, total_purchase - inst.init_cash)
    # valid capacity cut per machine group: all processing inside the group fits in the machines'
    # time window [earliest lead, latest finish]. Links unit counts across stations that share machines.
    for g, ops in ops_of_group.items():
        sts = {v[0] for v in ops}
        t1 = min(L[s] for s in sts)
        t2 = max(H - T[s] for s in sts)
        m.addCons(quicksum(inst.stations[v[0]].proc * a[v] for v in ops)
                  <= inst.groups[g].machines * max(0.0, t2 - t1))
    cash_can_bind = inst.init_cash < total_purchase - 1e-9
    y, z = {}, {}
    for ei, e in enumerate(P if cash_can_bind else []):          # opening cash covers every possible buy -> no events
        terms_rev, terms_buy = [], []
        for si, (price, v, (i, qi)) in enumerate(sales):
            q = supply[i][qi]
            if tight_m and not q["wip"] and lo(q["key"]) + procof(q["key"]) > hi(e) + EPS:
                continue        # sale completes strictly after S_e in EVERY schedule: its indicator is always 0 (dropped)
            yv = m.addVar(f"y_{si}_{ei}", vtype="B")
            y[si, ei] = yv
            m.addCons(yv <= v)                                                # only a sale that really happens
            if not q["wip"]:
                Msale = Mbox(hi(q["key"]) + procof(q["key"]) - lo(e))
                m.addCons(Zexpr(*q["key"]) - S[e] <= Msale * (1 - yv))            # counts only if completed <= S_e
            terms_rev.append(price * yv)
        cost_possible = 0.0
        for pi, p in enumerate(P):
            # M for  S[p]-S[e] + M*z + M*(1-a[p]) >= DELTA : relaxing either switch must make it hold on the whole box
            Mz = Mbox(DELTA - (lo(p) - hi(e)))
            if tight_m and Mz <= 0:
                continue        # p starts at least DELTA after S_e in EVERY schedule: never counted, z=0 (dropped)
            zv = m.addVar(f"z_{pi}_{ei}", vtype="B")
            z[pi, ei] = zv
            if fix_cash and p[0] == e[0] and p[1] < e[1]:
                m.chgVarLb(zv, 1.0)                                           # same station, earlier index: S[p] <= S[e] always
            else:
                m.addCons(S[p] - S[e] + Mz * zv + Mz * (1 - a[p]) >= DELTA)   # purchase made <= S_e is counted
            terms_buy.append(cost_of[p[0]] * zv)
            cost_possible += cost_of[p[0]]
        Mce = max(0.0, cost_possible - inst.init_cash) if tight_m else Mc  # LHS can only fall to init - (all counted buys)
        m.addCons(inst.init_cash + quicksum(terms_rev) - quicksum(terms_buy) >= -Mce * (1 - a[e]),
                  name=f"cash_{ei}")
    m.addCons(inst.init_cash + revenue - purchases - fixed >= 0, name="cash_final")

    profit_expr = revenue - purchases - fixed
    m.setObjective(profit_expr, "maximize")
    data = dict(profit_expr=profit_expr, inst=inst, H=H, stations=stations, U=U, L=L, T=T, a=a, S=S, supply=supply, r=r, sv=sv,
                x=x, xs=xs, xt=xt, ops_of_group=ops_of_group, P=P, cost_of=cost_of, fixed=fixed,
                ordered=ordered, cash_can_bind=cash_can_bind, pooled=pooled, prune_arcs=prune_arcs, mat_ready=mat_ready, tight_m=tight_m, fix_cash=fix_cash,
                fixed_rule="override" if fixed_override is not None else "inherited: one full week's fixed expense per started week")
    return m, data


# ------------------------------------------------------------------------------ lexicographic stage objectives
def stage_objective_exprs(m, d):
    """Linear expressions for the secondary / tertiary objectives, added on top of an already built model.

    SECONDARY  setup_total = sum over machine routes of the setup durations paid: the initial setup of every route start
               (xs) plus the setup of every arc between two DIFFERENT stations (x). Setup is a group property, so this is
               the number of (initial + switching) setups weighted by their group's setup time.

    TERTIARY   wip_time = time-integral over [0,H] of the total inventory of intermediate units (units*minutes),
               INCLUDING units still in stock at the horizon (closing inventory is held for H - completion).
               For a node i every supply unit q is held from its completion Z_q until it leaves:
                 consumed by a unit of station c -> leaves at S[c,k] (ALL coef inputs of that unit leave together),
                 sold directly                   -> leaves at Z_q (zero holding),
                 never used                      -> leaves at H.
               Summing over q gives an identity that does NOT depend on which supply unit goes to which consumer unit:
                 WIP_i = sum_c coef_ic * sum_k S[c,k]*a[c,k]  +  H*closing_i  -  sum_{unsold production units j} Z[i,j]
                 closing_i = wip0_i + sum_j a[i,j] - sum_c coef_ic*sum_k a[c,k] - sum_sold(i)
               (opening-WIP units have Z=0). No routing variable r enters, so the tertiary objective needs only
               continuous helper variables F (= S*a, pushed down) and h (= Z*(a-sold), pushed up), one per unit.
               It rewards just-in-time release (produce late, flow through), penalises unused production and closing
               stock, and has no term that rewards raw machine utilisation."""
    inst, H = d["inst"], d["H"]
    a, S, x, xs, sv, supply = d["a"], d["S"], d["x"], d["xs"], d["sv"], d["supply"]
    keep = set(d["stations"]); U = d["U"]; T = d["T"]
    setup_terms = []
    for (g, mi, v), var in xs.items():
        setup_terms.append(inst.stations[v[0]].setup * var)
    for (g, mi, u, v), var in x.items():
        if u[0] != v[0]:
            setup_terms.append(inst.stations[v[0]].setup * var)
    setup_expr = quicksum(setup_terms)
    ubS = {k: v.getUbGlobal() for k, v in S.items()}
    F = {}
    for (c, k), var in S.items():
        F[c, k] = m.addVar(f"F_{c}_{k}", lb=0.0)
        m.addCons(F[c, k] >= var - ubS[c, k] * (1 - a[c, k]))
    wip_terms = []
    for i in d["stations"]:
        st_i = inst.stations[i]
        w0 = int(round(st_i.wip))
        cons_units = []                                     # (coef, c, k)
        for c, coef in inst.consumers.get(i, {}).items():
            if c in keep:
                for k in range(U[c]):
                    cons_units.append((coef, c, k))
        sold_vars = {}                                       # supply index qi -> [sv vars]
        for (ii, qi, dd), var in sv.items():
            if ii == i:
                sold_vars.setdefault(qi, []).append(var)
        closing = w0 + quicksum(a[i, j] for j in range(U[i])) \
                  - quicksum(coef * a[c, k] for coef, c, k in cons_units) \
                  - quicksum(v for vs in sold_vars.values() for v in vs)
        wip_terms.append(quicksum(coef * F[c, k] for coef, c, k in cons_units) + H * closing)
        for j in range(U[i]):
            qi = w0 + j
            Zub = ubS[i, j] + st_i.proc
            hv = m.addVar(f"h_{i}_{j}", lb=0.0)
            m.addCons(hv <= S[i, j] + st_i.proc)
            m.addCons(hv <= Zub * (a[i, j] - quicksum(sold_vars.get(qi, []))))
            wip_terms.append(-1.0 * hv)
    wip_expr = quicksum(wip_terms)
    return setup_expr, wip_expr


# ------------------------------------------------------------------------------ extraction + independent check
def extract_and_verify(m, d):
    inst, H = d["inst"], d["H"]
    val = m.getVal
    ex = {k: round(val(v)) for k, v in d["a"].items()}
    st = {k: val(v) for k, v in d["S"].items()}
    proc = lambda s: inst.stations[s].proc
    Z = lambda k: st[k] + proc(k[0])
    problems = []

    # machine sequences from arcs
    seqs = {}
    def follow(g, mi, cur, ops):
        seq = [cur]
        while True:
            nxt = [w for w in ops if (g, mi, cur, w) in d["x"] and round(val(d["x"][g, mi, cur, w])) == 1]
            if not nxt:
                return seq
            cur = nxt[0]
            seq.append(cur)
    for g, ops in d["ops_of_group"].items():
        M = inst.groups[g].machines
        if d.get("pooled"):          # decompose the pooled arc set into its route(s); label machines 0..M-1 by first start
            routes = [follow(g, 0, v, ops) for v in ops if round(val(d["xs"][g, 0, v])) == 1]
            routes.sort(key=lambda r: st[r[0]])
            if len(routes) > M:
                problems.append(f"group {g}: {len(routes)} routes > {M} machines")
            per_machine = {mi: (routes[mi] if mi < len(routes) else []) for mi in range(M)}
        else:
            per_machine = {}
            for mi in range(M):
                start = [v for v in ops if round(val(d["xs"][g, mi, v])) == 1]
                per_machine[mi] = follow(g, mi, start[0], ops) if start else []
        for mi in range(M):
            seq = per_machine[mi]
            seqs[g, mi] = seq
            prev = None
            for v in seq:
                setup = inst.stations[v[0]].setup
                if prev is None:
                    if st[v] < setup - EPS:
                        problems.append(f"machine {g}.{mi}: first unit {v} starts {st[v]:.3f} < setup {setup}")
                else:
                    gap = st[v] - Z(prev)
                    need = 0.0 if prev[0] == v[0] else setup
                    if gap < need - EPS:
                        problems.append(f"machine {g}.{mi}: {prev}->{v} gap {gap:.3f} < setup {need}")
                prev = v
            if any(ex[v] != 1 for v in seq):
                problems.append(f"machine {g}.{mi}: sequence contains a non-existent unit")
    on_route = {v for seq in seqs.values() for v in seq}
    for k, e in ex.items():
        if (e == 1) != (k in on_route):
            problems.append(f"unit {k}: exists={e} but on-route={k in on_route}")
        if e == 1 and Z(k) > H + EPS:
            problems.append(f"unit {k}: completes {Z(k):.3f} > horizon {H}")

    # material: each existing consumer unit gets coef inputs, produced before it starts
    for c in d["stations"]:
        for (cc, k), e in [(kk, ex[kk]) for kk in ex if kk[0] == c]:
            if e != 1:
                continue
            for i, coef in inst.stations[c].inputs.items():
                if i not in d["supply"]:
                    continue
                if i in d["ordered"]:                       # ordered matching: re-derive and check independently
                    for t in range(coef):
                        idx = k * coef + t
                        if idx >= len(d["supply"][i]):
                            problems.append(f"unit {(c, k)}: input {i} supply #{idx} does not exist")
                            continue
                        q = d["supply"][i][idx]
                        if q["wip"]:
                            continue
                        if ex[q["key"]] != 1:
                            problems.append(f"unit {(c, k)}: input unit {q['key']} does not exist")
                        elif Z(q["key"]) > st[c, k] + EPS:
                            problems.append(f"unit {(c, k)}: input {q['key']} done {Z(q['key']):.3f} > start {st[c, k]:.3f}")
                    continue
                got =[(qi, d["supply"][i][qi]) for qi in range(len(d["supply"][i]))
                       if (i, qi, c, k) in d["r"] and round(val(d["r"][i, qi, c, k])) == 1]
                if len(got) != coef:
                    problems.append(f"unit {(c, k)}: input {i} routed {len(got)} != {coef}")
                for qi, q in got:
                    if not q["wip"] and Z(q["key"]) > st[c, k] + EPS:
                        problems.append(f"unit {(c, k)}: input {q['key']} done {Z(q['key']):.3f} > start {st[c, k]:.3f}")

    # sales and time-resolved cash replay (sales first on ties)
    events, revenue, purchases = [], 0.0, 0.0
    sold = {}
    for (i, qi, dd), v in d["sv"].items():
        if round(val(v)) == 1:
            q = d["supply"][i][qi]
            t = 0.0 if q["wip"] else Z(q["key"])
            price = inst.products[dd].price
            events.append((t, 0, price))
            revenue += price
            sold[dd] = sold.get(dd, 0) + 1
    for (s, j) in d["P"]:
        if ex[s, j] == 1:
            events.append((st[s, j], 1, -d["cost_of"][s]))
            purchases += d["cost_of"][s]
    for dd, n in sold.items():
        if n > inst.products[dd].demand + EPS:
            problems.append(f"sold {n} of {dd} > demand")
    events.sort()
    cash, min_cash = inst.init_cash, inst.init_cash
    for t, kind, amt in events:
        cash += amt
        if kind == 1:
            min_cash = min(min_cash, cash)
            if cash < -EPS:
                problems.append(f"cash {cash:.2f} < 0 at t={t:.3f}")
    final = cash - d["fixed"]
    if final < -EPS:
        problems.append(f"final cash after fixed {final:.2f} < 0")
    profit = revenue - purchases - d["fixed"]
    if abs(profit - m.getObjVal()) > 1e-4:
        problems.append(f"replayed profit {profit:.4f} != model objective {m.getObjVal():.4f}")
    return dict(problems=problems, sold=sold, profit=profit, min_cash=min_cash, final_cash=final,
                seqs=seqs, start=st, exists=ex)
