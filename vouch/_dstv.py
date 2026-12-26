"""Review-only DSTV (July 1998, edition 7) flat plate exchange."""
from hashlib import sha256
import json
from math import fsum,isclose
import re

from ._dxf_extrude import _outlines
from ._exchange_geometry import number,solid
from ._ifc_civil import _json
from ._plate_exchange import _boundary,plate_files
from ._stock_common import _hash,_keys,_microns,_text

_DEC = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
_POINT = re.compile(rf"([vhou])? *({_DEC}) *([uos])? +({_DEC}) +(.+)")
_PLATE = re.compile(rf"PL({_DEC})\*({_DEC})")
_SCOPE = ("Internal review of flat plates only. No toolpath, sequencing, tolerances, "
          "postprocessor or equipment acceptance. Qualified review required before any work.")


def _label(value):
    if not _text(value).isascii() or len(value)>80:
        raise ValueError("DSTV requires 1 to 80 printable ASCII characters per label")
    return value


def _value(token):
    if len(token)>20 or not re.fullmatch(_DEC,token):
        raise ValueError("Invalid DSTV decimal")
    return number(float(token))


def _length(token,zero=False):
    return _microns(_value(token),allow_zero=zero)/1000


def _records(data):
    if not isinstance(data,bytes) or not 1<=len(data)<=1024*1024:
        raise ValueError("Expected a DSTV byte string up to 1 MiB")
    try:
        text = data.decode("ascii").replace("\r\n","\n")
    except UnicodeDecodeError as exc:
        raise ValueError("The DSTV file must be ASCII") from exc
    lines = text.removesuffix("\n").split("\n")
    if len(lines)>4096 or any(len(x)>512 or (x and not x.isprintable()) for x in lines):
        raise ValueError("Invalid DSTV line length, count or character")
    comments,records = [],[]
    for i,line in enumerate(lines,1):
        if line.startswith("**"):
            comments.append(dict(line=i,text=line[2:]))
        else:
            records.append((i,line))
    if len(records)<26 or records[0][1].rstrip()!="ST" or records[-1][1].rstrip()!="EN":
        raise ValueError("Expected one complete ST to EN DSTV piece")
    header = []
    for n,(i,row) in enumerate(records[1:25]):
        if not row.startswith("  ") and (n<20 or row.strip()):
            raise ValueError(f"Line {i}: expected a DSTV header field in column three")
        header.append(row.strip())
    return header,comments,records[25:-1]


def _read_header(fields):
    order,drawing,phase,mark,material = map(_label,fields[:5])
    if not re.fullmatch("[0-9]{1,5}",fields[5]) or not 1<=int(fields[5])<=10000:
        raise ValueError("DSTV requires a positive piece count up to 10000")
    profile = _PLATE.fullmatch(fields[6])
    if fields[7]!="B" or profile is None:
        raise ValueError("Only DSTV flat plates B with PL thickness and width are supported")
    length,width,t = (_length(fields[i]) for i in (8,9,12))
    if t!=_length(profile[1]) or width!=_length(profile[2]):
        raise ValueError("Profile disagrees with header plate thickness or width")
    if any(_value(fields[i])!=0 for i in (10,11,13,16,17,18,19)):
        raise ValueError("A DSTV plate needs zero flange, radius and skew fields")
    mass,paint = map(_value,fields[14:16])
    if not 0<=mass<=1e6 or not 0<=paint<=2:
        raise ValueError("Invalid plate mass or paint factor")
    notes = [_label(v) if v else "" for v in fields[20:24]]
    return dict(order=order,drawing=drawing,phase=phase,mark=mark,material=material,
                quantity=int(fields[5]),profile=fields[6],profile_code="B",
                length_mm=length,width_mm=width,thickness_mm=t,mass_kg_m2=mass,
                paint_m2_per_m2=paint,notes=notes)


