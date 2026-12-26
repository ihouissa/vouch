"""Compare the analytical line, principal section axes and full physical profile."""
from collections import defaultdict
from math import dist,fsum,isclose,sqrt

from ._exchange_geometry import cross,dot,solids,transform
from ._ifc_sections import axis_points
from ._section_profiles import section_circle_data
from ._spatial_transfer import check_spatial


def _rectangles(body,y,z):
    """Integrate the square terms directly on the disjoint physical cells."""
    cx,cy,_ = axis_points(body)[0]
    xs,ys,cells = body._grid
    u,v = body.axes[:2]
    uy,vy,uz,vz = dot(u,y),dot(v,y),dot(u,z),dot(v,z)
    values = []
    for i,j in cells:
        w,h = xs[i+1]-xs[i],ys[j+1]-ys[j]
        a,b = (xs[i]+xs[i+1])/2-cx,(ys[j]+ys[j+1])/2-cy
        # Integrals of the local square and product terms about the centroid.
        uu,vv,uv = w*h*(a*a+w*w/12),w*h*(b*b+h*h/12),w*h*a*b
        values.append((uz*uz*uu+vz*vz*vv+2*uz*vz*uv,
                       uy*uy*uu+vy*vy*vv+2*uy*vy*uv,
                       uy*uz*uu+vy*vz*vv+(uy*vz+uz*vy)*uv))
    return tuple(map(fsum,zip(*values)))


def _properties(body,z,member):
    def same(a,b):
        return isclose(a,b,rel_tol=1e-8,abs_tol=1e-18)
    if not same(body.area,member["section_area"]):
        raise ValueError(f"{body.id}: physical area differs from the analytical member")
    x = body.axes[2]
    if abs(dot(z,x))>1e-8 or not same(dot(z,z),1.):
        raise ValueError(f"{body.id}: member Z must be perpendicular to the centroid line")
    if member["kind"]=="truss":
        if dist(z,tuple(-v for v in body.axes[0]))>1e-8:
            raise ValueError(f"{body.id}: axial element orientation differs from its product")
        return
    if body.annular:
        dims = section_circle_data(body.element)
        iy,iz,yz = dims["Iy_m4"],dims["Iz_m4"],0.
        if not same(dims["J_m4"],member["torsion_constant"]):
            raise ValueError(f"{body.id}: annular torsion disagrees with the physical profile")
    else:
        iy,iz,yz = _rectangles(body,cross(z,x),z)
    if (not same(iy,member["inertia_y"]) or not same(iz,member["inertia_z"])
            or abs(yz)>1e-8*sqrt(iy*iz)):
        raise ValueError(f"{body.id}: principal second moments disagree with the physical profile")


def check_geometry(physical,data,links):
    check_spatial(**data)
    bodies = {b.id:b for b in solids(physical)}
    by_body = defaultdict(list)
    if data["members"].keys()!=links.keys():
        raise ValueError("One physical link is required per analytical member")
    for key,item in links.items():
        by_body[item["physical_id"]].append((item["fraction"],key))
    if by_body.keys()!=bodies.keys():
        raise ValueError("Every analytical member requires a matching physical product")
    for uid,segments in by_body.items():
        body = bodies[uid]
        if body.element.get("section_axis")!="centroid" or not body.element.get("section_profile"):
            raise ValueError(f"{uid}: use an explicit centroidal section")
        start,finish = [transform(body.origin,body.axes,p) for p in axis_points(body)]
        last,previous,section,axis = 0.,None,None,None
        for limits,key in sorted(segments):
            member = data["members"][key]
            first,end = limits
            if first!=last or not 0.<=first<end<=1. or (previous and member["start"]!=previous):
                raise ValueError(f"{uid}: non-contiguous member segments")
            for k,fraction in zip(("start","end"),limits):
                point = [a+(b-a)*fraction for a,b in zip(start,finish)]
                if dist(point,data["nodes"][member[k]])>1e-7:
                    raise ValueError(f"{uid}: analytical endpoint is off its physical centroid line")
            signature = {k:v for k,v in member.items() if k not in ("start","end","uniform","joints","reference_z")}
            direction = links[key]["axis_z"]
            if section is not None and (signature!=section or dist(direction,axis)>1e-9):
                raise ValueError(f"{uid}: split section properties disagree")
            if member["kind"]=="frame" and any(0.<v<1. and joint!="rigid" for v,joint in zip(limits,member["joints"])):
                raise ValueError(f"{uid}: a split in one profile must retain its rigid connection")
            _properties(body,direction,member)
            section,last,previous,axis = signature,end,member["end"],direction
        if last!=1.:
            raise ValueError(f"{uid}: analytical segments do not cover the physical member")
    return bodies
