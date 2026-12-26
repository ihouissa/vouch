"""Source-bound spatial structural transfer, with an independent read before release."""
from hashlib import sha256
import json
from math import isclose

from ._dxf import read_dxf
from ._engineering_check import _differences
from ._engineering_exchange import _drawing,_settings,_s2k,read_engineering
from ._exchange_geometry import number
from ._spatial_transfer import check_spatial,shear_mode
from ._staad_space import staad_space
from ._space_gass_3d import assignments,space_gass_3d
from ._csi_frames import csi_assignments
from ._etabs_3d import etabs_3d,etabs_geometry
from ._sap_3d import sap_frame

SPATIAL_FILES = {"axes-dxf":"axes.dxf","s2k-3d":"axes.s2k","std-3d":"frame.std","space-gass-3d":"frame-sg.txt",
                 "e2k-3d":"frame.e2k","s2k-frame":"frame.s2k"}
_OPERATIONS = ("space_frame","profile_frame","warehouse_space")
_PROPERTIES = ("kind","section_area","elastic_modulus","inertia_y","inertia_z",
               "torsion_constant","shear_modulus","joints")


def _options(data):
    if data is None:
        return {}
    if (not isinstance(data,dict) or data.keys()-{"source","sap_version","sap","space_gass","etabs_version","etabs","shear_areas"}
            or data and "source" not in data):
        raise ValueError("Unsupported spatial transfer option")
    if "shear_areas" in data and not isinstance(data["shear_areas"],bool):
        raise ValueError("Use true to request both effective shear areas")
    if ("etabs_version" in data)!=("etabs" in data):
        raise ValueError("Supply both an ETABS version and the E2K property groups")
    if "sap" in data and "sap_version" not in data:
        raise ValueError("Supply an SAP2000 version for the S2K property groups")
    _settings({k:v for k,v in data.items() if k not in ("space_gass","etabs","sap","shear_areas")})
    return data


def _check_shear(members):
    if isinstance(members,dict) and any(isinstance(v,dict) and "shear_areas_m2" in v for v in members.values()):
        raise ValueError("Set shear_areas to true in the transfer options to preserve both effective shear areas")


def _load(request,combination,options,*,include_physical=False):
    """Solve the original study and recover actual loaded segments from its declared topology."""
    from .analysis_studies import run_study

    if not isinstance(request,dict) or request.get("operation") not in _OPERATIONS:
        raise ValueError("Choose a space_frame, profile_frame or warehouse_space study")
    op = request["operation"]
    args = request.get("input")
    if not isinstance(args,dict) or args.get("boundary") is not None:
        raise ValueError("Expected named study inputs without imposed movements or support springs")
    shear = options.get("shear_areas",False)
    if not shear:
        _check_shear(args.get("members"))
    if op=="warehouse_space":
        if not isinstance(combination,str) or not combination:
            raise ValueError("Select one named warehouse combination")
    elif combination is not None:
        raise ValueError("A named combination applies only to warehouse_space")
    doc = run_study(request)
    result = doc["result"]
    index = {k:doc[k] for k in ("operation","source","revision","input_sha256")}
    index.update(combination=combination,review_required=True,issue_allowed=False,
                 scope=result["scope"],warnings=list(result.get("warnings",[])))
    if op=="warehouse_space":
        selected = result["combinations"].get(combination)
        if not selected:
            raise ValueError("Unknown warehouse combination")
        index.update(factors=selected["factors"],combination_source=selected["source"],
                     omitted_combinations=sorted(result["combinations"].keys()-{combination}))
        response = selected["results"]
        nodes = result["nodes"]
        basis = result["basis"]["model"]
        supports = basis["supports"]
        loads,uniform = (selected["loads"][k] for k in ("nodal","uniform"))
        # Pressure cuts introduce analytical nodes. Each segment retains the
        # original member's section, axes, endpoints and fractional limits.
        parent = {k:(name,extent) for name,parts in result["segments"].items() for k,extent in parts.items()}
    else:
        basis = result["basis"] if op=="profile_frame" else args
        if op=="profile_frame":
            index.update(basis_sha256=basis["basis_sha256"],omitted_ids=basis["omitted_ids"])
            index["physical_density_kg_m3"] = {
                k:args["materials"][v["material"]]["density_kg_m3"] for k,v in basis["profiles"].items()}
        response = result
        nodes,supports,loads = basis["nodes"],args["supports"],args["loads"]
        uniform = args.get("uniform",{})
        parent = {k:(k,[0.,1.]) for k in basis["members"]}
    if include_physical:
        shear = shear_mode(basis["members"])
    if shear:
        if not shear_mode(basis["members"]):
            raise ValueError("The source does not specify both effective shear areas on any frame member")
        index["shear_areas_m2"] = {k:dict(m["shear_areas_m2"]) for k,m in basis["members"].items()
                                   if m["kind"]=="frame"}
    else:
        _check_shear(basis["members"])
    if parent.keys()!=response["members"].keys():
        raise ValueError("The study has no complete analytical member index")
    node_ids = {uid:str(i) for i,uid in enumerate(sorted(nodes),1)}
    assembled = dict(nodes={node_ids[k]:list(nodes[k]) for k in sorted(nodes)},
                     supports={node_ids[k]:list(supports[k]) for k in sorted(supports) if any(supports[k])},
                     loads={node_ids[k]:list(loads[k]) for k in sorted(loads) if any(loads[k])},members={})
    index.update(nodes={num:key for key,num in node_ids.items()},members={})
    for i,uid in enumerate(sorted(parent),1):
        name,span = parent[uid]
        source,solved = basis["members"][name],response["members"][uid]
        member = {key:source[key] for key in _PROPERTIES if key in source}
        member.update(start=node_ids[solved["start"]],end=node_ids[solved["end"]])
        if member["kind"]=="frame":
            member["reference_z"] = solved["local_axes_global"][2]
            if shear:
                member["shear_areas_m2"] = dict(index["shear_areas_m2"][name])
            q = uniform.get(uid,source.get("uniform"))
            if q is not None and any(q):
                member["uniform"] = list(q)
        assembled["members"][str(i)] = member
        index["members"][str(i)] = dict(id=uid,parent=name,fraction=span)
    if include_physical:
        if op=="warehouse_space" and "physical" in result["basis"]:
            physical = result["basis"]["physical"]
            index.update(basis_sha256=result["basis"]["basis_sha256"],omitted_ids=physical["omitted_ids"])
            detail = physical["detail_model"]
        elif op=="profile_frame":
            detail = args["model"]
        else:
            raise ValueError("Spatial IFC requires explicit linked physical section profiles")
        return assembled,index,response,detail
    return assembled,index,response


