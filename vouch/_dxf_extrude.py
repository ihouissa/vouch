"""Extrude selected measured plan contours. Labels and filenames never choose dimensions."""
from hashlib import sha256
import json
from math import dist, fsum, isclose
import re

from ._dxf import dxf
from ._dxf_plan import read_plan_dxf
from ._exchange_geometry import dot, number, solid, solids, transform
from ._faceted import _geometry, delta, inner_cut
from ._ifc_types import material_state


def _name(value):
    if not isinstance(value,str) or not value.strip() or len(value)>255:
        raise ValueError("Provide a nonempty plan label up to 255 characters")
    return value


def _circle(entity):
    if entity["type"]=="CIRCLE":
        return entity["centre_m"],entity["radius_m"]
    arcs = entity["arcs"]
    if not arcs:
        return None
    centre,radius = arcs[0]["centre_m"],arcs[0]["radius_m"]
    if (len(arcs)!=len(entity["points"]) or abs(abs(fsum(a["sweep_deg"] for a in arcs))-360)>1e-6
            or any(dist(a["centre_m"],centre)>1e-8 or abs(a["radius_m"]-radius)>1e-8 for a in arcs)):
        raise ValueError("Only full circular bulges support extrusion. Other curves remain plan measurements.")
    return centre,radius


def _geometry_for(entity,height,base):
    if arc:=_circle(entity):
        (x,y,_),r = arc
        return dict(origin=[x-r,y-r,base],size=[2*r,2*r,height],cylinder=True)
    points = [(*p[:2],base) for p in entity["points"]]
    if len(points)>256:
        raise ValueError("Select a plan profile with at most 256 vertices")
    # _geometry expects the bottom face wound toward -Z. Keep the first
    # input corner and use the first positive edge as the local X direction.
    order = list(range(len(points)))
    if entity["signed_area_m2"]<0:
        order[1:] = reversed(order[1:])
    return _geometry(order[::-1],[],points,(0.,0.,1.),height)


def _cut(host,entity,edge):
    if host.shape!="rectangle":
        raise ValueError("Separate openings require a rectangular plan host")
    def xy(point):
        v = delta(point,host.origin)
        return [dot(v,axis) for axis in host.axes[:2]]
    if arc:=_circle(entity):
        centre,r = arc
        x,y = xy(centre)
        cut = dict(origin=[x-r,y-r],size=[2*r,2*r],cylinder=True)
    else:
        cut = inner_cut([xy(p) for p in entity["points"]])
    x,y = cut["origin"]
    w,h = cut["size"]
    limit = min(x,y,host.size[0]-x-w,host.size[1]-y-h)
    if type(edge) is not bool or (edge and (abs(limit)>1e-7 or cut.get("cylinder") or cut.get("facets"))):
        raise ValueError("Expected an aligned rectangular DXF edge cut")
    if not edge and limit<1e-6:
        raise ValueError("Separate DXF opening must be inside the host or declared as an edge cut")
    return cut


def _base(entity,declared=None):
    source = entity["elevation_m"] if entity["z_explicit"] else None
    if source is None and declared is None:
        raise ValueError("DXF has no explicit elevation. Supply a confirmed base_m value.")
    if source is not None and declared is not None and abs(source-number(declared))>1e-7:
        raise ValueError("DXF elevation disagrees with the selected base")
    return number(declared if source is None else source)


def _validate_fields(row,required,optional=()):
    if not isinstance(row,dict) or not set(required)<=row.keys() or row.keys()-set(required)-set(optional):
        raise ValueError("Missing or unsupported DXF extrusion fields")


