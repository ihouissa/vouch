"""Constant sections in a local width × depth box. SI metres only."""
from math import fsum, isclose

from ._exchange_geometry import CIRCLE_SEGMENTS, number, solid

_WALL = "wall_thickness_m"
_WEB = "web_thickness_m"
_FLANGE = "flange_thickness_m"
_SHAPES = ("i","tee","channel","angle","rhs","chs","faceted_tube")


def _dimensions(profile,width,depth):
    if not isinstance(profile,dict) or profile.get("shape") not in _SHAPES:
        raise ValueError("Expected an explicit i, tee, channel, angle, rhs, chs or faceted_tube section profile")
    kind = profile["shape"]
    if "name" in profile and (not isinstance(profile["name"],str) or not profile["name"].strip()
                              or len(profile["name"])>255):
        raise ValueError("Expected a short nonempty section name")
    fields = {_WALL} if kind in ("angle","rhs","chs","faceted_tube") else {_WEB,_FLANGE}
    if kind=="faceted_tube":
        fields.add("facets")
        if type(profile.get("facets")) is not int or profile["facets"]!=CIRCLE_SEGMENTS or "unconfirmed" in profile:
            raise ValueError(f"Expected {CIRCLE_SEGMENTS} explicit tube facets")
    if profile.keys()-{"name","shape","unconfirmed"}!=fields:
        raise ValueError("Supply only the applicable section wall, web and flange thicknesses")
    if "unconfirmed" in profile:
        from ._ifc_sections import edge_fields
        unknown = profile["unconfirmed"]
        if (not isinstance(unknown,list) or not unknown or not all(k in edge_fields(kind) for k in unknown)
                or len(unknown)!=len(set(unknown))):
            raise ValueError("Invalid list of unconfirmed section details")
    web = number(profile.get(_WALL,profile.get(_WEB)))
    flange = number(profile.get(_WALL,profile.get(_FLANGE)))
    if kind in ("chs","faceted_tube") and (width!=depth or width-2*web<2e-6):
        raise ValueError("A circular hollow section requires equal diameters and a positive inner radius")
    available_x = width-web*(2 if kind=="rhs" else 1)
    available_y = depth-flange*(1 if kind in ("angle","tee") else 2)
    if kind in ("tee","i"):
        available_x /= 2
    if min(available_x,available_y,web,flange)<1e-6:
        raise ValueError("Section thickness or free dimension below the minimum model size")
    return kind,web,flange


def recesses(profile,width,depth):
    """Internal mesh subdivisions. None of these is an IFC opening element."""
    kind,web,flange = _dimensions(profile,width,depth)
    if kind in ("chs","faceted_tube"):
        detail = dict(cylinder=True) if kind=="chs" else dict(facets=CIRCLE_SEGMENTS)
        return [dict(id="core",origin=[web,web],size=[width-2*web]*2,**detail)]
    if kind=="rhs":
        boxes = [(web,flange,width-web,depth-flange)]
    elif kind=="angle":
        boxes = [(web,flange,width,depth)]
    elif kind=="channel":
        boxes = [(web,flange,width,depth-flange)]
    else:
        a,b = (width-web)/2,(width+web)/2
        bottom = 0. if kind=="tee" else flange
        boxes = [(0.,bottom,a,depth-flange),(b,bottom,width,depth-flange)]
    return [dict(id=str(i),origin=[x,y],size=[u-x,v-y]) for i,(x,y,u,v) in enumerate(boxes)]


def section_circle_data(element):
    """Exact constant annulus. J is the polar second moment at the section centre."""
    body = solid(element)
    if not body.annular or body.recesses[0].faceted:
        raise ValueError("Expected a circular hollow section")
    d = body.size[0]
    wall = element["section_profile"][_WALL]
    bore = d-2*wall
    inertia = body.area*(d*d+bore*bore)/16
    return dict(outer_diameter_m=d,inner_diameter_m=bore,wall_thickness_m=wall,
                centre_yz_m=[0.,0.],area_m2=body.area,Iy_m4=inertia,Iz_m4=inertia,J_m4=2*inertia)


def section_parts(element,material):
    """Rectangles for section_analysis. Member (x,y,z) = (local Z, local Y, -local X)."""
    body = solid(element)
    if body.shape!="section":
        raise ValueError("Expected an element with a section_profile")
    if body.annular and body.recesses[0].faceted:
        raise ValueError("Faceted tubes require an explicit section calculation")
    if body.annular:
        raise ValueError("Use section_circle_data for a circular hollow section")
    if not isinstance(material,str) or not material.strip() or len(material)>255:
        raise ValueError("Supply a material key for the section calculation")
    profile = element["section_profile"]
    if profile.get("unconfirmed"):
        raise ValueError("Confirm the missing section edge data before a section calculation")
    width,depth = body.size[:2]
    kind,web,flange = _dimensions(profile,width,depth)
    parts = {}
    def part(key,w,d,y=0.,z=0.,host=None):
        parts[key] = dict(shape="rectangle",width_m=w,depth_m=d,centre_yz_m=[y,z],
                          material=material if host is None else None)
        if host is not None:
            parts[key]["host"] = host
    if kind=="rhs":
        part("outer",width,depth)
        part("core",width-2*web,depth-2*flange,host="outer")
    else:
        bottom = kind!="tee"
        top = kind!="angle"
        if bottom:
            part("bottom",width,flange,-(depth-flange)/2)
        if top:
            part("top",width,flange,(depth-flange)/2)
        offset = (width-web)/2 if kind in ("channel","angle") else 0.
        part("web",web,depth-(bottom+top)*flange,(bottom-top)*flange/2,offset)
    area = fsum(p["width_m"]*p["depth_m"]*(-1 if "host" in p else 1) for p in parts.values())
    if not isclose(area,body.area,abs_tol=1e-14,rel_tol=1e-10):
        raise ValueError("Section part areas disagree with the profile")
    return parts
