"""Conservative cell transmission for directed links with explicit effective service.

A link is a sequence of identical reservoirs. All capacities are whole-link totals.
Each update reads the same starting state. A link cannot move an arriving vehicle
through two cells in a single step. External queues keep demand that cannot enter.
"""
from __future__ import annotations

from collections import defaultdict
from csv import writer
from io import StringIO
from math import fsum
import re

from .civil_geometry import (CivilError, count, label, mapping, named,
                            number, positive, require, sequence)


def _id(value):
    require(isinstance(value,str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}",value),
            "Traffic IDs must use 1-40 letters, digits, dots, hyphens or underscores and start alphanumeric")
    return value


def _ticks(value,dt,field,low=1,high=86400):
    seconds=count(value,field,low,high)
    require(seconds%dt==0,f"{field} must be a multiple of the time step")
    return seconds//dt


def _links(items,dt):
    roads={}
    for key,item in named(sequence(items,"links",1,80),"link"):
        _id(key)
        mapping(item,"link","id from to length_m cells free_km_h wave_km_h jam_veh_km capacity_veh_h initial_veh")
        origin=_id(item.get("from"))
        destination=_id(item.get("to"))
        require(origin!=destination,"Give a link distinct endpoints")
        size=count(item.get("cells"),"cells",1,500)
        dx=positive(item.get("length_m"),"length_m",200000)/size
        a=positive(item.get("free_km_h"),"free_km_h",250)*dt/(3.6*dx)
        b=positive(item.get("wave_km_h"),"wave_km_h",250)*dt/(3.6*dx)
        require(max(a,b)<=1+1e-12,f"Link {key} crosses more than one cell per step. Reduce step_s or cells")
        a,b=min(1.,a),min(1.,b)
        storage=positive(item.get("jam_veh_km"),"jam_veh_km",10000)*dx/1000
        limit=positive(item.get("capacity_veh_h"),"capacity_veh_h",100000)*dt/3600
        require(limit*(1/a+1/b)<=storage*(1+1e-12),
                f"Link {key} capacity exceeds the intersection of free and congested branches")
        initial=[number(v,"initial occupancy",0,storage) for v in
                 sequence(item.get("initial_veh"),"initial_veh",size,size)]
        roads[key]={**item,"initial_veh":initial,"cell_m":dx,"cell_storage_veh":storage,
                    "sending_fraction":a,"receiving_fraction":b,"capacity_veh_step":limit}
    return dict(sorted(roads.items()))


def _fractions(data,keys,total):
    mapping(data,"junction shares")
    require(set(data)==set(keys),"Give one share per branch and no extra shares")
    weights={k:positive(data[k],"junction share",1e5) for k in keys}
    amount=fsum(weights.values())
    require(not total or abs(amount-1)<1e-10,"Departure fractions must sum to one")
    return {k:v/amount for k,v in weights.items()}


def _reachable(seed,arcs):
    seen=set(seed)
    todo=list(seed)
    while todo:
        for target in arcs[todo.pop()]:
            if target not in seen:
                seen.add(target)
                todo.append(target)
    return seen


def _nodes(roads,policies):
    incoming=defaultdict(list)
    outgoing=defaultdict(list)
    for key,link in roads.items():
        incoming[link["to"]].append(key)
        outgoing[link["from"]].append(key)
    nodes=sorted(set(incoming)|set(outgoing))
    starts,ends,transfers=[],[],{}
    mapping(policies,"junctions")
    need=set()
    downstream,upstream=defaultdict(set),defaultdict(set)
    for node in nodes:
        before,after=incoming[node],outgoing[node]
        require(len(before)==1 or len(after)==1,
                f"Node {node} needs one incoming or one outgoing link. Split complex junctions explicitly")
        if not before:
            starts+=after
            continue
        if not after:
            ends+=before
            continue
        policy={}
        if max(len(before),len(after))>1:
            need.add(node)
            field="priority" if len(before)>1 else "turns"
            item=mapping(policies.get(node),f"{node} junction policy",field)
            policy=_fractions(item.get(field),before if field=="priority" else after,field=="turns")
        transfers[node]={"incoming":before,"outgoing":after,"shares":policy}
        for a in before:
            for b in after:
                downstream[a].add(b)
                upstream[b].add(a)
    require(need==set(policies),"Give junctions only for merges and diverges")
    require(set(roads)==_reachable(starts,downstream)==_reachable(ends,upstream),
            "Every link needs a path from a source to an exit")
    return starts,ends,transfers


