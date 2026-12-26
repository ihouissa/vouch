"""Physical IFC4.3 pavement courses from the civil study's own station triangles."""
from collections import defaultdict
import csv
from hashlib import sha256
from io import StringIO
import json
from math import fsum

from ._bim import _fields,_label
from ._exchange_geometry import number,solid
from ._ifc_civil import _check_route,_close,_json,csv_label,_project,_property,_quantity,_triangle
from ._alignment import from_study
from ._ifc_facilities import facilities


def _specification(data):
    _fields(data,("design","source","courses"),"road specification")
    _label(data.get("source"),"pavement source")
    design = _label(data.get("design"),"civil road or site ID")
    layers = data.get("courses")
    if not isinstance(layers,list) or not 1<=len(layers)<=32:
        raise ValueError("Expected 1 to 32 courses in order from the finished surface down")
    seen = set()
    for course in layers:
        _fields(course,("id","material","vertical_depth_m"),"pavement course")
        key = _label(course.get("id"),"course ID")
        if len(key)>60 or key in seen:
            raise ValueError("Expected distinct pavement course IDs of up to 60 characters")
        seen.add(key)
        _label(course.get("material"),"course material")
        if not 1e-5<=number(course.get("vertical_depth_m"))<=100.:
            raise ValueError("Expected an explicit positive vertical pavement course depth in metres")
    return design,layers


