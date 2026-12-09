import json, sys, os
# Output folder: next to this script (lr_params/), created if missing.
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lr_params")
os.makedirs(OUT, exist_ok=True)

def dummy(t=0):
    return {"type": t, "status": 0, "units": 0, "setupConfig": 0, "procConfig": 0, "setupTime": 0,
            "displaySetupTime": 0, "timeSinceSetup": 0, "procTime": 0, "displayProcTime": 0,
            "timeSinceProduction": 0, "isDummy": True, "childNodes": [], "productionMode": False}

def station(gtype, setup, proc, children):
    return {"type": gtype, "status": 0, "units": 0,
            "setupConfig": {"mf": 1000, "mr": 10, "code": 0, "time": setup},
            "procConfig": {"code": 0, "time": proc},
            "setupTime": 0, "displaySetupTime": 0, "timeSinceSetup": 0,
            "procTime": 0, "displayProcTime": proc, "timeSinceProduction": 0,
            "isDummy": False, "childNodes": children, "productionMode": False}

def raw(cost):
    n = dummy(); n["isDummy"] = False; n["cost"] = cost; return n

def demand(units, price, src):
    return {"type": 0, "status": 0, "units": units, "setupConfig": 0, "procConfig": 0, "setupTime": 0,
            "displaySetupTime": 0, "timeSinceSetup": 0, "procTime": 0, "displayProcTime": 0,
            "timeSinceProduction": 0, "isDummy": False, "childNodes": [src], "productionMode": False,
            "sellingPrice": price, "isDemand": True}

def build(name, setups, init_cash, demand_units=600, price=100, rawcost=10, fixed=0, machines=(2, 1, 1)):
    # grid[col][row]; 8 cols x 11 rows, same shape as Param390
    g = [[dummy() for _ in range(11)] for _ in range(8)]
    g[0][0] = raw(rawcost)                       # A0: the single shared raw material
    # blue layer (machine group 0), row 3
    g[0][3] = station(0, setups[0], 3, [[0, 0]])  # A3  left  blue, proc 3
    g[1][3] = station(0, setups[0], 4, [[0, 0]])  # B3  left  blue, proc 4
    g[2][3] = station(0, setups[0], 3, [[0, 0]])  # C3  right blue, proc 3
    g[3][3] = station(0, setups[0], 4, [[0, 0]])  # D3  right blue, proc 4
    # cyan layer (machine group 1), row 6
    g[0][6] = station(1, setups[1], 5, [[0, 3], [1, 3]])  # A6 left  cyan, proc 5
    g[2][6] = station(1, setups[1], 8, [[2, 3], [3, 3]])  # C6 right cyan, proc 8
    # red layer (machine group 2), row 9
    g[0][9] = station(2, setups[2], 3, [[0, 6]])          # A9 left  red, proc 3
    g[2][9] = station(2, setups[2], 2, [[2, 6]])          # C9 right red, proc 2
    # demand sinks, row 10
    g[0][10] = demand(demand_units, price, [0, 9])        # A10
    g[2][10] = demand(demand_units, price, [2, 9])        # C10
    res = [
        {"type": 0, "colour": "blue",  "setupTimeConfig": {"mf": 1000, "mr": 10, "code": 0, "time": setups[0]}, "num": machines[0]},
        {"type": 1, "colour": "cyan", "setupTimeConfig": {"mf": 1000, "mr": 10, "code": 0, "time": setups[1]}, "num": machines[1]},
        {"type": 2, "colour": "red",  "setupTimeConfig": {"mf": 1000, "mr": 10, "code": 0, "time": setups[2]}, "num": machines[2]},
    ]
    conns = []
    for c, col in enumerate(g):
        for r, n in enumerate(col):
            if n.get("isDummy"): continue
            for cc, rr in n.get("childNodes", []):
                if r - rr >= 2:
                    xs, ys = 640 + 80 * cc, 530 - 50 * rr
                    if cc == c: conns.append([xs, ys, xs, 530 - 50 * r + 50])
                    else:
                        xt = 640 + 80 * c
                        conns.append([xs, ys, xt + (20 if xs > xt else -20), 530 - 50 * r + 35])
    return {"metadata": {"fileName": name, "fixedExp": fixed, "initCash": init_cash, "weeks": 1},
            "resourceInfo": res, "processInfo": g, "connectorInfo": conns}

files = {
    "Params-LR1_base":  build("LR1_base",  (0, 0, 0), 10000),
    "Params-LR2_setup": build("LR2_setup", (2, 0, 0), 10000),
    "Params-LR3_cash":  build("LR3_cash",  (0, 0, 0), 40),
}
for n, d in files.items():
    json.dump(d, open(f"{OUT}/{n}.json", "w"), separators=(",", ":"))
    print("wrote", n)
