"""Small-displacement spatial frames with independently declared one-way links.

A positive engagement allows free travel before the link takes force.
A negative engagement imposes an initial lack of fit in the force direction.
The linear source remains the reference case with every bar bilateral.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import math

from .analysis import AnalysisError, InstabilityError, _ids, _number, np
from ._analysis_boundary import energy_check, static_solution
from ._analysis_loads import _keys, _label
from ._analysis_modes import numerical
from ._analysis_spatial import _assembly, _equilibrium, _recover
from ._analysis_spatial_cases import _interfaces
from ._analysis_spatial_source import source_basis, split_source, response_difference


def _basis(study,combination):
    basis,mechanical=source_basis(study,combination,purpose="bracing")
    if not any(row["kind"]=="truss" for row in basis["members"].values()):
        raise AnalysisError("Select a spatial source containing axial links")
    return basis,mechanical


@numerical
def spatial_bracing_basis(study,combination):
    """Bind the original elastic structure and one complete mechanical case."""
    return _basis(study,combination)[0]


def _assignment(groups,beams):
    _ids(groups,"axial link groups")
    links={key for key,e in beams.items() if e.bar}
    assigned={}
    for uid,spec in sorted(groups.items()):
        _keys(spec,("source","response","members"),("engagement_m",))
        _label(spec["source"],uid+" source")
        kind=spec["response"]
        if kind not in ("bilateral","tension_only","compression_only"):
            raise AnalysisError("Specify bilateral, tension_only or compression_only for each group")
        if (kind=="bilateral")==("engagement_m" in spec):
            raise AnalysisError("Supply engagement_m for every one-way link group and omit it for bilateral groups")
        gap=_number(spec.get("engagement_m",0.),uid+" engagement")
        sign={"bilateral":0,"tension_only":1,"compression_only":-1}[kind]
        if not isinstance(spec["members"],list) or not spec["members"]:
            raise AnalysisError("Provide a nonempty axial member list")
        for key in spec["members"]:
            if not isinstance(key,str) or key not in links:
                raise AnalysisError("Each brace must be an axial link in the source")
            if key in assigned:
                raise AnalysisError("Assign each axial link once. Duplicate "+key)
            if abs(gap)>=beams[key].length:
                raise AnalysisError("The engagement magnitude must be smaller than the member length")
            assigned[key]=(uid,sign,gap)
    if assigned.keys()!=links:
        raise AnalysisError("Declare axial response for "+", ".join(sorted(links-assigned.keys())))
    if not any(sign for _,sign,_ in assigned.values()):
        raise AnalysisError("Specify one or more one-way links")
    return dict(sorted(assigned.items()))


def _complementarity(M,q):
    """Minimise 0.5 y.M.y + q.y for y >= 0, allowing semidefinite M.

    The free face contains links with positive unused travel. A singular
    trial face needs a feasible null-space move to a different bound, or
    gives an unbounded objective on the admissible cone.
    """
    n=len(q)
    y=np.zeros(n)
    face=[]
    eps=2.e-11*max(float(np.max(abs(q))),1.e-12)
    transitions=singular=0
    limit=24*n+20
    while transitions<limit:
        w=M@y+q
        ids=np.flatnonzero(w < -eps)
        if not len(ids):
            if min(y)<-eps or np.any((y>eps)&(w>eps)):
                raise AnalysisError("The one-way solve failed complementarity")
            return y,w,dict(pivots=transitions,singular_faces=singular,scaled_tolerance=eps)
        if set(ids).intersection(face):
            raise InstabilityError("The reduced axial link equations are poorly conditioned")
        face.append(int(ids[np.argmin(w[ids])]))
        while transitions<limit:
            transitions+=1
            block=M[np.ix_(face,face)]
            eigen,vectors=np.linalg.eigh(block)
            if eigen[0]<-1.e-9:
                raise AnalysisError("The reduced stiffness lost positive semidefiniteness")
            null=eigen<=1.e-11
            if not np.any(null):
                trial=np.linalg.solve(block,-q[face])
                if min(trial)>=0.:
                    y[face]=trial
                    break
                direction=trial-y[face]
                negative=np.flatnonzero(trial<0.)
            else:
                singular+=1
                basis=vectors[:,null]
                direction=-(basis@(basis.T@q[face]))
                norm=float(np.max(abs(direction)))
                if norm<=eps*1.e-3:
                    raise InstabilityError("An unresolved one-way link mechanism has neutral work")
                negative=np.flatnonzero(direction< -1.e-11*norm)
                if not len(negative):
                    raise InstabilityError("No bounded one-way equilibrium. Check restraint and brace orientation")
            distances=-y[face][negative]/direction[negative]
            hit=int(np.argmin(distances))
            y[face]=np.maximum(0.,y[face]+float(distances[hit])*direction)
            y[face.pop(int(negative[hit]))]=0.
            if not face:
                break
    raise AnalysisError("One-way link changes exceeded the pivot limit")


def _select(indices,beams,K,load,active,fixed,free,supports,boundary,assigned):
    names=[uid for uid,(_,sign,_) in assigned.items() if sign]
    if len(names)>128:
        raise AnalysisError("Use up to 128 one-way axial links")
    root=np.array([math.sqrt(beams[k].EA/beams[k].length) for k in names])
    rows=np.zeros((len(names),len(load)))
    gap=np.zeros(len(names))
    for i,key in enumerate(names):
        _,sign,gap[i]=assigned[key]
        e=beams[key]
        rows[i,e.dofs]=sign*(e.map_local[1]-e.map_local[0])*root[i]
    # Direct all-engaged solution includes moving supports and anchors.
    all_on=static_solution(K,load+rows.T@(root*gap),active,fixed,indices,supports,6,boundary)
    full=K.copy()
    for uid,row in (boundary or {}).items():
        if "spring" in row:
            i=indices[uid]
            full[i:i+6,i:i+6]+=np.array(row["spring"]["matrix"])
    M=np.eye(len(names))
    if len(free):
        block=full[np.ix_(free,free)]
        d=1./np.sqrt(block.diagonal())
        rhs=rows[:,free]*d
        M-=rhs@np.linalg.solve(block*d[:,None]*d[None,:],rhs.T)
    q=rows@all_on.u-root*gap
    y,w,checks=_complementarity(.5*(M+M.T),q)
    tolerance=checks["scaled_tolerance"]
    engaged={key for i,key in enumerate(names) if w[i]>tolerance}
    expected={key:(float(root[i]*w[i]),float(y[i]/root[i]),float(root[i]*tolerance))
              for i,key in enumerate(names)}
    checks.update(engaged=sorted(engaged),one_way_links=len(names),
                  max_complementarity_product_J=float(np.max(abs(w*y))))
    return engaged,expected,checks


def _rebuild(beams,nodal,assigned,engaged):
    """Assemble directly from surviving elements, avoiding stiffness cancellation."""
    K=np.zeros((len(nodal),len(nodal)))
    load=nodal.copy()
    updated={}
    for uid,e in beams.items():
        if e.bar:
            _,sign,gap=assigned[uid]
            if sign and uid not in engaged:
                e=replace(e,stiffness=np.zeros_like(e.stiffness))
            elif sign:
                e=replace(e,equivalent=e.EA/e.length*sign*gap*np.array([-1.,1.]))
        A=e.map_local
        K[np.ix_(e.dofs,e.dofs)]+=A.T@e.stiffness@A
        load[e.dofs]+=A.T@(e.equivalent-e.stiffness@e.offset)
        updated[uid]=e
    return K,load,updated


def _brace(key,e,u,row,source,groups,assignment,engaged,estimate,limit):
    uid,sign,gap=assignment
    extension=float((e.map_local[1]-e.map_local[0])@u)
    force=float(row["local_end_axial_N"][1])
    k=e.EA/e.length
    trial=(sign*extension-gap)*k if sign else k*extension
    magnitude=sign*force if sign else force
    reference=source["members"][key]["local_end_axial_N"][1]
    check=dict(group=uid,response=groups[uid]["response"],extension_m=extension,
               axial_N=force,bilateral_axial_N=reference,change_N=force-reference,
               axial_strain=force/e.EA,kinematic_strain=extension/e.length)
    if max(abs(force/e.EA),abs(extension/e.length),abs(gap/e.length))>limit:
        raise AnalysisError("The supplied link strain limit is exceeded on "+key)
    if sign:
        expected,unused,eps=estimate
        position=sign*extension-gap
        delta=max(abs(magnitude-expected),abs(magnitude-max(0.,trial)),
                  abs(unused-max(0.,-position))*k)
        # Check the actual physical state against the independent reduced
        # variables. Reject significant mismatch even on a near-neutral link.
        scale=max(1.,abs(expected),abs(trial),abs(k*gap),abs(k*extension))
        if delta>max(1.e-7*scale,8.*eps) or magnitude<0.:
            raise AnalysisError("One-way force or travel mismatch on "+key)
        if key in engaged:
            if magnitude<=0.:
                raise InstabilityError("A neutral link supplied tangent stiffness on "+key)
            state="tension" if sign>0 else "compression"
        else:
            state="slack" if trial< -eps else "neutral"
        check.update(state=state,engaged=key in engaged,engagement_m=gap,
                     demand_m=position,unused_travel_m=max(0.,-position),
                     nominal_zero_motion_force_N=sign*k*max(0.,-gap),
                     force_tolerance_N=eps,consistency_residual_N=delta)
        row.update(slack=key not in engaged)
    else:
        check.update(state="bilateral",engaged=True)
    row["brace"]=check
    for station in row["stations"]:
        station["kinematic_strain"]=extension/e.length
    return check,-.5*gap*magnitude


@numerical
def spatial_bracing(study,combination,basis_sha256,groups,max_link_strain,stations=9):
    """Piecewise linear response of elastic frames and one-way axial links."""
    limit=_number(max_link_strain,"maximum link strain",positive=True)
    if limit>=1.:
        raise AnalysisError("Specify a link strain limit below one")
    basis,mechanical=_basis(study,combination)
    if basis_sha256!=basis["basis_sha256"]:
        raise AnalysisError("Stale brace basis. Check the mechanical model and its load combination")
    cuts={k:set() for k in basis["members"]}
    nodes,parts,_,segments,locations=split_source(basis,mechanical,cuts,purpose="bracing")
    loads=basis["mechanical_loads"]["nodal"]
    supports,boundary=basis["supports"],basis["boundary"]
    points,indices,beams,nodal,K,load,active,fixed,free=_assembly(nodes,parts,supports,loads,stations,boundary)
    assigned=_assignment(groups,beams)
    engaged,estimate,checks=_select(indices,beams,K,load,active,fixed,free,supports,boundary,assigned)
    physical,applied,current=_rebuild(beams,nodal,assigned,engaged)
    try:
        response=static_solution(physical,applied,active,fixed,indices,supports,6,boundary)
    except (InstabilityError,np.linalg.LinAlgError) as error:
        raise InstabilityError("No stable tangent with all slack and neutral links removed") from error
    u=response.u
    equilibrium=_equilibrium(points,indices,current,nodal,response.reactions,response.residual,free,load)
    energy,work,gaps=[],[float(nodal@u)/2.],[]
    scale=[]
    results,states={},{}
    for uid,e in current.items():
        movement=u[e.dofs]
        row,strain,external=_recover(e,movement,stations)
        if e.bar:
            states[uid],correction=_brace(uid,e,movement,row,mechanical,groups,assigned[uid],engaged,
                                          estimate.get(uid),limit)
            gaps.append(correction)
        row["strain_energy_J"]=strain
        results[uid]=row
        energy.append(strain)
        work.append(external)
        size=abs(e.map_local)@abs(movement)+abs(e.offset)
        scale.append(float(size@(abs(e.stiffness)@size+abs(e.equivalent))))
    rounding=response.roundoff+64.*np.finfo(float).eps*math.fsum(scale)
    balance=energy_check(replace(response,roundoff=float(rounding)),energy,[*work,*gaps])
    balance.update(mechanical_load_work_J=math.fsum(work),engagement_term_J=math.fsum(gaps),
                   energy_roundoff_estimate_J=float(rounding),
                   energy_balance="roundoff_limited" if balance["relative_energy_residual"]>1.e-7 else "within_tolerance",
                   energy_identity="Half final mechanical and support action paired with motion, minus half "
                                   "the sum of engagement times one-way force magnitude. No work history.")
    check_peak=max(c["consistency_residual_N"] for c in states.values() if "consistency_residual_N" in c)
    checks["max_consistency_residual_N"]=check_peak
    checks["state_counts"]={state:sum(c["state"]==state for c in states.values())
                          for state in ("bilateral","tension","compression","slack","neutral")}
    out=dict(basis=basis,nodes=nodes,members=results,segments=segments,groups=deepcopy(groups),
             displacements=response.displacements,reactions=response.reactions,
             equilibrium=equilibrium,scaled_condition_number=response.condition,
             solver="NumPy "+np.__version__+" / LAPACK",**balance)
    flexible=[m["shear"]["strain_energy_J"] for m in results.values() if "shear" in m]
    if flexible:
        out["shear_strain_energy_J"]=math.fsum(flexible)
    warnings=list(basis["warnings"])
    if checks["state_counts"]["neutral"]:
        warnings.append("At least one link is neutral within the force tolerance. Its tangent is excluded.")
    if balance["energy_balance"]=="roundoff_limited":
        warnings.append("A relative energy test is inconclusive within estimated roundoff.")
    warnings.append("Recompute every load combination. Do not superpose separate brace states.")
    out.update(interfaces=_interfaces(segments,locations,out,dict(nodal=loads)),
               change_from_mechanical=response_difference(mechanical,out),warnings=warnings,
               checks=checks,links=states,max_link_strain=limit,issue_allowed=False,review_required=True,
               scope="Small-displacement linear elastic frame with reversible unilateral axial links. "
                     "Kinematic gaps and initial lack of fit use reference lengths. No cable sag, "
                     "geometric stiffness, yielding, buckling, load sequence or connection capacity.")
    return out


def brace_csv(request,report):
    """One complete physical axial member per row, including inactive links."""
    import csv
    from io import StringIO
    from ._ifc_civil import csv_label
    from ._analysis_loads import fingerprint

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale spatial bracing export")
    result=report["result"]
    output=StringIO(newline="")
    writer=csv.writer(output,lineterminator="\n")
    fields=("engagement_m","extension_m","kinematic_strain","demand_m","unused_travel_m","axial_strain",
            "axial_N","bilateral_axial_N","change_N","nominal_zero_motion_force_N","force_tolerance_N",
            "consistency_residual_N")
    writer.writerow(["input_sha256","combination","member","group","response","state","engaged",*fields,
                     "source","issue_allowed"])
    for key,row in sorted(result["links"].items()):
        source=result["groups"][row["group"]]["source"]
        writer.writerow([report["input_sha256"],csv_label(result["basis"]["combination"]),csv_label(key),
                         csv_label(row["group"]),row["response"],row["state"],int(row["engaged"]),
                         *(row.get(k,"") for k in fields),csv_label(source),0])
    return output.getvalue().encode("utf-8")
