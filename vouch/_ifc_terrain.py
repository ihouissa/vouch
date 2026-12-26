"""Site-contained IFC4.3 terrain and optional surveyed breaklines."""
from copy import deepcopy
import json
from math import dist,isclose

from ._exchange_geometry import IDENTITY,number,transform,vector
from ._ifc43 import SCHEMA
from ._ifc_properties import group_records
from ._step_reader import Entity
from ._step_write import _list,_real,_text
from ._terrain_exchange import VOUCH_GROUPS,Surface,face_flags,surfaces

_CONVENTION = "1=V1-V2 2=V2-V3 4=V3-V1"
_META,_MEASURES = VOUCH_GROUPS


def _indices(row):
    return _list(str(i+1) for i in row)


def _optional(item,name):
    return _text(item[name]) if name in item else "$"


def _sets(surface):
    item = surface.item
    report = surface.tin.report()
    meta = dict(Source=dict(type="text",value=item["source"]),
                PointCount=dict(type="count",value=report["point_count"]),
                TriangleCount=dict(type="count",value=report["triangle_count"]))
    if "vertical_uncertainty_m" in item:
        meta["VerticalUncertainty"] = dict(type="length_m",value=item["vertical_uncertainty_m"])
    if lines:=item.get("breaklines"):
        # IfcShapeRepresentation.Items is an unordered set. Use the native
        # point sequence as a key for the source and name of each line.
        labels = [[row["id"],row["source"],[i+1 for i in row["indices"]]] for row in lines]
        text = json.dumps(labels,ensure_ascii=False,separators=(",",":"))
        meta.update(BreaklineOrder=dict(type="label",value=_CONVENTION),
                    BreaklineLabels=dict(type="text",value=text))
    areas = dict(PlanArea=dict(type="area_m2",value=report["plan_m2"]),
                 SurfaceArea=dict(type="area_m2",value=report["surface_m2"]))
    return dict(property_sets={**item.get("property_sets",{}),_META:meta},
                quantity_sets={**item.get("quantity_sets",{}),_MEASURES:areas})


def write_terrains(f,model,context,site,site_placement):
    records = []
    for key,surface in surfaces(model).items():
        if f.schema!=SCHEMA:
            raise ValueError("Terrain export requires IFC4.3 ADD2")
        item = surface.item
        tags = _list(map(_text,item["point_tags"])) if "point_tags" in item else "$"
        coords = _list(_list(map(_real,p)) for p in surface.vertices())
        table = f.add("IFCCARTESIANPOINTLIST3D",coords,tags)
        lines = item.get("breaklines",[])
        flags = face_flags(surface.faces(),lines)
        net = f.add("IFCTRIANGULATEDIRREGULARNETWORK",table,"$",".F.",
                    _list(map(_indices,surface.faces())),"$",_list(map(str,flags)))
        reps = [f.add("IFCSHAPEREPRESENTATION",context,"'Body'","'Tessellation'",_list([net]))]
        if lines:
            refs = []
            for line in lines:
                indices = "IFCLINEINDEX("+_indices(line["indices"])+")"
                refs.append(f.add("IFCINDEXEDPOLYCURVE",table,_list([indices]),".F."))
            reps.append(f.add("IFCSHAPEREPRESENTATION",context,"'Reference'","'Curve3D'",_list(refs)))
        shape = f.add("IFCPRODUCTDEFINITIONSHAPE","$","$",_list(reps))
        element = f.add("IFCGEOGRAPHICELEMENT",f.guid("terrain",key,item.get("ifc_guid")),"$",_text(key),
                        _optional(item,"description"),_optional(item,"object_type"),f.placement(site_placement),
                        shape,_optional(item,"tag"),".TERRAIN.")
        records.append(element)
        for category,uid,group in group_records(f,_sets(surface),("terrain",key)):
            f.add("IFCRELDEFINESBYPROPERTIES",f.guid(category+"-link",uid),"$","$","$",_list([element]),group)
    if records:
        f.add("IFCRELCONTAINEDINSPATIALSTRUCTURE",f.guid("containment","terrain"),"$","$","$",_list(records),site)


def _require(ok,reason):
    if not ok:
        raise ValueError("Invalid terrain "+reason)


def _index(i,count):
    _require(type(i) is int and 1<=i<=count,"point index")
    return i-1


def _net(reader,body,placement):
    from ._ifc_import import _compose
    _require(len(body[3])==1,"body item count")
    item = reader.record(body[3][0],"IFCTRIANGULATEDIRREGULARNETWORK","IFCTRIANGULATEDFACESET")
    native = item.name=="IFCTRIANGULATEDIRREGULARNETWORK"
    _require(not native or reader.step.schema==SCHEMA,"TIN schema")
    _require(len(item.args)==(6 if native else 5) and item[2]==".F." and item[1] is None,
             "face set. Expected an open network without explicit normals")
    table = reader.record(item[0],"IFCCARTESIANPOINTLIST3D")
    _require(len(table.args)==1 and 3<=len(table[0])<=100000,"coordinate table")
    origin,axes = _compose(reader.context(body[0]),placement)
    _require(dist(axes[2],IDENTITY[2])<=1e-9,"vertical direction")
    points = [list(transform(origin,axes,tuple(x*reader.factor for x in vector(p)))) for p in table[0]]
    count = len(points)
    order = range(count) if item[4] is None else [_index(i,count) for i in item[4]]
    _require(3<=len(order)<=100000 and 1<=len(item[3])<=200000,"mesh size")
    faces = []
    for row in item[3]:
        _require(isinstance(row,tuple) and len(row)==3,"triangle")
        faces.append([order[_index(i,len(order))] for i in row])
    flags = item[5] if native else (0,)*len(faces)
    _require(isinstance(flags,tuple) and len(flags)==len(faces) and
             all(type(v) is int and 0<=v<=7 for v in flags),
             "flags. Voids, hidden triangles and unknown codes need review")
    return item[0],dict(points=points,faces=faces),list(flags)


