"""Source-bound transfer of one checked spatial frame and its physical profiles."""
from copy import deepcopy
from hashlib import sha256

from ._bim import _label
from ._coordination import compare_models
from ._engineering_check import _differences
from ._exchange_geometry import number
from ._ifc import _File,_build_ifc
from ._ifc_civil import _json
from ._ifc_spatial import REGULAR,SELECTION
from ._ifc_spatial_geometry import check_geometry
from ._ifc_spatial_read import read_spatial_ifc
from ._spatial_exchange import _load,_solve
from ._stock_common import _csv


def _study(request,combination):
    if not isinstance(request,dict) or request.get("operation") not in ("warehouse_space","profile_frame"):
        raise ValueError("Choose warehouse_space or profile_frame with explicit physical profiles")
    model,index,response,source = _load(request,combination,{},include_physical=True)
    if source.get("assemblies") or source.get("connections") or source.get("ifc_types"):
        raise ValueError("Use standalone physical sections without extra groups for a 3D analytical IFC")
    element = {e["id"]:e for e in source["elements"]}
    selected = {m["parent"] for m in index["members"].values()}
    physical = {k:source[k] for k in ("project_id","ifc_project_guid","site","building","storeys","map_conversion")
                if k in source}
    physical["elements"] = [element[k] for k in sorted(selected)]
    coords = index["nodes"]
    values = {k:{_label(coords[name],"joint ID"):row for name,row in model[k].items()}
              for k in ("nodes","supports","loads")}
    links,members = {},{}
    for num,row in model["members"].items():
        locator = index["members"][num]
        uid = _label(locator["id"],"analytical member ID")
        member = dict(row,start=coords[row["start"]],end=coords[row["end"]])
        members[uid] = member
        target = locator["parent"]
        z = member["reference_z"] if member["kind"]=="frame" else [-v for v in element[target]["axes"][0]]
        links[uid] = dict(physical_id=target,axis_z=z,fraction=locator["fraction"])
    values["members"] = members
    labels = REGULAR+SELECTION if combination is not None else REGULAR
    basis = {k:index[k] for k in labels}
    study = dict(input=values,links=links,basis=basis,factors=index.get("factors",{}))
    bodies = check_geometry(physical,values,links)
    return physical,bodies,study,index,response


def _encode(physical,bodies,study):
    return _build_ifc(physical,list(bodies.values()),spatial=study)


def _compare(physical,study,opened,tolerance):
    from ._ifc_spatial import ACTION,TITLE
    changes = list(_differences(study,{key:opened[key] for key in study},tolerance))
    f = _File(physical["project_id"])
    def guid(namespace,key,original=None):
        return f.guid(namespace,key,original)[1:-1]
    identities = dict(project=guid("spatial","project",physical.get("ifc_project_guid")),
                      analysis=guid("space-analysis",TITLE),case=guid("space-case",study["basis"].get("combination",ACTION)),
                      nodes={k:guid("space-node",k) for k in study["input"]["nodes"]},
                      members={k:guid("space-member",k) for k in study["input"]["members"]},
                      products={p["id"]:guid("element",p["id"],p.get("ifc_guid")) for p in physical["elements"]})
    changes.extend(_differences(identities,opened["identities"],tolerance,("identities",)))
    delta = compare_models(physical,opened["physical"],tolerance_m=tolerance)
    for key in ("added","removed","changed","assemblies","connections"):
        if delta.get(key):
            changes.append(dict(kind="physical",path=["physical",key],details=delta[key]))
    return changes


def _node_rows(study):
    data = study["input"]
    for key,values in sorted(data["nodes"].items()):
        yield [key,study["identities"]["nodes"][key],*values,*data["supports"].get(key,[False]*6),
               *data["loads"].get(key,[0.]*6)]


def _member_rows(study):
    elements = {e["id"]:e["ifc_guid"] for e in study["physical"]["elements"]}
    for key,m in sorted(study["input"]["members"].items()):
        link = study["links"][key]
        uid = link["physical_id"]
        yield [key,study["identities"]["members"][key],uid,elements[uid],*link["fraction"],m["start"],m["end"],
               m["kind"],*m.get("joints",["ball","ball"]),*link["axis_z"],m["section_area"],m["elastic_modulus"],
               *(m.get(f) for f in ("inertia_y","inertia_z","torsion_constant","shear_modulus")),
               *(m.get("shear_areas_m2",{}).get(f) for f in ("y","z")),*m.get("uniform",[0.]*3)]


def spatial_ifc_files(request,*,combination=None):
    """Export to IFC4, read native analytical records and compare a local replay with the source."""
    physical,bodies,study,index,response = _study(request,combination)
    raw = _encode(physical,bodies,study)
    reopened = read_spatial_ifc(raw)
    changes = _compare(physical,study,reopened,1e-7)
    if changes:
        raise ValueError(f"The spatial IFC frame failed local comparison at {changes[0]['path']}")
    data = reopened["input"]
    replay = _solve(deepcopy(data),dict(nodes={k:k for k in data["nodes"]}),response)
    files = {
        "frame.ifc":raw,
        "frame-input.json":_json(data),
        "frame-nodes.csv":_csv(["id","guid","x_m","y_m","z_m","tx","ty","tz","rx","ry","rz",
                                "fx_N","fy_N","fz_N","mx_Nm","my_Nm","mz_Nm"],_node_rows(reopened)),
        "frame-members.csv":_csv(["id","guid","product","product_guid","f0","f1","start","end","kind","start_joint",
                                  "end_joint","zx","zy","zz","area_m2","E_Pa","Iy_m4","Iz_m4","J_m4","G_Pa",
                                  "shear_y_m2","shear_z_m2","qx_N_m","qy_N_m","qz_N_m"],_member_rows(reopened))
    }
    report = dict(index,replay=replay,counts=reopened["counts"],scope=reopened["scope"],
                  files={k:sha256(v).hexdigest() for k,v in files.items()})
    files["frame-check.json"] = _json(report)
    return files


def spatial_ifc_check(request,data,*,combination=None,tolerance_m=1e-7):
    """Compare an incoming native frame with the selected source. Never solve incoming changes."""
    tol = number(tolerance_m)
    if tol<0:
        raise ValueError("Choose a non-negative comparison tolerance")
    physical,_,study,index,_ = _study(request,combination)
    received = read_spatial_ifc(data)
    changes = _compare(physical,study,received,tol)
    return dict(status="changed" if changes else "matched_fields",difference_count=len(changes),
                differences=changes[:128],truncated=len(changes)>128,input_sha256=index["input_sha256"],
                source_sha256=received["source_sha256"],combination=combination,tolerance_m=tol,
                scope=received["scope"],review_required=True,issue_allowed=False)
