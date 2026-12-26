"""Compare all identified footing cuts to a compression-only concrete section."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,np
from ._analysis_loads import fingerprint,_keys,_label
from ._analysis_modes import numerical
from ._analysis_footing_sections import _calculate,_job
from ._analysis_cracked import _settings,_solve


def _plan(study,settings):
    _settings(settings)
    _keys(study,("operation","source","revision","input"))
    if study["operation"]!="warehouse_footing_sections":
        raise AnalysisError("Select the full warehouse_footing_sections request")
    if settings["matrix"]!="host":
        raise AnalysisError("Select the host concrete from the full-width footing sections")
    _label(study["source"],"footing cut study source")
    _keys(study["input"],("study","layout","basis_sha256"))
    data,plans=_calculate(**study["input"])
    if data["status"]!="calculated":
        raise AnalysisError("Resolve incomplete footing cuts before the no-tension comparison")
    b=data["basis"]
    if study["revision"]!=b["revision"]:
        raise AnalysisError("The footing section set and the comparison revisions differ")
    result=dict(study_sha256=fingerprint(study),result_sha256=fingerprint(data),settings_sha256=fingerprint(settings),
                source=study["source"],revision=study["revision"],site=b["site"],section_basis_sha256=b["basis_sha256"],
                total_cut_cases=b["total_cut_cases"],cases=sorted(data["combinations"]),bar_count=b["bar_count"],
                strain_bound=settings["strain_bound"],supports={key:dict(id=v["id"],cuts=sorted(v["sections"]))
                for key,v in b["supports"].items()},issue_allowed=False,review_required=True)
    result["basis_sha256"]=fingerprint(dict(schema="no-tension-pad-cuts-v1",**result))
    return result,data,plans


def _checked(study,settings,basis_sha256):
    plan=_plan(study,settings)
    if plan[0]["basis_sha256"]!=basis_sha256:
        raise AnalysisError("Stale no-tension trial. Review the original cut forces, steel and strain settings")
    return plan


def _section(data,plans,settings,combination,support,cut):
    try:
        row=data["combinations"][combination]["sections"][support][cut]
    except KeyError as exc:
        raise AnalysisError("Select an available footing combination, support and cut") from exc
    b=data["basis"]
    job=_job(plans[support],cut,row["action_N_Nm"],b["source"],b["revision"])
    if fingerprint(job)!=row["section_sha256"]:
        raise AnalysisError("The uncracked cut request changed before the comparison")
    return dict(operation="cracked_section",source=settings["source"],revision=b["revision"],
                input=dict(study=job,settings=deepcopy(settings)))


@numerical
def warehouse_cracked_sections_basis(study,settings):
    return _plan(study,settings)[0]


@numerical
def warehouse_cracked_section_study(study,settings,basis_sha256,combination,support,cut):
    for value in (combination,support,cut):
        _label(value,"cut selection")
    _,data,plans=_checked(study,settings,basis_sha256)
    return _section(data,plans,settings,combination,support,cut)


def _entry(request):
    trial=_solve(**request["input"])
    gross=trial["comparison"]
    host=trial["compression"]
    return dict(request_sha256=fingerprint(request),result_sha256=fingerprint(trial),
                source_section_sha256=trial["basis"]["study_sha256"],state=trial["state"],
                status="calculated" if trial["within_strain_bound"] else "outside_strain_bound",
                updates=len(trial["history"]),reduced_steps=sum(p["step_factor"]<1. for p in trial["history"]),
                relative_residual=trial["relative_residual"],applied_N_Nm=trial["applied_N_Nm"],
                recovered_N_Nm=trial["recovered_N_Nm"],strain_curvature=trial["strain_curvature"],
                greatest_absolute_strain=trial["greatest_absolute_strain"],net_compression_fraction=host["net_fraction"],
                curvature_per_m=math.hypot(*trial["strain_curvature"][1:]),
                curvature_change_per_m=gross["curvature_change_per_m"],
                minimum_bar_Pa=trial["minimum_bar_Pa"],minimum_bar=trial["minimum_bar"],
                maximum_bar_Pa=trial["maximum_bar_Pa"],maximum_bar=trial["maximum_bar"],
                minimum_concrete_Pa=host["minimum_Pa"],uncracked_maximum_bar_Pa=gross["uncracked_bar_max_Pa"],
                uncracked_minimum_bar_Pa=gross["uncracked_bar_min_Pa"],stored_energy_J_m=trial["stored_energy_J_m"])


def _rank(peaks,key,row):
    for name,value in (("bar_tension_Pa",max(0.,row["maximum_bar_Pa"])),
                       ("bar_compression_Pa",max(0.,-row["minimum_bar_Pa"])),
                       ("concrete_compression_Pa",max(0.,-row["minimum_concrete_Pa"])),
                       ("absolute_strain",row["greatest_absolute_strain"]),
                       ("curvature_per_m",row["curvature_per_m"]),
                       ("curvature_change_per_m",row["curvature_change_per_m"])):
        if name in peaks and peaks[name]["value"]>=value:
            continue
        peak=dict(key,value=value,request_sha256=row["request_sha256"],applied_N_Nm=row["applied_N_Nm"])
        if name in ("bar_tension_Pa","bar_compression_Pa") and value>0.:
            peak["bar_id"]=row["maximum_bar" if name=="bar_tension_Pa" else "minimum_bar"]
        peaks[name]=peak


@numerical
def warehouse_cracked_sections(study,settings,basis_sha256):
    b,data,plans=_checked(study,settings,basis_sha256)
    states={}
    peaks={}
    blocked=[]
    outside=[]
    active={}
    worst=0.
    count=0
    maximum_updates=0
    warnings=list(data["warnings"])+[
        "The second section calculation omits tensile concrete. It does not update support action or stiffness.",
        "The supplied strain bound limits the comparison. Review steel yield, bond, concrete damage and shear separately."]
    for case,entry in data["combinations"].items():
        records={}
        for support,sections in entry["sections"].items():
            results={}
            for cut in sections:
                key=dict(case=case,support=support,cut=cut,footing_id=b["supports"][support]["id"])
                request=_section(data,plans,settings,case,support,cut)
                try:
                    row=_entry(request)
                except (AnalysisError,ArithmeticError,np.linalg.LinAlgError) as exc:
                    row=dict(status="blocked",reason=str(exc),request_sha256=fingerprint(request))
                    blocked.append(dict(key,reason=str(exc)))
                else:
                    if row["status"]!="calculated":
                        outside.append(dict(key,strain=row["greatest_absolute_strain"]))
                    count+=1
                    worst=max(worst,row["relative_residual"])
                    maximum_updates=max(maximum_updates,row["updates"])
                    active[row["state"]]=active.get(row["state"],0)+1
                    _rank(peaks,key,row)
                results[cut]=row
            records[support]=results
        states[case]=dict(factors=entry["factors"],sections=records)
    complete=not (outside or blocked)
    if not complete:
        warnings.append(f"{len(blocked)} unresolved and {len(outside)} outside the strain range. Combined peaks withheld.")
    return dict(status="calculated" if complete else "incomplete",basis=b,combinations=states,blocked=blocked,
                outside_strain_bound=outside,states=active,solved=count,maximum_updates=maximum_updates,
                maximum_relative_residual=worst,peaks=peaks if complete else {},issue_allowed=False,
                review_required=True,warnings=warnings,
                scope="Local no-tension elastic comparison under the original three normal stress resultants. "
                      "No crack initiation prediction, reinforcement sizing or regulatory approval.")


def cracked_csv(request,report):
    import csv
    from io import StringIO
    from ._ifc_civil import csv_label
    if fingerprint(request)!=report["input_sha256"]:
        raise AnalysisError("The no-tension comparison table is stale")
    data=report["result"]
    if data["status"]!="calculated":
        raise AnalysisError("Resolve all section comparisons before exporting the table")
    stream=StringIO(newline="")
    writer=csv.writer(stream,lineterminator="\n")
    writer.writerow(["input_sha256","section_sha256","comparison_sha256","revision","case","support","cut",
                     "state","updates","relative_residual","net_compression_fraction","axial_N","moment_y_Nm","moment_z_Nm",
                     "strain","curvature_y_per_m","curvature_z_per_m","curvature_change_per_m","absolute_peak_strain",
                     "uncracked_minimum_bar_Pa","uncracked_maximum_bar_Pa","minimum_bar_Pa","maximum_bar_Pa",
                     "minimum_bar_id","maximum_bar_id","minimum_concrete_Pa","energy_J_per_m","issue_allowed"])
    for case,entries in data["combinations"].items():
        for key,cuts in entries["sections"].items():
            for name,row in cuts.items():
                writer.writerow([report["input_sha256"],row["source_section_sha256"],row["request_sha256"],
                                 csv_label(data["basis"]["revision"]),csv_label(case),csv_label(key),csv_label(name),
                                 row["state"],row["updates"],row["relative_residual"],row["net_compression_fraction"],
                                 *row["applied_N_Nm"],*row["strain_curvature"],row["curvature_change_per_m"],
                                 row["greatest_absolute_strain"],row["uncracked_minimum_bar_Pa"],row["uncracked_maximum_bar_Pa"],
                                 row["minimum_bar_Pa"],row["maximum_bar_Pa"],csv_label(row["minimum_bar"]),
                                 csv_label(row["maximum_bar"]),row["minimum_concrete_Pa"],row["stored_energy_J_m"],0])
    return stream.getvalue().encode("utf-8")
