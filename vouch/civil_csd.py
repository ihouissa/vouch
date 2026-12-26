"""Review one straight-edged primary parcel in the ICSM profile example form.

Use the published mark coordinates without adjustment. Raw observations and
grid differences have different distance bases. Their comparison is a screen
for discrepancies, never a survey closure test or a legal boundary decision.
"""
from __future__ import annotations

from csv import writer
from datetime import date
from hashlib import sha256
from io import StringIO
import json
from math import atan2, cos, degrees, fsum, hypot, radians, sin
from pathlib import Path

from .civil_geometry import (CivilError, area, label, mapping, number, positive,
                             require, ring, sequence, xy)
from .civil_projection import mount_eden_to_nztm

_MAX_BYTES=2*1024*1024
_PROFILES={"EPSG:2105":("north_east","EPSG:2193","ellipsoid"),
           "EPSG:7855":("east_north","EPSG:7855","horizontal")}
_LIMITS="max_grid_vector_difference_m max_bearing_difference_deg max_closure_m max_area_difference_m2"


def _unique(items):
    obj=dict(items)
    require(len(items)==len(obj),"Duplicate CSD object keys")
    return obj


def _finite(_value):
    raise CivilError("Nonfinite CSD data")


def load_csd(request,directory,*,partial=False):
    """Resolve a sibling file for the CLI only. Reject duplicate keys and nonfinite values."""
    spec=request.get("cadastre")
    if not isinstance(spec,dict) or "file" not in spec:
        return request,None
    try:
        options=dict(spec)
        name=Path(label(options.pop("file"),"CSD file"))
        require(len(name.parts)==1 and not name.is_absolute() and name.name not in (".",".."),
                "Keep CSD data beside the request")
        path=directory/name
        require(path.is_file() and not path.is_symlink() and path.stat().st_size<=_MAX_BYTES,
                "Supply a regular CSD JSON file up to 2 MiB")
        raw=path.read_bytes()
        require("data" not in options and len(raw)<=_MAX_BYTES,"Supply one bounded CSD source")
        data=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique,parse_constant=_finite)
        # json.loads permits out-of-range exponents. Check unused attributes too.
        json.dumps(data,allow_nan=False,ensure_ascii=False).encode("utf-8")
        options["data"]=data
        receipt=dict(file=name.name,bytes=len(raw),sha256=sha256(raw).hexdigest())
    except (OSError,ValueError,RecursionError) as exc:
        error=str(exc) if isinstance(exc,CivilError) else "Cannot read finite UTF-8 CSD JSON"
        if not partial:
            raise CivilError(error) from exc
        options=receipt=dict(unavailable=" ".join(error.split())[:512])
    return request|{"cadastre":options},receipt


def _features(data,group,kind):
    for col in sequence(data.get(group),group,1,32):
        mapping(col,group)
        require(col.get("type")=="FeatureCollection" and col.get("featureType")==kind,
                f"Expected a {kind} collection")
        for feature in sequence(col.get("features"),kind,1,1024):
            mapping(feature,kind)
            require(feature.get("type")=="Feature" and feature.get("geometry") is None,
                    f"Unsupported {kind} geometry")
            yield feature


def _id(item):
    return label(item.get("id"),"CSD id",100)


def _records(data,order,basis):
    marks={}
    for f in _features(data,"points","BoundaryMarks"):
        ident=_id(f)
        place=mapping(f.get("place"),"mark position","type coordinates")
        require(ident not in marks and f.get("featureType")=="BoundaryMark" and place.get("type")=="Point",
                "Duplicate or unsupported boundary mark")
        coords=sequence(place.get("coordinates"),"2D mark coordinates",2,2)
        marks[ident]=xy(coords[::-1] if order=="north_east" else coords,"mark")
    vectors={}
    for f in _features(data,"observedVectors","ObservedVector"):
        ident=_id(f)
        line=mapping(f.get("topology"),"CSD boundary","type references")
        require(ident not in vectors and line.get("type")=="LineString","Duplicate or non-linear CSD vector")
        a,b=(label(k,"mark reference",100) for k in sequence(line.get("references"),"vector marks",2,2))
        require(a in marks and b in marks and a!=b,"Missing or repeated vector marks")
        vectors[ident]=(a,b)
    observations={}
    for f in _features(data,"vectorObservations","sosa:ObservationCollection"):
        properties=mapping(f.get("properties"),"observation")
        ident=label(properties.get("hasFeatureOfInterest"),"vector reference",100)
        require(ident in vectors and ident not in observations,"Unresolved or ambiguous vector observation")
        result=mapping(properties.get("hasResult"),"vector result","distance angle")
        require(properties.get("distanceType")=="icsm-distance-type:"+basis and
                properties.get("angleType")=="icsm-angle-type:bearing",
                "Unsupported distance or angle basis")
        length=positive(result.get("distance"),"raw distance",100000)
        angle=number(result.get("angle"),"bearing",0,360)
        require(angle<360,"Use bearings below 360 degrees")
        observations[ident]=(length,angle)
    return marks,vectors,observations


