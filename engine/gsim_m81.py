"""M8.1 opt-in event scheduler with post-setup consumption and auditable events.

SCIP optimizes aggregate targets only. Detailed dispatch remains heuristic.
Purchases are instantaneous at process start; setup does not reserve materials.
Same-time semantics: completions -> sales -> setup completions -> new dispatch.
This is a testable deterministic policy, NOT proven JavaScript tick parity.
"""
from collections import defaultdict
from dataclasses import dataclass, field
import heapq, math, random
from .gsim_loader import MIN_PER_MACHINE_WEEK


def _requirements(inst, target):
    """Net production required at each station to hit `target` sales per product,
    crediting opening WIP/stock once (via Instance.mrp_netting). Station ids only."""
    return inst.mrp_netting(served=target)['production']

@dataclass
class Result:
    z: float
    revenue: float
    purchases_cost: float
    fixed: float
    end_cash: float
    min_cash: float
    sales: dict
    purchases: dict
    production: dict
    events: list
    completion_min: float
    horizon_min: float
    status: str = 'heuristic_feasible'


def simulate(inst, horizon, target, weights=None, seed=0, balance_strength=1.5,
             urgency_strength=2.0, flow_strength=0.0, wip_penalty=0.0,
             scip_dispatch=False, scip_call_limit=100):
    if horizon <= 0: raise ValueError('horizon must be positive')
    weights = weights or {s: 1.0 for s in inst.stations}
    rng = random.Random(seed)
    wanted = _requirements(inst, target)
    stock = {s: float(st.wip) for s, st in inst.stations.items()}
    stock.update({r: float(raw.stock) for r, raw in inst.raws.items()})
    machines = [(g,n) for g,v in sorted(inst.groups.items()) for n in range(v.machines)]
    state = {m:{'station':None,'phase':'idle','next':None} for m in machines}
    in_flight=defaultdict(int); produced=defaultdict(int); bought=defaultdict(int); sold=defaultdict(int)
    cash=float(inst.init_cash); min_cash=cash; revenue=spend=fixed_paid=0.0
    events=[]; heap=[]; seq=0
    # Shared component consumers; used for inventory-shortage-aware dispatch.
    consumers=defaultdict(list)
    for downstream,st in inst.stations.items():
        for i,c in st.inputs.items():
            if i in inst.stations: consumers[i].append((downstream,c))
    final_sources={src for p in inst.products.values() for src in p.sources}
    def emit(t,kind,**kw):
        events.append(dict(time=float(t),kind=kind,**kw))
    def schedule(t,kind,m,sid):
        nonlocal seq
        seq+=1; heapq.heappush(heap,(float(t),seq,kind,m,sid))
    def sell(t):
        nonlocal cash,revenue
        for d,p in inst.products.items():
            left=int(target.get(d,0)-sold[d])
            for sid in p.sources:
                n=min(left,int(stock[sid]+1e-8))
                if n>0:
                    before=cash; stock[sid]-=n; sold[d]+=n; left-=n
                    revenue+=n*p.price; cash+=n*p.price
                    emit(t,'sale',product=d,station=sid,qty=n,cash_before=before,cash_after=cash)
    def can_start(sid):
        st=inst.stations[sid]
        return all(stock.get(i,0)+1e-8>=c for i,c in st.inputs.items() if i in inst.stations)
    def start(t,m,sid):
        nonlocal cash,spend,min_cash
        st=inst.stations[sid]
        if not can_start(sid): return False
        missing={r:max(0,math.ceil(c-stock[r]-1e-8)) for r,c in st.inputs.items() if r in inst.raws}
        cost=sum(inst.raws[r].cost*n for r,n in missing.items())
        if cost>cash+1e-8: return False
        for r,n in missing.items():
            if n:
                before=cash; cash-=n*inst.raws[r].cost; spend+=n*inst.raws[r].cost
                stock[r]+=n; bought[r]+=n
                emit(t,'purchase',material=r,qty=n,cash_before=before,cash_after=cash)
        for i,c in st.inputs.items():
            stock[i]-=c
            emit(t,'material_consume',machine=list(m),station=sid,material=i,qty=c)
            if stock[i]<-1e-7: raise AssertionError('negative material inventory')
        min_cash=min(min_cash,cash)
        state[m]['phase']='processing'
        finish=t+st.proc
        emit(t,'start',machine=list(m),station=sid,finish=finish)
        schedule(finish,'complete',m,sid)
        return True
    # A ready kit is a set of on-hand inputs sufficient to start one unit.
    # Marginal value of one upstream unit is high when its downstream station
    # is missing that component while its OTHER components are already present.
    def flow_value(sid):
        score = 0.0
        if sid in final_sources:
            for d,p in inst.products.items():
                if sid in p.sources:
                    remaining = max(0, target.get(d,0)-sold[d])
                    if remaining:
                        score += 1.0
            return score
        for downstream,coeff in consumers[sid]:
            remaining = max(0,wanted.get(downstream,0)-produced[downstream]-in_flight[downstream])
            if not remaining: continue
            dst=inst.stations[downstream]
            own=stock[sid]/max(coeff,1)
            other = [stock[i]/c for i,c in dst.inputs.items() if i!=sid and i in inst.stations]
            # Other components already exist: producing this one unlocks a kit.
            kit_pressure = 1.0 if not other or min(other)>=1 else 0.25
            shortage=max(0.0,1.0-own/max(1.0,remaining))
            score += kit_pressure * shortage * min(1.0,remaining/10.0)
        return score

    def priority(sid,m):
        st=inst.stations[sid]
        peers=sum(1 for other in machines if other!=m and other[0]==m[0]
                  and state[other]['phase']!='idle' and state[other]['station']==sid)
        urgency=0
        if sid in final_sources: urgency=1.5+min(st.proc/20.0,2.5)
        else:
            for downstream,c in consumers[sid]:
                remaining=max(0,wanted.get(downstream,0)-produced[downstream]-in_flight[downstream])
                if remaining:
                    urgency=max(urgency,1.5*max(0,1-stock[sid]/max(c*remaining,1)))
        # The penalty is for inventory which has no immediately useful consumer.
        # It is deliberately not a blanket incentive to keep every machine busy.
        excess=max(0,stock[sid]-max(1,wanted.get(sid,0)-produced[sid]))
        return (weights.get(sid,1) + (2 if state[m]['station']==sid else 0)
                -balance_strength*peers + urgency_strength*urgency
                +flow_strength*flow_value(sid)-wip_penalty*excess
                +rng.random()*0.15)

    scip_stats={'calls':0,'solutions':0,'fallbacks':0}
    def eligible(t,m):
        opts=[]
        for sid,st in inst.stations.items():
            if st.group!=m[0] or produced[sid]+in_flight[sid]>=wanted.get(sid,0): continue
            if st.proc<=0 or not can_start(sid): continue
            setup=st.setup if state[m]['station']!=sid else 0
            if t+setup+st.proc>horizon+1e-8: continue
            missing={r:max(0,math.ceil(c-stock[r]-1e-8)) for r,c in st.inputs.items() if r in inst.raws}
            if sum(inst.raws[r].cost*n for r,n in missing.items())>cash+1e-8: continue
            opts.append((priority(sid,m),sid,setup))
        return opts

    def select_scip(t,free):
        # SCIP optimizes a single simultaneous dispatch decision, NOT the full
        # horizon. We cap the number of SCIP solves for practical runtime.
        if not scip_dispatch or len(free)<2 or scip_stats['calls']>=scip_call_limit:
            return None
        try:
            from pyscipopt import Model, quicksum
        except ImportError:
            raise RuntimeError('PySCIPOpt required for --scip-dispatch')
        opts={m:eligible(t,m) for m in free}
        if not any(opts.values()): return None
        scip_stats['calls']+=1
        model=Model('M86_dispatch');model.hideOutput(True)
        model.setParam('limits/time',0.5)
        x={(m,sid):model.addVar(vtype='B',name=f'a_{m[0]}_{m[1]}_{sid}')
           for m in free for _,sid,_ in opts[m]}
        for m in free:
            model.addCons(quicksum(x[m,sid] for _,sid,_ in opts[m])<=1)
        for sid in inst.stations:
            keys=[x[m,sid] for m in free if (m,sid) in x]
            if keys:
                cap=max(0,wanted.get(sid,0)-produced[sid]-in_flight[sid])
                model.addCons(quicksum(keys)<=cap)
        # Reserve enough *currently available* intermediate inventory for
        # simultaneous assignments. Setup may finish later, so actual starts
        # are still rechecked by the event engine.
        for comp in inst.stations:
            terms=[coeff*x[m,sid] for (m,sid) in x
                   for i,coeff in inst.stations[sid].inputs.items() if i==comp]
            if terms:model.addCons(quicksum(terms)<=max(0,stock[comp]))
        # Current cash is a conservative upper bound for new raw purchases.
        # Shared purchases are not netted here, so this may reject valid plans.
        costs=[]
        for (m,sid),var in x.items():
            st=inst.stations[sid]
            cost=sum(inst.raws[r].cost*max(0,math.ceil(c-stock[r]-1e-8))
                     for r,c in st.inputs.items() if r in inst.raws)
            costs.append(cost*var)
        if costs:model.addCons(quicksum(costs)<=max(0,cash))
        score={(m,sid):next(v for v,s,setup in opts[m] if s==sid)
               for (m,sid) in x}
        model.setObjective(quicksum(score[key]*var for key,var in x.items()),'maximize')
        model.optimize()
        if not model.getNSols():
            scip_stats['fallbacks']+=1;return None
        scip_stats['solutions']+=1
        return {m:sid for (m,sid),var in x.items() if model.getVal(var)>0.5}

    def dispatch(t):
        free=[m for m in machines if state[m]['phase']=='idle']
        chosen=select_scip(t,free)
        for m in free:
            if state[m]['phase']!='idle': continue
            options=eligible(t,m)
            if not options: continue
            if chosen is not None:
                if m not in chosen: continue
                picked=next((o for o in options if o[1]==chosen[m]),None)
                if picked is None: continue
                _,sid,setup=picked
            else:
                _,sid,setup=max(options)
            in_flight[sid]+=1
            state[m]['station']=sid
            emit(t,'assignment',machine=list(m),station=sid)
            if setup:
                state[m]['phase']='setup'
                emit(t,'setup_start',machine=list(m),station=sid,duration=setup)
                schedule(t+setup,'setup_complete',m,sid)
            else:
                state[m]['phase']='waiting'
                if not start(t,m,sid): state[m]['phase']='waiting'
    def wake(t):
        # Waiting machines can start as soon as materials/cash become available.
        for m in machines:
            if state[m]['phase']=='waiting':
                sid=state[m]['station']; st=inst.stations[sid]
                if t+st.proc<=horizon+1e-8: start(t,m,sid)
    n_full_weeks=int(horizon//MIN_PER_MACHINE_WEEK)
    charge_times=[MIN_PER_MACHINE_WEEK*(k+1) for k in range(n_full_weeks)]
    if abs(horizon-n_full_weeks*MIN_PER_MACHINE_WEEK)>1e-6: charge_times.append(horizon)
    for t in sorted(set(charge_times)): schedule(t,'fixed',None,None)
    sell(0); dispatch(0)
    while heap:
        t=heap[0][0]
        if t>horizon: break
        batch=[]
        while heap and abs(heap[0][0]-t)<1e-8: batch.append(heapq.heappop(heap))
        # All completions before any other event at same time.
        for _,_,kind,m,sid in batch:
            if kind=='complete':
                state[m]['phase']='idle'; in_flight[sid]-=1; produced[sid]+=1; stock[sid]+=1
                emit(t,'complete',machine=list(m),station=sid,qty=1)
        sell(t)
        for _,_,kind,m,sid in batch:
            if kind=='setup_complete':
                emit(t,'setup_complete',machine=list(m),station=sid)
                state[m]['phase']='waiting'
        # Fixed expenses charged after sales and before starts.
        for _,_,kind,m,sid in batch:
            if kind=='fixed':
                before=cash; cash-=inst.fixed_expense; fixed_paid+=inst.fixed_expense
                emit(t,'fixed',amount=inst.fixed_expense,cash_before=before,cash_after=cash)
                if cash< -1e-8 and t<horizon: return None
        min_cash=min(min_cash,cash)
        if t<horizon:
            wake(t); dispatch(t)
    completion=max((e['time'] for e in events if e['kind']=='sale'),default=0)
    return Result(z=revenue-spend-fixed_paid,revenue=revenue,purchases_cost=spend,
                  fixed=fixed_paid,end_cash=cash,min_cash=min_cash,
                  sales=dict(sold),purchases=dict(bought),production=dict(produced),
                  events=events,completion_min=completion,horizon_min=float(horizon))