def _groups(records):
    active = None
    points = []
    for line,row in records:
        if not row.startswith("  "):
            if active:
                if not points:
                    raise ValueError("Empty DSTV geometry block")
                yield active,points
            active = row.rstrip()
            if active not in ("BO","AK","IK"):
                raise ValueError(f"Line {line}: unsupported DSTV block")
            points = []
            continue
        match = _POINT.fullmatch(row.strip())
        if not active or not match:
            raise ValueError(f"Line {line}: invalid DSTV geometry field")
        face,x,ref,y,tail = match.groups()
        if (face and face!="v") or (ref and ref!="u") or (not points and (not face or not ref)):
            raise ValueError(f"Line {line}: expected the front face and lower edge reference")
        x,y = _length(x,True),_length(y,True)
        fields = tail.split()
        if active=="BO":
            if len(fields) not in (1,2) or (len(fields)==2 and _value(fields[1])!=0):
                raise ValueError(f"Line {line}: only round through-holes are supported")
            points.append((x,y,_length(fields[0]),line))
        else:
            if len(fields) not in (1,3,5) or any(_value(token)!=0 for token in fields):
                raise ValueError(f"Line {line}: curved edges and weld preparation are unsupported")
            points.append((x,y))
    if active:
        if not points:
            raise ValueError("Empty DSTV geometry block")
        yield active,points


def _ring(points,external,w,h):
    if not 4<=len(points)<=257 or points[0]!=points[-1] or len(set(points[:-1]))!=len(points)-1:
        raise ValueError("Expected a closed contour without repeated interior vertices")
    sign = fsum(a*d-b*c for (a,b),(c,d) in zip(points,points[1:]))
    if not sign or (sign>0)!=external:
        raise ValueError("DSTV exterior must be counterclockwise and holes clockwise")
    corners = points[:-1]
    x,y = map(min,zip(*corners))
    u,v = map(max,zip(*corners))
    rectangle = len(corners)==4 and set(corners)=={(x,y),(x,v),(u,v),(u,y)}
    if external:
        if (x,y,u,v)!=(0.,0.,w,h):
            raise ValueError("Plate contour bounds disagree with its DSTV header")
        if rectangle:
            return {}
        return dict(profile=[[a/1000,b/1000] for a,b in corners])
    if not rectangle or x<=0 or y<=0 or u>=w or v>=h:
        raise ValueError("Only closed internal rectangular slots are supported")
    return dict(origin=[x/1000,y/1000],size=[(u-x)/1000,(v-y)/1000])


def read_dstv(data):
    """Decode one plate shape. Multiplicity is separate from a physical placement."""
    fields,comments,records = _records(data)
    info = _read_header(fields)
    w,h,t = (info[k+"_mm"] for k in ("length","width","thickness"))
    digest = sha256(data).hexdigest()
    base = dict(sha256=digest,format="DSTV",mark=info["mark"])
    outer = None
    holes = []
    def add_opening(geometry,trace):
        if len(holes)>=24:
            raise ValueError("A plate supports at most 24 holes")
        holes.append(dict(id=f'{info["mark"]}-opening-{len(holes)+1:03}',sources=[trace],**geometry))
    for group,points in _groups(records):
        if group=="BO":
            for x,y,d,line in points:
                size = d/1000
                cut = dict(cylinder=True,origin=[(x-d/2)/1000,(y-d/2)/1000],size=[size,size])
                add_opening(cut,dict(base,block=group,line=line))
        elif group=="AK":
            if outer is not None:
                raise ValueError("More than one DSTV outer contour")
            outer = _ring(points,True,w,h)
        else:
            add_opening(_ring(points,False,w,h),dict(base,block=group))
    element = dict(id=info["mark"],type="plate",material=info["material"],size=[w/1000,h/1000,t/1000],
                   origin=[0.,0.,0.],openings=holes,sources=[base],**(outer or {}))
    plate = solid(element)
    return dict(source_sha256=digest,header=info,comments=comments,part=element,net_area_m2=plate.area,
                net_volume_m3=plate.volume,quantity_volume_m3=plate.volume*info["quantity"],
                quantity_mass_kg=(plate.area*info["quantity"]*info["mass_kg_m2"] or None),
                review_required=True,issue_allowed=False,scope=_SCOPE)


def _point(xy):
    return tuple(_microns(v*1000,allow_zero=True) for v in xy)


def _shape(boundary):
    if boundary["type"]=="CIRCLE":
        return "BO",_point(boundary["centre_m"]),_microns(boundary["radius_m"]*2000)
    ring = tuple(_point(p) for p in boundary["points_m"])
    start = ring.index(min(ring))
    return "polygon",ring[start:]+ring[:start]


