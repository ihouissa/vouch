"""Joint platform and driveway balance with geometric overlap deductions.

Horizontal platforms, constant width and a level exit are deliberate limits.
Where two side slopes cross in the same material, the outer envelope owns the
union. A platform and access strip may only overlap at the same elevation.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from math import fsum

from .civil_alignment import corridor
from .civil_geometry import (EPS, area, assert_area, bounds, clip, label, mapping, number,
                             overlaps, pairs, require, ring, sequence, side, split, subtract)
from .civil_grading import Design, pad, quantities
from .civil_sections import segments
from .civil_terrain import Terrain


def _losses(a,b,both):
    """Yield the losing patch and lost polygon for disjoint overlap regions."""
    platform=a.zone=="platform"
    driveway=b.zone=="driveway"
    if platform and driveway:
        require(all(abs(a.design(p)-b.design(p))<=1e-7 for p in both),
                "Access must level out before entering the platform")
        yield b,both
        return
    # Require both slopes to displace ground in the same direction. Splitting
    # first by the sign of A also catches a sign disagreement inside a face.
    for sign,part in zip((1,-1),split(both,a.depth,1e-9)):
        if not part:
            continue
        if all(abs(a.depth(p))<=1e-8 for p in part):
            require(not platform or all(abs(b.depth(p))<=1e-7 for p in part),
                    "Access side cuts into a flush platform")
            yield a,part
            continue
        require(min(sign*b.depth(p) for p in part)>=-1e-7,
                "Platform and driveway overlap in opposing cut and fill")
        # Positive when the platform displaces more soil than the drive.
        def extra(p):
            return sign*(b.design(p)-a.design(p))
        if platform or driveway:
            owner=1 if platform else -1
            require(min(owner*extra(p) for p in part)>=-1e-7,
                    "A side slope intrudes onto the other finished surface")
            yield (b if platform else a),part
        else:
            keep_a,keep_b=split(part,extra,1e-9)
            if keep_a:
                yield b,keep_a
            if keep_b:
                yield a,keep_b


def join(platform,driveway):
    """Calculate gross quantities, remove intersection once and reconcile."""
    grouped=defaultdict(list)
    for p in platform.patches:
        grouped[p.face].append((p,bounds(p.polygon)))
    discarded=defaultdict(list)
    shared=0.
    for b in driveway.patches:
        box=bounds(b.polygon)
        for a,other in grouped[b.face]:
            if not overlaps(box,other):
                continue
            both=clip(b.polygon,a.polygon)
            if not both:
                continue
            if a.zone=="platform" and b.zone=="driveway":
                shared+=area(both)
            for lost,poly in _losses(a,b,both):
                discarded[id(lost)].append(poly)
    require(shared>EPS,"No area shared by the platform and driveway")
    result,removed=[],[]
    gross=platform.patches+driveway.patches
    for p in gross:
        remaining=[p.polygon]
        for lost in discarded[id(p)]:
            removed.append(replace(p,polygon=lost))
            kept=[]
            for piece in remaining:
                if clip(piece,lost):
                    kept.extend(subtract(piece,lost))
                else:
                    kept.append(piece)
            remaining=kept
        assert_area(area(p.polygon),fsum(map(area,remaining))+fsum(map(area,discarded[id(p)])),
                    "Platform and access overlap")
        result.extend(replace(p,polygon=poly) for poly in remaining)
    before,after,loss=quantities(gross),quantities(result),quantities(removed)
    assert_area(before["plan_m2"],loss["plan_m2"]+after["plan_m2"],"Combined site")
    for key in ("cut_m3","fill_m3","proposed_surface_m2"):
        require(abs(before[key]-loss[key]-after[key])<=max(1e-7,before[key]*1e-7),
                "Combined site quantities do not reconcile")
    return result,dict(gross=before,overlap_deduction=loss,shared_finish_m2=shared)


def _evaluate(terrain,ident,source,platform,access,level):
    p=pad(terrain,platform|dict(id="platform",grade=[0,0],elevation_m=level))
    alignment=access["alignment"]
    profile=[v|dict(level_m=level if v.get("level_m")=="platform" else v.get("level_m"))
             for v in alignment["profile"]]
    d=corridor(terrain,access|dict(id="access",kind="driveway",alignment=alignment|dict(profile=profile)))
    first,last=d.details["stations"][0],d.details["stations"][-1]
    boundary=ring(platform["boundary"],"platform boundary",convex=True)
    edges=[side(a,b) for a,b in pairs(boundary)]
    require(all(any(f(v)<-EPS for f in edges) for v in first["left_centre_right_m"]),
            "Start the access outside the platform")
    reserve=access["batter"]["max_run_m"]
    require(all(all(f(v)>=reserve-EPS for f in edges) for v in last["left_centre_right_m"]),
            "Finish the access inside the platform with room for the full side slope run")
    parts,report=join(p,d)
    rows=[]
    for name,obj,core in (("Platform",p,"platform"),("Driveway",d,"driveway")):
        for slopes in (False,True):
            metrics=quantities([part for part in obj.patches if (part.zone!=core)==slopes])
            rows.append(dict(name=name+(" slopes" if slopes else ""),cut_m3=metrics["cut_m3"],
                             fill_m3=metrics["fill_m3"]))
    loss=report["overlap_deduction"]
    rows.append(dict(name="Deduct overlap",cut_m3=-loss["cut_m3"],fill_m3=-loss["fill_m3"]))
    entrance=[g-v[2] for g,v in zip(first["ground_m"],first["left_centre_right_m"])]
    a,_,b=first["left_centre_right_m"]
    extremes=segments(terrain,a[:2],b[:2])
    worst=max(abs(z-a[2]) for leg in extremes for z in leg["ground_m"])
    checks=d.details["checks"].copy()
    if "tie_in_tolerance_m" in access:
        limit=access["tie_in_tolerance_m"]
        checks["off_level_ends"]=[0.] if worst>limit+1e-10 else []
    d.details.update(checks=checks,tie_basis="Ground across full entrance. Level exit on platform.")
    return Design(ident,"site",parts,dict(source=source,elevation_m=level,
                  platform=p.report(terrain),access=d.report(terrain),checks=checks,volume_rows=rows,
                  entrance_cut_left_centre_right_m=entrance,max_entrance_gap_m=worst,**report))


def site(terrain: Terrain,data:dict) -> Design:
    mapping(data,"site","id source platform access elevation_m bounds_m target_net_cut_m3 volume_tolerance_m3")
    ident=label(data.get("id"),"site id",100)
    source=label(data.get("source"),"site source")
    platform=mapping(data.get("platform"),"platform","boundary batter")
    access=mapping(data.get("access"),"access","width_m crossfall alignment batter max_grade tie_in_tolerance_m")
    require("batter" in platform and "batter" in access,"Declare platform and driveway side slopes")
    require(number(access.get("crossfall"),"access crossfall")==0,"A level platform needs zero crossfall")
    alignment=mapping(access.get("alignment"),"access alignment")
    profile=sequence(alignment.get("profile"),"profile",2,251)
    for row in profile:
        mapping(row,"access profile control")
    require(all(v.get("level_m")=="platform" for v in profile[-2:]),
            "Set the last two access profile levels to platform")
    if data.get("elevation_m")!="balance":
        require(not set(data)&{"bounds_m","volume_tolerance_m3","target_net_cut_m3"},
                "Use balance with a target volume")
        level=number(data.get("elevation_m"),"elevation_m",-12000,12000)
        return _evaluate(terrain,ident,source,platform,access,level)
    low,high=[number(v,"trial elevation",-12000,12000)
              for v in sequence(data.get("bounds_m"),"bounds_m",2,2)]
    require(high>low,"Supply increasing elevation bounds")
    target=number(data.get("target_net_cut_m3"),"target_net_cut_m3",-1e12,1e12)
    tolerance=number(data.get("volume_tolerance_m3"),"volume_tolerance_m3",1e-7,1e6)
    trials=[]

    def trial(z):
        obj=_evaluate(terrain,ident,source,platform,access,z)
        net=quantities(obj.patches)["net_cut_m3"]
        trials.append(dict(elevation_m=z,net_cut_m3=net))
        return net-target,obj

    left,solution=trial(low)
    residual=left
    if abs(left)>tolerance:
        right,solution=trial(high)
        residual=right
        require(left>0 and right<=tolerance,"Site net cut target outside the elevation bracket")
        # Bracketed secant, with regular bisection to prevent stagnation.
        for i in range(60):
            if abs(residual)<=tolerance:
                break
            ratio=.5 if i%3==2 else left/(left-right)
            z=low+ratio*(high-low)
            residual,solution=trial(z)
            if residual>0:
                left,low=residual,z
            else:
                right,high=residual,z
    require(abs(residual)<=tolerance,"Combined level solve did not converge")
    solution.details["balance"]=dict(target_net_cut_m3=target,volume_tolerance_m3=tolerance,
                                      residual_m3=residual,trials=trials)
    return solution
