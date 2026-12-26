"""Calibrate explicit paper vectors on an unrotated dimensioned sheet."""
from hashlib import sha256
from io import BytesIO
from itertools import pairwise
from math import dist
import re

from ._bcf import _stamp
from ._dxf_measure import polyline
from ._exchange_geometry import number
from ._stock_common import _hash,_keys,_text

MM_PER_PT = 25.4/72
_SCALE = re.compile(r"\bSCALE\s*:?[ \t]*1\s*[:/]\s*(\d+(?:\.\d+)?)\b",re.IGNORECASE)
_LIMIT = 50_000_000


def _label(v):
    text = _text(v)
    if len(text)>255:
        raise ValueError("Use a sheet or markup label of at most 255 characters")
    return text


def document(data,*,marked=False):
    from pypdf import PdfReader
    if not isinstance(data,bytes) or not data.startswith(b"%PDF-") or len(data)>_LIMIT:
        raise ValueError("Supply a vector PDF file up to 50 MB")
    doc = PdfReader(BytesIO(data),strict=True)
    if (doc.is_encrypted or not 1<=len(doc.pages)<=100 or
            any(k in doc.root_object for k in ("/AcroForm","/OpenAction","/AA","/Perms","/Names","/OCProperties"))):
        raise ValueError("Select an unencrypted, unsigned vector drawing of one to 100 pages without forms or actions")
    for p in doc.pages:
        base = [number(v) for v in p.mediabox]
        if (p.rotation or p.user_unit!=1 or base[:2]!=[0,0] or min(base[2:])<=0 or max(base[2:])>14400 or
                list(p.cropbox)!=base or "/AA" in p):
            raise ValueError("Use unrotated, uncropped sheets with a zero page origin and standard PDF points")
        if not marked and ("/VP" in p or "/Annots" in p):
            raise ValueError("Select a clean original PDF without previous annotations or viewports")
    return doc


def _segments(page):
    from .intake import vector_paths
    content = page.get_contents()
    unsupported = {b"Do",b"W",b"W*",b"sh",b"INLINE IMAGE",b"c",b"v",b"y",b"s",b"b",b"b*"}
    if content is None or any(op in unsupported for _,op in content.operations):
        raise ValueError("Use a direct vector sheet without images, external objects, curves or clipping")
    result = {}
    for path in vector_paths(page):
        points = path["points"]
        if path["kind"]=="rect":
            points = [*points,points[0]]
        for a,b in pairwise(points):
            span = dist(a,b)
            if span>1.e-6:
                result[f"S{len(result)+1:06d}"] = dict(points_pt=[a,b],paper_mm=span*MM_PER_PT)
            if len(result)>100_000:
                raise ValueError("Select a sheet with at most 100,000 straight edges")
    if not result:
        raise ValueError("The sheet has no directly measurable straight edges")
    return result


def _sheet(page,index):
    content = page.get_contents()
    if content is None:
        raise ValueError("The drawing contains an empty page")
    text = page.extract_text()
    scales = _SCALE.findall(text)
    return dict(page=index,media_pt=list(map(float,page.mediabox)),printed_scales=list(map(float,scales)),
                content_sha256=sha256(content.get_data()).hexdigest(),text_sha256=sha256(text.encode()).hexdigest())


def index_pdf(data):
    doc = document(data)
    pages = []
    count = 0
    for i,page in enumerate(doc.pages,1):
        edges = _segments(page)
        count += len(edges)
        if count>200000:
            raise ValueError("Select a drawing package of at most 200,000 straight edges")
        pages.append(dict(_sheet(page,i),edges=edges))
    return dict(source_sha256=sha256(data).hexdigest(),pages=pages,issue_allowed=False,review_required=True,
                scope="Direct paper vectors in PDF points from the lower left. Confirm controls and content before use.")


def _edge(key,page):
    if not isinstance(key,str) or key not in page["edges"]:
        raise ValueError("Select a recorded vector edge from this sheet")
    a,b = page["edges"][key]["points_pt"]
    if any(x<0 or y<0 or x>page["media_pt"][2] or y>page["media_pt"][3] for x,y in (a,b)):
        raise ValueError("A selected edge is outside the paper boundary")
    return a,b


