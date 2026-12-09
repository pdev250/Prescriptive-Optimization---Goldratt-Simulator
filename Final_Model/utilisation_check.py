import sys; import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine.gsim_loader import load_param
from collections import defaultdict
def util(inst, week_min=2400.0, wip=True):
    """Per-group load (processing minutes, no setup) to meet full demand, and utilisation = load / (machines * week_min)."""
    req=defaultdict(float)
    for d,p in inst.products.items():
        for s in p.sources: req[s]+=p.demand   # (each product has one source here)
    prod={}
    for sid in reversed(inst.topo):
        r=req[sid]; w=inst.stations[sid].wip if wip else 0.0
        prod[sid]=max(0.0,r-w)
        for i,a in inst.stations[sid].inputs.items(): req[i]+=a*prod[sid]
    load=defaultdict(float)
    for sid,u in prod.items(): load[inst.stations[sid].group]+=u*inst.stations[sid].proc
    return {g:(load[g], load[g]/(inst.groups[g].machines*week_min)) for g in inst.groups}, prod
if __name__=='__main__':
    # Usage: python Final_Model/utilisation_check.py [Params file] [--minutes N]
    # No solve is run. Load = processing minutes for the plant's FULL stated demand (setups excluded).
    # Without arguments it reproduces the stored Params-390_G50at80 week table (2400 min).
    import argparse
    ap=argparse.ArgumentParser(description="Utilisation U = load / (machines x minutes) from the plant data only; no solver.")
    ap.add_argument("file", nargs="?", default=None, help="Params file (default: data/Params-390_G50at80.json)")
    ap.add_argument("--minutes", type=float, default=2400.0, help="horizon in minutes (default 2400, the 5-day week)")
    a=ap.parse_args()
    root=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path=a.file or os.path.join(root,'data/Params-390_G50at80.json')
    inst=load_param(path)
    print("Plant file:", os.path.basename(path), "| horizon", a.minutes, "min | load for the full stated demand")
    for w in (False,True):
        u,_=util(inst,week_min=a.minutes,wip=w); print('WIP netted' if w else 'no WIP', {g:(round(l),round(x,3)) for g,(l,x) in u.items()})
