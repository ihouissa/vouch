"""SPACE GASS 1420 text draft for spatial members and a single static case."""
import csv
from math import dist,isclose
import re

from ._engineering_exchange import (_SPACE_HEADER,_SPACE_UNITS,_float,_lines,
                                    _num,_sections,_unique)
from ._exchange_geometry import number
from ._spatial_transfer import check_spatial,direction,read_shear,reorder,shear_values,y_point,y_up,z_up


_BASE = {"density_kg_m3","thermal_expansion_per_C"}
_BAR = {"poisson_ratio","torsion_m4","inertia_y_m4","inertia_z_m4"}
_JOINTS = {"FFFFFF":"rigid","FFFRRR":"ball"}


def _values(properties,kind):
    fields = _BASE if kind=="frame" else _BASE|_BAR
    if properties.keys()!=fields:
        raise ValueError("Supply density and thermal expansion for frames. Add section and Poisson data for bars.")
    values = {k:number(properties[k]) for k in sorted(fields)}
    for key,val in values.items():
        if key=="poisson_ratio" and not .01<=val<=.499:
            raise ValueError("Unsupported SPACE GASS Poisson ratio")
        if key!="thermal_expansion_per_C" and val<=0:
            raise ValueError("Expected positive SPACE GASS section or density values")
    return values


def assignments(groups,model,index):
    """Require each source member exactly once. Segments inherit the parent properties."""
    if not isinstance(groups,list) or not 1<=len(groups)<=384:
        raise ValueError("Supply one or more SPACE GASS property groups")
    by_parent = {}
    for key,info in index["members"].items():
        by_parent[info["parent"]] = model["members"][key]["kind"]
    mapped = {}
    for group in groups:
        if (not isinstance(group,dict) or not isinstance(group.get("members"),list)
                or not 1<=len(group["members"])<=384):
            raise ValueError("Supply a list of SPACE GASS member names per property group")
        props = {k:v for k,v in group.items() if k!="members"}
        for uid in group["members"]:
            if not isinstance(uid,str) or uid not in by_parent or uid in mapped:
                raise ValueError("Duplicate or unknown SPACE GASS parent member")
            mapped[uid] = _values(props,by_parent[uid])
            expected = index.get("physical_density_kg_m3",{}).get(uid)
            if expected is not None and not isclose(mapped[uid]["density_kg_m3"],expected,rel_tol=1e-12):
                raise ValueError("SPACE GASS density contradicts the physical profile study")
    if mapped.keys()!=by_parent.keys():
        raise ValueError("Unassigned SPACE GASS parent member")
    return {key:mapped[info["parent"]] for key,info in index["members"].items()}


def _csv(row):
    return ",".join(_num(v) if not isinstance(v,str) else v for v in row)


def _orientation(model,used,key,m):
    """Use a distinct dummy reference node. Avoid coincident nodes in regular grids."""
    a = model["nodes"][m["start"]]
    v = [q-p for p,q in zip(a,y_point(model,m))]
    for step in range(1,len(used)+2):
        point = [p+step*u for p,u in zip(a,v)]
        if all(dist(point,q)>1e-5 for q in used.values()):
            used[key] = point
            return key
    raise ValueError("Cannot place a separate SPACE GASS orientation node")


def space_gass_3d(model,props):
    nodes = dict(model["nodes"])
    sections,materials,members = {},{},[]
    for key,m in model["members"].items():
        other = props[key]
        if m["kind"]=="truss":
            # A normal member released about all three rotations at both
            # ends. No member loads or torsion are allowed on these bars.
            j,iy,iz,ratio = (other[k] for k in ("torsion_m4","inertia_y_m4","inertia_z_m4","poisson_ratio"))
            a,b,orientation = "FFFRRR","FFFRRR","0"
        else:
            j,iy,iz = (m[k] for k in ("torsion_constant","inertia_y","inertia_z"))
            ratio = m["elastic_modulus"]/(2*m["shear_modulus"])-1
            a,b = ("FFFFFF" if joint=="rigid" else "FFFRRR" for joint in m["joints"])
            orientation = _orientation(model,nodes,str(len(nodes)+1),m)
        shape = (m["section_area"],j,iy,iz,*shear_values(m,""))
        elastic = (m["elastic_modulus"],ratio,other["density_kg_m3"],other["thermal_expansion_per_C"])
        s = sections.setdefault(shape,str(len(sections)+1))
        p = materials.setdefault(elastic,str(len(materials)+1))
        members.append(_csv([key,0,orientation,"","N",m["start"],m["end"],s,p,a,b]))
    lines = [_SPACE_HEADER,_SPACE_UNITS,"# Review only. X, Z, -Y. Dummy nodes set member directions.","NODES"]
    lines.extend(_csv([key,*y_up(point)]) for key,point in nodes.items())
    lines.extend(["MEMBERS",*members,"RESTRAINTS"])
    for key,row in model["supports"].items():
        lines.append(key+","+"".join("F" if x else "R" for x in reorder(row)))
    lines.append("SECTIONS")
    lines.extend(_csv([key,"SEC"+key,"","S"+key,*shape,0,1,1,1,1,0])
                 for shape,key in sections.items())
    lines.append("MATERIALS")
    lines.extend(_csv([key,"MAT"+key,*elastic,""]) for elastic,key in materials.items())
    if model["loads"]:
        lines.append("NODELOADS")
        lines.extend(_csv([1,key,*y_up(v[:3]),*y_up(v[3:])]) for key,v in model["loads"].items())
    uniform = []
    for key,m in model["members"].items():
        if "uniform" in m:
            vector = [v for value in y_up(m["uniform"]) for v in (value,value)]
            uniform.append(_csv([1,key,1,"G","%",0,100,*vector]))
    if uniform:
        lines.extend(["MEMBFORCES",*uniform])
    return _lines(lines)


