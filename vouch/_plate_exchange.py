"""Flat plate schedules and nominal DXF layouts for local review."""
from collections import Counter,defaultdict
from dataclasses import replace
from math import dist,fsum,isclose,tau

from ._dxf import dxf
from ._dxf_extrude import _outlines
from ._dxf_plan import read_plan_dxf
from ._exchange_geometry import IDENTITY,solid,solids
from ._ifc_civil import _json
from ._stock_common import _csv,_hash,_keys,_microns,_text
from ._ifc_types import material_state,type_bindings
from ._plate_preparation import end_bevel,reserve,review_parts
from ._sheet_layout import Blank,Sheet,layout


def _inventory(stock,edge):
    if not isinstance(stock,list) or len(stock)>200:
        raise ValueError("Expected a stock list with up to 200 sheets")
    seen = set()
    sheets = []
    for row in stock:
        _keys(row,"id","source","material","thickness_mm","width_mm","height_mm","count")
        uid = _text(row["id"])
        _text(row["source"])
        material = _text(row["material"])
        count = row["count"]
        if uid in seen or type(count) is not int or count<1 or len(sheets)+count>200:
            raise ValueError("Use unique stock IDs and 1 to 200 sheets in total")
        seen.add(uid)
        t,w,h = (_microns(row[k+"_mm"]) for k in ("thickness","width","height"))
        if min(w,h)<=2*edge:
            raise ValueError("The edge margins use the full sheet")
        sheets.extend(Sheet(uid,i+1,material,t,w,h) for i in range(count))
    return sheets


def _flatten(body,axis):
    # Cyclic permutations keep the right-handed local frame. A planar profile
    # or cut is always in the supplied XY plane.
    if body.shape not in ("rectangle","circle","polygon") or "material_layers" in body.element:
        raise ValueError(f"{body.id}: select an unlayered flat plate")
    if any(min(x,y,body.size[0]-u,body.size[1]-v)<=1e-9
           for x,y,u,v in (cut.rect for cut in body.voids)):
        raise ValueError("An edge notch requires a joined outline")
    i = "xyz".index(axis)
    axes = [(i+1)%3,(i+2)%3,i]
    if i==2:
        return replace(body,origin=(0.,0.,0.),axes=IDENTITY),axes
    if body.shape!="rectangle" or body.voids:
        raise ValueError("A plate with a cut or shaped profile requires local Z thickness")
    flat = solid(dict(id=body.id,type="plate",origin=[0,0,0],size=[body.size[k] for k in axes]))
    return flat,axes


def _boundary(kind,values):
    if kind=="CIRCLE":
        centre,radius = values
        return dict(type=kind,centre_m=centre[:2],radius_m=radius)
    return dict(type=kind,points_m=[p[:2] for p in values])


def _length(outline):
    if outline["type"]=="CIRCLE":
        return tau*outline["radius_m"]
    p = outline["points_m"]
    return fsum(map(dist,p,p[1:]+p[:1]))


def _piece(model,body,axis,allow_turn,increment=None,bevelled=False):
    item = body.element
    material,mode = material_state(model,item)
    material = _text(material)
    detail = None
    if bevelled:
        flat,axes,detail = end_bevel(body,axis)
    else:
        flat,axes = _flatten(body,axis)
    w,h,t,reservation = reserve(flat.size,increment)
    if flat.shape!="circle" and any(
            abs(min(values))>1e-12 or abs(max(values)-extent)>1e-12
            for values,extent in zip(zip(*flat.profile),flat.size[:2])):
        raise ValueError("The actual plate outline must match its blank bounds")
    if flat.shape=="circle" and abs(flat.size[0]-flat.size[1])>1e-12:
        raise ValueError("Circular blank diameters differ")
    blank = Blank(body.id,material,t,w,h,allow_turn)
    outer,*holes = [_boundary(k,v) for k,v in _outlines(flat)]
    shape = dict(material=material,thickness_mm=t/1000,outer=outer,holes=sorted(holes,key=_hash))
    if detail:
        shape.update(section=detail["profile_m"],section_axis=detail["section_axis"])
    contour = fsum(_length(row) for row in [outer,*holes])
    cuts = [dict(id=hole.id,ifc_guid=hole.item.get("ifc_guid"),filling=hole.item.get("filling"),outline=outline)
            for hole,outline in zip(flat.voids,holes,strict=True)]
    component = _hash(shape)
    row = dict(id=body.id,component=component,ifc_guid=item.get("ifc_guid"),assembly=item.get("parent"),
               sources=item.get("sources",[]),material=material,material_from=mode,thickness_axis=axis,
               local_axes=["xyz"[i] for i in axes],origin_m=body.origin,world_axes=[body.axes[i] for i in axes],
               width_mm=w/1000,height_mm=h/1000,thickness_mm=t/1000,allow_quarter_turn=allow_turn,
               outer=outer,openings=cuts,contour_m=contour,net_area_m2=flat.area,net_volume_m3=body.volume)
    if reservation:
        row.update(reservation=reservation,width_mm=flat.size[0]*1000,height_mm=flat.size[1]*1000)
    if detail:
        row["bevel"] = detail
    elif not isclose(body.volume,flat.volume,rel_tol=1e-9,abs_tol=1e-14):
        raise ValueError("A local reorientation changed a plate volume")
    return blank,row