def _field(group,name,kind):
    field = group.get(name)
    _require(isinstance(field,dict) and field["type"]==kind,name+" type")
    return field["value"]


def _read_lines(reader,ref,table,meta,count):
    _require(ref is not None and _field(meta,"BreaklineOrder","label")==_CONVENTION,
             "breaklines. Confirm the edge convention and linked references")
    labels = json.loads(_field(meta,"BreaklineLabels","text"))
    _require(isinstance(labels,list) and 1<=len(labels)<=1000 and len(labels)==len(ref[3]),
             "breakline label count")
    paths = set()
    for ptr in ref[3]:
        curve = reader.record(ptr,"IFCINDEXEDPOLYCURVE")
        _require(len(curve.args)==3 and curve[0]==table and curve[2] in (None,".F.")
                 and len(curve[1])==1,"breakline reference")
        item = curve[1][0]
        _require(isinstance(item,Entity) and item.name=="IFCLINEINDEX" and len(item.args)==1,
                 "breakline sequence")
        path = tuple(_index(i,count) for i in item[0])
        _require(path not in paths and len(path)>=2,"duplicate or short breakline")
        paths.add(path)
    result = []
    for row in labels:
        _require(isinstance(row,list) and len(row)==3 and isinstance(row[2],list),"breakline label")
        key,source,ids = row
        path = tuple(_index(i,count) for i in ids)
        _require(path in paths,"breakline identity")
        paths.remove(path)
        result.append(dict(id=key,source=source,indices=list(path)))
    return result


def _groups(reader,ref):
    # Stop if a property group lost unsupported fields in the generic reader.
    sets = deepcopy(reader.named_sets.get(ref,{}))
    known = {k:fields for groups in sets.values() for k,fields in groups.items()}
    raw = reader.properties[ref]
    _require(known.keys()==raw.keys() and all(known[k].keys()==raw[k].keys() for k in raw),
             "unsupported property assignments")
    meta = sets.get("property_sets",{}).pop(_META,{})
    areas = sets.get("quantity_sets",{}).pop(_MEASURES,{})
    _require(not meta.keys()-{"Source","PointCount","TriangleCount","VerticalUncertainty",
                              "BreaklineLabels","BreaklineOrder"},"source fields")
    _require(not areas or set(areas)=={"PlanArea","SurfaceArea"},"area fields")
    return {kind:groups for kind,groups in sets.items() if groups},meta,areas


def read_terrain(reader,ref,e):
    _require(len(e.args)==9 and e[8]==".TERRAIN.","geographic element")
    _require(ref in reader.containers and reader.record(reader.containers[ref]).name=="IFCSITE"
             and reader.parents.get(reader.containers[ref])==reader.project_ref,
             "site containment")
    _require(not (reader.voided[ref] or ref in reader.type_assignments or reader.materials[ref]
             or ref in reader.sections or reader.classes[ref] or ref in reader.unsupported_materials),
             "linked data")
    shape = reader.record(e[6],"IFCPRODUCTDEFINITIONSHAPE")
    items = [reader.record(r,"IFCSHAPEREPRESENTATION") for r in shape[2]]
    reps = {(rep[1],rep[2]):rep for rep in items}
    body = reps.get(("Body","Tessellation"))
    reference = reps.get(("Reference","Curve3D"))
    _require(body is not None and len(reps)==len(items)==1+int(reference is not None),
             "body or breakline representation")
    _require(reference is None or reference[0]==body[0],"reference context")
    table,data,flags = _net(reader,body,reader.placement(e[5]))
    groups,meta,areas = _groups(reader,ref)
    source = _field(meta,"Source","text") if meta else f"IFC #{ref.id} ({reader.digest})"
    item = dict(id=e[2] or e[0],source=source,ifc_source=reader._source(ref),**data,**groups)
    for k,i in (("description",3),("object_type",4),("tag",7)):
        if e[i] is not None:
            item[k] = e[i]
    for row in reader.spatial.get("ifc_point_tags",[]):
        if row["record"]==table.id:
            item["point_tags"] = list(row["tags"])
    if "VerticalUncertainty" in meta:
        item["vertical_uncertainty_m"] = _field(meta,"VerticalUncertainty","length_m")
    if reference is not None or any(flags) or meta.keys() & {"BreaklineOrder","BreaklineLabels"}:
        lines = _read_lines(reader,reference,table,meta,len(item["points"]))
        _require(flags==face_flags(item["faces"],lines),"breakline flags versus reference curves")
        item["breaklines"] = lines
    surface = Surface(item)
    if meta:
        _require(_field(meta,"PointCount","count")==len(item["points"]) and
                 _field(meta,"TriangleCount","count")==surface.face_count,"declared triangle or point count")
    if areas:
        report = surface.tin.report()
        for name,metric in (("PlanArea","plan_m2"),("SurfaceArea","surface_m2")):
            value = number(_field(areas,name,"area_m2"))
            _require(isclose(value,report[metric],rel_tol=1e-9,abs_tol=1e-7),"declared "+name)
    item["ifc_guid"] = reader._reserve_guid(e[0])
    return item
