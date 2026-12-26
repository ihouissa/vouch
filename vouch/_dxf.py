"""Offline DXF primitives. Group codes are emitted in model space, Z up."""
from hashlib import sha256
from io import BytesIO
import re

from ._exchange_geometry import number


def coordinates(values):
    return tuple(f"{number(v):.15g}" for v in values)


def dxf(layers_in, count, entities, *, unit_m=1.,annotations=False):
    """Write metric AC1015 model space. All input coordinates are in metres."""
    if number(unit_m) not in (1.,.001):
        raise ValueError("DXF output supports metres or millimetres")
    if type(annotations) is not bool:
        raise ValueError("Expected a Boolean annotation flag")
    records = BytesIO()

    def values(point):
        return coordinates(point if unit_m==1. else (number(v)/unit_m for v in point))

    def emit(*parts):
        records.write(("\r\n".join(map(str, parts)) + "\r\n").encode("ascii"))

    def handle():
        nonlocal next_handle
        next_handle += 1
        return f"{next_handle:X}"

    next_handle = 255
    layers = {"0": "10"}
    for name in layers_in:
        if not re.fullmatch(r"[A-Z0-9_-]{1,100}",name):
            raise ValueError("Invalid layer name")
        layers[name] = handle()
    # Each block uses two handles. Each tessellated face uses one.
    seed = next_handle + 5 + count
    emit(0, "SECTION", 2, "HEADER", 9, "$ACADVER", 1, "AC1015",
         9, "$INSUNITS", 70, 6 if unit_m==1. else 4, 9, "$MEASUREMENT", 70, 1, 9, "$HANDSEED", 5, f"{seed:X}")
    emit(0, "ENDSEC", 0, "SECTION", 2, "TABLES")
    emit(0, "TABLE", 2, "LTYPE", 5, "1", 330, 0, 100, "AcDbSymbolTable", 70, 1)
    emit(0, "LTYPE", 5, "2", 330, "1", 100, "AcDbSymbolTableRecord", 100, "AcDbLinetypeTableRecord",
         2, "CONTINUOUS", 70, 0, 3, "Solid line", 72, 65, 73, 0, 40, 0.0, 0, "ENDTAB")
    if annotations:
        emit(0,"TABLE",2,"STYLE",5,"7",330,0,100,"AcDbSymbolTable",70,1)
        emit(0,"STYLE",5,"8",330,"7",100,"AcDbSymbolTableRecord",100,"AcDbTextStyleTableRecord",
             2,"STANDARD",70,0,40,0.,41,1.,50,0.,71,0,42,2.5,3,"txt",4,"",0,"ENDTAB")
    emit(0, "TABLE", 2, "LAYER", 5, "3", 330, 0, 100, "AcDbSymbolTable", 70, len(layers))
    for layer, ref in layers.items():
        emit(0, "LAYER", 5, ref, 330, "3", 100, "AcDbSymbolTableRecord", 100, "AcDbLayerTableRecord",
             2, layer, 70, 0, 62, 7, 6, "CONTINUOUS")
    spaces = [("5", "*Model_Space"), ("6", "*Paper_Space")]
    emit(0, "ENDTAB", 0, "TABLE", 2, "BLOCK_RECORD", 5, "4", 330, 0, 100, "AcDbSymbolTable", 70, 2)
    for ref, name in spaces:
        emit(0, "BLOCK_RECORD", 5, ref, 330, "4", 100, "AcDbSymbolTableRecord", 100, "AcDbBlockTableRecord", 2, name)
    emit(0, "ENDTAB", 0, "ENDSEC", 0, "SECTION", 2, "BLOCKS")
    for ref, name in spaces:
        emit(0, "BLOCK", 5, handle(), 330, ref, 100, "AcDbEntity", 8, "0", 100, "AcDbBlockBegin",
             2, name, 70, 0, 10, 0.0, 20, 0.0, 30, 0.0, 3, name, 1, "")
        emit(0, "ENDBLK", 5, handle(), 330, ref, 100, "AcDbEntity", 8, "0", 100, "AcDbBlockEnd")
    emit(0, "ENDSEC", 0, "SECTION", 2, "ENTITIES")
    for kind,layer,points in entities:
        if layer not in layers:
            raise ValueError("DXF entity has an unknown layer")
        if kind=="TEXT" and annotations:
            point,label,height,rotation,anchor = points
            x,y,z = values(point)
            if (not isinstance(label,str) or not 1<=len(label)<=160 or not label.isascii()
                    or not label.isprintable() or label.strip()!=label or "%%" in label or "\\" in label
                    or number(height)<=0 or number(rotation) not in (0.,90.) or anchor not in ("left","centre")):
                raise ValueError("Unsupported single-line DXF text, height, angle or anchor")
            emit(0,kind,5,handle(),330,"5",100,"AcDbEntity",8,layer,100,"AcDbText",
                 10,x,20,y,30,z,40,values([height])[0],1,label,50,rotation,7,"STANDARD")
            if anchor=="centre":
                emit(72,1,11,x,21,y,31,z)
            emit(100,"AcDbText",73,0)
            continue
        if kind=="LWPOLYLINE":
            if not 3<=len(points)<=8192:
                raise ValueError("Expected 3 to 8192 DXF contour points")
            rows = [values(point) for point in points]
            if any(len(row)!=3 or row[2]!=rows[0][2] for row in rows):
                raise ValueError("Expected a horizontal DXF contour")
            emit(0,kind,5,handle(),330,"5",100,"AcDbEntity",8,layer,100,"AcDbPolyline",
                 90,len(rows),70,1,38,rows[0][2])
            for x,y,_ in rows:
                emit(10,x,20,y)
            continue
        if kind=="CIRCLE":
            centre,radius = points
            x,y,z = values(centre)
            if number(radius)<=0:
                raise ValueError("Expected a positive DXF circle radius")
            emit(0,kind,5,handle(),330,"5",100,"AcDbEntity",8,layer,100,"AcDbCircle",
                 10,x,20,y,30,z,40,values([radius])[0])
            continue
        if kind == "3DFACE":
            code = "AcDbFace"
            if len(points) == 3:
                points = [*points,points[-1]]
            if len(points) != 4:
                raise ValueError("Expected three or four DXF face points")
        elif kind == "LINE":
            code = "AcDbLine"
            if len(points) != 2:
                raise ValueError("Expected two DXF line endpoints")
        else:
            raise ValueError("Unsupported DXF primitive")
        emit(0,kind,5,handle(),330,"5",100,"AcDbEntity",8,layer,100,code)
        for i,point in enumerate(points):
            x,y,z = values(point)
            emit(10+i,x,20+i,y,30+i,z)
        # On a four-corner face, dxf-parser 1.1.2 loses the final vertex
        # when it sees a trailing visibility flag. The DXF default is zero.
        if kind == "3DFACE" and points[2] == points[3]:
            emit(70,0)
    if seed != next_handle+1:
        raise ValueError("DXF record count mismatch")
    emit(0, "ENDSEC", 0, "EOF")
    return records.getvalue()