def _plates(model,groups):
    bodies = solids(model)
    type_bindings(model,bodies)
    if "assemblies" in model:
        from ._bim import storeys
        from ._ifc_assembly import hierarchy
        nodes,owners = hierarchy(model,bodies,*storeys(model,bodies))
    lookup = {b.id:b for b in bodies if b.element["type"]=="plate"}
    if not isinstance(groups,list) or not groups:
        raise ValueError("Select one or more plate groups")
    blanks,items = {},{}
    for group in groups:
        if not isinstance(group,dict):
            raise ValueError("Expected a plate group")
        options = group.keys() & {"reservation_increment_mm","bevelled_ends"}
        _keys(group,"ids","thickness_axis","allow_quarter_turn",*options)
        bevelled = group.get("bevelled_ends",False)
        if type(bevelled) is not bool:
            raise ValueError("The end-bevel flag must be Boolean")
        increment = _microns(group["reservation_increment_mm"]) if "reservation_increment_mm" in options else None
        ids,axis,turn = group["ids"],group["thickness_axis"],group["allow_quarter_turn"]
        if not isinstance(ids,list) or not ids or len(items)+len(ids)>1000:
            raise ValueError("Select from 1 to 1000 plate IDs")
        if axis not in ("x","y","z") or type(turn) is not bool:
            raise ValueError("Specify the plate thickness axis and permission to rotate")
        for key in ids:
            if _text(key) not in lookup or key in blanks:
                raise ValueError(f"Unknown or repeated plate {key}")
            blanks[key],items[key] = _piece(model,lookup[key],axis,turn,increment,bevelled)
            if "assemblies" in model:
                owner = owners.get(key)
                items[key].update(source_parent=items[key]["assembly"],assembly=owner,
                                  assembly_guid=nodes[owner].element.get("ifc_guid") if owner else None)
    return blanks,items,sorted(lookup.keys()-items.keys())


def _boundaries(piece):
    yield piece["outer"],"BLANK" if "bevel" in piece else "OUTER",piece
    for opening in piece["openings"]:
        yield opening["outline"],"INNER",opening


def _primitive(boundary,layer,placement):
    def project(pair):
        x,y = pair
        if placement.turned:
            x,y = placement.part.height/1e6-y,x
        return x+placement.x/1e6,y+placement.y/1e6,0.
    if boundary["type"]=="CIRCLE":
        geometry = project(boundary["centre_m"]),boundary["radius_m"]
    else:
        geometry = [project(p) for p in boundary["points_m"]]
    return boundary["type"],layer,geometry


