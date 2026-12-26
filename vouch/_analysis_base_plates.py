"""One-way six-action transfer to physical trial anchors in the reinforced pads."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,np
from ._analysis_loads import fingerprint,_keys,_label
from ._analysis_modes import numerical
from ._analysis_footing_sections import _calculate
from ._analysis_end_plate import end_plate
from ._analysis_base_layout import validate,layouts,assemble


def _origin(study,expected):
    revision=None
    for name in (*expected,"warehouse_space"):
        _keys(study,("operation","revision","source","input"))
        if study["operation"]!=name:
            raise AnalysisError("Expected "+name+" in the base plate source chain")
        _label(study["source"],"base plate study source")
        rev=_label(study["revision"],"base plate study revision")
        if revision is None:
            revision=rev
        if revision!=rev:
            raise AnalysisError("All source studies must share the same revision")
        if name=="warehouse_space":
            return study
        if not isinstance(study["input"],dict) or "study" not in study["input"]:
            raise AnalysisError("Expected a nested study for the base plate trial")
        study=study["input"]["study"]


def _transfer(reaction,record,t):
    # Soil results give the action on the frame. The hardware sees its opposite.
    Q=np.asarray(record["axes"])
    force=-Q@reaction[:3]
    moment=-Q@reaction[3:]
    offset=np.array([0.,0.,t])
    at_cut=moment-np.cross(offset,force)
    check=np.r_[Q.T@force,Q.T@(at_cut+np.cross(offset,force))]+reaction
    if max(abs(check))>1.e-10*max(1.,max(map(abs,reaction))):
        raise AnalysisError("The plate and column reference points give inconsistent forces or moments")
    return dict(reaction_global_N_Nm=reaction,underside_N_Nm=np.r_[force,moment].tolist(),
                column_cut_N_Nm=np.r_[force,at_cut].tolist(),return_error_N_Nm=check.tolist())


def _plan(frame,foundation,definition):
    from .analysis_studies import run_study
    validate(definition)
    space=_origin(frame,("warehouse_link_clearance","warehouse_joint_assembly","portal_knee_welds"))
    source=_origin(foundation,("warehouse_footing_sections","warehouse_soil_cases","warehouse_footings"))
    if fingerprint(space)!=fingerprint(source):
        raise AnalysisError("The fitted structure and reinforced pads require one identical warehouse_space request")
    _keys(foundation["input"],("study","layout","basis_sha256"))
    steel=run_study(frame)["result"]
    if steel["status"]!="calculated":
        raise AnalysisError("Resolve the fitted link envelopes before the column bases")
    capture={}
    pads,plans=_calculate(**foundation["input"],support_capture=capture)
    if pads["status"]!="calculated":
        raise AnalysisError("Resolve missing soil reactions or inconsistent footing cuts before the column bases")
    first=next(iter(capture.values()))
    records=layouts(definition,{"nodes":first[2]},steel["detail_model"],first[0],plans)
    actions={}
    for case,(shapes,reactions,nodes) in capture.items():
        if set(reactions)!=set(records):
            raise AnalysisError("A support set differs between the frame cases")
        actions[case]={}
        for key,record in records.items():
            same=shapes[key]["physical"]==first[0][key]["physical"]
            if not same or nodes[key]!=first[2][key]:
                raise AnalysisError("A physical support location differs between the frame cases")
            actions[case][key]=_transfer(reactions[key],record,definition["plate"]["thickness_m"])
    blocked=[key for key,r in records.items() if not r["feasible"]]
    basis=dict(source=definition["source"],revision=source["revision"],site=pads["basis"]["site"],
               frame_sha256=fingerprint(frame),foundation_sha256=fingerprint(foundation),space_sha256=fingerprint(space),
               definition_sha256=fingerprint(definition),steel_model_sha256=steel["model_sha256"],
               reinforced_model_sha256=pads["basis"]["detail_sha256"],layouts=records,actions=actions,
               cases=sorted(actions),supports=sorted(records),blocked=blocked,review_required=True,issue_allowed=False)
    basis["basis_sha256"]=fingerprint(dict(schema="trial-anchor-coordination-v1",**basis))
    return basis,space,steel,pads


def _checked(frame,foundation,definition,basis_sha256):
    trial=_plan(frame,foundation,definition)
    if trial[0]["basis_sha256"]!=basis_sha256:
        raise AnalysisError("Stale base plate basis. Check the anchor search, shared geometry and reactions")
    return trial


def _job(basis,definition,combination,support):
    _label(combination,"combination")
    _label(support,"support")
    if combination not in basis["actions"] or support not in basis["layouts"]:
        raise AnalysisError("Choose a replayable base plate combination and support")
    if support in basis["blocked"]:
        raise AnalysisError("No candidate satisfies the clearance at "+support)
    row=basis["layouts"][support]
    w,h=row["size_m"]
    a=definition["anchor"]
    source=definition["source"]
    plate=dict(size_m=[w,h],thickness_m=definition["plate"]["thickness_m"])
    contact=dict(source=source,bounds_xy_m=[-w/2.,-h/2.,w/2.,h/2.],assumption=definition["assumption"],
                 stiffness_Pa_m=definition["contact_stiffness_Pa_m"])
    bolts={row["plate_id"]+f"-rod-{index:02}":dict(source=source,xy_m=point,
           diameter_m=a["diameter_m"],hole_diameter_m=a["hole_m"],relative_stiffness=1.,
           tension_stiffness_N_m=definition["tension_stiffness_N_m"])
           for index,point in enumerate(row["xy_m"],1)}
    forces=basis["actions"][combination][support]["underside_N_Nm"]
    action=dict(force_N=forces[:3],moment_Nm=forces[3:],
                source=f'{combination} at {support} | underside | {basis["basis_sha256"]}')
    data=dict(plate=plate,contact=contact,bolts=bolts,action=action)
    if definition.get("limits") is not None:
        data["limits"]=deepcopy(definition["limits"])
    return dict(operation="end_plate",source=source,revision=basis["revision"],input=data)


@numerical
def warehouse_base_plate_basis(frame,foundation,definition):
    return _plan(frame,foundation,definition)[0]


@numerical
def warehouse_base_plate_study(frame,foundation,definition,basis_sha256,combination,support):
    basis=_checked(frame,foundation,definition,basis_sha256)[0]
    return _job(basis,definition,combination,support)


def _contacts(model,screen,layouts):
    """Check the coincident seat planes exactly. Retain every tessellation review."""
    parts={obj["id"]:obj for obj in model["elements"]}
    expected={}
    for row in layouts.values():
        plate=row["plate_id"]
        for n in range(1,5):
            rod=plate+f"-rod-{n:02}"
            for lower,upper in ((plate,rod+"-collar"),(rod+"-head",rod)):
                expected[frozenset((lower,upper))]=(lower,upper)
    seats=[]
    unresolved=[]
    for event in screen["issues"]:
        pair=expected.get(frozenset(event["elements"]))
        if pair and event["kind"]=="review" and event["depth_m"]<=1.e-10:
            lower,upper=map(parts.get,pair)
            gap=upper["origin"][2]-lower["origin"][2]-lower["size"][2]
            if abs(gap)<=1.e-10 and all(p["axes"][2]==[0.,0.,1.] for p in (lower,upper)):
                seats.append(dict(id=event["id"],lower=lower["id"],upper=upper["id"],gap_m=gap))
                continue
        unresolved.append(event)
    return seats,unresolved


def _envelope(states):
    peaks={}
    for case,rows in states.items():
        for key,data in rows.items():
            values=dict(data["peaks"])
            for k in ("max_pressure_Pa","pressure_ratio"):
                if k in data["normal"]:
                    values[k]=dict(value=data["normal"][k],bolt=None)
            for metric,item in values.items():
                if metric not in peaks or item["value"]>peaks[metric]["value"]:
                    peaks[metric]=dict(combination=case,support=key,**item)
    return peaks


@numerical
def warehouse_base_plates(frame,foundation,definition,basis_sha256):
    b,space,steel,pads=_checked(frame,foundation,definition,basis_sha256)
    result=dict(basis=b,issue_allowed=False,review_required=True,peaks={},combinations={},status="incomplete",
                warnings=[
                    "A trial rigid base plate replaces the upper part of each footing patch load path.",
                    "The force at each plate is the negative of its original frame reaction. Hardware changes do not feed back.",
                    "Check the collar, nut, threads, embedment, transfer to the bars and concrete, column welds and all link ends.",
                    "The anchors have independent shear and tension springs. No pretension, friction, prying or plate flexure.",
                    "Check all circular seat contacts, hosted bar exclusions and intentional anchor embedments.",
                    "Steel changes exclude fasteners beyond the modelled rods, collars and lower heads.",
                    "No construction release, soil capacity, anchorage resistance or code check.",
                ],scope="Rigid local plates at the support plane. All material, geometry and spring data require review.")
    if b["blocked"]:
        result["warnings"].append("The clearance search has no feasible candidate at one or more supports.")
        return result
    try:
        model,cuts,links,screen,totals=assemble(b["layouts"],definition,space,steel,pads,frame["input"]["definition"])
    except ValueError as error:
        raise AnalysisError(str(error)) from error
    seats,other=_contacts(model,screen,b["layouts"])
    result.update(column_trims=cuts,brace_trims=links,geometry_screen=screen,seat_contacts=seats,unresolved=other)
    if other:
        result.update(status="geometry_conflict")
        result["warnings"].append("Resolve the remaining physical contacts before the plate checks.")
        return result
    states={}
    for case in b["cases"]:
        states[case]={}
        for key in b["supports"]:
            request=_job(b,definition,case,key)
            data=end_plate(**request["input"])
            states[case][key]=dict(request_sha256=fingerprint(request),**data)
        net=math.fsum(item["plate_net_volume_m3"] for item in states[case].values())
        if not math.isclose(net,totals["base_volumes_m3"]["plate"],rel_tol=1.e-9,abs_tol=1.e-12):
            raise AnalysisError("The net plate and contact geometries differ")
    totals.update(minimum_margin_m=min(row["margin_m"] for row in b["layouts"].values()),
                  case_support_pairs=len(states)*len(b["supports"]),round_seat_reviews=len(seats),
                  max_residual_N_Nm=[max(abs(row["residual_N_Nm"][i]) for case in states.values()
                                         for row in case.values()) for i in range(6)])
    peaks=_envelope(states)
    ratios=[name for name,row in peaks.items() if name.endswith("_ratio") and row["value"]>1.]
    if ratios:
        result["warnings"].append("One or more supplied force or pressure ratios exceed one.")
    result.update(status="calculated",totals=totals,combinations=states,peaks=peaks,over_limits=ratios,
                  detail_model=model,model_sha256=fingerprint(model))
    return result


def base_csv(request,report):
    from io import StringIO
    import csv
    from ._ifc_civil import csv_label
    if fingerprint(request)!=report["input_sha256"]:
        raise AnalysisError("The base plate schedule is stale")
    r=report["result"]
    if r["status"]!="calculated":
        raise AnalysisError("Resolve the base plate layout and all reactions before the schedule")
    stream=StringIO(newline="")
    writer=csv.writer(stream,lineterminator="\n")
    writer.writerow(["revision","input_sha256","basis_sha256","model_sha256","case","support","plate","rod",
                     "x_m","y_m","margin_m","fx_N","fy_N","fz_N","mx_Nm","my_Nm","mz_Nm",
                     "shear_x_N","shear_y_N","shear_N","tension_N","bearing_Pa","peak_contact_Pa",
                     "interaction_ratio","review_required","issue_allowed"])
    b=r["basis"]
    for case,rows in r["combinations"].items():
        for key,data in rows.items():
            layout=b["layouts"][key]
            for rod,item in data["bolts"].items():
                writer.writerow([csv_label(report["revision"]),report["input_sha256"],b["basis_sha256"],
                                 r["model_sha256"],csv_label(case),csv_label(key),csv_label(layout["plate_id"]),csv_label(rod),*item["xy_m"],layout["margin_m"],
                                 *b["actions"][case][key]["underside_N_Nm"],*item["shear_xy_N"],
                                 item["shear_N"],item["tension_N"],item["nominal_hole_bearing_Pa"],
                                 data["normal"]["max_pressure_Pa"],item.get("interaction_ratio",""),1,0])
    return stream.getvalue().encode("utf-8")
