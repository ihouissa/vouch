"""Spatial initial strains from explicit changes in section temperature.

A free deformation is subtracted before the elastic solve and restored exactly
for each recovered field. No uniform temperature is inferred for an omitted
member. Physical member names survive source and thermal member subdivision.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import math

from .analysis import AnalysisError, _ids, _number, _vector, np
from ._analysis_boundary import energy_check, static_solution
from ._analysis_loads import _keys, _label
from ._analysis_modes import numerical
from ._analysis_spatial import _assembly, _equilibrium, _recover, _field
from ._analysis_spatial_cases import _interfaces
from ._analysis_spatial_source import source_basis,split_source,response_difference


def _basis(study,combination):
    return source_basis(study,combination,purpose="thermal")


@numerical
def spatial_thermal_basis(study,combination):
    """Retain static loads and original axis definitions for one mechanical case."""
    return _basis(study,combination)[0]


def _zones(groups,members):
    _ids(groups,"temperature groups")
    if not 1<=len(groups)<=128:
        raise AnalysisError("Supply one to 128 temperature groups")
    assigned={}
    for key,row in sorted(groups.items()):
        _keys(row,("source","members","thermal_expansion_per_C","zones"))
        _label(row["source"],"temperature source")
        alpha=_number(row["thermal_expansion_per_C"],"linear thermal expansion per degree Celsius")
        names=row["members"]
        zones=row["zones"]
        if not isinstance(names,list) or not 1<=len(names)<=len(members):
            raise AnalysisError("Select at least one member in each temperature group")
        if not isinstance(zones,list) or not 1<=len(zones)<=32:
            raise AnalysisError("Choose one to 32 successive temperature zones per group")
        records=[]
        start=0.
        has_gradient=False
        for zone in zones:
            _keys(zone,("end_fraction","change_C","gradient_local_yz_C_m"))
            end=_number(zone["end_fraction"],"thermal zone end")
            if not start<end<=1.:
                raise AnalysisError("Use increasing thermal zone ends up to one")
            change=_vector(zone["change_C"],2,"temperature changes at zone ends")
            gradients=zone["gradient_local_yz_C_m"]
            if not isinstance(gradients,list) or len(gradients)!=2:
                raise AnalysisError("Give two local gradient vectors per temperature zone")
            rows=[]
            for temperature,vector in zip(change,gradients):
                gy,gz=_vector(vector,2,"local temperature gradients per metre")
                has_gradient=has_gradient or bool(gy or gz)
                rows.append([temperature,gy,gz])
            records.append((start,end,np.array(rows)))
            start=end
        if start!=1.:
            raise AnalysisError("Temperature zones must cover the whole member")
        for member in names:
            if not isinstance(member,str) or member not in members:
                raise AnalysisError("Unknown member in temperature group "+key)
            if member in assigned:
                raise AnalysisError("Assign only one temperature profile to "+member)
            if members[member]["kind"]=="truss" and (has_gradient or len(records)!=1):
                raise AnalysisError("Axial links require one linear zone with zero transverse gradient")
            assigned[member]=key,alpha,records
    missing=sorted(members.keys()-assigned.keys())
    if missing:
        raise AnalysisError("Specify temperature changes for "+", ".join(missing))
    return assigned


def _temperature(zone,a,b):
    start,end,values=zone
    if a<start or b>end or a>=b:
        raise AnalysisError("The temperature interval exceeds its assigned zone")
    lo,hi=values
    return np.array([lo+(hi-lo)*((x-start)/(end-start)) for x in (a,b)])


def _pieces(basis,mechanical,groups):
    assigned=_zones(groups,basis["members"])
    cuts={key:{zone[1] for zone in values[2]} for key,values in assigned.items()}
    nodes,pieces,sources,segments,locations=split_source(basis,mechanical,cuts,purpose="thermal")
    thermal={}
    for key,parts in segments.items():
        name,alpha,zones=assigned[key]
        for uid,(a,b) in parts.items():
            zone=next(z for z in zones if z[0]<=a<b<=z[1])
            inputs=_temperature(zone,a,b)
            # Normal strain at a fibre is e_x + z*k_y - y*k_z.
            free=alpha*inputs[:,[0,2,1]]
            free[:,2]*=-1.
            thermal[uid]=dict(parent=key,source_segment=sources[uid],group=name,range=[a,b],
                              change_C=inputs[:,0].tolist(),gradient_local_yz_C_m=inputs[:,1:].tolist(),
                              axial_strain=free[:,0].tolist(),curvature_yz_per_m=free[:,1:].tolist())
    return nodes,pieces,thermal,segments,locations


def _free_state(record):
    return np.column_stack([record["axial_strain"],record["curvature_yz_per_m"]])


def _motion(free,length,t):
    """Exact section rotation and centreline movement with the left end fixed."""
    x=length*t
    start,end=free
    change=end-start
    extension,ry,rz=x*(start+t*change/2)
    _,wy,vz=x*x*(start/2+t*change/6)
    return np.array([extension,vz,-wy,0.,ry,rz])


def _apply(e,member,free):
    """Shift the local elastic displacement. Equilibrate independent end rotations."""
    imposed=_motion(free,e.length,1.)
    initial=np.zeros_like(e.offset)
    if e.bar:
        initial[1]=imposed[0]
    else:
        initial[6:]=imposed
    correction=-initial
    if not e.bar:
        for side,joint in enumerate(member["joints"]):
            if joint=="ball":
                index=slice(6*side+3,6*side+6)
                correction[index]+=np.linalg.solve(e.stiffness[index,index],e.stiffness[index]@initial)
    extra=-e.map_local.T@(e.stiffness@correction)
    return replace(e,offset=e.offset+correction),extra


def _restore(e,displacement,record,count):
    """Restore free motion and integrate mechanical and imposed-strain work separately."""
    free=_free_state(record)
    row,stored,mechanical=_recover(e,displacement,count)
    row["thermal"]=record
    tip=_motion(free,e.length,1.)
    for i,s in enumerate(row["stations"]):
        t=i/(count-1)
        u=_motion(free,e.length,t)
        strain=(1.-t)*free[0]+t*free[1]
        s["free_axial_strain"]=float(strain[0])
        s["total_axial_strain"]=s["axial_strain"]+s["free_axial_strain"]
        if e.bar:
            correction=(u[0]-t*tip[0])*e.axes
        else:
            correction=e.axes.T@u[:3]
            s["rotation_local_rad"]=(s["rotation_local_rad"]+u[3:]).tolist()
            if e.shear:
                s["slope_local_yz"]=(s["slope_local_yz"]+np.array([u[5],-u[4]])).tolist()
            my,mz=s["moment_local_Nm"][1:]
            s["total_curvature_yz_per_m"]=[float(strain[1]+my/e.EI_y),float(strain[2]+mz/e.EI_z)]
            if e.fibres:
                s["total_fibre_strain"]={
                    key:float(value*e.area/e.EA+strain[0]+z*strain[1]-y*strain[2])
                    for key,value in s["normal_stress_Pa"].items() for y,z in [e.fibres[key]]}
        s["translation_m"]=(s["translation_m"]+correction).tolist()

    d=e.map_local@displacement+e.offset
    f=e.stiffness@d-e.equivalent
    if e.bar:
        # The bar force is constant and its free axial strain is linear.
        thermal=f[0]*tip[0]/2.
    else:
        thermal=0.
        # N is affine and both moments are quadratic. The free strain and
        # curvature are affine. Two-point quadrature integrates their work.
        for sign in (-1.,1.):
            t=(1.+sign/math.sqrt(3.))/2.
            _,_,force,moment=_field(e,d,f,t)
            stress=np.array([force[0],moment[1],moment[2]])
            thermal-=(e.length/4.)*(stress@((1.-t)*free[0]+t*free[1]))
            mechanical+=(e.length/4.)*(e.load@_motion(free,e.length,t)[:3])
    row.update(thermal_work_J=float(thermal),strain_energy_J=stored)
    return row,stored,float(mechanical),float(thermal)


@numerical
def spatial_thermal(study,combination,basis_sha256,groups,stations=9):
    """One complete absolute thermal state combined with the selected mechanical actions."""
    basis,mechanical=_basis(study,combination)
    if basis_sha256!=basis["basis_sha256"]:
        raise AnalysisError("Stale thermal basis. Review the geometry, supports, axes and mechanical combination")
    nodes,parts,imposed,segments,locations=_pieces(basis,mechanical,groups)
    loads=basis["mechanical_loads"]["nodal"]
    supports,boundary=basis["supports"],basis["boundary"]
    points,indices,beams,nodal,stiffness,load,active,fixed,free=_assembly(
        nodes,parts,supports,loads,stations,boundary)
    for uid,e in beams.items():
        beams[uid],additional=_apply(e,parts[uid],_free_state(imposed[uid]))
        load[e.dofs]+=additional
    response=static_solution(stiffness,load,active,fixed,indices,supports,6,boundary)
    u=response.u
    equilibrium=_equilibrium(points,indices,beams,nodal,response.reactions,response.residual,free,load)

    energy,work,thermal=[],[float(nodal@u)/2.],[]
    members={}
    scale=[]
    for uid,e in beams.items():
        movement=u[e.dofs]
        row,strain,external,initial=_restore(e,movement,imposed[uid],stations)
        members[uid]=row
        energy.append(strain)
        work.append(external)
        thermal.append(initial)
        # When supports permit free expansion, large cancelling endpoint
        # terms can leave a finite absolute error at almost zero strain.
        size=abs(e.map_local)@abs(movement)+abs(e.offset)
        scale.append(float(size@(abs(e.stiffness)@size+abs(e.equivalent))))
    estimate=response.roundoff+64.*np.finfo(float).eps*math.fsum(scale)
    checked=replace(response,roundoff=float(estimate))
    balance=energy_check(checked,energy,[*work,*thermal])
    relative=balance["relative_energy_residual"]
    balance.update(mechanical_load_work_J=math.fsum(work),thermal_work_J=math.fsum(thermal),
                   energy_balance="roundoff_limited" if relative>1.e-7 else "within_tolerance",
                   energy_roundoff_estimate_J=float(estimate),
                   energy_difference_J=abs(balance["strain_energy_J"]-balance["external_work_J"]))
    out=dict(basis=basis,nodes=nodes,members=members,segments=segments,groups=deepcopy(groups),
             displacements=response.displacements,reactions=response.reactions,
             equilibrium=equilibrium,scaled_condition_number=response.condition,
             solver="NumPy "+np.__version__+" / LAPACK",**balance)
    flexible=[m["shear"]["strain_energy_J"] for m in members.values() if "shear" in m]
    if flexible:
        out["shear_strain_energy_J"]=math.fsum(flexible)
    warnings=list(basis["warnings"])
    if balance["energy_balance"]=="roundoff_limited":
        warnings.append("The absolute energy mismatch is within estimated roundoff. A relative test is inconclusive.")
    out.update(interfaces=_interfaces(segments,locations,out,dict(nodal=loads)),
               change_from_mechanical=response_difference(mechanical,out),warnings=warnings,
               issue_allowed=False,review_required=True,
               scope="Static elastic thermal restraint with prescribed temperature changes. "
                     "The free section strain is affine in local y and z. Each material retains "
                     "its stated modulus and expansion coefficient. No heat transfer, material "
                     "degradation, local stress due to nonlinear temperature, second order or fire rating.")
    return out
