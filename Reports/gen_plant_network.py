"""Render an accurate plant-network diagram straight from a simulator params JSON.

Topology (station names, processing minutes, machine groups, BOM edges, raw costs,
sell prices) is decoded by the solver's own loader (engine.gsim_loader.load_param),
so the picture can never drift from what the model actually solves. Colours follow
the simulator palette.

Usage:
    python gen_plant_network.py <params.json> <out.png> [--highlight-group N] [--title "..."]

Examples (run from the repo root):
    python Reports/gen_plant_network.py simulator/default/Params-310.json Reports/net_params310.png
    python Reports/gen_plant_network.py Toy_Test_Models/Params-LR3_cash.json Reports/net_lr3cash.png --highlight-group 1
"""
import sys, argparse
from pathlib import Path
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Ellipse, FancyArrowPatch, Rectangle

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT / "Final_Model"), str(ROOT), str(ROOT / "Per_Unit_Model")):
    if p not in sys.path:
        sys.path.insert(0, p)
from engine.gsim_loader import load_param

FILL = {"blue": "#cfdcff", "cyan": "#c6f3f7", "red": "#ffd0d0", "pink": "#ffd9ec", "brown": "#e8d6c3"}
EDGEC = {"blue": "#1f3fbf", "cyan": "#00838f", "red": "#c62828", "pink": "#c2185b", "brown": "#8d6e63"}
RAW_FILL, SELL_FILL = "#c3f0c8", "#fff2c2"


def topology(params_path):
    inst = load_param(str(params_path))
    groups = {str(getattr(g, "index", gi)): {"machines": getattr(g, "machines", None),
              "colour": getattr(g, "colour", None)} for gi, g in inst.groups.items()}
    stations = {s: {"group": str(st.group), "proc": st.proc,
                    "station_inputs": {i: c for i, c in st.inputs.items() if i in inst.stations},
                    "raw_inputs": {i: c for i, c in st.inputs.items() if i in inst.raws}}
                for s, st in inst.stations.items()}
    raws = {r: {"cost": rw.cost} for r, rw in inst.raws.items()}
    products = {str(d): {"price": getattr(pr, "price", None), "sources": list(getattr(pr, "sources", []))}
                for d, pr in inst.products.items()}
    topo = [s for s in getattr(inst, "topo", []) if s in inst.stations]
    return dict(groups=groups, stations=stations, raws=raws, products=products, topo=topo)


def _layer(name, S, memo):
    if name in memo:
        return memo[name]
    ins = list(S[name]["station_inputs"].keys())
    memo[name] = 0 if not ins else 1 + max(_layer(i, S, memo) for i in ins)
    return memo[name]


