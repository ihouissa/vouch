"""Repeated rectangular plate details at verified warehouse eaves.

Geometry and counts only. The source members are reference envelopes.
No connection resistance, force transfer or fabrication tolerance is inferred.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from itertools import combinations
import math

from .analysis import AnalysisError, _GEOMETRY, _finite, _ids, _number, _vector, warehouse_analysis
from ._analysis_loads import _keys, _label, fingerprint
from ._exchange_geometry import IDENTITY, solid, solids, transform
from ._ifc_structural import _check_axis


def knee_source(model):
    """Compact the project model to the fields used by the knee study."""
    if not isinstance(model, dict) or model.get("issues"):
        raise AnalysisError("Supply a warehouse model")
    if not isinstance(model.get("params"), dict):
        raise AnalysisError("Supply the warehouse parameters")
    if not isinstance(model.get("elements"), list):
        raise AnalysisError("Supply the frame member envelopes")
    _label(model.get("project_id"), "project_id")
    if not isinstance(model.get("frames"), list) or not model["frames"]:
        raise AnalysisError("Supply physical frame identifiers and locations")
    keep = ("id", "type", "parent", "size", "origin", "axes", "profile", "cylinder",
            "openings", "material", "sources")
    elements, ids = [], set()
    for item in model["elements"]:
        if not isinstance(item, dict):
            raise AnalysisError("Each physical member needs an element record")
        uid = _label(item.get("id"), "element ID")
        if uid in ids:
            raise AnalysisError("Repeated physical member ID")
        ids.add(uid)
        if item.get("type") in ("column", "rafter"):
            elements.append({k: item[k] for k in keep if k in item})
    fields = _GEOMETRY+("roof_form", "ridge", "overhang")
    _keys({k: model["params"][k] for k in fields if k in model["params"]}, fields)
    return deepcopy({
        "project_id": model["project_id"], "frames": model["frames"],
        "params": {k: model["params"][k] for k in fields},
        "bounds": model.get("bounds"), "elements": sorted(elements, key=lambda e: e["id"]),
    })


def _topology(model):
    params = model["params"]
    portal = warehouse_analysis(params)
    geometry = portal["geometry"]
    if not geometry or portal["issues"]:
        raise AnalysisError(f"Incomplete portal geometry. Check the roof and frame grid. {portal['issues']}")
    _keys(model["bounds"], ("east", "west"))
    east, west = [_number(model["bounds"][k], k) for k in ("east", "west")]
    if abs(east-west-params["length"]) > 1e-7:
        raise AnalysisError("Frame grid and bounds disagree")
    if not 2 <= len(model["frames"]) == geometry["frame_count"] <= 101:
        raise AnalysisError("Supply 2 to 101 frame locations matching the portal grid")
    stations = {}
    for frame in model["frames"]:
        _keys(frame, ("id", "x"))
        name = _label(frame["id"], "frame ID")
        stations[name] = _number(frame["x"], "frame station")
    by_id = {e["id"]: e for e in model["elements"]}
    result = {}
    for index in range(geometry["frame_count"]):
        frame = f"F{index:03}"
        expected = east-index*params["bay"]
        if frame not in stations or abs(stations[frame]-expected) > 1e-7:
            raise AnalysisError(f"Missing or displaced frame {frame}")
        locations = {key: [stations[frame], y, z] for key, (y, z) in geometry["nodes"].items()}
        graph = defaultdict(list)
        for key, member in geometry["members"].items():
            uid = frame+geometry["element_suffixes"][key]
            item = by_id.pop(uid, None)
            if not item or item.get("parent") != frame:
                raise AnalysisError(f"Missing physical member {uid}")
            if item["type"] != key.split("_")[1]:
                raise AnalysisError(f"Inconsistent member type at {uid}")
            body = solid(item)
            _check_axis(body, [locations[member["start"]], locations[member["end"]]])
            for end in ("start", "end"):
                graph[member[end]].append(body)
        count = 0
        for joint, attached in graph.items():
            roles = {body.element["type"]: body for body in attached}
            if len(attached) != 2 or set(roles) != {"column", "rafter"}:
                continue
            column, rafter = roles["column"], roles["rafter"]
            if any(math.dist(u, v) > 1e-8 for u, v in zip(column.axes, IDENTITY)):
                raise AnalysisError("The column must use the project axes")
            x, y, z = locations[joint]
            side = "south" if y == 0. else "north"
            uid = f"{frame}-{side}-knee"
            if uid in result:
                raise AnalysisError("Ambiguous knee location")
            result[uid] = {
                "node": joint, "frame": frame, "side": side, "position_m": [x, y, z],
                "column": column.id, "rafter": rafter.id, "column_size_m": list(column.size),
                "joint_sha256": fingerprint(dict(project=model["project_id"], location=locations[joint],
                                                 column=column.element, rafter=rafter.element)),
            }
            count += 1
        if count != 2:
            raise AnalysisError(f"Expected exactly two resolved knees on {frame}")
    if by_id:
        raise AnalysisError("Unmatched frame members remain in the source geometry")
    return result


def _size(obj, key):
    x = _number(obj[key], key, positive=True)
    if not 1e-6 <= x <= 1e4:
        raise AnalysisError(f"{key} is outside the detail geometry range")
    return x


def _count(record, key, *, allow_zero=False):
    value = record[key]
    if type(value) is not int or not (0 if allow_zero else 1) <= value <= 24:
        raise AnalysisError(f"Invalid count for {key}")
    return value


def _pattern(detail):
    _keys(detail, ("source", "material", "density_kg_m3", "plate", "pattern", "bolt", "stiffeners",
                   "column_grip_m", "vertical_offset_m"))
    _label(detail["source"], "detail source")
    _label(detail["material"], "plate material")
    _number(detail["density_kg_m3"], "density", positive=True)
    _number(detail["vertical_offset_m"], "plate offset")
    grip = _size(detail, "column_grip_m")
    plate = detail["plate"]
    _keys(plate, ("width_m", "height_m", "thickness_m"))
    width, height, t = [_size(plate, k) for k in ("width_m", "height_m", "thickness_m")]
    bolt = detail["bolt"]
    _keys(bolt, ("designation", "material", "diameter_m", "length_m", "hole_m", "clear_diameter_m",
                 "nuts_per_bolt", "washers_per_bolt", "set_mass_kg"))
    for k in ("material", "designation"):
        _label(bolt[k], k)
    d, length, hole, clear = [_size(bolt, k)
                              for k in ("diameter_m", "length_m", "hole_m", "clear_diameter_m")]
    designation = bolt["designation"].strip().upper()
    if designation.startswith("M") and designation[1:].isdecimal():
        if not math.isclose(d*1000, float(designation[1:]), abs_tol=1e-7):
            raise AnalysisError("Metric bolt label disagrees with shaft diameter")
    if not d <= hole <= clear or length < grip+t:
        raise AnalysisError("Check shank, hole, hardware clearance and available grip length")
    _count(bolt, "nuts_per_bolt", allow_zero=True)
    _count(bolt, "washers_per_bolt", allow_zero=True)
    _number(bolt["set_mass_kg"], "bolt set mass", positive=True)
    pattern = detail["pattern"]
    _keys(pattern, ("columns", "rows", "horizontal_m", "vertical_m", "centre_offset_m"))
    cols, rows = [_count(pattern, k) for k in ("columns", "rows")]
    if cols*rows > 24:
        raise AnalysisError("The detail exchange allows at most 24 holes per plate")
    dx, dy = [_number(pattern[k], k) for k in ("horizontal_m", "vertical_m")]
    sx, sy = _vector(pattern["centre_offset_m"], 2, "pattern offset")
    for n, spacing in ((cols, dx), (rows, dy)):
        if (n == 1 and spacing != 0) or (n > 1 and spacing <= clear):
            raise AnalysisError("Use zero pitch for one line and positive hardware clearance otherwise")
    points = {}
    for i in range(rows):
        for j in range(cols):
            x = sx+(j-(cols-1)/2)*dx
            y = sy+(i-(rows-1)/2)*dy
            if min(width/2-abs(x), height/2-abs(y)) <= clear/2:
                raise AnalysisError("Fastener hardware reaches the end plate edge")
            points[f"R{i+1:02}C{j+1:02}"] = [x, y]
    _ids(detail["stiffeners"], "stiffeners")
    if len(detail["stiffeners"]) > 12:
        raise AnalysisError("Use at most twelve stiffeners per detail")
    ribs = {}
    for key, rib in sorted(detail["stiffeners"].items()):
        _keys(rib, ("width_m", "thickness_m", "projection_m", "centre_height_m"),("web_gap_m",))
        w, b, depth = [_size(rib, k) for k in ("width_m", "thickness_m", "projection_m")]
        gap = _size(rib,"web_gap_m") if "web_gap_m" in rib else 0.
        if w-gap<2e-6:
            raise AnalysisError("Stiffener web gap leaves no usable plate width")
        h = _number(rib["centre_height_m"], "stiffener height")
        if w > width or abs(h)+b/2 > height/2:
            raise AnalysisError("Stiffener exceeds the projected end plate")
        for x, y in points.values():
            if math.hypot(max(0., abs(x)-w/2,gap/2-abs(x)), max(0., abs(y-h)-b/2)) <= clear/2:
                raise AnalysisError("Stiffener interferes with fastener clearance")
        ribs[key] = (w, b, depth, h, gap)
    for (_, b, _, y,_), (_, c, _, z,_) in combinations(ribs.values(), 2):
        if abs(y-z) <= (b+c)/2:
            raise AnalysisError("Overlapping or touching stiffeners")
    return points, ribs


def _assembly(uid, joint, detail, params):
    points, ribs = _pattern(detail)
    x, y, z = joint["position_m"]
    column_width, column_depth, column_height = joint["column_size_m"]
    inward = 1 if joint["side"] == "south" else -1
    axes = [[-inward, 0, 0], [0, 0, 1], [0, inward, 0]]
    offset, grip = detail["vertical_offset_m"], detail["column_grip_m"]
    centre = [x, y+inward*column_depth/2, z+offset]
    plate, bolt = detail["plate"], detail["bolt"]
    width, height, t = plate["width_m"], plate["height_m"], plate["thickness_m"]
    if width >= params["bay"] or t+column_depth/2 >= params["width"]/2:
        raise AnalysisError("Plate reaches an adjacent frame or the ridge")
    intercept = (column_depth/2+t)*math.tan(math.radians(params["pitch"]))
    if abs(intercept-offset) >= height/2:
        raise AnalysisError("Rafter axis misses the plate")
    if grip >= column_depth:
        raise AnalysisError("Column grip exceeds column depth")
    d, hole, radius = bolt["diameter_m"], bolt["hole_m"], bolt["clear_diameter_m"]/2
    if bolt["length_m"]-grip+column_depth/2 >= params["width"]/2:
        raise AnalysisError("Bolt shaft reaches the ridge")
    source, material = detail["source"], detail["material"]
    steel = detail["density_kg_m3"]
    volume = (width*height-len(points)*math.pi*hole**2/4)*t
    count = len(points)
    amounts = dict(plates_each=1, plate_net_m3=volume, plate_kg=steel*volume, holes_each=count,
                   bolts_each=count, nuts_each=count*bolt["nuts_per_bolt"],
                   washers_each=count*bolt["washers_per_bolt"], bolt_sets_kg=count*bolt["set_mass_kg"],
                   stiffeners_each=0, stiffeners_kg=0.)
    links, bores = [], []
    pid = uid+"-plate"

    def part(identity, kind, mat, at, dims, quantities, **extra):
        return dict(id=identity, parent=uid, type=kind, material=mat, axes=axes,
                    origin=list(transform(centre, axes, at)), size=dims, sources=[source],
                    quantities=quantities, **extra)

    products = [part(pid, "plate", material, (-width/2, -height/2, 0), [width, height, t],
                     dict(plate_net_m3=volume, plate_kg=steel*volume, plates_each=1, holes_each=count),
                     openings=bores)]
    for tag, (u, v) in points.items():
        if min(column_width/2-abs(u), -(offset+v), column_height+offset+v) <= radius:
            raise AnalysisError(f"{uid} hardware misses the column envelope")
        shaft = uid+"-bolt-"+tag
        bores.append(dict(id=uid+"-hole-"+tag, cylinder=True, filling=shaft, size=[hole, hole],
                          origin=[width/2+u-hole/2, height/2+v-hole/2], sources=[source]))
        products.append(part(shaft, "bolt", bolt["material"], (u-d/2, v-d/2, -grip), [d, d, bolt["length_m"]],
                             dict(bolts_each=1, nuts_each=bolt["nuts_per_bolt"],
                                  washers_each=bolt["washers_per_bolt"], bolt_sets_kg=bolt["set_mass_kg"]),
                             cylinder=True))
        links.append({"id": uid+"-link-"+tag, "from": shaft, "to": pid, "source": source})
    for key, (w, b, depth, h, gap) in ribs.items():
        if (w > column_width or depth+grip > column_depth or offset+h+b/2 > 0 or
                offset+h-b/2 < -column_height):
            raise AnalysisError("Stiffener extends outside the column envelope")
        pieces = [("",-w/2,w)] if not gap else [
            ("-negative",-w/2,(w-gap)/2),("-positive",gap/2,(w-gap)/2)]
        for suffix,left,width_piece in pieces:
            mass = width_piece*b*depth*steel
            products.append(part(uid+"-stiffener-"+key+suffix,"plate",material,
                                 (left,h-b/2,-depth-grip),[width_piece,b,depth],
                                 dict(stiffeners_each=1,stiffeners_kg=mass)))
            amounts["stiffeners_each"] += 1
            amounts["stiffeners_kg"] += mass
    amounts["total_kg"] = amounts["plate_kg"]+amounts["stiffeners_kg"]+amounts["bolt_sets_kg"]
    return products, links, dict(
        detail_sha256=fingerprint(detail), plate_centre_at_column_m=centre, axes=axes,
        rafter_intercept_from_centre_m=intercept-offset, hole_centres_xy_m=points,
        net_edge_min_m=min(min(width/2-abs(u), height/2-abs(v))-hole/2 for u, v in points.values()),
        amounts=amounts, product_ids=[p["id"] for p in products],
    )


def portal_knees(model, detail, locked):
    """Apply a pattern to every eligible joint except digest-pinned earlier details."""
    source = knee_source(model)
    _ids(locked, "locked details")
    _pattern(detail)
    try:
        joints = _topology(source)
        if locked.keys()-joints.keys():
            raise AnalysisError("Locked detail refers to an absent joint")
        project = dict(project_id=source["project_id"], elements=[], connections=[])
        templates = {}
        for uid, joint in sorted(joints.items()):
            current = detail
            joint["locked"] = uid in locked
            if uid in locked:
                lock = locked[uid]
                _keys(lock, ("joint_sha256", "detail_sha256", "detail", "source"))
                _label(lock["source"], "lock source")
                if (lock["joint_sha256"] != joint["joint_sha256"] or
                        lock["detail_sha256"] != fingerprint(lock["detail"])):
                    raise AnalysisError(f"Changed geometry or tampered locked detail at {uid}")
                current = lock["detail"]
                joint["lock_source"] = lock["source"]
            products, links, metadata = _assembly(uid, joint, current, source["params"])
            templates[metadata["detail_sha256"]] = deepcopy(current)
            joint.update(metadata)
            project["elements"].extend(products)
            project["connections"].extend(links)
        # This validates all element orientations, through-hole geometry,
        # unique IDs, fitting shafts and maximum supported dimensions.
        bodies = {b.id: b for b in solids(project)}
        for uid, joint in joints.items():
            if not math.isclose(bodies[uid+"-plate"].volume, joint["amounts"]["plate_net_m3"],
                                rel_tol=1e-8):
                raise AnalysisError("Plate volume and exchange geometry disagree")
    except ValueError as error:
        raise AnalysisError(str(error)) from error
    totals = {field: sum(j["amounts"][field] for j in joints.values())
              for field in next(iter(joints.values()))["amounts"]}
    return _finite({
        "review_required": True, "joints": joints, "templates": templates, "totals": totals,
        "source_sha256": fingerprint(source), "detail_model": project,
        "scope": "Knee detail geometry and counts only. End plate, plain shafts and rectangular stiffeners. "
                 "Nuts and washers are counted only. Column and rafter envelopes are references. "
                 "No haunch, welds, web fit, trimming, bolt tension, prying or capacity check.",
    })
