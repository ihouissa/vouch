"""Separate nonlinear support solutions for each declared warehouse combination."""
from __future__ import annotations

from copy import deepcopy

from .analysis import AnalysisError,np
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical
from ._analysis_soil_frame import _basis,_evaluate
from ._analysis_warehouse3d import _extremes


def _plan(study,settings):
    from .analysis_studies import run_study
    _keys(study,("operation","source","revision","input"))
    if study["operation"]!="warehouse_footings":
        raise AnalysisError("Select the source warehouse_footings request for the combination set")
    _keys(settings,("source","connection","centred_load","types","grid_factor","tolerance","max_iterations"))
    source=_label(settings["source"],"elastic pad source")
    rigid=run_study(study)["result"]
    frame=run_study(study["input"]["study"])["result"]
    if rigid["basis"]["revision"]!=study["revision"]:
        raise AnalysisError("The spatial frame and footing set revisions differ")
    shared=(rigid,frame)
    requests={}
    cases={}
    work=0
    for key,row in sorted(rigid["combinations"].items()):
        if row["status"]=="blocked":
            cases[key]=dict(status="blocked",reason=row["reason"],factors=frame["combinations"][key]["factors"])
            continue
        selected=dict(settings,combination=key)
        b=_basis(study,selected,shared)[0]
        work+=b["total_bricks"]
        if work>12000:
            raise AnalysisError("Reduce the common grid to 12000 bricks or fewer across the support combinations")
        trial=dict(operation="warehouse_soil_frame",revision=study["revision"],source=source,
                   input=dict(study=study,settings=selected,basis_sha256=b["basis_sha256"]))
        requests[key]=trial
        cases[key]=dict(status="available",factors=b["factors"],total_bricks=b["total_bricks"],
                        basis_sha256=b["basis_sha256"],request_sha256=fingerprint(trial))
    if not requests:
        raise AnalysisError("Resolve the blocked rigid support states before the elastic combination set")
    basis=dict(revision=study["revision"],site=rigid["basis"]["site"],study_sha256=fingerprint(study),
               settings_sha256=fingerprint(settings),source=source,cases=cases,
               footing_basis_sha256=rigid["basis"]["basis_sha256"],frame_basis_sha256=frame["basis"]["basis_sha256"],
               total_bricks=work,support_count=len(rigid["basis"]["supports"]),
               frame_member_count=len(frame["segments"]),review_required=True,issue_allowed=False)
    if "physical" in frame["basis"]:
        basis["physical"]=frame["basis"]["physical"]
    basis["basis_sha256"]=fingerprint(dict(schema="all-elastic-soil-combinations-v1",**basis))
    return basis,requests,shared


def _checked(study,settings,basis_sha256):
    b,requests,shared=_plan(study,settings)
    if basis_sha256!=b["basis_sha256"]:
        raise AnalysisError("Stale elastic combination set. Review every support, load factor and grid")
    return b,requests,shared


@numerical
def warehouse_soil_cases_basis(study,settings):
    return _plan(study,settings)[0]


@numerical
def warehouse_soil_case_study(study,settings,basis_sha256,combination):
    _,requests,_=_checked(study,settings,basis_sha256)
    if _label(combination,"case selection") not in requests:
        raise AnalysisError("Select a named combination with an available rigid support state")
    return deepcopy(requests[combination])


def _case(data,request):
    """Retain each member field and the matching pad records for one case."""
    pads={}
    for key,row in data["footings"].items():
        pad={k:v for k,v in row.items() if k!="surface_fields"}
        pad["contact"]={k:v for k,v in row["contact"].items() if k!="surface"}
        pads[key]=pad
    return dict(status="calculated",request_sha256=fingerprint(request),result_sha256=fingerprint(data),
                basis_sha256=data["basis"]["basis_sha256"],factors=data["basis"]["factors"],
                results=data["frame"],footings=pads,partial_or_uncertain=data["partial_or_uncertain"],
                integration_warnings=data["integration_warnings"],tension_patches=data["tension_patches"],
                contact_history=data["contact_history"],peaks=data["peaks"],balance=data["balance"],
                work=data["work"],relative_contact_residual=data["relative_contact_residual"],
                linear_range_observations=data["linear_range_observations"])


def _envelope(cases):
    """Retain concurrent action and contact state at each governing support."""
    out={}
    for name in next(iter(cases.values()))["peaks"]:
        pick=min if name=="minimum_contact_fraction" else max
        case=pick(cases,key=lambda k:cases[k]["peaks"][name]["value"])
        row=cases[case]
        value=row["peaks"][name]
        item=row["footings"][value["support"]]
        out[name]=dict(value,case=case,request_sha256=row["request_sha256"],
                       reaction_N_Nm=item["column_reaction_N_Nm"],
                       contact_fraction=item["contact"]["contact_fraction"],
                       pressure_upper_Pa=item["contact"]["pressure_upper_Pa"],
                       gap_upper_m=item["contact"]["opening_upper_m"])
    return out


