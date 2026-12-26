"""Model-space DXF plan intake. Explicit units, horizontal curves, local block references."""
from collections import Counter, defaultdict
from hashlib import sha256
from math import dist, radians
import re

from ._dxf import section_records
from ._dxf_blocks import Library
from ._dxf_measure import bounds, circular, polyline
from ._exchange_geometry import number

_COMMON = {5,8,39,67,210,220,230,410}
_FIELDS = {
    "BLOCK":{1,2,3,10,20,30,70},"ENDBLK":set(),
    "INSERT":{2,10,20,30,41,42,43,44,45,50,66,70,71,360},
    "CIRCLE":{10,20,30,40},"ARC":{10,20,30,40,50,51},"POINT":{10,20,30},
    "LINE":{10,20,30,11,21,31},"TEXT":{1,7,10,20,30,11,21,31,40,50,72,73},
    "LWPOLYLINE":{38,43,70,90},"POLYLINE":{10,20,30,40,41,66,70},
    "VERTEX":{10,20,30,40,41,42,70},"SEQEND":set(),
}
_NUMERIC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")


def _real(value):
    if not isinstance(value,str) or not _NUMERIC.fullmatch(value):
        raise ValueError("Expected a DXF number")
    return number(float(value))


def _integer(value):
    if not isinstance(value,str) or not re.fullmatch(r"[+-]?[0-9]{1,10}",value):
        raise ValueError("Expected a DXF integer")
    return int(value)


def _get(values,key,unit=1.,default=None):
    if key not in values:
        if default is None:
            raise ValueError(f"Missing DXF group {key}")
        return default
    value = number(_real(values[key])*unit)
    if abs(value)>1e8:
        raise ValueError("DXF value outside the supported range")
    return value


def _point(values,unit,index=0):
    return [_get(values,10+index,unit),_get(values,20+index,unit),_get(values,30+index,unit,0.)]


def _fields(kind,fields,handles):
    if kind not in _FIELDS:
        raise ValueError(f"Unsupported DXF plan entity {kind}")
    keys = _FIELDS[kind] | _COMMON
    data = {}
    for k,value in fields:
        if k in keys:
            if k in data:
                raise ValueError(f"Repeated DXF group {k} in {kind}")
            data[k] = value
    if kind not in ("BLOCK","ENDBLK") and (
            _integer(data.get(67,"0"))!=0 or data.get(410,"Model").lower()!="model"):
        raise ValueError("Paper space is not plan geometry")
    if any(k in data for k in (210,220,230)):
        if [_get(data,k,default=0.) for k in (210,220,230)]!=[0.,0.,1.]:
            raise ValueError("Unsupported DXF extrusion direction")
    if _get(data,39,default=0.):
        raise ValueError("Unexpected thickness on a plan entity")
    if 5 in data:
        key = data[5].upper()
        if not re.fullmatch("[0-9A-F]{1,16}",key) or int(key,16)==0:
            raise ValueError("Invalid DXF entity handle")
        key = key.lstrip("0")
        if key in handles:
            raise ValueError("Duplicate DXF entity handle")
        handles.add(key)
        data[5] = key
    return data


def _widths(data):
    if any(_get(data,k,default=0.) for k in (40,41,43)):
        raise ValueError("Nonzero polyline width requires face interpretation")


def _flags(data,allow):
    flag = _integer(data.get(70,"0"))
    if flag<0 or flag&~allow:
        raise ValueError("Unsupported mesh, spline or fitted polyline flag")
    return flag


def _lwpolyline(data,fields,unit,budget):
    flag = _flags(data,129)
    _widths(data)
    count = _integer(data.get(90))
    if not 2<=count<=8192:
        raise ValueError("Invalid declared DXF vertex count")
    z = _get(data,38,unit,0.)
    vertices = []
    for key,value in fields:
        if key not in (10,20,30,40,41,42,91):
            continue
        if key==10:
            vertices.append({})
        if key==30 or not vertices or key in vertices[-1]:
            raise ValueError("Invalid LWPOLYLINE vertex groups")
        vertices[-1][key] = value
    if count!=len(vertices):
        raise ValueError("LWPOLYLINE vertex count mismatch")
    points,bulges = [],[]
    for row in vertices:
        _widths(row)
        points.append([_get(row,10,unit),_get(row,20,unit),z])
        bulges.append(_get(row,42,default=0.))
    return dict(polyline(points,bulges,bool(flag&1),budget),z_explicit=38 in data)


