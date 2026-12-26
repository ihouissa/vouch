"""Review-only structural file adapters. No external application is invoked."""
import csv
from hashlib import sha256
import json
from math import dist
import re
import shlex

from ._dxf import dxf, read_dxf
from ._exchange_geometry import number, solids
from ._ifc_types import material_state, type_bindings

_SPACE_HEADER = "SPACE GASS Text File - Version 1420"
_SPACE_UNITS = ("UNITS LENGTH:m, SECTION:m, STRENGTH:Pa, DENSITY:kg/m^3, TEMP:Celsius, "
                "FORCE:N, MOMENT:Nm, MASS:kg, ACC:m/sec^2, TRANS:m, STRESS:Pa")
_SPACE_FIELDS = ("poisson_ratio", "density_kg_m3", "thermal_expansion_per_C", "torsion_m4", "inertia_y_m4")
_VERSION = re.compile(r"[1-9][0-9]?\.[0-9]{1,3}\.[0-9]{1,3}")


def _settings(options):
    if not isinstance(options,dict) or set(options).difference((*_SPACE_FIELDS,"source","sap_version","etabs_version")):
        raise ValueError("Unsupported structural exchange options")
    if options and (not isinstance(options.get("source"),str) or not options["source"].strip()):
        raise ValueError("Provide a reference for supplementary data")
    for key,product in (("sap_version","SAP2000"),("etabs_version","ETABS")):
        if key in options and (not isinstance(options[key],str) or not _VERSION.fullmatch(options[key])):
            raise ValueError(f"Supply a target {product} version in major.minor.patch form")
    for key in _SPACE_FIELDS:
        if key in options:
            value = number(options[key])
            if key == "poisson_ratio":
                if not .01 <= value <= .499:
                    raise ValueError("Unsupported Poisson ratio for transfer")
            elif key != "thermal_expansion_per_C" and value <= 0:
                raise ValueError(f"Expected positive {key}")
    return options


def _num(v):
    return f"{number(v):.14G}"


def _lines(lines):
    return ("\r\n".join(lines)+"\r\n").encode("ascii")


def _physical_frames(model,portal,expected_count):
    from ._ifc_structural import _check_axis

    frames = model.get("frames",[])
    if not isinstance(frames,list) or any(not isinstance(f,dict) for f in frames):
        raise ValueError("Invalid physical frame register")
    bodies = solids(model)
    type_bindings(model,bodies)
    members = {b.id:b for b in bodies if b.element["type"] in ("column","rafter")}
    if not members and not frames:
        return []
    if len(frames)!=expected_count:
        raise ValueError("Physical frame count disagrees with the analytical grid")
    params = model["params"]
    checked = {}
    for frame in frames:
        uid = frame.get("id")
        if not isinstance(uid,str) or not uid.strip() or uid in checked:
            raise ValueError("Expected distinct physical frame IDs")
        x = number(frame.get("x"))
        points = {n:(x,y,z) for n,(y,z) in portal["nodes"].items()}
        links = {}
        for n,m in portal["members"].items():
            key = uid+m["element_suffix"]
            part = members.pop(key,None)
            if part is None or part.element.get("parent")!=uid:
                raise ValueError(f"No physical member {key} on frame {uid}")
            if part.element["type"] != m["element_suffix"].rsplit("-",1)[1]:
                raise ValueError(f"{key}: incorrect physical member type")
            if part.shape=="section":
                raise ValueError(f"{key}: check explicit section properties in a separate section study")
            _check_axis(part,[points[m["start"]],points[m["end"]]])
            depth_index = 1 if part.element["type"]=="column" else 2
            dimensions = (("frame_width",0),("frame_depth",depth_index))
            if (any(name in params and abs(part.size[i]-number(params[name]))>1e-7 for name,i in dimensions)
                    or ("frame_material" in params and material_state(model,part.element)[0]!=params["frame_material"])):
                raise ValueError(f"{key}: inconsistent physical member envelope or material")
            links[n] = key
        checked[uid] = dict(frame_id=uid,x_m=x,members=links)
    if members:
        raise ValueError("Physical frame register omits columns or rafters")
    ordered = sorted(checked.values(),key=lambda f:f["x_m"])
    if any(abs(b["x_m"]-a["x_m"]-portal["inputs"]["bay"])>1e-7 for a,b in zip(ordered,ordered[1:])):
        raise ValueError("Physical frame spacing disagrees with the analytical grid")
    if "bounds" in model:
        for name,frame in (("west",ordered[0]),("east",ordered[-1])):
            if abs(number(model["bounds"].get(name))-frame["x_m"])>1e-7:
                raise ValueError("Physical frame extents disagree with the project bounds")
    return ordered


