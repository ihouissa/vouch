"""Recompute a civil bridge and retain its measured deck, supports and stay axes."""
from bisect import bisect_right
from collections import defaultdict
import csv
from hashlib import sha256
from io import StringIO
import json
from math import dist,fsum,hypot

from ._exchange_geometry import solid
from ._ifc_facilities import facilities
from ._ifc_civil import _check_route,_close,_json,csv_label,_project,_property,_quantity,_triangle
from ._alignment import from_study


def _sweep(a,b,c,d,width,depth):
    """Extrude a vertical parallelogram from the left edge to the right edge."""
    u,v = b[0]-a[0],b[1]-a[1]
    length = hypot(u,v)
    if length<1e-6:
        raise ValueError("A bridge band needs a positive horizontal length")
    u,v = u/length,v/length
    low = min(a[2],b[2])
    za,zb = a[2]-low,b[2]-low
    result = dict(origin=[a[0],a[1],low-depth],axes=[[u,v,0.],[0.,0.,1.],[v,-u,0.]],
                  size=[length,abs(zb-za)+depth,width])
    right = [(x+width*v,y-width*u,z) for x,y,z in (a,b)]
    if dist(right[0],d)>1e-7 or dist(right[1],c)>1e-7:
        # A level bend can be represented by its four actual plan points.
        # A sloping mitre needs the actual triangles of the civil surface.
        if any(abs(p[2]-low)>1e-9 for p in (a,b,c,d)):
            return None
        x,y = min(p[0] for p in (a,b,c,d)),min(p[1] for p in (a,b,c,d))
        ring = [[p[0]-x,p[1]-y] for p in (a,d,c,b)]
        return dict(origin=[x,y,low-depth],size=[max(p[0] for p in ring),max(p[1] for p in ring),depth],
                    profile=ring)
    if za!=zb:
        result["profile"] = [[0.,za],[length,zb],[length,zb+depth],[0.,za+depth]]
    return result


def _deck_triangles(bridge):
    """Index original faces by band and station interval, including all stay splits."""
    deck = bridge["deck"]
    n = len(deck["vertices"])//2
    sections = bridge["sections"]
    cols,rem = divmod(n,len(sections))
    if rem or cols<2:
        raise ValueError("Expected a rectangular table of civil deck stations")
    first = deck["vertices"][:cols]
    boundaries = [first.index(p) for p in sections[0]["band_edges_m"]]
    grouped = defaultdict(list)
    for index,face in enumerate(deck["faces"]):
        if max(face)>=n:
            continue
        row = min(face)//cols
        col = min(i%cols for i in face)
        band = bisect_right(boundaries,col)-1
        grouped[(row,band)].append((index,face))
    return grouped


