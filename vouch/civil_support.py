"""Survey spacing and perturbation diagnostics for existing TIN faces.

The support test does not assert measurement accuracy. Radius r is a supplied
scenario for independent horizontal movements of vertices. Insetting the
triangle by r gives points covered for every such perturbation of a fixed face.
No new diagonal can bridge a rejected area during trimming.
"""
from __future__ import annotations

from collections import Counter
from csv import writer
from io import StringIO
from math import atan2,degrees,dist,fsum,hypot

from .civil_geometry import (EPS, area, assert_area, cross, label, mapping, named, number, pairs, positive,
                             require, side, xy)
from .civil_terrain import Terrain


def _triangle(terrain,index,radius,vertical,limit,angle):
    p=terrain.polygons[index]
    plane=terrain.planes[index]
    a,b,c=p
    opposite=[dist(b,c),dist(c,a),dist(a,b)]
    longest=max(opposite)
    determinant=cross(a,b,c)
    width=determinant/longest
    perimeter=fsum(opposite)
    inradius=determinant/perimeter
    # The narrowest strip containing a triangle has its base on the longest edge.
    # A line can intersect all three independent horizontal discs iff width <= 2r.
    smallest=min(degrees(atan2(determinant,(u[0]-v[0])*(w[0]-v[0])+(u[1]-v[1])*(w[1]-v[1])))
                 for u,v,w in ((a,b,c),(b,c,a),(c,a,b)))
    flags=[]
    if longest>limit+EPS:
        flags.append("long edge")
    if smallest+1e-9<angle:
        flags.append("small angle")
    if width<=2*radius+EPS:
        flags.append("possible collinearity")
    inner=[]
    if inradius>radius+EPS:
        centre=[a[i]+fsum(length*(point[i]-a[i]) for length,point in zip(opposite,p))/perimeter
                for i in (0,1)]
        ratio=1-radius/inradius
        inset=[tuple(value+(mid-value)*(1-ratio) for value,mid in zip(point,centre)) for point in p]
        if area(inset)>1e-8:
            # Allow a small coordinate subtraction error on a translated grid.
            require(abs(area(inset)-ratio*ratio*determinant/2)<=max(1e-7,longest*5e-7),
                    "Inward offset failed its area check")
            inner=inset
    if not inner:
        flags.append("no resolved interior")
    grade=hypot(plane.east,plane.north)
    included=not flags
    return dict(id=index,vertices=list(terrain.faces[index]),plan_m2=determinant/2,
                longest_edge_m=longest,minimum_angle_deg=smallest,strip_width_m=width,
                inradius_m=inradius,grade_ratio=grade,eligible=included,flags=flags,
                interior=[[x,y,plane((x,y))] for x,y in inner] if included else [],
                interior_m2=area(inner) if included else 0.,
                level_bound_m=vertical+radius*grade if included and vertical is not None else None)


def _probe(terrain,rows,radius,key,spec):
    mapping(spec,"support probe","id xy")
    point=xy(spec.get("xy"),"support query")
    terrain.frame.check([point])
    result=dict(id=key,xy=list(point))
    candidates=[]
    for i in terrain.index.candidates((*point,*point)):
        clearance=min(side(a,b)(point) for a,b in pairs(terrain.polygons[i]))
        if clearance>=-EPS:
            candidates.append((rows[i]["eligible"],clearance,-i))
    if not candidates:
        return result|dict(status="outside")
    eligible,clearance,minus=max(candidates)
    index=-minus
    result.update(source_face=index,nearest_edge_m=max(0,clearance))
    if not eligible:
        return result|dict(status="excluded")
    if clearance<radius-EPS:
        return result|dict(status="edge band")
    bound=rows[index]["level_bound_m"]
    z=terrain.planes[index](point)
    result.update(status="interior",nominal_level_m=z)
    if bound is not None:
        result.update(lower_m=z-bound,upper_m=z+bound)
    return result