def _portal(model):
    from .analysis import warehouse_analysis

    if (not isinstance(model,dict) or not isinstance(model.get("analysis"),dict)
            or not isinstance(model.get("bounds",{}),dict)):
        raise ValueError("Expected a complete warehouse model and analysis")
    current = warehouse_analysis(model.get("params",{}))
    saved = model.get("analysis",{})
    if current["status"] != "calculated" or saved.get("status") != "calculated":
        raise ValueError("A complete, calculated portal is required")
    if current["inputs"] != saved.get("inputs") or current["geometry"] != saved.get("geometry"):
        raise ValueError("Stale analysis. Regenerate the analytical model.")
    geometry = current["geometry"]
    node_ids = {name:str(i) for i,name in enumerate(geometry["nodes"],1)}
    nodes = {node_ids[k]:list(v) for k,v in geometry["nodes"].items()}
    members = {}
    for i,(name,e) in enumerate(geometry["members"].items(),1):
        members[str(i)] = dict(e,name=name,start=node_ids[e["start"]],end=node_ids[e["end"]],
                               element_suffix=geometry["element_suffixes"][name])
    supports = {node_ids[k]:v for k,v in geometry["supports"].items()}
    portal = dict(nodes=nodes,node_ids=node_ids,members=members,supports=supports,
                  inputs=current["inputs"],scope=current["scope"])
    portal["physical_frames"] = _physical_frames(model,portal,geometry["frame_count"])
    return portal


def _axes_dxf(portal):
    def point(node):
        x,y = portal["nodes"][node]
        return (x,0.,y)
    lines = [("LINE","FRAME",[point(m["start"]),point(m["end"])]) for m in portal["members"].values()]
    return dxf(["FRAME"],len(lines),lines)


def _floor_faces(model):
    faces = []
    for b in solids(model):
        if b.element["type"] == "slab":
            if b.shape != "rectangle" or b.axes[2][2] < 1-1e-10 or b.cuts:
                raise ValueError("The ETABS floor path requires a horizontal, rectangular slab")
            points = b.vertices()[4:]
            faces.append(dict(type="3DFACE",layer="FLOOR",points=points,element_id=b.id))
    if faces and "bounds" in model:
        west,east = (number(model["bounds"].get(key)) for key in ("west","east"))
        width = number(model["params"]["width"])
        expected = [(x,y,0.) for x in (west,east) for y in (0.,width)]
        if len(faces)!=1 or any(min(dist(v,p) for p in faces[0]["points"])>1e-7 for v in expected):
            raise ValueError("Physical slab top disagrees with the analytical grid")
    return faces


def _drawing(layers,entities):
    return dxf(layers,len(entities),((e["type"],e["layer"],e["points"]) for e in entities))


def _frame_grid(portal):
    """World frame axes in metres. Number from the fixed east edge for west extensions."""
    if not portal["physical_frames"]:
        raise ValueError("A physical frame register is required for spatial frame geometry")
    nodes,members,lines = {},{},[]
    for frame in reversed(portal["physical_frames"]):
        joints = {}
        for local,(y,z) in portal["nodes"].items():
            key = str(len(nodes)+1)
            joints[local] = key
            nodes[key] = [frame["x_m"],y,z]
        for local,m in portal["members"].items():
            key = str(len(members)+1)
            i,j = joints[m["start"]],joints[m["end"]]
            members[key] = dict(start=i,end=j)
            layer = "COLUMNS" if m["element_suffix"].endswith("-column") else "BEAMS"
            lines.append(dict(type="LINE",layer=layer,points=[nodes[i],nodes[j]],frame_id=frame["frame_id"],
                              element_id=frame["members"][local],member=key,start=i,end=j))
    return dict(nodes=nodes,members=members),lines


