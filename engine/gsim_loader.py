"""
gsim_loader.py -- reads ANY Goldratt-simulator Param file into an optimisation-ready Instance.

Schema read (verified against the six files in process-simulator-v2.github.io/default and
the copies embedded in loadSim.js):

  metadata      : fixedExp (per week), initCash, weeks
  resourceInfo  : one entry per machine group  {type, colour, num, setupTimeConfig{time, mf, mr}}
  processInfo   : [column][row] grid of nodes (column 0 = product A, 1 = B, ...)
                    row 0           raw material  (has "cost", optional "units" = opening stock)
                    rows 1..9       workstations  (have "type" = machine group, "procConfig",
                                    "setupConfig", "units" = opening WIP, "childNodes" = inputs)
                    last row        demand node   ("isDemand", "units" = demand over the whole run,
                                    "sellingPrice", childNodes = the station(s) that feed it)
  childNodes    : the INPUTS of a node, as [column, row] pairs. One unit of every listed input is
                  consumed to start one unit (a repeated pair means a coefficient > 1).

Nothing about Param 390 is hard-coded: stations, products, groups, weeks and costs all come from
the file. Node ids follow the group report's naming: column letter + row, e.g. "A6", "H9".
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

MIN_PER_MACHINE_WEEK = 5 * 8 * 60  # 2,400: capacity = machines x 5 days x 8 h x 60 min


# --------------------------------------------------------------------------- helpers
def _lenient_json(text: str):
    """Strict JSON first; fall back to JS-object literals with unquoted keys (e.g. `weeks: 2`)."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        fixed = re.sub(r"([{,]\s*)([A-Za-z_]\w*)\s*:", r'\1"\2":', text)
        return json.loads(fixed)


def _mean_time(cfg) -> float:
    """Deterministic time, or the MEAN of a normal/exponential time configuration."""
    if cfg is None or cfg == 0:
        return 0.0
    if isinstance(cfg, (int, float)):
        return float(cfg)
    if cfg.get("code", 0) == 0:
        return float(cfg.get("time", 0))
    return float(cfg.get("mean", 0))


def node_name(col: int, row: int) -> str:
    return f"{chr(65 + col)}{row}"


# --------------------------------------------------------------------------- data classes
@dataclass
class Group:
    index: int
    colour: str
    machines: int
    setup: float
    mf: float  # mean time to failure (min)
    mr: float  # mean time to repair (min)

    @property
    def availability(self) -> float:
        return self.mf / (self.mf + self.mr) if (self.mf + self.mr) > 0 else 1.0


@dataclass
class Station:
    id: str
    col: int
    row: int
    group: int
    proc: float          # minutes per unit
    setup: float         # minutes per switch-in
    wip: float           # opening WIP (units sitting in this station's output buffer)
    inputs: dict         # node id -> units consumed per unit produced


@dataclass
class RawMaterial:
    id: str
    col: int
    row: int
    cost: float
    stock: float         # opening stock


@dataclass
class Product:
    id: str              # demand node id, e.g. "A10"
    col: int
    row: int
    demand: float        # units over the WHOLE run (all weeks)
    price: float
    sources: list        # station ids that can supply it


@dataclass
class Instance:
    name: str
    weeks: int
    fixed_expense: float          # per week
    init_cash: float
    groups: dict                  # index -> Group
    stations: dict                # id -> Station
    raws: dict                    # id -> RawMaterial
    products: dict                # id -> Product
    consumers: dict = field(default_factory=dict)   # node id -> {station id: coeff}
    topo: list = field(default_factory=list)        # station ids, upstream first
    setup_conflicts: list = field(default_factory=list)  # (station, station-level setup, group setup): IGNORED, see load_param

    # ---- derived scalars
    @property
    def horizon_minutes(self) -> float:
        return self.weeks * MIN_PER_MACHINE_WEEK

    @property
    def total_fixed(self) -> float:
        return self.weeks * self.fixed_expense

    def group_of(self, sid: str) -> Group:
        return self.groups[self.stations[sid].group]

    def stations_in_group(self, gidx: int):
        return [s for s in self.stations.values() if s.group == gidx]

    # ---- BOM explosion
    def units_needed_per_product(self) -> dict:
        """N[s][d]: gross units of node s needed per unit of finished product d (no WIP netting)."""
        N = {n: {} for n in list(self.stations) + list(self.raws)}
        for d, p in self.products.items():
            need = defaultdict(float)
            for s in p.sources:
                need[s] += 1.0           # upper bound: any source may supply the whole demand
            for sid in reversed(self.topo):  # downstream first
                for inp, a in self.stations[sid].inputs.items():
                    need[inp] += a * need[sid]
            for n, v in need.items():
                if v:
                    N[n][d] = v
        return N

    def unit_material_cost(self) -> dict:
        """Raw-material cost embedded in one unit of every node (RMs: their own cost)."""
        cu = {m: r.cost for m, r in self.raws.items()}
        for sid in self.topo:
            cu[sid] = sum(a * cu[i] for i, a in self.stations[sid].inputs.items())
        return cu

    def reachable_stations(self) -> set:
        """Stations that can influence some demand node."""
        keep = set()
        stack = [s for p in self.products.values() for s in p.sources]
        while stack:
            s = stack.pop()
            if s in keep or s not in self.stations:
                continue
            keep.add(s)
            stack.extend(i for i in self.stations[s].inputs if i in self.stations)
        return keep

    # ---- independent MRP netting (used as a cross-check on the optimiser)
    def mrp_netting(self, served: dict | None = None) -> dict:
        """Top-down requirement explosion netting opening WIP/stock, for given sales (default: full demand).
        Returns production per station, purchases per raw material and the resulting costs."""
        served = served or {d: p.demand for d, p in self.products.items()}
        req = defaultdict(float)
        for d, p in self.products.items():
            if p.sources:
                req[p.sources[0]] += served.get(d, 0.0)
        prod = {}
        for sid in reversed(self.topo):
            st = self.stations[sid]
            prod[sid] = max(0.0, req[sid] - st.wip)
            for inp, a in st.inputs.items():
                req[inp] += a * prod[sid]
        buy = {m: max(0.0, req[m] - r.stock) for m, r in self.raws.items()}
        return {
            "production": prod,
            "purchases": buy,
            "purchase_cost": sum(buy[m] * self.raws[m].cost for m in buy),
        }

    def summary(self) -> str:
        L = [f"Instance {self.name}: {self.weeks} week(s), fixed expense {self.fixed_expense:,.0f}/week, "
             f"opening cash {self.init_cash:,.0f}"]
        L.append(f"  {len(self.stations)} stations, {len(self.raws)} raw materials, {len(self.products)} products")
        for g in self.groups.values():
            L.append(f"  group {g.index} ({g.colour}): {g.machines} machines, setup {g.setup:g} min, "
                     f"MTTF {g.mf:g} / MTTR {g.mr:g} -> availability {g.availability:.4f}")
        return "\n".join(L)


# --------------------------------------------------------------------------- loading
def load_param(src, name: str | None = None) -> Instance:
    """src: path to a Param .json file, a JSON string, or an already-parsed dict."""
    if isinstance(src, dict):
        data = src
    else:
        p = Path(str(src))
        if p.suffix.lower() in ('.json', '.htm', '.html') and not p.exists():
            raise FileNotFoundError(f"Scenario file not found: {p.resolve()}")
        text = p.read_text(encoding="utf-8") if p.exists() else str(src)
        data = _lenient_json(text)
        name = name or (p.stem if p.exists() else None)
    meta = data["metadata"]
    name = name or meta.get("fileName", "param")

    groups = {}
    for r in data["resourceInfo"]:
        cfg = r.get("setupTimeConfig", {})
        groups[r["type"]] = Group(
            index=r["type"], colour=r.get("colour", str(r["type"])), machines=int(r["num"]),
            setup=_mean_time(cfg), mf=float(cfg.get("mf", 0) or 0), mr=float(cfg.get("mr", 0) or 0))

    grid = data["processInfo"]
    stations, raws, products = {}, {}, {}
    pending_children = {}
    conflicts = []
    for c, col in enumerate(grid):
        for r, n in enumerate(col):
            if n.get("isDummy", False):
                continue
            nid = node_name(c, r)
            kids = [node_name(*k) for k in n.get("childNodes", [])]
            if "cost" in n:                                    # raw material
                raws[nid] = RawMaterial(nid, c, r, float(n["cost"]), float(n.get("units", 0)))
            elif n.get("isDemand", False):                     # demand sink
                products[nid] = Product(nid, c, r, float(n.get("units", 0)),
                                        float(n.get("sellingPrice", 0)), kids)
            else:                                              # workstation
                g = n["type"]
                if g not in groups:
                    raise ValueError(f"{nid}: machine type {g} missing from resourceInfo")
                # SETUP IS A MACHINE-GROUP PROPERTY. resourceInfo[g].setupTimeConfig is the single source of truth.
                # A station-level setupConfig is NEVER used for optimisation; if it disagrees with its group's value
                # the disagreement is recorded in inst.setup_conflicts (and reported by load_param callers/tools).
                setup = groups[g].setup
                if n.get("setupConfig") and abs(_mean_time(n.get("setupConfig")) - setup) > 1e-9:
                    conflicts.append((nid, _mean_time(n.get("setupConfig")), setup))
                stations[nid] = Station(nid, c, r, g, _mean_time(n.get("procConfig")), setup,
                                        float(n.get("units", 0)), dict(Counter(kids)))
                pending_children[nid] = kids

    inst = Instance(name=name, weeks=int(meta.get("weeks", 1)), fixed_expense=float(meta.get("fixedExp", 0)),
                    init_cash=float(meta.get("initCash", 0)), groups=groups,
                    stations=stations, raws=raws, products=products)
    inst.setup_conflicts = conflicts
    _validate_and_index(inst)
    return inst


def _validate_and_index(inst: Instance) -> None:
    known = set(inst.stations) | set(inst.raws)
    for sid, st in inst.stations.items():
        for i in st.inputs:
            if i not in known:
                raise ValueError(f"station {sid} lists input {i}, which is not a station or raw material")
    for d, p in inst.products.items():
        for s in p.sources:
            if s not in inst.stations:
                raise ValueError(f"demand {d} is fed by {s}, which is not a station")
    # topological order (Kahn) -- also detects cycles
    indeg = {s: sum(1 for i in st.inputs if i in inst.stations) for s, st in inst.stations.items()}
    cons = defaultdict(dict)
    for sid, st in inst.stations.items():
        for i, a in st.inputs.items():
            cons[i][sid] = a
    ready = sorted(s for s, k in indeg.items() if k == 0)
    order = []
    while ready:
        s = ready.pop(0)
        order.append(s)
        for j in sorted(cons.get(s, {})):
            indeg[j] -= 1
            if indeg[j] == 0:
                ready.append(j)
    if len(order) != len(inst.stations):
        raise ValueError("routing graph has a cycle; the model needs an acyclic bill of materials")
    inst.topo = order
    inst.consumers = dict(cons)


def load_from_loadsim(js_path, param_id: int) -> Instance:
    """Read the copy of a Param file embedded in loadSim.js (ids 101, 310, 312, 350, 360, 390)."""
    lines = Path(js_path).read_text(encoding="utf-8").split("\n")
    pat = re.compile(r"\bid\s*==\s*(\d+)")
    idx = None
    for k, ln in enumerate(lines):
        m = pat.search(ln)
        if m and int(m.group(1)) == param_id:
            idx = k
            break
    if idx is None:
        raise KeyError(f"param id {param_id} not found in {js_path}")
    for ln in lines[idx + 1: idx + 4]:
        if "result" in ln and "{" in ln:
            body = ln[ln.index("{"): ln.rindex("}") + 1]
            return load_param(_lenient_json(body), name=f"Param{param_id}")
    raise ValueError("could not find the JSON literal after the id branch")


if __name__ == "__main__":
    import sys
    inst = load_param(sys.argv[1])
    print(inst.summary())
