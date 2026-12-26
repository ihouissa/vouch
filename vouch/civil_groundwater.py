"""Reference checks on well levels and independent three-point head planes.

The horizontal gradient points upward. Bearings describe decreasing head or
the Darcy flux, clockwise from grid north. No automatic well grouping, datum
shift, screen interpretation, pumping correction or spatial extrapolation.
"""
from __future__ import annotations

from csv import writer
from io import StringIO
from itertools import combinations, product
from math import atan2, cos, degrees, dist, fsum, hypot, radians, sin

from .civil_geometry import (CivilError, Plane, cross, label, mapping, named, number,
                            positive, require, sequence, xy)
from .civil_terrain import Frame, Terrain
from .standards import RuleError, _day


def _well(key,spec,frame,tolerance):
    mapping(spec,"well","id xy observed_on aquifer source head_m casing_m depth_m total_depth_m "
            "reported_head_m head_bound_m")
    location=xy(spec.get("xy"),"well")
    frame.check([location])
    day=spec.get("observed_on")
    if day!="synthetic":
        try:
            _day(day)
        except RuleError as exc:
            raise CivilError("Record the well date as YYYY-MM-DD or synthetic") from exc
    result=dict(id=key,xy=list(location),observed_on=day,source=label(spec.get("source"),"well source"))
    if "aquifer" in spec:
        result["aquifer"]=label(spec["aquifer"],"common aquifer and screen interval")
    if "head_bound_m" in spec:
        result["head_bound_m"]=number(spec["head_bound_m"],"head bound",0,1000)
    if "head_m" in spec:
        require(not {"casing_m","depth_m","total_depth_m","reported_head_m"}&spec.keys(),
                "Choose a direct head or a casing depth record")
        result["head_m"]=number(spec["head_m"],"head",-12000,12000)
        result["basis"]="direct"
    else:
        casing=number(spec.get("casing_m"),"reference elevation",-12000,12000)
        depth=number(spec.get("depth_m"),"depth below casing",0,12000)
        total=positive(spec.get("total_depth_m"),"total depth below casing",12000)
        require(depth<total,"Water must stand above the well base")
        head=number(casing-depth,"calculated level",-12000,12000)
        result.update(basis="casing",casing_m=casing,depth_m=depth,total_depth_m=total,
                      head_m=head,water_column_m=total-depth,base_m=casing-total)
        if "reported_head_m" in spec:
            reported=number(spec["reported_head_m"],"reported head",-12000,12000)
            residual=head-reported
            result.update(reported_head_m=reported,residual_m=residual,
                          matches=abs(residual)<=tolerance+1e-11)
    return result


def _bearing(v):
    if not any(v):
        return None
    angle=degrees(atan2(v[0],v[1]))%360.
    return 0. if angle==360 else angle


def _change(a,b):
    return (b-a+180.)%360.-180.


def _minimum(a,b):
    """Distance between the origin and a segment. The closest point can be internal."""
    dx,dy=b[0]-a[0],b[1]-a[1]
    denominator=dx*dx+dy*dy
    if denominator==0:
        return hypot(*a)
    t=max(0.,min(1.,-(a[0]*dx+a[1]*dy)/denominator))
    return hypot(a[0]+t*dx,a[1]+t*dy)


def _interval(nominal,corners,contains_zero):
    # A linear image of the eight corners spans the uncertainty polygon.
    # If zero lies outside, a minimum length lies on one of its edges.
    # All corner pairs include every edge, and each segment is feasible.
    length=hypot(*nominal)
    maximum=max(hypot(*v) for v in corners)
    minimum=0. if contains_zero else min(_minimum(a,b) for a,b in combinations(corners,2))
    axis=_bearing(nominal)
    resolved=not contains_zero and minimum>maximum*1e-13 and axis is not None
    bounds=None
    if resolved:
        offsets=[_change(axis,_bearing(p)) for p in corners]
        bounds=[min(offsets),max(offsets)]
    return dict(east=nominal[0],north=nominal[1],magnitude=length,
                magnitude_range=[minimum,maximum],azimuth_deg=axis if resolved else None,
                azimuth_offsets_deg=bounds,direction_resolved=resolved)


