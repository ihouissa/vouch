"""Finite storm events, discrete travel times and level-pool storage routing.

The inflow is piecewise constant. Within each rating segment, Q is affine
in stored volume. The continuity equation is integrated analytically up to
the next rating or inflow change. No pipe or river backwater is inferred.
"""
from __future__ import annotations

from bisect import bisect_left,bisect_right
from collections import defaultdict
import csv
from io import StringIO
from math import expm1,fsum,inf,log1p

from .civil_geometry import (EPS,CivilError,area,assert_area,bounds,clip,count,integral,label,
                             mapping,named,number,overlaps,pairs,partition,positive,require,
                             ring,sequence,split)
from .civil_water import cover_profile


def _catchments(records,frame):
    records=list(named(records,"catchments",128))
    require(records,"Declare at least one catchment")
    shapes=[]
    details={}
    travel=defaultdict(list)
    for key,spec in records:
        mapping(spec,"catchment","id source area_m2 boundary coefficient lags")
        source=label(spec.get("source"),"catchment source")
        require(("boundary" in spec)!=("area_m2" in spec),"Supply a boundary or an area per catchment")
        if "boundary" in spec:
            poly=ring(spec["boundary"],"catchment")
            frame.check(poly)
            a=area(poly)
            parts=partition(poly)
            box=bounds(poly)
            for old,prior in shapes:
                if overlaps(box,old):
                    require(not any(area(clip(p,q))>1e-8 for p in parts for q in prior),
                            "Catchments must not overlap")
            shapes.append((box,parts))
        else:
            a=positive(spec["area_m2"],"catchment area")
        coefficient=number(spec.get("coefficient"),"runoff coefficient",0,1)
        lag={}
        for row in sequence(spec.get("lags"),"lag fractions",1,64):
            mapping(row,"lag","delay_s fraction")
            delay=count(row.get("delay_s"),"delay_s",0,1000000)
            require(delay not in lag,"Repeated catchment delay")
            lag[delay]=positive(row.get("fraction"),"lag fraction",1)
            travel[delay].append(a*coefficient*lag[delay])
        require(abs(fsum(lag.values())-1)<=1e-10,"Lag fractions must sum to one")
        details[key]=dict(source=source,area_m2=a,coefficient=coefficient,effective_area_m2=a*coefficient,
                          basis="polygon" if "boundary" in spec else "declared",lags=spec["lags"])
    return details,{t:fsum(a) for t,a in travel.items()}


def _event(spec,frame):
    source=label(spec.get("source"),"event source")
    direct="inflow" in spec
    require(direct!=("rain" in spec),"Declare either rainfall or direct inflow")
    tail=count(spec.get("tail_s"),"tail_s",0,31536000)
    if direct:
        require("catchments" not in spec,"Direct inflow already includes catchment response")
        details,travel={},{0:1.}
        key,field="inflow","flow_m3_s"
    else:
        details,travel=_catchments(spec.get("catchments"),frame)
        key,field="rain","intensity_mm_h"
    times=defaultdict(dict)
    durations=sequence(spec[key],key,1,4096)
    require((len(durations)+1)*len(travel)<=50000,"Reduce the number of storm blocks or lag times")
    t=0
    totals=[]
    for block in durations:
        mapping(block,key,"duration_s "+field if direct else "duration_s intensity_mm_h depth_mm")
        interval=count(block.get("duration_s"),"duration_s",1,31536000)
        if not direct and "depth_mm" in block:
            require("intensity_mm_h" not in block,"Supply rain depth or intensity per block")
            depth=number(block["depth_mm"],"depth_mm",0,1e6)
            rate=depth/(1000*interval)
            require(rate<=10000/3600000,"Check rain depth, units and duration")
        else:
            value=number(block.get(field),field,0,1e6 if direct else 10000)
            rate=value if direct else value/3600000
        for delay,weight in travel.items():
            times[t+delay][delay]=weight*rate
        totals.append(interval*rate)
        t+=interval
    require(t+tail+max(travel)<=31536000,"Reduce the storm and drawdown period to one year")
    for delay in travel:
        times[t+delay][delay]=0.
    times.setdefault(0,{})
    end=t+max(travel)+tail
    times.setdefault(end,{})
    event_times=sorted(times)
    require(len(event_times)<=10000,"Reduce distinct storm changes")
    active={}
    blocks=[]
    for start,finish in zip(event_times,event_times[1:]):
        active.update(times[start])
        blocks.append(dict(start_s=start,end_s=finish,inflow_m3_s=fsum(active.values())))
    volume=fsum((b["end_s"]-b["start_s"])*b["inflow_m3_s"] for b in blocks)
    peak=max(blocks,key=lambda b:b["inflow_m3_s"])
    result=dict(source=source,kind=key,blocks=blocks,forcing_duration_s=t,tail_s=tail,end_s=end,
                peak_m3_s=peak["inflow_m3_s"],peak_start_s=peak["start_s"],inflow_m3=volume)
    total=fsum(totals)
    if not direct:
        for item in details.values():
            item.update(runoff_m3=total*item["effective_area_m2"],rain_m3=total*item["area_m2"])
        rainfall=fsum(d["rain_m3"] for d in details.values())
        expected=fsum(d["runoff_m3"] for d in details.values())
        result.update(catchments=details,rainfall_mm=total*1000,rainfall_m3=rainfall,
                      unrouted_losses_m3=rainfall-expected)
    else:
        expected=total
    residual=volume-expected
    require(abs(residual)<=max(1e-8,expected*1e-9),"Travel-time volume balance failed")
    return result|dict(input_residual_m3=residual)


