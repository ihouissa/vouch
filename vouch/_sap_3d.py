"""SAP2000 S2K tables for one sourced rigid frame case. No recipient process."""
from math import dist,isclose
import re

from ._csi_frames import check_section,csi_angle,csi_axes,csi_reference
from ._engineering_exchange import _float,_lines,_num,_s2k_geometry,_s2k_parts
from ._etabs import _G
from ._exchange_geometry import number
from ._spatial_transfer import check_spatial,read_shear,shear_values

_MATERIAL = "MATERIAL PROPERTIES 01 - GENERAL"
_MECHANICAL = "MATERIAL PROPERTIES 02 - BASIC MECHANICAL PROPERTIES"
_SECTION = "FRAME SECTION PROPERTIES 01 - GENERAL"
_ASSIGN = "FRAME SECTION ASSIGNMENTS"
_ROTATION = "FRAME LOCAL AXES ASSIGNMENTS 1 - TYPICAL"
_SUPPORT = "JOINT RESTRAINT ASSIGNMENTS"
_PATTERN = "LOAD PATTERN DEFINITIONS"
_POINT = "JOINT LOADS - FORCE"
_LINE = "FRAME LOADS - DISTRIBUTED"
_CASE = "LOAD CASE DEFINITIONS"
_STATIC = "CASE - STATIC 1 - LOAD ASSIGNMENTS"
_DOF = ("U1","U2","U3","R1","R2","R3")
_FORCES = ("F1","F2","F3","M1","M2","M3")
_FIELDS = {
    _MATERIAL:"Material Type SymType TempDepend",
    _MECHANICAL:"Material UnitWeight UnitMass E1 G12 U12 A1",
    _SECTION:"SectionName Material Shape t3 t2 Area TorsConst I33 I22 I23 AS2 AS3",
    _ASSIGN:"Frame AutoSelect AnalSect MatProp",
    _ROTATION:"Frame Angle",
    _SUPPORT:"Joint "+" ".join(_DOF),
    _PATTERN:"LoadPat DesignType SelfWtMult",
    _POINT:"Joint LoadPat CoordSys "+" ".join(_FORCES),
    _LINE:"Frame LoadPat CoordSys Type Dir DistType RelDistA RelDistB AbsDistA AbsDistB FOverLA FOverLB",
    _CASE:"Case Type InitialCond DesignType RunCase",
    _STATIC:"Case LoadType LoadName LoadSF",
}
_BASE = {
    _PATTERN:dict(LoadPat="Review",DesignType="Other",SelfWtMult="0"),
    _CASE:dict(Case="Review",Type="LinStatic",InitialCond="Zero",DesignType="Other",RunCase="Yes"),
    _STATIC:dict(Case="Review",LoadType="Load pattern",LoadName="Review",LoadSF="1")
}


def _require(condition,detail):
    if not condition:
        raise ValueError(f"Unsupported S2K frame {detail}")


def _axes(nodes,member):
    return csi_axes(nodes[member["start"]],nodes[member["end"]],"S2K")[1]


def _length(nodes,member):
    return dist(nodes[member["start"]],nodes[member["end"]])


def _topology(nodes,members):
    _require(2<=len(nodes)<=160 and 1<=len(members)<=384,"size")
    points = list(nodes.values())
    for i,p in enumerate(points):
        _require(max(map(abs,p))<=1e5 and all(dist(p,q)>1e-6 for q in points[:i]),"joint extent or separation")
    pairs = {frozenset((m["start"],m["end"])) for m in members.values()}
    _require(len(pairs)==len(members),"duplicate member line")


def _record(row):
    def render(value):
        if isinstance(value,str):
            return f'"{value}"' if " " in value else value
        return _num(value)
    return "   "+"   ".join(f"{k}={render(v)}" for k,v in row.items())