def _down(points):
    surface=Plane.through(*points)
    return (-surface.east,-surface.north)


def _flux(item,down,corners,contains_zero,direction):
    mapping(item,"aquifer case","id source major_m_day minor_m_day axis_deg effective_porosity")
    source=label(item.get("source"),"conductivity source")
    high=positive(item.get("major_m_day"),"major conductivity",1e7)
    low=positive(item.get("minor_m_day"),"minor conductivity",high)
    require(high<=low*1e9,"Conductivity ratio exceeds the numerical limit of 1e9")
    angle=number(item.get("axis_deg"),"major axis",0,180)
    require(angle<180,"Use a conductivity axis in [0,180) degrees clockwise from grid north")
    theta=radians(angle)
    east,north=sin(theta),cos(theta)
    # K = minor I + (major-minor) u u^T with principal unit vector u.
    xx=low+(high-low)*east*east
    yy=low+(high-low)*north*north
    xy=(high-low)*east*north
    def q(v):
        return (fsum([xx*v[0],xy*v[1]]),fsum([xy*v[0],yy*v[1]]))
    discharge=_interval(q(down),[q(v) for v in corners],contains_zero)
    resolved=discharge["direction_resolved"] and direction is not None
    extra=_change(direction,discharge["azimuth_deg"]) if resolved else None
    result=dict(id=item["id"],source=source,major_m_day=high,minor_m_day=low,axis_deg=angle,
                tensor_m_day=[[xx,xy],[xy,yy]],specific_discharge_m_day=discharge,deflection_deg=extra)
    if "effective_porosity" in item:
        n=positive(item["effective_porosity"],"effective porosity",1)
        result.update(effective_porosity=n,
                      pore_speed_m_day=discharge["magnitude"]/n,
                      pore_speed_range_m_day=[v/n for v in discharge["magnitude_range"]])
    return result


def _profiles(keys,sections,terrain,surfaces):
    data={}
    for key in sequence(keys,"head sections",0,100):
        label(key,"section id")
        require(key in sections and key not in data,"Choose a distinct available section for the head plane")
        section=sections[key]
        a,b=section["start_xy"],section["end_xy"]
        # The triangle is convex, so coverage of both ends proves full coverage.
        for point in (a,b):
            terrain.sample(point)
        data[key]={k:[[0.,p(a)],[section["length_m"],p(b)]] for k,p in surfaces.items()}
    return data


def _triangle(key,item,wells,frame,sections):
    mapping(item,"head triangle","id wells source sections contour_levels_m cases")
    source=label(item.get("source"),"head triangle source")
    names=[label(s,"well id") for s in sequence(item.get("wells"),"well IDs",3,3)]
    require(len(set(names))==3 and set(names)<=wells.keys(),"Select three distinct available wells")
    rows=[wells[s] for s in names]
    require(all(r.get("matches",True) for r in rows),"Resolve the head mismatch before interpolation")
    require(len({r["observed_on"] for r in rows})==1,"Use one measurement date per triangle")
    require(all("aquifer" in r for r in rows) and len({r["aquifer"] for r in rows})==1,
            "Confirm the same aquifer and screen interval for all three wells")
    require(all("head_bound_m" in r for r in rows),"Declare a head displacement scenario for each well")
    vertices=[(*r["xy"],r["head_m"]) for r in rows]
    longest=max(dist(a[:2],b[:2]) for a,b in combinations(vertices,2))
    determinant=cross(*vertices)
    require(longest>1e-5 and abs(determinant)>longest*max(1e-5,longest*1e-9),
            "Head triangle has coincident or nearly collinear locations")
    terrain=Terrain(dict(points=vertices,faces=[[0,1,2]]),frame)
    error=[r["head_bound_m"] for r in rows]
    def moved(signs):
        return [(x,y,h+e*s) for (x,y,h),e,s in zip(vertices,error,signs)]
    low,high=moved([-1]*3),moved([1]*3)
    require(all(abs(p[2])<=12000 for p in low+high),"Head bounds exceed the supported elevation range")
    zeros=max(p[2] for p in low)<=min(p[2] for p in high)
    down=_down(vertices)
    corners=[_down(moved(signs)) for signs in product((-1,1),repeat=3)]
    vector=_interval(down,corners,zeros)
    cases={k:_flux(spec,down,corners,zeros,vector["azimuth_deg"])
           for k,spec in named(item.get("cases",[]),"conductivity cases",12)}
    surfaces={"lower":Plane.through(*low),"nominal":Plane.through(*vertices),"upper":Plane.through(*high)}
    profiles=_profiles(item.get("sections",[]),sections,terrain,surfaces)
    levels=terrain.contours(item["contour_levels_m"]) if "contour_levels_m" in item else []
    return dict(id=key,source=source,wells=names,observed_on=rows[0]["observed_on"],aquifer=rows[0]["aquifer"],
                area_m2=abs(determinant)/2,min_altitude_m=abs(determinant)/longest,
                clockwise=determinant<0,head_gradient=[-v for v in down],decreasing_head=vector,
                zero_possible=zeros,sections=profiles,contours=levels,cases=cases)