def _polyline(data,children,unit,budget,handles):
    flag = _flags(data,137)
    spatial = bool(flag&8)
    if (_integer(data.get(66,"1"))!=1 or _get(data,10,default=0.) or _get(data,20,default=0.)):
        raise ValueError("Invalid POLYLINE dummy point or sequence")
    _widths(data)
    z = _get(data,30,unit,0.)
    if spatial and z:
        raise ValueError("Unexpected POLYLINE elevation for spatial vertices")
    explicit = spatial or 30 in data
    points,bulges,lines = [],[],[]
    for line,kind,fields in children:
        row = _fields(kind,fields,handles)
        if kind=="SEQEND":
            break
        _widths(row)
        if bool(_flags(row,32)&32)!=spatial:
            raise ValueError("Inconsistent POLYLINE and VERTEX flags")
        p = _point(row,unit)
        bulge = _get(row,42,default=0.)
        if spatial:
            explicit &= 30 in row
            if bulge:
                raise ValueError("Spatial polyline vertices cannot use bulges")
        else:
            if p[2] not in (0.,z):
                raise ValueError("Inconsistent 2D POLYLINE elevation")
            p[2] = z
        points.append(p)
        bulges.append(bulge)
        lines.append(line)
    return dict(polyline(points,bulges,bool(flag&1),budget),z_explicit=explicit,vertex_lines=lines)


def _primitive(kind,data,unit):
    p = _point(data,unit)
    if kind in ("CIRCLE","ARC"):
        angles = tuple(radians(_get(data,k)) for k in (50,51)) if kind=="ARC" else None
        return dict(circular(p,_get(data,40,unit),angles),z_explicit=30 in data)
    if kind=="LINE":
        q = _point(data,unit,1)
        length = dist(p,q)
        if length<1e-8:
            raise ValueError("DXF line needs distinct endpoints")
        return dict(points=[p,q],z_explicit=30 in data and 31 in data,closed=False,length_m=length,
                    bounds_m=bounds([p,q]),elevation_m=p[2] if p[2]==q[2] else None)
    result = dict(points=[p],z_explicit=30 in data,bounds_m=[p,p],elevation_m=p[2])
    if kind=="TEXT":
        label = data.get(1)
        height = _get(data,40,unit)
        if not label or not label.isprintable() or height<=0.:
            raise ValueError("Invalid plan text or text height")
        h,v = _integer(data.get(72,"0")),_integer(data.get(73,"0"))
        if h not in range(6) or v not in range(4):
            raise ValueError("Invalid text justification")
        result.update(text=label,height_m=height,rotation_deg=_get(data,50,default=0.),justification=[h,v])
        if h or v:
            alignment = _point(data,unit,1)
            result.update(alignment_m=alignment,z_explicit=result["z_explicit"] and 31 in data)
    return result


def _block_name(values):
    name = values.get(2)
    if not name or not name.isprintable() or len(name)>255:
        raise ValueError("Invalid DXF block name")
    if 3 in values and values[3].casefold()!=name.casefold():
        raise ValueError("Conflicting DXF block names")
    return name


def _definition(line,values,unit):
    name = _block_name(values)
    flags = _integer(values.get(70,"0"))
    reason = None
    if flags & 124 or values.get(1):
        reason = "External DXF block references are not read"
    elif flags or name.startswith("*"):
        reason = "Anonymous, reserved and attributed DXF blocks are not supported"
    elif _integer(values.get(67,"0")) or values.get(410,"Model").lower()!="model":
        reason = "Paper space is not plan geometry"
    return dict(line=line,block=name,reason=reason,base_m=_point(values,unit),
                z_explicit=30 in values,records=[])


def _insert(values,unit):
    if _integer(values.get(66,"0")):
        raise ValueError("DXF INSERT attributes are not supported")
    if 360 in values:
        raise ValueError("DXF INSERT extension dictionaries may contain clipping or dynamic data")
    scale = [_get(values,k,default=1.) for k in (41,42,43)]
    if min(map(abs,scale))<1e-12:
        raise ValueError("Invalid DXF INSERT scale")
    columns,rows = (_integer(values.get(k,"1")) for k in (70,71))
    if not 1<=columns<=32767 or not 1<=rows<=32767:
        raise ValueError("Invalid DXF block array counts")
    dx,dy = (_get(values,k,unit,0.) for k in (44,45))
    if (columns>1 and not dx) or (rows>1 and not dy):
        raise ValueError("Coincident DXF block array cells need distinct spacing")
    return dict(block=_block_name(values),point_m=_point(values,unit),scale=scale,
                rotation_deg=_get(values,50,default=0.),shape=(rows,columns),spacing_m=(dx,dy),
                z_explicit=30 in values)


