"""Bounded ETABS E2K review for rigid spatial frames and one static case."""
from math import dist
import re

from ._engineering_exchange import _float,_lines,_num,_settings
from ._etabs import _G,_groups,_properties,_require,_table
from ._csi_frames import check_section,csi_angle,csi_axes,csi_reference
from ._exchange_geometry import number
from ._spatial_transfer import check_spatial,shear_values

_GROUPS = ("PROGRAM INFORMATION","CONTROLS","STORIES - IN SEQUENCE FROM TOP","MATERIAL PROPERTIES",
           "FRAME SECTIONS","POINT COORDINATES","LINE CONNECTIVITIES","POINT ASSIGNS","LINE ASSIGNS",
           "LOAD PATTERNS","POINT OBJECT LOADS","FRAME OBJECT LOADS","LOAD CASES")
_CONTROL = [["UNITS","KN","M","C"],["TITLE1","VOUCH SPATIAL REVIEW ONLY"]]
_PATTERN = [["LOADPATTERN","Review","TYPE","Other","SELFWEIGHT","0"]]
_CASE = [["LOADCASE","Review","TYPE","Linear Static","INITCOND","PRESET"],
         ["LOADCASE","Review","LOADPAT","Review","SF","1"]]
_FIXITIES = ("UX","UY","UZ","RX","RY","RZ")
_AXES = ("FX","FY","FZ","MX","MY","MZ")
_LINE = {"BEAM":"B","BRACE":"D","COLUMN":"C"}


def _validate_positions(points,heights):
    _require(1<=len(points)<=160 and 1<=len(heights)<=160,"plan or story count")
    _require(all(max(map(abs,xy))<=1e5 for xy in points) and max(map(abs,heights))<=1e5,"model extents")
    for i,p in enumerate(points):
        _require(all(dist(p,q)>1e-6 for q in points[:i]),"coincident or ambiguous plan points")
    _require(all(q-p>1e-6 for p,q in zip(heights,heights[1:])),"coincident or unordered stories")


def _label(point,story):
    return f"{point}@{story}"


def etabs_geometry(model):
    """Use actual E2K joint keys. Record any start/end reversals in the transfer index."""
    check_spatial(**model)
    nodes = model["nodes"]
    heights = sorted({p[2] for p in nodes.values()})
    plan = sorted({tuple(p[:2]) for p in nodes.values()})
    _validate_positions(plan,heights)
    levels = ["Base",*(f"S{i}" for i in range(1,len(heights)))]
    points = {p:str(n) for n,p in enumerate(plan,1)}
    index = {uid:dict(point=points[tuple(p[:2])],story=levels[heights.index(p[2])]) for uid,p in nodes.items()}
    labels = {k:_label(v["point"],v["story"]) for k,v in index.items()}
    _require(len(set(labels.values()))==len(labels),"coincident nodes")
    assigned,members,seen = {},{},set()
    for key,m in model["members"].items():
        _require(m["kind"]=="frame" and list(m["joints"])==["rigid","rigid"],"truss or end release")
        if m.get("uniform"):
            _require(not any(m["uniform"][:2]),"nonvertical line load")
        i,j = m["start"],m["end"]
        def order(uid):
            x,y,z = nodes[uid]
            return z,x,y
        rev = order(j)<order(i)
        if rev:
            i,j = j,i
        _require((i,j) not in seen,"duplicate line")
        seen.add((i,j))
        offset = levels.index(index[j]["story"])-levels.index(index[i]["story"])
        _require(offset in (0,1),"member across multiple storeys")
        kind,(x,_,z) = csi_axes(nodes[i],nodes[j],"E2K")
        ref = m["reference_z"]
        angle = csi_angle(x,z,ref,"E2K")
        assigned[key] = dict(line=_LINE[kind]+key,kind=kind,story=index[j]["story"],offset=offset,
                             start=index[i]["point"],end=index[j]["point"],reversed=rev,angle_deg=angle)
        members[key] = dict(m,start=labels[i],end=labels[j])
    expected = {table:{labels[k]:v for k,v in model[table].items()} for table in ("nodes","supports","loads")}
    expected["members"] = members
    return expected,dict(nodes=index,members=assigned,points={n:list(p) for p,n in points.items()},
                         levels=dict(zip(levels,heights)))


