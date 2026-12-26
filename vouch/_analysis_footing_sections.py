"""Explicit straight reinforcement and full-width cuts on warehouse pads."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,_ids,_number,np
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical
from ._analysis_footing_cuts import ContactField,axes
from ._analysis_rebar import straight_reinforcement
from ._analysis_sections import _properties,section_analysis
from ._analysis_soil_cases import _checked as _group
from ._analysis_soil_frame import _basis as _single,_evaluate


def _materials(spec,raw,concrete):
    steel=spec["steel"]
    _keys(steel,("material","source","elastic_modulus","density_kg_m3"))
    _ids(spec["layers"],"pad reinforcement layers")
    _label(steel["source"],"pad steel source")
    _label(steel["material"],"bar grade")
    _number(steel["elastic_modulus"],"steel modulus",positive=True)
    _number(steel["density_kg_m3"],"steel density",positive=True)
    if steel["material"]==raw["material"]:
        raise AnalysisError("Use distinct labels for the steel and concrete materials")
    for name,layer in spec["layers"].items():
        if (not isinstance(layer,dict) or layer.get("material")!=steel["material"] or
                layer.get("density_kg_m3")!=steel["density_kg_m3"]):
            raise AnalysisError("Use the declared steel grade and density in layer "+name)
    return {
        raw["material"]:{"class":"concrete","source":concrete["source"],"elastic_modulus":concrete["elastic_modulus"],
                         "density_kg_m3":raw["density_kg_m3"]},
        steel["material"]:{"class":"steel","source":steel["source"],"elastic_modulus":steel["elastic_modulus"],
                           "density_kg_m3":steel["density_kg_m3"]},
    }


def _locations(pad,offsets):
    if not isinstance(offsets,list) or not 1<=len(offsets)<=8:
        raise AnalysisError("Supply one to eight cut offsets per patch edge")
    values=[_number(value,"cut offset") for value in offsets]
    if min(values)<0. or any(b-a<1.e-6 for a,b in zip(values,values[1:])):
        raise AnalysisError("Select increasing non-negative cut offsets at least one micrometre apart")
    for axis,name in enumerate("xy"):
        centre=pad["column_centre_m"][axis]
        radius=pad["column_patch_m"][axis]/2.
        for side,sign in (("low",-1.),("high",1.)):
            for j,offset in enumerate(values,1):
                position=centre+sign*(radius+offset)
                if min(position,pad["physical"]["size"][axis]-position)<1.e-6:
                    raise AnalysisError("Choose a section inside the footing beyond the column patch")
                yield f"{name}-{side}-{j:02}",axis,side,offset,position


def _profile(pad,geo,material,axis,side,offset,position):
    host=pad["physical"]
    size=np.asarray(host["size"])
    Q=axes(axis)
    centre=size/2.
    centre[axis]=position
    parts={"host":dict(shape="rectangle",centre_yz_m=[0.,0.],depth_m=float(size[1-axis]),
                       width_m=float(size[2]),material=host["material"])}
    extent={}
    omitted=[]
    for uid,bar in geo["bars"].items():
        layer=geo["schedule"][bar["layer"]]
        if layer["direction"]!="xy"[axis]:
            continue
        a,b=bar["start_m"][axis],bar["end_m"][axis]
        if min(abs(position-a),abs(position-b))<=1.e-9:
            raise AnalysisError("A section coincides with a parallel bar end. Move the cut or change the cover")
        if not a<position<b:
            omitted.append(uid)
            continue
        extent[uid]=position-a if side=="low" else b-position
        local=Q@(np.asarray(bar["start_m"])-centre)
        parts[uid]=dict(shape="circle",host="host",centre_yz_m=local[1:].tolist(),
                        diameter_m=bar["diameter_m"],material=layer["material"])
    if not extent:
        raise AnalysisError("Each full-width section must intersect explicit longitudinal reinforcement")
    props=_properties(material,parts)[1]
    elastic=centre+np.r_[0.,props["elastic_centroid_yz_m"]]@Q
    frame=np.asarray(host["axes"])
    definition=dict(direction="xy"[axis],side=side,offset_m=offset,coordinate_m=position,
                    elastic_centre_pad_m=elastic.tolist(),world_centre_m=(host["origin"]+elastic@frame).tolist(),
                    world_axes=(Q@frame).tolist(),properties=props,parallel_bars=len(extent),
                    outboard_length_m=extent,omitted_parallel_bars=omitted,minimum_outboard_m=min(extent.values()),
                    profile_sha256=fingerprint(dict(parts=parts,materials=material)))
    return definition,parts


def _plan(study,layout):
    from .exchange import clashes
    _keys(study,("operation","revision","source","input"))
    if study["operation"]!="warehouse_soil_cases":
        raise AnalysisError("Select a warehouse_soil_cases request for the footing sections")
    _label(study["source"],"elastic combination source")
    _keys(study["input"],("study","settings","basis_sha256"))
    _keys(layout,("source","method","types","absolute_tolerances"))
    _label(layout["source"],"footing bar study")
    if layout["method"]!="full_width_uncracked":
        raise AnalysisError("Confirm full_width_uncracked sections for this comparison")
    limits=layout["absolute_tolerances"]
    _keys(limits,("contact_area_m2","force_N","moment_Nm"))
    for name,value in limits.items():
        _number(value,name,positive=True)
    group,requests,shared=_group(**study["input"])
    if group["revision"]!=study["revision"]:
        raise AnalysisError("Review the elastic combination revision before the bar layout")
    if set(requests)!=set(group["cases"]):
        raise AnalysisError("Resolve blocked rigid support cases before the footing section plan")
    base=next(iter(requests.values()))["input"]
    reference=base["study"]["input"]["types"]
    _keys(layout["types"],reference)
    pads=_single(base["study"],base["settings"],shared)[0]["pads"]
    detail=deepcopy(shared[0]["detail_model"])
    cuts=0
    bars=0
    excluded=[]
    support={}
    plans={}
    for key,pad in pads.items():
        spec=layout["types"][pad["type"]]
        _keys(spec,("source","layers","criteria","steel","offsets_m"))
        source=_label(spec["source"],"bar layout source")
        concrete=pad["input"]["material"]
        material=_materials(spec,reference[pad["type"]],concrete)
        bar_input=dict(project_id=detail["project_id"],host=pad["physical"],plane="xy",
                       layers=spec["layers"],criteria=spec["criteria"])
        job=dict(operation="straight_reinforcement",source=source,revision=study["revision"],input=bar_input)
        geo=straight_reinforcement(**bar_input)
        if geo["status"]!="modelled":
            raise AnalysisError(key+" has reinforcement conflicts. "+str(geo["conflicts"][0]))
        bars+=geo["total_bars"]
        if bars>4096:
            raise AnalysisError("Limit the footing set to 4096 straight bars")
        detail["elements"].extend(geo["detail_model"]["elements"])
        excluded.extend((uid,geo["host_id"]) for uid in geo["bars"])
        definitions={}
        profiles={}
        for name,*where in _locations(pad,spec["offsets_m"]):
            cuts+=len(requests)
            if cuts>2048:
                raise AnalysisError("Use at most 2048 section and case pairs")
            definitions[name],profiles[name]=_profile(pad,geo,material,*where)
        support[key]=dict(id=geo["host_id"],type=pad["type"],host_sha256=geo["host_sha256"],
                          schedule=geo["schedule"],minimum_bar_gap=geo["minimum_bar_gap"],
                          overlength_layers=geo["overlength_layers"],stock_checked=geo["stock_checked"],
                          steel_mass_kg=geo["total_kg"],bar_count=geo["total_bars"],bar_length_m=geo["total_m"],
                          sections=definitions,bar_study_sha256=fingerprint(job))
        plans[key]=dict(job=job,materials=material,profiles=profiles)
    try:
        check=clashes(detail,exclude=excluded)
    except ValueError as exc:
        raise AnalysisError(str(exc)) from exc
    if check["issues"]:
        raise AnalysisError("The reinforced footing layout has unresolved physical contacts")
    basis=dict(source=layout["source"],study_sha256=fingerprint(study),layout_sha256=fingerprint(layout),
               site=group["site"],revision=group["revision"],cases=group["cases"],supports=support,
               support_count=len(support),bar_count=bars,total_cut_cases=cuts,steel_mass_kg=math.fsum(
                   v["steel_mass_kg"] for v in support.values()),bar_length_m=math.fsum(v["bar_length_m"] for v in support.values()),
               detail_sha256=fingerprint(detail),excluded_host_pairs=bars,physical_checks=check,
               issue_allowed=False,review_required=True)
    basis["basis_sha256"]=fingerprint(dict(schema="full-width-pad-sections-v1",**basis))
    return basis,plans,detail,requests,shared


def _checked(study,layout,basis_sha256):
    plan=_plan(study,layout)
    if plan[0]["basis_sha256"]!=basis_sha256:
        raise AnalysisError("Stale footing section basis. Review all bar layouts, offsets and support states")
    return plan


@numerical
def warehouse_footing_sections_basis(study,layout):
    return _plan(study,layout)[0]


@numerical
def warehouse_footing_bar_study(study,layout,basis_sha256,support):
    plans=_checked(study,layout,basis_sha256)[1]
    if _label(support,"footing support") not in plans:
        raise AnalysisError("Choose a named physical footing support")
    return deepcopy(plans[support]["job"])


def _job(plan,name,action,source,revision):
    data=dict(parts=deepcopy(plan["profiles"][name]),materials=deepcopy(plan["materials"]),
              axial_N=action[0],moment_y_Nm=action[4],moment_z_Nm=action[5])
    return dict(operation="section",input=data,revision=revision,source=source)


def _panel(plan,name,record,source,revision):
    job=_job(plan,name,record["action_N_Nm"],source,revision)
    result=section_analysis(**job["input"])
    stress=result["stress"]
    host=stress["host"]
    bars=stress.keys()-{"host"}
    high=max(sorted(bars),key=lambda k:stress[k]["max_Pa"])
    low=min(sorted(bars),key=lambda k:stress[k]["min_Pa"])
    return dict(section_sha256=fingerprint(job),elastic_strain=result["strain_at_elastic_centre"],
                curvature_yz_per_m=result["curvature_yz_per_m"],host_min_Pa=host["min_Pa"],host_max_Pa=host["max_Pa"],
                bar_max_Pa=stress[high]["max_Pa"],bar_max_id=high,bar_min_Pa=stress[low]["min_Pa"],bar_min_id=low)


def _ties(basis,states):
    """Do not combine reaction components, stress or moments from distinct cuts."""
    peaks={}
    for name,row in states.items():
        for key,cuts in row["sections"].items():
            for cut,entry in cuts.items():
                N,Vy,Vz,T,My,Mz=entry["action_N_Nm"]
                values=dict(axial_N=abs(N),transverse_shear_N=abs(Vy),vertical_shear_N=abs(Vz),torsion_Nm=abs(T),
                            flexure_Nm=abs(My),in_plane_moment_Nm=abs(Mz),
                            bar_tension_Pa=max(0.,entry["bar_max_Pa"]),bar_compression_Pa=max(0.,-entry["bar_min_Pa"]),
                            host_tension_Pa=max(0.,entry["host_max_Pa"]),host_compression_Pa=max(0.,-entry["host_min_Pa"]))
                for metric,value in values.items():
                    if metric in peaks and peaks[metric]["value"]>=value:
                        continue
                    p=basis["supports"][key]
                    selected=dict(value=value,case=name,support=key,cut=cut,footing_id=p["id"],
                                  action_N_Nm=entry["action_N_Nm"],section_sha256=entry["section_sha256"])
                    if metric in ("bar_tension_Pa","bar_compression_Pa") and value>0.:
                        selected["bar_id"]=entry["bar_max_id" if metric=="bar_tension_Pa" else "bar_min_id"]
                    peaks[metric]=selected
    return peaks


def _calculate(study,layout,basis_sha256,*,support_capture=None):
    b,plans,detail,requests,shared=_checked(study,layout,basis_sha256)
    states={}
    limits=layout["absolute_tolerances"]
    problems=[]
    maximum={name:0. for name in limits}
    warnings=[
        "These are full-width axial and biaxial elastic stress trials. Check every cut and its force balance.",
        "The gross elastic solid supplies the reactions. Bar mass and stiffness do not feed back into the contact model.",
        "Parallel bars replace concrete in the section. Crossing bars have no axial stiffness in that section.",
        "The model assumes perfect bond and uncracked concrete. Verify cracking, bond, anchorage, shear and punching separately.",
        "Independent tangential springs still act on open parts of the base. No soil or connection verification.",
    ]
    for key,p in b["supports"].items():
        if p["overlength_layers"]:
            warnings.append(key+" includes bars beyond the declared stock length.")
        if not p["stock_checked"]:
            warnings.append(key+" has no stock length check.")
    for case,job in requests.items():
        try:
            data=_evaluate(**job["input"],shared=shared)
        except (ArithmeticError,AnalysisError,np.linalg.LinAlgError) as exc:
            states[case]=dict(status="blocked",reason=str(exc),request_sha256=fingerprint(job))
            warnings.append(case+" blocked. "+str(exc))
            continue
        if data["integration_warnings"]:
            warnings.append(case+" has a source contact integration discrepancy.")
        if data["tension_patches"]:
            warnings.append(case+" has tensile patch tractions. Verify load transfer through the column connection.")
        if support_capture is not None:
            support_capture[case]=(data["basis"]["pads"],
                                   {uid:p["column_reaction_N_Nm"] for uid,p in data["footings"].items()},
                                   data["frame_study"]["input"]["nodes"])
        entries={}
        for key,row in data["footings"].items():
            pad=data["basis"]["pads"][key]
            field=ContactField(pad,row)
            entries[key]={}
            for cut,definition in b["supports"][key]["sections"].items():
                record=field.cut(definition)
                record.update(_panel(plans[key],cut,record,b["source"],b["revision"]))
                issue=[k for k,v in record["error"].items() if v>limits[k]]
                if key in data["integration_warnings"]:
                    issue.append("source_contact_integration")
                for k in maximum:
                    maximum[k]=max(maximum[k],record["error"][k])
                if issue:
                    problems.append(dict(case=case,support=key,cut=cut,metrics=issue))
                record["outside_tolerances"]=issue
                entries[key][cut]=record
        states[case]=dict(status="calculated",request_sha256=fingerprint(job),result_sha256=fingerprint(data),
                          factors=data["basis"]["factors"],sections=entries,
                          tension_patches=data["tension_patches"],integration_warnings=data["integration_warnings"])
    failed=[key for key,row in states.items() if row["status"]=="blocked"]
    complete=not (failed or problems)
    if problems:
        warnings.append(f"{len(problems)} cut results exceed an integration or balance tolerance.")
    if not complete:
        warnings.append("Combined peaks and the schedule require all load cases and cut checks.")
    result=dict(basis=b,combinations=states,maximum_error=maximum,outside_tolerances=problems,blocked=failed,
                peaks=_ties(b,states) if complete else {},status="calculated" if complete else "incomplete",
                review_required=True,issue_allowed=False,warnings=warnings,
                sign_convention="Action on the low-coordinate free body. Positive local X follows the pad axis. "
                    "Positive local Z points up. Moments act about the elastic centre. Tension is positive.",
                scope="Full-width sections outside a rectangular column patch. Gross support solution with separately "
                    "specified straight bars. No capacity, development length, shear resistance or reinforcement design.")
    if complete:
        result["detail_model"]=detail
    return result,plans


@numerical
def warehouse_footing_sections(study,layout,basis_sha256):
    return _calculate(study,layout,basis_sha256)[0]


@numerical
def warehouse_footing_section_study(study,layout,basis_sha256,combination,support,cut):
    for key in (combination,support,cut):
        _label(key,"footing section selection")
    data,plans=_calculate(study,layout,basis_sha256)
    if data["status"]!="calculated":
        raise AnalysisError("Resolve the blocked footing section checks before stress replay")
    try:
        record=data["combinations"][combination]["sections"][support][cut]
    except KeyError as exc:
        raise AnalysisError("Select a named combination, support and cut") from exc
    b=data["basis"]
    job=_job(plans[support],cut,record["action_N_Nm"],b["source"],b["revision"])
    if fingerprint(job)!=record["section_sha256"]:
        raise AnalysisError("Section replay differs from its calculated source")
    return job


def section_csv(request,report):
    import csv
    from io import StringIO
    from ._ifc_civil import csv_label
    if fingerprint(request)!=report["input_sha256"]:
        raise AnalysisError("The footing section schedule is stale")
    data=report["result"]
    if data["status"]!="calculated":
        raise AnalysisError("Resolve the incomplete footing sections before the schedule")
    stream=StringIO(newline="")
    writer=csv.writer(stream,lineterminator="\n")
    writer.writerow(["input_sha256","section_sha256","revision","case","support","footing_id","cut",
                     "offset_m","coordinate_m","parallel_bars","minimum_outboard_m","outboard_contact_m2",
                     "axial_N","transverse_N","vertical_N","torsion_Nm","moment_y_Nm","moment_z_Nm",
                     "host_min_Pa","host_max_Pa","bar_min_Pa","bar_max_Pa","bar_min_id","bar_max_id",
                     "force_error_N","moment_error_Nm","area_error_m2","issue_allowed"])
    for case,state in data["combinations"].items():
        for key,records in state["sections"].items():
            pad=data["basis"]["supports"][key]
            for cut,entry in records.items():
                d=pad["sections"][cut]
                err=entry["error"]
                writer.writerow([report["input_sha256"],entry["section_sha256"],csv_label(data["basis"]["revision"]),
                                 csv_label(case),csv_label(key),csv_label(pad["id"]),csv_label(cut),d["offset_m"],
                                 d["coordinate_m"],d["parallel_bars"],d["minimum_outboard_m"],entry["outboard_contact_m2"],
                                 *entry["action_N_Nm"],entry["host_min_Pa"],entry["host_max_Pa"],entry["bar_min_Pa"],
                                 entry["bar_max_Pa"],csv_label(entry["bar_min_id"]),csv_label(entry["bar_max_id"]),
                                 err["force_N"],err["moment_Nm"],err["contact_area_m2"],0])
    return stream.getvalue().encode("utf-8")
