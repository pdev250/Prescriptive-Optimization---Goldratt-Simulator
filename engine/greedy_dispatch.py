"""
greedy_dispatch.py -- a Theory-of-Constraints (Drum-Buffer-Rope) greedy dispatcher.

WHY THIS VERSION, NOT PLAIN CRITICAL RATIO:
A first version used plain Critical Ratio (time left / work owed) at every machine
independently. Tested on Day 1, it caused constant switching between products -- one machine
changed station 61 times in 480 minutes, burning a third of all machine-time on setups instead
of output, and even on Day 4-5 (where full demand is trivially achievable: 12,056) it fell far
short. The fix that matters is not a tuning parameter -- it is the actual structure of this
problem: this is a GOLDRATT simulation, and Goldratt's own prescription for exactly this
situation is Theory of Constraints / Drum-Buffer-Rope:

  1. Find the bottleneck (the resource with the least slack relative to what's still needed).
     Checked directly against this data (Day 1, M2's own numbers): group 0 ("blue", the final
     assembly stage shared by every one of the 8 products) runs at 100% utilization -- it IS
     the constraint. Group 4 ("brown") is a close second at 99.7%. Everything else has real
     slack (67-89%).
  2. DRUM -- protect the bottleneck's time above everything else: once a bottleneck machine is
     running a product, it keeps running that SAME product until that product's own need is
     satisfied or it genuinely runs out of input -- never switched away mid-stream chasing a
     marginally more "urgent"-looking alternative. When it does need a new assignment, it picks
     whichever eligible product still needs the MOST work (consolidate effort into one product
     at a time rather than spreading thin across several, each paying its own setup).
  3. ROPE/BUFFER -- every other (non-bottleneck) machine's job is to keep the bottleneck fed,
     not to optimize its own output. A feeder station gets a priority boost specifically when
     it supplies an input the CURRENT bottleneck is running low on; otherwise it falls back to
     the same time-aware Critical Ratio used before (time left / time this job would actually
     cost THIS machine, including its own setup if switching).
  4. The bottleneck is recomputed as the plan progresses -- once group 0's remaining need drops
     relative to what's left, a different group can become the tighter constraint, and the
     rule adapts rather than assuming one fixed bottleneck for the whole horizon.

This still is NOT provably optimal -- it is a transparent, named, explainable set of rules
(exactly what you would describe to someone verbally), with no search, no backtracking, and no
randomness.
"""
from __future__ import annotations

from collections import defaultdict
import heapq
import math


def _requirements(inst, target):
    """Net production still required at each station to hit `target` sales per product."""
    return inst.mrp_netting(served=target)["production"]


