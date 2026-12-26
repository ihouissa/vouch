"""Fixed-axis clearance boxes on straight segments over one nominal deck."""
from itertools import pairwise
import json
from math import dist,fsum

from ._access_platform import prepare_platform
from ._bcf import coordination_files,read_bcf
from ._crane_geometry import Box,lerp,minus,sweep
from ._dxf import dxf
from ._exchange_geometry import number,solid,transform,vector
from ._ifc_civil import _json,_property
from ._ifc_import import import_ifc
from ._laydown_reports import _files
from ._stock_common import _csv,_hash,_keys,_microns,_text
from ._temporary_reports import bundle,_verify

_SCOPE = ("Horizontal, fixed-orientation clearance boxes only. Each potential interval refers to a full "
          "product envelope and can overstate interference. The deck coverage check uses the plan rectangle. "
          "Open ends, capacity, access connections, bearings, restraints, controls, people and all safety "
          "requirements remain unverified. No construction authority.")


def _within(start,finish,limits,half):
    lower,upper = 0.,1.
    for a,b,span,r in zip(start,finish,limits,half):
        if 2*r>span:
            return None
        if a==b:
            if not r<=a<=span-r:
                return None
        else:
            enter,leave = sorted(((r-a)/(b-a),(span-r-a)/(b-a)))
            lower,upper = max(lower,enter),min(upper,leave)
            if lower>upper:
                return None
    return [lower,upper]


def _obstacle(item):
    body = solid(item)
    if body.shape=="swept_disk":
        half = tuple(v/2 for v in body.size)
        return Box(transform(body.origin,body.axes,half),half,body.axes)
    return Box.body(body)


def _route(platform,row):
    _keys(row,"id","source","level","bottom_gap_mm","box_mm","path_mm","separation_mm")
    key = _text(row["id"])
    level = row["level"]
    if type(level) is not int or not 1<=level<=len(platform.levels) or len(key)>128:
        raise ValueError("Select a platform level from one and a route ID of up to 128 characters")
    gap = _microns(row["bottom_gap_mm"],allow_zero=True)/1000
    half = [_microns(v)/2000 for v in vector(row["box_mm"])]
    if min(half)<.001:
        raise ValueError("Use a route box at least 0.002 mm thick")
    limit = _microns(row["separation_mm"],allow_zero=True)/1.e6
    points = row["path_mm"]
    if not isinstance(points,list) or not 2<=len(points)<=65:
        raise ValueError("Give two to 65 plan points on a horizontal platform route")
    points = [vector(p,2) for p in points]
    if any(abs(v)>100000. for p in points for v in p) or any(dist(p,q)<.001 for p,q in pairwise(points)):
        raise ValueError("Use distinct successive points within 100 m of the local origin")
    z = platform.levels[level-1]+gap+half[2]
    chain = [platform.system.point([*p,z]) for p in points]
    limits = platform.chain[-1],platform.width
    spans = []
    for i,(a,b) in enumerate(pairwise(points)):
        overlap = _within(a,b,limits,half)
        length = dist(a,b)/1000
        covered = length*(overlap[1]-overlap[0]) if overlap else 0.
        spans.append(dict(segment=i+1,length_m=length,entire_box_over_deck=overlap,
                          outside_deck_m=length-covered))
    return dict(id=key,level=level,source=_text(row["source"]),separation_m=limit,bottom_gap_m=gap/1000,
                size_m=[2*r/1000 for r in half],centres_m=chain,segments=spans,
                length_m=fsum(v["length_m"] for v in spans),outside_deck_m=fsum(v["outside_deck_m"] for v in spans))


def _traces(platform,routes):
    entities = []
    for level,height in enumerate(platform.levels,1):
        length,width = platform.chain[-1],platform.width
        rectangle = [(0,0),(length,0),(length,width),(0,width)]
        entities.append(("LWPOLYLINE",f"DECK_{level:03d}",[platform.system.point([*p,height]) for p in rectangle]))
    for edge in platform.edges:
        if edge["open"]:
            x = 0. if edge["end"]=="start" else platform.chain[-1]
            z = platform.levels[edge["level"]-1]
            entities.append(("LINE",f"OPEN_{edge['level']:03d}",
                             (platform.system.point([x,0,z]),platform.system.point([x,platform.width,z]))))
    for row in routes:
        for a,b in pairwise(row["centres_m"]):
            entities.append(("LINE",row["layer"],(a,b)))
    return dxf(sorted({layer for _,layer,_ in entities}),len(entities),entities)