def _fingerprint(outer,holes):
    return _shape(outer),tuple(sorted(_shape(h) for h in holes))


def _geometry(report):
    contours = [_boundary(kind,v) for kind,v in _outlines(solid(report["part"]))]
    return _fingerprint(contours[0],contours[1:])


def _nominal(piece):
    return _fingerprint(piece["outer"],[hole["outline"] for hole in piece["openings"]])


def _compact(value):
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _contour(points):
    for x,y in [*points,points[0]]:
        yield f"  v {x/1000:.3f}u {y/1000:.3f} 0.000"


def _geometry_lines(piece):
    outer,holes = _nominal(piece)
    if outer[0]!="polygon":
        raise ValueError("A circular outside boundary needs a curved DSTV contour")
    # A square-cut rectangle is fully described by ST. Page 13 omits AK.
    w,h = (_microns(piece[k+"_mm"]) for k in ("width","height"))
    if outer[1]!=((0,0),(w,0),(w,h),(0,h)):
        yield "AK"
        yield from _contour(outer[1])
    drills = []
    for record in holes:
        if record[0]=="BO":
            _,(x,y),diameter = record
            drills.append(f"  v {x/1000:.3f}u {y/1000:.3f} {diameter/1000:.3f} 0.000")
        else:
            yield "IK"
            yield from _contour(tuple(reversed(record[1])))
    if drills:
        yield "BO"
        yield from drills


def _review_job(job,layout):
    _keys(job,"order","drawing","phase","source","materials")
    for key in ("order","drawing","phase"):
        _label(job[key])
    if not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,39}",job["drawing"]):
        raise ValueError("Use a short letter, digit, dash or underscore drawing identifier")
    _text(job["source"])
    if (not isinstance(job["materials"],dict)
            or set(job["materials"])!={p["material"] for p in layout["parts"]}):
        raise ValueError("Give the exact material list for the selected plates")
    for material,data in job["materials"].items():
        _label(material)
        _keys(data,"source","density_kg_m3","paint_faces")
        _text(data["source"])
        if not 0<number(data["density_kg_m3"])<=30000:
            raise ValueError("Invalid plate density for this trial")
        if type(data["paint_faces"]) is not int or data["paint_faces"] not in (0,1,2):
            raise ValueError("Supply a count of zero, one or two faces for the plate paint factor")


def _write_part(job,mark,piece,quantity):
    length,width,t = (piece[k+"_mm"] for k in ("width","height","thickness"))
    settings = job["materials"][piece["material"]]
    mass = number(settings["density_kg_m3"])*t/1000
    if mass>1e6 or mass<1e-6 or abs(round(mass,6)-mass)>1e-9:
        raise ValueError("Plate mass needs six or fewer places after the decimal point")
    fields = [job["order"],job["drawing"],job["phase"],mark,piece["material"],str(quantity),
              f"PL{_compact(t)}*{_compact(width)}","B",f"{length:.3f}",f"{width:.3f}","0.000",
              "0.000",f"{t:.3f}","0.000",f"{mass:.6f}",f'{settings["paint_faces"]:.3f}',
              "0.000","0.000","0.000","0.000","UNISSUED REVIEW ONLY","NO EQUIPMENT ACCEPTANCE","",""]
    lines = ["ST","** Internal review only. Do not use for production.",
             *("  "+f for f in fields),*_geometry_lines(piece),"EN",""]
    return "\r\n".join(lines).encode("ascii")