def _grid_dxf(entities):
    data = _drawing(("COLUMNS","BEAMS","FLOOR"),entities)
    bindings = []
    recovered = read_dxf(data,require_z=True)["entities"]
    for i,(e,row) in enumerate(zip(entities,recovered,strict=True),1):
        bindings.append(dict({k:v for k,v in e.items() if k!="points"},order=i,handle=row["handle"]))
    return data,bindings


def _staad(portal, extra):
    p = portal["inputs"]
    lines = ["STAAD PLANE VOUCH REVIEW ONLY","UNIT METER KN","SET SHEAR","JOINT COORDINATES"]
    lines += [f"{n} {_num(x)} {_num(y)} 0" for n,(x,y) in portal["nodes"].items()]
    lines.append("MEMBER INCIDENCES")
    lines += [f"{n} {e['start']} {e['end']}" for n,e in portal["members"].items()]
    lines.append("MEMBER PROPERTY")
    lines += [f"{n} PRIS AX {_num(e['section_area'])} IZ {_num(e['inertia'])}"
              for n,e in portal["members"].items()]
    lines += ["DEFINE MATERIAL START","ISOTROPIC PORTAL",f"E {_num(p['elastic_modulus']/1000)}",
              f"POISSON {_num(extra['poisson_ratio'])}","END DEFINE MATERIAL",
              "CONSTANTS","MATERIAL PORTAL ALL","SUPPORTS"]
    for n,flags in portal["supports"].items():
        lines.append(f"{n} "+("FIXED" if flags[2] else "PINNED"))
    lines += ["LOAD 1 TRANSVERSE PORTAL","MEMBER LOAD"]
    lines += [f"{n} UNI GY {_num(e['uniform'][1]/1000)}"
              for n,e in portal["members"].items() if "uniform" in e]
    lines.append("FINISH")
    return _lines(lines)


def _space_gass(portal, extra):
    p = portal["inputs"]
    lines = [_SPACE_HEADER,_SPACE_UNITS,"# One planar frame. Review only.","NODES"]
    lines += [f"{n},{_num(x)},{_num(y)},0" for n,(x,y) in portal["nodes"].items()]
    lines.append("MEMBERS")
    lines += [f"{n},0,0,,N,{e['start']},{e['end']},1,1,FFFFFF,FFFFFF"
              for n,e in portal["members"].items()]
    lines.append("RESTRAINTS")
    for n in portal["nodes"]:
        support = portal["supports"].get(n)
        # X/Y plane. Out-of-plane DOFs are excluded from this 2D idealisation.
        code = ("FFFFFF" if support[2] else "FFFFFR") if support else "RRFFFR"
        lines.append(f"{n},{code}")
    section = (p["section_area"],extra["torsion_m4"],extra["inertia_y_m4"],p["inertia"])
    material = (p["elastic_modulus"],extra["poisson_ratio"],extra["density_kg_m3"],
                extra["thermal_expansion_per_C"])
    lines += ["SECTIONS","1,PORTAL,,P1,"+",".join(map(_num,section))+",,,0,1,1,1,1,0",
              "MATERIALS","1,PORTAL,"+",".join(map(_num,material))+",","MEMBFORCES"]
    for n,e in portal["members"].items():
        if "uniform" in e:
            load = _num(e["uniform"][1])
            lines.append(f"1,{n},1,G,%,0,100,0,0,{load},{load},0,0")
    return _lines(lines)


def _s2k_geometry(portal, version, *, spatial=False):
    lines = ['TABLE:  "PROGRAM CONTROL"',f'   ProgramName=SAP2000   Version={version}   CurrUnits="KN, m, C"',
             'TABLE:  "JOINT COORDINATES"']
    for n,point in portal["nodes"].items():
        x,y,z = point if spatial else (point[0],0.,point[1])
        lines.append(f"   Joint={n}   CoordSys=GLOBAL   CoordType=Cartesian   XorR={_num(x)}   Y={_num(y)}   Z={_num(z)}")
    lines.append('TABLE:  "CONNECTIVITY - FRAME"')
    lines += [f"   Frame={n}   JointI={e['start']}   JointJ={e['end']}" for n,e in portal["members"].items()]
    return lines


