"""Shared civil coordinate, course geometry and file helpers."""
import json
from math import dist,hypot,isclose

from ._exchange_geometry import cross,dot,transform
from ._alignment import Alignment


def _check_route(model,stations):
    route, = model["alignments"]
    line = Alignment(model,route["id"])
    errors = [dist(line.at(s)["point_m"],p) for s,p in stations]
    if max(errors)>1e-7:
        raise ValueError("The IFC alignment does not match the design station coordinates")
    return dict(id=route["id"],length_m=line.length,horizontal_segments=len(line.horizontal)-1,
                vertical_segments=len(line.vertical)-1,checked_stations=len(errors),max_error_m=max(errors))


def _property(value):
    return dict(type="label",value=value)


def _quantity(kind,value):
    return dict(type=kind,value=value)


def _close(actual,expected,label):
    if not isclose(actual,expected,rel_tol=1e-9,abs_tol=1e-7):
        raise ValueError(f"{label} disagrees with the civil study")


def _project(report,point):
    """Metric local origin at the first axis point for an explicitly projected study."""
    frame = report["frame"]
    model = dict(project_id=report["id"],site=dict(name=report["id"]),facilities=[],elements=[],
                 params={},review_required=True,issue_allowed=False,warnings=list(report["limitations"]),
                 source_input_sha256=report["input_sha256"])
    if frame["crs"]=="LOCAL":
        offset = (0.,0.,0.)
    else:
        offset = (point[0],point[1],0.)
        model["map_conversion"] = dict(crs=frame["crs"],vertical_datum=frame["vertical_datum"],units="m",
                                       origin_m=list(offset),x_axis=[1.,0.],scale=1.,source=frame["source"])
        model["warnings"].append("Map axes are the supplied grid axes. Confirm control and grid-to-ground scale.")
    return model,lambda p:[x-y for x,y in zip(p,offset,strict=True)]


def _json(value):
    return (json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+"\n").encode()


def csv_label(text):
    # Protect textual labels when a spreadsheet opens the review CSV.
    return "'"+text if text.lstrip().startswith(("=","-","+","@")) else text


def _unit(v):
    length = hypot(*v)
    if length<1e-10:
        raise ValueError("Degenerate civil layer triangle")
    return tuple(x/length for x in v)


def _triangle(a,b,c,top_offset,depth):
    """Extrude a lower triangle vertically, retaining the oblique section normal."""
    u,v = [tuple(y-x for x,y in zip(a,p)) for p in (b,c)]
    normal = cross(u,v)
    if normal[2]<1e-8:
        raise ValueError("Expected an upward surface triangle with measurable plan area")
    x,z = _unit(u),_unit(normal)
    y = cross(z,x)
    axes = (x,y,z)
    xx,yy = dot(v,x),dot(v,y)
    extent = hypot(*u)
    lower = (a[0],a[1],a[2]-top_offset-depth)
    start = min(0.,xx)
    shape = dict(origin=list(transform(lower,axes,(start,0.,0.))),axes=list(map(list,axes)),
                 profile=[[-start,0.],[extent-start,0.],[xx-start,yy]],
                 size=[max(xx,extent)-start,yy,depth])
    if hypot(x[2],y[2])>1e-9:
        shape["extrusion_axis"] = [x[2],y[2],z[2]]
    return shape,normal[2]/2,hypot(*normal)/2