def _study(source,specification):
    model,report,platform = prepare_platform(source,specification)
    data = specification["routes"]
    if not isinstance(data,list) or not 1<=len(data)<=64:
        raise ValueError("Supply one to 64 horizontal clearance routes")
    records = [_route(platform,item) for item in data]
    routes = {row["id"]:row for row in records}
    if len(routes)!=len(records):
        raise ValueError("Supply distinct route IDs")
    obstacles = {item["id"]:_obstacle(item) for item in model["elements"] if item["type"]!="space"}
    if len(obstacles)*sum(len(row["segments"]) for row in records)>250_000:
        raise ValueError("Choose fewer routes or reduce the geometry in this study")
    contacts = []
    for i,(key,row) in enumerate(sorted(routes.items()),1):
        row["layer"] = f"PATH_{i:03d}"
        for stage,(a,b) in zip(row["segments"],pairwise(row["centres_m"])):
            moving = Box(a,tuple(v/2 for v in row["size_m"]),platform.system.axes)
            delta = minus(b,a)
            for uid,fixed in sorted(obstacles.items()):
                interval = sweep(moving,delta,fixed,row["separation_m"])
                if interval:
                    contacts.append(dict(route=key,level=row["level"],segment=stage["segment"],product=uid,
                                         enter=interval[0],leave=interval[1],
                                         span_m=(interval[1]-interval[0])*stage["length_m"]))
                    if len(contacts)>10000:
                        raise ValueError("Reduce the number of route review intervals")
    report.update(routes=routes,route_bounds=contacts,route_scope=_SCOPE,
                  omitted_spaces=[item["id"] for item in model["elements"] if item["type"]=="space"])
    return model,report,platform


def platform_files(source,specification):
    """Return the complete platform, inventory and interval registers."""
    model,report,platform = _study(source,specification)
    fields = ("route","level","segment","product","enter","leave","span_m")
    files = {"platform.dxf":_traces(platform,report["routes"].values()),
             "route-bounds.csv":_csv(fields,([row[k] for k in fields] for row in report["route_bounds"])),
             "ends.csv":_csv(("level","end","open","members"),((v["level"],v["end"],v["open"],
                         " ".join(v["edge_members"])) for v in platform.edges))}
    return bundle(model,report,specification,extra=files)


def platform_at(source,specification,route,segment,fraction):
    """Review one exact volume pose against the platform and source geometry."""
    from .exchange import exchange_files
    model,report,platform = _study(source,specification)
    row = report["routes"].get(_text(route))
    u = number(fraction)
    if row is None or type(segment) is not int or not 1<=segment<=len(row["segments"]) or not 0.<=u<=1.:
        raise ValueError("Select a route, a segment from one and a fraction from zero to one")
    a,b = row["centres_m"][segment-1:segment+1]
    point = lerp(a,b,u)
    axes = platform.system.axes
    corner = transform(point,axes,[-x/2 for x in row["size_m"]])
    key = "Check-"+_hash([platform.system.prefix,route])[:20]
    fields = dict(Route=_property(route),Segment=dict(type="integer",value=segment),Fraction=dict(type="ratio",value=u))
    model["elements"].append(dict(id=key,type="route_box",size=row["size_m"],origin=corner,axes=axes,
                                  material="Study volume",storey=platform.system.host["storey"],sources=[row["source"]],
                                  property_sets={"Study_AccessPose":fields}))
    files = coordination_files(model,focus=[key],clearance_m=row["separation_m"],
                               author=specification["author"],created_at=specification["created_at"])
    shape = import_ifc(files["model.ifc"])
    _verify(model,shape,report["parts"])
    files.update(exchange_files(model,"glb"))
    issues = json.loads(files["coordination.json"])["issues"]
    if issues:
        topics = read_bcf(files["issues.bcf"],shape)["topics"]
        if {v["bcf_topic"] for v in issues}!={t["topic"] for t in topics}:
            raise ValueError("An issue topic does not identify the position study")
    candidates = [v["product"] for v in report["route_bounds"] if v["route"]==route and
                  v["segment"]==segment and v["enter"]<=u<=v["leave"]]
    if any(not set(issue["elements"])<={key,*candidates} for issue in issues):
        raise ValueError("A pose conflict requires additional interval checks")
    summary = dict(source_sha256=report["source_sha256"],specification_sha256=_hash(specification),route=route,
                segment=segment,fraction=u,centre_m=point,position=key,candidates=candidates,issues=len(issues),
                unallocated=report["unallocated"],scope=_SCOPE,issue_allowed=False,review_required=True)
    return _files(files,summary,"platform-pose.json")
