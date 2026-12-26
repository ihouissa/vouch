"""Rectangular host faces and temporary contact panels. Geometric study only."""
from dataclasses import dataclass
from itertools import pairwise
from math import fsum,isclose,pi

from ._exchange_geometry import solid,transform
from ._ifc_civil import _property
from ._stock_common import _hash,_keys,_microns,_text

# Signed 1-based local directions for the face width, height and outward normal.
_DIRECTIONS = {"x-":(-2,3,-1),"x+":(2,3,1),"y-":(1,3,-2),"y+":(-1,3,2),
               "z-":(1,-2,-3),"z+":(1,2,3)}
_SCALE = 1_000_000
LIMIT = 1000


def _axis(vector,sign):
    return tuple(-x if sign<0 else x for x in vector[abs(sign)-1])


def _position(origin,axes,x,y):
    return transform(origin,axes,(x/_SCALE,y/_SCALE,0.))


@dataclass
class Panel:
    width: int
    height: int
    thickness: int
    edge: int
    material: str
    turn: bool
    source: str

    @classmethod
    def read(cls,row):
        _keys(row,"max_width_mm","max_height_mm","thickness_mm","opening_margin_mm","material","source",
              "allow_quarter_turn")
        dims = [_microns(row[k]) for k in ("max_width_mm","max_height_mm","thickness_mm","opening_margin_mm")]
        turn = row["allow_quarter_turn"]
        if type(turn) is not bool:
            raise ValueError("Specify true or false for panel rotation")
        return cls(*dims,_text(row["material"]),turn,_text(row["source"]))


def _joints(span,left,right,limit,blocked,edge):
    """An integer micrometre grid. Keep splices out of the supplied opening margins."""
    if limit<=max(left,right):
        raise ValueError("The maximum panel dimension does not cover a corner extension")
    if any(x<edge or span-y<edge for x,y in blocked):
        raise ValueError("Insufficient panel margin around an opening")
    intervals = []
    for x,y in sorted((a-edge,b+edge) for a,b in blocked):
        if intervals and x<intervals[-1][1]:
            x,y = intervals[-1][0],max(y,intervals.pop()[1])
        intervals.append((x,y))
    end = span+right
    result = [-left]
    while end-result[-1]>limit:
        previous = result[-1]
        count = (end-previous+limit-1)//limit
        if len(result)+count-1>LIMIT:
            raise ValueError("Select a layout with at most 1,000 panels")
        far = min(previous+limit,span-1)
        goal = min(far,max(1,previous+round((end-previous)/count)))
        for a,b in intervals:
            if a<goal<b:
                goal = b if b<=far else a
                break
        if goal<=max(previous,0) or goal>=span:
            raise ValueError("No panel seam fits the opening margins and maximum dimension")
        result.append(goal)
    return [*result,end]


def _face(host,name,faces,settings):
    u,v,n = _DIRECTIONS[name]
    axes = tuple(_axis(host.axes,t) for t in (u,v,n))
    # X panels stop flush. Y panels cover selected X ends. Z panels cover
    # all selected ends. This puts each corner volume in exactly one panel.
    point = [0.]*3
    point[abs(n)-1] = host.size[abs(n)-1] if n>0 else 0.
    def run(t):
        i = abs(t)-1
        if t<0:
            point[i] = host.size[i]
        def pad(side):
            return settings.thickness if abs(t)<abs(n) and "xyz"[i]+side in faces else 0
        sides = "-+" if t>0 else "+-"
        return (_microns(host.size[i]*1000),*(pad(side) for side in sides))
    width,height = run(u),run(v)
    origin = transform(host.origin,host.axes,point)
    return dict(host=host.id,face=name,axes=axes,origin=origin,width=width,height=height)


def _holes(host,face):
    if face["face"][0]!="z":
        return []
    holes = []
    for hole in host.voids:
        x,y,a,b = hole.rect
        if face["face"]=="z-":
            y,b = host.size[1]-b,host.size[1]-y
        holes.append((hole,tuple(_microns(s*1000) for s in (x,y,a,b))))
    return holes


def _shape(hole):
    return {"cylinder":True} if hole.centre is not None else {}


def _sources(host,source):
    return [source,dict(kind="host",element=host.id,ifc_guid=host.element["ifc_guid"])]