def extrude_dxf(data,spec,*,unit_m=None):
    """Return editable, review-only solids from an explicitly authorised selection."""
    _validate_fields(spec,("project_id","source","source_sha256","elements"))
    project = _name(spec["project_id"])
    reference = _name(spec["source"])
    if not isinstance(data,bytes) or spec["source_sha256"]!=sha256(data).hexdigest():
        raise ValueError("Plan digest does not match this DXF revision")
    if not isinstance(spec["elements"],list) or not 1<=len(spec["elements"])<=10000:
        raise ValueError("Select one to 10000 DXF solids")
    plan = read_plan_dxf(data,unit_m=unit_m)
    entities = {entry["id"]:entry for entry in plan["entities"]}
    used = set()
    def take(row):
        key = _name(row["entity"])
        if key in used or key not in entities:
            raise ValueError(f"Repeated or missing DXF entity {key}")
        used.add(key)
        entry = entities[key]
        if not entry.get("closed") or entry.get("area_m2") is None:
            raise ValueError(f"Select a horizontal closed DXF contour for {key}")
        return entry
    def trace(entry):
        result = dict(sha256=plan["source_sha256"],source=reference,line=entry["line"],entity=entry["id"],
                      layer=entry["layer"],handle=entry["handle"],unit_m=plan["source_length_to_m"],
                      original_area_m2=entry["area_m2"],original_length_m=entry["length_m"],
                      elevation_explicit=entry["z_explicit"])
        if "source_path" in entry:
            result["source_path"] = entry["source_path"]
        return result
    elements = []
    for row in spec["elements"]:
        _validate_fields(row,("id","type","entity","depth_m"),("base_m","material","openings"))
        uid = _name(row["id"])
        material = _name(row["material"]) if "material" in row else None
        outline = take(row)
        source = trace(outline)
        base = _base(outline,row.get("base_m"))
        depth = number(row["depth_m"])
        geometry = _geometry_for(outline,depth,base)
        for i,opening in enumerate(geometry.get("openings",[]),1):
            opening.update(id=f"{uid}-notch-{i}",sources=[dict(source,kind="inferred edge cut")])
        item = dict(id=uid,type=_name(row["type"]),material=material,**geometry,
                    sources=[source,dict(source=reference,depth_m=depth,base_m=base,material=material)],
                    basis="Selected DXF outline and supplied extrusion depth",review_required=True)
        initial = solid(item)
        if not isclose(initial.area,outline["area_m2"],rel_tol=1e-8,abs_tol=1e-12):
            raise ValueError(f"DXF plan area disagrees with reconstructed solid {uid}")
        holes = row.get("openings",[])
        if not isinstance(holes,list) or len(holes)>24:
            raise ValueError("Expected a list of up to 24 plan openings")
        voids = []
        for link in holes:
            _validate_fields(link,("id","entity"),("filling","edge"))
            aperture = take(link)
            _base(aperture,base)
            cut = _cut(initial,aperture,link.get("edge",False))
            cut.update(id=_name(link["id"]),sources=[trace(aperture)])
            if "filling" in link:
                cut["filling"] = _name(link["filling"])
            item.setdefault("openings",[]).append(cut)
            voids.append(aperture["area_m2"])
        body = solid(item)
        net = outline["area_m2"]-fsum(voids)
        if not isclose(body.area,net,rel_tol=1e-8,abs_tol=1e-12):
            raise ValueError(f"DXF net area disagrees with opening geometry {uid}")
        item.update(body_volume_m3=body.volume,quantities=dict(outline_area_m2=outline["area_m2"],
                    opening_area_m2=fsum(voids),net_area_m2=net,volume_m3=body.volume,
                    outline_length_m=outline["length_m"]))
        elements.append(item)
    result = dict(project_id=project,source_sha256=plan["source_sha256"],source_length_to_m=plan["source_length_to_m"],
                  elements=elements,params={},issues=[],warnings=["Review the selected contours and the supplied depths."],
                  selection=dict(source=reference,used=sorted(used),unselected=sorted(entities.keys()-used)),
                  review_required=True,issue_allowed=False)
    solids(result)
    return result


def _outlines(body):
    def world(xy):
        x,y,z = transform(body.origin,body.axes,(*xy,0.))
        if abs(z-body.origin[2])>1e-9:
            raise ValueError("A DXF outline must be horizontal")
        return x,y,body.origin[2]
    if body.shape=="circle":
        r = body.size[0]/2
        yield "CIRCLE",(world((r,r)),r)
    else:
        yield "LWPOLYLINE",[world(p) for p in body.profile]
    for cut in body.voids:
        if cut.faceted:
            yield "LWPOLYLINE",[world(p) for p in cut.polygon()]
        elif cut.centre:
            yield "CIRCLE",(world(cut.centre),cut.size[0]/2)
        else:
            x,y,u,v = cut.rect
            yield "LWPOLYLINE",[world(p) for p in [(x,y),(u,y),(u,v),(x,v)]]