@numerical
def warehouse_soil_cases(study,settings,basis_sha256):
    """Solve the complete set. Withhold member and envelope output after any blocked state."""
    b,requests,shared=_checked(study,settings,basis_sha256)
    rigid,frame=shared
    cases={}
    warnings=["Each load combination has its own nonlinear contact calculation. Review each mesh and load patch.",
              "Independent horizontal springs act over lifted regions. Check all ground and restraint assumptions."]
    for key,record in b["cases"].items():
        if record["status"]=="blocked":
            cases[key]=deepcopy(record)
            continue
        request=requests[key]
        try:
            data=_evaluate(**request["input"],shared=shared)
            cases[key]=_case(data,request)
            if data["integration_warnings"]:
                warnings.append(key+" has unresolved directional contact discrepancies.")
            if data["tension_patches"]:
                warnings.append(key+" has tensile patch traction. Check the anchors and load path.")
        except (ArithmeticError,AnalysisError,np.linalg.LinAlgError) as exc:
            cases[key]=dict(status="blocked",reason=str(exc),factors=record["factors"],
                            request_sha256=record["request_sha256"])
    blocked=[key for key,row in cases.items() if row["status"]=="blocked"]
    warnings.extend(key+" blocked. "+cases[key]["reason"] for key in blocked)
    base=frame["basis"]
    out=dict(basis=b,nodes=rigid["nodes"],frame_model=rigid["frame_model"],segments=rigid["segments"],
             detail_model=rigid["detail_model"],origin_m=rigid["origin_m"],combinations=cases,blocked=blocked,
             extremes={} if blocked else _extremes(cases,base["brace_links"]),
             support_envelope={} if blocked else _envelope(cases),issue_allowed=False,review_required=True,
             warnings=warnings,scope="Separate elastic frame and compression contact response per load combination. "
             "No extrapolation, combined action factors, nonlinear path continuation or capacity checks.")
    if "physical" in base:
        from .exchange import clashes
        from ._analysis_warehouse_profiles import normal_extremes
        detail=deepcopy(rigid["detail_model"])
        pads={element["id"] for element in detail["elements"]}
        model=base["physical"]["detail_model"]
        if detail["project_id"]!=model["project_id"]:
            raise AnalysisError("The physical members and footings belong to different projects")
        detail["elements"].extend(deepcopy(model["elements"]))
        try:
            contacts=clashes(detail)
        except ValueError as exc:
            raise AnalysisError(str(exc)) from exc
        mixed=[row for row in contacts["issues"] if len(pads.intersection(row["elements"]))==1]
        out.update(detail_model=detail,detail_sha256=fingerprint(detail),physical_contacts=contacts,
                   support_contacts=mixed)
        if mixed:
            warnings.append(f"{len(mixed)} physical member and pad conflicts need separate joint details.")
        profiles=study["input"]["study"]["input"]["profiles"]
        out["normal_extrema"]={} if blocked else normal_extremes(base,profiles,out["nodes"],out["segments"],cases)
        warnings.extend(base["physical"]["warnings"])
    return out


def single_members(study,result):
    """Use the source segmentation for a single named elastic support case."""
    from .analysis_studies import run_study
    rigid=run_study(study["input"]["study"])["result"]
    key=result["basis"]["combination"]
    if rigid["nodes"]!=result["frame_study"]["input"]["nodes"]:
        raise AnalysisError("The single support frame geometry differs from the reviewed segmentation")
    return dict(result,nodes=rigid["nodes"],frame_model=rigid["frame_model"],segments=rigid["segments"],
                blocked=[],combinations={key:dict(results=result["frame"])})


def cases_csv(request,report):
    import csv
    from io import StringIO
    from ._ifc_civil import csv_label
    if fingerprint(request)!=report["input_sha256"]:
        raise AnalysisError("The support combination schedule is stale")
    data=report["result"]
    if data["blocked"]:
        raise AnalysisError("Resolve blocked load combinations before the support schedule")
    output=StringIO(newline="")
    writer=csv.writer(output,lineterminator="\n")
    reaction=("fx_N","fy_N","fz_N","mx_Nm","my_Nm","mz_Nm")
    writer.writerow(["input_sha256","combination_sha256","pad_sha256","revision","combination","support",
                     "physical_id","contact_fraction","pressure_upper_Pa","opening_upper_m",
                     *("column_"+k for k in reaction),"patch_tension_Pa","pressure_governs","least_contact","issue_allowed"])
    for key,row in sorted(data["combinations"].items()):
        for support,pad in sorted(row["footings"].items()):
            contact=pad["contact"]
            def governs(metric):
                active=data["support_envelope"][metric]
                return int((key,support)==(active["case"],active["support"]))
            writer.writerow([report["input_sha256"],row["request_sha256"],pad["replay_sha256"],
                             csv_label(data["basis"]["revision"]),csv_label(key),csv_label(support),csv_label(pad["id"]),
                             contact["contact_fraction"],contact["pressure_upper_Pa"],contact["opening_upper_m"],
                             *pad["column_reaction_N_Nm"],pad["peak_top_tension_Pa"],governs("pressure_upper_Pa"),
                             governs("minimum_contact_fraction"),0])
    return output.getvalue().encode("utf-8")
