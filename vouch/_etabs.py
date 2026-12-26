"""A draft ETABS text exchange for a single steel portal in the XZ plane."""
import shlex

from ._engineering_exchange import _float, _lines, _num, _settings
from ._exchange_geometry import number
from ._spatial_transfer import read_shear

_G = 9.80665  # conventional standard gravity, m/s², for mass-to-weight conversion
_FREE = "UY RX RZ"
_PIN = "UX UY UZ RX RZ"
_FIX = "UX UY UZ RX RY RZ"
_HEADERS = ("PROGRAM INFORMATION","CONTROLS","STORIES - IN SEQUENCE FROM TOP","MATERIAL PROPERTIES",
            "FRAME SECTIONS","POINT COORDINATES","LINE CONNECTIVITIES","POINT ASSIGNS","LINE ASSIGNS",
            "LOAD PATTERNS","FRAME OBJECT LOADS","LOAD CASES")


def section(model):
    p = model["params"]
    steel = p.get("frame_material")
    if not isinstance(steel,str) or steel.lower()!="steel":
        raise ValueError("The E2K draft requires an explicit steel frame")
    depth,width = number(p.get("frame_depth")),number(p.get("frame_width"))
    if min(depth,width)<=0 or p["section_area"]>depth*width:
        raise ValueError("Invalid E2K section envelope")
    return dict(material="Steel",depth_m=depth,width_m=width)


def e2k(model,portal,extra):
    """Emit one gravity comparison. No design grade or capacity is inferred."""
    s = section(model)
    p = portal["inputs"]
    rise = portal["nodes"][portal["node_ids"]["ridge"]][1]-p["height"]
    if p["pitch"] and rise<=1e-7:
        raise ValueError("Roof rise must exceed the spatial tolerance for a separate E2K level")
    if not portal["physical_frames"]:
        raise ValueError("E2K transfer requires a verified physical frame")
    restraint = _FIX if p["support"]=="fixed" else _PIN
    roof = "Ridge" if rise else "Eave"
    slope = "BRACE" if rise else "BEAM"
    a,b = ("D1","D2") if rise else ("B1","B2")
    rows = []

    def group(name,*entries):
        rows.append("$ "+name)
        rows.extend("  "+entry for entry in entries)

    group("PROGRAM INFORMATION",f'PROGRAM "ETABS" VERSION "{extra["etabs_version"]}"')
    group("CONTROLS",'UNITS "KN" "M" "C"','TITLE1 "VOUCH PLANAR REVIEW ONLY"')
    levels = [f'STORY "Eave" HEIGHT {_num(p["height"])}','STORY "Base" ELEV 0']
    if rise:
        levels.insert(0,f'STORY "Ridge" HEIGHT {_num(rise)}')
    group("STORIES - IN SEQUENCE FROM TOP",*levels)
    weight = extra["density_kg_m3"]*_G/1000
    group("MATERIAL PROPERTIES",
          f'MATERIAL "Portal" TYPE "Steel" WEIGHTPERVOLUME {_num(weight)}',
          f'MATERIAL "Portal" SYMTYPE "Isotropic" E {_num(p["elastic_modulus"]/1000)} '
          f'U {_num(extra["poisson_ratio"])} A {_num(extra["thermal_expansion_per_C"])}')
    group("FRAME SECTIONS",
          f'FRAMESECTION "Review" MATERIAL "Portal" SHAPE "General" D {_num(s["depth_m"])} '
          f'B {_num(s["width_m"])} AREA {_num(p["section_area"])} TORSION {_num(extra["torsion_m4"])} '
          f'I33 {_num(p["inertia"])} I22 {_num(extra["inertia_y_m4"])} AS2 0 AS3 0')
    group("POINT COORDINATES",'POINT "1" 0 0',f'POINT "2" {_num(p["width"]/2)} 0',f'POINT "3" {_num(p["width"])} 0')
    # The first point is one level below the assignment for a column or rising member.
    group("LINE CONNECTIVITIES",'LINE "C1" COLUMN "1" "1" 1',f'LINE "{a}" {slope} "1" "2" {int(bool(rise))}',
          f'LINE "{b}" {slope} "3" "2" {int(bool(rise))}','LINE "C2" COLUMN "3" "3" 1')
    group("POINT ASSIGNS",f'POINTASSIGN "1" "Base" RESTRAINT "{restraint}"',
          f'POINTASSIGN "3" "Base" RESTRAINT "{restraint}"',f'POINTASSIGN "1" "Eave" RESTRAINT "{_FREE}"',
          f'POINTASSIGN "3" "Eave" RESTRAINT "{_FREE}"',f'POINTASSIGN "2" "{roof}" RESTRAINT "{_FREE}"')
    group("LINE ASSIGNS",*(f'LINEASSIGN "{name}" "{level}" SECTION "Review" CARDINALPT 5'
                           for name,level in (("C1","Eave"),(a,roof),(b,roof),("C2","Eave"))))
    group("LOAD PATTERNS",'LOADPATTERN "Portal" TYPE "Other" SELFWEIGHT 0')
    group("FRAME OBJECT LOADS",*(f'LINELOAD "{name}" "{roof}" TYPE "UNIFF" DIR "GRAV" LC "Portal" '
                                f'FVAL {_num(p["line_load"]/1000)}' for name in (a,b)))
    group("LOAD CASES",'LOADCASE "Portal" TYPE "Linear Static" INITCOND "PRESET"',
          'LOADCASE "Portal" LOADPAT "Portal" SF 1')
    rows.extend(("  END","$ END OF MODEL FILE"))
    return _lines(rows)


