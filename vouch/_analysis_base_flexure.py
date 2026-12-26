"""One-way flexible base plate comparisons for every support and load group."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,_number,np
from ._analysis_loads import fingerprint,_keys,_label
from ._analysis_modes import numerical
from ._analysis_flexible_plate import _controls,_from_result,_plate_trials
from ._analysis_plate_strip import PlateGrid


def _application(settings,key,case):
    return dict(settings["application"],support=key,combination=case)


def _plan(study,settings):
    from .analysis_studies import run_study
    _keys(study,("operation","revision","source","input"))
    if study["operation"]!="warehouse_base_plates":
        raise AnalysisError("Start from a coordinated warehouse_base_plates request")
    _keys(settings,("application","solver"))
    app=settings["application"]
    _keys(app,("kind","source","shear_model","bearing_diameter_m","action_factor"))
    _label(app["source"],"base plate flexure source")
    _number(app["action_factor"],"action factor",positive=True)
    _number(app["bearing_diameter_m"],"bearing diameter",positive=True)
    if app["kind"]!="column_faces" or app["shear_model"]!="uniform_plus_torsion":
        raise AnalysisError("Confirm column_faces with uniform_plus_torsion traction")
    opts=settings["solver"]
    _keys(opts,("cells","material","motion_limits"),
          ("tolerance","max_iterations","contact_order","refinement","contact_boundary"))
    controls=_controls(**opts)
    data=run_study(study)["result"]
    if data["status"]!="calculated":
        raise AnalysisError("Resolve the rigid base plate study before the group comparison")
    b=data["basis"]
    if b["revision"]!=study["revision"]:
        raise AnalysisError("The base plate comparison requires one revision")
    if app["bearing_diameter_m"]!=study["input"]["definition"]["anchor"]["collar_outer_m"]:
        raise AnalysisError("Match the actual collar diameter")
    sizes={tuple(item["size_m"]) for item in b["layouts"].values()}
    for size in sizes:
        for grid in controls[3]:
            PlateGrid(size,grid)
    item=dict(study_sha256=fingerprint(study),rigid_result_sha256=fingerprint(data),settings_sha256=fingerprint(settings),
              site=b["site"],revision=b["revision"],source=app["source"],cases=b["cases"],supports=b["supports"],
              plate_ids={k:v["plate_id"] for k,v in b["layouts"].items()},model_sha256=data["model_sha256"],
              base_basis_sha256=b["basis_sha256"],action_factor=app["action_factor"],grids=controls[3],
              case_support_pairs=len(b["cases"])*len(b["supports"]),
              contact_boundary=controls[-1] is not None,review_required=True,issue_allowed=False)
    item["total_cell_cases"]=item["case_support_pairs"]*sum(math.prod(level) for level in controls[3])
    item["basis_sha256"]=fingerprint(dict(schema="warehouse-base-flexure-v1",**item))
    return item,data,controls


def _checked(study,settings,basis_sha256):
    tasks=_plan(study,settings)
    if tasks[0]["basis_sha256"]!=basis_sha256:
        raise AnalysisError("Stale group plate basis. Review the frame, contact, grid series and hardware")
    return tasks


def _source(study,data,settings,case,key):
    app=_application(settings,key,case)
    flex=_from_result(study,app,data,app["bearing_diameter_m"]*.5,app["action_factor"])
    q=dict(operation="flexible_plate",revision=study["revision"],source=app["source"],
           input=dict(study=study,application=app,basis_sha256=flex["basis_sha256"],**settings["solver"]))
    return q,flex


@numerical
def warehouse_base_flexure_basis(study,settings):
    return _plan(study,settings)[0]


@numerical
def warehouse_base_flexure_study(study,settings,basis_sha256,combination,support):
    _label(combination,"combination")
    _label(support,"support")
    _,data,_=_checked(study,settings,basis_sha256)
    return deepcopy(_source(study,data,settings,combination,support)[0])


def _summary(q,plate,limits):
    basis=plate["basis"]
    r=basis["rigid"]
    ref=plate["refinement"]
    entry=dict(status="calculated",request_sha256=fingerprint(q),plate_id=basis["plate_id"],
               action=basis["action"],peak_abs_w_m=plate["response"]["peak_abs_w_m"],
               peak_bending_Pa=plate["plate"]["peak_bending_Pa"],pressure_upper_Pa=plate["contact"]["pressure_upper_Pa"],
               compressed_m2=plate["contact"]["contact_area_m2"],rigid_compressed_m2=r["normal"]["contact_area_m2"],
               rigid_max_pressure_Pa=r["normal"]["max_pressure_Pa"],compression_N=plate["contact"]["compression_N"],
               energy_J=plate["strain_energy_J"],energy_error=plate["relative_energy_error"],
               equilibrium=plate["equilibrium"],refinement=ref,grid_checked=ref["two_successive_changes_within_tolerance"],
               bolts=plate["bolts"],integration=plate.get("contact_boundary"),load_projection=plate["load_projection"])
    if limits:
        entry["pressure_ratio"]=entry["pressure_upper_Pa"]/limits["contact_pressure_Pa"]
    for uid,row in entry["bolts"].items():
        row["shear_N"]=math.hypot(*row["rigid_shear_xy_N"])
        row["nominal_hole_bearing_Pa"]=r["bolts"][uid]["nominal_hole_bearing_Pa"]
        if limits:
            combine=math.hypot if limits["exponent"]==2. else lambda a,b:a+b
            shear=row["shear_N"]/limits["shear_N"]
            row["interaction_ratio"]=combine(row["tension_N"]/limits["tension_N"],shear)
            row["rigid_interaction_ratio"]=combine(row["rigid_tension_N"]/limits["tension_N"],shear)
            row["hole_bearing_ratio"]=row["nominal_hole_bearing_Pa"]/limits["hole_bearing_Pa"]
    return entry


def _peaks(states):
    values={}
    for case,rows in states.items():
        for key,plate in rows.items():
            def include(name,value,bolt=None):
                if name not in values or value>values[name]["value"]:
                    values[name]=dict(value=value,plate_id=plate["plate_id"],bolt=bolt,combination=case,support=key,
                                      grid_checked=plate["grid_checked"],request_sha256=plate["request_sha256"])
            for field in ("pressure_upper_Pa","peak_abs_w_m","peak_bending_Pa","pressure_ratio","energy_J"):
                if field in plate:
                    include(field,plate[field])
            for uid,row in plate["bolts"].items():
                include("absolute_tension_change_N",abs(row["change_N"]),uid)
                for field in ("tension_N","mean_head_pressure_Pa","shear_N","interaction_ratio","hole_bearing_ratio"):
                    if field in row:
                        include(field,row[field],uid)
    return values


@numerical
def warehouse_base_flexure(study,settings,basis_sha256):
    b,base,controls=_checked(study,settings,basis_sha256)
    limits=study["input"]["definition"].get("limits")
    solver=settings["solver"]
    states={}
    blocked=[]
    grid_review=[]
    for case in b["cases"]:
        entries={}
        for key in b["supports"]:
            q,flex=_source(study,base,settings,case,key)
            try:
                d=_plate_trials(flex,solver["material"],solver["motion_limits"],controls,False)
                record=_summary(q,d,limits)
            except (ArithmeticError,AnalysisError,np.linalg.LinAlgError) as exc:
                record=dict(status="blocked",reason=str(exc),request_sha256=fingerprint(q),plate_id=b["plate_ids"][key])
                blocked.append(dict(combination=case,support=key,**record))
            else:
                if not record["grid_checked"]:
                    grid_review.append(dict(combination=case,support=key,request_sha256=record["request_sha256"]))
            entries[key]=record
        states[case]=entries
    peaks={} if blocked else _peaks(states)
    outside=[key for key,row in peaks.items() if key.endswith("_ratio") and row["value"]>1.]
    warnings=[
        "These one-way plate comparisons use the solved frame reaction at each support.",
        "The three steel faces carry affine traction. Whole-area contact and rod tension use independent unilateral springs.",
        "Gross stiffness includes the hole regions. The compressed area and collar bearings exclude the bores.",
        "The support and frame reactions do not change. The local flexible plate response can differ from its rigid source.",
        "Check the steel, load path, contact, local stresses, transfer into the reinforced host and mesh sensitivity.",
        "No slip, column flexure, prying resistance, thread, weld, bond, anchorage, yielding, fatigue or code check.",
    ]
    if blocked:
        warnings.append(f"{len(blocked)} support cases are blocked. Combined peaks and the rod schedule are unavailable.")
    if grid_review:
        warnings.append(f"{len(grid_review)} support cases lack two successive grid comparisons within the supplied tolerances.")
    if outside:
        warnings.append("The trial assumptions produce one or more ratios above one.")
    return dict(basis=b,status="incomplete" if blocked else "calculated",combinations=states,blocked=blocked,peaks=peaks,
                grid_review=grid_review,over_limits=outside,limits_supplied=limits is not None,warnings=warnings,
                issue_allowed=False,review_required=True,
                scope="Comparative plate response at existing base joints. The grid review remains separate from equilibrium.")


def flexure_csv(request,report):
    from io import StringIO
    import csv
    from ._ifc_civil import csv_label
    if fingerprint(request)!=report["input_sha256"]:
        raise AnalysisError("The flexible base schedule is stale")
    d=report["result"]
    if d["status"]!="calculated":
        raise AnalysisError("Resolve all flexible plate trials before the schedule")
    stream=StringIO(newline="")
    out=csv.writer(stream,lineterminator="\n")
    out.writerow(["input_sha256","request_sha256","revision","combination","support","plate_id","rod",
         "rigid_tension_N","tension_N","change_N","shear_N","mean_head_pressure_Pa","rigid_interaction_ratio",
         "interaction_ratio","rigid_max_pressure_Pa","pressure_upper_Pa","rigid_compressed_m2","compressed_m2",
         "peak_bending_Pa","peak_abs_w_m","grid_checked","issue_allowed"])
    for case,rows in d["combinations"].items():
        for key,plate in rows.items():
            for uid,row in plate["bolts"].items():
                out.writerow([report["input_sha256"],plate["request_sha256"],csv_label(report["revision"]),
                         csv_label(case),csv_label(key),csv_label(plate["plate_id"]),csv_label(uid),
                         *[row[n] for n in ("rigid_tension_N","tension_N","change_N","shear_N","mean_head_pressure_Pa")],
                         row.get("rigid_interaction_ratio",""),row.get("interaction_ratio",""),
                         *[plate[n] for n in ("rigid_max_pressure_Pa","pressure_upper_Pa","rigid_compressed_m2",
                                               "compressed_m2","peak_bending_Pa","peak_abs_w_m")],
                         int(plate["grid_checked"]),0])
    return stream.getvalue().encode("utf-8")
