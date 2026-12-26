"""Coupled spatial warehouse frame, triquadratic solid pads and compression springs."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,_number,_vector,np
from ._analysis_brick import _lines,_settings
from ._analysis_brick_mesh import Grid
from ._analysis_brick_loads import actions
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical
from ._analysis_pad_solid import _patch,pad_axes
from ._analysis_soil_coupling import Assembly,transfer
from ._analysis_soil_solid import foundation_contact
from ._analysis_soil_surface import validate
from ._analysis_spatial import space_frame
from ._analysis_warehouse3d import _prepare_cases,_RESULTANTS,_resultant,_balance,_sum


def _entry(key,info,physical,spec,foot,case,factor):
    _keys(spec,("source","material","grid","motion_limits","column_patch_m","support","bound_subdivisions"))
    source=_label(spec["source"],"footing interface source")
    reference=foot["types"][info["type"]]
    design=foot["design"]
    combination=design["combinations"][case]
    loads=combination["supports"][key]
    weight=info["weight_N"]*combination["weight_factor"]
    additional=loads["additional_down_N"]
    soil=spec["support"]
    _keys(soil,("source","model","tangential_N_m3","slices","absolute_tolerances","mesh_tolerances"))
    ground=dict(deepcopy(soil),normal_N_m3=reference["subgrade_N_m3"],
                ground_motion_m=[0.,0.,-loads["settlement_m"]],max_penetration_m=design["linear_range"]["indentation_m"])
    validate(ground)
    _settings(spec["material"],spec["motion_limits"],spec["bound_subdivisions"])
    a,b,h=physical["size"]
    Q=np.array(physical["axes"])
    centre=Q@info["column_arm_m"]+[a/2.,b/2.,0.]
    patch=np.array(_vector(spec["column_patch_m"],2,"column patch size"))
    lo,hi=centre[:2]-.5*patch,centre[:2]+.5*patch
    if np.min(patch)<=1.e-6 or np.min(lo)<0. or np.any(hi>[a,b]):
        raise AnalysisError("Supply a positive column patch inside the footing at "+key)
    axes=_lines(pad_axes(spec["grid"],[a,b,h],np.r_[lo,hi].tolist()),factor)
    g=Grid(axes)
    if g.shape[0]*g.shape[1]>441:
        raise AnalysisError("Use up to 441 nodes at each compression surface")
    other=_patch(source,"z+","affine",[0.,0.,a,b],[0.,0.,-additional/(a*b)])
    data=dict(axes_m=axes,material=deepcopy(spec["material"]),body_N_m3=[0.,0.,-weight/(a*b*h)],
              tractions=dict(additional=other),motion_limits=deepcopy(spec["motion_limits"]),
              ground=ground,bound_subdivisions=spec["bound_subdivisions"])
    return dict(source=source,type=info["type"],physical=deepcopy(physical),coupled=info["fixed_reference"],
                column_centre_m=centre.tolist(),column_patch_m=patch.tolist(),input=data,
                weight_N=weight,additional_N=additional,nodes=g.count,cells=list(g.n),
                surface_nodes=g.shape[0]*g.shape[1])


def _basis(study,settings,shared=None):
    from .analysis_studies import run_study
    _keys(study,("source","operation","revision","input"))
    if study["operation"]!="warehouse_footings":
        raise AnalysisError("Use a complete warehouse_footings request for the elastic frame")
    _keys(settings,("source","connection","centred_load","types","grid_factor","combination",
                    "tolerance","max_iterations"))
    source=_label(settings["source"],"connection model source")
    case=_label(settings["combination"],"foundation load combination")
    if settings["connection"]!="work_conjugate_affine_patch" or settings["centred_load"]!="top_face_uniform":
        raise AnalysisError("Confirm the affine work transfer and uniform additional top load")
    f=settings["grid_factor"]
    if type(f) is not int or not 1<=f<=12:
        raise AnalysisError("Select one to twelve subdivisions of each initial pad interval")
    tol=_number(settings["tolerance"],"coupled residual tolerance",positive=True)
    n=settings["max_iterations"]
    if not 1.e-11<=tol<=1.e-7 or type(n) is not int or not 1<=n<=100:
        raise AnalysisError("Choose a relative residual of 1e-11 to 1e-7 and one to 100 contact updates")
    rigid=run_study(study)["result"] if shared is None else shared[0]
    foot=study["input"]
    earlier=rigid["basis"]
    if study["revision"]!=earlier["revision"]:
        raise AnalysisError("The frame and foundation revisions differ")
    if case not in rigid["combinations"]:
        raise AnalysisError("Choose an available foundation combination")
    reference=rigid["combinations"][case]
    if reference["status"]!="calculated":
        raise AnalysisError("Check the earlier rigid support calculation. "+reference["reason"])
    _keys(settings["types"],foot["types"])
    elements={p["id"]:p for p in rigid["detail_model"]["elements"]}
    pads={}
    for key,info in earlier["supports"].items():
        spec=settings["types"][info["type"]]
        pads[key]=_entry(key,info,elements[info["id"]],spec,foot,case,f)
    count=sum(math.prod(p["cells"]) for p in pads.values())
    size=sum(p["nodes"] for p in pads.values())
    retained=sum(p["surface_nodes"] for p in pads.values())
    if count>5000 or size>60000 or len(pads)>48:
        raise AnalysisError("Use up to 48 pads, 5000 solid cells and 60000 solid nodes in the coupled trial")
    warehouse=foot["study"]
    frame=run_study(warehouse)["result"] if shared is None else shared[1]
    args=warehouse["input"]
    _,_,nodes,members,_,_=_prepare_cases(frame["basis"],args["cases"],args["model"]["params"]["length"])
    row=frame["combinations"][case]
    for uid,force in row["loads"]["uniform"].items():
        members[uid]["uniform"]=force
    model=dict(nodes=nodes,members=members,supports=rigid["frame_model"]["supports"],
               loads=row["loads"]["nodal"],stations=args.get("stations",7))
    result=dict(revision=earlier["revision"],site=earlier["site"],source=source,combination=case,
                factors=row["factors"],study_sha256=fingerprint(study),settings_sha256=fingerprint(settings),
                footing_basis_sha256=earlier["basis_sha256"],origin_m=rigid["origin_m"],pads=pads,
                support_count=len(pads),total_bricks=count,total_solid_nodes=size,retained_vertical=retained,
                coupled_coordinates=sum(sum(p["coupled"]) for p in pads.values()),grid_factor=f,
                frame_nodes=len(nodes),frame_members=len(members),frame_sha256=fingerprint(model),
                frame_applied=frame["balance"][case]["applied"],linear_range=foot["design"]["linear_range"],
                review_required=True,issue_allowed=False)
    result["basis_sha256"]=fingerprint(dict(schema="solid-frame-contact-v1",**result))
    return result,model,row["results"]["reactions"],reference


@numerical
def warehouse_soil_frame_basis(study,settings):
    return _basis(study,settings)[0]


def _requests(study,settings,basis_sha256,shared=None):
    basis,model,fixed,reference=_basis(study,settings,shared)
    if basis["basis_sha256"]!=basis_sha256:
        raise AnalysisError("Stale frame and elastic pad basis. Review the supports, load patches and source")
    source="Frame on elastic solid footings. "+basis_sha256
    system=Assembly(model,basis["pads"],fixed)
    z,r,history,error=system.iterate(settings["tolerance"],settings["max_iterations"])
    motions={}
    jobs={}
    positions={}
    for part,v in zip(system.parts,z):
        key=part.key
        actions=r[part.part]
        point=part.point(v,actions)
        prescribed=part.vector(point[part.active])
        motions[key]=dict(source=source,prescribed=prescribed.tolist())
        top,peak=transfer(part.pad,-part.vector(actions))
        data=deepcopy(part.pad["input"])
        data["tractions"]["column"]=top
        data.update(tolerance=settings["tolerance"],max_iterations=settings["max_iterations"])
        jobs[key]=dict(operation="foundation_contact",source=source,revision=basis["revision"],input=data)
        positions[key]=dict(pressure_tension_Pa=peak,patch_movement=point.tolist(),
                            reaction=part.vector(actions).tolist())
    frame=dict(operation="space_frame",source=source,revision=basis["revision"],input=dict(model,boundary=motions))
    return basis,reference,system,z,frame,jobs,positions,history,error


@numerical
def warehouse_soil_frame_study(study,settings,basis_sha256,selection):
    key=_label(selection,"frame or footing key")
    _,_,_,_,frame,jobs,_,_,_=_requests(study,settings,basis_sha256)
    if key=="frame":
        return frame
    if key not in jobs:
        raise AnalysisError("Choose frame or one identified frame support")
    return jobs[key]


def _footing(p,w,job,state,frame,prior,basis):
    """Independently replay this full brick model at the adjusted frame action."""
    key=p.key
    pad=p.pad
    shape=pad["physical"]
    raw=job["input"]
    result=foundation_contact(**raw)
    contact=result["contact"]
    local=np.array(result["mesh"]["motion_m"])
    recovered=p.L.T@local.ravel()
    actual=frame["reactions"][key]
    displacement=np.array(frame["displacements"][key])
    reaction=np.array(state["reaction"])
    error=abs(actual-reaction)
    motion_error=float(max(abs(recovered-state["patch_movement"])))
    connection_error=float(max(abs((recovered-displacement)[p.active])))
    base_error=float(max(abs(local[p.soil.bottom,2]-p.offset[2]-w)))
    if max(error)>1.e-7*max(1.,max(abs(reaction))) or max(motion_error,connection_error,base_error)>1.e-8:
        raise AnalysisError("The frame and separate elastic footing do not reproduce the same actions at "+key)
    u=local.ravel()
    # Use the actual nodal loads of the replay. Subtracting the two
    # independently integrated load patterns also tests transfer work.
    fixed=pad["input"]
    basic,_=actions(p.soil.g,fixed["body_N_m3"],fixed["tractions"])
    applied=np.array(result["mesh"]["applied_N"])
    pattern=float(np.max(abs((applied-basic).ravel()+p.L@reaction)))
    if pattern>1.e-8*max(1.,np.max(abs(applied))):
        raise AnalysisError("The coupled column force pattern failed to transfer at "+key)
    pad_work=.5*float(basic.ravel()@u)
    column_work=.5*float((applied-basic).ravel()@u)
    frame_work=.5*float(displacement@actual)
    transfer_error=abs(frame_work+column_work)
    if transfer_error>1.e-7*max(1.,abs(frame_work),abs(column_work)):
        raise AnalysisError("The frame and pad joint work did not cancel at "+key)
    pressure=contact["pressure_upper_Pa"]
    earlier=np.array(prior["adjusted_reaction"])
    change=reaction-earlier
    work=result["system_work"]
    ground=result["equilibrium"]["ground_N_Nm"]
    Q=np.array(shape["axes"])
    global_ground=np.r_[Q.T@ground[:3],Q.T@ground[3:]]
    centre=np.array(shape["origin"])+np.array(shape["size"])*[.5,.5,0.]@Q
    about=basis["origin_m"]
    weight=_resultant(centre.tolist(),about,[0.,0.,-pad["weight_N"]-pad["additional_N"],0.,0.,0.])
    support=_resultant(shape["origin"],about,global_ground.tolist())
    ids=contact["surface"]["surface_nodes"]
    fields=dict(points_m=[result["mesh"]["points_m"][i] for i in ids],
                motion_m=[result["mesh"]["motion_m"][i] for i in ids],
                reaction_N=[result["support_nodes"][str(i)]["reaction_N"] for i in ids])
    return dict(id=shape["id"],replay_sha256=fingerprint(job),column_reaction_N_Nm=reaction.tolist(),
                original_rigid_reaction_N_Nm=earlier.tolist(),column_change_N_Nm=change.tolist(),
                rigid_pressure_peak_Pa=prior["max_pressure_Pa"],rigid_contact_area_m2=prior["contact_area_m2"],
                rigid_polygon_xy_m=prior["positive_polygon_xy_m"],
                pressure_change_lower_Pa=contact["pressure_sample_Pa"]-prior["max_pressure_Pa"],
                pressure_change_upper_Pa=pressure-prior["max_pressure_Pa"],
                area_change_m2=contact["contact_area_m2"]-prior["contact_area_m2"],
                contact=contact,surface_fields=fields,
                patch_movement_m_rad=recovered.tolist(),column_movement_m_rad=displacement.tolist(),
                peak_top_tension_Pa=state["pressure_tension_Pa"],frame_reaction_error_N_Nm=error.tolist(),
                patch_error_m_rad=motion_error,coupled_error_m_rad=connection_error,base_error_m=base_error,
                joint_work_error_J=transfer_error,force_pattern_error_N=pattern,rigid_motion_error=p.rigid_error,
                virtual_work_error_J=float(abs(recovered@reaction+2.*column_work)),
                ground_resultant_N_Nm=support,weight_resultant_N_Nm=weight,
                joint_work_J=frame_work,centre_and_weight_work_J=pad_work,work=work,
                support_residual=result["solver"]["relative_contact_residual"],
                ground_equilibrium=result["equilibrium"]["combined_residual_N_Nm"],peaks=result["peaks"])


def _energy(frame,pads):
    frame_external=frame["mechanical_load_work_J"]
    frame_internal=frame["member_strain_energy_J"]
    weights=math.fsum(p["centre_and_weight_work_J"] for p in pads)
    support=math.fsum(p["work"]["ground_motion_J"] for p in pads)
    solid=math.fsum(p["work"]["solid_J"] for p in pads)
    springs=math.fsum(math.fsum(p["work"]["ground_xyz_J"]) for p in pads)
    external=math.fsum([frame_external,weights,support])
    internal=math.fsum([frame_internal,solid,springs])
    error=abs(external-internal)
    scale=max(1.e-12,abs(frame_external)+abs(weights)+abs(support),abs(internal))
    if error>max(1.e-7*scale,frame["energy_roundoff_estimate_J"]):
        raise AnalysisError("The total frame, elastic footing and ground energy does not balance")
    return dict(external_J=external,internal_J=internal,relative_error=error/scale,frame_load_work_J=frame_external,
                weight_and_top_work_J=weights,ground_motion_J=support,frame_J=frame_internal,
                solids_J=solid,ground_springs_J=springs)


def _balance_check(basis,pads):
    frame=basis["frame_applied"]
    weights=[p["weight_resultant_N_Nm"] for p in pads]
    reactions=[p["ground_resultant_N_Nm"] for p in pads]
    rows=[[frame[k] for k in _RESULTANTS],*weights,*reactions]
    return dict(frame=frame,weight_and_top=dict(zip(_RESULTANTS,_sum(weights))),
                ground=dict(zip(_RESULTANTS,_sum(reactions))),residual=_balance(rows,basis["combination"]))


def _limits(frame,pads,basis):
    d=frame["displacements"]
    chord=max(math.dist(d[m["start"]][:3],d[m["end"]][:3])/m["length_m"] for m in frame["members"].values())
    rotation=max(math.hypot(*p["patch_movement_m_rad"][3:]) for p in pads)
    penetration=max(p["contact"]["max_penetration_m"] for p in pads)
    values=dict(pad_rotation_rad=rotation,indentation_m=penetration,relative_chord_motion=chord)
    exceeded=[key for key,value in values.items() if value>basis["linear_range"][key]]
    if exceeded:
        raise AnalysisError("Beyond the specified linear range. "+", ".join(exceeded))
    return values


def _peaks(footings):
    metrics={
        "pressure_upper_Pa":lambda p:p["contact"]["pressure_upper_Pa"],
        "opening_upper_m":lambda p:p["contact"]["opening_upper_m"],
        "first_principal_tension_Pa":lambda p:p["peaks"]["tension_Pa"]["upper"],
        "peak_top_tension_Pa":lambda p:p["peak_top_tension_Pa"],
        "patch_vertical_m":lambda p:abs(p["patch_movement_m_rad"][2]),
        "patch_rotation_rad":lambda p:math.hypot(*p["patch_movement_m_rad"][3:]),
        "reaction_change_N":lambda p:math.hypot(*p["column_change_N_Nm"][:3]),
        "reaction_change_Nm":lambda p:math.hypot(*p["column_change_N_Nm"][3:]),
        "minimum_contact_fraction":lambda p:p["contact"]["contact_fraction"],
    }
    out={}
    for key,fn in metrics.items():
        fn_select=min if key=="minimum_contact_fraction" else max
        uid=fn_select(footings,key=lambda k:fn(footings[k]))
        out[key]=dict(support=uid,id=footings[uid]["id"],value=fn(footings[uid]))
    return out


def _evaluate(study,settings,basis_sha256,shared=None):
    basis,reference,system,z,frame_job,jobs,positions,history,error=_requests(study,settings,basis_sha256,shared)
    frame=space_frame(**frame_job["input"])
    footings={}
    for p,w in zip(system.parts,z):
        key=p.key
        footings[key]=_footing(p,w,jobs[key],positions[key],frame,reference["footings"][key],basis)
    pads=list(footings.values())
    work=_energy(frame,pads)
    balance=_balance_check(basis,pads)
    limits=_limits(frame,pads,basis)
    peaks=_peaks(footings)
    partial=[key for key,row in footings.items() if row["contact"]["region"]!="full"]
    unverified=[key for key,row in footings.items() if not row["contact"]["integration"]["within_limits"]]
    tension=[key for key,row in footings.items() if row["peak_top_tension_Pa"]>0.]
    warnings=["Gross elastic pads with independent support springs. Check mesh changes and ground properties.",
              "Horizontal restraints act across each base, including areas that have lifted.",
              "The column footprint is an affine traction distribution. Review this assumed connection independently."]
    if tension:
        warnings.append("The column patch includes tensile traction at "+", ".join(tension)+". Check the actual anchor paths.")
    if unverified:
        warnings.append("Review the directional contact integration discrepancies at "+", ".join(unverified)+".")
    project_id=study["input"]["study"]["input"]["model"]["project_id"]
    physical=dict(project_id=project_id,elements=[deepcopy(item["physical"]) for item in basis["pads"].values()])
    return dict(basis=basis,frame=frame,footings=footings,contact_history=history,detail_model=physical,
                frame_study=frame_job,pad_studies=jobs,peaks=peaks,partial_or_uncertain=partial,
                integration_warnings=unverified,tension_patches=tension,work=work,balance=balance,
                relative_contact_residual=error,linear_range_observations=limits,warnings=warnings,
                review_required=True,issue_allowed=False,
                scope="Elastic spatial frame and gross solid pads. Independent horizontal restraints and "
                      "vertical compression springs. No soil continuity, friction, cracking or anchor checks.")


@numerical
def warehouse_soil_frame(study,settings,basis_sha256):
    return _evaluate(study,settings,basis_sha256)


def support_csv(request,report):
    """One line per support. All frame components refer to model axes."""
    import csv
    from io import StringIO
    from ._ifc_civil import csv_label
    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale support export")
    data=report["result"]
    b=data["basis"]
    output=StringIO(newline="")
    writer=csv.writer(output,lineterminator="\n")
    pressure=("gross_area_m2","contact_area_m2","contact_fraction","normal_force_N","pressure_sample_Pa",
              "pressure_upper_Pa","max_penetration_m","opening_upper_m")
    components=("fx_N","fy_N","fz_N","mx_Nm","my_Nm","mz_Nm")
    displacements=("ux_m","uy_m","uz_m","rx_rad","ry_rad","rz_rad")
    columns=(("column_reaction_N_Nm","column",components),("column_change_N_Nm","change",components),
             ("column_movement_m_rad","column",displacements),("patch_movement_m_rad","patch",displacements),
             ("ground_resultant_N_Nm","ground_about_model_origin",components))
    writer.writerow(["input_sha256","basis_sha256","replay_sha256","revision","combination","support","physical_id",
                     "type","region",*pressure,"peak_top_tension_Pa","rigid_contact_area_m2","rigid_pressure_peak_Pa",
                     *(prefix+"_"+field for _,prefix,values in columns for field in values),
                     "joint_work_error_J","coupled_error_m_rad","directional_checks_within_limits","source","issue_allowed"])
    for key,row in sorted(data["footings"].items()):
        c=row["contact"]
        info=b["pads"][key]
        writer.writerow([report["input_sha256"],b["basis_sha256"],row["replay_sha256"],csv_label(b["revision"]),
                         csv_label(b["combination"]),csv_label(key),csv_label(row["id"]),csv_label(info["type"]),
                         c["region"],*(c[k] for k in pressure),row["peak_top_tension_Pa"],
                         row["rigid_contact_area_m2"],row["rigid_pressure_peak_Pa"],
                         *(value for field,_,_ in columns for value in row[field]),
                         row["joint_work_error_J"],row["coupled_error_m_rad"],int(c["integration"]["within_limits"]),
                         csv_label(info["source"]),0])
    return output.getvalue().encode("utf-8")