def _verify_contours(before,after):
    from ._faceted import same_ring
    a,b = list(_outlines(before)),list(_outlines(after))
    if len(a)!=len(b) or not isclose(before.volume,after.volume,abs_tol=1e-12,rel_tol=1e-8):
        raise ValueError("Reopened DXF changes a quantity or opening count")
    for (kind,original),(new,restored) in zip(a,b):
        if kind!=new:
            raise ValueError("Reopened DXF changes the kind of a contour")
        if kind=="CIRCLE":
            ok = dist(original[0],restored[0])<1e-7 and abs(original[1]-restored[1])<1e-8
        else:
            ok = same_ring(original,restored)
        if not ok:
            raise ValueError("Reopened DXF changes the position of a boundary")


def plan_files(model,ids,*,source):
    """Export selected +Z extrusions and reopen the plan using explicit dimensions."""
    from ._ifc_types import type_bindings
    if not isinstance(ids,(tuple,list)) or not 1<=len(ids)<=10000 or not all(isinstance(i,str) for i in ids):
        raise ValueError("Supply one to 10000 selected element IDs")
    all_bodies = solids(model)
    type_bindings(model,all_bodies)
    lookup = {b.id:b for b in all_bodies}
    selected = set(ids)
    if len(selected)!=len(ids) or selected-lookup.keys():
        raise ValueError("Unknown or repeated DXF plan product")
    primitives,items = [],[]
    omitted = []
    levels = {}
    for key in ids:
        body = lookup[key]
        if (dist(body.axes[2],(0.,0.,1.))>1e-10 or body.shape in ("section","swept_disk")
                or body.extrusion_axis!=(0.,0.,1.)):
            raise ValueError(f"{key}: expected a horizontal outline with positive Z extrusion")
        element = body.element
        kind = element["type"]
        if kind not in levels:
            slug = re.sub("[^A-Z0-9_-]","_",kind.upper())[:50]
            levels[kind] = f"P{len(levels)+1:03d}_{slug}"
        row = dict(id=key,type=kind,entity=len(primitives),depth_m=body.size[2])
        material,_ = material_state(model,element)
        if material is not None:
            row["material"] = material
        for i,(primitive,points) in enumerate(_outlines(body)):
            layer = levels[kind]
            if i:
                cut = body.voids[i-1]
                slot = dict(id=cut.id,entity=len(primitives))
                x,y,u,v = cut.rect
                if min(x,y,body.size[0]-u,body.size[1]-v)==0:
                    slot["edge"] = True
                if fill:=cut.item.get("filling"):
                    if fill in selected:
                        slot["filling"] = fill
                    else:
                        omitted.append(dict(host=key,opening=cut.id,filling=fill))
                row.setdefault("openings",[]).append(slot)
                layer = "OPENINGS"
            primitives.append((primitive,layer,points))
        items.append(row)
    drawing = dxf([*levels.values(),"OPENINGS"],len(primitives),primitives)
    report = read_plan_dxf(drawing,require_z=True)
    entities = report["entities"]
    for item in items:
        for field in [item,*item.get("openings",[])]:
            field["entity"] = entities[field["entity"]]["id"]
    spec = dict(project_id=model.get("project_id"),source=_name(source),
                source_sha256=report["source_sha256"],elements=items)
    recovered = extrude_dxf(drawing,spec)
    checks = {}
    for body in solids(recovered):
        before = lookup[body.id]
        _verify_contours(before,body)
        checks[body.id] = dict(boundaries=1+len(body.voids),before_m3=before.volume,after_m3=body.volume)
    result = dict(dxf_sha256=spec["source_sha256"],checks=checks,omitted_fills=omitted,
                  unselected=sorted(lookup.keys()-selected),review_required=True,issue_allowed=False,
                  scope="Plan contours and depths only. Review material labels and related model data separately.")
    def encode(doc):
        return json.dumps(doc,indent=2,ensure_ascii=False,allow_nan=False).encode()+b"\n"
    return {"outlines.dxf":drawing,"selection.json":encode(spec),"plan-check.json":encode(result)}
