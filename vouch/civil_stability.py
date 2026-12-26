"""Static circular slip trials by the Simplified Bishop method in a vertical section.

These are review calculations on explicitly supplied surfaces. They do not locate
a general critical failure surface or establish a code or site acceptance test.
"""
from __future__ import annotations

from bisect import bisect_right
import csv
from io import StringIO
from math import asin,atan2,cos,degrees,fsum,hypot,inf,radians,sin,sqrt,tan

from .civil_geometry import (EPS,CivilError,count,label,mapping,named,number,positive,
                             require,sequence,xy)


def equilibrium(terms):
    """Solve the positive-denominator branch using dimensionless coefficients.

    D = sum(W sin a) must be positive. The ith ratio is
    [c b + (W - u b) tan(phi)] / D. After dividing Bishop's equation by F,
    each summand r/(F cos(a) + sin(a) tan(phi)) decreases monotonically.
    """
    coefficients=[]
    for term in sequence(terms,"reduced slice terms",2,1500):
        mapping(term,"slice term","resistance_ratio base_deg friction_deg")
        a=radians(number(term.get("base_deg"),"base angle",-89.99,89.99))
        phi=radians(number(term.get("friction_deg"),"friction angle",0,89))
        ratio=number(term.get("resistance_ratio"),"resistance ratio",0,1e8)
        coefficients.append((ratio,cos(a),sin(a)*tan(phi)))
    require(any(r>0 for r,c,d in coefficients),"No shear resistance within the stated model")
    def residual(factor):
        values=[]
        for r,c,d in coefficients:
            if r==0:
                continue
            denominator=factor*c+d
            if denominator<=0:
                return inf
            values.append(r/denominator)
        return fsum(values)-1
    low=max(0.,max(-d/c for r,c,d in coefficients))
    require(residual(low)>0,"No root on the compressive denominator branch")
    high=max(1.,2*low)
    while residual(high)>0:
        high*=2
        require(high<=1e7,"Ill-conditioned trial with excessive resistance to drive ratio")
    for _ in range(90):
        mid=(low+high)/2
        if residual(mid)>0:
            low=mid
        else:
            high=mid
    factor=(low+high)/2
    require(factor>1e-10 and abs(residual(factor))<=1e-9,"Unresolved Bishop equilibrium")
    m=[c+d/factor for r,c,d in coefficients]
    require(min(m)>1e-8,"Slice reaction denominator is singular")
    return dict(factor_of_safety=factor,m_alpha=m,minimum_m_alpha=min(m),
                relative_equilibrium_residual=residual(factor))


def _profile(data,what):
    points=[]
    for p in sequence(data,what,2,512):
        x,y=xy(p,what)
        require(-12000<=y<=12000 and (not points or x-points[-1][0]>EPS),
                "Profile stations must increase. Use metre elevations")
        # An unchanged plane split by an unrelated TIN diagonal must not
        # introduce a new slice boundary. Keep true profile bends.
        if len(points)>=2:
            (u,h),(v,k)=points[-2:]
            if abs(h+(y-h)*(v-u)/(x-u)-k)<1e-10:
                points.pop()
        points.append((x,y))
    return points


def _surface(spec,sections):
    require(("profile" in spec)!=("section" in spec),"Supply profile points or one measured section")
    if "profile" in spec:
        return _profile(spec["profile"],"slope profile"),None
    ref=mapping(spec["section"],"section","id surface")
    key=label(ref.get("id"),"section id")
    surface=ref.get("surface")
    require(key in sections and surface in ("ground","proposed"),"Choose a measured ground or proposed section")
    profile=[]
    for part in sections[key]["segments"]:
        heights=part[surface+"_m"]
        require(heights is not None,"The grade must cover the full slope section")
        start,end=part["start_m"],part["end_m"]
        if not profile:
            profile.append((start,heights[0]))
        require(abs(profile[-1][0]-start)<=1e-7 and abs(profile[-1][1]-heights[0])<=1e-7,
                "The slope section must be continuous")
        profile.append((end,heights[1]))
    return _profile(profile,"section"),ref


def _level(points,x):
    require(points[0][0]-EPS<=x<=points[-1][0]+EPS,"Point lies beyond the supplied profile")
    i=max(0,min(len(points)-2,bisect_right(points,(x,inf))-1))
    (u,w),(v,z)=points[i:i+2]
    return w+(x-u)*(z-w)/(v-u)