def dstv_files(model,specification,job):
    """Produce unissued part descriptions from a complete selected plate allocation."""
    layout_bytes = plate_files(model,specification)["layout.json"]
    layout = json.loads(layout_bytes)
    if layout["unplaced"]:
        raise ValueError("Resolve every unplaced plate before a DSTV review")
    if any(p.keys() & {"bevel","reservation"} for p in layout["parts"]):
        raise ValueError("DSTV review does not support end bevels or rounded stock reservations")
    _review_job(job,layout)
    allocations = {s["index"]:s for s in layout["sheets"]}
    parts = {p["id"]:p for p in layout["parts"]}
    files,descriptions = {},[]
    for group in sorted(layout["components"],key=lambda g:g["component"]):
        digest = group["component"]
        mark = "P"+digest[:12].upper()
        filename = f'{job["drawing"]}-{mark}.nc1'
        if filename in files:
            raise ValueError("Duplicate DSTV part mark")
        item = parts[group["parts"][0]]
        data = _write_part(job,mark,item,group["count"])
        report = read_dstv(data)
        header = report["header"]
        if (header["mark"]!=mark or header["quantity"]!=group["count"]
                or header["material"]!=group["material"] or header["thickness_mm"]!=group["thickness_mm"]
                or header["length_mm"]!=group["width_mm"] or header["width_mm"]!=group["height_mm"]
                or any(header[k]!=job[k] for k in ("order","drawing","phase"))
                or header["paint_m2_per_m2"]!=job["materials"][group["material"]]["paint_faces"]):
            raise ValueError("DSTV changed plate header data")
        mass = number(job["materials"][group["material"]]["density_kg_m3"])*group["net_volume_m3"]
        if (not isclose(report["quantity_volume_m3"],group["net_volume_m3"],rel_tol=1e-10)
                or not isclose(report["quantity_mass_kg"],mass,rel_tol=1e-10)):
            raise ValueError("DSTV changed the plate quantity")
        assignments = []
        recovered = _geometry(report)
        for key in group["parts"]:
            p = parts[key]
            if _nominal(p)!=recovered:
                raise ValueError(f"{key}: DSTV plate outline or holes differ")
            placement = p["placement"]
            drawing = allocations[placement["sheet"]]["drawing"]
            assignments.append(dict(id=key,ifc_guid=p["ifc_guid"],local_axes=p["local_axes"],
                                    placement=placement,dxf_file=drawing["file"],dxf_sha256=drawing["sha256"],
                                    dxf_handle=p["dxf_handle"],openings=[
                                        dict(id=h["id"],dxf_handle=h["dxf_handle"],filling=h["filling"])
                                        for h in p["openings"]]))
        descriptions.append(dict(file=filename,sha256=report["source_sha256"],component=digest,
                                 header=header,quantity_volume_m3=report["quantity_volume_m3"],
                                 quantity_mass_kg=report["quantity_mass_kg"],assignments=assignments))
        files[filename] = data
    files["dstv-manifest.json"] = _json(dict(source_sha256=layout["source_sha256"],model_sha256=layout["model_sha256"],
        layout_sha256=sha256(layout_bytes).hexdigest(),job=job,job_sha256=_hash(job),parts=descriptions,
        unselected_plates=layout["unselected_plates"],scope=_SCOPE,review_required=True,issue_allowed=False))
    return files


def dstv_check(returned,model,specification,job):
    """Verify all returned part marks. Filenames and comments are non-authoritative."""
    if (not isinstance(returned,dict) or not 1<=len(returned)<=1000
            or not all(isinstance(name,str) and name.strip() and isinstance(value,bytes)
                       for name,value in returned.items()) or sum(map(len,returned.values()))>64*1024*1024):
        raise ValueError("Give up to 1000 named DSTV files within 64 MiB")
    expected = dstv_files(model,specification,job)
    manifest = json.loads(expected["dstv-manifest.json"])
    links = {r["header"]["mark"]:r for r in manifest["parts"]}
    verified = {}
    for filename in sorted(returned):
        item = read_dstv(returned[filename])
        mark = item["header"]["mark"]
        if mark not in links or mark in verified:
            raise ValueError("Unknown or repeated DSTV piece mark")
        source = links[mark]
        before = read_dstv(expected[source["file"]])
        if item["header"]!=before["header"]:
            raise ValueError(f"{mark}: changed DSTV header or review fields")
        if _geometry(item)!=_geometry(before):
            raise ValueError(f"{mark}: changed DSTV contour or hole pattern")
        verified[mark] = dict(file=filename,received_sha256=item["source_sha256"],
                              expected_sha256=before["source_sha256"],comments=item["comments"],
                              byte_identical=item["source_sha256"]==before["source_sha256"],
                              quantity=item["header"]["quantity"],assigned=[p["id"] for p in source["assignments"]])
    if links.keys()!=verified.keys():
        raise ValueError("The DSTV return omits one or more piece marks")
    return dict(layout_sha256=manifest["layout_sha256"],checked=verified,review_required=True,
                unselected_plates=manifest["unselected_plates"],issue_allowed=False,scope=_SCOPE)
