"""STAAD SPACE review draft for a single solved spatial load case."""
from ._engineering_exchange import _float,_lines,_num,_sections,_unique
from ._exchange_geometry import number
from ._spatial_transfer import check_spatial,direction,read_shear,reorder,shear_mode,shear_values,y_point,y_up,z_up

_DOF = ("FX","FY","FZ","MX","MY","MZ")
_AXES = ("GX","GY","GZ")
_HEADER = ["STAAD SPACE VOUCH REVIEW ONLY","UNIT METER KN","SET SHEAR"]
_GROUPS = ["JOINT COORDINATES","MEMBER INCIDENCES","MEMBER PROPERTY","DEFINE MATERIAL START",
           "END DEFINE MATERIAL","CONSTANTS","MEMBER TRUSS","MEMBER RELEASE","SUPPORTS",
           "LOAD 1 SPATIAL","JOINT LOAD","MEMBER LOAD"]
_OPTIONAL = {"MEMBER TRUSS","MEMBER RELEASE","JOINT LOAD","MEMBER LOAD"}


def _join(values):
    return " ".join(map(_num,values))


def _wrapped(line):
    """Keep each physical line within the 79-character input width."""
    while len(line)>79:
        cut = line.rfind(" ",0,78)
        if cut<1:
            raise ValueError("STAAD field exceeds the input width")
        yield line[:cut]+" -"
        line = line[cut+1:]
    yield line


def _restraint(flags):
    released = [d for d,f in zip(_DOF,reorder(flags)) if not f]
    if not released:
        return "FIXED"
    if released==list(_DOF[3:]):
        return "PINNED"
    return "FIXED BUT "+" ".join(released)


def staad_space(model):
    shear = shear_mode(model["members"])
    header = _HEADER[:2] if shear else _HEADER
    lines = [*header,"JOINT COORDINATES"]
    lines.extend(f"{uid} {_join(y_up(p))}" for uid,p in model["nodes"].items())
    lines.append("MEMBER INCIDENCES")
    lines.extend(f"{uid} {m['start']} {m['end']}" for uid,m in model["members"].items())
    lines.append("MEMBER PROPERTY")
    materials,assignments,braces,releases = {},[],[],[]
    for uid,m in model["members"].items():
        line = f"{uid} PRIS AX {_num(m['section_area'])}"
        if m["kind"]=="frame":
            line += (f" IX {_num(m['torsion_constant'])} IY {_num(m['inertia_y'])}"
                     f" IZ {_num(m['inertia_z'])}")
            if shear:
                ay,az = shear_values(m)
                line += f" AY {_num(ay)} AZ {_num(az)}"
            for key,end in zip(m["joints"],("START","END")):
                if key=="ball":
                    releases.append(f"{uid} {end} MX MY MZ")
            point = y_up(y_point(model,m))
            assignments.append(f"REF {_join(point)} MEMBER {uid}")
        else:
            braces.append(uid)
        props = (m["elastic_modulus"],m.get("shear_modulus"))
        name = materials.setdefault(props,f"P{len(materials)+1}")
        assignments.append(f"MATERIAL {name} MEMBER {uid}")
        lines.append(line)
    lines.append("DEFINE MATERIAL START")
    for (e,g),name in materials.items():
        lines.extend((f"ISOTROPIC {name}",f"E {_num(e/1000)}"))
        if g is not None:
            lines.append(f"G {_num(g/1000)}")
    lines.extend(("END DEFINE MATERIAL","CONSTANTS",*assignments))
    if braces:
        lines.extend(("MEMBER TRUSS",*braces))
    if releases:
        lines.extend(("MEMBER RELEASE",*releases))
    lines.append("SUPPORTS")
    lines.extend(f"{uid} {_restraint(flags)}" for uid,flags in model["supports"].items())
    lines.append("LOAD 1 SPATIAL")
    if model["loads"]:
        lines.append("JOINT LOAD")
        for uid,v in model["loads"].items():
            components = y_up(v[:3])+y_up(v[3:])
            parts = [f"{d} {_num(q/1000)}" for d,q in zip(_DOF,components) if q]
            lines.append(uid+" "+" ".join(parts))
    uniform = []
    for uid,m in model["members"].items():
        if "uniform" in m:
            uniform.extend(f"{uid} UNI {d} {_num(q/1000)}"
                           for d,q in zip(_AXES,y_up(m["uniform"])) if q)
    if uniform:
        lines.extend(("MEMBER LOAD",*uniform))
    lines.append("FINISH")
    return _lines([part for line in lines for part in _wrapped(line)])