def etabs_3d(model,props,version,links):
    rows = []
    def group(name,entries):
        rows.append("$ "+name)
        rows.extend("  "+line for line in entries)

    group(_GROUPS[0],[f'PROGRAM "ETABS" VERSION "{version}"'])
    group(_GROUPS[1],['UNITS "KN" "M" "C"','TITLE1 "VOUCH SPATIAL REVIEW ONLY"'])
    levels = list(links["levels"].items())
    stories = [f'STORY "{name}" HEIGHT {_num(h-base)}' for (_,base),(name,h) in zip(levels,levels[1:])]
    group(_GROUPS[2],[*reversed(stories),f'STORY "Base" ELEV {_num(levels[0][1])}'])
    materials,sections,lookup = [],[],{}
    identifiers = {}
    for uid,item in model["members"].items():
        v = props[uid]
        e = item["elastic_modulus"]
        nu = e/(2*item["shear_modulus"])-1
        weight = v["density_kg_m3"]*_G/1000
        ay,az = shear_values(item)
        fingerprint = (e,nu,weight,v["thermal_expansion_per_C"],v["depth_m"],v["width_m"],item["section_area"],
                       item["torsion_constant"],item["inertia_z"],item["inertia_y"],ay,az)
        if fingerprint not in lookup:
            n = lookup[fingerprint] = len(lookup)+1
            materials.extend([f'MATERIAL "M{n}" TYPE "Steel" WEIGHTPERVOLUME {_num(weight)}',
                f'MATERIAL "M{n}" SYMTYPE "Isotropic" E {_num(e/1000)} U {_num(nu)} '
                f'A {_num(v["thermal_expansion_per_C"])}'])
            sections.append(f'FRAMESECTION "S{n}" MATERIAL "M{n}" SHAPE "General" D {_num(v["depth_m"])} '
                            f'B {_num(v["width_m"])} AREA {_num(item["section_area"])} '
                            f'TORSION {_num(item["torsion_constant"])} I33 {_num(item["inertia_z"])} '
                            f'I22 {_num(item["inertia_y"])} AS2 {_num(ay)} AS3 {_num(az)}')
        identifiers[uid] = lookup[fingerprint]
    group(_GROUPS[3],materials)
    group(_GROUPS[4],sections)
    group(_GROUPS[5],[f'POINT "{pid}" {_num(x)} {_num(y)}' for pid,(x,y) in links["points"].items()])
    group(_GROUPS[6],[f'LINE "{m["line"]}" {m["kind"]} "{m["start"]}" "{m["end"]}" {m["offset"]}'
                      for m in links["members"].values()])
    assigned,loads = [],[]
    for key,p in links["nodes"].items():
        prefix = f'"{p["point"]}" "{p["story"]}"'
        flags = model["supports"].get(key)
        if flags:
            code = " ".join(f for f,flag in zip(_FIXITIES,flags,strict=True) if flag)
            assigned.append(f'POINTASSIGN {prefix} RESTRAINT "{code}"')
        else:
            assigned.append(f'POINTASSIGN {prefix} USERJOINT "Yes"')
        if key in model["loads"]:
            force = " ".join(f"{tag} {_num(v/1000)}" for tag,v in zip(_AXES,model["loads"][key],strict=True) if v)
            loads.append(f'POINTLOAD {prefix} TYPE "FORCE" LC "Review" {force}')
    group(_GROUPS[7],assigned)
    group(_GROUPS[8],[f'LINEASSIGN "{m["line"]}" "{m["story"]}" SECTION "S{identifiers[key]}" '
                      f'CARDINALPT 5 ANG {_num(m["angle_deg"])}' for key,m in links["members"].items()])
    group(_GROUPS[9],['LOADPATTERN "Review" TYPE "Other" SELFWEIGHT 0'])
    group(_GROUPS[10],loads)
    group(_GROUPS[11],[f'LINELOAD "{m["line"]}" "{m["story"]}" TYPE "UNIFF" DIR "GRAV" LC "Review" '
                       f'FVAL {_num(-model["members"][key]["uniform"][2]/1000)}'
                       for key,m in links["members"].items() if "uniform" in model["members"][key]])
    group(_GROUPS[12],['LOADCASE "Review" TYPE "Linear Static" INITCOND "PRESET"',
                       'LOADCASE "Review" LOADPAT "Review" SF 1'])
    return _lines([*rows,"  END","$ END OF MODEL FILE"])