def _s2k(portal, version, *, spatial=False):
    return _lines([*_s2k_geometry(portal,version,spatial=spatial),"END TABLE DATA"])


def engineering_files(model: dict, supplementary=None, *, ifc_frame=None, include_3d=False) -> dict[str,bytes]:
    """Generate unissued files for one verified analytical frame and optional spatial axes.

    The transfer index explicitly records which model data each file lacks.
    Missing recipient properties never trigger a material or section guess.
    """
    if not isinstance(include_3d,bool):
        raise ValueError("Expected a boolean include_3d option")
    extra = _settings({} if supplementary is None else supplementary)
    portal = _portal(model)
    files = {"portal.dxf":_axes_dxf(portal)}
    scope = {"portal.dxf":"Local X transverse, Z upward, metres. Frame axes only for SAP2000 or SPACE GASS."}
    if ifc_frame is not None:
        from ._ifc_structural import structural_ifc_bytes
        files["portal.ifc"] = structural_ifc_bytes(model,ifc_frame)
        scope["portal.ifc"] = (f"Selected physical frame {ifc_frame} and transverse structural model. "
                               "World Y horizontal and Z vertical. Section envelopes, no assigned profile.")
    blocked = {}
    faces = _floor_faces(model)
    if faces:
        files["etabs-floor.dxf"] = _drawing(["FLOOR"],faces)
        scope["etabs-floor.dxf"] = "ETABS floor face in project XYZ, metres. Assign storey and section on import."
    else:
        blocked["etabs-floor.dxf"] = ["slab"]
    if "poisson_ratio" in extra:
        files["portal.std"] = _staad(portal,extra)
        scope["portal.std"] = "STAAD.Pro plane model, kN, m. E, Poisson ratio, A, Iz, restraints and one vertical load case."
    else:
        blocked["portal.std"] = ["poisson_ratio"]
    absent = [key for key in _SPACE_FIELDS if key not in extra]
    if not absent:
        files["space-gass.txt"] = _space_gass(portal,extra)
        scope["space-gass.txt"] = ("SPACE GASS text 1420, N, m. One static XY frame. Out-of-plane freedoms "
                                   "are fixed for a planar comparison only. No stability or design checks.")
    else:
        blocked["space-gass.txt"] = absent
    needs = absent + ([] if "etabs_version" in extra else ["etabs_version"])
    if not needs:
        from ._etabs import e2k
        files["portal.e2k"] = e2k(model,portal,extra)
        scope["portal.e2k"] = ("ETABS text draft. XZ portal, kN, m. Symmetric general steel section, "
                               "I33 in plane, shear deformation disabled. Standard gravity 9.80665 m/s2 "
                               "for weight density. No added self-weight or grade. Verify story links, "
                               "member local axes and end offsets before use.")
    else:
        blocked["portal.e2k"] = needs
    if "sap_version" in extra:
        files["portal.s2k"] = _s2k(portal,extra["sap_version"])
        scope["portal.s2k"] = "SAP2000 text. Joint and member geometry only. Set all analysis properties in the recipient."
    else:
        blocked["portal.s2k"] = ["sap_version"]
    if include_3d:
        grid,lines = _frame_grid(portal)
        files["frame-grid.dxf"],bindings = _grid_dxf(lines+faces)
        scope["frame-grid.dxf"] = ("ETABS 3D import, metres, Z up. Portal axes on COLUMNS and BEAMS. "
                                   + ("Slab top on FLOOR." if faces else "No floor face.")
                                   + " Verify recipient assignments. No connections across bays or analysis properties.")
        if "sap_version" in extra:
            files["frame-grid.s2k"] = _s2k(grid,extra["sap_version"],spatial=True)
            scope["frame-grid.s2k"] = ("SAP2000 global XYZ joints and frame axes in metres. "
                                       "Separate portals. No floor, links between frames, stiffness, supports or loads.")
        else:
            blocked["frame-grid.s2k"] = ["sap_version"]
    index = dict(project_id=model.get("project_id"),portal=portal,supplementary=extra,
                 file_scope=scope,missing=blocked,review_required=True,issue_allowed=False,
                 verification="Local file checks only. No commercial program has verified these files.",
                 sha256={name:sha256(data).hexdigest() for name,data in files.items()})
    if include_3d:
        index["frame_grid"] = dict(nodes=grid["nodes"],bindings=bindings,axis="XYZ, Z up",unit="m",
                                   basis="From east to west. Members and joints have separate ID sequences.")
    files["portal-index.json"] = json.dumps(index,sort_keys=True,indent=2,allow_nan=False).encode()
    return files