def _parcel(data,ident,vectors,observations):
    parcels={}
    for item in _features(data,"parcels","PrimaryParcel"):
        key=_id(item)
        require(key not in parcels,"Duplicate primary parcel")
        parcels[key]=item
    require(ident in parcels,"Selected parcel is absent")
    lot=parcels[ident]
    loop=mapping(lot.get("topology"),"parcel topology","type references")
    require(loop.get("type")=="Polygon","Use a simple CSD Polygon")
    refs,=sequence(loop.get("references"),"one exterior loop",1,1)
    keys=[label(k,"parcel vector",100) for k in sequence(refs,"parcel vectors",3,512)]
    require(len(set(keys))==len(keys) and all(k in observations and k in vectors for k in keys),
            "Repeated parcel vectors or missing boundary observations")
    props=mapping(lot.get("properties"),"parcel details")
    title=label(mapping(props.get("appellation"),"appellation").get("label"),"parcel label",160)
    stated=positive(props.get("area"),"stated area")
    interests=sequence(props.get("interests",[]),"parcel interests",0,1024)
    return keys,title,stated,len(interests)


def _walk(keys,vectors):
    start=set(vectors[keys[0]])-set(vectors[keys[1]])
    require(len(start)==1,"First two parcel vectors must share exactly one mark")
    first=current=start.pop()
    found=set()
    for key in keys:
        a,b=vectors[key]
        require(current in (a,b) and current not in found,"Disconnected or repeated parcel mark")
        found.add(current)
        reverse=b==current
        yield key,a,b,reverse
        current=a if reverse else b
    require(first==current,"Open parcel boundary")


def _compare(keys,marks,vectors,observations,limits):
    """Compare each observation in its own direction, then orient it for the traverse."""
    rows=[]
    boundary=[]
    for i,(key,a,b,reverse) in enumerate(_walk(keys,vectors),1):
        e,n=marks[a]
        u,v=marks[b]
        length=hypot(u-e,v-n)
        grid_angle=degrees(atan2(u-e,v-n))%360
        distance,bearing=observations[key]
        dd=length-distance
        da=(grid_angle-bearing+180)%360-180
        flags=[]
        if abs(dd)>limits["max_grid_vector_difference_m"]:
            flags.append("distance")
        if abs(da)>limits["max_bearing_difference_deg"]:
            flags.append("bearing")
        k=-1. if reverse else 1.
        start,end=(b,a) if reverse else (a,b)
        boundary.append(marks[start])
        rows.append(dict(number=i,id=key,observed_from=a,observed_to=b,start=start,end=end,reversed=reverse,
                         grid_m=length,raw_m=distance,difference_m=dd,
                         grid_deg=grid_angle,raw_deg=bearing,difference_deg=da,
                         travel_east_m=k*distance*sin(radians(bearing)),
                         travel_north_m=k*distance*cos(radians(bearing)),flags=flags))
    return boundary,rows


