"""Straight bridge stays with a known chord and no assumed cable diameter."""
from copy import deepcopy
from math import dist,isclose

from ._bim import _fields,_label
from ._exchange_geometry import IDENTITY,number,transform,vector
from ._ifc43 import SCHEMA
from ._ifc_curves import axis_endpoints
from ._ifc_facilities import relative
from ._step_write import _list,_real,_text

_ALLOWED = ("id","type","start_m","end_m","parent","facility","sources","length_m",
            "ifc_guid","ifc_source","source_model","source_id")


def axis_members(model,parts=None):
    """Return checked members keyed by ID. A line has no solid quantities."""
    records = model.get("axis_members",[])
    if not isinstance(records,list) or len(records)>10000:
        raise ValueError("Expected a list of up to 10000 stay axes")
    if not records:
        return {}
    if parts is None:
        from ._ifc_facilities import facilities
        parts = facilities(model)
    ids = {e["id"] for e in model["elements"]}
    openings = {o["id"] for e in model["elements"] for o in e.get("openings",[])}
    result = {}
    for item in records:
        _fields(item,_ALLOWED,"axis member")
        key = _label(item.get("id"),"axis ID")
        if key in result or key in ids or key in openings or key in parts:
            raise ValueError("Duplicate stay axis ID")
        if item.get("type")!="stay_cable":
            raise ValueError("Only straight stay cable axes are supported")
        owner = _label(item.get("facility"),"axis facility")
        if owner not in parts or not parts[owner]["kind"].startswith("bridge"):
            raise ValueError(f"{key} requires a bridge or bridge part")
        if "parent" in item and _label(item["parent"],"axis parent") not in ids:
            raise ValueError(f"{key} has an unknown parent")
        if not isinstance(item.get("sources",[]),list):
            raise ValueError("Stay sources must be a list")
        a,b = (vector(item.get(k)) for k in ("start_m","end_m"))
        length = dist(a,b)
        if not 1e-6<=length<=1e6 or max(map(abs,(*a,*b)))>1e8:
            raise ValueError(f"{key} has invalid stay endpoints")
        if "length_m" in item and not isclose(number(item["length_m"]),length,abs_tol=1e-8,rel_tol=1e-10):
            raise ValueError(f"{key} chord length disagrees with its endpoints")
        result[key] = dict(item,start_m=list(a),end_m=list(b),length_m=length)
    return result


def write_stays(f,model,context,tree,civil):
    from ._ifc import _trace
    for key,item in axis_members(model).items():
        if f.schema!=SCHEMA:
            raise ValueError("Stay axes require IFC4.3 ADD2")
        _,base,owner = tree[item["facility"]]
        point,axes = relative(owner,item["start_m"],IDENTITY)
        placement = f.placement(base,point,axes)
        delta = tuple(b-a for a,b in zip(item["start_m"],item["end_m"]))
        line = f.distinct("IFCPOLYLINE",_list([f.point((0.,0.,0.)),f.point(delta)]))
        rep = f.add("IFCSHAPEREPRESENTATION",context,"'Axis'","'Curve3D'",_list([line]))
        shape = f.add("IFCPRODUCTDEFINITIONSHAPE","$","$",_list([rep]))
        product = f.add("IFCMEMBER",f.guid("element",key,item.get("ifc_guid")),"$",_text(key),"$",
                        "'stay_cable'",placement,shape,_text(key),".STAY_CABLE.")
        civil[item["facility"]].append(product)
        _trace(f,item,product)
        length = f.add("IFCQUANTITYLENGTH","'ChordLength'","$","$",_real(item["length_m"]),"$")
        group = f.add("IFCELEMENTQUANTITY",f.guid("axis",key),"$","'Vouch_Axis'","$","$",_list([length]))
        f.add("IFCRELDEFINESBYPROPERTIES",f.guid("axis-link",key),"$","$","$",_list([product]),group)


def read_stay(reader,ref,item):
    if reader.step.schema!=SCHEMA or item.name!="IFCMEMBER" or item[8]!=".STAY_CABLE.":
        return None
    shape = reader.record(item[6],"IFCPRODUCTDEFINITIONSHAPE")
    reps = [reader.record(r,"IFCSHAPEREPRESENTATION") for r in shape[2]]
    if any(r[1]=="Body" for r in reps):
        return None
    if (len(reps)!=1 or reps[0][1]!="Axis" or reps[0][2]!="Curve3D" or len(reps[0][3])!=1
            or reader.voided[ref] or ref in reader.type_assignments or reader.materials[ref]
            or ref in reader.unsupported_materials or ref in reader.sections or reader.named_sets.get(ref)):
        raise ValueError("Unsupported stay axis representation or linked data")
    from ._ifc_import import _from_json
    context = reader.context(reps[0][0])
    placement = reader.placement(item[5])
    local = axis_endpoints(reader,reps[0][3][0])
    a,b = [list(transform(*context,transform(*placement,p))) for p in local]
    source = reader._source(ref)
    element = dict(id=reader._identity(ref),type="stay_cable",start_m=a,end_m=b,
                   length_m=dist(a,b),ifc_guid=reader._reserve_guid(item[0]),ifc_source=source,
                   sources=[source],**reader.object_space(ref,item))
    props = reader.properties[ref]
    if "Vouch_Axis" in props:
        declared = number(props["Vouch_Axis"].get("ChordLength"))*reader.factor
        if not isclose(declared,element["length_m"],abs_tol=1e-8,rel_tol=1e-10):
            raise ValueError("IFC stay chord length disagrees with its axis")
    if trace:=props.get("Vouch_Trace"):
        if trace.get("SemanticType")!="stay_cable":
            raise ValueError("IFC stay conflicts with its trace")
        for key in ("parent","sources"):
            if key in trace:
                element[key] = _from_json(trace[key])
    return element


def merge_stays(result,model,name,origin,axes,unique):
    for item in axis_members(model).values():
        unique(item)
        entry = deepcopy(item)
        for key in ("id","facility","parent"):
            if key in item:
                entry[key] = name+"::"+item[key]
        for key in ("start_m","end_m"):
            entry[key] = list(transform(origin,axes,item[key]))
        entry.update(source_model=name,source_id=item["id"])
        result.setdefault("axis_members",[]).append(entry)


def compare_stays(before,after,tolerance):
    def state(model):
        return {k:{n:e[n] for n in ("type","facility","parent","start_m","end_m","ifc_guid") if n in e}
                for k,e in axis_members(model).items()}
    a,b = state(before),state(after)
    for key in a.keys() & b.keys():
        for point in ("start_m","end_m"):
            if dist(a[key][point],b[key][point])<=tolerance:
                b[key][point] = a[key][point]
    return a,b
