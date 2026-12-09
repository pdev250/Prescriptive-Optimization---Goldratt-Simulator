"""Stage 3 of the pipeline: the EXECUTOR / VALIDATOR.

A cash-pulled discrete-event simulation. It is NOT an optimiser and NOT a time-indexed model: it has no
decision variables at all -- it takes a finished sequence (per-machine ordered job lists) and plays it
forward on a clock, starting each job only when (a) the machine is free, (b) the input units exist
(opening WIP counts), and (c) cash covers the raw purchase at that instant. Revenue is banked the
moment a finished unit completes (sales first on ties). Every sequence provider's output -- greedy, M8,
or the per-unit MILP -- is validated through THIS one function, so all providers are judged identically.

Returns the executed clock schedule plus the metrics the certificate needs: profit, cash floor,
makespan, and an honest account of waste (units started but unfinished / unsold by the horizon).
"""
import heapq
from engine.gsim_models import weeks_fixed


def execute(inst, H, queues, sell_quota=None, fixed_override=None, pre_setup=False):
    """queues: {machine_name: [station, station, ...]} in processing order.
    sell_quota: {station: max units to sell from that station} (from the drum). None = sell every
    completion at a product source.
    pre_setup: False (default) = a job's setup starts when the job starts, after its inputs exist and cash is
    available. True = the setup may run while the machine waits for material or cash: production starts at the
    first time t with machine free + setup <= t, inputs present and cash covering the purchase. The row is then
    written as (machine, station, t - setup, setup, t + proc), i.e. with the setup slid to end at the production
    start, which is the equivalent contiguous form the verifier reads (call verify with strict=False)."""
    cost_of = {s: sum(c * inst.raws[r].cost for r, c in inst.stations[s].inputs.items() if r in inst.raws)
               for s in inst.stations}
    price_of = {}
    for d, p in inst.products.items():
        for s in p.sources:
            price_of[s] = inst.products[d].price
    avail = {s: float(inst.stations[s].wip) for s in inst.stations}
    need = {s: {i: c for i, c in inst.stations[s].inputs.items() if i in inst.stations} for s in inst.stations}
    sold = {s: 0 for s in price_of}
    quota = dict(sell_quota) if sell_quota is not None else None

    cash = inst.init_cash
    low = (cash, 0.0)
    mach_free = {m: 0.0 for m in queues}
    mach_last = {m: None for m in queues}
    ptr = {m: 0 for m in queues}
    evts, seq, t = [], 0, 0.0
    woken = set()
    rows, revenue, purchases = [], 0.0, 0.0
    buy_log = []                           # (minute, station, cost, cash after the purchase): one entry per unit started that consumes raw material
    makespan = last_sale = 0.0

    def try_starts():
        nonlocal cash, seq, purchases, low, makespan
        prog = True
        while prog:
            prog = False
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
                        heapq.heappush(evts, (ready, -1, m, None))   # wake when the setup is done
                    continue
                if any(avail[i] < c for i, c in need[st].items()):
                    continue
                c = cost_of.get(st, 0.0)
                if cash < c - 1e-9:
                    continue
                for i, cc in need[st].items():
                    avail[i] -= cc
                cash -= c
                purchases += c
                if c > 0:
                    buy_log.append((round(t, 2), st, c, round(cash, 2)))
                if cash < low[0]:
                    low = (cash, t)
                setup = su
                if pre_setup:
                    fin = t + inst.stations[st].proc
                    rows.append((m, st, round(t - setup, 2), setup, round(fin, 2)))
                else:
                    fin = t + setup + inst.stations[st].proc
                    rows.append((m, st, round(t, 2), setup, round(fin, 2)))
                mach_last[m] = st
                mach_free[m] = fin
                makespan = max(makespan, fin)
                ptr[m] += 1
                seq += 1
                heapq.heappush(evts, (fin, seq, m, st))
                prog = True

    try_starts()
    completed = 0
    wasted_units = []
    while evts:
        t, _, m, st = heapq.heappop(evts)
        if st is None:                        # setup-done wake (pre_setup only)
            try_starts()
            continue
        if t > H + 1e-9:                      # completes after the horizon: raw paid, nothing earned
            wasted_units.append((st, t))
            continue
        completed += 1
        p = price_of.get(st)
        can_sell = p is not None and (quota is None or sold.get(st, 0) < quota.get(st, 0))
        if can_sell:
            cash += p
            revenue += p
            sold[st] = sold.get(st, 0) + 1
            last_sale = max(last_sale, t)
        else:
            avail[st] += 1
        try_starts()

    started = sum(ptr[m] for m in queues)
    unstarted = sum(len(q) for q in queues.values()) - started
    fixed = weeks_fixed(inst, H) if fixed_override is None else float(fixed_override)
    profit = revenue - purchases - fixed
    return dict(profit=profit, revenue=revenue, purchases=purchases, fixed=fixed,
                cash_floor=low[0], cash_floor_minute=low[1], final_cash=cash - fixed,
                makespan=makespan, last_sale=last_sale, started=started, completed=completed,
                unstarted=unstarted, wasted=len(wasted_units) + (started - completed - len(wasted_units)),
                overrun=[w for w in wasted_units], sold={s: n for s, n in sold.items() if n},
                rows=rows, buy_log=buy_log, cash_ok=low[0] >= -1e-6)
