"""Generate a valid Goldratt Param .json from a compact node spec (so the grid/dummy format is correct
by construction). Nodes are placed at explicit [col,row]; everything else is a dummy. childNodes are
[col,row] input refs -- repeat a ref for coefficient > 1. Row 0 of a column is raw (needs 'cost')."""
import json, sys

def build(spec):
    maxc = max(n["cr"][0] for n in spec["nodes"]) + 1
    maxr = max(n["cr"][1] for n in spec["nodes"]) + 1
    grid = [[{"type":0,"isDummy":True,"childNodes":[]} for _ in range(maxr)] for _ in range(maxc)]
    for n in spec["nodes"]:
        c,r = n["cr"]; node={"type":n.get("group",0),"status":0,"units":n.get("units",0),
            "childNodes":[list(k) for k in n.get("inputs",[])],"isDummy":False,"productionMode":False}
        if n["kind"]=="raw": node["cost"]=n["cost"]
        elif n["kind"]=="demand":
            node["isDemand"]=True; node["sellingPrice"]=n["price"]
        else:
            g=n["group"]; node["procConfig"]={"code":0,"time":n["proc"]}
            node["setupConfig"]={"mf":1000,"mr":10,"code":0,"time":n.get("setup",0)}
        grid[c][r]=node
    out={"metadata":{"fileName":spec["name"],"fixedExp":spec.get("fixedExp",0),
            "initCash":spec["initCash"],"weeks":spec.get("weeks",1)},
         "resourceInfo":[{"type":i,"colour":g.get("colour",f"g{i}"),"num":g["num"],
            "setupTimeConfig":{"mf":1000,"mr":10,"code":0,"time":g.get("setup",0)}}
            for i,g in enumerate(spec["groups"])],
         "processInfo":grid,"connectorInfo":[]}
    return out

if __name__=="__main__":
    spec=json.load(open(sys.argv[1])); json.dump(build(spec),open(sys.argv[2],"w")); print("wrote",sys.argv[2])