def groundwater(spec,frame,sections):
    mapping(spec,"groundwater","units crs vertical_datum source comparison_tolerance_m wells triangles")
    reference=Frame.read(spec)
    require((reference.crs,reference.vertical_datum)==(frame.crs,frame.vertical_datum),
            "Wells and study must share the same CRS and vertical datum")
    tolerance=number(spec.get("comparison_tolerance_m"),"head comparison tolerance",0,100.)
    wells,triangles,errors={},{},[]
    readings=sequence(spec.get("wells"),"wells",1,1000)
    for key,item in named(readings,"well",1000):
        try:
            wells[key]=_well(key,item,frame,tolerance)
            require(wells[key].get("matches",True),"Reported and derived well heads differ")
        except CivilError as exc:
            errors.append(dict(id=key,reason=str(exc)))
    for key,item in named(spec.get("triangles",[]),"head triangles",24):
        try:
            triangles[key]=_triangle(key,item,wells,frame,sections)
        except CivilError as exc:
            errors.append(dict(id=key,reason=str(exc)))
    return dict(source=reference.source,comparison_tolerance_m=tolerance,wells=wells,triangles=triangles,
                errors=errors,assumptions=[
                    "All depth measurements start at the stated casing. No density or pumping correction.",
                    "Each triangle assumes simultaneous heads, one screened hydraulic unit and a planar head field.",
                    "Grid coordinates stay fixed. Head bounds describe a test range, not confidence limits.",
                    "No direction where equal heads are possible. Bearings run clockwise from grid north.",
                    "Specific discharge uses a horizontal constant tensor. Pore speed assumes the stated porosity.",
                    "Check offsets, screen intervals, timing and hydraulic connection before interpretation."])


def _csv(names,rows):
    stream=StringIO(newline="")
    table=writer(stream,lineterminator="\n")
    table.writerow(names.split())
    for row in rows:
        table.writerow(["'"+v if isinstance(v,str) and v.startswith(("=","-","+","@")) else v for v in row])
    return stream.getvalue().encode()


def head_files(study):
    """Retain inconsistent levels in the check CSV only."""
    fields="id observed_on basis casing_m depth_m total_depth_m base_m water_column_m " \
           "head_m reported_head_m residual_m matches head_bound_m aquifer source"
    def rows():
        for item in study["wells"].values():
            yield [*item["xy"],*(item.get(k) for k in fields.split())]
    files={"well-heads.csv":_csv("east_m north_m "+fields,rows())}
    if not study["triangles"]:
        return files

    def vectors():
        def components(v):
            return [v["east"],v["north"],v["magnitude"],*v["magnitude_range"],v["azimuth_deg"],
                    *(v["azimuth_offsets_deg"] or [None,None])]
        for name,triangle in study["triangles"].items():
            yield [name,"","decreasing head","m/m",*components(triangle["decreasing_head"]),None,None]
            for key,item in triangle["cases"].items():
                yield [name,key,"specific discharge","m/day",*components(item["specific_discharge_m_day"]),
                       item["deflection_deg"],item.get("pore_speed_m_day")]
    files["head-vectors.csv"]=_csv("triangle case quantity units east north magnitude lower upper "
                                    "azimuth_deg min_offset_deg max_offset_deg "
                                    "deflection_deg pore_speed_m_day",vectors())
    return files
