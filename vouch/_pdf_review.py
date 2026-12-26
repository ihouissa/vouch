"""Small native PDF 1.7 measurement profile. Preserve every change for review."""
from hashlib import sha256
from math import dist,isclose

from ._pdf_controls import _label,_sheet,document,index_pdf,prepare,quantity
from ._exchange_geometry import number
from ._ifc_civil import _json
from ._laydown_reports import _files
from ._stock_common import _csv,_hash

_SCOPE = ("Native PDF 1.7 measurement trial. Dimensions depend on the supplied controls and printed scale. "
          "No independent recipient application test, digital signature, engineering or construction approval.")


def _checked(run,*args):
    try:
        from pypdf.errors import PyPdfError
    except ModuleNotFoundError as error:
        raise ValueError("Use the local drawing dependencies for PDF measurement") from error
    try:
        return run(*args)
    except (PyPdfError,KeyError,AttributeError,TypeError,IndexError,OverflowError,RecursionError,
            ZeroDivisionError,AssertionError) as error:
        raise ValueError(f"Invalid PDF drawing or measurement structure: {error}") from error


def pdf_vectors(source):
    """List the direct vectors in the original sheets in native PDF points."""
    return _checked(index_pdf,source)


def _items(value):
    if not isinstance(value,list):
        raise ValueError("Expected a PDF array")
    return [v.get_object() for v in value]


def _numbers(value,n):
    values = _items(value)
    if len(values)!=n:
        raise ValueError(f"Expected {n} numeric PDF coordinates")
    return [number(v) for v in values]


def _factor(measure,calibration):
    if (set(measure)!={"/Type","/Subtype","/R","/X","/D","/A"} or
            measure["/Type"]!="/Measure" or measure["/Subtype"]!="/RL" or
            measure["/R"]!=f"1 mm = {calibration['scale']/1000:g} m"):
        raise ValueError("The PDF measurement system or scale label has changed")
    for key,unit,factor in (("/X","m",calibration["metres_per_pt"]),("/D","m",1.),("/A","m²",1.)):
        fmt, = _items(measure[key])
        if (set(fmt)!={"/Type","/U","/C","/F","/D"} or fmt["/Type"]!="/NumberFormat" or fmt["/U"]!=unit or
                fmt["/F"]!="/D" or fmt["/D"]!=1000 or
                not isclose(number(fmt["/C"]),factor,rel_tol=2.e-7,abs_tol=1.e-12)):
            raise ValueError("The PDF unit, scale factor or decimal precision has changed")
    return number(measure["/X"][0].get_object()["/C"])


def _plain(value,depth=0):
    # These fields are printable appearance parameters. Do not traverse
    # annotation owners, page trees, or any unrelated document structure.
    if depth>8:
        raise ValueError("Excessive nesting in a PDF appearance")
    value = value.get_object()
    if isinstance(value,dict):
        if len(value)>128:
            raise ValueError("Oversized PDF appearance dictionary")
        return {str(k):_plain(v,depth+1) for k,v in value.items() if k not in ("/Length","/Filter","/DecodeParms")}
    if isinstance(value,list):
        if len(value)>512:
            raise ValueError("Oversized PDF appearance geometry")
        return [_plain(v,depth+1) for v in value]
    if isinstance(value,(int,float)):
        return number(value)
    return str(value)


def _text(value):
    if (not isinstance(value,str) or not value.strip() or len(value)>4096 or
            any(not c.isprintable() and c not in "\t\r\n" for c in value)):
        raise ValueError("Expected a printable PDF review message")
    return str(value)


def _annotation(item,calibration):
    kind = {"/Line":"distance","/Polygon":"area"}.get(item["/Subtype"])
    if not kind or item.get("/IT")!=item["/Subtype"]+"Dimension":
        raise ValueError("Select native line and polygon dimension markups")
    factor = _factor(item["/Measure"],calibration)
    vertices = item["/L" if kind=="distance" else "/Vertices"]
    if not 4<=len(vertices)<=512 or len(vertices)%2:
        raise ValueError("Malformed dimension points")
    values = _numbers(vertices,len(vertices))
    points = [list(pair) for pair in zip(values[::2],values[1::2])]
    value = quantity(points,kind,factor)
    normal = item["/AP"]["/N"]
    if normal["/Subtype"]!="/Form" or len(normal.get_data())>2_000_000:
        raise ValueError("Unsupported native dimension appearance")
    style = {k:_plain(item[k]) for k in ("/IT","/C","/F","/BS","/LE","/CA","/IC","/Border","/Cap") if k in item}
    return dict(id=_label(item["/NM"]),page=calibration["page"],kind=kind,subject=_label(item["/Subj"]),
                author=_label(item["/T"]),contents=_text(item["/Contents"]),points_pt=points,
                rect_pt=_numbers(item["/Rect"],4),appearance_sha256=sha256(normal.get_data()).hexdigest(),
                style_sha256=_hash([style,_plain(normal)]),value=value,unit="m" if kind=="distance" else "m²")