def _unique(table,key,value):
    if not re.fullmatch(r"[1-9][0-9]{0,8}",key) or key in table:
        raise ValueError(f"Invalid or repeated object ID {key}")
    table[key] = value


def _float(text, positive=False):
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?",text):
        raise ValueError("Expected a decimal number")
    v = number(float(text))
    if positive and v <= 0:
        raise ValueError("Expected a positive section or material value")
    return v


def _sections(lines, headings, split):
    groups = {}
    current = None
    for line in lines:
        if line in headings:
            if line in groups:
                raise ValueError(f"Duplicate section {line}")
            groups[line] = current = []
        elif current is not None:
            current.append(split(line))
        else:
            raise ValueError("Unexpected content before first data group")
    if list(groups) != headings:
        raise ValueError("Unexpected or missing structural input groups")
    return groups


def _complete(nodes,members,supports,uniform,modulus,props):
    if not nodes or not members or not supports or not uniform:
        raise ValueError("Incomplete structural frame input")
    if not supports.keys() <= nodes.keys() or not uniform.keys() <= members.keys():
        raise ValueError("Unresolved support or load target")
    for n,m in members.items():
        if m["start"] not in nodes or m["end"] not in nodes or nodes[m["start"]] == nodes[m["end"]]:
            raise ValueError("Invalid member endpoints")
        m.update(kind="frame",elastic_modulus=modulus)
        if n in uniform:
            m.update(uniform=[0.,uniform[n]])
    return {"input":{"nodes":nodes,"members":members,"supports":supports,"loads":{}},
            "supplementary":props,"scope":"Single planar load case in SI. No design checks."}


def _parse_std(lines):
    clean = [" ".join(item.split()).upper() for line in lines if not line.startswith("*")
             for item in line.split(";") if item.strip()]
    if (not clean[0].startswith("STAAD PLANE") or clean[1] != "UNIT METER KN"
            or clean[-1] != "FINISH"):
        raise ValueError("Expected a STAAD plane model in metres and kN")
    shear_ignored = clean[2]=="SET SHEAR"
    groups = _sections(clean[3 if shear_ignored else 2:-1],["JOINT COORDINATES","MEMBER INCIDENCES","MEMBER PROPERTY",
                       "DEFINE MATERIAL START","END DEFINE MATERIAL","CONSTANTS","SUPPORTS",
                       "LOAD 1 TRANSVERSE PORTAL","MEMBER LOAD"],str.split)
    if groups["END DEFINE MATERIAL"] or groups["LOAD 1 TRANSVERSE PORTAL"]:
        raise ValueError("Unexpected commands in STAAD file")
    nodes,members,supports,uniform,properties = {},{},{},{},{}
    for key,x,y,z in groups["JOINT COORDINATES"]:
        if _float(z) != 0:
            raise ValueError("Expected planar STAAD coordinates")
        _unique(nodes,key,[_float(x),_float(y)])
    for key,a,b in groups["MEMBER INCIDENCES"]:
        _unique(members,key,dict(start=a,end=b))
    for key,profile,ax,area,iz,inertia in groups["MEMBER PROPERTY"]:
        if (profile,ax,iz) != ("PRIS","AX","IZ"):
            raise ValueError("Only explicit prismatic AX and IZ are supported")
        _unique(properties,key,dict(section_area=_float(area,True),inertia=_float(inertia,True)))
    if members.keys() != properties.keys():
        raise ValueError("Missing or extra STAAD section assignment")
    for key,values in properties.items():
        members[key].update(values)
    material,(e,young),(poisson,ratio) = groups["DEFINE MATERIAL START"]
    if (material != ["ISOTROPIC","PORTAL"] or e != "E" or poisson != "POISSON"
            or groups["CONSTANTS"] != [["MATERIAL","PORTAL","ALL"]]):
        raise ValueError("Unsupported STAAD material definition")
    props = {"poisson_ratio":_float(ratio)}
    if not .01 <= props["poisson_ratio"] <= .499:
        raise ValueError("Unsupported Poisson ratio")
    for key,code in groups["SUPPORTS"]:
        if code not in ("FIXED","PINNED"):
            raise ValueError("Unsupported STAAD support")
        _unique(supports,key,[True,True,code=="FIXED"])
    for key,load,axis,value in groups["MEMBER LOAD"]:
        if (load,axis) != ("UNI","GY"):
            raise ValueError("Expected a global vertical load per metre of member")
        _unique(uniform,key,number(_float(value)*1000))
    result = _complete(nodes,members,supports,uniform,number(_float(young,True)*1000),props)
    result["shear_ignored"] = shear_ignored
    if not shear_ignored:
        result["scope"] += " Missing SET SHEAR. Recipient deflections may include shear deformation."
    return result


