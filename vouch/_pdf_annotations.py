"""PDF 1.7 direct measurement annotations with reproducible appearance streams."""
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from itertools import chain

from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,DecodedStreamObject,DictionaryObject,FloatObject,NameObject,NumberObject,TextStringObject,
)

from ._pdf_controls import document
from .drawings import DIM,INK,LINE,MM,PAPER


def _dictionary(**values):
    return DictionaryObject({NameObject("/"+key):v for key,v in values.items()})


def _numbers(values):
    return ArrayObject(FloatObject(x) for x in values)


def _rgb(colour):
    return tuple(int(colour[i:i+2],16)/255 for i in (1,3,5))


def _format(unit,conversion):
    return ArrayObject([_dictionary(Type=NameObject("/NumberFormat"),U=TextStringObject(unit),
            C=FloatObject(conversion),F=NameObject("/D"),D=NumberObject(1000))])


def _measure(sheet):
    # /D and /A receive lengths and areas already transformed by /X.
    # The factors in these two number formats therefore remain one.
    return _dictionary(Type=NameObject("/Measure"),Subtype=NameObject("/RL"),
                       R=TextStringObject(f"1 mm = {sheet['scale']/1000:g} m"),
                       X=_format("m",sheet["metres_per_pt"]),D=_format("m",1),A=_format("m²",1))


def _appearance(points,closed):
    rgb = _rgb(DIM if closed else INK)
    width = LINE["cut"]*MM
    low = [min(axis)-width for axis in zip(*points)]
    high = [max(axis)+width for axis in zip(*points)]
    x0,y0 = low
    stream = DecodedStreamObject()
    stream.update(_dictionary(Type=NameObject("/XObject"),Subtype=NameObject("/Form"),
            BBox=_numbers([0,0,high[0]-x0,high[1]-y0]),Resources=_dictionary()))
    path = [f"{x-x0:.7f} {y-y0:.7f} "+("m" if i==0 else "l") for i,(x,y) in enumerate(points)]
    if closed:
        path.append("h")
    # The pale underlay separates the markup from existing ink. Geometry
    # remains in the annotation. No page-content operators are changed.
    commands = ["q","1 J 1 j"]
    for colour,w in ((_rgb(PAPER),width+2*LINE["dimension"]*MM),(rgb,width)):
        commands.extend([" ".join(f"{c:.7f}" for c in colour)+" RG",f"{w:.7f} w",*path,"S"])
    stream.set_data(("\n".join([*commands,"Q"])+"\n").encode("ascii"))
    return stream,[*low,*high],rgb,width


def create(data,study):
    doc = document(data)
    writer = PdfWriter(clone_from=doc)
    writer.pdf_header = "%PDF-1.7"
    date = datetime.fromisoformat(study["created_at"]).strftime("D:%Y%m%d%H%M%SZ")
    dictionaries = {}
    for sheet in study["calibrations"]:
        page = sheet["page"]
        measure = _measure(sheet)
        dictionaries[page] = measure
        viewport = _dictionary(Type=NameObject("/Viewport"),Name=TextStringObject(sheet["sheet"]),
                               BBox=_numbers(sheet["media_pt"]),Measure=measure)
        writer.pages[page-1][NameObject("/VP")] = ArrayObject([viewport])
    for row in study["marks"]:
        area = row["kind"]=="area"
        points = row["points_pt"]
        name = "/Polygon" if area else "/Line"
        stream,rect,rgb,width = _appearance(points,area)
        # pypdf 7.2 uses _add_object for indirect stream registration.
        # A normal appearance must refer to a form XObject by reference.
        appearance = writer._add_object(stream)
        note = _dictionary(Type=NameObject("/Annot"),Subtype=NameObject(name),IT=NameObject(name+"Dimension"),
                 F=NumberObject(4),NM=TextStringObject(row["id"]),T=TextStringObject(study["author"]),
                 Subj=TextStringObject(row["subject"]),Contents=TextStringObject(row["contents"]),
                 M=TextStringObject(date),CreationDate=TextStringObject(date),C=_numbers(rgb),
                 BS=_dictionary(Type=NameObject("/Border"),W=FloatObject(width),S=NameObject("/S")),
                 AP=_dictionary(N=appearance),Rect=_numbers(rect),Measure=dictionaries[row["page"]])
        note[NameObject("/Vertices" if area else "/L")] = _numbers(chain.from_iterable(points))
        writer.add_annotation(row["page"]-1,note)
        row.update(appearance_sha256=sha256(stream.get_data()).hexdigest(),rect_pt=rect)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()