def _verify_boundary(geometry,layer,placement,entity):
    def restore(point):
        x,y = point[0]-placement.x/1e6,point[1]-placement.y/1e6
        return (y,placement.part.height/1e6-x) if placement.turned else (x,y)
    if (entity["type"]!=geometry["type"] or entity["layer"]!=layer or
            entity["elevation_m"]!=0. or not entity["closed"]):
        raise ValueError("Incorrect plate DXF entity, layer or elevation")
    if entity["type"]=="CIRCLE":
        if abs(geometry["radius_m"]-entity["radius_m"])>1e-10:
            raise ValueError("Plate DXF changed a circular radius")
        error = dist(restore(entity["centre_m"]),geometry["centre_m"])
    else:
        if len(geometry["points_m"])!=len(entity["points"]) or entity["arcs"]:
            raise ValueError("Incorrect plate DXF vertex count or curve")
        error = max(dist(orig,restore(saved)) for orig,saved in zip(geometry["points_m"],entity["points"]))
    if error>1e-10:
        raise ValueError("Plate DXF contour does not map back to its source")
    return error


def _sheet_drawing(keys,items,places):
    records = [_primitive(boundary,layer,places[key]) for key in keys
               for boundary,layer,_ in _boundaries(items[key])]
    layers = ["OUTER","INNER"]
    if any("bevel" in items[k] for k in keys):
        layers.append("BLANK")
    content = dxf(layers,len(records),records,unit_m=.001)
    recovered = read_plan_dxf(content,require_z=True)
    if recovered["source_length_to_m"]!=.001 or len(recovered["entities"])!=len(records):
        raise ValueError("Incorrect plate DXF units or entity count")
    entities = iter(recovered["entities"])
    worst = 0.
    for key in keys:
        p = places[key]
        piece = items[key]
        area = length = 0.
        for geometry,layer,record in _boundaries(piece):
            entity = next(entities)
            worst = max(worst,_verify_boundary(geometry,layer,p,entity))
            record["dxf_entity"] = entity["id"]
            record["dxf_handle"] = entity["handle"]
            area += entity["area_m2"]*(-1 if layer=="INNER" else 1)
            length += entity["length_m"]
        if not isclose(area,piece["net_area_m2"],abs_tol=1e-13,rel_tol=1e-9):
            raise ValueError(f"{key}: reopened DXF changed the net plate area")
        if not isclose(length,piece["contour_m"],abs_tol=1e-10,rel_tol=1e-9):
            raise ValueError(f"{key}: reopened DXF changed a contour length")
    return content,dict(sha256=recovered["source_sha256"],checked_contours=len(records),
                        max_point_error_m=worst)


def _sheet_record(sheet,index,keys,items,places,files,complete):
    total = sheet.width*sheet.height/1e12
    net = fsum(items[k]["net_area_m2"] for k in keys)
    if net>total+1e-12:
        raise ValueError("Net area exceeds the sheet area")
    row = dict(index=index,id=sheet.id,serial=sheet.serial,material=sheet.material,
               thickness_mm=sheet.thickness/1000,width_mm=sheet.width/1000,height_mm=sheet.height/1000,
               parts=keys,sheet_m2=total,net_m2=net,remaining_m2=max(0.,total-net),net_fraction=net/total,
               contour_m=fsum(items[k]["contour_m"] for k in keys))
    for key in keys:
        p = places[key]
        items[key]["placement"] = dict(sheet=index,stock_id=sheet.id,serial=sheet.serial,
                                       box_mm=[v/1000 for v in p.box],angle_deg=90 if p.turned else 0)
    if any(items[k].keys()&{"bevel","reservation"} for k in keys):
        reserved = sum(places[k].part.width*places[k].part.height for k in keys)/1e12
        row.update(reserved_boxes_m2=reserved,outside_boxes_m2=max(0.,total-reserved),
                   finished_volume_m3=fsum(items[k]["net_volume_m3"] for k in keys),
                   bevel_loss_m3=fsum(items[k].get("bevel",{}).get("removed_volume_m3",0.) for k in keys))
    if complete:
        name = f"sheet-{index:03}.dxf"
        files[name],check = _sheet_drawing(keys,items,places)
        row["drawing"] = dict(file=name,**check)
    return row


def _components(items):
    by_kind = defaultdict(list)
    for key in sorted(items):
        by_kind[items[key]["component"]].append(key)
    result = []
    for digest,keys in by_kind.items():
        piece = items[keys[0]]
        row = {k:piece[k] for k in ("component","material","thickness_mm","width_mm","height_mm")}
        row.update(count=len(keys),parts=keys,holes=sum(len(items[k]["openings"]) for k in keys))
        for field in ("net_area_m2","net_volume_m3","contour_m"):
            row[field] = fsum(items[k][field] for k in keys)
        result.append(row)
    return result