def road_facility(request,specification):
    """Recompute one existing road or site approach and apply supplied vertical courses."""
    from .civil import run_study
    design,layers = _specification(specification)
    report = run_study(request)
    road = report.get("designs",{}).get(design)
    if not road or report["issues"]:
        raise ValueError(f"Expected a complete civil study and named road or site. Check {report['issues'][:2]}")
    parent = road if road["kind"]=="site" else None
    road = parent["access"] if parent else road
    if road["kind"] not in ("driveway","road"):
        raise ValueError("Select a road, driveway or site approach")
    stations = road["stations"]
    count = (len(stations)-1)*4*len(layers)
    if count>4000:
        raise ValueError("Select fewer layers or a shorter road for at most 4,000 IFC course solids")
    origin = stations[0]["left_centre_right_m"][1]
    model,local = _project(report,origin)
    limits = {k:v for k,v in road["checks"].items() if v}
    if parent:
        limits.update({k:v for k,v in parent["checks"].items() if v})
    if limits:
        model["warnings"].append("The selected approach exceeds a supplied limit. Inspect the road checks.")
    model["warnings"].extend([
        "Vertical depths are independent inputs. Verify thickness, controls and construction joints before use.",
        "Only the selected pavement is included. Platform overlap, terrain, batters and commercial allowances are excluded.",
        "Station chords describe the sampled surface. The alignment is a separate design record."])
    frame = local(origin)
    root = "road-"+design
    points = [local(s["left_centre_right_m"][1]) for s in stations]
    horizontal = None
    if "horizontal" in road:
        horizontal = [dict(segment,**{k:local([*segment[k],0.])[:2] for k in ("start_xy","end_xy")})
                      for segment in road["horizontal"]]
    axis = from_study("route-"+design,root,road.get("source",report["frame"]["source"]),points,
                      horizontal=horizontal,vertical=road.get("vertical"))
    model["alignments"] = [axis]
    deck = "carriageway-"+design
    model["facilities"].extend([
        dict(id=root,kind="road",name=design,origin=frame),
        dict(id=deck,kind="road_part",parent=root,origin=frame,usage_type="LATERAL",predefined_type="CARRIAGEWAY")])
    digest = sha256(json.dumps(specification,allow_nan=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    source = dict(sha256=report["input_sha256"],study=report["id"],design=design,
                  pavement_source=specification["source"],pavement_sha256=digest)
    quantities = defaultdict(list)
    faces = []
    for i,(s,t) in enumerate(zip(stations,stations[1:])):
        start,end = s["chainage_m"],t["chainage_m"]
        key = f"strip-{i+1:04d}-{design}"
        first,last = ([local(p) for p in row["left_centre_right_m"]] for row in (s,t))
        model["facilities"].append(dict(id=key,kind="road_part",parent=deck,usage_type="LONGITUDINAL",
                                        predefined_type="ROADSEGMENT",origin=first[1]))
        for j,side in enumerate(("Left","Right")):
            # Match civil_grading.road and civil_alignment.corridor even at a
            # mitre or curve. The opposite diagonal can change the surface.
            a,b,c,d = first[j],first[j+1],last[j+1],last[j]
            for face,corners in enumerate(((a,b,c),(a,c,d)),1):
                shift = 0.
                for level,layer in enumerate(layers,1):
                    ref,depth = layer["id"],layer["vertical_depth_m"]
                    shape,plan,area = _triangle(*corners,shift,depth)
                    if level==1:
                        faces.append((plan,area))
                    material = layer["material"]
                    uid = f"course-{design}-{i+1:04d}-{side[0]}{face}-{ref}"
                    product = dict(id=uid,type="course",ifc_predefined_type="PAVEMENT",facility=key,
                        material=material,**shape,sources=[dict(source,course=ref,start_m=start,end_m=end,
                                              half=side,triangle=face,vertical_depth_m=depth)],
                        property_sets={"Road_Strip":{"Course":_property(ref),"Half":_property(side),
                            "Sequence":_quantity("integer",level),"Face":_quantity("integer",face),
                            "StartStation":_quantity("length_m",start),"EndStation":_quantity("length_m",end),
                            "OffsetBelowSurface":_quantity("length_m",shift)}},
                        quantity_sets={"Pavement_Measures":{"PlanArea":_quantity("area_m2",plan),
                            "SurfaceArea":_quantity("area_m2",area),"VerticalDepth":_quantity("length_m",depth),
                            "BodyVolume":_quantity("volume_m3",plan*depth)}})
                    body = solid(product)
                    _close(body.volume,plan*depth,"Vertical course volume")
                    _close(body.area,area,"Course surface area")
                    quantities[ref].append(body.volume)
                    model["elements"].append(product)
                    shift += depth
    facilities(model)
    zone = road["zones"][road["kind"]]
    plan,surface = map(fsum,zip(*faces))
    _close(plan,zone["plan_m2"],"Pavement plan area")
    _close(surface,zone["proposed_surface_m2"],"Pavement surface area")
    totals = []
    for layer in layers:
        value = fsum(quantities[layer["id"]])
        _close(value,plan*layer["vertical_depth_m"],"Total course volume")
        totals.append(dict(layer,volume_m3=value))
    model["road_measures"] = dict(source,checks=limits,plan_m2=plan,surface_m2=surface,
        courses=totals,total_m3=fsum(c["volume_m3"] for c in totals),stations=len(stations),
        **{k:road[k] for k in ("plan_length_m","centreline_length_m","width_m","crossfall",
            "max_abs_grade","analytic_strip_m2","mesh_strip_m2","max_outer_chord_error_m",
            "max_profile_chord_error_m") if k in road})
    model["road_stations"] = [dict(station_m=s["chainage_m"],left_centre_right_m=s["left_centre_right_m"])
                              for s in stations]
    model["road_frame"] = report["frame"]
    return model


def road_files(request,specification,*,coordinate=False,created_at=None):
    """Verify native bodies and source volumes before packaging local review files."""
    from .exchange import compare_models,coordination_files,ifc4x3_bytes,import_ifc
    if type(coordinate) is not bool or (created_at is not None and not coordinate):
        raise ValueError("A coordination timestamp requires a coordination request")
    model = road_facility(request,specification)
    data = ifc4x3_bytes(model)
    after = import_ifc(data)
    delta = compare_models(model,after)
    if (delta["unchanged"]!=len(model["elements"]) or delta["added"] or delta["facilities"]
            or delta["alignments"] or delta["map_conversion"]):
        raise ValueError("IFC4.3 road geometry, placement or identity changed")
    sums = defaultdict(list)
    for element in after["elements"]:
        key = element["property_sets"]["Road_Strip"]["Course"]["value"]
        sums[key].append(element["body_volume_m3"])
    report = model["road_measures"]
    for layer in report["courses"]:
        _close(fsum(sums[layer["id"]]),layer["volume_m3"],layer["id"]+" imported volume")
    stations = StringIO()
    writer = csv.writer(stations)
    writer.writerow(["CRS","Vertical datum","Station m","Position","X m","Y m","Z m"])
    frame = model["road_frame"]
    offset = model.get("map_conversion",{}).get("origin_m",[0.,0.,0.])
    centres = []
    for s in model["road_stations"]:
        centres.append((s["station_m"],[x-y for x,y in zip(s["left_centre_right_m"][1],offset)]))
        for label,p in zip(("Left","Centre","Right"),s["left_centre_right_m"]):
            writer.writerow([csv_label(frame["crs"]),csv_label(frame["vertical_datum"]),s["station_m"],label,*p])
    files = {}
    if coordinate:
        files = coordination_files(model,created_at=created_at)
        if files["model.ifc"]!=data:
            raise ValueError("Coordination refers to a different IFC model")
    check = dict(schema=after["ifc_source_schema"],sha256=sha256(data).hexdigest(),solids=len(after["elements"]),
                 facilities=len(after["facilities"]),review_required=True,issue_allowed=False,
                 verified_geometry=report,frame=frame,warnings=model["warnings"],alignment=_check_route(after,centres),
                 coordination_issues=len(json.loads(files["coordination.json"])["issues"]) if coordinate else None)
    return {**files,"model.ifc":data,"model.json":_json(model),"road-check.json":_json(check),
            "stations.csv":stations.getvalue().encode()}
