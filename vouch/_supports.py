"""Explicit component positions behind rectangular concrete contact faces."""
import json
from itertools import pairwise
from math import hypot

from ._exchange_geometry import solid
from ._formwork_reports import formwork_files
from ._ifc_import import import_ifc
from ._stock_common import _hash,_keys,_microns,_text
from ._temporary_geometry import System,attach_stock,neg
from ._temporary_stock import Requirement,inventory


def _positions(role,rows,span,lots):
    _keys(rows,"member","centres_mm","max_spacing_mm","max_end_mm")
    need = Requirement.read(role,rows["member"],lots)
    maximum = _microns(rows["max_spacing_mm"])/1000
    end_limit = _microns(rows["max_end_mm"])/1000
    coordinates = rows["centres_mm"]
    if not isinstance(coordinates,list) or not 1<=len(coordinates)<=256:
        raise ValueError(f"{role}: specify one to 256 centre positions")
    centres = [_microns(v)/1000 for v in coordinates]
    gaps = [v-u for u,v in pairwise(centres)]
    end = [centres[0],span-centres[-1]]
    if min(end)<need.width/2-1.e-9 or any(v<need.width-1.e-9 for v in gaps):
        raise ValueError(f"{role}: specify ordered, separate positions inside the face")
    if max(end)>end_limit+1.e-9 or max(gaps,default=0)>maximum+1.e-9:
        raise ValueError(f"{role}: centres exceed the supplied spacing or end limits")
    return need,centres,dict(span_mm=span,centres_mm=centres,max_spacing_mm=maximum,max_end_mm=end_limit,
                             measured_max_spacing_mm=max(gaps,default=0),end_distances_mm=end)


def _touch(panels,x,width,height):
    minimum,maximum = x-width/2,x+width/2
    links = []
    for plate,body in panels:
        x0,y0 = [v/1000 for v in plate["start_um"]]
        x1,y1 = [v/1000 for v in plate["finish_um"]]
        if min(x1,maximum)<=max(x0,minimum)+1.e-9 or min(y1,height)<=max(y0,0)+1.e-9:
            continue
        # A stud runs the full face height. Its entire width must miss
        # every through-opening, including the inner face of a round bore.
        for cut in body.voids:
            left,_,right,_ = cut.rect
            if min(right*1000+x0,maximum)>max(left*1000+x0,minimum)+1.e-9:
                raise ValueError(f"{body.id}: the selected stud crosses a panel opening")
        links.append(body.id)
    if not links:
        raise ValueError("Missing panel contact for a temporary stud")
    return links


def _props(system,row,vertical,width,rails,rows,rail_width,outer):
    mode = row.get("kind") if isinstance(row,dict) else None
    common = ("kind","layout","rail_rows","base_offset_mm")
    if mode=="prop" and not vertical:
        _keys(row,*common)
        landing = None
    elif mode=="inclined_prop" and vertical:
        _keys(row,*common,"landing_below_face_mm")
        landing = -_microns(row["landing_below_face_mm"],allow_zero=True)/1000
    else:
        raise ValueError("Choose perpendicular props below the face or inclined props along its sides")
    need,centres,check = _positions(mode,row["layout"],width,system.lots)
    terminal = _microns(row["base_offset_mm"])/1000
    run = terminal-outer
    if run<.001:
        raise ValueError("The base offset must extend beyond the back of the rails")
    picks = row["rail_rows"]
    if (not isinstance(picks,list) or not picks or
            any(type(k) is not int or not 1<=k<=len(rails) for k in picks) or len(set(picks))!=len(picks)):
        raise ValueError("Select distinct rail row numbers, starting at one")
    if mode=="inclined_prop" and len(picks)!=1:
        raise ValueError("Select one rail level per inclined set")
    u,v,n = system.axes
    for index in sorted(picks):
        y = rows[index-1]
        end_y = y if landing is None else landing
        drop = y-end_y
        cut = need.depth*hypot(run,drop)/run
        if cut>rail_width+1.e-9:
            raise ValueError("The prop end projects outside the supplied rail face")
        for x in centres:
            start,finish = (x,y,outer),(x,end_y,terminal)
            contact = [rails[index-1]]
            if not drop:
                system.add(need,start,finish,(x-need.width/2,y-need.depth/2,outer),
                           (need.width,need.depth,run),contacts=contact)
            else:
                # Parallel vertical end planes. The projection at each end
                # widens while the true section stays constant along the span.
                corner = (x+need.width/2,end_y-cut/2,outer)
                profile = [(0,drop),(run,0),(run,cut),(0,drop+cut)]
                system.add(need,start,finish,corner,(run,drop+cut,need.width),contacts=contact,
                           axes=(n,v,neg(u)),profile=profile)
    return dict(check,kind=mode,rail_rows=sorted(picks),rail_offset_mm=outer,
                base_offset_mm=terminal,landing_v_mm=landing)