def sap_frame(model,props,version):
    """Write directional loads per actual metre of member, in kN, m, C."""
    check_spatial(**model)
    nodes,members = model["nodes"],model["members"]
    _topology(nodes,members)
    data = {key:[] for key in _FIELDS}
    for key,row in _BASE.items():
        data[key].append(row)
    for k,flags in model["supports"].items():
        data[_SUPPORT].append(dict(Joint=k,**{tag:"Yes" if v else "No" for tag,v in zip(_DOF,flags,strict=True)}))
    for k,loads in model["loads"].items():
        data[_POINT].append(dict(Joint=k,LoadPat="Review",CoordSys="GLOBAL",
                                 **{tag:v/1000 for tag,v in zip(_FORCES,loads,strict=True)}))
    families = {}
    for key,m in members.items():
        values = props[key]
        e,g = m["elastic_modulus"],m["shear_modulus"]
        mass = values["density_kg_m3"]/1000
        material = dict(UnitWeight=mass*_G,UnitMass=mass,E1=e/1000,G12=g/1000,
                        U12=e/(2*g)-1,A1=values["thermal_expansion_per_C"])
        ay,az = shear_values(m)
        section = dict(Shape="General",t3=values["depth_m"],t2=values["width_m"],Area=m["section_area"],
                       TorsConst=m["torsion_constant"],I33=m["inertia_z"],I22=m["inertia_y"],I23=0,AS2=ay,AS3=az)
        mark = (*material.values(),*section.values())
        if mark not in families:
            i = len(families)+1
            mid,sid = f"M{i}",f"S{i}"
            data[_MATERIAL].append(dict(Material=mid,Type="Steel",SymType="Isotropic",TempDepend="No"))
            data[_MECHANICAL].append(dict(Material=mid,**material))
            data[_SECTION].append(dict(SectionName=sid,Material=mid,**section))
            families[mark] = sid
        data[_ASSIGN].append(dict(Frame=key,AutoSelect="N.A.",AnalSect=families[mark],MatProp="Default"))
        x,_,z = _axes(nodes,m)
        data[_ROTATION].append(dict(Frame=key,Angle=csi_angle(x,z,m["reference_z"],"S2K")))
        for axis,q in zip("XYZ",m.get("uniform",[0.,0.,0.]),strict=True):
            if q:
                data[_LINE].append(dict(Frame=key,LoadPat="Review",CoordSys="GLOBAL",Type="Force",Dir=axis,
                                        DistType="RelDist",RelDistA=0,RelDistB=1,AbsDistA=0,
                                        AbsDistB=_length(nodes,m),FOverLA=q/1000,FOverLB=q/1000))
    lines = _s2k_geometry(model,version,spatial=True)
    for title,records in data.items():
        lines.append(f'TABLE:  "{title}"')
        lines.extend(map(_record,records))
    return _lines([*lines,"END TABLE DATA"])


def _map(records,label):
    result = {row[label]:row for row in records}
    _require(len(result)==len(records),f"duplicate {label}")
    return result


def _properties(data):
    materials = _map(data[_MATERIAL],"Material")
    mechanics = _map(data[_MECHANICAL],"Material")
    _require(1<=len(materials)<=384 and materials.keys()==mechanics.keys() and
             len(data[_SECTION])==len(materials),"material assignments")
    sections = {}
    for row in data[_SECTION]:
        sid,mid = row["SectionName"],row["Material"]
        _require(re.fullmatch("S[1-9][0-9]{0,2}",sid) and sid not in sections and
                 mid=="M"+sid[1:] and mid in materials,"section identity")
        _require(materials[mid]==dict(Material=mid,Type="Steel",SymType="Isotropic",TempDepend="No"),"material type")
        _require(row["Shape"]=="General" and _float(row["I23"])==0,"section type or non-principal axes")
        m = mechanics[mid]
        w,mass,e,g,u = (_float(m[k],True) for k in ("UnitWeight","UnitMass","E1","G12","U12"))
        _require(isclose(w,mass*_G,rel_tol=1e-12),"weight and density")
        _require(isclose(e/(2*g),1+u,rel_tol=1e-12),"isotropic moduli")
        fields = dict(kind="frame",joints=["rigid","rigid"],elastic_modulus=number(e*1000),
                      shear_modulus=number(g*1000),section_area=_float(row["Area"],True),
                      inertia_y=_float(row["I22"],True),inertia_z=_float(row["I33"],True),
                      torsion_constant=_float(row["TorsConst"],True))
        read_shear(fields,_float(row["AS2"]),_float(row["AS3"]),"SAP2000 frame section AS2 and AS3")
        values = dict(material="Steel",depth_m=_float(row["t3"],True),width_m=_float(row["t2"],True),
                      density_kg_m3=number(mass*1000),thermal_expansion_per_C=_float(m["A1"]))
        check_section(fields,values,"S2K")
        sections[sid] = fields,values
    return sections