def _pool(terrain,frame,data,rating):
    """Integrate a horizontal water surface against every measured face.

    V(z) is convex. Its one-sided slopes are wetted areas. For a secant
    spanning dz, the maximum error is bounded by dz * (A_hi - A_lo) / 4.
    """
    mapping(data,"terrain storage","source boundary sides uniform_level storage_tolerance_m3")
    source=label(data.get("source"),"terrain storage source")
    require(terrain is not None,"A survey is required for terrain storage")
    require(data.get("uniform_level") is True,"Explicitly confirm a connected level pool assumption")
    sides=data.get("sides")
    require(sides in ("vertical","closed_rim"),"Declare vertical sides or a closed surveyed rim")
    tolerance=positive(data.get("storage_tolerance_m3"),"storage tolerance")
    polygon=ring(data.get("boundary"),"pool boundary")
    frame.check(polygon)
    fragments=[f for p in partition(polygon) for f in terrain.overlay(p)]
    assert_area(area(polygon),fsum(area(f.polygon) for f in fragments),"Pond coverage")
    minimum=min(f.ground(p) for f in fragments for p in f.polygon)
    require(abs(rating[0][0]-minimum)<=EPS,"First rating level must equal the lowest pond point")
    rim=min(cover_profile(terrain,(*a,0.),(*b,0.))["cover_m"] for a,b in pairs(polygon))
    if sides=="closed_rim":
        require(rim>=rating[-1][0]-EPS,"Survey boundary falls below the stated basin rim")
    measurements={}
    def stage(z):
        if z in measurements:
            return measurements[z]
        require(len(measurements)<1024 and (len(measurements)+1)*len(fragments)<=1000000,
                "Refine a smaller terrain patch or use a separately checked rating curve")
        upper,lower,values=[],[],[]
        for f in fragments:
            depth=lambda p:z-f.ground(p)
            wet,_=split(f.polygon,depth,0)
            if not wet:
                continue
            a=area(wet)
            upper.append(a)
            values.append(max(0.,integral(wet,depth)))
            if max(map(depth,wet))>0:
                lower.append(a)
        value=fsum(values)
        if z==rating[0][0]:
            value=0.
        measurements[z]=value,fsum(upper),fsum(lower)
        return measurements[z]
    curve=[(rating[0][0],0.,rating[0][1])]
    errors=[]
    intervals=list(reversed(list(zip(rating,rating[1:]))))
    while intervals:
        (a,u),(b,v)=intervals.pop()
        _,wet_a,_=stage(a)
        volume,_,wet_b=stage(b)
        bound=(b-a)*max(0.,wet_b-wet_a)/4
        if bound>tolerance:
            mid=(a+b)/2
            require(a<mid<b,"Storage tolerance exceeds numerical resolution")
            centre=(mid,(u+v)/2)
            intervals.extend([(centre,(b,v)),((a,u),centre)])
            continue
        errors.append(bound)
        curve.append((b,volume,v))
    return curve,dict(source=source,sides=sides,surveyed_edge_min_m=rim,minimum_m=minimum,
                      area_m2=area(polygon),faces=len(fragments),uniform_level=True,
                      storage_tolerance_m3=tolerance,maximum_interpolation_bound_m3=max(errors),
                      supplied_levels=len(rating),refined_levels=len(curve))


