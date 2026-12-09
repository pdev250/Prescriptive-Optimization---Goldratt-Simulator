"""Generates the LR4-LR9 test maps (setup-free) + one network picture each.  python gen_lr_more.py
Node coordinates are (column, row) exactly as in the simulator grid: row 0 raw, rows 3/6/9 stations, row 10 demand."""
import json, sys
from pathlib import Path
OUT = Path(__file__).resolve().parent
COLOUR = ["blue", "cyan", "red"]   # the simulator's palette for machine groups 0, 1, 2
R = lambda *c: list(c)

def dummy():
    return {"type": 0, "status": 0, "units": 0, "setupConfig": 0, "procConfig": 0, "setupTime": 0, "displaySetupTime": 0,
            "timeSinceSetup": 0, "procTime": 0, "displayProcTime": 0, "timeSinceProduction": 0, "isDummy": True,
            "childNodes": [], "productionMode": False}

def build(name, cash, fixed, machines, raws, st, dem):
    g = [[dummy() for _ in range(11)] for _ in range(8)]
    for c, cost in raws.items():
        n = dummy(); n["isDummy"] = False; n["cost"] = cost; g[c][0] = n
    for (c, r), (grp, proc, kids) in st.items():
        g[c][r] = {"type": grp, "status": 0, "units": 0, "setupConfig": {"mf": 1000, "mr": 10, "code": 0, "time": 0},
                   "procConfig": {"code": 0, "time": proc}, "setupTime": 0, "displaySetupTime": 0, "timeSinceSetup": 0,
                   "procTime": 0, "displayProcTime": proc, "timeSinceProduction": 0, "isDummy": False,
                   "childNodes": [list(k) for k in kids], "productionMode": False}
    for c, (units, price, src) in dem.items():
        n = dummy(); n.update(isDummy=False, units=units, childNodes=[list(src)], sellingPrice=price, isDemand=True)
        g[c][10] = n
    res = [{"type": i, "colour": COLOUR[i], "setupTimeConfig": {"mf": 1000, "mr": 10, "code": 0, "time": 0}, "num": m}
           for i, m in enumerate(machines)]
    conns = []                                        # same connector rule as Params-390 (links spanning >= 2 rows)
    for c in range(8):
        for r in range(11):
            for cc, rr in g[c][r].get("childNodes", []):
                if r - rr >= 2:
                    xs, ys = 640 + 80 * cc, 530 - 50 * rr
                    if cc == c: conns.append([xs, ys, xs, 530 - 50 * r + 50])
                    else:
                        xt = 640 + 80 * c
                        conns.append([xs, ys, xt + (20 if xs > xt else -20), 530 - 50 * r + 35])
    return {"metadata": {"fileName": name, "fixedExp": fixed, "initCash": cash, "weeks": 1},
            "resourceInfo": res, "processInfo": g, "connectorInfo": conns}

# st: (col,row) -> (machine group, minutes, [inputs]).  Project rule (4 Dec): every coefficient is 1, so no input is repeated.
CASES = {
 # fan-out: ONE shared intermediate A3 feeds three different customers (needs routing decisions)
 "LR4_fanout": dict(cash=10000, fixed=0, machines=(1, 3, 3), raws={0: 10},
    st={(0, 3): (0, 4, [R(0, 0)]),
        (0, 6): (1, 3, [R(0, 3)]), (1, 6): (1, 3, [R(0, 3)]), (2, 6): (1, 3, [R(0, 3)]),
        (0, 9): (2, 2, [R(0, 6)]), (1, 9): (2, 2, [R(1, 6)]), (2, 9): (2, 2, [R(2, 6)])},
    dem={0: (2, 100, R(0, 9)), 1: (3, 70, R(1, 9)), 2: (600, 40, R(2, 9))}, H=40),
 # convergence: one unit of A6 needs A3 + clone-of-A3 (col 2) + B3, each 1 unit (coefficient 1)
 "LR5_coef": dict(cash=10000, fixed=0, machines=(2, 1, 1), raws={0: 10},
    st={(0, 3): (0, 2, [R(0, 0)]), (1, 3): (0, 3, [R(0, 0)]), (2, 3): (0, 2, [R(0, 0)]),
        (0, 6): (1, 4, [R(0, 3), R(2, 3), R(1, 3)]), (0, 9): (2, 2, [R(0, 6)])},
    dem={0: (600, 120, R(0, 9))}, H=50),
 # sell-or-continue: cyan output A6 can be sold directly (45, max 2) OR finished by red (80)
 "LR6_sell_or_continue": dict(cash=10000, fixed=0, machines=(1, 1, 1), raws={0: 10},
    st={(0, 3): (0, 3, [R(0, 0)]), (0, 6): (1, 4, [R(0, 3)]), (0, 9): (2, 3, [R(0, 6)])},
    dem={0: (600, 80, R(0, 9)), 1: (2, 45, R(0, 6))}, H=40),
 # two raws, two customers: left earns more per unit, right earns more per bottleneck minute; fixed expense 200
 "LR7_rates": dict(cash=10000, fixed=200, machines=(2, 1, 1), raws={0: 30, 1: 5},
    st={(0, 3): (0, 3, [R(0, 0)]), (1, 3): (0, 2, [R(1, 0)]),
        (0, 6): (1, 6, [R(0, 3)]), (1, 6): (1, 3, [R(1, 3)]),
        (0, 9): (2, 2, [R(0, 6)]), (1, 9): (2, 2, [R(1, 6)])},
    dem={0: (4, 150, R(0, 9)), 1: (5, 70, R(1, 9))}, H=30),
 # diamond: two blue stations converge into one cyan, which then fans out to two customers; cash binds
 "LR8_diamond_cash": dict(cash=40, fixed=0, machines=(2, 1, 2), raws={0: 10, 1: 10},
    st={(0, 3): (0, 3, [R(0, 0)]), (1, 3): (0, 3, [R(1, 0)]),
        (0, 6): (1, 4, [R(0, 3), R(1, 3)]),
        (0, 9): (2, 2, [R(0, 6)]), (1, 9): (2, 3, [R(0, 6)])},
    dem={0: (3, 100, R(0, 9)), 1: (600, 70, R(1, 9))}, H=45),
 # edge map: A = profitable, B = loses money per unit (price 5 < raw 10), C = pays 1000 but cannot finish within H
 "LR9_edge": dict(cash=10000, fixed=0, machines=(2, 1, 1), raws={0: 10, 1: 10, 2: 10},
    st={(0, 3): (0, 3, [R(0, 0)]), (0, 6): (1, 4, [R(0, 3)]), (0, 9): (2, 2, [R(0, 6)]),
        (1, 3): (0, 3, [R(1, 0)]), (1, 6): (1, 4, [R(1, 3)]), (1, 9): (2, 2, [R(1, 6)]),
        (2, 3): (0, 20, [R(2, 0)]), (2, 6): (1, 25, [R(2, 3)]), (2, 9): (2, 20, [R(2, 6)])},
    dem={0: (600, 100, R(0, 9)), 1: (600, 5, R(1, 9)), 2: (600, 1000, R(2, 9))}, H=60),
}