def inspect(terrain,spec):
    """Return support diagnostics without changing the source surface."""
    mapping(spec,"survey support","source mode max_edge_m min_angle_deg horizontal_test_m vertical_test_m probes")
    source=label(spec.get("source"),"support criteria source")
    mode=spec.get("mode")
    require(mode in ("inspect","trim"),"Use inspect or trim for survey support")
    require(len(terrain.faces)<=25000,"Crop to 25,000 faces for detailed support checks")
    limit=positive(spec.get("max_edge_m"),"maximum nominal edge",1e6)
    angle=number(spec.get("min_angle_deg"),"minimum nominal angle",0,60)
    radius=number(spec.get("horizontal_test_m"),"horizontal disc radius",0,1e5)
    vertical=number(spec["vertical_test_m"],"vertical test displacement",0,1e4) if "vertical_test_m" in spec else None
    rows=[_triangle(terrain,i,radius,vertical,limit,angle) for i in range(len(terrain.faces))]
    passed=[row for row in rows if row["eligible"]]
    nominal=fsum(row["plan_m2"] for row in passed)
    area_lost=fsum(row["plan_m2"] for row in rows if not row["eligible"])
    interior=fsum(row["interior_m2"] for row in passed)
    source_stats=terrain.report()
    assert_area(source_stats["plan_m2"],nominal+area_lost,"Survey support partition")
    require(interior<=nominal+max(EPS,nominal*1e-8),"Interior exceeds supporting surface")
    flags=Counter(flag for row in rows for flag in row["flags"])
    probes=[_probe(terrain,rows,radius,key,probe)
            for key,probe in named(spec.get("probes",[]),"support probes",5000)]
    return dict(source=source,mode=mode,max_edge_m=limit,min_angle_deg=angle,horizontal_test_m=radius,
                vertical_test_m=vertical,source_survey=source_stats,eligible_faces=len(passed),
                excluded_faces=len(rows)-len(passed),eligible_m2=nominal,excluded_m2=area_lost,
                interior_m2=interior,reasons=dict(flags),points=[list(p) for p in terrain.points],
                faces=rows,probes=probes,review_required=True,issue_allowed=False,
                assumptions=[
                    "Project criteria apply to nominal horizontal edge lengths and interior angles.",
                    "The test moves each vertex independently in a horizontal disc. Connectivity stays fixed.",
                    "Interior points remain in the same triangle under this displacement test.",
                    "A separate vertical test adds a bound on linear interpolation at interior probes only.",
                    "No allowance for retriangulation, datum error, unmeasured breaks or actual terrain curvature.",
                    "Inspect creates no active terrain. Trim keeps whole eligible nominal faces, including edge bands."])


def retain(terrain,review):
    """Extract a subset of existing triangles. Never triangulate over a rejected face."""
    if review["mode"]=="inspect":
        return None
    indices=[row["id"] for row in review["faces"] if row["eligible"]]
    require(indices,"No eligible terrain faces. Obtain denser or more accurate survey data")
    vertices=sorted({vertex for i in indices for vertex in terrain.faces[i]})
    if len(indices)==len(terrain.faces):
        active=terrain
    else:
        new_index={index:n for n,index in enumerate(vertices)}
        spec=dict(points=[terrain.points[i] for i in vertices],
                  faces=[[new_index[j] for j in terrain.faces[i]] for i in indices])
        if terrain.uncertainty is not None:
            spec["vertical_uncertainty_m"]=terrain.uncertainty
        if terrain.breaklines is not None:
            spec["breaklines"]=[{k:line[k] for k in ("id","source","xyz_m")}
                                for line in terrain.breaklines["lines"]]
        active=Terrain(spec,terrain.frame)
        active.method="subset of supplied or generated faces after support test"
        assert_area(review["eligible_m2"],active.report()["plan_m2"],"Retained terrain")
    review["source_faces_for_active"]=indices
    review["source_points_for_active"]=vertices
    return active


def support_csv(summary):
    stream=StringIO(newline="")
    table=writer(stream,lineterminator="\n")
    table.writerow(["source_face","a","b","c","plan_m2","longest_edge_m","minimum_angle_deg",
                    "strip_width_m","inradius_m","grade_ratio","eligible","interior_m2","level_bound_m","flags"])
    for row in summary["faces"]:
        table.writerow([row["id"],*row["vertices"],row["plan_m2"],row["longest_edge_m"],
                        row["minimum_angle_deg"],row["strip_width_m"],row["inradius_m"],row["grade_ratio"],
                        int(row["eligible"]),row["interior_m2"],row["level_bound_m"]," | ".join(row["flags"])])
    return stream.getvalue().encode()