def _logical(lines):
    prefix = ""
    for line in lines:
        if len(line)>79:
            raise ValueError("STAAD line exceeds 79 characters")
        if line.startswith("*") and not prefix:
            continue
        if ";" in line or line.startswith("*"):
            raise ValueError("Unexpected combined STAAD records")
        if len(prefix)>256:
            raise ValueError("Too many STAAD continuation lines")
        line = prefix+" ".join(line.upper().split())
        if line.endswith(" -"):
            prefix = line[:-1]
        else:
            yield line
            prefix = ""
    if prefix:
        raise ValueError("Unfinished STAAD continuation")


def _force(v,positive=False):
    return number(_float(v,positive)*1000)


def _materials(rows):
    result = {}
    name = None
    for key,value in rows:
        if key=="ISOTROPIC":
            name = value
            if name in result or not name.isalnum() or not name[0].isalpha() or len(name)>12:
                raise ValueError("Duplicate or invalid STAAD material name")
            result[name] = {}
        elif key in ("E","G") and name and key not in result[name]:
            result[name][key] = _force(value,True)
        else:
            raise ValueError("Invalid STAAD material property")
    return result


def _restraints(row):
    if row==["FIXED"]:
        return [True]*6
    if row==["PINNED"]:
        return [True]*3+[False]*3
    if (row[:2]!=["FIXED","BUT"] or len(row)<3 or len(set(row[2:]))!=len(row)-2
            or not set(row[2:])<=set(_DOF)):
        raise ValueError("Unsupported STAAD restraint")
    return reorder([d not in row[2:] for d in _DOF])


def _members(groups,nodes,shear):
    members,sections,truss = {},{},set()
    for key,a,b in groups["MEMBER INCIDENCES"]:
        _unique(members,key,dict(start=a,end=b))
    for key, in groups.get("MEMBER TRUSS",[]):
        if key not in members or key in truss:
            raise ValueError("Invalid or repeated STAAD truss member")
        truss.add(key)
    for key,profile,ax,area,*rest in groups["MEMBER PROPERTY"]:
        if (profile,ax)!=("PRIS","AX"):
            raise ValueError("Expected prismatic member properties")
        entry = dict(section_area=_float(area,True))
        if key in truss:
            if rest:
                raise ValueError("Expected an axial member area only")
            entry.update(kind="truss")
        else:
            fields = ["IX","IY","IZ"]+(["AY","AZ"] if shear else [])
            if len(rest)!=2*len(fields) or rest[::2]!=fields:
                raise ValueError("Missing STAAD stiffness properties or inconsistent SET SHEAR")
            j,iy,iz = [_float(v,True) for v in rest[1:6:2]]
            entry.update(kind="frame",torsion_constant=j,inertia_y=iy,inertia_z=iz,joints=["rigid","rigid"])
            if shear:
                read_shear(entry,_float(rest[7],True),_float(rest[9],True),"STAAD PRIS AY and AZ")
        _unique(sections,key,entry)
    if sections.keys()!=members.keys():
        raise ValueError("Incomplete STAAD section assignments")
    material = _materials(groups["DEFINE MATERIAL START"])
    assigned,refs = {},{}
    for row in groups["CONSTANTS"]:
        if len(row)==4 and row[0]=="MATERIAL" and row[2]=="MEMBER":
            _unique(assigned,row[3],row[1])
        elif len(row)==6 and row[0]=="REF" and row[4]=="MEMBER":
            _unique(refs,row[5],z_up([_float(a) for a in row[1:4]]))
        else:
            raise ValueError("Unsupported STAAD constants")
    if (members.keys()!=assigned.keys() or set(assigned.values())!=material.keys()
            or refs.keys()!=members.keys()-truss):
        raise ValueError("Incomplete material or member orientation assignment")
    for key,m in members.items():
        m.update(sections[key])
        values = material[assigned[key]]
        if set(values)!=({"E"} if key in truss else {"E","G"}):
            raise ValueError("Missing or excessive material properties")
        m["elastic_modulus"] = values["E"]
        if key not in truss:
            m.update(shear_modulus=values["G"],reference_z=direction(nodes,m,refs[key]))
    for key,end,*dofs in groups.get("MEMBER RELEASE",[]):
        if key in truss or dofs!=["MX","MY","MZ"] or end not in ("START","END"):
            raise ValueError("Expected a full spherical release on a frame member")
        side = 0 if end=="START" else 1
        if members[key]["joints"][side]=="ball":
            raise ValueError("Repeated member release")
        members[key]["joints"][side] = "ball"
    return members