def _read_sections(g,version):
    raw = g["MATERIAL PROPERTIES"]
    sections = g["FRAME SECTIONS"]
    _require(1<=len(sections)<=384 and len(raw)==2*len(sections),"material or section count")
    records = {}
    for i,row in enumerate(sections):
        name,material = row[1],row[3]
        _require(re.fullmatch("S[1-9][0-9]{0,2}",name) and material=="M"+name[1:] and name not in records,
                 "section name or assignment")
        local = {"MATERIAL PROPERTIES":raw[2*i:2*i+2],"FRAME SECTIONS":[row]}
        fields,values,extra = _properties(local,version,material=material,section_name=name,spatial=True)
        fields.update(shear_modulus=fields["elastic_modulus"]/(2*(1+extra["poisson_ratio"])),
                      inertia_y=extra["inertia_y_m4"],inertia_z=fields.pop("inertia"),
                      torsion_constant=extra["torsion_m4"],joints=["rigid","rigid"])
        values.update(density_kg_m3=extra["density_kg_m3"],thermal_expansion_per_C=extra["thermal_expansion_per_C"])
        check_section(fields,values,"E2K")
        records[name] = fields,values
    return records


def _read_nodes(g):
    height_data = _table(g["STORIES - IN SEQUENCE FROM TOP"],"STORY",4)
    labels = list(reversed(height_data))
    _require(labels==["Base",*(f"S{i}" for i in range(1,len(labels)))],"spatial story labels")
    heights = {}
    level = 0.
    for name in labels:
        mode,value = height_data[name]
        _require(mode==("ELEV" if name=="Base" else "HEIGHT"),"story elevation or height")
        level = number(level+_float(value))
        heights[name] = level
    plan = _table(g["POINT COORDINATES"],"POINT",4)
    _require(all(re.fullmatch("[1-9][0-9]{0,2}",p) for p in plan),"point identity")
    points = {p:list(map(_float,xy)) for p,xy in plan.items()}
    _validate_positions(list(points.values()),list(heights.values()))
    nodes,supports,xy,z = {},{},set(),set()
    for row in g["POINT ASSIGNS"]:
        _require(len(row)==5 and row[0]=="POINTASSIGN","joint assignment")
        _,p,name,mode,value = row
        key = _label(p,name)
        _require(p in points and name in heights and key not in nodes,"unknown or repeated joint")
        nodes[key] = [*points[p],heights[name]]
        xy.add(p)
        z.add(name)
        if mode=="RESTRAINT":
            flags = value.split()
            _require(flags and len(set(flags))==len(flags) and set(flags)<=set(_FIXITIES),"restraint labels")
            supports[key] = [k in flags for k in _FIXITIES]
        else:
            _require(mode=="USERJOINT" and value=="Yes","point attributes")
    _require(xy==points.keys() and z==heights.keys(),"unassigned point or level")
    return labels,nodes,supports


