"""One reviewed, transverse analytical frame linked to its physical IFC envelopes."""
from math import dist

from ._exchange_geometry import IDENTITY, solids, transform
from ._step_write import _list, _real, _text

# Plane local +X = project +Y, local +Y = project +Z. Member local +Z is
# the project +X direction, normal to the frame plane.
_PLANE = (IDENTITY[1],IDENTITY[2],IDENTITY[0])
_SECTIONS = {
    "section_area":("SectionArea","IFCAREAMEASURE",".AREAUNIT."),
    "inertia":("InPlaneSecondMoment","IFCMOMENTOFINERTIAMEASURE",".MOMENTOFINERTIAUNIT."),
    "elastic_modulus":("ElasticModulus","IFCMODULUSOFELASTICITYMEASURE",".MODULUSOFELASTICITYUNIT."),
}
_DERIVED = {
    ".LINEARFORCEUNIT.":{".FORCEUNIT.":1,".LENGTHUNIT.":-1},
    ".MOMENTOFINERTIAUNIT.":{".LENGTHUNIT.":4},
    ".MODULUSOFELASTICITYUNIT.":{".FORCEUNIT.":1,".LENGTHUNIT.":-2},
}


def _check_axis(body,points):
    kind = body.element["type"]
    if kind not in ("column","rafter") or body.shape != "rectangle" or body.voids:
        raise ValueError("Expected an intact rectangular column or rafter envelope")
    index = 2 if kind == "column" else 1
    centre = [v/2 for v in body.size]
    ends = []
    for u in (0.,body.size[index]):
        centre[index] = u
        ends.append(transform(body.origin,body.axes,centre))
    if min(max(dist(a,b) for a,b in zip(ends,order)) for order in (points,points[::-1])) > 1e-7:
        raise ValueError(f"{body.id}: analytical axis disagrees with physical member")


def structural_ifc_bytes(model,frame_id):
    """Require the specific physical frame to which the plane study applies."""
    from ._engineering_exchange import _portal
    from ._ifc import _build_ifc

    portal = _portal(model)
    chosen = [f for f in portal["physical_frames"] if f["frame_id"]==frame_id]
    if not isinstance(frame_id,str) or len(chosen) != 1:
        raise ValueError("Choose one existing physical frame ID")
    x = chosen[0]["x_m"]
    by_id = {b.id:b for b in solids(model)}
    points = {n:(x,y,z) for n,(y,z) in portal["nodes"].items()}
    selected = []
    for n,m in portal["members"].items():
        uid = chosen[0]["members"][n]
        selected.append(by_id[uid])
        m["physical_id"] = uid
    study = dict(portal,x=x,points=points,frame_id=frame_id)
    # Keep the project identity. This file contains only the linked products.
    project = {k:model[k] for k in ("project_id","ifc_project_guid","site","building","storeys","map_conversion")
               if k in model}
    selected_types = {b.element.get("ifc_type_guid") for b in selected}
    if model.get("ifc_types"):
        project["ifc_types"] = {k:v for k,v in model["ifc_types"].items() if k in selected_types}
    return _build_ifc(project,selected,study)


def add_units(f,refs):
    force = f.add("IFCSIUNIT","*",".FORCEUNIT.","$",".NEWTON.")
    units = {".LENGTHUNIT.":refs[0],".AREAUNIT.":refs[1],".FORCEUNIT.":force}
    refs.append(force)
    for kind,exponents in _DERIVED.items():
        elements = [f.distinct("IFCDERIVEDUNITELEMENT",units[key],str(exponent))
                    for key,exponent in exponents.items()]
        units[kind] = f.add("IFCDERIVEDUNIT",_list(elements),kind,"$")
        refs.append(units[kind])
    return units


def _representation(f,context,kind,item):
    rep = f.add("IFCTOPOLOGYREPRESENTATION",context,"'Reference'",_text(kind),_list([item]))
    return f.add("IFCPRODUCTDEFINITIONSHAPE","$","$",_list([rep]))