def bridge_facility(request,*,predefined_type=None):
    """Generate an unissued physical bridge using the original inline civil request."""
    from .civil import run_study
    from .civil_transport import Alignment
    report = run_study(request)
    if "bridge" not in report or report["issues"]:
        raise ValueError(f"Expected a complete civil bridge study. Check {report['issues'][:2]}")
    bridge = report["bridge"]
    rows = {s["station_m"]:s for s in bridge["sections"]}
    model,local = _project(report,rows[0.]["centre_m"])
    model["warnings"].extend(bridge["assumptions"])
    model["warnings"].append("Straight cable axes have no volume. Mesh, STEP and clash results omit these axes.")
    root = dict(id="crossing",kind="bridge",name=report["id"],origin=local(rows[0.]["centre_m"]))
    if predefined_type is not None:
        root["predefined_type"] = predefined_type
    parts = model["facilities"]
    parts.append(root)
    def part(key,parent,kind,origin,usage="REGION"):
        parts.append(dict(id=key,parent=parent,kind="bridge_part",predefined_type=kind,
                          usage_type=usage,origin=origin))

    deck = bridge["deck"]
    depth = deck["thickness_m"]
    stations = bridge["support_stations_m"]
    path = Alignment(request["bridge"]["alignment"])
    breaks = sorted(set(stations+path.chain))
    model["alignments"] = [from_study("route-crossing","crossing",bridge["source"],[local(p) for p in path.points])]
    model["bridge_stations"] = [[s,local(row["centre_m"])] for s,row in rows.items()]
    source = dict(sha256=report["input_sha256"],source=bridge["source"],study=report["id"])
    products = model["elements"]
    part("deck","crossing","DECK",root["origin"],"VERTICAL")
    by_band = defaultdict(list)
    volumes = []
    triangles = None
    row_index = {row["station_m"]:i for i,row in enumerate(bridge["sections"])}
    for i,s in enumerate(stations[:-1],1):
        part(f"span-{i}","deck","DECK_SEGMENT",local(rows[s]["centre_m"]),"LONGITUDINAL")
    for start,end in zip(breaks,breaks[1:]):
        span = bisect_right(stations,start)
        left = rows[start]["band_edges_m"]
        right = rows[end]["band_edges_m"]
        for i,band in enumerate(deck["bands"]):
            spec = _sweep(local(left[i]),local(right[i]),local(right[i+1]),local(left[i+1]),band["width_m"],depth)
            key = f"bay-{start:.14g}-{end:.14g}-{band['id']}"
            record = dict(source,band=band["id"],start_m=start,end_m=end)
            pieces = [(key,spec,record)]
            if spec is None:
                if triangles is None:
                    triangles = _deck_triangles(bridge)
                pieces = []
                for row in range(row_index[start],row_index[end]):
                    for index,face in triangles[(row,i)]:
                        corners = [local(deck["vertices"][j]) for j in face]
                        layer,_,_ = _triangle(*corners,0.,depth)
                        pieces.append((f"face-{index}-{key}",layer,dict(record,deck_face=index)))
            for uid,shape,evidence in pieces:
                element = dict(id=uid,type="deck",facility=f"span-{span}",**shape,
                               sources=[evidence],
                               property_sets={"Crossing_Band":{"Band":_property(band["id"]),"Use":_property(band["use"]),
                                                              "Span":_quantity("integer",span)}})
                volume = solid(element).volume
                plan = volume/depth
                element["quantity_sets"] = {"DeckEnvelope":{"PlanArea":_quantity("area_m2",plan),
                    "VerticalThickness":_quantity("length_m",depth),"EnvelopeVolume":_quantity("volume_m3",volume)}}
                products.append(element)
                volumes.append(volume)
                by_band[band["id"]].append(plan)
    _close(fsum(volumes),deck["volume_m3"],"Deck volume")
    for b in deck["bands"]:
        _close(fsum(by_band[b["id"]]),b["plan_m2"],b["id"]+" plan area")
    for support in bridge["supports"]+bridge["pylons"]:
        key = "zone-"+support["id"]
        origin = local(support["origin"])
        part(key,"crossing",support["type"].upper(),origin)
        product = dict(id=support["id"],type=support["type"],origin=origin,size=support["size"],axes=support["axes"],
                       facility=key,sources=[dict(source,station_m=support["station_m"],offset_m=support["offset_m"])])
        _close(solid(product).volume,support["volume_m3"],support["id"]+" volume")
        products.append(product)
    for stay in bridge["stays"]:
        model.setdefault("axis_members",[]).append(dict(id=stay["id"],type="stay_cable",
            parent=stay["pylon"],facility="zone-"+stay["pylon"],start_m=local(stay["start_m"]),
            end_m=local(stay["end_m"]),length_m=stay["chord_length_m"],
            sources=[dict(source,anchor_station_m=stay["anchor_station_m"])]))
    facilities(model)
    model["civil_envelopes"] = dict(deck_plan_m2=deck["plan_m2"],deck_volume_m3=deck["volume_m3"],
            support_volume_m3=fsum(s["volume_m3"] for s in bridge["supports"]),
            pylon_volume_m3=fsum(s["volume_m3"] for s in bridge["pylons"]),
            stay_chord_m=bridge["stay_chord_sum_m"],clearances=bridge["clearances"],
            pylon_band_conflicts=bridge["pylon_band_conflicts"])
    return model


def bridge_files(request,*,predefined_type=None,coordinate=False,created_at=None):
    """Reopen every product and compare its geometry before handing out a review package."""
    from .exchange import compare_models,ifc4x3_bytes,import_ifc,coordination_files
    if type(coordinate) is not bool or (created_at is not None and not coordinate):
        raise ValueError("A coordination timestamp requires a coordination request")
    model = bridge_facility(request,predefined_type=predefined_type)
    data = ifc4x3_bytes(model)
    after = import_ifc(data)
    delta = compare_models(model,after)
    if (delta["unchanged"]!=len(model["elements"]) or delta["added"] or delta["facilities"]
            or delta["axis_members"] or delta["alignments"] or delta["map_conversion"]):
        raise ValueError("IFC4.3 bridge geometry, placement or member identity changed")
    sums = defaultdict(list)
    for e in after["elements"]:
        sums[e["type"]].append(e["body_volume_m3"])
    expected = model["civil_envelopes"]
    for group,types in (("deck",("deck",)),("pylon",("pylon",)),("support",("pier","abutment"))):
        _close(fsum(v for key in types for v in sums[key]),expected[group+"_volume_m3"],group+" volume")
    csv_file = StringIO()
    writer = csv.writer(csv_file)
    writer.writerow(["Axis ID","Pylon","Start X m","Start Y m","Start Z m","End X m","End Y m","End Z m","Length m"])
    axes = after.get("axis_members",[])
    for line in axes:
        writer.writerow([csv_label(line["id"]),csv_label(line["parent"]),*line["start_m"],*line["end_m"],line["length_m"]])
    _close(fsum(a["length_m"] for a in axes),expected["stay_chord_m"],"Stay chord sum")
    files = {}
    if coordinate:
        files = coordination_files(model,created_at=created_at)
        if files["model.ifc"]!=data:
            raise ValueError("Coordination refers to a different IFC model")
    check = dict(schema=after["ifc_source_schema"],sha256=sha256(data).hexdigest(),solids=len(after["elements"]),
                 facilities=len(after["facilities"]),axis_members=len(axes),review_required=True,
                 verified_geometry=expected,warnings=model["warnings"],alignment=_check_route(after,model["bridge_stations"]),
                 coordination_issues=len(json.loads(files["coordination.json"])["issues"]) if coordinate else None)
    return {**files,"model.ifc":data,"model.json":_json(model),"bridge-check.json":_json(check),
            "stay-axes.csv":csv_file.getvalue().encode()}