def panels(host,name,faces,settings):
    spec = _face(host,name,faces,settings)
    holes = _holes(host,spec)
    width,height = spec["width"],spec["height"]
    xs = _joints(*width,settings.width,[(x,u) for _,(x,y,u,v) in holes],settings.edge)
    ys = _joints(*height,settings.height,[(y,v) for _,(x,y,u,v) in holes],settings.edge)
    if (len(xs)-1)*(len(ys)-1)>LIMIT:
        raise ValueError("Select a layout with at most 1,000 panels")
    face_id = "FW-"+_hash([host.element["ifc_guid"],name])[:16]
    board = []
    for i,(y,v) in enumerate(pairwise(ys),1):
        for j,(x,u) in enumerate(pairwise(xs),1):
            uid = f"{face_id}-R{i:03d}C{j:03d}"
            shape = []
            removed = 0.
            for hole,(a,b,c,d) in holes:
                if x<a<c<u and y<b<d<v:
                    shape.append(dict(id=uid+"-"+_hash(hole.id)[:12],origin=[(a-x)/_SCALE,(b-y)/_SCALE],
                                      size=[(c-a)/_SCALE,(d-b)/_SCALE],sources=[hole.id],**_shape(hole)))
                    removed += hole.area
            contact = (min(u,width[0])-max(0,x))*(min(v,height[0])-max(0,y))/_SCALE**2-removed
            if contact<=0:
                raise ValueError("The trial produced an empty contact surface")
            cell = dict(host=host.id,face=name,row=i,column=j,start_um=[x,y],finish_um=[u,v],contact_m2=contact)
            fields = dict(Host=_property(host.id),Face=_property(name),Row=dict(type="integer",value=i),
                          Column=dict(type="integer",value=j),Role=_property("Temporary contact panel"))
            dimensions = [(u-x)/_SCALE,(v-y)/_SCALE,settings.thickness/_SCALE]
            net = dimensions[0]*dimensions[1]-removed
            qty = {k:dict(type="area_m2",value=q) for k,q in (("ContactArea",contact),("BoardArea",net))}
            item = dict(id=uid,type="plate",material=settings.material,storey=host.element["storey"],
                        origin=_position(spec["origin"],spec["axes"],x,y),axes=spec["axes"],size=dimensions,
                        parent=host.id,property_sets={"Study_FormPanel":fields},quantity_sets={"Study_FormAreas":qty},
                        sources=_sources(host,settings.source))
            if shape:
                item["openings"] = shape
            if not isclose(solid(item).area,net,rel_tol=1.e-11,abs_tol=1.e-12):
                raise ValueError("Cut geometry does not agree with the panel area")
            board.append((item,dict(cell,id=uid,board_m2=net,holes=len(shape))))
    coverage = fsum(row["contact_m2"] for _,row in board)
    expected = width[0]*height[0]/_SCALE**2-fsum(hole.area for hole,_ in holes)
    if not isclose(coverage,expected,rel_tol=1.e-12,abs_tol=1.e-12) or sum(row["holes"] for _,row in board)!=len(holes):
        raise ValueError("The generated panels do not cover each opening and face exactly once")
    face = dict(id=face_id,host=host.id,face=name,columns=len(xs)-1,rows=len(ys)-1,panels=len(board),holes=len(holes),
                width_mm=width[0]/1000,height_mm=height[0]/1000,contact_m2=coverage,
                board_m2=fsum(row["board_m2"] for _,row in board),u_mm=[x/1000 for x in xs],v_mm=[y/1000 for y in ys])
    group = dict(id=face_id,name=f"Temporary face {name}",members=[item["id"] for item,_ in board],
                 origin=spec["origin"],axes=spec["axes"],source=settings.source,assembly_place="SITE",
                 predefined_type="USERDEFINED",object_type="Temporary panel group")
    return board,group,face


def _former(host,opening,entry):
    if opening.item.get("filling"):
        raise ValueError(f"{opening.id}: the opening already has a fill")
    key = "FR-"+_hash([host.element["ifc_guid"],opening.id])[:16]
    source = _text(entry["source"])
    material = _text(entry["material"])
    x,y,u,v = opening.rect
    a,b,d = u-x,v-y,host.size[2]
    origin = transform(host.origin,host.axes,(x,y,0.))
    contact = (pi*a if opening.centre else 2*(a+b))*d
    fields = dict(Host=_property(host.id),Opening=_property(opening.id),Role=_property("Temporary void former"))
    qty = {"ContactArea":dict(type="area_m2",value=contact)}
    item = dict(id=key,type="void_former",material=material,origin=origin,axes=host.axes,
                size=[a,b,d],parent=host.id,storey=host.element["storey"],sources=_sources(host,source),
                property_sets={"Study_Former":fields},quantity_sets={"Study_FormAreas":qty},**_shape(opening))
    opening.item["filling"] = key
    return item,dict(id=key,host=host.id,opening=opening.id,shape="circle" if opening.centre else "rectangle",
                     width_m=a,height_m=b,depth_m=d,contact_m2=contact,volume_m3=solid(item).volume)