def _physical(groups,points):
    sections,materials = {},{}
    for row in groups["SECTIONS"]:
        if (len(row)!=16 or row[1:4]!=["SEC"+row[0],"","S"+row[0]]
                or row[10:]!=["0","1","1","1","1","0"]):
            raise ValueError("Expected explicit unscaled SPACE GASS section properties")
        areas = None if row[8:10]==["",""] else tuple(_float(v,True) for v in row[8:10])
        _unique(sections,row[0],(*(_float(v,True) for v in row[4:8]),areas))
    for key,label,young,ratio,density,thermal,reserved in groups["MATERIALS"]:
        if label!="MAT"+key or reserved:
            raise ValueError("Expected explicit SPACE GASS elastic material properties")
        _unique(materials,key,(_float(young,True),_float(ratio,True),_float(density,True),_float(thermal)))
    members,supplementary,refs = {},{},set()
    used_sections,used_materials = set(),set()
    for row in groups["MEMBERS"]:
        key,rotation,orient,axis,kind,a,b,s,p,fa,fb = row
        if rotation!="0" or axis or kind!="N" or fa not in _JOINTS or fb not in _JOINTS:
            raise ValueError("Unsupported SPACE GASS orientation, member type or release")
        area,j,iy,iz,areas = sections[s]
        e,ratio,rho,alpha = materials[p]
        used_sections.add(s)
        used_materials.add(p)
        if not .01<=ratio<=.499:
            raise ValueError("Unsupported SPACE GASS Poisson ratio")
        props = dict(density_kg_m3=rho,thermal_expansion_per_C=alpha)
        member = dict(start=a,end=b,elastic_modulus=e,section_area=area)
        if areas:
            read_shear(member,*areas,"SPACE GASS section Ay and Az")
        if fa==fb=="FFFRRR":
            if orient!="0":
                raise ValueError("An axial SPACE GASS bar cannot have an orientation in this profile")
            member["kind"] = "truss"
            props.update(torsion_m4=j,inertia_y_m4=iy,inertia_z_m4=iz,poisson_ratio=ratio)
        else:
            if orient in refs or orient not in points:
                raise ValueError("Expected a separate SPACE GASS direction node")
            refs.add(orient)
            z = direction(points,member,points[orient])
            member.update(kind="frame",reference_z=z,joints=[_JOINTS[fa],_JOINTS[fb]],
                          shear_modulus=e/(2*(1+ratio)),inertia_y=iy,inertia_z=iz,torsion_constant=j)
        _unique(members,key,member)
        supplementary[key] = props
    if used_sections!=sections.keys() or used_materials!=materials.keys():
        raise ValueError("Unused SPACE GASS section or material")
    nodes = {k:p for k,p in points.items() if k not in refs}
    return nodes,members,supplementary


def parse_space_gass_3d(lines):
    clean = [line for line in lines if not line.startswith("#")]
    if clean[:2]!=[_SPACE_HEADER,_SPACE_UNITS]:
        raise ValueError("Expected SPACE GASS 1420 text in SI units")
    headings = ["NODES","MEMBERS","RESTRAINTS","SECTIONS","MATERIALS"]
    headings.extend(name for name in ("NODELOADS","MEMBFORCES") if name in clean)
    groups = _sections(clean[2:],headings,lambda s:[v.strip() for v in next(csv.reader([s],strict=True))])
    if len(groups)<6 or not all(groups.values()):
        raise ValueError("Expected a complete SPACE GASS model and load case")
    if len(groups["NODES"])>544 or len(groups["MEMBERS"])>384:
        raise ValueError("Too many spatial nodes or members")
    points,supports,loads = {},{},{}
    for key,x,y,z in groups["NODES"]:
        _unique(points,key,z_up([_float(v) for v in (x,y,z)]))
    nodes,members,props = _physical(groups,points)
    for key,code in groups["RESTRAINTS"]:
        if not re.fullmatch("[FR]{6}",code):
            raise ValueError("Unsupported SPACE GASS support")
        _unique(supports,key,reorder([c=="F" for c in code]))
    for case,key,fx,fy,fz,mx,my,mz in groups.get("NODELOADS",[]):
        if case!="1":
            raise ValueError("Expected a single SPACE GASS nodal load case")
        _unique(loads,key,z_up(list(map(_float,(fx,fy,fz))))+z_up(list(map(_float,(mx,my,mz)))))
    for row in groups.get("MEMBFORCES",[]):
        if (len(row)!=13 or row[0]!="1" or row[2:7]!=["1","G","%","0","100"]
                or row[7::2]!=row[8::2]):
            raise ValueError("Expected full-length uniform global SPACE GASS forces")
        member = members[row[1]]
        if member["kind"]!="frame" or "uniform" in member:
            raise ValueError("Duplicate or unsupported SPACE GASS member force")
        member["uniform"] = z_up(list(map(_float,row[7::2])))
    model = check_spatial(nodes,members,supports,loads)
    return dict(input=model,supplementary=dict(properties=props),
                scope="One SPACE GASS 1420 draft. Recovered SI units and Z up. "
                      "Normal members released at both ends are treated as axial bars in this subset.")