def mesh_dxf(bodies):
    layers = {}
    for body in bodies:
        kind = body.element["type"]
        if kind not in layers:
            slug = re.sub("[^A-Za-z0-9_-]", "_", kind.upper())[:50]
            layers[kind] = f"P{len(layers)+1:02d}_{slug}"

    def faces():
        for body in bodies:
            layer = layers[body.element["type"]]
            points = body.vertices()
            if getattr(body,"shape",None)=="terrain":
                body.check_plan([tuple(map(float,coordinates(p))) for p in points],"DXF")
            for a,b,c in body.faces():
                yield "3DFACE",layer,[points[a],points[b],points[c]]

    return dxf(layers.values(),sum(b.face_count for b in bodies),faces())


def _pairs(data):
    if not isinstance(data,bytes) or len(data) > 64*1024*1024:
        raise ValueError("Expected ASCII DXF up to 64 MiB")
    source = BytesIO(data)
    line = 0
    while raw := source.readline(8192):
        value = source.readline(8192)
        line += 2
        if len(raw) == 8192 or len(value) == 8192 or not value:
            raise ValueError(f"Invalid DXF pair at line {line}")
        code = int(raw)
        if code != 999:
            yield line-1,code,value.strip().decode("ascii")


def _read_entity(kind, record, unit, source_line, *, require_z=False):
    if int(record.get(67,0)) != 0:
        raise ValueError("Paper space is not model geometry")
    points = []
    for i in range(2 if kind == "LINE" else 4):
        if i == 3 and 13 not in record and 23 not in record and 33 not in record:
            break
        if 10+i not in record or 20+i not in record:
            raise ValueError(f"Line {source_line}: missing DXF vertex {i+1}")
        if require_z and 30+i not in record:
            xy = [number(float(record[j+i])*unit) for j in (10,20)]
            if i == 3 and xy == points[-1][:2]:
                break
            raise ValueError(f"Line {source_line}: missing Z coordinate at DXF vertex {i+1}")
        point = [number(float(record.get(j+i,0))*unit) for j in (10,20,30)]
        if i != 3 or point != points[-1]:
            points.append(point)
    if len(set(map(tuple,points))) < len(points):
        raise ValueError(f"Line {source_line}: repeated DXF vertex")
    return {"type":kind,"layer":record.get(8,"0"),"points":points,
            "line":source_line,"handle":record.get(5)}