def draw(name, spec, path):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Ellipse, FancyArrowPatch
    fill = ["#cfdcff", "#c6f3f7", "#ffd0d0"]
    used = sorted({c for c, _ in spec["st"]} | set(spec["raws"]) | set(spec["dem"]))
    X = {c: i * 2.3 for i, c in enumerate(used)}
    Y = lambda r: {0: 0.4, 3: 2.5, 6: 4.6, 9: 6.7, 10: 8.2}[r]
    fig, ax = plt.subplots(figsize=(1.8 + 2.3 * len(used), 6.6), dpi=150); ax.axis("off")
    ax.set_xlim(-2.1, X[used[-1]] + 1.9); ax.set_ylim(-0.7, 9.3)
    P = {}
    for c, cost in spec["raws"].items():
        P[(c, 0)] = (X[c], Y(0)); ax.add_patch(Ellipse(P[(c, 0)], 1.5, 0.8, fc="#c3f0c8", ec="#10303f", lw=1.6))
        ax.text(*P[(c, 0)], f"{chr(65+c)}0\nraw {cost}", ha="center", va="center", fontsize=8)
    for (c, r), (g, proc, kids) in spec["st"].items():
        P[(c, r)] = (X[c], Y(r)); ax.add_patch(Ellipse(P[(c, r)], 1.5, 0.8, fc=fill[g], ec="#10303f", lw=1.6))
        ax.text(*P[(c, r)], f"{chr(65+c)}{r}\n{proc} min", ha="center", va="center", fontsize=8.5)
    for (c, r), (g, proc, kids) in spec["st"].items():
        for k in sorted(set(map(tuple, kids))):
            n = sum(1 for q in kids if tuple(q) == k)
            (xa, ya), (xb, yb) = P[k], P[(c, r)]
            ax.add_patch(FancyArrowPatch((xa, ya + .4), (xb, yb - .4), arrowstyle="-|>", mutation_scale=13, lw=1.6, color="#0b5d8a"))
            if n > 1: ax.text((xa + xb) / 2 + .12, (ya + yb) / 2, f"x{n}", fontsize=9, color="#b00020", fontweight="bold")
    for c, (units, price, src) in spec["dem"].items():
        P[(c, 10)] = (X[c], Y(10)); xs, ys = P[tuple(src)]
        ax.add_patch(FancyArrowPatch((xs, ys + .4), (X[c], Y(10) - .3), arrowstyle="-|>", mutation_scale=13, lw=1.6, color="#2e7d32", ls="--"))
        ax.text(X[c], Y(10), f"sell {chr(65+c)}10\n@{price}, max {units}", ha="center", va="center", fontsize=8,
                bbox=dict(boxstyle="round", fc="#fff6c8", ec="#8a7a00"))
    mach = spec["machines"]
    for g, (lab, col) in enumerate([("blue", "#1f3fbf"), ("cyan", "#00838f"), ("red", "#c62828")]):
        ax.text(-2.05, Y([3, 6, 9][g]), f"{lab}\n{mach[g]} machine{'s' if mach[g] > 1 else ''}", fontsize=8.5, color=col, va="center")
    ax.text(X[used[-1]] / 2, 9.15, f"{name}   |   opening cash {spec['cash']}, fixed {spec['fixed']}, horizon H={spec['H']}", ha="center", fontsize=9.5)
    fig.savefig(path, bbox_inches="tight", facecolor="white"); plt.close(fig)

if __name__ == "__main__":
    for n, sp in CASES.items():
        d = build(n, sp["cash"], sp["fixed"], sp["machines"], sp["raws"], sp["st"], sp["dem"])
        json.dump(d, open(OUT / f"Params-{n}.json", "w"), separators=(",", ":"))
        draw(n, sp, OUT / f"{n}_network.png"); print("wrote", n)