def _generate(system,face,panels,row):
    vertical = face["face"] in ("x+","x-","y+","y-")
    # Keep world vertical explicit. No conversion from sloped formwork or
    # from a member whose author chose another axis for its vertical.
    up = system.axes[1][2] if vertical else -system.axes[2][2]
    if (not vertical and face["face"]!="z-") or abs(up-1)>1.e-12:
        raise ValueError("Choose an upright side or a horizontal underside in the world frame")
    w,h = face["width_mm"],face["height_mm"]
    stud,xs,s1 = _positions("stud",row["studs"],w,system.lots)
    rail,ys,s2 = _positions("rail",row["rails"],h,system.lots)
    depth = panels[0][1].size[2]*1000
    studs = []
    for x in xs:
        contacts = _touch(panels,x,stud.width,h)
        p = depth+stud.depth/2
        part = system.add(stud,(x,0,p),(x,h,p),(x-stud.width/2,0,depth),
                          (stud.width,h,stud.depth),contacts=contacts)
        studs.append(part)
    depth += stud.depth
    rails = []
    for y in ys:
        p = depth+rail.depth/2
        part = system.add(rail,(0,y,p),(w,y,p),(0,y-rail.width/2,depth),(w,rail.width,rail.depth),contacts=studs)
        rails.append(part)
    s3 = _props(system,row["props"],vertical,w,rails,ys,rail.width,depth+rail.depth)
    return dict(system.summary(),face=face["face"],panel_group=face["id"],studs=s1,rails=s2,props=s3)


def prepare(source,forms,specification):
    _keys(specification,"form_model_sha256","source","revision","created_at","author","systems","inventory")
    lots = inventory(specification["inventory"])
    options = specification["systems"]
    if not isinstance(options,list) or not 1<=len(options)<=64:
        raise ValueError("Select one to 64 temporary support systems")
    files = formwork_files(source,forms)
    model = import_ifc(files["model.ifc"])
    if model["source_sha256"]!=specification["form_model_sha256"]:
        raise ValueError("The support study requires a different formwork model digest")
    report = json.loads(files["formwork.json"])
    groups = {g["id"]:g for g in model["assemblies"]}
    products = {p["id"]:p for p in model["elements"]}
    faces = {(v["host"],v["face"]):v for v in report["faces"]}
    systems = {}
    for row in options:
        _keys(row,"id","host","face","source","studs","rails","props")
        key = _text(row["id"])
        face = faces.pop((_text(row["host"]),_text(row["face"])),None)
        if face is None or key in systems:
            raise ValueError("Supply a distinct system ID and an unused face from the form study")
        systems[key] = (face,row)
    parts,arrangements = [],[]
    for key,(face,row) in sorted(systems.items()):
        reference = groups[face["id"]]
        system = System(model,parts,lots,row,products[face["host"]],reference["origin"],reference["axes"],
                        "Temporary form supports")
        panels = [(entry,solid(products[entry["id"]])) for entry in report["panels"]
                  if entry["host"]==face["host"] and entry["face"]==face["face"]]
        arrangements.append(_generate(system,face,panels,row))
    supply = attach_stock(model,parts,lots)
    return model,dict(kind="supports",parts=parts,systems=arrangements,form_summary=report["summary"],
                      form_model_sha256=model["source_sha256"],form_specification_sha256=_hash(forms),
                      source_sha256=report["source_sha256"],**supply)
