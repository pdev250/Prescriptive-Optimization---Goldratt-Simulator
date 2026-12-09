"""Cash-safe repair of the M8 schedule (the 'rope' of drum-buffer-rope, pulled by cash).

FINDING THAT MOTIVATES THIS: the M8 Phase-1 schedule reaches profit 12,056 but, replayed accurately
unit by unit, its cash dips to -2,872 at minute 637 (its cash constraint was aggregate-only). So the
Phase-1 answer is NOT executable under the agreed rule 'cash >= 0 at every instant'.

REPAIR IDEA: keep every machine's unit sequence EXACTLY as M8 chose it (so routing, batching and
changeovers are unchanged) and only DELAY starts: a unit may start only when
   (a) its machine is free,       (b) its input units exist (opening WIP counts),
   (c) cash covers its raw purchase at that instant (revenue of completed sales arrives first on ties).
This is a discrete-event list simulation. Delaying can only ever push completions later, so if the
repaired schedule still finishes every unit by minute 2,400, it achieves the same 12,056 profit and is
cash-feasible by construction -- which, with the aggregate model's millisecond upper bound of 12,056,
CERTIFIES the full-plant optimum end to end.

Conventions (M8-strict, valid under the per-unit rules too): setup is paid when the unit starts on a
changed station (no pre-setup while waiting); first use of a machine pays setup; one unit at a time.

   python Final_Model/cash_safe_repair.py                    (from the project root)
   python Final_Model/cash_safe_repair.py --pre-setup        (setup may overlap the wait for material or cash)

Default (strict): a job's setup begins when the job starts. --pre-setup: production starts at the first time the
machine is free + setup, inputs exist and cash covers the purchase; the setup is read as sliding to end at that start.
The stored schedule (repaired_schedule_390*.csv) was made with the strict rule; any strict schedule is also valid
when setup may overlap a wait.
"""
import heapq, json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from engine.gsim_loader import load_param

RESULT = HERE.parent / "data" / "m8_full_result.json"
PARAMS = HERE.parent / "data" / "Params-390_G50at80.json"
H = 2400.0


def main(pre_setup=False):
    inst = load_param(str(PARAMS))
    d = json.load(open(RESULT))
    cost_of = {s: sum(c * inst.raws[r].cost for r, c in inst.stations[s].inputs.items() if r in inst.raws)
               for s in inst.stations}
    price_of = {s: inst.products[dd].price for dd, p in inst.products.items() for s in p.sources}

    # per-machine queues in M8's own order (slot start, then slot index), expanded to single units
    queues = {}
    for mach, slots in d["production_by_period"].items():
        q = []
        for slot in sorted(slots, key=lambda x: (x[3], x[0])):
            _, st, units, t0, t1 = slot[:5]
            q += [st] * round(units)
        if q:
            queues[mach] = q
    total_units = sum(len(q) for q in queues.values())

    avail = {s: float(inst.stations[s].wip) for s in inst.stations}   # finished units of each node
    need = {s: {i: c for i, c in inst.stations[s].inputs.items() if i in inst.stations} for s in inst.stations}
    cash = inst.init_cash
    low = (cash, 0.0)
    mach_free = {m: 0.0 for m in queues}
    mach_last = {m: None for m in queues}
    ptr = {m: 0 for m in queues}
    done_evts = []              # heap of (completion time, seq, machine, station); station None = setup-done wake
    woken = set()
    seq = 0
    t = 0.0
    revenue = purchases = 0.0
    makespan = 0.0
    last_sale = 0.0

    def try_starts():
        nonlocal cash, seq, purchases, low, makespan
        progressed = True
        while progressed:                       # keep starting whatever has become feasible at time t
            progressed = False
            for m, q in queues.items():
                k = ptr[m]
                if k >= len(q):
                    continue
                st = q[k]
                su = inst.stations[st].setup if mach_last[m] != st else 0.0
                ready = mach_free[m] + (su if pre_setup else 0.0)
                if ready > t + 1e-9:
                    if pre_setup and (m, ready) not in woken:
                        woken.add((m, ready))
                        seq += 1
                        heapq.heappush(done_evts, (ready, seq, m, None))
                    continue
                if any(avail[i] < c for i, c in need[st].items()):
                    continue                    # inputs not ready
                c = cost_of.get(st, 0.0)
                if cash < c - 1e-9:
                    continue                    # cash cannot cover the purchase yet
                for i, cc in need[st].items():  # consume inputs, pay, occupy machine
                    avail[i] -= cc
                cash -= c
                purchases += c
                if cash < low[0]:
                    low = (cash, t)
                fin = t + (0.0 if pre_setup else su) + inst.stations[st].proc
                mach_last[m] = st
                mach_free[m] = fin
                makespan = max(makespan, fin)
                ptr[m] += 1
                seq += 1
                heapq.heappush(done_evts, (fin, seq, m, st))
                progressed = True

    try_starts()
    while done_evts:
        t, _, m, st = heapq.heappop(done_evts)
        if st is None:
            try_starts()
            continue
        avail[st] += 1                           # the finished unit becomes available...
        p = price_of.get(st)
        if p:                                    # ...or is sold the moment it completes (sales first)
            cash += p
            revenue += p
            last_sale = max(last_sale, t)
        try_starts()

    started = sum(ptr[m] for m in queues)
    profit = revenue - purchases - inst.fixed_expense
    print(f"units scheduled by M8: {total_units} | started in repair: {started} "
          f"({'ALL' if started == total_units else 'DEADLOCK -- investigate'})")
    print(f"makespan of repaired schedule: {makespan:.1f} min  (week = {H:.0f})  "
          f"last sale at {last_sale:.1f}")
    print(f"cash: opening {inst.init_cash:.0f} -> lowest {low[0]:.0f} at minute {low[1]:.1f} "
          f"-> closing {cash:.0f} -> after fixed {cash - inst.fixed_expense:.0f}")
    print(f"revenue {revenue:.0f} | purchases {purchases:.0f} | fixed {inst.fixed_expense:.0f} "
          f"| PROFIT {profit:.0f}")
    ok = started == total_units and makespan <= H + 1e-6 and low[0] >= -1e-6
    print("CASH-SAFE 12,056 CERTIFIED" if ok and abs(profit - 12056) < 1e-6 else
          ("feasible but check numbers above" if ok else "NOT fully repaired -- see above"))
    return ok


if __name__ == "__main__":
    main(pre_setup="--pre-setup" in sys.argv)
