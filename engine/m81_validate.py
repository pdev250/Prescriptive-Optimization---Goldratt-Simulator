"""Independent chronological validator for M8.1's richer trace.
Does not certify equivalence with the original JavaScript simulator.
"""
from collections import defaultdict

def validate(inst, result):
    events=result['events'] if isinstance(result,dict) else result.events
    errors=[]; eps=1e-7
    stock={s:float(st.wip) for s,st in inst.stations.items()}
    stock.update({r:float(raw.stock) for r,raw in inst.raws.items()})
    cash=float(inst.init_cash); low=cash; rev=spend=fixed=0
    machine_state={}; last_station={}; sales=defaultdict(int); purchases=defaultdict(int); production=defaultdict(int)
    kits=defaultdict(lambda:defaultdict(float))
    last=-float('inf')
    def fail(i,msg): errors.append(f'event {i}: {msg}')
    for i,e in enumerate(events):
        t=float(e['time']); kind=e['kind']
        if t<last-eps: fail(i,'timestamps not ordered')
        last=max(last,t)
        if t>result['horizon_min']+eps if isinstance(result,dict) else t>result.horizon_min+eps:
            fail(i,'event beyond horizon')
        m=tuple(e['machine']) if 'machine' in e else None
        sid=e.get('station')
        if kind=='assignment':
            if machine_state.get(m,('idle',))[0] not in ('idle',): fail(i,'assignment while occupied')
            if m[0] not in inst.groups or m[1]>=inst.groups[m[0]].machines: fail(i,'invalid machine')
            if sid not in inst.stations or inst.stations[sid].group!=m[0]: fail(i,'machine/station incompatible')
            # A setup is owed whenever this machine's last configured station differs from the new one
            # (including its very first assignment, where last_station is None) -- mirrors gsim_m81's own
            # `setup = st.setup if state[m]['station'] != sid else 0`. Recorded here so start/material_consume
            # below can refuse to proceed until that owed setup has actually been completed.
            required_setup = inst.stations[sid].setup if last_station.get(m) != sid else 0.0
            last_station[m] = sid
            machine_state[m]=('assigned',sid,t,required_setup)
        elif kind=='setup_start':
            st=machine_state.get(m,())
            if st[0:2]!=('assigned',sid): fail(i,'setup without assignment')
            elif abs(float(e['duration'])-st[3])>eps:
                fail(i,f'setup duration {e["duration"]:g} does not match the {st[3]:g} min this station/machine owes')
            machine_state[m]=('setup',sid,t,float(e['duration']))
        elif kind=='setup_complete':
            st=machine_state.get(m,())
            if not st or st[0]!='setup' or st[1]!=sid or abs(t-st[2]-st[3])>eps: fail(i,'invalid setup completion')
            machine_state[m]=('ready',sid,t)
        elif kind=='purchase':
            r=e['material']; n=e['qty']
            if r not in inst.raws or n<0: fail(i,'invalid purchase')
            else:
                before=cash; cash-=n*inst.raws[r].cost; spend+=n*inst.raws[r].cost
                stock[r]+=n; purchases[r]+=n
                if cash<-eps: fail(i,'cash negative after purchase')
                if abs(e['cash_before']-before)>eps or abs(e['cash_after']-cash)>eps: fail(i,'purchase cash mismatch')
        elif kind=='material_consume':
            st=machine_state.get(m,())
            # Multiple material_consume records precede one start; assigned/ready persists. Direct from
            # 'assigned' is only legal when no setup was owed (required_setup==0, recorded at assignment) --
            # otherwise the machine must have actually completed setup_start/setup_complete first ('ready').
            ok = st[0:2]==('ready',sid) or (st[0:2]==('assigned',sid) and len(st)>3 and st[3]<=eps)
            if not ok:
                fail(i,'material consumed before an owed setup was completed')
            r=e['material']; n=e['qty']
            if r not in inst.stations[sid].inputs or abs(n-inst.stations[sid].inputs[r])>eps: fail(i,'invalid BOM consumption')
            stock[r]-=n
            kits[m][r]+=n
            if stock[r]<-eps: fail(i,f'negative stock {r}')
        elif kind=='start':
            st=machine_state.get(m,())
            ok = st[0:2]==('ready',sid) or (st[0:2]==('assigned',sid) and len(st)>3 and st[3]<=eps)
            if not ok: fail(i,'start before an owed setup was completed')
            if abs(e['finish']-t-inst.stations[sid].proc)>eps: fail(i,'wrong processing duration')
            required=inst.stations[sid].inputs
            if set(kits[m])!=set(required) or any(abs(kits[m].get(r,0)-n)>eps for r,n in required.items()):
                fail(i,'incomplete or duplicate material-consumption kit')
            kits[m].clear()
            machine_state[m]=('processing',sid,float(e['finish']))
        elif kind=='complete':
            st=machine_state.get(m,())
            if not st or st[0]!='processing' or st[1]!=sid or abs(st[2]-t)>eps: fail(i,'invalid completion or machine overlap')
            machine_state[m]=('idle',sid,t); stock[sid]+=e['qty']; production[sid]+=e['qty']
        elif kind=='sale':
            d=e['product']; n=e['qty']; p=inst.products[d]
            if sid not in p.sources: fail(i,'invalid sale source')
            stock[sid]-=n; sales[d]+=n
            if stock[sid]<-eps: fail(i,'sale exceeds inventory')
            if sales[d]>p.demand+eps: fail(i,'sale exceeds demand')
            before=cash; cash+=n*p.price; rev+=n*p.price
            if abs(e['cash_before']-before)>eps or abs(e['cash_after']-cash)>eps: fail(i,'sale cash mismatch')
        elif kind=='fixed':
            before=cash; cash-=e['amount']; fixed+=e['amount']
            if abs(e['cash_before']-before)>eps or abs(e['cash_after']-cash)>eps: fail(i,'fixed cash mismatch')
        else: fail(i,f'unknown event {kind}')
        low=min(low,cash)
    get=(lambda k: result[k]) if isinstance(result,dict) else (lambda k:getattr(result,k))
    for key,calc in [('z',rev-spend-fixed),('revenue',rev),('purchases_cost',spend),('fixed',fixed),('end_cash',cash),('min_cash',low)]:
        if abs(calc-get(key))>eps: errors.append(f'aggregate {key} mismatch')
    if dict(sales)!={k:v for k,v in get('sales').items() if v}: errors.append('sales totals mismatch')
    if dict(production)!={k:v for k,v in get('production').items() if v}: errors.append('production totals mismatch')
    if dict(purchases)!={k:v for k,v in get('purchases').items() if v}: errors.append('purchases totals mismatch')
    return {'ok':not errors,'issues':errors,'events':len(events),'last_sale':max((e['time'] for e in events if e['kind']=='sale'),default=0),
            'warning':'Python M8.1 event semantics checked; JavaScript tick parity NOT certified.'}