def _members(nodes,lines,data):
    sections = _properties(data)
    assigned = _map(data[_ASSIGN],"Frame")
    rotations = _map(data[_ROTATION],"Frame")
    _require(assigned.keys()==rotations.keys()==lines.keys(),"axis or section assignments")
    _require({v["AnalSect"] for v in assigned.values()}==sections.keys(),"unassigned section")
    members,properties = {},{}
    for key,line in lines.items():
        row = assigned[key]
        _require(row["AutoSelect"]=="N.A." and row["MatProp"]=="Default","section overrides")
        fields,values = sections[row["AnalSect"]]
        _,y,z = _axes(nodes,line)
        ref = csi_reference(y,z,_float(rotations[key]["Angle"]),"S2K")
        members[key] = dict(line,**fields,reference_z=ref)
        properties[key] = dict(values)
    return members,properties


def _actions(data,nodes,members):
    supports,loads = {},{}
    for key,row in _map(data[_SUPPORT],"Joint").items():
        _require(all(row[k] in ("Yes","No") for k in _DOF),"restraint flags")
        supports[key] = [row[k]=="Yes" for k in _DOF]
    for key,row in _map(data[_POINT],"Joint").items():
        _require(row["LoadPat"]=="Review" and row["CoordSys"]=="GLOBAL","joint force pattern or axes")
        loads[key] = [number(1000*_float(row[k])) for k in _FORCES]
        _require(any(loads[key]),"zero joint action")
    for row in data[_LINE]:
        key,axis = row["Frame"],row["Dir"]
        _require(key in members and axis in ("X","Y","Z") and row["LoadPat"]=="Review"
                 and row["CoordSys"]=="GLOBAL" and row["Type"]=="Force","uniform load basis")
        m = members[key]
        _require(row["DistType"]=="RelDist" and _float(row["RelDistA"])==0 and _float(row["RelDistB"])==1
                 and _float(row["AbsDistA"])==0 and isclose(_float(row["AbsDistB"]),_length(nodes,m),rel_tol=1e-11),
                 "uniform load extent")
        i = "XYZ".index(axis)
        q = _float(row["FOverLA"])
        actions = m.setdefault("uniform",[0.,0.,0.])
        _require(q and q==_float(row["FOverLB"]) and not actions[i],"zero, tapered or duplicate line load")
        actions[i] = number(1000*q)
    _require(loads or data[_LINE],"empty load case")
    return supports,loads


def parse_sap_frame(lines):
    nodes,edges,version,data = _s2k_parts(lines,spatial=True,other=_FIELDS)
    _topology(nodes,edges)
    for group,rows in data.items():
        names = set(_FIELDS[group].split())
        _require(all(row.keys()==names for row in rows),f"fields in {group}")
    for key,record in _BASE.items():
        _require(data[key]==[record],"pattern, self-weight or linear static case")
    members,properties = _members(nodes,edges,data)
    supports,loads = _actions(data,nodes,members)
    model = check_spatial(nodes,members,supports,loads)
    return dict(input=model,supplementary=dict(sap_version=version,properties=properties),
                scope="S2K draft for rigid steel members, XYZ uniform loads, six joint actions and explicit "
                      "restraints. One linear static case. No recipient or code validation.")