def _intersections(points,center,radius):
    """Line-circle roots restricted to the lower semicircle and segment extent."""
    x0,z0=center
    roots=[]
    for (a,h),(b,k) in zip(points,points[1:]):
        u,v=b-a,k-h
        length=hypot(u,v)
        ux,uz=u/length,v/length
        projection=(x0-a)*ux+(z0-h)*uz
        offset=abs((x0-a)*uz-(z0-h)*ux)
        if offset>radius+EPS:
            continue
        delta=sqrt(max(0.,(radius-offset)*(radius+offset)))
        for s in [projection-delta,projection+delta]:
            if -EPS<=s<=length+EPS and h+s*uz<=z0+EPS:
                x=max(a,min(b,a+s*ux))
                if not roots or x-roots[-1]>EPS:
                    roots.append(x)
    return roots


def _base(center,radius,x):
    distance=abs(x-center[0])
    require(distance<=radius+EPS,"Invalid slip on the lower semicircle")
    return center[1]-sqrt(max(0.,(radius-distance)*(radius+distance)))


def _soil(spec,ground):
    mapping(spec,"material","source unit_weight_kN_m3 cohesion_kPa friction_deg "
            "surcharge_kPa water")
    source=label(spec.get("source"),"material source")
    weight=positive(spec.get("unit_weight_kN_m3"),"total unit weight",100)
    cohesion=number(spec.get("cohesion_kPa"),"cohesion",0,1e5)
    friction=number(spec.get("friction_deg"),"friction",0,89)
    require(cohesion>0 or friction>0,"Declare positive material resistance")
    surcharge=number(spec.get("surcharge_kPa"),"surcharge",0,1e5)
    water,water_weight=None,0.
    if "water" in spec:
        item=mapping(spec["water"],"water","source profile unit_weight_kN_m3")
        label(item.get("source"),"water source")
        water=_profile(item.get("profile"),"piezometric profile")
        water_weight=positive(item.get("unit_weight_kN_m3"),"water unit weight",100)
        require(water_weight<weight,"Unit weight must exceed the weight of water")
        require(water[0][0]==ground[0][0] and water[-1][0]==ground[-1][0],
                "Match water and ground profile extents")
        require(all(_level(water,x)<=_level(ground,x)+EPS for x,z in ground+water),
                "External water loads are unsupported")
    return dict(weight=weight,cohesion=cohesion,friction=friction,surcharge=surcharge,
                water=water,water_weight=water_weight,source=source)


def _intervals(ground,water,center,radius):
    first=_intersections(ground,center,radius)
    require(len(first)==2,"A trial needs two distinct ground intersections")
    start,end=first
    require(end-start>1e-4 and max(abs(x-center[0]) for x in first)<radius-EPS,
            "Vertical or unresolved circle endpoint")
    divisions=[start,end]
    for x,z in ground:
        if start+EPS<x<end-EPS:
            divisions.append(x)
    check=divisions+[(start+end)/2]
    require(all(_level(ground,x)<center[1]-EPS for x in check),
            "Use a trial centre above the ground along the slip")
    require(all(_level(ground,x)>_base(center,radius,x)+EPS for x in check[2:]),
            "The trial must lie below the surface")
    if water:
        divisions.extend(x for x,z in water if start+EPS<x<end-EPS)
        divisions.extend(x for x in _intersections(water,center,radius) if start+EPS<x<end-EPS)
    return sorted(divisions)


def _mesh(divisions,n):
    a,b=divisions[0],divisions[-1]
    mesh=list(divisions)
    for i in range(1,n):
        x=a+(b-a)*i/n
        j=bisect_right(divisions,x)
        if min(x-divisions[j-1],divisions[j]-x)>EPS:
            mesh.append(x)
    ordered=[]
    for x in sorted(mesh):
        if not ordered or x-ordered[-1]>EPS:
            ordered.append(x)
    require(len(ordered)<=1501,"Reduce the number of slice boundaries")
    return ordered


def _segment_area(a,b,center,radius):
    """Area between the lower arc and its chord. Series avoids small-angle loss."""
    theta=asin((b-center[0])/radius)-asin((a-center[0])/radius)
    d=theta-sin(theta) if theta>.01 else theta**3*(1/6-theta**2/120+theta**4/5040)
    return .5*radius**2*d


