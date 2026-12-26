"""Transfer the solved rigid pad loads to a separate gross elastic block."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,_vector,np
from ._analysis_brick import quadratic_solid
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical


def _patch(source,face,model,bounds,constant,gradient=None,**extra):
    return dict(source=source,face=face,model=model,bounds_m=list(map(float,bounds)),
                origin_Pa=list(map(float,constant)),
                gradient_Pa_m=np.asarray(gradient if gradient is not None else np.zeros((3,2))).tolist(),**extra)


def _region(points):
    """Area, centroid and centroidal polar area moment of a convex polygon."""
    if len(points)<3:
        raise AnalysisError("The contact region is empty. Supply separate shear and uplift restraint")
    a=np.array(points)
    b=np.roll(a,-1,axis=0)
    cross=a[:,0]*b[:,1]-a[:,1]*b[:,0]
    area=float(np.sum(cross)/2.)
    if not abs(area)>1.e-10:
        raise AnalysisError("The contact patch is too small to transfer the ground actions")
    centroid=cross@(a+b)/(6.*area)
    p,q=a-centroid,b-centroid
    about_centroid=p[:,0]*q[:,1]-p[:,1]*q[:,0]
    moment=float(abs(about_centroid@np.sum(p*p+p*q+q*q,axis=1))/12.)
    if moment<=1.e-12:
        raise AnalysisError("The contact patch has negligible torsional area moment")
    return abs(area),centroid,moment


def _inplane(centre,area,polar,shear,torque):
    rate=(torque-centre[0]*shear[1]+centre[1]*shear[0])/polar
    return shear/area,[[0.,-rate],[rate,0.]]


def _rotate(axes,wrench):
    return np.r_[axes@wrench[:3],axes@wrench[3:]]


def column_traction(source,location,w,d,column):
    """Affine traction on a rectangular patch from the six actions at its centre."""
    radius=np.array([w/2.,d/2.])
    bounds=np.r_[location-radius,location+radius]
    # The column force and couple act at the true eccentric column location.
    _,gradient=_inplane(np.zeros(2),w*d,w*d*(w*w+d*d)/12.,column[:2],column[5])
    slopes=np.array([-12.*column[4]/(w**3*d),12.*column[3]/(w*d**3)])
    gradients=np.array([*gradient,slopes])
    constant=column[:3]/(w*d)-gradients@location
    top=_patch(source,"z+","affine",bounds,constant,gradients)
    max_tension=max(0.,float(column[2]/(w*d)+abs(slopes)@radius))
    return top,max_tension


def _basis(study,selection):
    from .analysis_studies import run_study
    if not isinstance(study,dict) or study.get("operation")!="warehouse_footings":
        raise AnalysisError("Choose a solved warehouse_footings request for the solid")
    _keys(selection,("source","support","combination","column_patch_m","column_transfer",
                     "shear_transfer","centred_load"))
    source=_label(selection["source"],"transfer source")
    support=_label(selection["support"],"selected column base")
    case=_label(selection["combination"],"solid trial combination")
    if (selection["column_transfer"]!="affine_on_local_rectangle" or
        selection["shear_transfer"]!="independent_affine_on_compressed_area" or
        selection["centred_load"]!="top_face_uniform"):
        raise AnalysisError("Confirm the column patch, independent shear and centred load assumptions")
    w,d=_vector(selection["column_patch_m"],2,"column patch size")
    if min(w,d)<=1.e-6:
        raise AnalysisError("Define a positive rectangular area for the column force")
    response=run_study(study)["result"]
    basis=response["basis"]
    if study["revision"]!=basis["revision"]:
        raise AnalysisError("The pad and warehouse revisions differ")
    if case not in response["combinations"] or support not in basis["supports"]:
        raise AnalysisError("Select an available footing and load combination")
    row=response["combinations"][case]
    if row["status"]!="calculated":
        raise AnalysisError("The selected foundation state is blocked. "+row["reason"])
    info=basis["supports"][support]
    result=row["footings"][support]
    shape=next(p for p in response["detail_model"]["elements"] if p["id"]==info["id"])
    a,b,h=map(float,shape["size"])
    Q=np.array(shape["axes"])
    arm=Q@info["column_arm_m"]
    centre=np.array([a/2.,b/2.])
    location=centre+arm[:2]
    radius=np.array([w/2.,d/2.])
    if np.any(location-radius<0.) or np.any(location+radius>[a,b]):
        raise AnalysisError("The centred column patch crosses the pad edge")
    column=-_rotate(Q,result["adjusted_reaction"])
    ground=_rotate(Q,result["ground_resultant"])
    law=result["pressure_coefficients"]
    slopes=np.array([law["x_Pa_per_m"],law["y_Pa_per_m"]])
    p0=float(law["constant_Pa"]-slopes@centre)
    full=[0.,0.,a,b]
    pressure=_patch(source,"z-","compression_only",full,[0.,0.,p0],[[0.,0.],[0.,0.],slopes])
    # The ideal horizontal restraint is a separately prescribed shear
    # field over the positive contact polygon. It is not soil friction.
    area,centroid,polar=_region(result["positive_polygon_xy_m"])
    if abs(area-result["contact_area_m2"])>1.e-9*a*b:
        raise AnalysisError("The recovered contact polygon has the wrong area")
    shear,gradient=_inplane(centroid,area,polar,ground[:2],ground[5])
    gradients=np.array([*gradient,[0.,0.]])
    constant=np.r_[shear,0.]-gradients@(centroid+centre)
    restraint=_patch(source,"z-","contact_shear",full,constant,gradients,
                     contact_Pa_Pa_m_Pa_m=[p0,*slopes.tolist()])
    top,max_tension=column_traction(source,location,w,d,column)
    design=study["input"]["design"]["combinations"][case]
    gravity=info["weight_N"]*design["weight_factor"]
    additional=design["supports"][support]["additional_down_N"]
    if abs(gravity+additional-result["centred_down_N"])>1.e-8:
        raise AnalysisError("The specified additional vertical load does not match the footing analysis")
    other=_patch(source,"z+","affine",full,[0.,0.,-additional/(a*b)])
    tractions=dict(column=top,ground_pressure=pressure,independent_shear=restraint,additional=other)
    warnings=["One-way transfer from a rigid pad. The solid deflection does not change the support pressure.",
              "The separate shear restraint has no friction, anchor or sliding resistance model."]
    if max_tension>0.:
        warnings.append("The top patch includes tensile traction. Check the anchor and load path independently.")
    data=dict(selection=selection,revision=basis["revision"],site=basis["site"],
              study_sha256=fingerprint(study),footing_basis_sha256=basis["basis_sha256"],
              physical=shape,size_m=[a,b,h],column_centre_from_base_m=[*location.tolist(),h],
              local_column_action_N_Nm=column.tolist(),local_ground_action_N_Nm=ground.tolist(),
              contact=result["contact"],contact_area_m2=area,contact_fraction=result["contact_fraction"],
              positive_polygon_xy_m=result["positive_polygon_xy_m"],
              pressure_coefficients=law,peak_top_tension_Pa=max_tension,
              source_indentation_m=result["max_indentation_m"],gravity_N=gravity,additional_down_N=additional,
              body_N_m3=[0.,0.,-gravity/(a*b*h)],tractions=tractions,warnings=warnings,
              review_required=True,issue_allowed=False)
    data["basis_sha256"]=fingerprint(dict(schema="warehouse-solid-pad-v1",**data))
    return deepcopy(data)


@numerical
def warehouse_pad_solid_basis(study,selection):
    return _basis(study,selection)


def pad_axes(grid,size,patch):
    _keys(grid,("model","cells"))
    counts=grid["cells"]
    if not isinstance(counts,list) or len(counts)!=3 or any(type(x) is not int or not 1<=x<=48 for x in counts):
        raise AnalysisError("Give three integer pad grid counts from 1 to 48")
    axes=[]
    if grid["model"] not in ("uniform","column_edges"):
        raise AnalysisError("Use a uniform grid or include column_edges in the pad mesh")
    for k,(length,n) in enumerate(zip(size,counts)):
        cuts=set(np.linspace(0.,length,n+1).tolist())
        if grid["model"]=="column_edges" and k<2:
            cuts.update((patch[k],patch[k+2]))
        axes.append(sorted(cuts))
    return axes


def _input(study,selection,basis_sha256,material,grid,motion_limits,refinement,bound_subdivisions):
    basis=_basis(study,selection)
    if basis_sha256!=basis["basis_sha256"]:
        raise AnalysisError("Stale solid pad basis. Review the contact solution, selection and spread assumptions")
    axes=pad_axes(grid,basis["size_m"],basis["tractions"]["column"]["bounds_m"])
    source="One-way reactions at "+selection["support"]+" / "+selection["combination"]+". "+basis_sha256
    data=dict(axes_m=axes,material=deepcopy(material),body_N_m3=basis["body_N_m3"],
              tractions=basis["tractions"],motion_limits=deepcopy(motion_limits),
              restraint=dict(source=source,model="self_equilibrated",supports={}),
              refinement=deepcopy(refinement),bound_subdivisions=bound_subdivisions)
    replay=dict(operation="quadratic_solid",source=source,revision=basis["revision"],input=data)
    return basis,replay


@numerical
def warehouse_pad_solid_study(study,selection,basis_sha256,material,grid,motion_limits,*,
                              refinement=None,bound_subdivisions=1):
    return _input(study,selection,basis_sha256,material,grid,motion_limits,refinement,bound_subdivisions)[1]


def _transfer(basis,loads):
    tractions=loads["tractions"]
    recovered=np.array(tractions["ground_pressure"]["resultant_N_Nm"])+tractions["independent_shear"]["resultant_N_Nm"]
    contact=basis["contact_area_m2"]
    for key in ("ground_pressure","independent_shear"):
        if abs(tractions[key]["area_m2"]-contact)>1.e-8*contact:
            raise AnalysisError("The solid did not recover the compressed ground area")
    centre=np.array(basis["size_m"])*[.5,.5,0.]
    top=np.array(basis["column_centre_from_base_m"])
    record={}
    for name,action,point,target in (
        ("ground",recovered,centre,basis["local_ground_action_N_Nm"]),
        ("column",tractions["column"]["resultant_N_Nm"],top,basis["local_column_action_N_Nm"])):
        force=np.array(action[:3])
        moment=np.array(action[3:])-np.cross(point,force)
        vector=np.r_[force,moment]
        error=vector-target
        scale=max(1.,max(map(abs,target)))
        if max(abs(error))>1.e-8*scale:
            raise AnalysisError("The transferred "+name+" force or moment differs from the source")
        record[name]=dict(about_m=point.tolist(),resultant_N_Nm=vector.tolist(),
                          source_N_Nm=target,residual_N_Nm=error.tolist())
    return record


@numerical
def warehouse_pad_solid(study,selection,basis_sha256,material,grid,motion_limits,*,
                        refinement=None,bound_subdivisions=1):
    basis,replay=_input(study,selection,basis_sha256,material,grid,motion_limits,refinement,bound_subdivisions)
    result=quadratic_solid(**replay["input"])
    result.update(basis=basis,replay_study=replay,transfer=_transfer(basis,result["loads"]),
                  warnings=[*basis["warnings"],*result["warnings"]])
    return result