def _selection(rows,bodies):
    if not isinstance(rows,list) or not 1<=len(rows)<=256:
        raise ValueError("Supply one to 256 form hosts")
    chosen = {}
    for row in rows:
        _keys(row,"id","faces","formers")
        key = _text(row["id"])
        if key not in bodies or key in chosen:
            raise ValueError(f"{key}: unknown or repeated form host")
        host = bodies[key]
        if (host.shape!="rectangle" or host.extrusion_axis!=(0.,0.,1.) or
                host.element["type"] not in ("slab","floor","footing","beam","deck","column","wall")):
            raise ValueError(f"{key}: choose an explicit rectangular footing, slab, beam, column or wall")
        faces = row["faces"]
        if (not isinstance(faces,list) or not faces or not all(isinstance(name,str) and name in _DIRECTIONS
                for name in faces) or len(faces)!=len(set(faces))):
            raise ValueError(f"{key}: select unique local faces from x-, x+, y-, y+, z-, z+")
        through = {hole.id:hole for hole in host.voids}
        for hole in host.voids:
            x,y,u,v = hole.rect
            if hole.faceted or min(x,y,host.size[0]-u,host.size[1]-v)<1.e-6:
                raise ValueError("Use only strictly interior rectangular or circular through-openings")
        formers = row["formers"]
        if not isinstance(formers,list) or len(formers)>len(through):
            raise ValueError("Supply at most one temporary former per through-opening")
        inserts = {}
        for entry in formers:
            _keys(entry,"opening","source","material")
            name = _text(entry["opening"])
            if name in inserts or name not in through:
                raise ValueError(f"{key}: unknown or repeated through-opening")
            inserts[name] = through[name],entry
        chosen[key] = set(faces),inserts
    return chosen


def arrange(model,spec):
    """Add nominal panels to a fresh IFC import. Leave the source file unchanged."""
    _keys(spec,"source_sha256","source","revision","created_at","author","panel","hosts","stock","gap_mm","edge_margin_mm")
    if spec["source_sha256"]!=model["source_sha256"]:
        raise ValueError("The selected formwork study requires a different IFC digest")
    source = _text(spec["source"])
    _text(spec["revision"])
    settings = Panel.read(spec["panel"])
    bodies = {e["id"]:solid(e) for e in model["elements"]}
    choices = _selection(spec["hosts"],bodies)
    faces,parts,inserts,quantities = [],[],[],[]
    groups = model.setdefault("assemblies",[])
    links = model.setdefault("connections",[])
    for key in sorted(choices):
        host = bodies[key]
        selected,voids = choices[key]
        additions = []
        for name in _DIRECTIONS:
            if name not in selected:
                continue
            board,group,face = panels(host,name,selected,settings)
            if len(parts)+len(board)>LIMIT:
                raise ValueError("Select a study with at most 1,000 panels")
            groups.append(group)
            faces.append(face)
            for item,row in board:
                parts.append(row)
                additions.append(item)
        for name in sorted(voids):
            item,shape = _former(host,*voids[name])
            additions.append(item)
            inserts.append(shape)
            if len(inserts)>256:
                raise ValueError("Select a study with at most 256 temporary formers")
        model["elements"].extend(additions)
        links.extend({"id":"contact-"+item["id"],"from":item["id"],"to":key,"source":source} for item in additions)
        edge = host.element.get("quantities",{}).get("slab_edge_form_m2")
        if edge is not None and {"x-","x+","y-","y+"}<=selected:
            measured = fsum(f["contact_m2"] for f in faces if f["host"]==key and f["face"][0]!="z")
            quantities.append(dict(host=key,metric="slab_edge_form_m2",declared=edge,contact=measured,
                                   difference=measured-edge,agrees=isclose(measured,edge,rel_tol=1e-9,abs_tol=1e-9)))
    materials = dict(stock=spec["stock"],gap_mm=spec["gap_mm"],edge_margin_mm=spec["edge_margin_mm"],source=source,
                     parts=[dict(ids=[row["id"] for row in parts],thickness_axis="z",allow_quarter_turn=settings.turn)])
    summary = dict(hosts=len(choices),panel_count=len(parts),former_count=len(inserts),
                   contact_m2=fsum(p["contact_m2"] for p in parts),board_m2=fsum(p["board_m2"] for p in parts),
                   former_contact_m2=fsum(p["contact_m2"] for p in inserts),
                   former_volume_m3=fsum(p["volume_m3"] for p in inserts))
    return dict(layout=materials,faces=faces,panels=parts,formers=inserts,quantity_checks=quantities,summary=summary)