def _curve(spec,frame,terrain):
    generated="terrain_storage" in spec
    rows=[]
    for item in sequence(spec.get("curve"),"rating curve",2,512):
        mapping(item,"rating","level_m outflow_m3_s" if generated else "level_m outflow_m3_s storage_m3")
        z=number(item.get("level_m"),"level_m",-12000,12000)
        q=number(item.get("outflow_m3_s"),"outflow_m3_s",0,1e6)
        if rows:
            require(z-rows[-1][0]>=1e-7,"Use strictly increasing rating levels")
            require(q>=rows[-1][-1],"Use non-decreasing outflows")
        if generated:
            rows.append((z,q))
        else:
            rows.append((z,number(item.get("storage_m3"),"storage_m3",0,1e12),q))
    require(rows[-1][0]==number(spec.get("rim_m"),"rim_m",-12000,12000),
            "Last rating level must equal the stated rim")
    info=None
    if generated:
        rows,info=_pool(terrain,frame,spec["terrain_storage"],rows)
    require(rows[0][1]==rows[0][2]==0,"Start at zero stored water and zero release")
    for first,second in zip(rows,rows[1:]):
        require(second[1]-first[1]>=1e-9,"Use strictly increasing storage volumes")
    return rows,info


def _interpolate(x,ab,uv):
    a,b=ab
    low,high=uv
    if x==a:
        return low
    if x==b:
        return high
    return low+(high-low)*(x-a)/(b-a)


def _means(k,dt):
    """Mean exponential and its complement, including small-slope limits."""
    h=k*dt
    if h<1e-4:
        psi=h*(.5+h*(-1/6+h*(1/24-h/120)))
        return 1-psi,psi
    phi=-expm1(-h)/h
    return phi,1-phi


def _route(curve,initial,blocks):
    heights,volumes,rates=map(tuple,zip(*curve))
    require(heights[0]<=initial<=heights[-1],"Initial level lies outside the rating")
    i=max(0,bisect_left(heights,initial)-1)
    storage=_interpolate(initial,heights[i:i+2],volumes[i:i+2])
    opening=peak=storage
    at=0.
    timeline=[]
    for block in blocks:
        t=block["start_s"]
        remaining=float(block["end_s"]-t)
        inflow=block["inflow_m3_s"]
        while remaining>0:
            require(len(timeline)<20000,"Reduce the routing timeline")
            i=min(len(volumes)-2,bisect_right(volumes,storage)-1)
            q=_interpolate(storage,volumes[i:i+2],rates[i:i+2])
            z=_interpolate(storage,volumes[i:i+2],heights[i:i+2])
            net=inflow-q
            dt=remaining
            excess=0.
            if storage==volumes[-1] and net>0:
                # Water beyond the supplied rim has no defined path.
                # Keep the residual separate from the controlled outlet.
                excess=net*dt
                released=q*dt
                finish=storage
                k=0.
            elif net==0:
                released=q*dt
                finish=storage
                k=0.
            else:
                if net<0 and storage==volumes[i]:
                    i-=1
                require(0<=i<len(volumes)-1,"Invalid rating interval")
                target=volumes[i+1] if net>0 else volumes[i]
                k=(rates[i+1]-rates[i])/(volumes[i+1]-volumes[i])
                time=(target-storage)/net
                if k:
                    fraction=k*time
                    time=inf if fraction>=1 else -log1p(-fraction)/k
                require(time>0,"Invalid routing step")
                # An exact change at the block end can round just before
                # it, leaving a final interval below timestamp precision.
                if t+time==block["end_s"]:
                    time=remaining
                dt=min(dt,time)
                phi,psi=_means(k,dt)
                finish=target if dt==time else storage+net*dt*phi
                finish=min(volumes[i+1],max(volumes[i],finish))
                released=dt*(q+net*psi if net>0 else inflow-net*phi)
            level=_interpolate(finish,volumes[i:i+2],heights[i:i+2])
            end_q=_interpolate(finish,volumes[i:i+2],rates[i:i+2])
            error=fsum((inflow*dt,storage,-released,-finish,-excess))
            require(abs(error)<=max(1e-8,1e-10*max(storage,finish,inflow*dt)),
                    "Local stormwater continuity check failed")
            end_time=block["end_s"] if dt==remaining else t+dt
            require(end_time>t,"Rating transition is below the recorded time resolution")
            timeline.append(dict(start_s=t,end_s=end_time,duration_s=dt,inflow_m3_s=inflow,
                                 initial_level_m=z,final_level_m=level,initial_storage_m3=storage,
                                 final_storage_m3=finish,initial_outflow_m3_s=q,final_outflow_m3_s=end_q,
                                 release_m3=released,uncontained_m3=excess,slope_per_s=k,residual_m3=error))
            storage=finish
            if storage>peak:
                peak=storage
                at=end_time
            t=end_time
            remaining-=dt
    record=max(timeline,key=lambda item:item["final_storage_m3"])
    highest=record["final_level_m"] if peak>opening else initial
    peak_flow=max(timeline[0]["initial_outflow_m3_s"],max(r["final_outflow_m3_s"] for r in timeline))
    return dict(timeline=timeline,peak_at_s=at,peak_storage_m3=peak,peak_level_m=highest,
                peak_controlled_release_m3_s=peak_flow,opening_storage_m3=opening,closing_storage_m3=storage,
                release_m3=fsum(r["release_m3"] for r in timeline),
                uncontained_m3=fsum(r["uncontained_m3"] for r in timeline))