def _require(condition,why):
    if not condition:
        raise ValueError("Unsupported E2K "+why)


def _groups(lines,headers=_HEADERS):
    _require(lines[-2:]==["END","$ END OF MODEL FILE"],"terminator")
    groups = {}
    for line in lines[:-2]:
        if line.startswith("$ "):
            key = line[2:]
            _require(key in headers and key not in groups,"header")
            groups[key] = []
        else:
            _require(groups,"initial record")
            groups[key].append(shlex.split(line))
    _require(tuple(groups)==headers,"record groups")
    return groups


def _table(rows,tag,n):
    result = {}
    for row in rows:
        _require(len(row)==n and row[0]==tag and row[1] not in result,tag+" record")
        result[row[1]] = row[2:]
    return result


def _properties(groups,version,*,material="Portal",section_name="Review",spatial=False):
    steel,elastic = groups["MATERIAL PROPERTIES"]
    _require(len(steel)==6 and steel[:-1]==["MATERIAL",material,"TYPE","Steel","WEIGHTPERVOLUME"],"steel")
    _require(len(elastic)==10 and elastic[:4]==["MATERIAL",material,"SYMTYPE","Isotropic"]
             and elastic[4::2]==["E","U","A"],"elastic properties")
    row, = groups["FRAME SECTIONS"]
    _require(len(row)==22 and row[:6]==["FRAMESECTION",section_name,"MATERIAL",material,"SHAPE","General"]
             and row[6::2]==["D","B","AREA","TORSION","I33","I22","AS2","AS3"],"general section")
    ay,az = _float(row[19]),_float(row[21])
    _require(spatial or ay==az==0,"shear deformation")
    depth,width,area,torsion,major,minor = (_float(v,True) for v in row[7:18:2])
    _require(area<=depth*width,"area outside envelope")
    section_data = dict(material="Steel",depth_m=depth,width_m=width)
    props = dict(kind="frame",section_area=area,inertia=major,elastic_modulus=number(_float(elastic[5],True)*1000))
    read_shear(props,ay,az,"ETABS FRAMESECTION AS2 and AS3")
    extra = dict(etabs_version=version,density_kg_m3=number(_float(steel[5],True)*1000/_G),
                 poisson_ratio=_float(elastic[7]),thermal_expansion_per_C=_float(elastic[9]),
                 torsion_m4=torsion,inertia_y_m4=minor)
    _settings(dict(extra,source="E2K record"))
    return props,section_data,extra


