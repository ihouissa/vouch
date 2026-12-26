"""Read-only comparison of supported returned files with the live warehouse."""
from hashlib import sha256
from itertools import zip_longest
import json
from math import dist, isclose

from ._dxf import read_dxf
from ._engineering_exchange import _floor_faces, _frame_grid, _grid_dxf, _portal, _settings, read_engineering
from ._exchange_geometry import IDENTITY, number
from ._ifc import _File
from ._ifc_types import material_state

TRANSFER_FORMATS = ("std","space-gass","s2k","e2k","structural-ifc","portal-dxf","floor-dxf","s2k-3d","frame-grid-dxf")
_FIELDS = {"section_area":"m2","inertia":"m4","elastic_modulus":"Pa","uniform":"N/m",
           "inertia_y":"m4","inertia_z":"m4","torsion_constant":"m4","shear_modulus":"Pa",
           "density_kg_m3":"kg/m3","thermal_expansion_per_C":"1/C","torsion_m4":"m4","inertia_y_m4":"m4",
           "depth_m":"m","width_m":"m","shear_areas_m2":"m2"}
_MISSING = object()


def _differences(a,b,tol,path=()):
    def row(kind,**extra):
        result = dict(path=list(path),kind=kind,**extra)
        if a is not _MISSING:
            result["expected"] = a
        if b is not _MISSING:
            result["received"] = b
        return result
    if a is _MISSING or b is _MISSING:
        yield row("added" if a is _MISSING else "missing")
    elif isinstance(a,dict) and isinstance(b,dict):
        for key in sorted(a.keys()|b.keys()):
            yield from _differences(a.get(key,_MISSING),b.get(key,_MISSING),tol,(*path,key))
    elif isinstance(a,(tuple,list)) and isinstance(b,(tuple,list)):
        if (len(a)==len(b) and any(k in path for k in ("nodes","points","origin","size"))
                and all(type(v) in (int,float) for v in (*a,*b))):
            distance = dist(a,b)
            if distance>tol:
                yield row("position",unit="m",distance_m=distance)
        else:
            for i,(left,right) in enumerate(zip_longest(a,b,fillvalue=_MISSING)):
                yield from _differences(left,right,tol,(*path,i))
    elif type(a) in (float,int) and type(b) in (float,int):
        if "frame_x_m" in path:
            if abs(a-b)>tol:
                yield row("position",unit="m",distance_m=abs(a-b))
        elif not isclose(a,b,rel_tol=1e-12,abs_tol=1e-10 if "reference_z" in path else 0.):
            unit = next((_FIELDS[key] for key in path if key in _FIELDS),None)
            yield row("value",unit=unit)
    elif type(a)!=type(b) or a!=b:
        yield row("value")


def _physical_subset(model,elements):
    parts = {}
    for e in elements:
        value,source = material_state(model,e)
        part = dict(origin=e["origin"],axes=e.get("axes",IDENTITY),size=e["size"],type=e["type"],
                    material=value,material_layers=e.get("material_layers"),ifc_guid=e["ifc_guid"])
        if key := e.get("ifc_type_guid"):
            part.update(ifc_type_guid=key,ifc_type=model["ifc_types"][key],material_source=source)
        parts[e["id"]] = part
    return parts


def _structural_reference(model,portal,frame):
    chosen = next((row for row in portal["physical_frames"] if row["frame_id"]==frame),None)
    if chosen is None:
        raise ValueError("Select the original physical frame ID for the IFC comparison")
    links = {portal["members"][n]["name"]:uid for n,uid in chosen["members"].items()}
    geometry = model["analysis"]["geometry"]
    analysis = {k:geometry[k] for k in ("nodes","members","supports")}
    ids = _File(str(model.get("project_id","Local model")))
    project = ids.guid("spatial","project",model.get("ifc_project_guid"))[1:-1]
    rows = [dict(e,ifc_guid=ids.guid("element",e["id"],e.get("ifc_guid"))[1:-1])
            for e in model["elements"] if e["id"] in links.values()]
    return dict(frame_id=frame,frame_x_m=chosen["x_m"],links=links,project_guid=project,
                physical=_physical_subset(model,rows),input=dict(analysis,loads={}))