def _basin(spec,frame,terrain,event):
    mapping(spec,"basin","id source curve terrain_storage initial_level_m rim_m "
            "required_freeboard_m max_release_m3_s")
    source=label(spec.get("source"),"basin source")
    freeboard=number(spec.get("required_freeboard_m"),"required freeboard",0,1000)
    discharge=number(spec.get("max_release_m3_s"),"release limit",0,1e6)
    curve,terrain_info=_curve(spec,frame,terrain)
    start=number(spec.get("initial_level_m"),"initial_level_m",-12000,12000)
    result=_route(curve,start,event["blocks"])
    residual=fsum([event["inflow_m3"],result["opening_storage_m3"],-result["release_m3"],
                   -result["uncontained_m3"],-result["closing_storage_m3"]])
    require(abs(residual)<=max(1e-8,(event["inflow_m3"]+result["opening_storage_m3"])*1e-9),
            "Whole-event storage continuity failed")
    margin=curve[-1][0]-result["peak_level_m"]
    flags=[]
    if result["uncontained_m3"]>0:
        flags.append("water above basin rim")
    if margin<freeboard-EPS:
        flags.append("freeboard")
    if result["peak_controlled_release_m3_s"]>discharge+1e-10:
        flags.append("controlled release")
    result.update(source=source,rim_m=curve[-1][0],capacity_m3=curve[-1][1],
                  freeboard_at_peak_m=margin,required_freeboard_m=freeboard,max_release_m3_s=discharge,
                  flags=flags,volume_residual_m3=residual,
                  rating=[dict(level_m=z,storage_m3=s,outflow_m3_s=q) for z,s,q in curve])
    if terrain_info:
        result["terrain_storage"]=terrain_info
    return result


def stormwater(spec,frame,terrain=None,watershed=None):
    frame.check_terrain(terrain)
    mapping(spec,"stormwater","source tail_s inflow rain catchments basins terrain_runoff")
    if "terrain_runoff" in spec:
        from .civil_watershed import rainfall_input
        require("catchments" not in spec and "inflow" not in spec,
                "Terrain runoff cannot be combined with other catchments or direct inflow")
        catchment,receipt=rainfall_input(spec["terrain_runoff"],watershed)
        spec=spec|dict(catchments=[catchment])
    event=_event(spec,frame)
    if "terrain_runoff" in spec:
        event["terrain_runoff"]=receipt
        event["catchments"][catchment["id"]]["basis"]="raster watershed"
    results={}
    row_count=0
    errors=[]
    for key,option in named(spec.get("basins"),"basins",16):
        try:
            result=_basin(option,frame,terrain,event)
            require(row_count+len(result["timeline"])<=50000,"Reduce total basin timeline records")
            row_count+=len(result["timeline"])
            results[key]=result
        except CivilError as exc:
            errors.append(dict(id=key,reason=str(exc)))
    require(results or errors,"Supply at least one basin")
    return dict(event=event,basins=results,errors=errors,
                assumptions=["Rates are constant within input blocks. Lag fractions translate runoff only.",
                             "Areal totals must be independent. Check shared surfaces and boundaries.",
                             "Storage and controlled release vary linearly between rating levels.",
                             "Connected level pool. No direct rainfall on the pool unless included in catchments.",
                             "No tailwater, evaporation, seepage, flow reversal, downstream or spill path model.",
                             "Uncontained water is a volume balance at the rim. Its destination needs separate review."],
                review_required=True,issue_allowed=False)


def hydrograph_csv(basin):
    stream=StringIO()
    writer=csv.DictWriter(stream,fieldnames=list(basin["timeline"][0]))
    writer.writeheader()
    writer.writerows(basin["timeline"])
    return stream.getvalue().encode("utf-8")
