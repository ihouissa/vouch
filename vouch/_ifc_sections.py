"""IFC centred section profiles with exact circular or sharp boundaries."""
from math import dist, fsum, isclose

from ._ifc_curves import axis_endpoints
from ._exchange_geometry import number, solid, transform
from ._faceted import contours, same_ring
from ._step_write import _list, _real, _text

_RECORD = {
    "i":"IFCISHAPEPROFILEDEF", "tee":"IFCTSHAPEPROFILEDEF", "channel":"IFCUSHAPEPROFILEDEF",
    "angle":"IFCLSHAPEPROFILEDEF", "rhs":"IFCRECTANGLEHOLLOWPROFILEDEF",
    "chs":"IFCCIRCLEHOLLOWPROFILEDEF",
}
SECTIONS = {v:k for k,v in _RECORD.items()}
_EDGES = {
    "i":("FilletRadius","FlangeEdgeRadius","FlangeSlope"),
    "tee":("FilletRadius","FlangeEdgeRadius","WebEdgeRadius","WebSlope","FlangeSlope"),
    "channel":("FilletRadius","EdgeRadius","FlangeSlope"),
    "angle":("FilletRadius","EdgeRadius","LegSlope"),
    "rhs":("InnerFilletRadius","OuterFilletRadius"),
    "chs":(),
}


def edge_fields(kind):
    return _EDGES[kind]


def axis_points(body):
    """Centroid of the filled cells, independent of the analysis part list."""
    width,depth,length = body.size
    x,y = width/2,depth/2
    if not body.annular and body.element.get("section_axis")=="centroid":
        xs,ys,cells = body._grid
        parts = [((xs[i+1]-xs[i])*(ys[j+1]-ys[j]),(xs[i+1]+xs[i])/2,(ys[j+1]+ys[j])/2)
                 for i,j in cells]
        total = fsum(a for a,_,_ in parts)
        x = fsum(a*u for a,u,_ in parts)/total
        y = fsum(a*v for a,_,v in parts)/total
    return [(x,y,0.),(x,y,length)]


def check_axis(reader,product,body,cardinal):
    """Check the supplied line in world coordinates against the placement and the section."""
    definition = reader.record(product[6],"IFCPRODUCTDEFINITIONSHAPE")
    axes = [reader.record(r) for r in definition[2] if reader.record(r)[1]=="Axis"]
    if not axes and cardinal is None:
        return
    if len(axes)!=1 or axes[0][2]!="Curve3D" or len(axes[0][3])!=1:
        raise ValueError("Expected a 3D line for the IFC section axis")
    rep = axes[0]
    points = axis_endpoints(reader,rep[3][0])
    placement = reader.placement(product[5])
    context = reader.context(rep[0])
    actual = [transform(*context,transform(*placement,p)) for p in points]
    expected = [transform(body.origin,body.axes,p) for p in axis_points(body)]
    if any(dist(a,b)>1e-7 for a,b in zip(actual,expected)):
        raise ValueError("IFC section axis disagrees with its cardinal point or body")


def write_section(f,body):
    spec = body.element["section_profile"]
    kind = spec["shape"]
    width,depth = body.size[:2]
    name = _text(spec["name"]) if "name" in spec else "$"
    if kind=="chs":
        return f.distinct(_RECORD[kind],".AREA.",name,"$",_real(width/2),_real(spec["wall_thickness_m"]))
    dims = (width,depth) if kind in ("i","rhs") else (depth,width)
    thickness = ((spec["wall_thickness_m"],) if kind in ("angle","rhs") else
                 (spec["web_thickness_m"],spec["flange_thickness_m"]))
    edge = ["$" if key in spec.get("unconfirmed",()) else "0." for key in _EDGES[kind]]
    return f.distinct(_RECORD[kind],".AREA.",name,"$",*map(_real,dims+thickness),*edge)


def write_shape(f,body,context):
    spec = body.element["section_profile"]
    width,depth,length = body.size
    centre = (width/2,depth/2,0.)
    if spec["shape"] in ("tee","rhs","faceted_tube"):
        # web-ifc 0.0.77 used the web thickness for a T flange and a
        # half-thickness wall for the RHS. Keep the unmodified native
        # profile in the material record. Give the sweep the actual edges.
        loops = []
        for contour in contours(body):
            points = [f.point((x-centre[0],y-centre[1])) for x,y in contour]
            loops.append(f.distinct("IFCPOLYLINE",_list(points+[points[0]])))
        name = _text(spec["name"]) if "name" in spec else "$"
        if len(loops)==1:
            profile = f.distinct("IFCARBITRARYCLOSEDPROFILEDEF",".AREA.",name,loops[0])
        else:
            profile = f.distinct("IFCARBITRARYPROFILEDEFWITHVOIDS",".AREA.",name,loops[0],_list(loops[1:]))
    else:
        profile = write_section(f,body)
    sweep = f.add("IFCEXTRUDEDAREASOLID",profile,f.axis(centre),f.direction((0.,0.,1.)),_real(length))
    rep = f.add("IFCSHAPEREPRESENTATION",context,"'Body'","'SweptSolid'",_list([sweep]))
    if spec["shape"]=="faceted_tube":
        return f.add("IFCPRODUCTDEFINITIONSHAPE","$","$",_list([rep]))
    ends = [f.point(p) for p in axis_points(body)]
    line = f.distinct("IFCPOLYLINE",_list(ends))
    axis = f.add("IFCSHAPEREPRESENTATION",context,"'Axis'","'Curve3D'",_list([line]))
    return f.add("IFCPRODUCTDEFINITIONSHAPE","$","$",_list([axis,rep]))


