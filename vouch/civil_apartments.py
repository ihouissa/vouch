"""Optional apartment capacity test on rectangular, repeated floor plates.

All length inputs use metres in the API and whole millimetres in the search.
The count search includes every declared row mix in one fixed mirrored order.
It allocates net unit rectangles, corridor and core zones, not internal rooms.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations_with_replacement
from math import dist, fsum

from .civil_geometry import area, count, label, mapping, named, number, pairs, require, sequence

# Half a millimetre is sufficient for equal depths, centred rows and door centres.
# A small coordinate tolerance only absorbs projected grid subtraction and sine.
_GRID_EPS=2e-7


def _mm(value,name,low=.001,high=100.):
    value=number(value,name,low,high)
    mm=round(value*1000)
    require(abs(value-mm/1000)<=1e-9,f"Declare {name} in whole millimetres")
    return mm


@dataclass(frozen=True)
class _Unit:
    key: str
    bedrooms: int
    width: int
    minimum_depth: int
    maximum_depth: int
    minimum_area: float
    minimum_pct: int
    maximum_pct: int
    north: float
    sides: tuple


@dataclass(frozen=True)
class Brief:
    double: bool
    both: bool
    exterior: int
    divider: int
    corridor: int
    core: int
    route: int
    door: int
    per_core: int
    per_row: int
    service_depth: int
    units: tuple

    @classmethod
    def read(cls,spec):
        mapping(spec,"apartment fit","source layout core_ends exterior_m partition_m corridor_m core_length_m "
                "max_route_m entry_width_m max_per_core max_per_row floor_zone_m types")
        label(spec.get("source"),"apartment brief source")
        require(spec.get("layout") in ("single","double"),"Use a single or double row arrangement")
        require(spec.get("core_ends") in ("start","both"),"Use a start core or both end cores")
        door=_mm(spec.get("entry_width_m"),"entry width")
        types=[]
        for key,row in named(spec.get("types"),"apartment types",4):
            mapping(row,"apartment type","id bedrooms width_m min_depth_m max_depth_m min_net_m2 "
                    "min_pct max_pct min_north_component sides")
            width=_mm(row.get("width_m"),"net unit width")
            require(door<width,"Use an entry narrower than its unit")
            low=_mm(row.get("min_depth_m"),"minimum net depth")
            high=_mm(row.get("max_depth_m"),"maximum net depth")
            require(low<=high,"Check the unit depth range")
            minimum=count(row.get("min_pct",0),"minimum mix percentage",0,100)
            maximum=count(row.get("max_pct",100),"maximum mix percentage",minimum,100)
            sides=tuple(sequence(row.get("sides",["A","B"]),"allowed sides",1,2))
            require(all(s in ("A","B") for s in sides) and len(set(sides))==len(sides),
                    "Choose distinct sides A or B")
            types.append(_Unit(key,count(row.get("bedrooms"),"bedrooms",0,20),width,low,high,
                               number(row.get("min_net_m2"),"minimum net area",.01,1e4),minimum,maximum,
                               number(row.get("min_north_component",-1),"minimum grid north component",-1,1),
                               sides))
        require(types and sum(u.minimum_pct for u in types)<=100<=sum(u.maximum_pct for u in types),
                "Supply one to four unit types with a consistent total mix range")
        return cls(spec["layout"]=="double",spec["core_ends"]=="both",
                   _mm(spec.get("exterior_m"),"exterior wall"),
                   _mm(spec.get("partition_m"),"partition"),
                   _mm(spec.get("corridor_m"),"corridor width"),
                   _mm(spec.get("core_length_m"),"core length"),
                   _mm(spec.get("max_route_m"),"maximum route",high=500),
                   door,count(spec.get("max_per_core"),"maximum units per core",1,20),
                   count(spec.get("max_per_row"),"maximum units per row",1,10),
                   _mm(spec.get("floor_zone_m"),"interfloor zone"),tuple(types))


def _rectangle(boundary):
    """Recover a reproducible, right-handed local frame from any vertex start."""
    if len(boundary)!=4:
        return None
    edges=[]
    for a,b in pairs(boundary):
        length=dist(a,b)
        mm=round(length*1000)
        if mm<=0 or abs(mm/1000-length)>_GRID_EPS:
            return None
        x,y=((v-u)/length for u,v in zip(a,b))
        if x<-1e-10 or abs(x)<=1e-10 and y<0.:
            x,y=-x,-y
        if abs(x)<=1e-10:
            x,y=0.,1.
        if abs(y)<=1e-10:
            x,y=1.,0.
        edges.append((mm,round(x,10),round(y,10),x,y))
    length,_,_,x,y=max(edges)
    width=min(row[0] for row in edges)
    centre=[fsum(z)/4 for z in zip(*boundary)]
    a=centre[0]-(length*x-width*y)/2000
    b=centre[1]-(length*y+width*x)/2000
    for i,j in ((0,0),(length,0),(length,width),(0,width)):
        corner=a+(i*x-j*y)/1000,b+(i*y+j*x)/1000
        if min(dist(corner,p) for p in boundary)>_GRID_EPS:
            return None
    return dict(length_mm=length,width_mm=width,origin_xy=[a,b],x_axis=[x,y])


@dataclass(frozen=True)
class _Run:
    # Lengths named *2 are twice the millimetre distance.
    indices: tuple
    counts: tuple
    slack: int
    net: int
    left: int
    right: int
    routes2: tuple


def _corridor(brief,length):
    return brief.exterior+brief.core,length-brief.exterior-(brief.core if brief.both else 0)


def _runs(brief,side,length,allowed):
    """Place each count vector once. Side B uses the reverse prototype order."""
    a,b=_corridor(brief,length)
    first=a+brief.divider
    available=b-first-(brief.divider if brief.both else 0)
    for size in range(1,brief.per_row+1):
        for indices in combinations_with_replacement(allowed,size):
            if side=="B":
                indices=indices[::-1]
            net=sum(brief.units[i].width for i in indices)
            slack=available-net-(size-1)*brief.divider
            if slack<0:
                continue
            left=right=0
            x2=2*first+slack
            routes=[]
            for i in indices:
                w=brief.units[i].width
                start=x2+w-2*a
                end=2*b-x2-w if brief.both else 10**12
                # Exactly centred entries can use either core. Resolve the ties
                # only after both sides have been evaluated.
                left+=start<end
                right+=end<start
                routes.append(2*brief.divider+brief.corridor+min(start,end))
                x2+=2*(w+brief.divider)
            if max(routes)>2*brief.route or max(left,right)>brief.per_core:
                continue
            counts=tuple(indices.count(i) for i in range(len(brief.units)))
            yield _Run(indices,counts,slack,net,left,right,tuple(routes))


def _choose(brief,length,width,allowed,cache):
    """Maximise count, then total net area, then minimise centreline travel."""
    sides=2 if brief.double else 1
    depth2=(width-2*brief.exterior-brief.corridor-sides*brief.divider)*(2//sides)
    result=dict(units_per_floor=0,available_depth_m=max(0,depth2/2000),checked_pairs=0,
                eligible_types={s:[brief.units[i].key for i in ids] for s,ids in allowed.items()})
    if depth2<=0:
        return result|dict(reason="no net depth between corridor and exterior"),None
    groups={}
    for side,ids in allowed.items():
        runs=sorted(_runs(brief,side,length,ids),
                    key=lambda run:(-len(run.indices),-run.net,run.indices))
        if not runs:
            return result|dict(reason=f"no eligible row on side {side}"),None
        groups[side]=runs
    empty=_Run((),(0,)*len(brief.units),0,0,0,0,())
    second=groups.get("B",[empty])
    capacity=brief.per_core*(2 if brief.both else 1)
    best=None
    selected=None
    for a in groups["A"]:
        if best and len(a.indices)+len(second[0].indices)<best[0]:
            break
        for b in second:
            size=len(a.indices)+len(b.indices)
            if best and size<best[0]:
                break
            result["checked_pairs"]+=1
            cache["fit_pairs"]+=1
            require(cache["fit_pairs"]<=4000000,"Reduce the unit types, row limits or distinct floor plates")
            if (size>capacity or a.left+b.left>brief.per_core or a.right+b.right>brief.per_core):
                continue
            counts=tuple(x+y for x,y in zip(a.counts,b.counts))
            if not all(u.minimum_pct*size<=100*c<=u.maximum_pct*size for u,c in zip(brief.units,counts)):
                continue
            score=size,a.net+b.net,-sum(a.routes2)-sum(b.routes2)
            if best is None or score>best:
                best=score
                selected=a,b,counts
    if not selected:
        return result|dict(reason="no row pair meets the unit mix and core limits"),None
    a,b,counts=selected
    result.update(units_per_floor=best[0],unit_counts={u.key:c for u,c in zip(brief.units,counts)},
                  bedrooms_per_floor=sum(u.bedrooms*c for u,c in zip(brief.units,counts)),
                  net_m2_per_floor=best[1]*depth2/2e6,
                  longest_route_m=max(a.routes2+b.routes2)/2000,total_route_m=-best[2]/2000,
                  net_to_gross=best[1]*depth2/(2*length*width))
    return result,(a,b)


def _solve(brief,shape,cache):
    length,width=shape["length_mm"],shape["width_mm"]
    sides=2 if brief.double else 1
    depth2=(width-2*brief.exterior-brief.corridor-sides*brief.divider)*(2//sides)
    allowed={}
    for side in ("A","B")[:sides]:
        north=shape["x_axis"][0]*(1 if side=="A" else -1)
        allowed[side]=tuple(i for i,u in enumerate(brief.units)
                            if side in u.sides and 2*u.minimum_depth<=depth2<=2*u.maximum_depth
                            and depth2*u.width/2e6+1e-10>=u.minimum_area and north+1e-10>=u.north)
    key=("apartment",length,width,tuple(allowed.values()))
    if key not in cache:
        cache.setdefault("fit_pairs",0)
        cache[key]=_choose(brief,length,width,allowed,cache)
    return cache[key]


def capacity(building,item,cache,nominal):
    """Attach a count or an explicit exclusion to a candidate or option."""
    brief=cache["apartment_brief"]
    shape=_rectangle(building.footprint)
    if not shape:
        fit=dict(reason="use a rectangular whole-millimetre floor plate",units_per_floor=0)
    elif building.height<=brief.service_depth/1000:
        fit=dict(reason="no space above floor service zone",units_per_floor=0)
    else:
        fit,_=_solve(brief,shape,cache)
    if "reason" in fit:
        item["flags"].append("apartment fit: "+fit["reason"])
    item.update(area_estimated_units=nominal,apartment_fit=fit,storey_height_m=building.height)
    return fit["units_per_floor"]*building.storeys


def grid_xy(model,point):
    a,b=model["origin_xy"]
    x,y=model["x_axis"]
    u,v=point
    return [a+u*x-v*y,b+u*y+v*x]


def _plate(brief,item,cache):
    shape=_rectangle(item["footprint"])
    fit,chosen=_solve(brief,shape,cache)
    require(fit==item["apartment_fit"] and chosen,"Apartment score changed on replay")
    length,width=shape["length_mm"],shape["width_mm"]
    first,last=_corridor(brief,length)
    depth2=round(fit["available_depth_m"]*2000)
    low2=2*brief.exterior+(depth2+2*brief.divider if brief.double else 0)
    high2=low2+2*brief.corridor
    mid2=low2+brief.corridor
    spaces=[]
    def add(key,role,x0,y0,x1,y1,**facts):
        require(0<=x0<x1<=2*length and 0<=y0<y1<=2*width,"Room outside the floor plate")
        outline=[[x0/2000,y0/2000],[x1/2000,y0/2000],[x1/2000,y1/2000],[x0/2000,y1/2000]]
        record=dict(id=key,kind=role,origin_m=outline[0],size_m=[(x1-x0)/2000,(y1-y0)/2000],
                    outline=[grid_xy(shape,p) for p in outline],area_m2=(x1-x0)*(y1-y0)/4e6,**facts)
        require(abs(area(record["outline"])-record["area_m2"])<=max(1e-6,record["area_m2"]*1e-8),
                "Apartment plate area changed after grid placement")
        spaces.append(record)
        return record

    low=2*brief.exterior
    high=2*(width-brief.exterior)
    add("C1","core",low,low,2*first,high)
    if brief.both:
        add("C2","core",2*last,low,2*(length-brief.exterior),high)
    add("H","corridor",2*first,low2,2*last,high2)
    starts=2*first,2*last
    loads=[sum(group.left for group in chosen),sum(group.right for group in chosen)]
    for side,group in zip(("A","B"),chosen):
        x2=2*(first+brief.divider)+group.slack
        y2=high2+2*brief.divider if side=="A" else low
        entrance=y2 if side=="A" else y2+depth2
        for j,i in enumerate(group.indices):
            template=brief.units[i]
            door=x2+template.width
            if brief.both and 2*door==sum(starts):
                core=0 if loads[0]<=loads[1] else 1
                loads[core]+=1
            else:
                core=int(brief.both and 2*door>sum(starts))
            route=[[door/2000,entrance/2000],[door/2000,mid2/2000],[starts[core]/2000,mid2/2000]]
            route_length=fsum(dist(a,b) for a,b in zip(route,route[1:]))
            require(abs(route_length-group.routes2[j]/2000)<=1e-8 and route_length<=brief.route/1000+1e-8,
                    "Unit route exceeds its score")
            grid_route=[grid_xy(shape,p) for p in route]
            leaf=[[(door+offset)/2000,entrance/2000] for offset in (-brief.door,brief.door)]
            add(f"{side}{j+1:02d}","unit",x2,y2,x2+2*template.width,y2+depth2,
                unit_type=template.key,bedrooms=template.bedrooms,side=side,core=f"C{core+1}",
                core_route_m=route_length,route_local=route,route=grid_route,entry_local=leaf,
                entry=[grid_xy(shape,p) for p in leaf],
                north_component=shape["x_axis"][0]*(1 if side=="A" else -1))
            x2+=2*(template.width+brief.divider)
    require(sum(loads)==fit["units_per_floor"] and max(loads)<=brief.per_core,
            "Core loads changed on apartment replay")
    net=fsum(row["area_m2"] for row in spaces if row["kind"]=="unit")
    common=fsum(row["area_m2"] for row in spaces if row["kind"]!="unit")
    gross=length*width/1e6
    residual=gross-net-common
    require(abs(net-fit["net_m2_per_floor"])<=1e-7 and residual>=0,
            "Net and common space do not balance against the gross plate")
    cores={f"C{i+1}":qty for i,qty in enumerate(loads[:2 if brief.both else 1])}
    return dict(id=item["id"],base_m=item["base_m"],origin_xy=shape["origin_xy"],x_axis=shape["x_axis"],
                size_m=[length/1000,width/1000],storeys=item["storeys"],storey_height_m=item["storey_height_m"],
                clear_height_m=item["storey_height_m"]-brief.service_depth/1000,
                floor_perimeter=item["footprint"],gross_m2=gross,net_m2=net,common_m2=common,
                residual_m2=residual,core_loads=cores,spaces=spaces,**fit)


def layouts(selected,cache):
    """Build repeated floor spaces for the selected option only."""
    brief=cache["apartment_brief"]
    plates=[_plate(brief,item,cache) for item in selected["buildings"]] if selected else []
    totals={u.key:sum(p["storeys"]*p["unit_counts"][u.key] for p in plates) for u in brief.units}
    units=sum(totals.values())
    if selected:
        require(units==selected["estimated_units"],"Selected option failed the apartment unit check")
    return dict(option=selected["id"] if selected else None,units=units,unit_counts=totals,plates=plates,
                bedrooms=sum(totals[u.key]*u.bedrooms for u in brief.units),
                area_estimated_units=sum(item["area_estimated_units"] for item in selected["buildings"])
                                     if selected else 0,
                common_m2=fsum(p["common_m2"]*p["storeys"] for p in plates),
                net_m2=fsum(p["net_m2"]*p["storeys"] for p in plates),
                residual_m2=fsum(p["residual_m2"]*p["storeys"] for p in plates),
                row_pairs_checked=cache.get("fit_pairs",0),
                assumptions=[
                    "Every building and storey uses the declared brief, including any retained buildings.",
                    "Only rectangular, whole-millimetre repeating floor plates enter this test.",
                    "Side A faces positive local Y. Side B faces the opposite direction.",
                    "Centre the units in type order on A and reverse that order on B. No other permutations.",
                    "Maximise units per floor, then net area, then minimise total entrance to core distance.",
                    "Core zones reserve full transverse bands. Unit zones have no internal room layouts.",
                    "Routes use the corridor centreline. Fees, room layouts, daylight, stairs and fire safety need review.",
                    "The residual includes partition allowances, exterior walls and unused frontage.",
                    "This test cannot establish occupancy, access, code compliance or permitted dwellings."])