def _parse_space(lines):
    clean = [line for line in lines if not line.startswith("#")]
    if clean[:2] != [_SPACE_HEADER,_SPACE_UNITS]:
        raise ValueError("Expected SPACE GASS 1420 text in SI units")
    groups = _sections(clean[2:],["NODES","MEMBERS","RESTRAINTS","SECTIONS","MATERIALS","MEMBFORCES"],
                       lambda line: [v.strip() for v in next(csv.reader([line],strict=True))])
    nodes,members,restrained,supports,uniform = {},{},{},{},{}
    for key,x,y,z in groups["NODES"]:
        if _float(z) != 0:
            raise ValueError("Expected a planar SPACE GASS model")
        _unique(nodes,key,[_float(x),_float(y)])
    section, = groups["SECTIONS"]
    material, = groups["MATERIALS"]
    if (len(section) != 16 or section[:4] != ["1","PORTAL","","P1"] or
            section[8:] != ["","","0","1","1","1","1","0"]):
        raise ValueError("Expected an explicit unscaled section")
    if len(material) != 7 or material[:2] != ["1","PORTAL"] or material[6] != "":
        raise ValueError("Unsupported SPACE GASS material")
    area,torsion,minor,inertia = [_float(v,True) for v in section[4:8]]
    young = _float(material[2],True)
    extra = dict(torsion_m4=torsion,inertia_y_m4=minor,poisson_ratio=_float(material[3]),
                 density_kg_m3=_float(material[4],True),thermal_expansion_per_C=_float(material[5]))
    _settings(dict(extra,source="Imported SPACE GASS record"))
    for row in groups["MEMBERS"]:
        if (len(row) != 11 or row[1:5] != ["0","0","","N"]
                or row[7:] != ["1","1","FFFFFF","FFFFFF"]):
            raise ValueError("Unsupported member type or end release")
        _unique(members,row[0],dict(start=row[5],end=row[6],section_area=area,inertia=inertia))
    for key,code in groups["RESTRAINTS"]:
        if code not in ("FFFFFF","FFFFFR","RRFFFR"):
            raise ValueError("Unsupported SPACE GASS restraint")
        _unique(restrained,key,code)
        if code != "RRFFFR":
            supports[key] = [True,True,code=="FFFFFF"]
    if restrained.keys() != nodes.keys():
        raise ValueError("Incomplete planar restraints")
    for row in groups["MEMBFORCES"]:
        if (len(row) != 13 or row[0] != "1" or row[2:9] != ["1","G","%","0","100","0","0"]
                or row[9] != row[10] or row[11:] != ["0","0"]):
            raise ValueError("Unsupported SPACE GASS distributed force")
        _unique(uniform,row[1],_float(row[9]))
    return _complete(nodes,members,supports,uniform,young,extra)