def _text_reference(portal,geometry_only):
    pick = ("start","end") if geometry_only else (
        "start","end","kind","section_area","elastic_modulus","inertia","uniform")
    members = {n:{k:item[k] for k in pick if k in item} for n,item in portal["members"].items()}
    if geometry_only:
        return dict(geometry=dict(nodes=portal["nodes"],members=members))
    return dict(input=dict(nodes=portal["nodes"],members=members,supports=portal["supports"],loads={}))


def _dxf_reference(model,portal,kind):
    if kind=="portal-dxf":
        nodes = {n:[x,0.,z] for n,(x,z) in portal["nodes"].items()}
        return [dict(type="LINE",layer="FRAME",points=[nodes[m["start"]],nodes[m["end"]]])
                for m in portal["members"].values()]
    faces = _floor_faces(model)
    if kind=="frame-grid-dxf":
        _,lines = _frame_grid(portal)
        entities = lines+faces
        _,bindings = _grid_dxf(entities)
        return [dict(type=e["type"],layer=e["layer"],points=e["points"],handle=b["handle"])
                for e,b in zip(entities,bindings,strict=True)]
    if not faces:
        raise ValueError("No slab available for floor comparison")
    return [{k:e[k] for k in ("type","layer","points")} for e in faces]


def engineering_check(model,data,file_format,*,supplementary=None,ifc_frame=None,tolerance_m=1e-7):
    """Compare declared fields. No execution of incoming files or automatic edits."""
    tol = number(tolerance_m)
    if tol<0 or file_format not in TRANSFER_FORMATS:
        raise ValueError("Expected a supported transfer format and a nonnegative tolerance")
    if ifc_frame is not None and file_format!="structural-ifc":
        raise ValueError("A selected physical frame applies to structural IFC only")
    portal = _portal(model)
    options = _settings({} if supplementary is None else supplementary)
    unchecked = {}
    if file_format.endswith("-dxf"):
        found = read_dxf(data,require_z=True)
        expected = dict(entities=_dxf_reference(model,portal,file_format))
        keys = tuple(expected["entities"][0])
        received = dict(entities=[{k:e[k] for k in keys} for e in found["entities"]])
        scope = "Ordered geometry and layer labels only. No analysis properties or object identity."
        if file_format=="frame-grid-dxf":
            scope = "Ordered geometry, layer labels and file handles only. No analysis properties."
    else:
        found = read_engineering(data,file_format)
        scope = found.get("scope","One physical IFC frame, linked analytical members, supports and one load case.")
        if file_format=="structural-ifc":
            expected = _structural_reference(model,portal,ifc_frame)
            received = {k:found[k] for k in ("frame_id","frame_x_m","links","input")}
            received["project_guid"] = found["physical"]["ifc_project_guid"]
            received["physical"] = _physical_subset(found["physical"],found["physical"]["elements"])
        else:
            expected = (dict(geometry=_frame_grid(portal)[0]) if file_format=="s2k-3d"
                        else _text_reference(portal,file_format=="s2k"))
            if file_format=="e2k":
                from ._etabs import section
                expected["section"] = section(model)
            if file_format=="std":
                expected["shear_ignored"] = True
            received = {k:found[k] for k in expected}
            extra = found["supplementary"]
            expected["supplementary"] = {k:options[k] for k in extra if k in options}
            received["supplementary"] = {k:v for k,v in extra.items() if k in options}
            unchecked = {k:v for k,v in extra.items() if k not in options}
    changes,total = [],0
    for change in _differences(expected,received,tol):
        total += 1
        if len(changes)<128:
            changes.append(change)
    status = "changed" if total else "unchecked_fields" if unchecked else "matched_fields"
    source = json.dumps(expected,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    return dict(project_id=model.get("project_id"),format=file_format,status=status,scope=scope,
                expected_sha256=sha256(source).hexdigest(),received_sha256=found["source_sha256"],
                tolerance_m=tol,differences=changes,difference_count=total,truncated=total>len(changes),
                unverified_supplementary=unchecked,review_required=True,issue_allowed=False)
