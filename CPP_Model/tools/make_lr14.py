#!/usr/bin/env python3
"""Generate Params-LR14_deep_diamond.json -- a toy case one notch past LR1-LR13.

Structure (deeper than any existing toy): two diamond-merge levels before a single
bottleneck, instead of LR12's one:

    A0 (raw) --> A3, B3 (group0, 2 pooled machines)
    A3 + B3   --> A6, B6 (group1, 2 pooled machines)     <- new: a SECOND pooling level
    A6 + B6   --> A9     (group2, 1 machine, bottleneck)
    A9        --> A12 (demand, sold)

LR12 only pools machines at one level (A3/B3 sharing group0) before a solo bottleneck.
This case pools at TWO levels (group0 AND group1), which is a materially bigger search
space: SCIP must decide, independently, which physical machine handles which job at
*each* of two pooled stages, not just one -- and a tight opening cash balance (60) makes
the early units cash-constrained too, exercising the same y/z timing machinery as
LR3_cash but on a longer, two-level bill of materials.
"""
import json

GROUPS = [
    {"type": 0, "colour": "pink",   "num": 2, "setupTimeConfig": {"mf": 1000, "mr": 10, "code": 0, "time": 0}},
    {"type": 1, "colour": "cyan",   "num": 2, "setupTimeConfig": {"mf": 1000, "mr": 10, "code": 0, "time": 0}},
    {"type": 2, "colour": "orange", "num": 1, "setupTimeConfig": {"mf": 1000, "mr": 10, "code": 0, "time": 0}},
]

def dummy():
    return {"type": 0, "isDummy": True, "childNodes": []}

def station(type_, proc, setup, children):
    return {"type": type_, "status": 0, "units": 0, "childNodes": children, "isDummy": False,
            "productionMode": False,
            "procConfig": {"code": 0, "time": proc},
            "setupConfig": {"mf": 1000, "mr": 10, "code": 0, "time": setup}}

def raw(cost):
    return {"type": 0, "status": 0, "units": 0, "childNodes": [], "isDummy": False,
            "productionMode": False, "cost": cost}

def demand(price, units, children):
    return {"type": 0, "status": 0, "units": units, "childNodes": children, "isDummy": False,
            "productionMode": False, "isDemand": True, "sellingPrice": price}

def build(horizon_hint, init_cash=60, demand_units=15, price=150):
    colA = [dummy() for _ in range(13)]
    colA[0] = raw(cost=8)
    colA[3] = station(0, proc=4, setup=3, children=[[0, 0]])              # A3  <- A0
    colA[6] = station(1, proc=6, setup=4, children=[[0, 3], [1, 3]])      # A6  <- A3,B3
    colA[9] = station(2, proc=8, setup=5, children=[[0, 6], [1, 6]])      # A9  <- A6,B6
    colA[12] = demand(price, demand_units, children=[[0, 9]])             # A12 <- A9

    colB = [dummy() for _ in range(7)]
    colB[3] = station(0, proc=5, setup=3, children=[[0, 0]])              # B3  <- A0
    colB[6] = station(1, proc=7, setup=4, children=[[0, 3], [1, 3]])      # B6  <- A3,B3

    return {
        "metadata": {"fileName": "LR14_deep_diamond", "fixedExp": 0, "initCash": init_cash, "weeks": 1},
        "resourceInfo": GROUPS,
        "processInfo": [colA, colB],
        "connectorInfo": [],
    }

if __name__ == "__main__":
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else "Toy_Test_Models/Params-LR14_deep_diamond.json"
    with open(out, "w") as f:
        json.dump(build(None), f)
    print("wrote", out)
