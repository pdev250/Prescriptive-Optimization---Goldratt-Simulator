"""Draws LR_network.png (the LR1-LR3 base network). Colours follow the simulator palette."""
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Ellipse, FancyArrowPatch
from pathlib import Path
fill = {0: "#cfdcff", 1: "#c6f3f7", 2: "#ffd0d0"}
fig, ax = plt.subplots(figsize=(11, 7.2), dpi=120); ax.axis("off"); ax.set_xlim(-0.5, 11.5); ax.set_ylim(-0.8, 9.2)
Y = {0: 0.2, 3: 2.6, 6: 5.0, 9: 7.4}
P = {"A3": (1.6, Y[3]), "B3": (3.8, Y[3]), "C3": (6.2, Y[3]), "D3": (8.4, Y[3]),
     "A6": (2.7, Y[6]), "C6": (7.3, Y[6]), "A9": (2.7, Y[9]), "C9": (7.3, Y[9]), "raw": (5.0, Y[0])}
G = {"A3": 0, "B3": 0, "C3": 0, "D3": 0, "A6": 1, "C6": 1, "A9": 2, "C9": 2}
T = {"A3": 3, "B3": 4, "C3": 3, "D3": 4, "A6": 5, "C6": 8, "A9": 3, "C9": 2}
EDGES = [("raw", "A3"), ("raw", "B3"), ("raw", "C3"), ("raw", "D3"), ("A3", "A6"), ("B3", "A6"),
         ("C3", "C6"), ("D3", "C6"), ("A6", "A9"), ("C6", "C9")]
for a, b in EDGES:
    solid = b in ("A3", "B3", "A6", "A9")
    (xa, ya), (xb, yb) = P[a], P[b]
    ax.add_patch(FancyArrowPatch((xa, ya + .4), (xb, yb - .4), arrowstyle="-|>", mutation_scale=16,
                                 lw=2.4 if solid else 1.6, color="#0b5d8a" if solid else "#8aa4b5",
                                 ls="-" if solid else "--"))
for k, (x, y) in P.items():
    if k == "raw":
        ax.add_patch(Ellipse((x, y), 1.5, 0.8, fc="#c3f0c8", ec="#10303f", lw=1.8))
        ax.text(x, y, "raw\ncost 10", ha="center", va="center", fontsize=10)
    else:
        ax.add_patch(Ellipse((x, y), 1.6, 0.9, fc=fill[G[k]], ec="#10303f", lw=1.8))
        ax.text(x, y, str(T[k]), ha="center", va="center", fontsize=15)
        ax.text(x + 1.0, y, k, fontsize=9, color="#444", va="center")
ax.text(2.7, 8.4, "sell A10 @ 100", ha="center", fontsize=10)
ax.text(7.3, 8.4, "sell C10 @ 100", ha="center", fontsize=10)
for lab, col, y, n in [("blue", "#1f3fbf", Y[3], "2 machines"), ("cyan", "#00838f", Y[6], "1 machine"),
                       ("red", "#c62828", Y[9], "1 machine")]:
    ax.text(10.0, y, f"{lab} group\n{n}", color=col, fontsize=10, va="center")
ax.text(5.75, 9.0, "LR family: numbers = processing minutes. Same price (100) and same COGS (2 raw x 10) on both sides.",
        ha="center", fontsize=10.5)
ax.text(5.75, -0.7, "Bottleneck = the single cyan machine: left needs 5 min/unit, right needs 8 min/unit  ->  best strategy: buy for the LEFT chain only (solid path).",
        ha="center", fontsize=9.5, color="#0b5d8a")
fig.savefig(Path(__file__).resolve().parent / "LR_network.png", bbox_inches="tight", facecolor="white")