def _lines(model):
    return [dict(type="LINE",layer=m["kind"].upper(),points=[model["nodes"][m[k]] for k in ("start","end")])
            for m in model["members"].values()]


def _geometry(model):
    return dict(nodes=model["nodes"],members={key:{k:v[k] for k in ("start","end")}
                                            for key,v in model["members"].items()})


def _numerical_input(model):
    """Recipient files carry the two values. The transfer index carries their source labels."""
    members = dict(model["members"])
    for uid,item in members.items():
        if row := item.get("shear_areas_m2"):
            members[uid] = dict(item,shear_areas_m2={k:row[k] for k in ("y","z")})
    return dict(model,members=members)


def _compare(model,index,data,fmt,options,tol):
    unchecked = {}
    if fmt=="axes-dxf":
        source = read_dxf(data,require_z=True)
        expected = dict(entities=_lines(model))
        received = dict(entities=[{k:v[k] for k in ("type","points","layer")} for v in source["entities"]])
        scope = "Ordered spatial member lines, type layers and endpoints in metres."
    else:
        source = read_engineering(data,fmt)
        scope = source["scope"]
        if fmt=="s2k-3d":
            expected = dict(geometry=_geometry(model))
            received = dict(geometry=source["geometry"])
            if "sap_version" in options:
                expected["sap_version"] = options["sap_version"]
                received["sap_version"] = source["supplementary"]["sap_version"]
            else:
                unchecked.update(source["supplementary"])
        else:
            expected,received = dict(input=model),dict(input=source["input"])
            if fmt in ("e2k-3d","s2k-frame"):
                group,label = ("etabs","E2K") if fmt=="e2k-3d" else ("sap","S2K")
                if fmt=="e2k-3d":
                    expected["input"],_ = etabs_geometry(model)
                if group in options:
                    expected["properties"] = csi_assignments(options[group],model,index,label)
                    received["properties"] = source["supplementary"]["properties"]
                else:
                    unchecked["properties"] = source["supplementary"]["properties"]
                version = group+"_version"
                if version in options:
                    expected[version] = options[version]
                    received[version] = source["supplementary"][version]
                else:
                    unchecked[version] = source["supplementary"][version]
            if fmt=="space-gass-3d":
                if "space_gass" in options:
                    expected["properties"] = assignments(options["space_gass"],model,index)
                    received["properties"] = source["supplementary"]["properties"]
                else:
                    unchecked.update(source["supplementary"])
            expected["input"] = _numerical_input(expected["input"])
            received["input"] = _numerical_input(received["input"])
    count,changes = 0,[]
    for difference in _differences(expected,received,tol):
        if count<128:
            changes.append(difference)
        count += 1
    return dict(format=fmt,source_sha256=source["source_sha256"],input_sha256=index["input_sha256"],
                combination=index["combination"],tolerance_m=tol,difference_count=count,differences=changes,
                truncated=count>len(changes),unverified_supplementary=unchecked,
                status="changed" if count else "unchecked_fields" if unchecked else "matched_fields",
                scope=scope,review_required=True,issue_allowed=False),source


