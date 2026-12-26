"""Connect an explicitly placed building revision to the civil ground surface."""
from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
from math import dist

from ._exchange_geometry import solid
from ._ifc_grid import check_controls, map_point
from .civil_geometry import area, assert_area, count, label, mapping, number, require, sequence, CivilError
from .civil_terrain import Frame


def _digest(value):
    """Match the project journal's canonical UTF-8 representation without loading PDF readers."""
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,
                             separators=(",",":"),allow_nan=False).encode()).hexdigest()


def attach_revision(request, state):
    """Add a complete model snapshot. The caller retains the original request."""
    data = mapping(mapping(request,"study").get("project"),"project")
    require("snapshot" not in data,"Do not replace an existing project snapshot")
    mapping(state,"project state")
    model = mapping(state.get("model"),"resolved revision model")
    require(state.get("project_id")==model.get("project_id"),"Revision and model project IDs differ")
    label(state.get("project_id"),"project id")
    rev = count(state.get("rev"),"revision",0,1000000000)
    snapshot = dict(revision=rev,project_id=state["project_id"],model=deepcopy(model),
                    model_sha256=_digest(model),revision_sha256=_digest(state))
    return request | {"project":data | {"snapshot":snapshot}}


def project_pad(spec,frame):
    """Derive plan extent and subgrade level from the actual bottom of a single slab."""
    mapping(spec,"project","id slab_id subgrade_drop_m map_conversion controls tolerance_m snapshot batter")
    key = label(spec.get("id"),"project platform id",100)
    element_id = label(spec.get("slab_id"),"slab id",255)
    drop = number(spec.get("subgrade_drop_m"),"subgrade_drop_m",0,100)
    snapshot = mapping(spec.get("snapshot"),"project snapshot","project_id revision model model_sha256 revision_sha256")
    count(snapshot.get("revision"),"revision",0,1000000000)
    label(snapshot.get("project_id"),"project id")
    revision_hash = label(snapshot.get("revision_sha256"),"revision SHA-256",64)
    require(len(revision_hash)==64 and all(ch in "0123456789abcdef" for ch in revision_hash),
            "Invalid revision SHA-256")
    model = mapping(snapshot.get("model"),"project model")
    require(model.get("project_id")==snapshot.get("project_id"),"Study project identity mismatch")
    require(_digest(model)==snapshot.get("model_sha256"),"Study model checksum mismatch")
    require(not model.get("issues"),"Resolve model issues before deriving a building platform")
    items = sequence(model.get("elements"),"model elements",1,100000)
    candidates = [item for item in items if mapping(item,"model element").get("id")==element_id]
    require(len(candidates)==1 and candidates[0].get("type")=="slab","Select exactly one slab element")
    entry = candidates[0]
    transform = mapping(spec.get("map_conversion"),"map conversion")
    grid = Frame.read(transform)
    require(grid.crs==frame.crs and grid.vertical_datum==frame.vertical_datum,
            "Terrain and building use different coordinate references")
    if model.get("map_conversion") is not None:
        require(model["map_conversion"]==transform,"Reconcile the existing building map conversion")
    try:
        survey_check = check_controls(transform,spec.get("controls"),tolerance_m=spec.get("tolerance_m"))
        require(survey_check["passed"],"Control residual exceeds the declared placement tolerance")
        body = solid(entry)
        require(not body.voids and body.shape=="rectangle" and dist(body.axes[2],(0,0,1))<1e-10,
                "Supply a horizontal rectangular slab with a continuous underside")
        local = body.vertices()[:4]
        footprint = [map_point(transform,(x,y,z-drop)) for x,y,z in local]
    except (ValueError,KeyError,TypeError) as exc:
        raise CivilError(f"Project platform failed. {exc}") from exc
    require(max(p[2] for p in footprint)-min(p[2] for p in footprint)<1e-8,"Uneven slab underside")
    local_area = body.size[0]*body.size[1]
    actual_area = abs(area(footprint))
    assert_area(local_area*transform["scale"]**2,actual_area,"Transformed slab")
    quantities = mapping(entry.get("quantities",{}),"slab quantities")
    if "slab_m2" in quantities:
        assert_area(number(quantities["slab_m2"],"slab quantity",0),local_area,"Slab quantity")
    params = dict(id=key,boundary=[p[:2] for p in footprint],elevation_m=footprint[0][2],grade=[0.,0.])
    if "batter" in spec:
        params["batter"] = spec["batter"]
    receipt = {k:v for k,v in snapshot.items() if k!="model"}
    receipt.update(design_id=key,slab_id=element_id,slab_sha256=_digest(entry),local_area_m2=local_area,
                   grid_area_m2=actual_area,subgrade_drop_m=drop,source_fields=entry.get("sources",[]),
                   map_conversion=transform,controls=survey_check,platform=params,
                   limitations=["The pad follows one measured slab footprint and the specified subgrade drop.",
                                "No allowance for footings, working room, temporary works or ground treatment."])
    return params,receipt


def compare_revisions(before,after):
    """Use a common civil basis for linked study deltas, independent of revision order."""
    receipts = [mapping(r.get("project"),"project receipt") for r in (before,after)]
    a,b = receipts
    require(all(a[k]==b[k] for k in ("project_id","slab_id","design_id","map_conversion",
                                      "subgrade_drop_m","study_basis_sha256")),
            "Compare two revisions of one project on the same survey and placement")
    try:
        old,new = [r["designs"][p["design_id"]]["quantities"] for r,p in zip((before,after),receipts)]
    except KeyError as exc:
        raise CivilError("Both revisions need valid earthwork quantities") from exc
    delta = {k:new[k]-old[k] for k in ("plan_m2","proposed_surface_m2","cut_m3","fill_m3","net_cut_m3")}
    result=dict(project_id=a["project_id"],from_revision=a["revision"],to_revision=b["revision"],
                same_model=a["model_sha256"]==b["model_sha256"],same_slab=a["slab_sha256"]==b["slab_sha256"],
                delta=delta,review_required=True,issue_allowed=False)
    if "schemes" in before and "schemes" in after:
        old,new=before["schemes"],after["schemes"]
        require(all(old[k]==new[k] for k in ("calendar","rates","currency","as_of","scope","exclusions")),
                "Compare costs on one rate book, scope and calendar")
        if not (old["errors"] or new["errors"]):
            require(old["options"].keys()==new["options"].keys(),"Compare the same development options")
            changes={}
            for name,item in new["options"].items():
                previous=old["options"][name]
                change=item["total_cents"]-previous["total_cents"]
                p,q=previous["programme"],item["programme"]
                ends=[date.fromisoformat(t["finish"]) for t in (p,q)]
                changes[name]=dict(currency=new["currency"],cents=change,cost=change/100,
                                   crew_shifts=q["crew_shifts"]-p["crew_shifts"],
                                   finish_calendar_days=(ends[1]-ends[0]).days)
            result["schemes_delta"]=changes
    return result
