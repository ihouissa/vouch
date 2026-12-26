"""Ground survey to editable IFC project. Never opens a survey path in the API."""
from hashlib import sha256
from math import dist,isclose

from ._bim import _label
from ._coordination import compare_models
from ._ifc import ifc4x3_bytes
from ._ifc_civil import _json,_project
from ._ifc_import import import_ifc
from ._terrain_exchange import constraints,terrain_survey
from .civil_terrain import Frame,Terrain

_FIELDS = ("id","source","units","crs","vertical_datum","survey","survey_support","controls","checkpoints")


def survey_only(request):
    if not isinstance(request,dict) or not isinstance(request.get("survey"),dict):
        raise ValueError("Supply a civil study with one ground survey")
    return {key:request[key] for key in _FIELDS if key in request}


def _model(request,terrain_id):
    from .civil import _study
    survey = survey_only(request)
    report,tin,_ = _study(survey)
    if report["issues"]:
        raise ValueError("Unresolved survey issue. "+report["issues"][0]["reason"])
    if tin is None:
        raise ValueError("Survey inspection created no active surface for exchange")
    model,local = _project(report,tin.points[0])
    record = dict(id=_label(terrain_id,"terrain ID"),source=tin.frame.source,
                  points=[local(p) for p in tin.points],faces=[list(f) for f in tin.faces])
    if lines:=constraints(tin):
        record["breaklines"] = lines
    if tin.uncertainty is not None:
        record["vertical_uncertainty_m"] = tin.uncertainty
    if tin.duplicates:
        model["warnings"].append(f"Combined {tin.duplicates} identical survey samples")
    model["terrains"] = [record]
    model["warnings"].append("Open measured surface. No extrapolation or ground volume.")
    return model,tin,report


def terrain_model(request,*,terrain_id="ground"):
    """Use the survey and its support, control and checkpoint conditions only."""
    return _model(request,terrain_id)[0]


def terrain_files(request,*,terrain_id="ground",receipts=None):
    """Reopen the IFC and reconstruct the original measured surface in its source frame."""
    model,before,report = _model(request,terrain_id)
    data = ifc4x3_bytes(model)
    after = import_ifc(data)
    delta = compare_models(model,after)
    if delta["terrains"] or delta["map_conversion"] or after["elements"]:
        raise ValueError("IFC terrain topology, quantities or map changed")
    request_after = terrain_survey(after,terrain_id,grid="map_conversion" in model)
    tin = Terrain(request_after["survey"],Frame.read(request_after))
    if (tin.frame!=before.frame or tin.faces!=before.faces or constraints(tin)!=constraints(before)
            or tin.uncertainty!=before.uncertainty):
        raise ValueError("Source survey frame, triangles, uncertainty or breaklines changed")
    error = max(dist(p,q) for p,q in zip(before.points,tin.points,strict=True))
    if error>1e-7:
        raise ValueError("Reopened terrain moved a measured vertex")
    original,restored = before.report(),tin.report()
    for key in ("surface_m2","plan_m2","mean_level_m","min_level_m","max_level_m"):
        if not isclose(original[key],restored[key],abs_tol=1e-7,rel_tol=1e-10):
            raise ValueError("Reopened terrain changed "+key)
    files = {"model.json":_json(model),"model.ifc":data,"survey.json":_json(request_after)}
    check = dict(schema=after["ifc_source_schema"],terrain_id=terrain_id,
                 guid=after["terrains"][0]["ifc_guid"],map_conversion=after.get("map_conversion"),
                 max_vertex_error_m=error,geometry=original,
                 files={name:sha256(raw).hexdigest() for name,raw in files.items()},
                 source_input_sha256=report["input_sha256"],survey_files=receipts or {},
                 checks={k:report[k] for k in ("survey_support","controls","checkpoints") if k in report},
                 scope="Ground survey only. Other civil study tasks and proposed surfaces are outside this package.",
                 warnings=model["warnings"],review_required=True,issue_allowed=False)
    return {**files,"terrain-check.json":_json(check)}
