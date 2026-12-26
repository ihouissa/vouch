"""Successive coupled mesh changes with every original support retained."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,_number
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical
from ._analysis_soil_frame import warehouse_soil_frame_basis,warehouse_soil_frame


FACTORS=("frame_translation_m","frame_rotation_rad","column_force_N","column_moment_Nm",
         "patch_translation_m","patch_rotation_rad","opening_upper_m","total_energy_J")
LOCAL=("contact_area_m2","pressure_upper_Pa")


def _change(before,after,tolerances):
    data={}
    if before["frame"]["displacements"].keys()!=after["frame"]["displacements"].keys() or (
            before["footings"].keys()!=after["footings"].keys()):
        raise AnalysisError("The same frame and footing identities must remain during pad refinement")
    def compare(name,key,absolute,limit=None):
        limit=tolerances[name] if limit is None else limit
        ratio=absolute/limit
        if name not in data or data[name]["ratio"]<ratio:
            data[name]=dict(object_id=key,change=absolute,tolerance=limit,ratio=ratio,within_limit=absolute<=limit)
    for key,displacement in sorted(after["frame"]["displacements"].items()):
        earlier=before["frame"]["displacements"][key]
        compare("frame_translation_m",key,math.dist(displacement[:3],earlier[:3]))
        compare("frame_rotation_rad",key,math.dist(displacement[3:],earlier[3:]))
    for key,row in sorted(after["footings"].items()):
        old=before["footings"][key]
        for field,a,b in (("column_reaction_N_Nm","column_force_N","column_moment_Nm"),
                          ("patch_movement_m_rad","patch_translation_m","patch_rotation_rad")):
            compare(a,key,math.dist(row[field][:3],old[field][:3]))
            compare(b,key,math.dist(row[field][3:],old[field][3:]))
        spec=after["basis"]["pads"][key]["input"]["ground"]["mesh_tolerances"]
        for name in (*LOCAL,"opening_upper_m"):
            compare(name,key,abs(row["contact"][name]-old["contact"][name]),spec.get(name))
    compare("total_energy_J","frame and pads",abs(after["work"]["internal_J"]-before["work"]["internal_J"]))
    return data


def _plans(study,factors,tolerances):
    _keys(study,("operation","revision","source","input"))
    if study["operation"]!="warehouse_soil_frame":
        raise AnalysisError("Select a warehouse_soil_frame input to refine the solid supports")
    _label(study["source"],"coupled study source")
    raw=study["input"]
    _keys(raw,("study","settings","basis_sha256"))
    _keys(tolerances,FACTORS)
    for key,value in tolerances.items():
        _number(value,key,positive=True)
    if not isinstance(raw["settings"],dict):
        raise AnalysisError("Supply the coupled footing settings")
    if not isinstance(factors,list) or not 2<=len(factors)<=5:
        raise AnalysisError("Give two to five greater pad grid factors")
    levels=[raw["settings"].get("grid_factor"),*factors]
    if any(type(i) is not int for i in levels) or any(a>=b for a,b in zip(levels,levels[1:])):
        raise AnalysisError("Specify increasing positive integer grid factors")
    count=0
    plans=[]
    for factor in levels:
        settings=dict(raw["settings"],grid_factor=factor)
        basis=warehouse_soil_frame_basis(raw["study"],settings)
        if not plans and raw["basis_sha256"]!=basis["basis_sha256"]:
            raise AnalysisError("Stale initial coupled support study")
        if basis["revision"]!=study["revision"]:
            raise AnalysisError("The frame and refinement revisions differ")
        count+=basis["total_bricks"]
        if count>9000:
            raise AnalysisError("Reduce the total across all elastic footing grids to 9000 bricks")
        args=dict(raw,settings=settings,basis_sha256=basis["basis_sha256"])
        plans.append(dict(study,input=args))
    return plans


@numerical
def warehouse_soil_refinement(study,factors,absolute_tolerances):
    """Refine every elastic pad. Never infer a support limit from the calculation."""
    plans=_plans(study,factors,absolute_tolerances)
    series=[]
    old=None
    failed=[]
    for plan in plans:
        d=warehouse_soil_frame(**plan["input"])
        b=d["basis"]
        changes=_change(old,d,absolute_tolerances) if old is not None else {}
        within=bool(changes) and all(row["within_limit"] for row in changes.values())
        if d["integration_warnings"]:
            failed.append(b["grid_factor"])
        series.append(dict(request_sha256=fingerprint(plan),basis_sha256=b["basis_sha256"],
                           grid_factor=b["grid_factor"],bricks=b["total_bricks"],solid_nodes=b["total_solid_nodes"],
                           retained_vertical=b["retained_vertical"],peaks=d["peaks"],
                           total_energy_J=d["work"]["internal_J"],relative_contact_residual=d["relative_contact_residual"],
                           integration_warnings=d["integration_warnings"],changes=changes,within_limits=within))
        old=d
    successive=all(row["within_limits"] for row in series[-2:])
    passed=successive and not failed
    warnings=["The check covers selected changes between numerical grids. It does not bound all stresses."]
    if not successive:
        warnings.append("The last two changes do not both meet every supplied mesh tolerance.")
    if failed:
        warnings.append("Review the contact integration on grid factors "+", ".join(map(str,failed))+".")
    return dict(combination=old["basis"]["combination"],revision=old["basis"]["revision"],
                support_count=old["basis"]["support_count"],series=series,final_study=deepcopy(plans[-1]),
                absolute_tolerances=deepcopy(absolute_tolerances),two_successive_changes_within_tolerance=successive,
                all_directional_checks_within_limits=not failed,selected_checks_within_limits=passed,
                warnings=warnings,review_required=True,issue_allowed=False,
                scope="Frame and elastic pad response under one load combination. Review soil, joint and material assumptions.")