def _read_members(g,sections,levels,nodes):
    lines = _table(g["LINE CONNECTIVITIES"],"LINE",6)
    assignments = _table(g["LINE ASSIGNS"],"LINEASSIGN",9)
    _require(lines.keys()==assignments.keys(),"line assignments")
    members,props,seen,by_line = {},{},set(),{}
    taken = set()
    for name,(kind,pi,pj,difference) in lines.items():
        _require(re.fullmatch("[CBD][1-9][0-9]{0,2}",name) and _LINE.get(kind)==name[0],"line ID")
        key = name[1:]
        _require(key not in members and difference in ("0","1"),"line identity or level span")
        story,attr,section,centre,code,angle,value = assignments[name]
        _require(story in levels and section in sections and
                 [attr,centre,code,angle]==["SECTION","CARDINALPT","5","ANG"],"line section, centre or axis")
        top = levels.index(story)
        start = top-int(difference)
        i,j = _label(pi,levels[start]),_label(pj,story)
        _require(start>=0 and i in nodes and j in nodes and (i,j) not in seen,"line locations")
        a,b = nodes[i],nodes[j]
        _require((a[2],a[0],a[1])<(b[2],b[0],b[1]),"line direction")
        label,(_,y,z) = csi_axes(a,b,"E2K")
        _require(label==kind,"line type")
        theta = _float(value)
        ref = csi_reference(y,z,theta,"E2K")
        values,extra = sections[section]
        members[key] = dict(values,start=i,end=j,reference_z=ref)
        props[key] = dict(extra)
        taken.add(section)
        seen.add((i,j))
        by_line[name,story] = key
    _require(taken==sections.keys(),"unused section")
    return members,props,by_line


def _read_loads(g,members,by_line,nodes):
    loads = {}
    for row in g["POINT OBJECT LOADS"]:
        _require(9<=len(row)<=19 and len(row)%2==1 and row[0]=="POINTLOAD" and
                 row[3:7]==["TYPE","FORCE","LC","Review"],"joint load")
        key = _label(row[1],row[2])
        labels = row[7::2]
        _require(key in nodes and key not in loads and len(set(labels))==len(labels)
                 and set(labels)<=set(_AXES),"joint or force axis")
        values = {k:number(_float(v)*1000) for k,v in zip(labels,row[8::2])}
        _require(any(values.values()),"empty joint load")
        loads[key] = [values.get(k,0.) for k in _AXES]
    for row in g["FRAME OBJECT LOADS"]:
        _require(len(row)==11 and row[0]=="LINELOAD" and
                 row[3:10]==["TYPE","UNIFF","DIR","GRAV","LC","Review","FVAL"],"line load")
        key = by_line.get((row[1],row[2]))
        value = number(-1000*_float(row[-1]))
        _require(key and "uniform" not in members[key] and value,"missing, repeated or empty line load")
        members[key]["uniform"] = [0.,0.,value]
    _require(loads or g["FRAME OBJECT LOADS"],"empty static case")
    return loads


def parse_etabs_3d(lines):
    g = _groups(lines,_GROUPS)
    programme, = g["PROGRAM INFORMATION"]
    _require(len(programme)==4 and programme[:3]==["PROGRAM","ETABS","VERSION"],"programme")
    if g["CONTROLS"]==[_CONTROL[0],["TITLE1","PROVEN SPATIAL REVIEW ONLY"]]:
        g["CONTROLS"]=_CONTROL
    _require(g["CONTROLS"]==_CONTROL and g["LOAD PATTERNS"]==_PATTERN and g["LOAD CASES"]==_CASE,
             "spatial units, pattern or load case")
    version = programme[3]
    _settings(dict(etabs_version=version,source="Spatial E2K record"))
    sections = _read_sections(g,version)
    levels,nodes,supports = _read_nodes(g)
    members,props,by_line = _read_members(g,sections,levels,nodes)
    loads = _read_loads(g,members,by_line,nodes)
    model = check_spatial(nodes,members,supports,loads)
    return dict(input=model,supplementary=dict(etabs_version=version,properties=props),
                scope="Spatial E2K draft. One static case, rigid steel frames, global point forces and moments, "
                      "vertical uniform loads and explicit restraints. No recipient or code validation.")
