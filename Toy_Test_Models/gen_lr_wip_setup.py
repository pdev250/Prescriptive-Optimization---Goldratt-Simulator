"""Generates LR10 (opening WIP) and LR11 (machine changeover between two stations).  python gen_lr_wip_setup.py
These two exercise the LEAST-tested paths that matter for Params-390: opening WIP (94 units there) and a real
A->B->A setup changeover on one machine (LR2 only tested same-station carry-over, never an actual switch penalty).
Node coordinates follow the simulator grid: row 0 raw, rows 3/6/9 stations, row 10 demand. (col, row) addressing."""
import json
from pathlib import Path
OUT = Path(__file__).resolve().parent
COLOUR = ["blue", "cyan", "red"]   # the simulator's palette for machine groups 0, 1, 2
R = lambda *c: list(c)


def dummy():
    return {"type": 0, "status": 0, "units": 0, "setupConfig": 0, "procConfig": 0, "setupTime": 0, "displaySetupTime": 0,
            "timeSinceSetup": 0, "procTime": 0, "displayProcTime": 0, "timeSinceProduction": 0, "isDummy": True,
            "childNodes": [], "productionMode": False}


def build(name, cash, fixed, machines, setups, raws, st, dem):
    # st: (col,row) -> (group, proc, [inputs], wip).  setups: group -> setup minutes.
    g = [[dummy() for _ in range(11)] for _ in range(8)]
    for c, cost in raws.items():
        n = dummy(); n["isDummy"] = False; n["cost"] = cost; g[c][0] = n
    for (c, r), (grp, proc, kids, wip) in st.items():
        g[c][r] = {"type": grp, "status": 0, "units": wip,
                   "setupConfig": {"mf": 1000, "mr": 10, "code": 0, "time": setups.get(grp, 0)},
                   "procConfig": {"code": 0, "time": proc}, "setupTime": 0, "displaySetupTime": 0, "timeSinceSetup": 0,
                   "procTime": 0, "displayProcTime": proc, "timeSinceProduction": 0, "isDummy": False,
                   "childNodes": [list(k) for k in kids], "productionMode": False}
    for c, (units, price, src) in dem.items():
        n = dummy(); n.update(isDummy=False, units=units, childNodes=[list(src)], sellingPrice=price, isDemand=True)
        g[c][10] = n
    res = [{"type": i, "colour": COLOUR[i], "setupTimeConfig": {"mf": 1000, "mr": 10, "code": 0, "time": setups.get(i, 0)}, "num": machines[i]}
           for i in range(len(machines))]
    conns = []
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


CASES = {
 # LR10: 4 units of A6 (cyan output) already in inventory at t=0 (raw already sunk -> free units).
 # Red can sell those 4 immediately while cyan keeps producing more. Tests the opening-WIP path end to end.
 "LR10_wip": dict(cash=10000, fixed=0, machines=(2, 1, 1), setups={}, raws={0: 10},
    st={(0, 3): (0, 3, [R(0, 0)], 0), (1, 3): (0, 4, [R(0, 0)], 0),
        (0, 6): (1, 5, [R(0, 3), R(1, 3)], 4), (0, 9): (2, 3, [R(0, 6)], 0)},
    dem={0: (600, 100, R(0, 9))}, H=30),
 # LR11: ONE cyan machine must alternate between A6 and C6; each switch costs 4 min, same-station run is free.
 # Selling both products forces changeovers, so the optimiser should batch same-station units to limit them.
 "LR11_changeover": dict(cash=10000, fixed=0, machines=(2, 1, 2), setups={1: 4}, raws={0: 10},
    st={(0, 3): (0, 3, [R(0, 0)], 0), (1, 3): (0, 3, [R(0, 0)], 0),
        (0, 6): (1, 5, [R(0, 3)], 0), (2, 6): (1, 5, [R(1, 3)], 0),
        (0, 9): (2, 2, [R(0, 6)], 0), (2, 9): (2, 2, [R(2, 6)], 0)},
    dem={0: (3, 100, R(0, 9)), 2: (3, 100, R(2, 9))}, H=45),
}