def _solve(ground,soil,center,radius,direction,mesh):
    phi=soil["friction"]
    mu=tan(radians(phi))
    c=soil["cohesion"]
    water=soil["water"]
    rows=[]
    for a,b in zip(mesh,mesh[1:]):
        width=b-a
        l,r=_base(center,radius,a),_base(center,radius,b)
        h,k=_level(ground,a),_level(ground,b)
        segment=_segment_area(a,b,center,radius)
        area=.5*width*(h+k-l-r)+segment
        require(area>0,"Slice has nonpositive area")
        weight=area*soil["weight"]+width*soil["surcharge"]
        head=0.
        if water:
            mid=(a+b)/2
            if _level(water,mid)>_base(center,radius,mid):
                head=.5*(_level(water,a)+_level(water,b)-l-r)+segment/width
        pressure=soil["water_weight"]*max(0.,head)
        angle=atan2(direction*(l-r),width)
        driving=weight*sin(angle)
        resistance=c*width+(weight-pressure*width)*mu
        rows.append(dict(start_m=a,end_m=b,top_m=[h,k],base_m=[l,r],base_deg=degrees(angle),
                         width_m=width,area_m2=area,weight_kN_m=weight,pore_pressure_kPa=pressure,
                         driving_kN_m=driving,resistance_term_kN_m=resistance))
    drive=fsum(r["driving_kN_m"] for r in rows)
    require(drive>1e-9,"No positive driving moment in the selected direction")
    terms=[dict(base_deg=r["base_deg"],friction_deg=phi,resistance_ratio=r["resistance_term_kN_m"]/drive)
           for r in rows]
    result=equilibrium(terms)
    factor=result["factor_of_safety"]
    tension=[]
    for i,(row,m) in enumerate(zip(rows,result.pop("m_alpha")),1):
        alpha=radians(row["base_deg"])
        width=row["width_m"]
        length=width/cos(alpha)
        weight=row["weight_kN_m"]
        pressure=row["pore_pressure_kPa"]
        normal=(weight-pressure*width-c*width*tan(alpha)/factor)/m
        capacity=c*length+normal*mu
        shear=capacity/factor
        balance=(normal+pressure*length)*cos(alpha)+shear*sin(alpha)-weight
        if normal< -1e-8:
            tension.append(i)
        row.update(id=i,m_alpha=m,base_length_m=length,effective_normal_kN_m=normal,
                   mobilised_shear_kN_m=shear,vertical_residual_kN_m=balance)
    vertical=max(abs(r["vertical_residual_kN_m"]) for r in rows)
    moment=radius*(fsum(r["mobilised_shear_kN_m"] for r in rows)-drive)
    require(vertical<=max(1e-7,max(r["weight_kN_m"] for r in rows)*1e-9) and
            abs(moment)<=max(1e-6,drive*radius*1e-9),"Unresolved vertical or moment balance")
    return result|dict(ground_area_m2=fsum(r["area_m2"] for r in rows),driving_moment_kNm_m=drive*radius,
                       moment_residual_kNm_m=moment,max_vertical_residual_kN_m=vertical,
                       tensile_slices=tension,actual_slices=len(rows),slices=rows)


def _trials(spec,ground):
    require(("circles" in spec)!=("grid" in spec),"Supply trial circles or a finite centre grid")
    if "circles" in spec:
        records=list(named(spec["circles"],"trial circles",128))
        require(records,"Supply one or more trial circles")
        for key,row in records:
            mapping(row,"trial circle","id centre_m radius_m through_station_m")
            require(("radius_m" in row)!=("through_station_m" in row),"Declare a radius or a ground station")
            center=xy(row.get("centre_m"),"centre")
            if "radius_m" in row:
                radius=positive(row["radius_m"],"radius",1e6)
            else:
                x=number(row["through_station_m"],"ground station")
                radius=positive(hypot(center[0]-x,center[1]-_level(ground,x)),"radius",1e6)
            yield key,center,radius
    else:
        grid=mapping(spec["grid"],"centre grid","stations_m levels_m through_stations_m")
        def values(key):
            vals=[number(n,key) for n in sequence(grid.get(key),key,1,128)]
            require(len(vals)==len(set(vals)),"Repeated grid coordinate")
            return sorted(vals)
        x_values,levels,toes=map(values,("stations_m","levels_m","through_stations_m"))
        require(len(x_values)*len(levels)*len(toes)<=128,"Limit the grid to 128 trials")
        index=0
        for x in x_values:
            for z in levels:
                for s in toes:
                    index+=1
                    radius=positive(hypot(s-x,_level(ground,s)-z),"radius",1e6)
                    yield f"trial-{index:03d}",(x,z),radius


def _head_profile(material,section,groundwater):
    """Link only a section whose two endpoints the head triangle covers."""
    water=mapping(material,"material").get("water")
    if not isinstance(water,dict) or "groundwater" not in water:
        return material,None
    mapping(water,"water","source unit_weight_kN_m3 groundwater")
    request=mapping(water["groundwater"],"head selection","triangle level")
    triangle=label(request.get("triangle"),"head triangle")
    level=label(request.get("level"),"head level")
    require(level in ("lower","nominal","upper"),"Select a lower, nominal or upper head plane")
    require(section and groundwater and triangle in groundwater["triangles"],
            "Use a measured section and an available groundwater triangle")
    record=groundwater["triangles"][triangle]
    key=section["id"]
    require(key in record["sections"],"Request the same slope section in the head triangle")
    source=label(water.get("source"),"water source")
    resolved=dict(source=source,unit_weight_kN_m3=water.get("unit_weight_kN_m3"),
                  profile=record["sections"][key][level])
    return material|{"water":resolved},dict(triangle=triangle,section=key,level=level,
                                          observed_on=record["observed_on"],wells=record["wells"])