def _section(f,key,member,product,units):
    props = []
    for field,(label,measure,unit) in _SECTIONS.items():
        value = measure+"("+_real(member[field])+")"
        props.append(f.add("IFCPROPERTYSINGLEVALUE",_text(label),"$",value,units[unit]))
    pset = f.add("IFCPROPERTYSET",f.guid("study-section",key),"$","'Vouch_Section'","$",_list(props))
    f.add("IFCRELDEFINESBYPROPERTIES",f.guid("study-terms",key),"$","$","$",_list([product]),pset)


def _condition(f,support):
    if support is None:
        return "$"
    horizontal,vertical,rotation = ["IFCBOOLEAN(.T.)" if constrained else "IFCBOOLEAN(.F.)"
                                    for constrained in support]
    # Other DOFs are outside this 2D model. Do not invent bracing.
    return f.add("IFCBOUNDARYNODECONDITION","'In plane only'","$",horizontal,vertical,rotation,"$","$")


def add_portal(f,context,building,units,products,study):
    frame = study["frame_id"]
    shared = f.placement()
    plane = f.axis((study["x"],0.,0.),_PLANE)
    case = f.add("IFCSTRUCTURALLOADCASE",f.guid("study-case",frame),"$","'Vertical line load'","$","$",
                 ".LOAD_CASE.",".NOTDEFINED.",".NOTDEFINED.","1.","$","(0.,0.,0.)")
    analysis = f.add("IFCSTRUCTURALANALYSISMODEL",f.guid("study",frame),"$",_text(frame),
                     _text(study["scope"]),"$",".IN_PLANE_LOADING_2D.",plane,_list([case]),"$",shared)
    f.add("IFCRELSERVICESBUILDINGS",f.guid("study-building",frame),"$","$","$",analysis,_list([building]))
    nodes,vertices,items,actions = {},{},[],[]
    for label,n in study["node_ids"].items():
        vertices[n] = f.add("IFCVERTEXPOINT",f.point(study["points"][n]))
        rep = _representation(f,context,"Vertex",vertices[n])
        condition = _condition(f,study["supports"].get(n))
        nodes[n] = f.add("IFCSTRUCTURALPOINTCONNECTION",f.guid("study-node",[frame,label]),"$",
                         _text(label),"$","$",shared,rep,condition,"$")
        items.append(nodes[n])
    for m in study["members"].values():
        key = (frame,m["name"])
        ends = [m["start"],m["end"]]
        edge = f.add("IFCEDGE",vertices[ends[0]],vertices[ends[1]])
        rep = _representation(f,context,"Edge",edge)
        item = f.add("IFCSTRUCTURALCURVEMEMBER",f.guid("study-axis",key),"$",_text(m["name"]),"$","$",
                     shared,rep,".RIGID_JOINED_MEMBER.",f.direction(_PLANE[2]))
        items.append(item)
        _section(f,key,m,item,units)
        f.add("IFCRELASSIGNSTOPRODUCT",f.guid("study-product",key),"$","'Context'","$",_list([item]),"$",
              products[m["physical_id"]])
        for n in ends:
            f.add("IFCRELCONNECTSSTRUCTURALMEMBER",f.guid("study-end",[key,n]),"$","$","$",
                  item,nodes[n],"$","$","$","$")
        if "uniform" in m:
            force = f.add("IFCSTRUCTURALLOADLINEARFORCE","'N per metre'","$","$",_real(m["uniform"][1]),"$","$","$")
            action = f.add("IFCSTRUCTURALCURVEACTION",f.guid("study-action",key),"$",_text(m["name"]),"$","$",
                           shared,"$",force,".GLOBAL_COORDS.","$",".TRUE_LENGTH.",".CONST.")
            actions.append(action)
            f.add("IFCRELCONNECTSSTRUCTURALACTIVITY",f.guid("study-load",key),"$","$","$",item,action)
    f.add("IFCRELASSIGNSTOGROUP",f.guid("study-items",frame),"$","$","$",_list(items),"$",analysis)
    f.add("IFCRELASSIGNSTOGROUP",f.guid("study-actions",frame),"$","$","$",_list(actions),"$",case)
