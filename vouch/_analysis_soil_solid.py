"""Gross solid foundation with two tangential springs and unilateral compression."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,_number,np
from ._analysis_brick import quadratic_solid,_settings,_steps,_lines,_difference
from ._analysis_brick_fields import fields
from ._analysis_brick_loads import actions
from ._analysis_brick_mesh import Grid,shape,resultant
from ._analysis_loads import _keys,fingerprint
from ._analysis_modes import numerical
from ._analysis_soil_solve import solve
from ._analysis_soil_surface import Soil,validate


def _contact(soil,v,ground,K,depth):
    g=soil.g
    w=v[soil.bottom,2]
    k=soil.normal
    x=np.linspace(0.,1.,2**(depth+1)+1)
    N=shape(x)
    C=N.copy()
    C[1::2]=2.*N[1::2]-.5*(N[:-1:2]+N[2::2])
    profile=w[soil.face].reshape(-1,3,3)
    samples=(N@profile@N.T).reshape(len(profile),-1)
    hull=(C@profile@C.T).reshape(len(profile),-1)
    low=np.minimum(np.min(samples,axis=1),np.min(hull,axis=1))
    high=np.maximum(np.max(samples,axis=1),np.max(hull,axis=1))
    point=np.unravel_index(np.argmin(samples),samples.shape)
    m,n=divmod(int(point[1]),len(x))
    p=soil.rows[point[0]]
    location=g.origin[p,:2]+g.sizes[p,:2]*[x[m],x[n]]
    penetration=max(0.,float(-min(low)))
    if penetration>soil.spec["max_penetration_m"]:
        raise AnalysisError(f"The penetration bound {penetration:.8g} m exceeds the supplied support limit")
    pressure=float(-k*np.min(samples))
    a,b=soil.local(w)
    matrices=(a+b)/2.
    cell_area=matrices.sum(axis=(1,2))/k
    area=float(np.sum(cell_area))
    total=float(np.sum(soil.areas))
    share=cell_area/soil.areas
    if min(share)<-1.e-9 or max(share)>1.+1.e-9 or area<=0.:
        raise AnalysisError("The calculated solid contact area is invalid")
    nodal=-np.einsum("eij,ej->ei",matrices,w[soil.face])
    means=np.sum(nodal,axis=1)/soil.areas
    q=ground[soil.bottom,2]
    normal=float(sum(q))
    if normal<=0. or max(abs(q+K@w))>1.e-7*max(1.,normal):
        raise AnalysisError("The transferred compression does not match the solved ground forces")
    centre=(q@soil.coords)/normal
    horizontal=-v[soil.bottom,:2]*np.array(soil.horizontal)
    reactions=np.column_stack((horizontal,np.maximum(-k*w,0.)))
    detail=dict(pressure_nodes_Pa=reactions.tolist(),surface_nodes=soil.bottom.tolist(),
                cells=soil.face.tolist(),solid_indices=soil.rows.tolist(),
                cell_mean_pressure_Pa=means.tolist(),cell_contact_fraction=np.clip(share,0.,1.).tolist(),
                cell_pressure_upper_Pa=(np.maximum(-low,0.)*k).tolist())
    return dict(pressure_upper_Pa=penetration*k,pressure_sample_Pa=pressure,
                max_penetration_m=penetration,pressure_sample_xy_m=location.tolist(),
                opening_upper_m=max(0.,float(max(high))),opening_sample_m=max(0.,float(np.max(samples))),
                normal_force_N=normal,centre_xy_m=centre.tolist(),
                contact_area_m2=area,contact_fraction=min(1.,area/total),gross_area_m2=total,
                region="full" if max(high)<=0. else ("partial" if np.max(samples)>0. else "uncertain"),
                integration=soil.compare(w,K),surface=detail)


def _account(soil,external,v,ground,u,data):
    g=soil.g
    directions=-.5*np.sum(ground*v,axis=0)
    solid=data["work"]["strain_energy_J"]
    stored=solid+float(sum(directions))
    applied=.5*float(np.sum(external*u))
    imposed=.5*float(np.sum(ground@np.array(soil.spec["ground_motion_m"])))
    error=abs(math.fsum([applied,imposed,-stored]))
    relative=error/max(1.e-15,abs(applied)+abs(imposed),abs(stored))
    coords=np.vstack((g.points,g.points))
    residual,scaled=resultant(coords,np.vstack((external,ground)))
    if relative>1.e-7 or scaled>1.e-7 or min(directions)<-1.e-12:
        raise AnalysisError("The elastic solid, support and external actions failed equilibrium or work")
    data["system_work"]=dict(solid_J=solid,ground_xyz_J=directions.tolist(),total_J=stored,
                             applied_J=applied,ground_motion_J=imposed,relative_error=relative)
    data["equilibrium"].update(ground_N_Nm=resultant(g.points,ground)[0],
                               combined_residual_N_Nm=residual,relative_combined_residual=scaled)
    data["support_nodes"]={str(i):dict(xyz_m=g.points[i].tolist(),reaction_N=ground[i].tolist(),
                                         movement_m=u[i].tolist(),fixed=[False]*3) for i in soil.bottom}


def _grid(g,E,nu,ground,body,tractions,limits,depth,probe,tolerance,max_iterations):
    soil=Soil(g,ground)
    applied,loads=actions(g,body,tractions)
    v,reactions,record,K=solve(soil,E,nu,applied,tolerance,max_iterations)
    u=v+np.array(ground["ground_motion_m"])
    # The elastic work is invariant to rigid translation and rotation.
    # Evaluate it in the zero-mean frame to avoid cancellation of large,
    # opposing terms during almost rigid settlement. Check the entire
    # support and load work separately with the actual displacements.
    data=fields(g,E,nu,u,np.zeros(g.count),applied+reactions,np.zeros_like(v,dtype=bool),
                limits,depth,probe,relative_motion=g.centre_motion(v))
    _account(soil,applied,v,reactions,u,data)
    contact=_contact(soil,v,reactions,K,depth)
    if math.dist(contact["centre_xy_m"],record["required_pressure_centre_m"])>max(g.size)*1.e-7:
        raise AnalysisError("Contact centroid and pressure resultants do not agree")
    data.update(record,loads=loads,contact=contact)
    return data,u,applied


@numerical
def foundation_contact(axes_m,material,ground,body_N_m3,tractions,motion_limits,*,refinement=None,
                       bound_subdivisions=1,tolerance=1.e-8,max_iterations=40):
    """Static, elastic, independent support springs. No friction or plasticity."""
    E,nu=_settings(material,motion_limits,bound_subdivisions)
    validate(ground)
    tolerance=_number(tolerance,"relative contact residual",positive=True)
    if not 1.e-11<=tolerance<=1.e-6 or type(max_iterations) is not int or not 1<=max_iterations<=100:
        raise AnalysisError("Choose residual tolerance 1e-11 to 1e-6 and 1 to 100 iterations")
    factors,probe,limits=_steps(axes_m,refinement,bound_subdivisions)
    if limits:
        limits.update(ground["mesh_tolerances"])
    Soil(Grid(_lines(axes_m,factors[-1])),ground)
    series=[]
    for factor in factors:
        g=Grid(_lines(axes_m,factor))
        data,u,applied=_grid(g,E,nu,ground,body_N_m3,tractions,motion_limits,bound_subdivisions,probe,
                             tolerance,max_iterations)
        contact=data["contact"]
        item=dict(factor=factor,cells=list(g.n),free_dofs=data["solver"]["free_dofs"],
                  probe=data["probe"],strain_energy_J=data["system_work"]["total_J"],
                  contact_area_m2=contact["contact_area_m2"],pressure_upper_Pa=contact["pressure_upper_Pa"],
                  motion_upper_m=data["peaks"]["movement_m"]["upper"],
                  von_mises_upper_Pa=data["peaks"]["von_mises_Pa"]["upper"],
                  integration_within_limits=contact["integration"]["within_limits"])
        delta=None
        if series:
            delta=_difference(series[-1],item)
            for key in ("contact_area_m2","pressure_upper_Pa"):
                delta[key]=abs(series[-1][key]-item[key])
        item.update(changes=delta,within_limits=bool(delta and all(v<=limits[k] for k,v in delta.items())))
        series.append(item)
    passed=bool(limits and all(item["within_limits"] for item in series[-2:]))
    warnings=["Independent linear tangential springs act on the entire base, including separated regions.",
              "Check the soil modulus, uplift restraint, small movements, cracking and mesh independently."]
    if not limits:
        warnings.append("No elastic pad mesh comparison was requested.")
    elif not passed:
        warnings.append("Two successive solid contact mesh changes have not both met the supplied tolerances.")
    if not all(row["integration_within_limits"] for row in series):
        warnings.append("At least one grid failed a separate directional contact integration check.")
    data.update(cells=list(g.n),axes_m=[line.tolist() for line in g.edges],node_count=g.count,
                element_count=len(g.nodes),volume_m3=float(sum(g.volumes)),material=deepcopy(material),
                motion_limits=deepcopy(motion_limits),ground=deepcopy(ground),thermal=None,
                bound_subdivisions=bound_subdivisions,components=["xx","yy","zz","xy","yz","zx"],
                shear_convention="engineering strain",warnings=warnings,
                mesh=dict(points_m=g.points.tolist(),elements=g.nodes.tolist(),motion_m=u.tolist(),
                          applied_N=applied.tolist(),free_thermal_strain=[0.]*g.count),
                refinement=dict(series=series,absolute_tolerances=limits,
                                two_successive_changes_within_tolerance=passed),
                issue_allowed=False,review_required=True,
                scope="Gross 3D block and unilateral elastic spring bed. No soil continuum, material failure, "
                      "friction, bearing resistance or anchor checks.")
    return data


def _case(study,support):
    """Reuse the signed rigid pad transfer, replacing its bottom tractions."""
    from ._analysis_pad_solid import _input
    _keys(study,("operation","revision","source","input"))
    if study["operation"]!="warehouse_pad_solid":
        raise AnalysisError("Select a complete warehouse_pad_solid request")
    raw=study["input"]
    _keys(raw,("study","selection","basis_sha256","material","grid","motion_limits"),
          ("refinement","bound_subdivisions"))
    _keys(support,("source","model","tangential_N_m3","slices","absolute_tolerances","mesh_tolerances"))
    args=dict(raw)
    args.setdefault("refinement",None)
    args.setdefault("bound_subdivisions",1)
    basis,replay=_input(**args)
    if basis["revision"]!=study["revision"]:
        raise AnalysisError("The solid and support source revisions differ")
    footing=raw["study"]["input"]
    location=raw["selection"]["support"]
    case=raw["selection"]["combination"]
    kind=footing["assignments"][location]["type"]
    modulus=footing["types"][kind]["subgrade_N_m3"]
    movement=footing["design"]["combinations"][case]["supports"][location]["settlement_m"]
    ground=dict(deepcopy(support),normal_N_m3=modulus,ground_motion_m=[0.,0.,-movement],
                max_penetration_m=footing["design"]["linear_range"]["indentation_m"])
    validate(ground)
    data=deepcopy(replay["input"])
    data.pop("restraint")
    data["ground"]=ground
    data["tractions"]={k:data["tractions"][k] for k in ("column","additional")}
    law=basis["pressure_coefficients"]
    a,b,_=basis["size_m"]
    rigid_peak=max(0.,law["constant_Pa"]+.5*a*abs(law["x_Pa_per_m"])+.5*b*abs(law["y_Pa_per_m"]))
    entry=dict(operation=study["operation"],source_sha256=fingerprint(study),physical=basis["physical"],
               transfer_sha256=basis["basis_sha256"],revision=basis["revision"],site=basis["site"],
               selection=basis["selection"],ground=ground,local_column_action_N_Nm=basis["local_column_action_N_Nm"],
               column_centre_from_base_m=basis["column_centre_from_base_m"],size_m=basis["size_m"],
               rigid_ground_action_N_Nm=basis["local_ground_action_N_Nm"],rigid_contact=basis["contact"],
               rigid_contact_area_m2=basis["contact_area_m2"],rigid_pressure_peak_Pa=rigid_peak,
               rigid_pressure_coefficients=law,rigid_polygon_xy_m=basis["positive_polygon_xy_m"],
               peak_top_tension_Pa=basis["peak_top_tension_Pa"],
               issue_allowed=False,review_required=True)
    entry["basis_sha256"]=fingerprint(dict(schema="elastic-pad-contact-v1",**entry))
    job=dict(operation="foundation_contact",revision=study["revision"],input=data,
             source="Signed column actions, elastic support and gross solid. "+entry["basis_sha256"])
    return entry,job,replay


@numerical
def warehouse_pad_contact_basis(study,support):
    return _case(study,support)[0]


def _bound(study,support,basis_sha256,tolerance,max_iterations):
    basis,job,reference=_case(study,support)
    if basis_sha256!=basis["basis_sha256"]:
        raise AnalysisError("Stale elastic pad basis. Review the footing, column patch and support assumptions")
    job["input"].update(tolerance=tolerance,max_iterations=max_iterations)
    return basis,job,reference


@numerical
def warehouse_pad_contact_study(study,support,basis_sha256,*,tolerance=1.e-8,max_iterations=40):
    return _bound(study,support,basis_sha256,tolerance,max_iterations)[1]


@numerical
def warehouse_pad_contact(study,support,basis_sha256,*,tolerance=1.e-8,max_iterations=40):
    basis,job,replay=_bound(study,support,basis_sha256,tolerance,max_iterations)
    result=foundation_contact(**job["input"])
    original=quadratic_solid(**replay["input"])
    centre=np.array(basis["size_m"])*[.5,.5,0.]
    forces=result["equilibrium"]["ground_N_Nm"]
    about=np.r_[forces[:3],forces[3:]-np.cross(centre,forces[:3])]
    target=basis["rigid_ground_action_N_Nm"]
    difference=about-target
    if max(abs(difference))>1.e-7*max(1.,max(map(abs,target))):
        raise AnalysisError("The elastic ground resultants do not balance the selected column and weight")
    contact=result["contact"]
    comparison=dict(ground_resultant_at_base_centre_N_Nm=about.tolist(),
                    ground_residual_N_Nm=difference.tolist(),
                    contact_area_change_m2=contact["contact_area_m2"]-basis["rigid_contact_area_m2"],
                    pressure_change_lower_Pa=contact["pressure_sample_Pa"]-basis["rigid_pressure_peak_Pa"],
                    pressure_change_upper_Pa=contact["pressure_upper_Pa"]-basis["rigid_pressure_peak_Pa"],
                    transferred_solid_energy_J=original["work"]["strain_energy_J"],
                    elastic_solid_energy_J=result["work"]["strain_energy_J"],
                    rigid_transfer_stress_bound_Pa=original["peaks"]["von_mises_Pa"]["upper"],
                    elastic_stress_bound_Pa=result["peaks"]["von_mises_Pa"]["upper"])
    warnings=["The frame reactions are held at their original values. Check compatibility with the moving column base.",
              "Horizontal spring action replaces the prescribed shear distribution of the rigid transfer."]
    if basis["peak_top_tension_Pa"]>0.:
        warnings.append("The prescribed column footprint includes tensile traction. Verify the actual anchor path.")
    result.update(basis=basis,replay_study=job,comparison=comparison,warnings=[*warnings,*result["warnings"]])
    return result