def _demand(spec,starts,dt,steps):
    mapping(spec,"demand")
    require(set(spec)==set(starts),"Supply demand at every source link and nowhere else")
    initial,arrivals={},{}
    for key in starts:
        item=mapping(spec[key],"demand","initial_queue_veh periods")
        initial[key]=number(item.get("initial_queue_veh"),"initial_queue_veh",0,1e6)
        values=[]
        for block in sequence(item.get("periods"),"demand periods",1,steps):
            mapping(block,"demand period","duration_s veh_h")
            n=_ticks(block.get("duration_s"),dt,"demand duration_s")
            require(n+len(values)<=steps,"Demand extends past the study")
            values.extend([number(block.get("veh_h"),"veh_h",0,1e5)*dt/3600]*n)
        require(len(values)==steps,"Demand must cover the full study")
        arrivals[key]=values
    return initial,arrivals


def _service(spec,roads,dt,steps):
    mapping(spec,"traffic plan","id source signals incidents")
    label(spec.get("source"),"plan source")
    signals,restrictions={},{}
    for row in sequence(spec.get("signals",[]),"signals",0,len(roads)):
        mapping(row,"signal","link cycle_s green_start_s green_s")
        key=_id(row.get("link"))
        require(key in roads and key not in signals,"One signal per known link end")
        cycle=_ticks(row.get("cycle_s"),dt,"cycle_s")
        offset=_ticks(row.get("green_start_s"),dt,"green_start_s",0)
        green=_ticks(row.get("green_s"),dt,"green_s",0)
        require(green<=cycle and offset<cycle,"Check green duration and start within cycle")
        signals[key]=(cycle,offset,green)
    for row in sequence(spec.get("incidents",[]),"incidents",0,1000):
        mapping(row,"incident","link after_cell start_s end_s capacity_veh_h")
        key=_id(row.get("link"))
        require(key in roads,"Incident references an unknown link")
        index=count(row.get("after_cell"),"after_cell",1,roads[key]["cells"])
        start=_ticks(row.get("start_s"),dt,"start_s",0)
        end=_ticks(row.get("end_s"),dt,"end_s")
        require(start<end<=steps,"Incident must have a positive duration inside the study")
        flow=number(row.get("capacity_veh_h"),"incident capacity",0,roads[key]["capacity_veh_h"])
        for t in range(start,end):
            series=restrictions.setdefault(t,{})
            require((key,index) not in series,"Two incidents cover the same cell boundary at once")
            series[key,index]=flow*dt/3600
    return signals,restrictions


def _merge(demands,weights,capacity):
    """Allocate spare capacity to unserved branches in proportion to priority."""
    if fsum(demands.values())<=capacity:
        return demands
    open_set=sorted(demands,key=lambda k:demands[k]/weights[k])
    result={}
    for i,k in enumerate(open_set):
        scale=capacity/fsum(weights[j] for j in open_set[i:])
        if demands[k]>=scale*weights[k]:
            for j in open_set[i:]:
                result[j]=min(demands[j],scale*weights[j])
            break
        result[k]=demands[k]
        capacity=max(0.,capacity-demands[k])
    return result


def _route(junction,sending,receiving,flows):
    incoming=junction["incoming"]
    outgoing=junction["outgoing"]
    weights=junction["shares"]
    if len(incoming)>1:
        target=outgoing[0]
        moved=_merge({k:sending[k] for k in incoming},weights,receiving[target])
        flows[target][0]=fsum(moved.values())
        for key,amount in moved.items():
            flows[key][-1]=amount
    elif len(outgoing)>1:
        origin=incoming[0]
        total=min(sending[origin],*(receiving[k]/weights[k] for k in outgoing))
        flows[origin][-1]=total
        for key in outgoing:
            flows[key][0]=total*weights[key]
    else:
        a,b=incoming[0],outgoing[0]
        flows[a][-1]=flows[b][0]=min(sending[a],receiving[b])