def section_records(data,unit_m,*,include_blocks=False):
    """Stream complete records, preserving repeated vertex codes and section names."""
    sections = {"BLOCKS","ENTITIES"} if include_blocks else {"ENTITIES"}
    units = {1:.0254,2:.3048,4:.001,5:.01,6:1.,7:1000.}
    unit = number(unit_m) if unit_m is not None else None
    if unit is not None and unit <= 0:
        raise ValueError("Expected a positive DXF scale")
    pairs = _pairs(data)
    section = kind = None
    fields = []
    count = 0
    eof = False
    seen = set()
    declared = model_entities = False
    for line,code,value in pairs:
        if eof:
            raise ValueError("Trailing DXF data")
        if section in sections and code == 0 and kind:
            if count >= 250_000:
                raise ValueError("Too many DXF entities")
            model_entities |= section == "ENTITIES"
            yield section,source_line,kind,fields,unit
            count += 1
            kind,fields = None,[]
        if code == 0 and value == "SECTION":
            if section:
                raise ValueError("Nested DXF sections")
            _,tag,section = next(pairs,(0,0,None))
            if tag != 2 or not section or section in seen:
                raise ValueError("Expected a unique DXF section")
            if include_blocks and section=="BLOCKS" and "ENTITIES" in seen:
                raise ValueError("DXF block definitions must precede entities")
            seen.add(section)
        elif code == 0 and value == "ENDSEC":
            if not section:
                raise ValueError("Unexpected DXF section end")
            section = None
        elif code == 0 and value == "EOF":
            if section:
                raise ValueError("Unclosed DXF section")
            eof = True
        elif section == "HEADER" and code == 9 and value == "$INSUNITS":
            if declared:
                raise ValueError("Repeated DXF unit declaration")
            declared = True
            _,tag,value = next(pairs,(0,0,None))
            if tag != 70:
                raise ValueError("Invalid DXF unit declaration")
            code = int(value)
            if code and code not in units:
                raise ValueError("Unsupported DXF units")
            if code:
                if unit and unit != units[code]:
                    raise ValueError("Conflicting DXF units")
                unit = units[code]
        elif section in sections:
            if unit is None:
                raise ValueError("Missing DXF units. Provide a confirmed scale in metres.")
            if code == 0:
                if not value:
                    raise ValueError("Expected a DXF entity name")
                kind,source_line = value,line
            elif not kind:
                raise ValueError("Expected a DXF entity name")
            elif len(fields)>=65_536:
                raise ValueError("Too many DXF fields for a single entity")
            else:
                fields.append((code,value))
    if not eof or not model_entities:
        raise ValueError("Incomplete or empty DXF")


def records(data,unit_m):
    """Yield the four original fields for direct model-space entities."""
    for _,source_line,kind,fields,unit in section_records(data,unit_m):
        yield source_line,kind,fields,unit


def read_dxf(data: bytes, *, unit_m=None, require_z=False):
    """Read LINE and 3DFACE entities. No unit guess or automatic block expansion."""
    entities = []
    for source_line,kind,fields,unit in records(data,unit_m):
        if kind not in ("3DFACE","LINE"):
            raise ValueError(f"Line {source_line}: unsupported DXF entity {kind}")
        record = {}
        for code,value in fields:
            if code in (5,8,67) or any(j <= code < j+4 for j in (10,20,30)):
                if code in record:
                    raise ValueError(f"Repeated DXF field {code} in entity at line {source_line}")
                record[code] = value
        entities.append(_read_entity(kind,record,unit,source_line,require_z=require_z))
    return {"entities":entities,"source_sha256":sha256(data).hexdigest(),
            "source_length_to_m":unit,"review_required":True}