def _solve(model,index,reference):
    """Compare responses after the geometric and component checks pass."""
    from ._analysis_spatial import space_frame

    result = space_frame(**model,stations=2)
    maxima = {}
    inactive = 0
    for key in ("reactions","displacements"):
        if {index["nodes"][k] for k in result[key]}!=reference[key].keys():
            raise ValueError("Spatial response identity mismatch")
        for k,row in result[key].items():
            original = reference[key][index["nodes"][k]]
            for i,(found,expected) in enumerate(zip(row,original,strict=True)):
                if found is None or expected is None:
                    if found is not expected:
                        raise ValueError("Changed spatial degree of freedom")
                    inactive += 1
                    continue
                if key=="reactions":
                    field,absolute = ("force_N" if i<3 else "moment_Nm"),1e-4
                else:
                    field,absolute = ("translation_m" if i<3 else "rotation_rad"),1e-9
                maxima[field] = max(maxima.get(field,0.),abs(found-expected))
                if not isclose(found,expected,rel_tol=1e-7,abs_tol=absolute):
                    raise ValueError(f"Reopened response differs at {index['nodes'][k]} in {field}")
    if not isclose(result["strain_energy_J"],reference["strain_energy_J"],rel_tol=1e-7,abs_tol=1e-10):
        raise ValueError("Reopened strain energy differs")
    return dict(max_absolute_difference=maxima,inactive_entries=inactive,original_energy_J=reference["strain_energy_J"],
                reopened_energy_J=result["strain_energy_J"],
                scope="Same local solver after transfer. No licensed application analysis.")


def spatial_check(study,data,file_format,*,combination=None,supplementary=None,tolerance_m=1e-7):
    """Compare a returned analytical file with a newly solved source study, without applying edits."""
    if not isinstance(file_format,str) or file_format not in SPATIAL_FILES or number(tolerance_m)<0:
        raise ValueError("Choose a supported spatial file and nonnegative distance tolerance")
    options = _options(supplementary)
    model,index,_ = _load(study,combination,options)
    comparison,_ = _compare(model,index,data,file_format,options,tolerance_m)
    return comparison


def spatial_files(study,supplementary=None,*,combination=None):
    """Export only fields that a local parser can check against the current study."""
    options = _options(supplementary)
    model,index,response = _load(study,combination,options)
    index.update(supplementary=options,missing={},checks={},sha256={})
    files = {"axes.dxf":_drawing(["FRAME","TRUSS"],_lines(model))}
    if "etabs" in options:
        props = csi_assignments(options["etabs"],model,index,"E2K")
        _,links = etabs_geometry(model)
        files["frame.e2k"] = etabs_3d(model,props,options["etabs_version"],links)
        index["etabs"] = links
    if "sap_version" in options:
        files["axes.s2k"] = _s2k(model,options["sap_version"],spatial=True)
        if "sap" in options:
            props = csi_assignments(options["sap"],model,index,"S2K")
            files["frame.s2k"] = sap_frame(model,props,options["sap_version"])
    else:
        index["missing"]["axes.s2k"] = "Supply a sourced SAP2000 version"
    try:
        check_spatial(**model)
        if not model["loads"] and not any("uniform" in v for v in model["members"].values()):
            raise ValueError("The selected combination has no applied forces")
    except ValueError as error:
        index["missing"]["frame.std"] = str(error)
        index["missing"]["frame-sg.txt"] = str(error)
    else:
        files["frame.std"] = staad_space(model)
        if "space_gass" in options:
            props = assignments(options["space_gass"],model,index)
            files["frame-sg.txt"] = space_gass_3d(model,props)
        else:
            index["missing"]["frame-sg.txt"] = "Supply SPACE GASS property groups for all parent members"
    for fmt,name in SPATIAL_FILES.items():
        if name not in files:
            continue
        report,source = _compare(model,index,files[name],fmt,options,1e-7)
        if report["status"]!="matched_fields":
            raise ValueError(f"Output differs from source in {name}: {report['differences'][:1]}")
        if "input" in source:
            origin = index
            if fmt=="e2k-3d":
                keys = {f'{ref["point"]}@{ref["story"]}':index["nodes"][uid]
                        for uid,ref in index["etabs"]["nodes"].items()}
                origin = dict(index,nodes=keys)
            report["solve_check"] = _solve(source["input"],origin,response)
        if fmt=="axes-dxf":
            for link,entity in zip(index["members"].values(),source["entities"],strict=True):
                link["dxf_handle"] = entity["handle"]
        index["checks"][name] = report
        index["sha256"][name] = sha256(files[name]).hexdigest()
    files["spatial-index.json"] = (json.dumps(index,indent=2,sort_keys=True,allow_nan=False)+"\n").encode()
    return files