def stability(spec,sections,groundwater=None):
    mapping(spec,"stability","source profile section material direction circles grid "
            "nominal_slices factor_change_limit reduced")
    source=label(spec.get("source"),"slope study source")
    header=dict(method="Simplified Bishop",source=source,review_required=True,issue_allowed=False)
    if "reduced" in spec:
        mapping(spec,"reduced study","source reduced")
        return header|dict(mode="dimensionless terms",terms=spec["reduced"],errors=[],
                           assumptions=["Supplied ratios include the total driving force denominator.",
                                        "No geometric, stress, unit or stability assessment from reduced terms."],
                           **equilibrium(spec["reduced"]))
    ground,section=_surface(spec,sections)
    material,selection=_head_profile(spec.get("material"),section,groundwater)
    if selection:
        header["groundwater_reference"]=selection
    soil=_soil(material,ground)
    mode=spec.get("direction")
    require(mode in ("increasing","decreasing"),"Choose increasing or decreasing station for sliding")
    direction=1 if mode=="increasing" else -1
    nominal=count(spec.get("nominal_slices"),"nominal slices",6,256)
    change_limit=positive(spec.get("factor_change_limit"),"factor change limit",1)
    errors=[]
    cases={}
    lowest=None
    details=None
    for key,center,radius in _trials(spec,ground):
        try:
            divisions=_intervals(ground,soil["water"],center,radius)
            require(direction*(_level(ground,divisions[0])-_level(ground,divisions[-1]))>EPS,
                    "Trial end elevations conflict with the sliding direction")
            coarse=_solve(ground,soil,center,radius,direction,_mesh(divisions,nominal))
            fine=_solve(ground,soil,center,radius,direction,_mesh(divisions,nominal*2))
            delta=abs(fine["factor_of_safety"]-coarse["factor_of_safety"])
            flags=[]
            if delta>change_limit:
                flags.append("slice refinement")
            if fine["tensile_slices"]:
                flags.append("tensile base reaction")
            slices=fine.pop("slices")
            cases[key]=fine|dict(centre_m=list(center),radius_m=radius,
                                 span_m=[divisions[0],divisions[-1]],
                                 coarse_factor=coarse["factor_of_safety"],coarse_count=coarse["actual_slices"],
                                 absolute_change=delta,flags=flags)
            if lowest is None or fine["factor_of_safety"]<cases[lowest]["factor_of_safety"]:
                lowest=key
                details=slices
        except CivilError as exc:
            errors.append(dict(id=key,centre_m=list(center),radius_m=radius,reason=str(exc)))
    return header|dict(mode="finite circular trials",direction=mode,profile=[list(p) for p in ground],
                       section=section,material=material,nominal_slices=nominal,
                       factor_change_limit=change_limit,trials=cases,lowest_computed_id=lowest,
                       lowest_trial_slices=details,errors=errors,
                       flagged_trials=[k for k,v in cases.items() if v["flags"]],
                       assumptions=["Static plane strain. One homogeneous total unit weight and strength pair.",
                                    "One lower semicircle. The centre stays above the trial ground.",
                                    "Uniform vertical surcharge. Hydrostatic head from the stated water line only.",
                                    "Exact circular segment areas. Chord angles and centre-weight slice moments.",
                                    "No estimate of interslice shear, cracking, noncircular or seismic failure.",
                                    "The lowest computed trial is limited to the supplied finite set.",
                                    "Negative effective reactions need a different model. No design threshold applied."])


def slice_files(record):
    """Export numeric slice diagnostics and a station/elevation DXF of the selected trial."""
    from ._dxf import dxf

    rows=record["lowest_trial_slices"]
    table=StringIO()
    numeric=[k for k,v in rows[0].items() if type(v) in (int,float)]
    writer=csv.writer(table)
    writer.writerow(numeric+["top_start_m","top_end_m","base_start_m","base_end_m"])
    entities=[]
    for row in rows:
        writer.writerow([row[k] for k in numeric]+row["top_m"]+row["base_m"])
        a,b=row["start_m"],row["end_m"]
        z0,z1=row["base_m"]
        entities.append(("LINE","BASE_CHORD",[(a,z0,0.),(b,z1,0.)]))
        if row["id"]>1:
            entities.append(("LINE","SLICE",[(a,z0,0.),(a,row["top_m"][0],0.)]))
    for line,layer in ((record["profile"],"GROUND"),(record["material"].get("water",{}).get("profile",[]),"WATER")):
        for a,b in zip(line,line[1:]):
            entities.append(("LINE",layer,[(*a,0.),(*b,0.)]))
    return dxf(["GROUND","WATER","BASE_CHORD","SLICE"],len(entities),entities),table.getvalue().encode()