def _native(raw,study):
    doc = document(raw,marked=True)
    if len(doc.pages)!=len(study["pages"]):
        raise ValueError("PDF page count differs from the source")
    sheets = {v["page"]:v for v in study["calibrations"]}
    marks,replies,ids = {},[],set()
    references = {}
    for i,(page,expected) in enumerate(zip(doc.pages,study["pages"]),1):
        if _sheet(page,i)!=expected:
            raise ValueError(f"Page {i} differs from the original paper size, text, scale or content stream")
        if i not in sheets:
            if "/VP" in page or "/Annots" in page:
                raise ValueError("A returned annotation or viewport is on an unselected sheet")
            continue
        calibration = sheets[i]
        viewport, = _items(page["/VP"])
        if (viewport["/Type"]!="/Viewport" or viewport["/Name"]!=calibration["sheet"] or
                dist(_numbers(viewport["/BBox"],4),calibration["media_pt"])>1.e-5):
            raise ValueError("The sheet viewport has changed")
        _factor(viewport["/Measure"],calibration)
        if "/Annots" not in page:
            continue
        if len(page["/Annots"])+len(ids)>1000:
            raise ValueError("Select a PDF with at most 1,000 annotations including replies")
        for item in _items(page["/Annots"]):
            key = _label(item["/NM"])
            if (key in ids or item.get("/Type")!="/Annot" or
                    any(k in item for k in ("/A","/AA","/JS","/RichMediaContent","/FS"))):
                raise ValueError("Duplicate annotation ID, unexpected type or unsupported action")
            ids.add(key)
            if item["/Subtype"]=="/Text":
                parent = item["/IRT"]
                if item.get("/RT","/R")!="/R":
                    raise ValueError("Only direct markup replies are supported")
                replies.append(dict(page=i,id=key,parent=_label(parent["/NM"]),author=_label(item["/T"]),
                                    contents=_text(item["/Contents"])))
                references[key] = parent
            else:
                if "/IRT" in item:
                    raise ValueError("A measured quantity cannot be a reply")
                marks[key] = _annotation(item,calibration)
                references[key] = item
    for reply in replies:
        parent = reply["parent"]
        if (parent not in marks or marks[parent]["page"]!=reply["page"] or
                references[parent] is not references[reply["id"]]):
            raise ValueError("A reply must refer to a measured quantity on the same sheet")
    return marks,replies


def _write(source,settings):
    from ._pdf_annotations import create
    study = prepare(source,settings)
    raw = create(source,study)
    baseline,replies = _native(raw,study)
    if replies or len(baseline)!=len(study["marks"]):
        raise ValueError("New PDF annotations differ from the selected markups")
    for row in study["marks"]:
        item = baseline[row["id"]]
        if (any(item[k]!=row[k] for k in ("page","contents","kind","subject","unit","appearance_sha256")) or
                item["author"]!=study["author"] or len(item["points_pt"])!=len(row["points_pt"]) or
                any(dist(a,b)>1.e-5 for a,b in zip(item["points_pt"],row["points_pt"])) or
                not isclose(item["value"],row["value"],rel_tol=1.e-6,abs_tol=1.e-8)):
            raise ValueError(f"{row['id']}: native measurement disagrees with the source vectors")
        row["native_value"] = item["value"]
    study.update(scope=_SCOPE)
    return raw,study,baseline


def _files_for(source,settings):
    raw,study,_ = _write(source,settings)
    fields = ("id","page","sheet","scale","kind","subject","value","unit","native_value","source")
    calibration = ("edge","axis","known_m","measured_m","paper_length_mm","scale_from_control","residual_mm","source")
    files = {"measured.pdf":raw,"measurement-input.json":_json(settings),
             "measurements.csv":_csv(fields,([v[k] for k in fields] for v in study["marks"])),
             "calibration.csv":_csv(("sheet","page","scale",*calibration),
                 ([s["sheet"],s["page"],s["scale"],*[v[k] for k in calibration]]
                  for s in study["calibrations"] for v in s["controls"]))}
    return _files(files,study,"measurements.json")


def measurement_files(source,specification):
    """Create a separate PDF with calibrated native dimension annotations."""
    return _checked(_files_for,source,specification)


def _audit(source,specification,returned):
    original,study,before = _write(source,specification)
    after,replies = _native(returned,study)
    changes = []
    for key in sorted(before.keys()&after.keys()):
        a,b = before[key],after[key]
        fields = [k for k in a if a[k]!=b[k]]
        if fields:
            changes.append(dict(id=key,fields=fields,before=a,after=b))
    added = [after[k] for k in sorted(after.keys()-before.keys())]
    missing = sorted(before.keys()-after.keys())
    return dict(source_sha256=study["source_sha256"],specification_sha256=study["specification_sha256"],
                exported_sha256=sha256(original).hexdigest(),returned_sha256=sha256(returned).hexdigest(),
                unchanged=len(before)-len(changes)-len(missing),changed=changes,added=added,missing=missing,
                replies=replies,scope=_SCOPE,review_required=True,issue_allowed=False)


def audit_measurements(source,specification,returned):
    """Match measurement IDs, quantify geometry edits and retain native text replies."""
    return _checked(_audit,source,specification,returned)