def _step(roads,cells,queue,arrivals,ends,junctions,signals,caps,t):
    sending,receiving,flows={},{},{}
    for k,road in roads.items():
        n=cells[k]
        limit=road["capacity_veh_step"]
        send=[min(road["sending_fraction"]*v,limit,caps.get((k,i),limit)) for i,v in enumerate(n,1)]
        recv=[min(road["receiving_fraction"]*(road["cell_storage_veh"]-v),limit) for v in n]
        if k in signals:
            cycle,offset,green=signals[k]
            if (t-offset)%cycle>=green:
                send[-1]=0.
        flows[k]=[0.,*(min(s,r) for s,r in zip(send,recv[1:])),0.]
        sending[k]=send[-1]
        receiving[k]=recv[0]
    for key in queue:
        flows[key][0]=min(queue[key]+arrivals[key][t],receiving[key])
    for key in ends:
        flows[key][-1]=sending[key]
    for junction in junctions.values():
        _route(junction,sending,receiving,flows)
    return flows,sending,receiving


def _row(values,flows,road):
    store=road["cell_storage_veh"]
    after=[v+f-g for v,f,g in zip(values,flows,flows[1:])]
    require(min(after)>=-1e-8 and max(after)<=store+1e-8,"A traffic cell exceeded its storage")
    return [max(0.,min(store,x)) for x in after]


def _simulate(spec,roads,network,dt,steps):
    initial,arrivals,ends,junctions=network
    signals,restrictions=_service(spec,roads,dt,steps)
    cells={k:link["initial_veh"] for k,link in roads.items()}
    queue=initial.copy()
    opening=fsum(fsum(n) for n in cells.values())+fsum(initial.values())
    sources={k:dict(initial_veh=q,peak_veh=q,arrivals_veh=fsum(arrivals[k]),
                    queue_time_veh_s=0.,blocked_s=0) for k,q in queue.items()}
    links={k:dict(initial_veh=fsum(n),entered_veh=0.,left_veh=0.,peak_veh=fsum(n),
                  peak_cell_veh=max(n),vehicle_time_veh_s=0.,delay_veh_s=0.,
                  downstream_limited_s=0) for k,n in cells.items()}
    history=[]
    arrived=departed=delay=worst=0.
    for t in range(steps):
        flows,sending,receiving=_step(roads,cells,queue,arrivals,ends,junctions,signals,
                                      restrictions.get(t,{}),t)
        q_next={}
        for key,q in queue.items():
            q_next[key]=q+arrivals[key][t]-flows[key][0]
            stats=sources[key]
            stats["peak_veh"]=max(stats["peak_veh"],q_next[key])
            stats["queue_time_veh_s"]+=q*dt
            if q_next[key]>1e-9 and receiving[key]<roads[key]["capacity_veh_step"]-1e-9:
                stats["blocked_s"]+=dt
        arrived+=fsum(series[t] for series in arrivals.values())
        departed+=fsum(flows[k][-1] for k in ends)
        delay+=fsum(queue.values())*dt
        after={}
        for key,road in roads.items():
            current=cells[key]
            moved=flows[key]
            after[key]=_row(current,moved,road)
            stats=links[key]
            stats["entered_veh"]+=moved[0]
            stats["left_veh"]+=moved[-1]
            stats["peak_veh"]=max(stats["peak_veh"],fsum(after[key]))
            stats["peak_cell_veh"]=max(stats["peak_cell_veh"],max(after[key]))
            stats["vehicle_time_veh_s"]+=dt*fsum(current)
            # An exit from a cell earns one cell's free travel time.
            lost=dt*fsum(max(0.,v-out/road["sending_fraction"]) for v,out in zip(current,moved[1:]))
            stats["delay_veh_s"]+=lost
            delay+=lost
            if sending[key]>moved[-1]+1e-9:
                stats["downstream_limited_s"]+=dt
        active=fsum(fsum(n) for n in after.values())
        outside=fsum(q_next.values())
        residual=fsum([opening,arrived,-departed,-active,-outside])
        require(abs(residual)<1e-7+1e-10*(opening+arrived),"Traffic conservation failed")
        worst=max(worst,abs(residual))
        history.append(dict(time_s=(t+1)*dt,cells_veh=after,flows_veh=flows,queues_veh=q_next,
                            on_road_veh=active,outside_veh=outside,cumulative_arrivals_veh=arrived,
                            cumulative_exits_veh=departed,cumulative_delay_veh_s=delay))
        cells,queue=after,q_next
    for key,stats in links.items():
        stats["final_veh"]=fsum(cells[key])
        imbalance=stats["initial_veh"]+stats["entered_veh"]-stats["left_veh"]-stats["final_veh"]
        require(abs(imbalance)<1e-7+1e-10*(stats["initial_veh"]+stats["entered_veh"]),
                f"Link {key} conservation failed")
        stats["residual_veh"]=imbalance
    for key,stats in sources.items():
        stats["final_veh"]=queue[key]
    elapsed=fsum(v["vehicle_time_veh_s"] for v in links.values())+fsum(
        v["queue_time_veh_s"] for v in sources.values())
    return dict(plan=spec,initial_veh=opening,arrivals_veh=arrived,exits_veh=departed,
                final_on_road_veh=active,final_outside_veh=outside,max_abs_residual_veh=worst,
                vehicle_time_veh_s=elapsed,delay_veh_s=delay,sources=sources,links=links,steps=history)