def _groups(data,unit_m):
    stream = section_records(data,unit_m,include_blocks=True)
    total = 0
    for section,line,kind,fields,unit in stream:
        children = []
        if kind=="POLYLINE":
            for location,start,name,attrs,_ in stream:
                if location!=section or name not in ("VERTEX","SEQEND") or len(children)>8192:
                    raise ValueError(f"Line {start}: invalid or excessive vertex sequence")
                children.append((start,name,attrs))
                if name=="SEQEND":
                    break
            else:
                raise ValueError(f"Line {line}: incomplete POLYLINE")
        if kind in ("VERTEX","SEQEND"):
            raise ValueError(f"Line {line}: unexpected {kind}")
        total += len(fields)+sum(len(row) for _,_,row in children)
        if total>2_000_000:
            raise ValueError("DXF plan has too many fields")
        yield section,(line,kind,fields,unit,children)


def _compile(row,handles,budget):
    line,kind,fields,unit,children = row
    values = _fields(kind,fields,handles)
    layer = values.get(8,"0")
    if not layer or len(layer)>255 or not layer.isprintable():
        raise ValueError("Invalid DXF layer")
    if kind=="LWPOLYLINE":
        entry = _lwpolyline(values,fields,unit,budget)
    elif kind=="POLYLINE":
        entry = _polyline(values,children,unit,budget,handles)
    elif kind=="INSERT":
        entry = _insert(values,unit)
    else:
        entry = _primitive(kind,values,unit)
    handle = values.get(5)
    return dict(id=handle or f"line-{line}",handle=handle,line=line,type=kind,layer=layer,**entry)


def read_plan_dxf(data,*,unit_m=None,require_z=False,strict=True):
    """Read supported plan entities. Retain original lines, handles, lengths and signed loop areas."""
    if type(require_z) is not bool or type(strict) is not bool:
        raise ValueError("Expected explicit true or false plan options")
    handles,keys = set(),set()
    entities,issues = [],[]
    layers = defaultdict(Counter)
    budget = [1_000_000]
    library = Library(budget)
    unit = block = None

    def compile_record(row):
        try:
            return _compile(row,handles,budget)
        except ValueError as error:
            raise ValueError(f"Line {row[0]} {row[1]}: {error}") from error

    for section,row in _groups(data,unit_m):
        line,kind,fields,unit,_ = row
        if section=="BLOCKS":
            if kind=="BLOCK" and block is None:
                block = _definition(line,_fields(kind,fields,handles),unit)
            elif kind=="ENDBLK" and block is not None:
                _fields(kind,fields,handles)
                library.add(block)
                block = None
            elif block is not None and kind!="BLOCK":
                block["records"].append(row)
            else:
                raise ValueError(f"Line {line}: invalid DXF block sequence")
            continue
        if block is not None or kind in ("BLOCK","ENDBLK"):
            raise ValueError(f"Line {line}: incomplete or misplaced DXF block")
        try:
            for entry in library.expand(_compile(row,handles,budget),compile_record):
                if require_z and not entry["z_explicit"]:
                    raise ValueError("Missing Z coordinate or elevation")
                if entry["id"] in keys:
                    raise ValueError("Repeated plan identity")
                keys.add(entry["id"])
                layers[entry["layer"]][entry["type"]] += 1
                entities.append(entry)
        except ValueError as error:
            issue = f"Line {line} {kind}: {error}"
            if strict or len(issues)>=1024:
                raise ValueError(issue) from error
            issues.append(issue)
    if strict and not entities:
        raise ValueError("Expected at least one plan entity")
    points = [p for entry in entities for p in entry["bounds_m"]]
    return dict(source_sha256=sha256(data).hexdigest(),source_length_to_m=unit,entities=entities,
                layers={k:dict(v) for k,v in layers.items()},bounds_m=bounds(points) if points else None,
                issues=issues,review_required=True,issue_allowed=False)
