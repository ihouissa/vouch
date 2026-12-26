"""IFC4 analytical topology for explicitly modelled section profiles in three dimensions."""
from ._ifc_structural import _representation,add_units
from ._ifc_work_cost import _attributes
from ._step_write import _list,_real,_text

EXTRA_UNITS = {
    ".SHEARMODULUSUNIT.":{".FORCEUNIT.":1,".LENGTHUNIT.":-2},
    ".TORQUEUNIT.":{".FORCEUNIT.":1,".LENGTHUNIT.":1},
}
_AREA = ("IFCAREAMEASURE",".AREAUNIT.")
_INERTIA = ("IFCMOMENTOFINERTIAMEASURE",".MOMENTOFINERTIAUNIT.")
MEMBER_TYPES = {"frame":".RIGID_JOINED_MEMBER.","truss":".PIN_JOINED_MEMBER."}
COMMON = {
    "section_area":("SectionArea",*_AREA),
    "elastic_modulus":("ElasticModulus","IFCMODULUSOFELASTICITYMEASURE",".MODULUSOFELASTICITYUNIT."),
}
FRAME = {
    "inertia_y":("InertiaY",*_INERTIA),"inertia_z":("InertiaZ",*_INERTIA),
    "torsion_constant":("TorsionConstant",*_INERTIA),
    "shear_modulus":("ShearModulus","IFCSHEARMODULUSMEASURE",".SHEARMODULUSUNIT."),
}
SHEAR = {"y":("ShearAreaY",*_AREA),"z":("ShearAreaZ",*_AREA)}
REGULAR = ("operation","revision","source","input_sha256","basis_sha256")
SELECTION = ("combination","combination_source")
TRACE = "Vouch_FrameBasis"
FACTORS = "Vouch_LoadFactors"
SECTION = "Vouch_Section"
TITLE = "Spatial frame study"
ACTION = "Applied actions"
SCOPE = ("Explicit profile axes and linear reference actions. Review source stiffness, connections, "
         "selected factors and restraints. No implicit self-weight or approval.")


def spatial_units(f,refs):
    units = add_units(f,refs)
    for kind,exponents in EXTRA_UNITS.items():
        components = [f.distinct("IFCDERIVEDUNITELEMENT",units[k],str(n)) for k,n in exponents.items()]
        units[kind] = f.add("IFCDERIVEDUNIT",_list(components),kind,"$")
        refs.append(units[kind])
    return units


def _support(f,fields,name):
    values = ["IFCBOOLEAN(.T.)" if flag else "IFCBOOLEAN(.F.)" for flag in fields]
    return f.distinct("IFCBOUNDARYNODECONDITION",_text(name),*values)


def _section(f,item,uid,member,units,limits):
    props = []
    def prop(name,value,unit="$"):
        props.append(f.add("IFCPROPERTYSINGLEVALUE",_text(name),"$",value,unit))
    def measured(row,table):
        for key,(name,kind,unit) in table.items():
            prop(name,kind+"("+_real(row[key])+")",units[unit])
    measured(member,COMMON)
    if member["kind"]=="frame":
        measured(member,FRAME)
        if shear := member.get("shear_areas_m2"):
            measured(shear,SHEAR)
            prop("ShearAreaSource","IFCTEXT("+_text(shear["source"])+")")
    for name,value in zip(("StartRatio","EndRatio"),limits,strict=True):
        prop(name,"IFCRATIOMEASURE("+_real(value)+")")
    record = f.add("IFCPROPERTYSET",f.guid("space-section",uid),"$",_text(SECTION),"$",_list(props))
    f.add("IFCRELDEFINESBYPROPERTIES",f.guid("space-fields",uid),"$","$","$",_list([item]),record)


