"""INDEPENDENT verifier for any executed schedule. It shares NO code with executor.py: it takes only the raw
rows (machine, station, start, setup, end) plus the sell counts, and re-derives every rule from scratch:

  1 machine   jobs on one machine never overlap; each job's duration = proc + (setup if the station differs from
              the machine's previous job; the first job pays its setup). A row is (machine, station, start, setup,
              end); with strict=False the setup is the first `setup` minutes of the row, slid to end at the
              production start, which is how a setup that ran earlier during a wait is written
  2 material  at every job START, each input has enough units: opening WIP + completed - already consumed.
              strict=True (default; M8 default, repair and executor default): checked at the row start, i.e. the
              setup begins only once the inputs exist. strict=False (pre-setup mode): checked at the production
              start, row start + setup
  3 horizon   no sold unit completes after H
  4 cash      event replay (sales first on ties): cash never negative, purchase paid at the START of the job
              (strict) or at the production start (strict=False)
  5 sales     per product: units sold <= demand and <= units that completed at the product's source station
  6 profit    revenue - purchases - fixed expense, recomputed
Returns a list of problems (empty = PASS) and the recomputed numbers.
"""
from collections import defaultdict


def verify(inst, H, rows, sold, fixed, strict=True):
    probs = []
    st = inst.stations
    by_m = defaultdict(list)
    for r in rows:
        by_m[r[0]].append(r)
    for m, lst in by_m.items():                                    # 1 machine
        lst.sort(key=lambda r: (r[2], r[4]))
        prev = None
        for k, (mm, s, a, setup, b) in enumerate(lst):
            want = st[s].proc + (st[s].setup if prev != s else 0.0)
            if abs((b - a) - want) > 1e-6:
                probs.append(f"{m} job {k} {s}: duration {b-a:g} != proc+setup {want:g}")
            if k and a < lst[k - 1][4] - 1e-6:
                probs.append(f"{m}: overlap {lst[k-1][1]}@{lst[k-1][4]:g} / {s}@{a:g}")
            prev = s
    comp = defaultdict(list)                                       # completions by station
    for r in rows:
        comp[r[1]].append(r[4])
    for s in comp:
        comp[s].sort()
    pstart = {}
    for m, lst in by_m.items():
        prev = None
        for r in lst:
            pstart[id(r)] = r[2] + (0.0 if strict or prev == r[1] else st[r[1]].setup)
            prev = r[1]
    starts = sorted(rows, key=lambda r: (pstart[id(r)], r[4]))
    used = defaultdict(float)                                      # 2 material
    import bisect
    for r in starts:
        s, a = r[1], pstart[id(r)]
        for i, c in st[s].inputs.items():
            if i not in st:
                continue
            have = st[i].wip + bisect.bisect_right(comp.get(i, []), a + 1e-9) - used[i]
            if have < c - 1e-9:
                probs.append(f"material: {s} starts {a:g} needs {c:g} of {i}, only {have:g} available")
            used[i] += c
    src = {d: p.sources[0] for d, p in inst.products.items()}      # 3 + 5 sales
    revenue = 0.0
    sale_events = []
    for d, p in inst.products.items():
        n = int(sold.get(src[d], 0))
        if n > p.demand + 1e-9:
            probs.append(f"{d}: sold {n} > demand {p.demand:g}")
        c = comp.get(src[d], [])
        if n > len(c):
            probs.append(f"{d}: sold {n} but only {len(c)} completed")
        times = sorted(c)[:n]
        if times and times[-1] > H + 1e-6:
            probs.append(f"{d}: a sold unit completes at {times[-1]:g} > H={H:g}")
        for t in times:
            sale_events.append((t, 0, p.price))
        revenue += n * p.price
    cost = {s: sum(c * inst.raws[x].cost for x, c in st[s].inputs.items() if x in inst.raws) for s in st}
    purchases = 0.0
    ev = list(sale_events)
    for r in rows:                                                 # 4 cash
        c = cost[r[1]]
        purchases += c
        ev.append((pstart[id(r)], 1, -c))
    ev.sort()
    cash, floor = inst.init_cash, inst.init_cash
    for t, kind, amt in ev:
        cash += amt
        floor = min(floor, cash)
    if floor < -1e-6:
        probs.append(f"cash goes negative: floor {floor:g}")
    profit = revenue - purchases - fixed                           # 6 profit
    return probs, dict(profit=profit, revenue=revenue, purchases=purchases, cash_floor=floor)