def audit(spec,frame):
    """Screen mark geometry, vector consistency and unadjusted horizontal source-grid closure."""
    mapping(spec,"cadastre")
    if "unavailable" in spec:
        raise CivilError(label(spec["unavailable"],"CSD error",512))
    mapping(spec,"cadastre","source data parcel source_crs axis_order limits")
    source=label(spec.get("source"),"CSD source",800)
    data=mapping(spec.get("data"),"CSD data")
    require(data.get("type")=="FeatureCollection" and data.get("featureType")=="CSD"
            and data.get("features")==[],"Expected the ICSM grouped CSD example form")
    require(number(data.get("bearingRotation"),"bearing rotation")==0,"Unresolved bearing rotation")
    day=label(mapping(data.get("time"),"CSD time").get("date"),"CSD date",10)
    try:
        require(day==date.fromisoformat(day).isoformat(),"Use YYYY-MM-DD for the CSD date")
    except ValueError as exc:
        raise CivilError("Invalid CSD date") from exc
    code=label(spec.get("source_crs"),"CSD source grid")
    require(code in _PROFILES and label(data.get("horizontalCRS"),"horizontalCRS").upper()==code,
            "Supply the matching EPSG:2105 or EPSG:7855 source")
    axis,target,basis=_PROFILES[code]
    require(spec.get("axis_order")==axis and frame.crs==target,
            f"{code} requires {axis} input and {target} study coordinates")
    limits=mapping(spec.get("limits"),"CSD comparison limits","source "+_LIMITS)
    label(limits.get("source"),"comparison basis",800)
    for name in _LIMITS.split():
        number(limits.get(name),name,0,180 if name.endswith("deg") else 1e6)
    ident=label(spec.get("parcel"),"selected parcel",100)
    marks,vectors,obs=_records(data,axis,basis)
    keys,title,stated,interests=_parcel(data,ident,vectors,obs)
    boundary,rows=_compare(keys,marks,vectors,obs,limits)
    ring(boundary,"source boundary")
    mapped=([mount_eden_to_nztm(p) for p in boundary] if code=="EPSG:2105" else boundary)
    frame.check(mapped)
    ring(mapped,"projected boundary")
    original=abs(area(boundary))
    delta=original-stated
    e=fsum(r["travel_east_m"] for r in rows)
    n=fsum(r["travel_north_m"] for r in rows)
    closure=hypot(e,n)
    issues=[dict(id=r["id"],reason="Grid comparison exceeds project limits for "+", ".join(r["flags"]))
            for r in rows if r["flags"]]
    if closure>limits["max_closure_m"]:
        issues.append(dict(id=ident,reason="Raw traverse discrepancy exceeds project limit"))
    if abs(delta)>limits["max_area_difference_m2"]:
        issues.append(dict(id=ident,reason="Source grid area discrepancy exceeds project limit"))
    return dict(source=source,id=ident,title=title,record=_id(data),date=day,interests_unassessed=interests,
                source_crs=code,input_axes=axis,output_axes="east_north",target_crs=frame.crs,
                source_boundary=[list(p) for p in boundary],boundary=[list(p) for p in mapped],
                clockwise=area(boundary)<0,vectors=rows,limits=dict(limits),distance_basis=basis,
                area_m2=abs(area(mapped)),source_area_m2=original,stated_area_m2=stated,difference_m2=delta,
                perimeter_m=fsum(r["grid_m"] for r in rows),
                closure_m=closure,closure_east_m=e,closure_north_m=n,
                max_abs_distance_m=max(abs(r["difference_m"]) for r in rows),
                max_abs_bearing_deg=max(abs(r["difference_deg"]) for r in rows),
                planning_available=not issues,errors=issues,review_required=True,
                limitations=["Coordinates remain unadjusted. The boundary joins the transformed marks by chords.",
                             "Grid minus raw distances and bearings are diagnostic. No ground or ellipsoid reduction.",
                             "The raw traverse sums the printed vectors. Check origins, scale and direction.",
                             "No verification of land interests, survey class, title, control or zoning."])


def connect_planning(spec,review):
    """Permit a selected, screened geometry only with independent study zoning."""
    records=mapping(spec,"planning").get("parcels")
    if not isinstance(records,dict) or "cadastre" not in records:
        return spec
    mapping(records,"parcel link","cadastre zone source")
    require(review and review["id"]==records.get("cadastre"),"Missing or mismatched CSD parcel link")
    require(review["planning_available"],"Review CSD discrepancies before the site study")
    source=label(records.get("source"),"assumed zone source",800)
    parcel=dict(id=review["id"],boundary=review["boundary"],zone=records.get("zone"),
                source=review["source"]+" / Zone basis "+source)
    return spec|{"parcels":[parcel]}


def vector_csv(study):
    """Retain mark identifiers, travel direction, source and target positions beside each vector."""
    out=StringIO(newline="")
    table=writer(out,lineterminator="\n")
    fields=("number id observed_from observed_to start end reversed grid_m raw_m difference_m "
            "grid_deg raw_deg difference_deg travel_east_m travel_north_m").split()
    table.writerow(fields+"distance_basis source_crs start_east_m start_north_m target_crs "
                   "projected_east_m projected_north_m flags".split())
    for row,raw,p in zip(study["vectors"],study["source_boundary"],study["boundary"]):
        values=[*(row[k] for k in fields),study["distance_basis"],study["source_crs"],*raw,
                study["target_crs"],*p," / ".join(row["flags"])]
        table.writerow(["'"+v if isinstance(v,str) and v.startswith(("=","-","+","@")) else v for v in values])
    return out.getvalue().encode()