def parse_staad_space(lines):
    clean = list(_logical(lines))
    if clean[:1]==["STAAD SPACE PROVEN REVIEW ONLY"]:
        clean[0]=_HEADER[0]
    shear = clean[:3]!=_HEADER
    if clean[:2]!=_HEADER[:2] or clean[-1:]!=["FINISH"]:
        raise ValueError("Expected STAAD SPACE in metres and kN")
    included = set(clean)
    sections = [name for name in _GROUPS if name in included or name not in _OPTIONAL]
    groups = _sections(clean[2 if shear else 3:-1],sections,str.split)
    for key,rows in groups.items():
        if bool(rows)!=(key not in ("END DEFINE MATERIAL","LOAD 1 SPATIAL")):
            raise ValueError("Unexpected or missing STAAD input rows")
    nodes,supports,loads = {},{},{}
    for key,x,y,z in groups["JOINT COORDINATES"]:
        _unique(nodes,key,z_up([_float(v) for v in (x,y,z)]))
    members = _members(groups,nodes,shear)
    if shear!=shear_mode(members):
        raise ValueError("Expected explicit STAAD shear properties or SET SHEAR")
    for key,*codes in groups["SUPPORTS"]:
        _unique(supports,key,_restraints(codes))
    for key,*fields in groups.get("JOINT LOAD",[]):
        if not fields or len(fields)%2:
            raise ValueError("Expected nodal force and moment components")
        axes = fields[::2]
        if set(axes)-set(_DOF) or len(axes)!=len(set(axes)):
            raise ValueError("Invalid STAAD nodal force axes")
        values = dict(zip(axes,map(_force,fields[1::2])))
        components = [values.get(d,0.) for d in _DOF]
        _unique(loads,key,z_up(components[:3])+z_up(components[3:]))
    uniform = {}
    for key,kind,d,value in groups.get("MEMBER LOAD",[]):
        if (kind!="UNI" or d not in _AXES or members[key]["kind"]!="frame"
                or d in uniform.setdefault(key,{})):
            raise ValueError("Expected distinct full-length global frame forces")
        uniform[key][d] = _force(value)
    for key,values in uniform.items():
        members[key]["uniform"] = z_up([values.get(d,0.) for d in _AXES])
    if not (loads or uniform):
        raise ValueError("Expected one nonempty spatial load case")
    model = check_spatial(nodes,members,supports,loads)
    return dict(input=model,supplementary={},scope="One spatial case. Recovered SI units and Z up. "
                "Axial bars use EA only. No recipient solve or design checks.")