def _geometry(groups):
    stories = _table(groups["STORIES - IN SEQUENCE FROM TOP"],"STORY",4)
    _require(list(stories) in (["Eave","Base"],["Ridge","Eave","Base"]),"story order")
    levels = list(reversed(stories))
    _require(stories["Base"][0]=="ELEV" and _float(stories["Base"][1])==0,"base elevation")
    heights = {"Base":0.}
    for previous,name in zip(levels,levels[1:]):
        mode,value = stories[name]
        _require(mode=="HEIGHT","story height")
        heights[name] = number(heights[previous]+_float(value,True))
    points = _table(groups["POINT COORDINATES"],"POINT",4)
    _require(set(points)=={"1","2","3"} and all(_float(y)==0 for _,y in points.values()),"plan coordinates")
    x = {k:_float(c[0]) for k,c in points.items()}
    _require(x["1"]<x["2"]<x["3"],"portal order")
    joints = [("1","Base"),("1","Eave"),("2",levels[-1]),("3","Eave"),("3","Base")]
    numbers = {j:str(i) for i,j in enumerate(joints,1)}
    nodes = {n:[x[p],heights[s]] for (p,s),n in numbers.items()}
    supports,seen = {},set()
    for tag,p,s,field,code in groups["POINT ASSIGNS"]:
        n = numbers.get((p,s))
        _require(tag=="POINTASSIGN" and n and n not in seen and field=="RESTRAINT","joint assignment")
        seen.add(n)
        if s=="Base":
            _require(code in (_PIN,_FIX),"base restraint")
            supports[n] = [True,True,code==_FIX]
        else:
            _require(code==_FREE,"out-of-plane restraint")
    _require(len(seen)==5,"missing joint")
    return levels,numbers,nodes,supports


def parse_e2k(lines):
    """Read the bounded study only. Interpret story differences and normalise end order."""
    g = _groups(lines)
    program, = g["PROGRAM INFORMATION"]
    _require(len(program)==4 and program[:3]==["PROGRAM","ETABS","VERSION"],"program")
    controls = g["CONTROLS"]
    _require(controls and controls[0]==["UNITS","KN","M","C"],"units")
    _require(len(controls)==1 or (len(controls)==2 and len(controls[1])==2 and controls[1][0]=="TITLE1"),"controls")
    props,section_data,extra = _properties(g,program[3])
    levels,numbers,nodes,supports = _geometry(g)
    lines = _table(g["LINE CONNECTIVITIES"],"LINE",6)
    assignments = _table(g["LINE ASSIGNS"],"LINEASSIGN",7)
    _require(len(lines)==4 and assignments.keys()==lines.keys(),"line assignments")
    by_name,members = {},{}
    for name,(kind,pi,pj,below) in lines.items():
        level,*fields = assignments[name]
        _require(level in levels[1:] and fields==["SECTION","Review","CARDINALPT","5"],"section assignment")
        _require(below in ("0","1"),"story difference")
        source = levels[levels.index(level)-int(below)]
        start,end = numbers.get((pi,source)),numbers.get((pj,level))
        _require(start and end and abs(int(start)-int(end))==1,"connectivity")
        key = min(start,end)
        expected = "COLUMN" if key in ("1","4") else "BRACE" if len(levels)==3 else "BEAM"
        _require(kind==expected and key not in members,"member type or overlap")
        members[key] = dict(props,start=key,end=max(start,end))
        by_name[name] = key
    _require(g["LOAD PATTERNS"]==[["LOADPATTERN","Portal","TYPE","Other","SELFWEIGHT","0"]],"load pattern")
    _require(g["LOAD CASES"]==[["LOADCASE","Portal","TYPE","Linear Static","INITCOND","PRESET"],
                              ["LOADCASE","Portal","LOADPAT","Portal","SF","1"]],"load case")
    loads = _table(g["FRAME OBJECT LOADS"],"LINELOAD",11)
    _require({by_name.get(name) for name in loads}=={"2","3"},"rafter loads")
    for name,row in loads.items():
        _require(row[:-1]==[levels[-1],"TYPE","UNIFF","DIR","GRAV","LC","Portal","FVAL"],"load direction")
        members[by_name[name]]["uniform"] = [0.,number(-1000*_float(row[-1]))]
    return dict(input=dict(nodes=nodes,members=members,supports=supports,loads={}),section=section_data,
                supplementary=extra,lines=by_name,scope="One XZ portal. Model X and Z map to solver x and y. "
                "Rafters and columns use the section I33. No shear deformation or added self-weight.")
