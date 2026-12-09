"""Generic reconciliation ledger for a solved unit_model. No product/station names are hard-coded.
Everything is derived from the model solution: cash events, a per-finished-unit trace back to the raw
purchases, a per-station balance (made + opening WIP - consumed - sold = leftover), and cross-checks."""


def _trace(inst, d, res, s, j):
    """Tree of one produced unit: where its inputs came from (ordered matching or routing variables)."""
    st, val = res["start"], None
    node = dict(key=(s, j), start=st[s, j], end=st[s, j] + inst.stations[s].proc, raws={}, kids=[], wip=0)
    for i, coef in inst.stations[s].inputs.items():
        if i in inst.raws:
            node["raws"][i] = coef
        elif i not in d["supply"]:
            continue
        elif i in d["ordered"]:
            for t in range(coef):
                q = d["supply"][i][j * coef + t]
                if q["wip"]:
                    node["wip"] += 1
                else:
                    node["kids"].append(_trace(inst, d, res, *q["key"]))
        else:
            for qi, q in enumerate(d["supply"][i]):
                v = d["r"].get((i, qi, s, j))
                if v is not None and res["_val"](v) > 0.5:
                    if q["wip"]:
                        node["wip"] += 1
                    else:
                        node["kids"].append(_trace(inst, d, res, *q["key"]))
    return node


def _walk(n):
    yield n
    for k in n["kids"]:
        yield from _walk(k)


def ledger(inst, H, d, res, m):
    res = dict(res, _val=m.getVal)
    ex, st = res["exists"], res["start"]
    proc = lambda s: inst.stations[s].proc
    print("\n=== LEDGER ===")
    print(f"horizon H = {H:g} min | opening cash = {inst.init_cash:g}")
    print(f"fixed expense charged at the end = {d['fixed']:g}   rule: {d['fixed_rule']}"
          f"  (instance fixed_expense = {inst.fixed_expense:g}/week)")

    # ---- cash events
    ev = []
    for (s, j) in d["P"]:
        if ex[s, j] == 1:
            raws = ", ".join(f"{coef}x {rn}@{inst.raws[rn].cost:g}" for rn, coef in inst.stations[s].inputs.items() if rn in inst.raws)
            ev.append((st[s, j], 1, -d["cost_of"][s], f"BUY  {raws}  (for {s}#{j+1})"))
    sales = []
    for (i, qi, dd), v in d["sv"].items():
        if round(m.getVal(v)) == 1:
            q = d["supply"][i][qi]
            t = 0.0 if q["wip"] else st[q["key"]] + proc(i)
            price = inst.products[dd].price
            sales.append((t, dd, price, q))
            ev.append((t, 0, price, f"SELL 1x {dd} @ {price:g}  (unit {i}#{q['key'][1]+1 if q['key'] else 'WIP'} completes)"))
    ev.sort(key=lambda e: (e[0], e[1]))                     # same instant: sale (0) before purchase (1)
    cash, tb, ts, low = inst.init_cash, 0.0, 0.0, inst.init_cash
    print(f"{'t':>6} | {'event':<52} | {'cash change':>11} | {'cash after':>10}")
    print(f"{0:>6} | {'opening cash':<52} | {'':>11} | {cash:>10.0f}")
    for t, kind, amt, txt in ev:
        cash += amt
        if kind == 1:
            tb -= amt
            low = min(low, cash)
        else:
            ts += amt
        print(f"{t:>6.0f} | {txt:<52} | {amt:>+11.0f} | {cash:>10.0f}")
    profit = ts - tb - d["fixed"]
    print(f"\nRevenue            = {ts:>9.0f}\nRaw purchases      = {tb:>9.0f}\nFixed expense      = {d['fixed']:>9.0f}")
    print(f"PROFIT = revenue - purchases - fixed = {profit:.0f}")
    print(f"Cash: opening {inst.init_cash:g} -> lowest at a purchase {low:g} -> closing {cash - d['fixed']:g} (= opening + profit)")

    # ---- per finished unit: trace back to raw purchases
    print("\nPer sold unit (traced back through the matching / routing choices):")
    used, total_margin = set(), 0.0
    rows = []
    for t, dd, price, q in sorted(sales, key=lambda s_: (s_[0], s_[1])):
        if q["wip"]:
            rows.append((t, dd, price, 0.0, "opening WIP"))
            total_margin += price
            continue
        tree = _trace(inst, d, res, *q["key"])
        nodes = list(_walk(tree))
        used.update(n["key"] for n in nodes)
        raw_cost = sum(coef * inst.raws[rn].cost for n in nodes for rn, coef in n["raws"].items())
        path = " , ".join(f"{n['key'][0]}#{n['key'][1]+1}[{n['start']:.0f}-{n['end']:.0f}]"
                          for n in sorted(nodes, key=lambda n: n["start"]))
        rows.append((t, dd, price, raw_cost, path))
        total_margin += price - raw_cost
    print(f"{'sale t':>6} | {'product':<8} | {'price':>6} | {'raw cost':>8} | {'margin':>6} | units used [start-end]")
    for t, dd, price, rc, path in rows:
        print(f"{t:>6.0f} | {dd:<8} | {price:>6.0f} | {rc:>8.0f} | {price-rc:>6.0f} | {path}")

    # ---- per station balance and leftovers (zero salvage: leftovers earn nothing)
    made = {s: sum(1 for j in range(d["U"][s]) if ex[s, j] == 1) for s in d["stations"]}
    consumed = {s: sum(coef * made.get(c, 0) for c, coef in inst.consumers.get(s, {}).items() if c in made) for s in d["stations"]}
    sold_n = {s: 0 for s in d["stations"]}
    for (i, qi, dd), v in d["sv"].items():
        if round(m.getVal(v)) == 1:
            sold_n[i] += 1
    print("\nPer-station balance:  made + opening WIP - consumed by next stations - sold = LEFT OVER")
    print(f"{'station':<8} {'made':>5} {'wip':>4} {'consumed':>9} {'sold':>5} {'left over':>10}")
    leftover_total = 0
    for s in d["stations"]:
        left = made[s] + int(round(inst.stations[s].wip)) - consumed[s] - sold_n[s]
        leftover_total += left
        if made[s] or left:
            print(f"{s:<8} {made[s]:>5} {int(round(inst.stations[s].wip)):>4} {consumed[s]:>9} {sold_n[s]:>5} {left:>10}")
    wasted = [(s, j) for s in d["stations"] for j in range(d["U"][s]) if ex[s, j] == 1 and (s, j) not in used]
    # raw cost sunk into units that were never sold = purchases not accounted for by sold units
    raw_traced = sum(r[3] for r in rows)
    sunk = tb - raw_traced
    print(f"\nLeft-over units at end of horizon (never sold, zero salvage): {leftover_total}"
          f"   | raw spend sunk in them: {sunk:.0f}")
    if leftover_total:
        print("   units made but not part of any sold unit:", ", ".join(f"{s}#{j+1}" for s, j in wasted))
    ok_balance = leftover_total == len(wasted) and all(
        made[s] + int(round(inst.stations[s].wip)) - consumed[s] - sold_n[s] >= 0 for s in d["stations"])
    ok_profit = abs(total_margin - d["fixed"] - profit) < 1e-6
    print(f"checks: balance>=0 and trace consistent: {ok_balance} | sum of unit margins - fixed = profit: {ok_profit}")
    return dict(profit=profit, leftover=leftover_total, ok=ok_balance and ok_profit)
