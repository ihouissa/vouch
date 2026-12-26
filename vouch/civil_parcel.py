"""Simple, multipart and holed parcels with explicit boundary clearance rules."""
from __future__ import annotations

from dataclasses import dataclass
from math import acos,ceil,cos,dist,fsum,pi,sin

from .civil_geometry import (EPS, CivilError, area, assert_area, bounds, clip, cross,
                             intersect, label, mapping, named, number, on_segment, overlaps,
                             pairs, partition, positive, require, ring, sequence, subtract, xy)


def _locate(p,outer):
    """Signed location in one simple ring. Zero is a boundary hit."""
    inside=False
    x,y=p
    for a,b in pairs(outer):
        if on_segment(a,b,p):
            return 0
        if (a[1]>y)!=(b[1]>y):
            at=a[0]+(y-a[1])*(b[0]-a[0])/(b[1]-a[1])
            if x<at:
                inside=not inside
    return 1 if inside else -1


def _contains(p,part):
    values=[_locate(p,r) for r in part]
    require(0 not in values,"Site selector lies on a parcel boundary")
    return values[0]>0 and all(x<0 for x in values[1:])


def _disjoint(a,b):
    if overlaps(bounds(a),bounds(b)):
        require(not any(intersect(x,y,u,v) for x,y in pairs(a) for u,v in pairs(b)),
                "Parcel rings cross or touch. Resolve the cadastral topology")


def _part(raw,frame):
    outer=ring(raw.get("boundary"),"parcel")
    frame.check(outer)
    holes=[]
    for coords in sequence(raw.get("holes",[]),"parcel holes",0,40):
        hole=ring(coords,"parcel hole")
        frame.check(hole)
        _disjoint(outer,hole)
        require(_locate(hole[0],outer)==1,"Parcel hole lies outside the parcel")
        for previous in holes:
            _disjoint(previous,hole)
            require(_locate(hole[0],previous)<0 and _locate(previous[0],hole)<0,
                    "Nested parcel holes require separate parts")
        holes.append(hole)
    return [outer,*holes]


def outside(pieces,barrier):
    """Disjoint convex fragments after subtraction of one convex shape."""
    result=[]
    box=bounds(barrier)
    for p in pieces:
        if overlaps(bounds(p),box) and clip(p,barrier):
            result.extend(subtract(p,barrier))
        else:
            result.append(p)
    require(len(result)<=5000,"Too many overlay fragments. Split the site into separate studies")
    return result


@dataclass
class Parcel:
    key: str
    source: str
    zone: str
    parts: list
    clockwise: bool

    @property
    def area(self):
        return fsum(area(r) if i==0 else -area(r) for part in self.parts for i,r in enumerate(part))

    @property
    def edges(self):
        return [edge for part in self.parts for r in part for edge in pairs(r)]

    def polygons(self):
        pieces=[]
        for outer,*holes in self.parts:
            group=partition(outer)
            for hole in holes:
                for barrier in partition(hole):
                    group=outside(group,barrier)
            pieces.extend(group)
        assert_area(self.area,fsum(map(area,pieces)),"Parcel after holes")
        return pieces

    def report(self):
        def coordinates(ring):
            return [list(p) for p in ring]
        parts=[]
        for outer,*holes in self.parts:
            entry=dict(boundary=coordinates(outer))
            if holes:
                entry["holes"]=[coordinates(h) for h in holes]
            parts.append(entry)
        geometry=parts[0] if len(parts)==1 else dict(parts=parts)
        return dict(id=self.key,zone=self.zone,source=self.source,area_m2=self.area,**geometry)


def select(spec,frame):
    p=xy(spec.get("site_xy"),"site_xy")
    frame.check([p])
    matches=[]
    records=spec.get("parcels")
    if isinstance(records,dict) and "unavailable" in records:
        raise CivilError(label(records["unavailable"],"parcel source error",512))
    total=0
    for key,raw in named(records,"parcels",500):
        mapping(raw,"parcel","id source zone boundary holes parts")
        if "parts" in raw:
            require("boundary" not in raw and "holes" not in raw,"Supply one parcel boundary or separate parts")
            parts=sequence(raw["parts"],"parcel parts",1,40)
            for item in parts:
                mapping(item,"parcel part","boundary holes")
        else:
            parts=[raw]
        shape=[]
        for item in parts:
            part=_part(item,frame)
            total+=sum(map(len,part))
            require(total<=10000,"Crop the parcel selection to 10,000 points")
            for previous in shape:
                for a in previous:
                    for b in part:
                        _disjoint(a,b)
                require(not _contains(previous[0][0],part) and not _contains(part[0][0],previous),
                        "Overlapping parcel parts")
            shape.append(part)
        if any(_contains(p,part) for part in shape):
            matches.append(Parcel(key,label(raw.get("source"),"parcel source"),
                                  label(raw.get("zone"),"parcel zone"),shape,
                                  area(parts[0]["boundary"])<0))
    require(len(matches)==1,"Site selector must identify exactly one supplied parcel")
    return matches[0]


