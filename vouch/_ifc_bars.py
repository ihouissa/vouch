"""Explicit reinforcing bar directrices in IFC4 and IFC4.3."""
from math import isclose

from ._exchange_geometry import dot,number,transform
from ._ifc43 import SCHEMA
from ._ifc_curves import _table
from ._ifc_properties import _scale
from ._step_reader import Entity
from ._step_write import _list,_real,_text

_ROLES = {"ANCHORING","EDGE","LIGATURE","MAIN","PUNCHING","RING","SHEAR","STUD","NOTDEFINED"}


def write_path(f,body,context):
    points,segments = [],[]
    origin,axes,planar = body.ifc_frame
    def put(point):
        delta = tuple(p-q for p,q in zip(point,origin))
        local = tuple(dot(delta,v) for v in axes)
        if planar:
            # Strip sub-picometre noise from the rotation and reuse equal paths.
            local = round(local[0],13),round(local[1],13),0.
        points.append(_list(map(_real,local)))
    put(body.pieces[0].start)
    for part,row in zip(body.pieces,body.element["path"],strict=True):
        i = len(points)
        if part.angle:
            put(row["mid"])
            segments.append(f"IFCARCINDEX(({i},{i+1},{i+2}))")
        else:
            segments.append(f"IFCLINEINDEX(({i},{i+1}))")
        put(part.end)
    tags = ["$"] if f.schema==SCHEMA else []
    table = f.distinct("IFCCARTESIANPOINTLIST3D",_list(points),*tags)
    path = f.distinct("IFCINDEXEDPOLYCURVE",table,_list(segments),".F.")
    disk = f.add("IFCSWEPTDISKSOLID",path,_real(body.radius),"$","$","$")
    shape = f.add("IFCSHAPEREPRESENTATION",context,"'Body'","'AdvancedSweptSolid'",_list([disk]))
    return f.add("IFCPRODUCTDEFINITIONSHAPE","$","$",_list([shape]))


def _bar_fields(spec,schema):
    if not isinstance(spec,dict) or set(spec)-{"grade","role","surface"}:
        raise ValueError("Unexpected reinforcing bar fields")
    role = spec.get("role","NOTDEFINED")
    if not isinstance(role,str) or (role not in _ROLES and not (role=="SPACEBAR" and schema==SCHEMA)):
        raise ValueError("Unknown reinforcing bar role")
    if "surface" in spec and spec["surface"] not in ("PLAIN","TEXTURED"):
        raise ValueError("Unknown reinforcing bar surface")
    if "grade" in spec and (not isinstance(spec["grade"],str) or not spec["grade"].strip() or len(spec["grade"])>255):
        raise ValueError("Expected a short reinforcing steel grade")
    return (_text(spec["grade"]) if "grade" in spec else "$", "."+role+".",
            "."+spec["surface"]+"." if "surface" in spec else "$")


def write_bar(f,body,header,tag):
    grade,role,surface = _bar_fields(body.element.get("ifc_rebar",{}),f.schema)
    if body.shape=="swept_disk":
        diameter,length = _real(2*body.radius),body.length
    else:
        diameter = _real(body.size[0]) if body.shape=="circle" else "$"
        length = body.size[2]
    return f.add("IFCREINFORCINGBAR",*header,tag,grade,diameter,_real(body.area),_real(length),role,surface)


def _segments(curve,points):
    if len(curve.args)!=3 or curve[2] not in (None,".F."):
        raise ValueError("Malformed or self-intersecting IFC bar path")
    parts = curve[1]
    if parts is None:
        if not 2<=len(points)<=64:
            raise ValueError("Expected a short IFC bar path")
        for a,b in zip(points,points[1:]):
            yield dict(kind="line",start=a,end=b)
        return
    if not isinstance(parts,tuple) or not 1<=len(parts)<=63:
        raise ValueError("Invalid count of IFC bar path segments")
    last,total = None,0
    for item in parts:
        if not isinstance(item,Entity) or item.name not in ("IFCARCINDEX","IFCLINEINDEX") or len(item.args)!=1:
            raise ValueError("Unsupported IFC bar segment")
        indices = item[0]
        if (not isinstance(indices,tuple) or not 2<=len(indices)<=64
                or any(type(i) is not int or not 1<=i<=len(points) for i in indices)):
            raise ValueError("Invalid IFC bar segment indices")
        if last is not None and indices[0]!=last:
            raise ValueError("IFC bar segments need a shared endpoint")
        last = indices[-1]
        if item.name=="IFCARCINDEX":
            if len(indices)!=3:
                raise ValueError("A bar bend requires three point indices")
            a,mid,b = [points[i-1] for i in indices]
            total += 1
            yield dict(kind="arc",start=a,mid=mid,end=b)
        else:
            total += len(indices)-1
            for i,j in zip(indices,indices[1:]):
                yield dict(kind="line",start=points[i-1],end=points[j-1])
        if total>63:
            raise ValueError("Too many IFC bar path segments")


def read_path(reader,product,entity,placement,maps):
    if (reader.step.schema=="IFC2X3" or product.name!="IFCREINFORCINGBAR" or maps
            or len(entity.args)!=5 or entity.args[2:]!=(None,None,None)):
        raise ValueError("Expected a full solid disk on an unmapped IFC4 reinforcing bar path")
    curve = reader.record(entity[0],"IFCINDEXEDPOLYCURVE")
    coords = _table(reader,curve[0],3)
    if len(coords)>127:
        raise ValueError("Too many coordinates for an IFC bar")
    points = [list(transform(*placement,p)) for p in coords]
    segments = list(_segments(curve,points))
    return dict(diameter_m=number(entity[1])*2*reader.factor,path=segments)


def read_bar(reader,entity,body):
    if len(entity.args)!=14:
        raise ValueError("Invalid reinforcing bar field count")
    if body.shape=="swept_disk" or (body.shape=="circle" and reader.step.schema!="IFC2X3"):
        expected = ((2*body.radius,body.area,body.length) if body.shape=="swept_disk"
                    else (body.size[0],body.area,body.size[2]))
        factors = (reader.factor,_scale(reader,"area_m2",None) if entity[10] is not None else 1.,reader.factor)
        for key,target,scale,value in zip(("diameter","area","length"),expected,factors,entity.args[9:12],strict=True):
            if value is not None and not isclose(target,number(value)*scale,abs_tol=1e-12,rel_tol=1e-8):
                raise ValueError(f"Declared reinforcing bar {key} disagrees with its sweep")
        if body.shape=="swept_disk":
            body.element["centreline_length_m"] = body.length
    if reader.step.schema=="IFC2X3":
        return
    settings = {}
    if entity[8] is not None:
        settings["grade"] = entity[8]
    for key,value in zip(("role","surface"),entity.args[12:14]):
        if value is not None and (key!="role" or value!=".NOTDEFINED."):
            if not isinstance(value,str) or not value.startswith(".") or not value.endswith("."):
                raise ValueError("Invalid reinforcing bar enum")
            settings[key] = value[1:-1]
    if settings:
        _bar_fields(settings,reader.step.schema)
        body.element["ifc_rebar"] = settings