def draw(name, spec, path):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Ellipse, FancyArrowPatch
    fill = ["#cfdcff", "#c6f3f7", "#ffd0d0"]
    used = sorted({c for c, _ in spec["st"]} | set(spec["raws"]) | set(spec["dem"]))
    X = {c: i * 2.5 for i, c in enumerate(used)}
    Y = lambda r: {0: 0.4, 3: 2.5, 6: 4.6, 9: 6.7, 10: 8.2}[r]
    fig, ax = plt.subplots(figsize=(2.4 + 2.5 * len(used), 6.6), dpi=150); ax.axis("off")
    ax.set_xlim(-2.4, X[used[-1]] + 1.9); ax.set_ylim(-0.7, 9.3)
    Pd = {}
    for c, cost in spec["raws"].items():
        Pd[(c, 0)] = (X[c], Y(0)); ax.add_patch(Ellipse(Pd[(c, 0)], 1.6, 0.8, fc="#c3f0c8", ec="#10303f", lw=1.6))
        ax.text(*Pd[(c, 0)], f"{chr(65+c)}0\nraw {cost}", ha="center", va="center", fontsize=8)
    for (c, r), (g, proc, kids, wip) in spec["st"].items():
        Pd[(c, r)] = (X[c], Y(r)); ax.add_patch(Ellipse(Pd[(c, r)], 1.6, 0.8, fc=fill[g], ec="#10303f", lw=1.6))
        lab = f"{chr(65+c)}{r}\n{proc} min" + (f"\nWIP {wip}" if wip else "")
        ax.text(*Pd[(c, r)], lab, ha="center", va="center", fontsize=8.3)
    for (c, r), (g, proc, kids, wip) in spec["st"].items():
        for k in sorted(set(map(tuple, kids))):
            (xa, ya), (xb, yb) = Pd[k], Pd[(c, r)]
            ax.add_patch(FancyArrowPatch((xa, ya + .4), (xb, yb - .4), arrowstyle="-|>", mutation_scale=13, lw=1.6, color="#0b5d8a"))
    for c, (units, price, src) in spec["dem"].items():
        xs, ys = Pd[tuple(src)]
        ax.add_patch(FancyArrowPatch((xs, ys + .4), (X[c], Y(10) - .3), arrowstyle="-|>", mutation_scale=13, lw=1.6, color="#2e7d32", ls="--"))
        ax.text(X[c], Y(10), f"sell {chr(65+c)}10\n@{price}, max {units}", ha="center", va="center", fontsize=8,
                bbox=dict(boxstyle="round", fc="#fff6c8", ec="#8a7a00"))
    for g, (lab, col) in enumerate([("blue", "#1f3fbf"), ("cyan", "#00838f"), ("red", "#c62828")]):
        extra = f", setup {spec['setups'].get(g, 0)}" if spec["setups"].get(g) else ""
        ax.text(-2.35, Y([3, 6, 9][g]), f"{lab}\n{spec['machines'][g]} m/c{extra}", fontsize=8.3, color=col, va="center")
    ax.text(X[used[-1]] / 2, 9.15, f"{name}   |   cash {spec['cash']}, fixed {spec['fixed']}, H={spec['H']}", ha="center", fontsize=9.5)
    fig.savefig(path, bbox_inches="tight", facecolor="white"); plt.close(fig)


if __name__ == "__main__":
    for n, sp in CASES.items():
        d = build(n, sp["cash"], sp["fixed"], sp["machines"], sp["setups"], sp["raws"], sp["st"], sp["dem"])
        json.dump(d, open(OUT / f"Params-{n}.json", "w"), separators=(",", ":"))
        draw(n, sp, OUT / f"{n}_network.png"); print("wrote", n)