def traffic_network(spec):
    """Compare finite-horizon service plans without discarding unmet demand."""
    mapping(spec,"traffic network","source step_s duration_s links junctions demand plans")
    source=label(spec.get("source"),"traffic network source")
    dt=count(spec.get("step_s"),"step_s",1,120)
    steps=_ticks(spec.get("duration_s"),dt,"duration_s")
    roads=_links(spec.get("links"),dt)
    starts,ends,junctions=_nodes(roads,spec.get("junctions",{}))
    plans=list(named(sequence(spec.get("plans"),"traffic plans",1,8),"traffic plan"))
    require(sum(r["cells"] for r in roads.values())*steps*len(plans)<=120000,
            "Traffic study exceeds 120000 cell steps")
    network=(*_demand(spec.get("demand"),starts,dt,steps),ends,junctions)
    results,errors={},[]
    for key,item in plans:
        try:
            _id(key)
            results[key]=_simulate(item,roads,network,dt,steps)
        except CivilError as exc:
            errors.append(dict(id=key,reason=str(exc)))
    return dict(source=source,step_s=dt,duration_s=dt*steps,links=roads,junctions=junctions,
                demand=spec["demand"],exits=ends,plans=results,errors=errors,
                basis=["Counts are continuous vehicle equivalents across all lanes.",
                       "Flows apply over the preceding step. Stocks are end-of-step values.",
                       "Delay is time in source queues and cell time above free movement during the study.",
                       "Residual demand can incur further delay. Exits have no downstream restriction.",
                       "Merges share receiving space by priority. Fixed turns obey first in, first out.",
                       "No field calibration, route choice, signal safety checks or design authority."])


def _csv(header,rows):
    stream=StringIO(newline="")
    table=writer(stream,lineterminator="\n")
    table.writerow(header.split())
    table.writerows(rows)
    return stream.getvalue().encode()


def traffic_files(result):
    """Write one row per time step and one row per cell per time step."""
    plans=result["plans"]
    def outcomes():
        for code,data in plans.items():
            for step in data["steps"]:
                yield (code,step["time_s"],step["on_road_veh"],step["outside_veh"],
                       step["cumulative_arrivals_veh"],step["cumulative_exits_veh"],
                       step["cumulative_delay_veh_s"])

    def movements():
        for code,data in plans.items():
            for step in data["steps"]:
                for key,stocks in step["cells_veh"].items():
                    flows=step["flows_veh"][key]
                    for i,n in enumerate(stocks):
                        yield (code,step["time_s"],key,i+1,n,flows[i],flows[i+1])

    return {"traffic-totals.csv":_csv("plan end_s on_road_veh outside_veh cumulative_arrivals_veh "
                                      "cumulative_exits_veh cumulative_delay_veh_s",outcomes()),
            "traffic-cells.csv":_csv("plan end_s link cell count_veh in_veh out_veh",movements())}
