"""Direct kinematic constraints between a spatial frame and matching shell points."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,_ids,_solve,np
from ._analysis_boundary import _spring
from ._analysis_folded import _axes,_finish,_system
from ._analysis_loads import _add,_keys,_label,fingerprint
from ._analysis_modes import numerical
from ._analysis_spatial import _assembly
from ._analysis_warehouse3d import _balance,_resultant,_sum


def _requests(frame,shell):
    for request,operation in ((frame,"space_frame"),(shell,"folded_shell")):
        _keys(request,("input","operation","revision","source"))
        if request["operation"]!=operation or not isinstance(request["input"],dict):
            raise AnalysisError("Give a complete "+operation+" request")
        _label(request["source"],"model source")
        _label(request["revision"],"model revision")
    if frame["revision"]!=shell["revision"]:
        raise AnalysisError("Use one revision for both models")
    data=frame["input"]
    _keys(data,("nodes","members","supports","loads"),("stations",))
    _keys(shell["input"],("panels","joins","basis_sha256","supports","loads","edge_actions","nodal"))
    return data,shell["input"]


def _elastic(spec,anchor):
    _keys(spec,("source","matrix_N_m","axis_x","axis_y"))
    _label(spec["source"],"connector law source")
    axes=_axes(spec)
    local,_=_spring(dict(matrix=spec["matrix_N_m"],ground=[0.]*3),anchor,3,np.ones(3,dtype=bool))
    if min(local.diagonal())<=0.:
        raise AnalysisError("A flexible tie needs three positive translational stiffnesses")
    scale=1./np.sqrt(local.diagonal())
    if np.linalg.eigvalsh(local*scale[:,None]*scale[None,:])[0]<=1.e-12:
        raise AnalysisError("Use a positive definite connector stiffness")
    return dict(source=spec["source"],axes=axes.tolist(),local_N_m=local.tolist(),
                global_N_m=(axes.T@local@axes).tolist())


def _basis(frame,shell,ties):
    data,panels=_requests(frame,shell)
    system=_system(**panels)
    spatial=_assembly(**data,boundary=None,**({} if "stations" in data else {"stations":9}))
    points,indices,_,_,_,_,active,_,_=spatial
    _ids(ties,"shell to frame ties")
    aliases=system.basis["aliases"]
    resolved,seen={},set()
    for key,record in sorted(ties.items()):
        _keys(record,("node","source"),("spring",))
        source=_label(record["source"],"interface source")
        anchor=_label(record["node"],"frame anchor")
        name=aliases.get(key)
        if name not in system.fixed or anchor not in points:
            raise AnalysisError("Every tie needs an active shell restraint and a known frame point")
        if name in resolved or anchor in seen:
            raise AnalysisError("Combine duplicate anchors at a shared shell or frame point")
        seen.add(anchor)
        position=system.basis["nodes"][name]
        offset=math.dist(points[anchor],position)
        if offset>1.e-8:
            raise AnalysisError("Tie points must coincide within 10 nm at "+key)
        i=indices[anchor]
        j=system.index[name]
        mask=system.mask[j]
        if np.max(abs(mask[:,~active[i:i+6]]),initial=0.)>1.e-9:
            raise AnalysisError("An axial-only joint cannot transmit a shell rotation at "+anchor)
        resolved[name]=dict(node=anchor,source=source,shell_label=key,point_m=position,offset_m=offset,
                            restraint=system.fixed[name])
        if "spring" in record:
            if not all(system.fixed[name]["translation"]):
                raise AnalysisError("A flexible tie needs all three relative translations")
            resolved[name]["spring"]=_elastic(record["spring"],anchor)
    if resolved.keys()!=system.fixed.keys():
        raise AnalysisError("Link every restrained shell point to one frame anchor")
    basis=dict(basis_sha256=fingerprint(dict(schema="shell-frame-v1",frame=frame,shell=shell,ties=ties)),
               frame_sha256=fingerprint(frame),shell_sha256=fingerprint(shell),
               revision=frame["revision"],links=resolved,review_required=True,issue_allowed=False,
               frame_nodes=len(points),shell_nodes=len(system.index))
    return basis,system,spatial


@numerical
def shell_frame_basis(frame,shell,ties):
    """Identify common movement components without assuming a connection at a crossing."""
    return _basis(frame,shell,ties)[0]


def _joint_solve(basis,system,spatial):
    if system.K is None:
        from ._analysis_strip import solve
        u,frame,stats=solve(system,basis,spatial)
        shell=_finish(system,u,None,moving=True,strip=stats)
        return frame,shell,None,stats["free_dofs"]
    _,indices,_,_,K,f,_,_,free=spatial
    # u_panel = P q + T u_frame. Each local restraint projects the corresponding
    # global frame motion onto the coordinates shared across the interface.
    T=np.zeros((len(system.f),len(f)))
    for name,link in basis["links"].items():
        j=system.index[name]
        i=indices[link["node"]]
        T[j:j+6,i:i+6]=system.mask[j]
    T=T[:,free]
    n=len(free)
    flexible=[name for name,row in basis["links"].items() if "spring" in row]
    # Retain an independent relative translation for every elastic tie. The
    # stored spring energy depends only on those three added coordinates.
    first=n+system.P.shape[1]
    slip=np.zeros((len(system.f),3*len(flexible)))
    for pos,name in enumerate(flexible):
        j=system.index[name]
        slip[j:j+3,3*pos:3*pos+3]=np.eye(3)
    mapping=np.hstack((T,system.P,slip))
    stiffness=mapping.T@system.K@mapping
    stiffness[:n,:n]+=K[np.ix_(free,free)]
    for pos,name in enumerate(flexible):
        start=first+3*pos
        stiffness[start:start+3,start:start+3]+=basis["links"][name]["spring"]["global_N_m"]
    rhs=mapping.T@system.full
    rhs[:n]+=f[free]
    solution,condition=_solve(stiffness,rhs)
    frame=np.zeros_like(f)
    frame[free]=solution[:n]
    shell=_finish(system,mapping@solution,condition,moving=True)
    return frame,shell,condition,len(rhs)


def _replay(frame,basis,shell,system,indices,u):
    from .analysis_studies import run_study

    request=deepcopy(frame)
    request["source"]="Frame with physical shell interface forces, basis "+basis["basis_sha256"]
    data=request["input"]
    interactions,work={},[]
    for name,link in basis["links"].items():
        uid=link["node"]
        i=indices[uid]
        j=system.index[name]
        force=shell["reactions"][name]
        counter=[-v for v in force]
        _add(data["loads"],uid,counter)
        common=system.mask[j]@u[i:i+6]
        panel=system.mask[j]@shell["displacements"][name]
        delta=common-panel
        details={"common_movement":common.tolist()}
        if "spring" in link:
            slip=-delta[:3].copy()
            law=link["spring"]
            axes=np.array(law["axes"])
            local=axes@slip
            local_force=np.array(law["local_N_m"])@local
            residual=axes.T@local_force-counter[:3]
            if np.linalg.norm(residual)>1.e-6+1.e-7*np.linalg.norm(local_force):
                raise AnalysisError("Elastic tie force and relative translation disagree at "+name)
            details=dict(frame_components=common.tolist(),shell_components=panel.tolist(),slip_m=slip.tolist(),
                         local_slip_m=local.tolist(),local_frame_action_N=local_force.tolist(),
                         spring_strain_energy_J=float(local_force@local)/2,force_law_residual_N=residual.tolist())
            delta[:3]=0.  # The constitutive equation replaces translational compatibility.
        if np.linalg.norm(delta)>1.e-10:
            raise AnalysisError("Incompatible movements at the frame and shell tie "+name)
        work.append(math.fsum(a*b for a,b in zip(counter,u[i:i+6]))/2)
        interactions[name]=dict(node=uid,shell_action_N_Nm=force,frame_action_N_Nm=counter,
                                compatibility_error_m_rad=delta.tolist(),**details)
    report=run_study(request)
    result=report["result"]
    discrepancy=max(abs(actual-u[indices[name]+i])
                    for name,row in result["displacements"].items() for i,actual in enumerate(row)
                    if actual is not None)
    if discrepancy>1.e-10+1.e-7*np.max(abs(u)):
        raise AnalysisError("Separate frame action replay failed at the shell ties")
    return request,report,interactions,math.fsum(work),float(discrepancy)


@numerical
def shell_frame(frame,shell,ties,basis_sha256):
    """Solve one constrained elastic model. Reapply the transferred nodal actions separately."""
    basis,system,spatial=_basis(frame,shell,ties)
    if basis["basis_sha256"]!=basis_sha256:
        raise AnalysisError("Stale shell-frame inputs. Check the two models, actions, restraints and ties")
    u,panel,condition,n=_joint_solve(basis,system,spatial)
    points,indices,_,_,_,f,_,_,_=spatial
    replay,record,links,work,delta=_replay(frame,basis,panel,system,indices,u)
    result=record["result"]
    springs={k:r for k,r in links.items() if "slip_m" in r}
    additional={}
    connector_energy=math.fsum(r["spring_strain_energy_J"] for r in springs.values())
    if springs:
        peak=max(springs,key=lambda k:math.hypot(*springs[k]["slip_m"]))
        additional=dict(spring_strain_energy_J=connector_energy,
                        peak_slip=dict(shell_node=peak,frame_node=springs[peak]["node"],
                                       magnitude_m=math.hypot(*springs[peak]["slip_m"])))
    cancellation=panel["interface_work_J"]+work+connector_energy
    total=panel["strain_energy_J"]+result["strain_energy_J"]+connector_energy
    frame_work=result["external_work_J"]-work
    shell_work=((panel["applied_force_dot_displacement_J"]-panel["free_strain_dot_displacement_J"])/2
                +panel["restrained_free_strain_energy_J"])
    gap=total-frame_work-shell_work
    if max(abs(gap),abs(cancellation))>1.e-7*max(1.,total,abs(work),abs(shell_work),abs(frame_work)):
        raise AnalysisError("Coupled frame and shell work balance failed")
    origin=points[min(points)].tolist()
    applied=[_resultant(points[k],origin,f[i:i+6].tolist()) for k,i in indices.items()]
    applied.extend(_resultant(panel["nodes"][k],origin,v) for k,v in panel["external_actions"].items())
    reactions=[_resultant(points[k],origin,v) for k,v in result["reactions"].items()]
    equilibrium=dict(origin_m=origin,external_N_Nm=_sum(applied),reactions_N_Nm=_sum(reactions),
                     residual=_balance(applied+reactions,"coupled frame and shell"))
    peak=max(links,key=lambda k:math.hypot(*links[k]["frame_action_N_Nm"][:3]))
    item=links[peak]
    scope=("Linear frame and folded shells with supplied bilateral elastic translation laws. "
           "No offset, fastener design, yielding, compression-only contact or geometric stiffness." if springs else
           "Linear frame and folded shells with exact coincidence of selected relative movements. "
           "No offset, fastener design, connection slip, compression-only contact or geometric stiffness.")
    constraint=("Each elastic tie uses the stated stiffness in its own axes. No connection resistance is known."
                if springs else "The listed shell supports move with the linked frame joints.")
    return dict(basis=basis,frame=result,shell=panel,links=links,free_dofs=n,scaled_condition_number=condition,
                **({"strip_solver":panel["strip_solver"]} if "strip_solver" in panel else {}),
                replay_study=replay,replay_sha256=record["input_sha256"],replay_error_m_rad=delta,
                peak_tie_force=dict(shell_node=peak,frame_node=item["node"],
                                    magnitude_N=math.hypot(*item["frame_action_N_Nm"][:3])),
                equilibrium=equilibrium,strain_energy_J=total,frame_applied_work_J=frame_work,
                shell_applied_work_J=shell_work,frame_interface_work_J=work,interface_work_residual_J=cancellation,
                work_balance_error_J=gap,review_required=True,issue_allowed=False,
                scope=scope,**additional,
                warnings=[constraint,
                          "The replay uses forces from this one response. Recalculate before any change.",
                          *panel["warnings"]])