def write_usage(f,body,product,material):
    section = write_section(f,body)
    material_profile = f.distinct("IFCMATERIALPROFILE","$","$",material,section,"$","$")
    group = f.distinct("IFCMATERIALPROFILESET","$","$",_list([material_profile]),"$")
    cardinal = "10" if body.element.get("section_axis")=="centroid" else "5"
    usage = f.add("IFCMATERIALPROFILESETUSAGE",group,cardinal,"$")
    f.add("IFCRELASSOCIATESMATERIAL",f.guid("section-material",body.id),"$","$","$",_list([product]),usage)


def read_usage(reader,usage):
    """A single material profile at the centre of its bounding box."""
    group = reader.record(usage[0],"IFCMATERIALPROFILESET")
    if (group[3] is not None or not isinstance(group[2],tuple) or len(group[2])!=1):
        return None
    item = reader.record(group[2][0],"IFCMATERIALPROFILE")
    profile = reader.record(item[3])
    if profile.name not in SECTIONS:
        return None
    if (usage[1] is not None and (type(usage[1]) is not int or usage[1] not in (5,10))) or usage[2] is not None:
        raise ValueError("Unsupported section cardinal point or extent")
    if profile[0]!=".AREA." or profile[2] is not None:
        raise ValueError("Expected an unshifted material section area")
    material = None if item[2] is None else reader.record(item[2],"IFCMATERIAL")
    return material,(read_section(reader,item[3],profile),usage[1])


def confirm_section(geometry,declared):
    """Accept the parameters only when the complete physical outline agrees."""
    width,depth,spec = declared
    size = geometry["size"]
    if dist((width,depth),size[:2])>1e-8 or geometry.get("cylinder"):
        raise ValueError("IFC material section dimensions disagree with the body")
    if "section_profile" in geometry:
        actual = geometry["section_profile"]
        if actual["shape"]==spec["shape"]=="chs" and (actual.get("name")==spec.get("name")
                and isclose(actual["wall_thickness_m"],spec["wall_thickness_m"],rel_tol=1e-10,abs_tol=1e-12)):
            geometry["section_profile"] = spec
        elif actual!=spec:
            raise ValueError("Inconsistent native IFC section and material section")
        return
    expected = solid(dict(id="check",type="member",origin=[0,0,0],size=size,section_profile=spec))
    rings = contours(expected)
    outline = geometry.get("profile",[(0.,0.),(width,0.),(width,depth),(0.,depth)])
    holes = geometry.get("_bores",[])
    if not same_ring(outline,rings[0]) or len(holes)!=len(rings)-1:
        raise ValueError("IFC section outline disagrees with the assigned profile")
    if holes:
        cut, = holes
        cavity, = expected.recesses
        if (cut.get("cylinder") or cut.get("facets") or dist(cavity.rect[:2],cut["origin"])>1e-8
                or dist(cavity.size,cut["size"])>1e-8):
            raise ValueError("IFC hollow section wall dimensions disagree with the body")
    geometry.pop("_bores",None)
    geometry.pop("profile",None)
    geometry["section_profile"] = spec


def read_section(reader,ref,profile):
    kind = SECTIONS[profile.name]
    spec = dict(shape=kind)
    if profile[1] is not None:
        spec["name"] = profile[1]
    if kind=="chs":
        if len(profile.args)!=5:
            raise ValueError(f"Incorrect field count for {profile.name}")
        diameter = 2*number(profile[3])*reader.factor
        spec["wall_thickness_m"] = number(profile[4])*reader.factor
        return diameter,diameter,spec
    start = 6 if kind in ("angle","rhs") else 7
    fields = profile.args[start:]
    if reader.step.schema=="IFC2X3":
        if profile[2] is None:
            raise ValueError("IFC2X3 section needs an explicit position")
        if kind=="i":
            fields += (None,None)
        if kind in ("angle","tee","channel"):
            # Legacy records may declare the centroid as well as a box
            # centre. It needs a separate check for asymmetric profiles.
            count = 2 if kind=="angle" else 1
            if any(x is not None for x in fields[-count:]):
                raise ValueError("Unverified IFC2X3 section centre of gravity")
            fields = fields[:-count]
    if len(fields)!=len(_EDGES[kind]):
        raise ValueError(f"Incorrect field count for {profile.name}")
    missing = []
    for name,value in zip(_EDGES[kind],fields):
        if value is None:
            missing.append(name)
        elif number(value)!=0:
            raise ValueError(f"{profile.name} {name} requires rounded or tapered geometry")
    if missing:
        spec["unconfirmed"] = missing
        reader.warnings.append(f"#{ref.id} provisional sharp section. Confirm {', '.join(missing)} before analysis.")
    first = number(profile[3])*reader.factor
    second = first if kind=="angle" and profile[4] is None else number(profile[4])*reader.factor
    width,depth = (first,second) if kind in ("i","rhs") else (second,first)
    if kind in ("angle","rhs"):
        spec["wall_thickness_m"] = number(profile[5])*reader.factor
    else:
        spec.update(web_thickness_m=number(profile[5])*reader.factor,
                    flange_thickness_m=number(profile[6])*reader.factor)
    return width,depth,spec


def scale_section(spec,sx,sy):
    if "wall_thickness_m" in spec:
        if not isclose(sx,sy,rel_tol=1e-10):
            raise ValueError("Nonuniform mapping changes the two wall thicknesses")
        spec["wall_thickness_m"] *= sx
    else:
        spec["web_thickness_m"] *= sx
        spec["flange_thickness_m"] *= sy