def _cut_row(item):
    p = item.get("placement",{})
    return [item["id"],item.get("assembly"),item.get("ifc_guid"),item["component"],item["material"],
            item["width_mm"],item["height_mm"],item["thickness_mm"],item["thickness_axis"],len(item["openings"]),
            item["net_area_m2"],item["net_volume_m3"],item["contour_m"],p.get("stock_id"),p.get("serial"),
            p.get("sheet"),p.get("angle_deg"),*p.get("box_mm",[None]*4),item.get("unplaced"),"Review only"]


def plate_files(model,specification):
    """Produce a traceable review schedule. Omit all drawings for a partial layout."""
    _keys(specification,"source","gap_mm","edge_margin_mm","parts","stock")
    source = _text(specification["source"])
    gap = _microns(specification["gap_mm"],allow_zero=True)
    edge = _microns(specification["edge_margin_mm"],allow_zero=True)
    sheets = _inventory(specification["stock"],edge)
    parts,items,excluded = _plates(model,specification["parts"])
    places = layout(parts,sheets,edge,gap)
    unplaced = sorted(parts.keys()-places.keys())
    for key in unplaced:
        blank = parts[key]
        if not any(s.matches(blank) for s in sheets):
            reason = "No stock matches material and thickness"
        elif not any(s.fits(blank,edge) for s in sheets):
            reason = "No matching sheet fits this blank with its margin and rotation limit"
        else:
            reason = "No placement found on the supplied stock"
        items[key]["unplaced"] = reason
    grouped = defaultdict(list)
    for key in sorted(places):
        grouped[places[key].sheet].append(key)
    used = Counter(s.id for s in grouped)
    inventory = [dict(row,allocated=used[row["id"]],unused=row["count"]-used[row["id"]]) for row in specification["stock"]]
    files,allocations = {},[]
    for index,sheet in enumerate(sorted(grouped,key=lambda s:(s.id,s.serial)),1):
        allocations.append(_sheet_record(sheet,index,grouped[sheet],items,places,files,not unplaced))
    pieces = [items[k] for k in sorted(items)]
    components = _components(items)
    review_parts(files,pieces,not unplaced)
    schedule = dict(project_id=model.get("project_id"),source=source,source_sha256=model.get("source_sha256"),
                    model_sha256=_hash(model),specification_sha256=_hash(specification),
                    review_required=True,issue_allowed=False,complete_selection=not unplaced,
                    unselected_plates=excluded,unplaced=unplaced,gap_mm=gap/1000,edge_margin_mm=edge/1000,
                    stock=inventory,sheets=allocations,parts=pieces,components=components,
                    scope="Review only. Four rectangle layout trials. No optimality, availability or fitness guarantee. "
                          "Nominal contours only. No allowance for tool width, lead-ins, heat or material tolerances.")
    if "bevels.csv" in files:
        schedule["scope"] += (" BLANK is the projected stock outline. Areas precede end bevels. "
                              "Use the separate section drawings to review finished shapes. No machine instructions.")
    files["layout.json"] = _json(schedule)
    files["cuts.csv"] = _csv(["id","assembly","ifc_guid","component","material","width_mm","height_mm","thickness_mm",
                              "thickness_axis","holes","net_area_m2","net_volume_m3","contour_m","stock_id","serial",
                              "sheet","angle_deg","x0_mm","y0_mm","x1_mm","y1_mm","unplaced","status"],
                             map(_cut_row,pieces))
    fields = ["component","material","width_mm","height_mm","thickness_mm","count","holes",
              "net_area_m2","net_volume_m3","contour_m"]
    files["components.csv"] = _csv([*fields,"status"],([*(c[k] for k in fields),"Review only"] for c in components))
    fields = ["id","source","material","width_mm","height_mm","thickness_mm","count","allocated","unused"]
    files["stock.csv"] = _csv([*fields,"status"],([*(r[k] for k in fields),"Review only"] for r in inventory))
    return files