def _action(f,placement,case,uid,target,values,*,line):
    scope = [case,"member" if line else "node",uid]
    if line:
        force = f.add("IFCSTRUCTURALLOADLINEARFORCE","'N per metre'",*map(_real,values),"$","$","$")
        entity,other = "IFCSTRUCTURALCURVEACTION",(".TRUE_LENGTH.",".CONST.")
    else:
        force = f.add("IFCSTRUCTURALLOADSINGLEFORCE","'N and N m'",*map(_real,values))
        entity,other = "IFCSTRUCTURALPOINTACTION",()
    action = f.add(entity,f.guid("space-action",scope),"$",_text(uid),"$","$",placement,"$",
                   force,".GLOBAL_COORDS.","$",*other)
    f.add("IFCRELCONNECTSSTRUCTURALACTIVITY",f.guid("space-load",scope),"$","$","$",target,action)
    return action


def write_spatial(f,context,building,units,products,study):
    """Use the same vertex for each connected end. Keep the physical product unsplit."""
    placement = f.placement()
    data,links,metadata = (study[k] for k in ("input","links","basis"))
    case = metadata.get("combination",ACTION)
    load = f.add("IFCSTRUCTURALLOADCASE",f.guid("space-case",case),"$",_text(case),"$","$",
                 ".LOAD_CASE.",".NOTDEFINED.",".NOTDEFINED.","1.","$","(0.,0.,0.)")
    analysis = f.add("IFCSTRUCTURALANALYSISMODEL",f.guid("space-analysis",TITLE),"$",_text(TITLE),_text(SCOPE),
                     "$",".LOADING_3D.","$",_list([load]),"$",placement)
    f.add("IFCRELSERVICESBUILDINGS",f.guid("space-building",TITLE),"$","$","$",analysis,_list([building]))
    _attributes(f,analysis,TRACE,TITLE,metadata)
    if study["factors"]:
        _attributes(f,load,FACTORS,case,study["factors"])
    vertices,nodes,items,actions = {},{},[],[]
    for uid,coordinates in sorted(data["nodes"].items()):
        vertex = f.add("IFCVERTEXPOINT",f.point(coordinates))
        vertices[uid] = vertex
        rep = _representation(f,context,"Vertex",vertex)
        condition = "$"
        if uid in data["supports"]:
            condition = _support(f,data["supports"][uid],"Global support")
        node = f.add("IFCSTRUCTURALPOINTCONNECTION",f.guid("space-node",uid),"$",_text(uid),"$","$",
                     placement,rep,condition,"$")
        nodes[uid] = node
        items.append(node)
        if uid in data["loads"]:
            actions.append(_action(f,placement,case,uid,node,data["loads"][uid],line=False))
    for uid,member in sorted(data["members"].items()):
        link = links[uid]
        ends = [member[k] for k in ("start","end")]
        edge = f.add("IFCEDGE",*(vertices[k] for k in ends))
        rep = _representation(f,context,"Edge",edge)
        item = f.add("IFCSTRUCTURALCURVEMEMBER",f.guid("space-member",uid),"$",_text(uid),"$","$",
                     placement,rep,MEMBER_TYPES[member["kind"]],f.direction(link["axis_z"]))
        items.append(item)
        _section(f,item,uid,member,units,link["fraction"])
        f.add("IFCRELASSIGNSTOPRODUCT",f.guid("space-physical",uid),"$","'Context'","$",_list([item]),"$",
              products[link["physical_id"]])
        for name,joint in zip(ends,member.get("joints",["ball","ball"]),strict=True):
            condition = _support(f,[True]*3+[joint=="rigid"]*3,"Member end")
            f.add("IFCRELCONNECTSSTRUCTURALMEMBER",f.guid("space-end",[uid,name]),"$","$","$",
                  item,nodes[name],condition,"$","$","$")
        if "uniform" in member:
            actions.append(_action(f,placement,case,uid,item,member["uniform"],line=True))
    f.add("IFCRELASSIGNSTOGROUP",f.guid("space-items",TITLE),"$","$","$",_list(items),"$",analysis)
    if actions:
        f.add("IFCRELASSIGNSTOGROUP",f.guid("space-actions",case),"$","$","$",_list(actions),"$",load)