def _corner_mask(p,radius,n):
    """The regular polygon circumscribes the circle. Every edge is tangent."""
    x,y=p
    r=radius/cos(pi/n)
    return [(x+r*cos((2*i+1)*pi/n),y+r*sin((2*i+1)*pi/n)) for i in range(n)]


def _strip(a,b,radius):
    length=dist(a,b)
    x=(a[1]-b[1])*radius/length
    y=(b[0]-a[0])*radius/length
    return [(a[0]+x,a[1]+y),(a[0]-x,a[1]-y),
            (b[0]-x,b[1]-y),(b[0]+x,b[1]+y)]


def setback(parcel,raw):
    """Interior clearance from finite segments and re-entrant vertices.

    Any interior point's nearest boundary point is on an edge projection
    or a reflex vertex. A circumscribed disk mask can only reduce the usable area.
    """
    distance=number(raw["clearance_m"],"boundary clearance",0,10000)
    require(not any(k in raw for k in ("setbacks_m","recession")),
            "Use edge setbacks or a uniform boundary clearance, without mixing rule types")
    # Keep every clipping step in one local frame. Repeatedly rounding
    # intersections on a seven-digit northing can falsely flag a clear lot.
    ox,oy=parcel.parts[0][0][0]
    local=[[[(x-ox,y-oy) for x,y in r] for r in part] for part in parcel.parts]
    parcel=Parcel(parcel.key,parcel.source,parcel.zone,local,parcel.clockwise)
    corners=[]
    for part in parcel.parts:
        for j,r in enumerate(part):
            for i,(a,b) in enumerate(pairs(r)):
                if (cross(r[i-1],a,b)<0)==(j==0):
                    corners.append(a)
    tolerance=positive(raw["corner_tolerance_m"],"corner tolerance",1) if "corner_tolerance_m" in raw else None
    source=parcel.polygons()
    usable=source[:]
    edges=parcel.edges
    n=0
    error=0.
    if distance:
        for a,b in edges:
            usable=outside(usable,_strip(a,b,distance))
            if not usable:
                break
        if corners:
            require(tolerance is not None,"Declare a positive corner tolerance for round setbacks")
            angle=acos(distance/(distance+tolerance))
            require(angle>=pi/512,"Reduce clearance or increase the corner tolerance for this study")
            n=max(8,4*ceil(pi/(4*angle)))
            error=distance*(1/cos(pi/n)-1)
            for p in corners:
                if not usable:
                    break
                usable=outside(usable,_corner_mask(p,distance,n))
    info=dict(clearance_m=distance,round_corners=len(corners),circle_sides=n,
              requested_corner_tolerance_m=tolerance,max_radial_excess_m=error,
              area_error_bound_m2=len(corners)*pi*((distance+error)**2-distance**2))
    horizontal=[[(x+ox,y+oy) for x,y in poly] for poly in usable]
    return dict(horizontal=horizontal,local_usable=usable,origin=(ox,oy),
                raw_parts=source,edges=edges,clearance=info)


def _distance(p,a,b):
    u,v=b[0]-a[0],b[1]-a[1]
    t=((p[0]-a[0])*u+(p[1]-a[1])*v)/(u*u+v*v)
    t=min(1.,max(0.,t))
    return dist(p,(a[0]+u*t,a[1]+v*t))


def _gap(a,b,c,d):
    if intersect(a,b,c,d):
        return 0.
    return min(_distance(a,c,d),_distance(b,c,d),_distance(c,a,b),_distance(d,a,b))


def screen(footprint,limits):
    """Independently test the exact nearest-point clearance and occupied area."""
    ox,oy=limits["origin"]
    footprint=[(x-ox,y-oy) for x,y in footprint]
    occupied=area(footprint)
    def uncovered(polygons):
        return max(0.,occupied-fsum(area(clip(footprint,p)) for p in polygons))
    gap=min(_gap(a,b,c,d) for a,b in limits["edges"] for c,d in pairs(footprint))
    margin=gap-limits["clearance"]["clearance_m"]
    beyond=uncovered(limits["raw_parts"])
    missed=uncovered(limits["local_usable"])
    if beyond>1e-8 or margin< -EPS:
        flags=["setback or boundary"]
    elif missed>1e-8:
        flags=["corner approximation requires review"]
    else:
        flags=[]
    return dict(minimum_boundary_gap_m=gap,area_outside_parcel_m2=beyond,
                area_outside_setback_m2=missed,setback_margins_m=[margin]),flags