def render(topo, out, title, subtitle, highlight_group=None, figw=12, figh=7.2):
    S, G, R, P = topo["stations"], topo["groups"], topo["raws"], topo["products"]
    sell_src = {src: (d, P[d]["price"]) for d, p in P.items() for src in p["sources"]}
    memo = {}
    for s in S:
        _layer(s, S, memo)
    station_col = {s: memo[s] + 1 for s in S}
    sell_col = max(station_col.values()) + 1
    colx = {c: c * 2.15 for c in range(sell_col + 1)}
    cols = {}
    for s in topo["topo"]:
        cols.setdefault(station_col[s], []).append(s)
    pos = {}
    for c, members in cols.items():
        n = len(members)
        for i, s in enumerate(members):
            pos[s] = (colx[c], (i - (n - 1) / 2.0) * 1.9)
    rawpos = {}
    for s, st in S.items():
        for r in st["raw_inputs"]:
            rawpos.setdefault(r, (colx[0] - 0.2, pos[s][1]))
    sellpos = {d: (colx[sell_col], pos[src][1]) for src, (d, _) in sell_src.items()}

    allx = [p[0] for p in list(pos.values()) + list(rawpos.values()) + list(sellpos.values())]
    ally = [p[1] for p in list(pos.values()) + list(rawpos.values()) + list(sellpos.values())]
    fig, ax = plt.subplots(figsize=(figw, figh), dpi=135); ax.axis("off")
    ax.set_xlim(min(allx) - 1.1, max(allx) + 1.7); ax.set_ylim(min(ally) - 1.5, max(ally) + 1.9)

    def arrow(a, b, col, lw=2.0, ls="-"):
        ax.add_patch(FancyArrowPatch((a[0] + 0.78, a[1]), (b[0] - 0.82, b[1]), arrowstyle="-|>",
                     mutation_scale=13, lw=lw, color=col, ls=ls, connectionstyle="arc3,rad=0.03"))
    for s, st in S.items():
        for r in st["raw_inputs"]:
            arrow(rawpos[r], pos[s], "#6b8f72", lw=1.5)
        for i in st["station_inputs"]:
            arrow(pos[i], pos[s], EDGEC.get(G[S[i]["group"]]["colour"], "#555"))
    for src, (d, _) in sell_src.items():
        arrow(pos[src], sellpos[d], "#caa400")
    for r, (x, y) in rawpos.items():
        ax.add_patch(Ellipse((x, y), 1.25, 0.78, fc=RAW_FILL, ec="#2c5c37", lw=1.5))
        ax.text(x, y, f"{r}\n${R[r]['cost']:.0f}", ha="center", va="center", fontsize=7.2)
    for s, (x, y) in pos.items():
        st = S[s]; col = G[st["group"]]["colour"]
        hl = highlight_group is not None and st["group"] == str(highlight_group)
        ax.add_patch(Ellipse((x, y), 1.5, 0.95, fc=FILL.get(col, "#eee"),
                     ec=("#b8860b" if hl else "#30424f"), lw=(3.2 if hl else 1.6)))
        ax.text(x, y + 0.12, s, ha="center", va="center", fontsize=8.6, fontweight="bold")
        ax.text(x, y - 0.22, f"{st['proc']:.0f} min", ha="center", va="center", fontsize=7.0, color="#333")
    for d, (x, y) in sellpos.items():
        ax.add_patch(Ellipse((x, y), 1.4, 0.9, fc=SELL_FILL, ec="#9a7b00", lw=1.6))
        ax.text(x, y, f"sell {d}\n@ {P[d]['price']:.0f}", ha="center", va="center", fontsize=7.4)
    if title:
        ax.text(min(allx) - 1.0, max(ally) + 1.55, title, fontsize=13, fontweight="bold", va="bottom")
    if subtitle:
        ax.text(min(allx) - 1.0, max(ally) + 1.05, subtitle, fontsize=9.0, va="bottom", color="#333")
    bx, by = min(allx) - 1.0, min(ally) - 1.15
    for g in sorted({S[s]["group"] for s in S}, key=lambda g: int(g)):
        c = G[g]["colour"]; m = G[g]["machines"]
        ax.add_patch(Rectangle((bx, by), 0.42, 0.34, fc=FILL.get(c, "#eee"), ec=EDGEC.get(c, "#555"), lw=1.4))
        ax.text(bx + 0.55, by + 0.17, f"{c}  ({m} machine{'s' if m > 1 else ''})", fontsize=8.2, va="center")
        bx += 2.55
    fig.savefig(out, bbox_inches="tight", facecolor="white")
    print("wrote", out, "-", len(S), "stations")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("params"); ap.add_argument("out")
    ap.add_argument("--highlight-group", type=int, default=None)
    ap.add_argument("--title", default=None); ap.add_argument("--subtitle", default="")
    ap.add_argument("--figw", type=float, default=12.0); ap.add_argument("--figh", type=float, default=7.2)
    a = ap.parse_args()
    topo = topology(Path(a.params))
    title = a.title if a.title is not None else Path(a.params).stem
    render(topo, a.out, title, a.subtitle, a.highlight_group, a.figw, a.figh)
