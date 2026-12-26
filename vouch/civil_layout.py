"""Discrete rectangular site layout candidates and bounded conflict-graph search.

All centres, axes, storey ranges, resource bounds and search limits are explicit.
Only the finite supplied positions enter the result. Areas are in square metres.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import cos,fsum,radians,sin

from .civil_geometry import (EPS,area,bounds,clip,count,label,mapping,named,number,pairs,
                             require,sequence,xy)
from .civil_parcel import _gap


def layouts(spec):
    """Generate rectangular blocks on a grid of possible centres. Angles CCW from east."""
    mapping(spec,"layout search","id source remove origin step_m shape templates gap_m max_new node_limit")
    label(spec.get("source"),"search source")
    x,y=xy(spec.get("origin"),"origin")
    dx,dy=xy(spec.get("step_m"),"step_m")
    require(dx>=.01 and dy>=.01,"Use positive steps of at least 0.01 m")
    columns,rows=(count(n,"grid count",1,192) for n in sequence(spec.get("shape"),"shape",2,2))
    serial=0
    for key,t in named(spec.get("templates"),"templates",16):
        mapping(t,"template","id source size_m angles_deg base_m storeys storey_height_m roof_allowance_m")
        length,width=xy(t.get("size_m"),"size_m")
        require(.1<=length<=5000 and .1<=width<=5000,"Use dimensions from 0.1 to 5,000 m")
        angles=[number(a,"angle",0,180) for a in sequence(t.get("angles_deg"),"angles_deg",1,16)]
        require(len(angles)==len(set(angles)) and max(angles)<180,"Use unique angles in [0, 180)")
        if length==width:
            require(len({a%90 for a in angles})==len(angles),"Repeated square orientation")
        require(serial+columns*rows*len(angles)<=192,"Use at most 192 distinct block placements")
        for angle in angles:
            c,s=cos(radians(angle)),sin(radians(angle))
            u,v=length/2,width/2
            for row in range(rows):
                for col in range(columns):
                    serial+=1
                    cx,cy=x+col*dx,y+row*dy
                    points=[[cx+c*i-s*j,cy+s*i+c*j] for i,j in [(-u,-v),(u,-v),(u,v),(-u,v)]]
                    raw={k:t.get(k) for k in ("source","base_m","storeys","storey_height_m","roof_allowance_m")}
                    metadata=dict(template=key,centre_xy=[cx,cy],angle_deg=angle,cell=[col,row])
                    yield f"grid-{serial:03d}",raw|dict(footprint=points),metadata
    require(serial,"Declare at least one layout template")


def conflict(a,b,gap):
    """The gap is the Euclidean distance between finite perimeter segments."""
    x,y,r,t=bounds(a)
    u,v,s,w=bounds(b)
    if max(u-r,x-s,v-t,y-w)>gap+EPS:
        return False
    if area(clip(a,b))>1e-8:
        return True
    return gap>EPS and any(_gap(p,q,i,j)<gap-EPS for p,q in pairs(a) for i,j in pairs(b))


@dataclass(frozen=True)
class Candidate:
    key: str
    polygon: list
    units: int
    footprint: float
    floors: float


def _upper(mask,adjacent,candidates,slots):
    """Partition vertices into pairwise-conflicting sets, sorted by best weight.

    One selected vertex at most per set. All candidates have nonnegative
    weights and occur in descending weight order. Any greedy partition gives
    a valid upper bound, even when it uses too many sets.
    """
    total=0
    while mask and slots:
        first=mask & -mask
        i=first.bit_length()-1
        total+=candidates[i].units
        mask^=first
        choices=mask & adjacent[i]
        while choices:
            bit=choices & -choices
            mask^=bit
            choices^=bit
            choices&=adjacent[bit.bit_length()-1]
        slots-=1
    return total


def pack(candidates,*,gap,max_new,node_limit,coverage,floor_limit):
    """Maximise estimated units, then minimise new floor area on the supplied grid.

    Positive incremental coverage and floor area allow pruning by residual
    capacity. Branches beyond the explicit node budget retain a valid upper
    bound. Every solution adds at least one block.
    """
    ordered=sorted(candidates,key=lambda c:(-c.units,c.floors,c.key))
    n=len(ordered)
    edges=[1<<i for i in range(n)]
    conflicts=0
    for i,a in enumerate(ordered):
        for j in range(i):
            if conflict(a.polygon,ordered[j].polygon,gap):
                edges[i]|=1<<j
                edges[j]|=1<<i
                conflicts+=1
    def fits(footprint,floors):
        return footprint<=coverage and (floor_limit is None or floors<=floor_limit)
    active=sum(1<<i for i,c in enumerate(ordered) if fits(c.footprint,c.floors))
    # Seed with a deterministic feasible set. This also gives a lower bound
    # when the node budget is too small to finish either branch.
    best=None
    def evaluate(indices,units,floors):
        nonlocal best
        if indices:
            score=(-units,floors,len(indices),tuple(sorted(ordered[i].key for i in indices)))
            if best is None or score<best:
                best=score
    def used(indices):
        return (fsum(ordered[i].footprint for i in indices),
                fsum(ordered[i].floors for i in indices))
    mask=active
    initial=()
    while mask and len(initial)<max_new:
        bit=mask & -mask
        i=bit.bit_length()-1
        mask^=bit
        trial=initial+(i,)
        if fits(*used(trial)):
            initial=trial
            mask&=~edges[i]
    evaluate(initial,sum(ordered[i].units for i in initial),used(initial)[1])
    root_bound=_upper(active,edges,ordered,max_new)
    pending=[(active,(),0,root_bound)] if active else []
    explored=0
    while pending and explored<node_limit:
        mask,picked,units,bound=pending.pop()
        explored+=1
        if best and bound< -best[0]:
            continue
        footprint,floors=used(picked)
        evaluate(picked,units,floors)
        slots=max_new-len(picked)
        if not mask or not slots:
            continue
        feasible=0
        while mask:
            bit=mask & -mask
            mask^=bit
            i=bit.bit_length()-1
            item=ordered[i]
            if fits(footprint+item.footprint,floors+item.floors):
                feasible|=bit
        if not feasible:
            continue
        bound=units+_upper(feasible,edges,ordered,slots)
        if best and (bound< -best[0] or (bound== -best[0] and floors>=best[1])):
            continue
        bit=feasible & -feasible
        i=bit.bit_length()-1
        # Every feasible set either includes i and excludes all its conflicts,
        # or excludes i. The parent's bound also bounds both children.
        if feasible^bit:
            pending.append((feasible^bit,picked,units,bound))
        pending.append((feasible & ~edges[i],picked+(i,),units+ordered[i].units,bound))
    chosen=list(best[3]) if best else []
    lower=-best[0] if best else 0
    upper=max([lower]+[node[3] for node in pending])
    return dict(chosen=chosen,conflicting_pairs=conflicts,nodes=explored,node_limit=node_limit,
                exhausted=not pending,initial_upper_bound=root_bound,
                additional_units=lower,upper_bound_additional_units=upper,gap_units=upper-lower)