def simulate_greedy(inst, horizon, target=None, feeder_boost=3.0):
    """Run the Drum-Buffer-Rope greedy policy forward from t=0 to `horizon` minutes.

    feeder_boost: how much more urgent a station looks (its CR is divided by this) when it
    directly supplies an input the CURRENT bottleneck group is running low on. 3.0 means
    "treat it as three times as urgent" -- a plain, named, single knob, not a hidden tuning.
    """
    target = target or {d: p.demand for d, p in inst.products.items()}
    wanted = _requirements(inst, target)

    stock = {s: float(st.wip) for s, st in inst.stations.items()}
    stock.update({r: float(raw.stock) for r, raw in inst.raws.items()})
    machines = [(g, n) for g, v in sorted(inst.groups.items()) for n in range(v.machines)]
    state = {m: {"last": None, "phase": "idle"} for m in machines}
    in_flight = defaultdict(int)
    produced = defaultdict(int)
    bought = defaultdict(int)
    sold = defaultdict(int)
    cash = float(inst.init_cash)
    min_cash = cash
    revenue = spend = fixed_paid = 0.0
    events = []
    heap = []
    seq = 0

    group_stations = defaultdict(list)
    for sid, st in inst.stations.items():
        group_stations[st.group].append(sid)
    # Direct consumers of each node (who draws on it), same bookkeeping gsim_m81.py uses.
    consumers = defaultdict(list)
    for downstream, st in inst.stations.items():
        for i, c in st.inputs.items():
            if i in inst.stations:
                consumers[i].append((downstream, c))

    def emit(t, kind, **kw):
        events.append(dict(time=float(t), kind=kind, **kw))

    def schedule(t, kind, m, sid):
        nonlocal seq
        seq += 1
        heapq.heappush(heap, (float(t), seq, kind, m, sid))

    def sell(t):
        nonlocal cash, revenue
        for d, p in inst.products.items():
            left = int(target.get(d, 0) - sold[d])
            for sid in p.sources:
                n = min(left, int(stock[sid] + 1e-8))
                if n > 0:
                    before = cash
                    stock[sid] -= n
                    sold[d] += n
                    left -= n
                    revenue += n * p.price
                    cash += n * p.price
                    emit(t, "sale", product=d, station=sid, qty=n, cash_before=before, cash_after=cash)

    def need_of(sid):
        return max(0, wanted.get(sid, 0) - produced[sid] - in_flight[sid])

    def can_start(sid):
        st = inst.stations[sid]
        return all(stock.get(i, 0) + 1e-8 >= c for i, c in st.inputs.items() if i in inst.stations)

    def affordable(sid):
        st = inst.stations[sid]
        missing_cost = sum(inst.raws[r].cost * max(0, math.ceil(c - stock[r] - 1e-8))
                            for r, c in st.inputs.items() if r in inst.raws)
        return missing_cost <= cash + 1e-8

    def start(t, m, sid):
        nonlocal cash, spend, min_cash
        st = inst.stations[sid]
        if not can_start(sid):
            return False
        missing = {r: max(0, math.ceil(c - stock[r] - 1e-8)) for r, c in st.inputs.items() if r in inst.raws}
        cost = sum(inst.raws[r].cost * n for r, n in missing.items())
        if cost > cash + 1e-8:
            return False
        for r, n in missing.items():
            if n:
                before = cash
                cash -= n * inst.raws[r].cost
                spend += n * inst.raws[r].cost
                stock[r] += n
                bought[r] += n
                emit(t, "purchase", material=r, qty=n, cash_before=before, cash_after=cash)
        for i, c in st.inputs.items():
            stock[i] -= c
            emit(t, "material_consume", machine=list(m), station=sid, material=i, qty=c)
        min_cash = min(min_cash, cash)
        state[m]["phase"] = "processing"
        finish = t + st.proc
        emit(t, "start", machine=list(m), station=sid, finish=finish)
        schedule(finish, "complete", m, sid)
        return True

    # --------------------------------------------------------------- DRUM: find the bottleneck
    def bottleneck_group(t):
        """The group with the least slack: remaining required run-time (across its own
        stations' still-owed units) versus remaining machine-minutes it actually has left.
        Recomputed every dispatch call -- the bottleneck can shift as production proceeds."""
        best_g, best_util = None, -1.0
        time_left = max(1e-6, horizon - t)
        for g, grp in inst.groups.items():
            work = sum(need_of(s) * inst.stations[s].proc for s in group_stations[g])
            cap = grp.machines * time_left
            util = work / cap if cap > 0 else 0.0
            if util > best_util:
                best_util, best_g = util, g
        return best_g

    # --------------------------------------------------------- ROPE: is this a bottleneck feeder?
    # FOUND (from the Day1-5 horizon-independent freeze at minute 100): the original
    # feeder_strength only looked ONE hop downstream, and only counted it if that one hop
    # landed directly in the bottleneck group. A deep-chain part (e.g. D1, three BOM levels
    # from final assembly) never once scored a boost, so plain Critical-Ratio-plus-margin
    # picked the same 2-3 highest-margin lines at t=0 and -- because of stickiness -- NEVER
    # let go of them: C1/D1/E1 got zero machine-minutes for the entire run, which starved
    # their whole downstream chain (A6/C6/E6, then C9/D9/E9/F9/H9) permanently, while cash
    # drained to $1 by minute 488 buying material for lines whose output could never be sold.
    # Fix: the rope has to run the FULL length of the chain, not just the last link --
    # urgency now propagates transitively through every consumer, however many hops away the
    # unmet need actually sits, with no group restriction (everything eventually funnels
    # through the bottleneck group anyway).
    def chain_urgency(sid, _visited=None):
        """How much does one more unit of `sid` help relieve a genuinely unmet need somewhere
        downstream -- one hop away or many? A direct consumer running low on `sid` relative to
        its own remaining need contributes directly; a consumer that is itself merely a link
        further up someone else's starved chain contributes exactly as much, propagated
        recursively. 0.0 if `sid` feeds nothing with any need left."""
        if _visited is None:
            _visited = set()
        if sid in _visited:
            return 0.0
        _visited.add(sid)
        best = 0.0
        for downstream, coeff in consumers.get(sid, []):
            remaining = need_of(downstream)
            if remaining <= 0:
                continue
            cover = stock.get(sid, 0) / max(coeff, 1e-9)   # units of `sid` on hand, in "downstream units"
            ratio = cover / remaining                        # how much cover, relative to need
            direct = max(0.0, 1.0 - min(1.0, ratio))          # thinner buffer -> closer to 1.0
            best = max(best, direct, chain_urgency(downstream, _visited))
        return best

    def downstream_need(sid):
        """Total remaining units of `sid` that its own direct consumers could still use,
        in sid's own units -- the honest ceiling on how far ahead building it is still useful."""
        return sum(need_of(d) * c for d, c in consumers.get(sid, []))

    def overbuilt(sid, cushion=20.0):
        """True once on-hand stock of `sid` already covers everything its consumers could
        still use (plus a small cushion so batches don't thrash one unit at a time) -- the
        signal that this line has "enough buffer built for now", so the machine should go
        help somewhere else rather than keep running it just because it's still feasible.
        A station with no station-consumers (sells straight into demand -- i.e. the
        bottleneck's own final-assembly stations) is never overbuilt by this rule; need_of
        itself (against real demand) is already the right ceiling there."""
        cons = consumers.get(sid, [])
        if not cons:
            return False
        return stock.get(sid, 0) >= downstream_need(sid) + cushion

    def critical_ratio(sid, t, needs_setup):
        need = need_of(sid)
        if need <= 0:
            return None
        st = inst.stations[sid]
        work_owed = need * st.proc + (st.setup if needs_setup else 0.0)
        time_left = max(1e-6, horizon - t)
        return time_left / work_owed

    def margin(sid):
        best = 0.0
        for d, p in inst.products.items():
            if sid in p.sources:
                best = max(best, p.price)
        return best

    def feasible(sid, t, needs_setup):
        st = inst.stations[sid]
        total_time = st.proc + (st.setup if needs_setup else 0.0)
        return (st.proc > 0 and can_start(sid) and affordable(sid)
                and t + total_time <= horizon + 1e-8 and need_of(sid) > 0)

    def dispatch(t):
        bott = bottleneck_group(t)
        # FOUND (the real reason chain_urgency alone didn't change anything): at t=0 every
        # candidate station is EQUALLY unmet (no stock exists yet anywhere), so chain_urgency
        # ties across the board and plain Critical-Ratio-plus-margin still breaks the tie --
        # which is exactly how group 3's 3 machines all piled onto the same 2 highest-margin
        # stations (F1 and B1) at the very first dispatch call and, because each pair stayed
        # perfectly matched to its own single downstream consumer, never once registered as
        # "overbuilt" even after running to 100% completion. C1/D1/E1 got zero machine-minutes
        # for the whole run -- not from overbuilding, from never being tried even once.
        # Fix: track how many machines within a group are ALREADY committed to each station
        # (seeded from ongoing work, updated live as this same dispatch() call hands out fresh
        # picks) and make a FRESH pick prefer an uncommitted station over a "better-scoring"
        # one that already has a machine on it -- coverage before depth, every single group.
        committed = defaultdict(int)
        for mm in machines:
            if state[mm]["phase"] != "idle" and state[mm]["last"] is not None:
                committed[state[mm]["last"]] += 1
        for m in machines:
            if state[m]["phase"] != "idle":
                continue
            g = m[0]
            sid = None
            # STICKINESS, for every machine regardless of group: never abandon a job that is
            # still useful just because something else now scores a little higher. A machine
            # only looks for a NEW assignment once its current one is finished (need satisfied)
            # or genuinely blocked (out of input, unaffordable, or wouldn't finish in time).
            # This -- not a per-group special case -- is what "consolidation into few products"
            # actually means: every machine commits to a batch, not just the bottleneck's.
            cur = state[m]["last"]
            # A non-bottleneck (feeder) machine releases a still-feasible job once it has
            # already built enough buffer for everything downstream of it to draw on -- this
            # is the "once that production line was completed [for now], shift to the other
            # side" half of consolidation; without it, stickiness alone lets 2-3 early-picked
            # lines monopolize a group's machines for the whole horizon (see chain_urgency's
            # note above). The bottleneck (DRUM) is exempt: it sells straight into real
            # demand, so need_of is already the right ceiling and it should never let go early.
            sticky_blocked = g != bott and cur is not None and overbuilt(cur)
            if cur is not None and not sticky_blocked and feasible(cur, t, needs_setup=False):
                sid = cur
            elif g == bott:
                # DRUM, picking a FRESH assignment only: coverage first (an uncommitted
                # product beats a "better" one that already has a machine on it), then
                # consolidate into whichever product still owes the MOST work.
                candidates = [(committed[s], -need_of(s), s) for s in group_stations[g]
                              if feasible(s, t, needs_setup=(state[m]["last"] != s))]
                if candidates:
                    candidates.sort()
                    sid = candidates[0][2]
            else:
                # ROPE, picking a FRESH assignment only: coverage first, then time-aware
                # urgency boosted by how badly something, anywhere downstream, needs it.
                opts = []
                for s in group_stations[g]:
                    needs_setup = state[m]["last"] != s
                    if not feasible(s, t, needs_setup):
                        continue
                    cr = critical_ratio(s, t, needs_setup)
                    if cr is None:
                        continue
                    boost = 1.0 + feeder_boost * chain_urgency(s)
                    opts.append((committed[s], cr / boost, -margin(s), s))
                if opts:
                    opts.sort()
                    sid = opts[0][3]
            if sid is None:
                continue
            committed[sid] += 1  # visible to the next idle machine processed in this same call
            needs_setup = state[m]["last"] != sid
            in_flight[sid] += 1
            emit(t, "assignment", machine=list(m), station=sid)
            if needs_setup and inst.stations[sid].setup > 0:
                state[m]["phase"] = "setup"
                state[m]["last"] = sid
                emit(t, "setup_start", machine=list(m), station=sid, duration=inst.stations[sid].setup)
                schedule(t + inst.stations[sid].setup, "setup_complete", m, sid)
            else:
                # No setup needed (already on this station, or it has none). The machine is
                # "assigned" either way (validator/reference protocol): it only becomes
                # "processing" once start() actually succeeds. If the input genuinely isn't on
                # hand yet, it goes to "waiting" -- wake() retries start() for it every minute
                # with NO new "assignment" event (that would be a double-assignment, invalid
                # under the same event protocol gsim_m81.py uses) -- it is simply the same
                # pending job, retried until the input shows up or the horizon runs out.
                state[m]["last"] = sid
                state[m]["phase"] = "waiting"
                if start(t, m, sid):
                    pass  # start() already set phase = "processing"

    def wake(t):
        """Retry start() for every machine that is already assigned/ready but was waiting on
        an input. No new "assignment" event -- this is the SAME pending job, just retried."""
        for m in machines:
            if state[m]["phase"] == "waiting":
                sid = state[m]["last"]
                st = inst.stations[sid]
                if t + st.proc <= horizon + 1e-8:
                    start(t, m, sid)

    from engine.gsim_loader import MIN_PER_MACHINE_WEEK
    n_full_weeks = int(horizon // MIN_PER_MACHINE_WEEK)
    charge_times = [MIN_PER_MACHINE_WEEK * (k + 1) for k in range(n_full_weeks)]
    if abs(horizon - n_full_weeks * MIN_PER_MACHINE_WEEK) > 1e-6:
        charge_times.append(horizon)
    for t in sorted(set(charge_times)):
        schedule(t, "fixed", None, None)

    sell(0)
    dispatch(0)
    if horizon >= 1.0:
        schedule(1.0, "tick", None, None)  # guarantee the minute-tick chain actually starts
    while heap:
        t = heap[0][0]
        if t > horizon:
            break
        batch = []
        while heap and abs(heap[0][0] - t) < 1e-8:
            batch.append(heapq.heappop(heap))
        for _, _, kind, m, sid in batch:
            if kind == "complete":
                state[m]["phase"] = "idle"
                in_flight[sid] -= 1
                produced[sid] += 1
                stock[sid] += 1
                emit(t, "complete", machine=list(m), station=sid, qty=1)
        sell(t)
        for _, _, kind, m, sid in batch:
            if kind == "setup_complete":
                emit(t, "setup_complete", machine=list(m), station=sid)
                # "waiting", not "idle": the validator's protocol treats this as "ready" --
                # the assignment already happened, only the start/material-consume is left.
                # wake() (not dispatch()) is what retries it -- no new "assignment" event.
                state[m]["phase"] = "waiting"
        for _, _, kind, m, sid in batch:
            if kind == "fixed":
                before = cash
                cash -= inst.fixed_expense
                fixed_paid += inst.fixed_expense
                emit(t, "fixed", amount=inst.fixed_expense, cash_before=before, cash_after=cash)
                if cash < -1e-8 and t < horizon:
                    return None
        min_cash = min(min_cash, cash)
        if t < horizon:
            wake(t)
            dispatch(t)
            # Force forward progress every minute: a machine stuck "waiting" on an input has
            # no event of its own on the heap (nothing else will wake it up), so without this
            # the heap can simply drain and the whole run would silently stop early -- well
            # short of `horizon` -- even though time, cash and need are all still available.
            # A plain minute-tick (same granularity as the real-clock simulator) guarantees
            # wake()/dispatch() is re-tried every minute all the way to the horizon.
            nxt = t + 1.0
            if nxt <= horizon + 1e-8:
                schedule(nxt, "tick", None, None)

    completion = max((e["time"] for e in events if e["kind"] == "sale"), default=0)
    z = revenue - spend - fixed_paid
    return dict(z=z, revenue=revenue, purchases_cost=spend, fixed=fixed_paid, end_cash=cash,
                min_cash=min_cash, sales=dict(sold), purchases=dict(bought), production=dict(produced),
                events=events, completion_min=completion, horizon_min=float(horizon),
                rule="Drum-Buffer-Rope (bottleneck-protecting) greedy, deterministic")