def _s2k_parts(lines, *, spatial=False, other=()):
    def fields(line):
        pairs = [v.split("=",1) for v in shlex.split(line)]
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Repeated S2K field")
        return result

    if lines[-1] != "END TABLE DATA":
        raise ValueError("Missing S2K terminator")
    tables = ['TABLE:  "PROGRAM CONTROL"','TABLE:  "JOINT COORDINATES"','TABLE:  "CONNECTIVITY - FRAME"']
    names = [f'TABLE:  "{name}"' for name in other]
    groups = _sections(lines[:-1],tables+names,fields)
    program, = groups[tables[0]]
    if (set(program) != {"ProgramName","Version","CurrUnits"} or program["ProgramName"] != "SAP2000"
            or not _VERSION.fullmatch(program["Version"]) or program["CurrUnits"] != "KN, m, C"):
        raise ValueError("Unsupported S2K header or units")
    nodes,members = {},{}
    for row in groups[tables[1]]:
        if (set(row) != {"Joint","CoordSys","CoordType","XorR","Y","Z"} or row["CoordSys"] != "GLOBAL"
                or row["CoordType"] != "Cartesian"):
            raise ValueError("Expected global Cartesian S2K coordinates")
        x,y,z = (_float(row[k]) for k in ("XorR","Y","Z"))
        if not spatial and y != 0:
            raise ValueError("Expected planar global S2K coordinates")
        _unique(nodes,row["Joint"],[x,y,z] if spatial else [x,z])
    for row in groups[tables[2]]:
        if (set(row) != {"Frame","JointI","JointJ"} or row["JointI"] not in nodes
                or row["JointJ"] not in nodes or nodes[row["JointI"]] == nodes[row["JointJ"]]):
            raise ValueError("Invalid S2K member")
        _unique(members,row["Frame"],dict(start=row["JointI"],end=row["JointJ"]))
    if not nodes or not members:
        raise ValueError("Expected S2K joint and frame data")
    return nodes,members,program["Version"],{name:groups[k] for name,k in zip(other,names)}


def _parse_s2k(lines, *, spatial=False):
    nodes,members,version,_ = _s2k_parts(lines,spatial=spatial)
    return {"geometry":{"nodes":nodes,"members":members},"supplementary":{"sap_version":version},
            "scope":("Global XYZ" if spatial else "Planar XZ")+" S2K geometry only. Missing stiffness, supports and loads."}


def read_engineering(data: bytes, file_format: str) -> dict:
    """Read a strict subset, without executing any instructions from a file."""
    if file_format == "structural-ifc":
        from ._ifc_structural_import import import_structural_ifc
        return import_structural_ifc(data)
    from ._etabs import parse_e2k
    from ._etabs_3d import parse_etabs_3d
    from ._sap_3d import parse_sap_frame
    from ._staad_space import parse_staad_space
    from ._space_gass_3d import parse_space_gass_3d
    parsers = {"std":_parse_std, "space-gass":_parse_space, "s2k":_parse_s2k, "e2k":parse_e2k,
               "std-3d":parse_staad_space,"space-gass-3d":parse_space_gass_3d,"e2k-3d":parse_etabs_3d,
               "s2k-3d":lambda lines:_parse_s2k(lines,spatial=True),"s2k-frame":parse_sap_frame}
    if (not isinstance(file_format,str) or file_format not in parsers
            or not isinstance(data,bytes) or not 0 < len(data) <= 2_000_000):
        raise ValueError("Expected up to 2 MB in a supported structural file format")
    lines = [s.strip() for s in data.decode("ascii").splitlines() if s.strip()]
    if not lines or any(len(line)>1024 for line in lines):
        raise ValueError("Invalid structural text line")
    try:
        result = parsers[file_format](lines)
    except (csv.Error,IndexError,KeyError,TypeError,StopIteration) as error:
        raise ValueError(f"Invalid {file_format} record: {error}") from error
    return dict(result,source_sha256=sha256(data).hexdigest(),review_required=True,issue_allowed=False)