def _calibrate(entry,page):
    _keys(entry,"sheet","page","scale","controls","marks","tolerance_mm")
    scale = number(entry["scale"])
    tolerance = number(entry["tolerance_mm"])
    if not 1<=scale<=100_000 or page["printed_scales"]!=[scale]:
        raise ValueError("Require a single printed 1:N scale equal to the supplied sheet scale")
    if not 0<tolerance<=.1:
        raise ValueError("Select a positive trial tolerance up to 0.1 mm on paper")
    controls = entry["controls"]
    if not isinstance(controls,list) or not 2<=len(controls)<=32:
        raise ValueError("Supply at least two perpendicular control spans and no more than 32 controls")
    tests,axes = [],set()
    for check in controls:
        _keys(check,"edge","length_m","source")
        key = check["edge"]
        a,b = _edge(key,page)
        length = number(check["length_m"])
        paper = dist(a,b)*MM_PER_PT
        if not 0<length<=1.e6 or paper<1.:
            raise ValueError("Use a positive known distance with at least one millimetre of printed span")
        dx,dy = (abs(u-v) for u,v in zip(a,b))
        if min(dx,dy)>1.e-5:
            raise ValueError("Use a horizontal or vertical paper control")
        axis = "x" if dx>dy else "y"
        axes.add(axis)
        error = paper-length*1000/scale
        if abs(error)>tolerance:
            raise ValueError(f"{key}: calibration differs from the supplied distance by {error:g} mm on paper")
        tests.append(dict(edge=key,axis=axis,known_m=length,measured_m=paper*scale/1000,
                          paper_length_mm=paper,scale_from_control=length*1000/paper,
                          residual_mm=error,source=_text(check["source"])))
    if axes!={"x","y"}:
        raise ValueError("A scale check requires both horizontal and vertical controls")
    return dict(page=page["page"],sheet=_label(entry["sheet"]),scale=scale,tolerance_mm=tolerance,controls=tests,
                metres_per_pt=scale*MM_PER_PT/1000,media_pt=page["media_pt"])


def _ring(edges):
    a,b = edges[0]
    if a in edges[1]:
        a,b = b,a
    result = [a,b]
    for p,q in edges[1:]:
        if result[-1]==p:
            result.append(q)
        elif result[-1]==q:
            result.append(p)
        else:
            raise ValueError("Select the area edges in a connected order")
    if result[-1]!=result[0]:
        raise ValueError("The source edges must form a closed boundary")
    return result[:-1]


def quantity(points,kind,factor):
    if kind=="distance" and len(points)==2:
        length = dist(*points)*factor
        if length<=1.e-9:
            raise ValueError("The measurement has zero length")
        return length
    if kind!="area" or not 3<=len(points)<=256:
        raise ValueError("Supply a single dimension or a simple polygon of three to 256 edges")
    shape = [[x*factor,y*factor,0.] for x,y in points]
    try:
        return polyline(shape,[0.]*len(shape),True,[65536])["area_m2"]
    except ValueError as error:
        raise ValueError("The selected area must be a simple, closed and nondegenerate boundary") from error


def _mark(row,page,calibration):
    _keys(row,"id","subject","source","kind","edges")
    keys,kind = row["edges"],row["kind"]
    if (not isinstance(keys,list) or not 1<=len(keys)<=256 or not all(isinstance(v,str) for v in keys)
            or len(keys)!=len(set(keys))):
        raise ValueError("Select one to 256 distinct paper edge identifiers")
    edges = [_edge(key,page) for key in keys]
    if kind=="distance" and len(edges)==1:
        points = list(edges[0])
    elif kind=="area" and len(edges)>=3:
        points = _ring(edges)
    else:
        raise ValueError("Choose one edge for a distance or an ordered closed boundary for an area")
    value = quantity(points,kind,calibration["metres_per_pt"])
    unit = "m" if kind=="distance" else "m²"
    return dict(id=_label(row["id"]),page=page["page"],sheet=calibration["sheet"],kind=kind,subject=_label(row["subject"]),
                source=_text(row["source"]),edges=keys,points_pt=points,unit=unit,value=value,
                contents=f"{value:.3f} {unit}",scale=calibration["scale"])


def prepare(data,specification):
    _keys(specification,"source_sha256","revision","source","author","created_at","pages")
    if specification["source_sha256"]!=sha256(data).hexdigest():
        raise ValueError("The selected PDF measurement study requires a different source digest")
    reference = index_pdf(data)
    selected = specification["pages"]
    if not isinstance(selected,list) or not 1<=len(selected)<=len(reference["pages"]):
        raise ValueError("Select one or more distinct sheets")
    sheets,marks = {},{}
    for entry in selected:
        i = entry.get("page") if isinstance(entry,dict) else None
        if type(i) is not int or not 1<=i<=len(reference["pages"]) or i in sheets:
            raise ValueError("Select distinct original PDF page numbers, starting at one")
        page = reference["pages"][i-1]
        calibration = _calibrate(entry,page)
        sheets[i] = calibration
        rows = entry["marks"]
        if not isinstance(rows,list) or not 1<=len(rows) or len(rows)+len(marks)>500:
            raise ValueError("Select at least one markup per sheet and no more than 500 in total")
        for row in rows:
            mark = _mark(row,page,calibration)
            if mark["id"] in marks:
                raise ValueError("Use unique measurement IDs across all pages")
            marks[mark["id"]] = mark
    for page in reference["pages"]:
        del page["edges"]
    return dict(source_sha256=reference["source_sha256"],pages=reference["pages"],
        revision=_text(specification["revision"]),source=_text(specification["source"]),
        author=_label(specification["author"]),created_at=_stamp(specification["created_at"]),
        specification_sha256=_hash(specification),calibrations=list(sheets.values()),marks=list(marks.values()),
        review_required=True,issue_allowed=False)
