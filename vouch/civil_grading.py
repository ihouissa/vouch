"""Surface overlays, sloped pads, batter daylight and road quantities.

A patch retains the exact ground triangle and design plane. All reported
volumes integrate vertical differences over plan area. Positive means cut.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from math import dist, fsum, hypot

from .civil_geometry import (EPS, Plane, Polygon, area, assert_area, bounds, clip,
                             integral, label, mapping, number, overlaps, pairs, partition,
                             positive, require, ring, sequence, split, subtract, xy, xyz)
from .civil_terrain import Facet, Terrain


@dataclass(frozen=True)
class Patch:
    polygon: Polygon
    ground: Plane
    design: Plane
    face: int
    zone: str

    def depth(self,p):
        return self.ground(p)-self.design(p)

    def trace(self):
        return dict(zone=self.zone,ground_face=self.face,
                    vertices_en_existing_proposed_m=[[*v,self.ground(v),self.design(v)] for v in self.polygon])


@dataclass
class Design:
    identifier: str
    kind: str
    patches: list[Patch]
    details: dict

    def report(self, terrain: Terrain, trace=False):
        groups = defaultdict(list)
        for part in self.patches:
            groups[part.zone].append(part)
        total = quantities(self.patches)
        result = dict(id=self.identifier,kind=self.kind,**self.details,
                      zones={k:quantities(parts) for k,parts in groups.items()},
                      quantities=total,ground_faces=sorted({p.face for p in self.patches}))
        if trace:
            result["patches"] = [p.trace() for p in self.patches]
        if terrain.uncertainty is not None:
            # Fixed footprint only. A change in daylight position is excluded.
            result["fixed_area_net_sensitivity_m3"] = terrain.uncertainty * total["plan_m2"]
        return result


def quantities(patches):
    """Separate cut and fill at every zero crossing, then compare signed sums."""
    plan, cut, fill, cut_area, fill_area = [], [], [], [], []
    signed, surface = [], []
    max_cut = max_fill = 0.
    for p in patches:
        footprint = area(p.polygon)
        plan.append(footprint)
        surface.append(footprint*hypot(1,p.design.east,p.design.north))
        signed.append(integral(p.polygon,p.depth))
        depths = [p.depth(v) for v in p.polygon]
        if max(map(abs,depths)) <= 1e-10:
            continue
        max_cut = max(max_cut,max(depths))
        max_fill = max(max_fill,-min(depths))
        high,low = split(p.polygon,p.depth,0)
        cut.append(max(0,integral(high,p.depth)))
        fill.append(max(0,-integral(low,p.depth)))
        cut_area.append(area(high))
        fill_area.append(area(low))
    net = fsum(cut)-fsum(fill)
    error = net-fsum(signed)
    a = fsum(plan)
    require(abs(error)<=max(1e-8,a*1e-7), "Signed earthwork reconciliation failed")
    return dict(plan_m2=a, proposed_surface_m2=fsum(surface),cut_m2=fsum(cut_area),
                fill_m2=fsum(fill_area),neutral_m2=max(0,a-fsum(cut_area)-fsum(fill_area)),
                cut_m3=fsum(cut),fill_m3=fsum(fill),net_cut_m3=net,
                max_cut_m=max_cut,max_fill_m=max_fill,signed_residual_m3=error)


def _patches(terrain: Terrain, poly: Polygon, plane: Plane, zone: str):
    return [Patch(f.polygon,f.ground,plane,f.face,zone) for f in terrain.overlay(poly)]


def _miter(a,b):
    """Offset intersection per metre of outward normal travel."""
    d = 1+a[0]*b[0]+a[1]*b[1]
    require(d>1e-6, "Nearly reversed offset edges")
    return (a[0]+b[0])/d,(a[1]+b[1])/d


@dataclass(frozen=True)
class _Side:
    facet: Facet
    cut: Plane
    fill: Plane


def _sides(terrain, poly, ref, batter):
    """Mitered wedge on each convex pad edge.

    The relative ground gradient along every outward ray must lie between
    the two design gradients. Then each ray meets ground at most once,
    except where ground and the design coincide.
    """
    mapping(batter,"batter","cut_hv fill_hv max_run_m")
    cut,fill = (positive(batter.get(k),k,1000) for k in ("cut_hv","fill_hv"))
    run = positive(batter.get("max_run_m"),"max_run_m",10000)
    normals = [((b[1]-a[1])/dist(a,b),(a[0]-b[0])/dist(a,b)) for a,b in pairs(poly)]
    vectors = [_miter(normals[i-1],n) for i,n in enumerate(normals)]
    outer = [(a[0]+run*v[0],a[1]+run*v[1]) for a,v in zip(poly,vectors)]
    pieces = []
    minimum,maximum = -12000.,12000.
    for i,(a,b) in enumerate(pairs(poly)):
        j = (i+1)%len(poly)
        u,v = normals[i]
        top = Plane(a,ref(a),ref.east+u/cut,ref.north+v/cut)
        base = Plane(a,ref(a),ref.east-u/fill,ref.north-v/fill)
        for f in terrain.overlay([a,outer[i],outer[j],b]):
            for vx,vy in (vectors[i],vectors[j]):
                slope = vx*(f.ground.east-ref.east)+vy*(f.ground.north-ref.north)
                require(-1/fill-1e-10 <= slope <= 1/cut+1e-10,
                        "Batter could meet ground more than once. Supply explicit design faces")
            for p in f.polygon:
                if abs((p[0]-a[0])*u+(p[1]-a[1])*v-run) < 1e-7:
                    minimum = max(minimum,f.ground(p)-top(p))
                    maximum = min(maximum,f.ground(p)-base(p))
            pieces.append(_Side(f,top,base))
    require(minimum<=maximum, "Batter cannot reach the ground within max_run_m")
    return pieces,minimum,maximum


def _at_level(core,sides,level):
    parts = [replace(p,design=p.design.shift(level)) for p in core]
    for s in sides:
        f = s.facet
        for sign,plane,zone in ((1,s.cut,"cut_batter"),(-1,s.fill,"fill_batter")):
            design = plane.shift(level)
            def depth(p):
                return sign*(f.ground(p)-design(p))
            if max(map(depth,f.polygon)) <= 1e-10:
                continue
            piece,_ = split(f.polygon,depth,0)
            if piece:
                parts.append(Patch(piece,f.ground,design,f.face,zone))
    return parts


def pad(terrain: Terrain, data: dict) -> Design:
    mapping(data,"pad","id boundary elevation_m grade batter")
    ident = label(data.get("id"),"pad id",100)
    poly = ring(data.get("boundary"),"pad boundary",convex="batter" in data)
    grade = xy(data.get("grade"),"grade [east, north] rise/run")
    ref = Plane(poly[0],0.,*grade)
    core = [p for piece in partition(poly) for p in _patches(terrain,piece,ref,"platform")]
    sides,lo,hi = _sides(terrain,poly,ref,data["batter"]) if "batter" in data else ([], -12000.,12000.)
    balanced = data.get("elevation_m") == "balance"
    method = "specified at first boundary vertex"
    if balanced:
        method = "integrated mean over footprint"
        level = fsum(integral(p.polygon,p.depth) for p in core)/area(poly)
        if sides:
            method = "bisection including batters"
            def net(z):
                return fsum(integral(p.polygon,p.depth) for p in _at_level(core,sides,z))
            require(net(lo)>=-1e-8 and net(hi)<=1e-8,
                    "No balanced elevation with the supplied batter limit")
            for _ in range(54):
                level = (lo+hi)*.5
                if net(level)>0:
                    lo = level
                else:
                    hi = level
    else:
        level = number(data.get("elevation_m"),"elevation_m",-12000,12000)
    require(lo-1e-8<=level<=hi+1e-8,"Batter does not reach ground within max_run_m")
    parts = _at_level(core,sides,level)
    require(all(-12000<=p.design(v)<=12000 for p in parts for v in p.polygon),
            "Design elevations outside supported range")
    if balanced:
        require(abs(quantities(parts)["net_cut_m3"])<=max(1e-6,area(poly)*1e-7),
                "Cut and fill did not balance")
    return Design(ident,"pad",parts,dict(requested_footprint_m2=area(poly),
                    elevation_m=level,reference_xy=list(poly[0]),grade=list(grade),
                    elevation_method=method,batter=data.get("batter")))


def _surface(terrain,ident,kind,surface,details):
    patches = [p for poly,plane in zip(surface.polygons,surface.planes)
               for p in _patches(terrain,poly,plane,kind)]
    assert_area(fsum(map(area,surface.polygons)), fsum(area(p.polygon) for p in patches),
                "Proposed TIN overlay")
    return Design(ident,kind,patches,details)


def surface(terrain: Terrain, data: dict) -> Design:
    mapping(data,"proposed surface","id survey")
    ident = label(data.get("id"),"surface id",100)
    target = Terrain(data.get("survey"),terrain.frame)
    return _surface(terrain,ident,"surface",target,dict(proposed=target.report()))


def road(terrain: Terrain, data: dict) -> Design:
    """Use a tangent and arc alignment or a 3D polyline with mitered joints."""
    if isinstance(data.get("alignment"),dict):
        from .civil_alignment import corridor
        return corridor(terrain,data)
    mapping(data,"road","id kind alignment width_m crossfall max_grade tie_in_tolerance_m")
    ident = label(data.get("id"),"road id",100)
    kind = data.get("kind")
    require(kind in ("road","driveway"),"Set kind to road or driveway")
    centre = [xyz(p,"road centreline") for p in sequence(data.get("alignment"),"alignment",2,2001)]
    width = positive(data.get("width_m"),"width_m",200)
    crossfall = number(data.get("crossfall"),"crossfall",-1,1)
    normals, grades = [], []
    chainage = [0.]
    for a,b in zip(centre,centre[1:]):
        length = dist(a[:2],b[:2])
        require(length>EPS,"Zero horizontal road segment")
        chainage.append(chainage[-1]+length)
        normals.append(((a[1]-b[1])/length,(b[0]-a[0])/length))
        grades.append((b[2]-a[2])/length)
    offsets = [normals[0]]+[_miter(a,b) for a,b in zip(normals,normals[1:])]+[normals[-1]]
    points, faces, stations = [], [], []
    for i,((x,y,z),(dx,dy)) in enumerate(zip(centre,offsets)):
        row = [(x+dx*w,y+dy*w,z+crossfall*w) for w in (width*.5,0.,-width*.5)]
        points.extend(row)
        ground = [terrain.sample(p[:2]) for p in row]
        stations.append(dict(chainage_m=chainage[i],left_centre_right_m=[list(p) for p in row],
                             ground_m=[v for v,_ in ground],ground_faces=[j for _,j in ground],
                             centre_cut_m=ground[1][0]-z))
        if i:
            for a in ((i-1)*3,(i-1)*3+1):
                faces.extend([(a,a+1,a+4),(a,a+4,a+3)])
    target = Terrain(dict(points=points,faces=faces),terrain.frame)
    assert_area(chainage[-1]*width,fsum(map(area,target.polygons)),"Road strip")
    maximum = max(map(abs,grades))
    checks = {}
    if "max_grade" in data:
        limit = number(data["max_grade"],"max_grade",0,1)
        checks["over_grade_segments"] = [i for i,g in enumerate(grades) if abs(g)>limit+1e-10]
    if "tie_in_tolerance_m" in data:
        limit = number(data["tie_in_tolerance_m"],"tie_in_tolerance_m",0,100)
        checks["off_level_ends"] = [s["chainage_m"] for s in (stations[0],stations[-1])
                                    if abs(s["centre_cut_m"])>limit+1e-10]
    return _surface(terrain,ident,kind,target,
                    dict(width_m=width,crossfall=crossfall,plan_length_m=chainage[-1],
                         centreline_length_m=fsum(dist(a,b) for a,b in zip(centre,centre[1:])),
                         grades=grades,max_abs_grade=maximum,stations=stations,checks=checks))


def plan(data, designs: dict[str,Design]) -> Design:
    """Combine surface options. The first ID owns each overlapping area."""
    mapping(data,"plan","id priority")
    ident = label(data.get("id"),"plan id",100)
    priority = [label(k,"design id",100) for k in sequence(data.get("priority"),"priority",2,50)]
    require(len(priority)==len(set(priority)), "Duplicate plan priority id")
    require(all(k in designs for k in priority), "Plan references an unavailable design")
    owned = defaultdict(list)
    result, deductions = [], []
    gross = []
    for k in priority:
        candidates = designs[k].patches
        gross.extend(candidates)
        for part in candidates:
            pieces = [part.polygon]
            box = bounds(part.polygon)
            for older,owner,owner_box in owned[part.face]:
                if not overlaps(box,owner_box):
                    continue
                remaining = []
                for piece in pieces:
                    both = clip(piece,older.polygon)
                    if not both:
                        remaining.append(piece)
                        continue
                    kept = subtract(piece,older.polygon)
                    assert_area(area(piece),area(both)+fsum(map(area,kept)), "Overlap removal")
                    remaining.extend(kept)
                    diff = max(abs(older.design(v)-part.design(v)) for v in both)
                    deductions.append((owner,k,replace(part,polygon=both),diff))
                pieces = remaining
            result.extend(replace(part,polygon=poly,zone=k+"/"+part.zone) for poly in pieces)
        # Earlier original patches are equivalent to their union. Avoid
        # repeatedly subtracting fragments and expanding the candidate set.
        for part in candidates:
            owned[part.face].append((part,k,bounds(part.polygon)))
    original = quantities(gross)
    removed = quantities([p for _,_,p,_ in deductions])
    final = quantities(result)
    assert_area(original["plan_m2"],removed["plan_m2"]+final["plan_m2"],"Plan union")
    for metric in ("cut_m3","fill_m3"):
        require(abs(original[metric]-removed[metric]-final[metric]) <= max(1e-7,original[metric]*1e-7),
                "Plan overlap volume reconciliation failed")
    differences = defaultdict(float)
    for owner,k,_,diff in deductions:
        differences[owner,k] = max(differences[owner,k],diff)
    conflicts = [dict(owner=owner,other=other,max_level_difference_m=value)
                 for (owner,other),value in sorted(differences.items()) if value>1e-7]
    return Design(ident,"combined",result,dict(priority=priority,gross=original,overlap_deduction=removed,
                                              level_conflicts=conflicts))
