"""Signed simultaneous base accelerations with complete spatial inertia and step checks."""
from __future__ import annotations

import csv
from io import StringIO

from .analysis import AnalysisError, _ids, _number, _solve, _vector, np
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical
from ._analysis_spatial_response import observations, reactions, selected_components, support_nodes
from ._analysis_spatial_spectrum import _basis


def record_values(record,basis):
    _keys(record,("source","basis_sha256","time_s","acceleration_m_s2"))
    _label(record["source"],"ground motion source")
    if record["basis_sha256"]!=basis["basis_sha256"]:
        raise AnalysisError("Stale ground motion basis. Review the directions, mass, site and mesh")
    times=record["time_s"]
    columns=record["acceleration_m_s2"]
    _ids(columns,"signed acceleration channels")
    if (not isinstance(times,list) or not 2<=len(times)<=10000 or
            columns.keys()!=basis["directions"].keys()):
        raise AnalysisError("Supply two to 10000 common sample times and one record per declared direction")
    t=np.array(_vector(times,len(times),"record times"))
    if t[0]!=0. or np.any(np.diff(t)<=0.):
        raise AnalysisError("Times must increase strictly from zero")
    g=np.zeros((3,len(t)))
    for key,row in basis["directions"].items():
        amplitudes=_vector(columns[key],len(times),key+" acceleration")
        g+=np.outer(row["direction"],amplitudes)
    return t,g


def _grid(t,g,n):
    size=(len(t)-1)*n+1
    times=np.empty(size)
    h=np.empty(size-1)
    values=np.empty((3,size))
    times[0],values[:,0]=0.,g[:,0]
    for j in range(n):
        a=j/n
        times[j:-1:n]=(1.-a)*t[:-1]+a*t[1:]
        values[:,j:-1:n]=(1.-a)*g[:,:-1]+a*g[:,1:]
        h[j::n]=np.diff(t)/n
    times[-1],values[:,-1]=t[-1],g[:,-1]
    if np.any(np.diff(times)<=0.):
        raise AnalysisError("Refinement exceeds the resolution of the record times")
    return times,h,values


def _settings(system,levels,times,damping,tolerances,retain):
    if (not isinstance(levels,list) or not 1<=len(levels)<=7 or
            any(type(v) is not int or not 1<=v<=256 for v in levels) or
            any(a>=b or b%a for a,b in zip(levels,levels[1:]))):
        raise AnalysisError("Choose one to seven nested step subdivisions from one to 256")
    steps=len(levels)+(len(times)-1)*sum(levels)
    size=len(system.K)
    free=len(system.free)
    distinct=len(set(np.diff(times)))
    if (steps>30000 or steps*size>2200000 or steps*size**2>900000000 or
            free**3*distinct*len(levels)>6e9 or free**2*distinct>12000000):
        raise AnalysisError("Reduce the mesh, record samples, step variations or time subdivisions")
    if (not isinstance(retain,list) or len(retain)>24 or
            any(type(i) is not int or not 1<=i<=(len(times)-1)*levels[-1]+1 for i in retain)
            or len(set(retain))!=len(retain)):
        raise AnalysisError("Choose up to 24 distinct one-based retained samples from the final grid")
    _keys(damping,("source","mass_per_s","stiffness_s"))
    _label(damping["source"],"damping source")
    alpha=_number(damping["mass_per_s"],"Rayleigh mass coefficient")
    beta=_number(damping["stiffness_s"],"Rayleigh stiffness coefficient")
    if min(alpha,beta)<0.:
        raise AnalysisError("Specify nonnegative Rayleigh coefficients")
    _keys(tolerances,("movement_m","acceleration_m_s2","force_N","moment_Nm"))
    for key,val in tolerances.items():
        _number(val,key+" time tolerance",positive=True)
    return alpha,beta


def _march(system,step,g,alpha,beta):
    """Average-acceleration Newmark with one set of response maps per distinct step."""
    free=system.free
    ix=np.ix_(free,free)
    M,K=system.M[ix],system.K[ix]
    C=alpha*M+beta*K
    p=(system.M@system.rigid[:,:3])[free]
    size=len(free)
    u,v,a=np.zeros((3,len(system.K),g.shape[1]))
    a[free,0]=np.linalg.solve(M,-p@g[:,0])
    operators={}
    for j,h in enumerate(step):
        if h not in operators:
            effective=M+h/2.*C+h*h/4.*K
            # Solve the matrix system for all force coefficients once. Reuse
            # them only for exactly matching step lengths.
            rhs=np.column_stack((K,C,p))
            d=1./np.sqrt(effective.diagonal())
            H=np.linalg.solve(d[:,None]*effective*d[None,:],d[:,None]*rhs)
            operators[h]=-d[:,None]*H
        up=u[free,j]+h*v[free,j]+h*h/4.*a[free,j]
        vp=v[free,j]+h/2.*a[free,j]
        state=np.empty(2*size+3)
        state[:size],state[size:2*size],state[-3:]=up,vp,g[:,j+1]
        an=operators[h]@state
        a[free,j+1]=an
        u[free,j+1]=up+h*h/4.*an
        v[free,j+1]=vp+h/2.*an
    return u,v,a


def _audit(system,step,g,u,v,a,alpha,beta):
    rigid=system.rigid
    M,K=system.M,system.K
    absolute=a+rigid[:,:3]@g
    input_force=-(M@rigid[:,:3])@g
    C=alpha*M+beta*K
    ma,cv,ku=M@absolute,C@v,K@u
    residual=ma+cv+ku
    free=system.free
    normal=np.maximum(1.,np.max([np.max(abs(x[free]),axis=0) for x in (ma,cv,ku,input_force)],axis=0))
    error=np.max(abs(residual[free]),axis=0)/normal
    if np.max(error)>1e-7:
        raise AnalysisError("A spatial time step failed free-coordinate equilibrium")
    support=reactions(system,u+beta*v,residual)
    base=rigid.T@support
    inertia=rigid.T@ma
    mass_loss=alpha*(rigid.T@M)@v
    imbalance=base-inertia-mass_loss
    arithmetic=abs(rigid.T)@(abs(K)@(abs(u)+beta*abs(v))+abs(M)@(abs(absolute)+alpha*abs(v)))
    for span in (slice(0,3),slice(3,6)):
        bound=np.maximum(1.,sum(np.linalg.norm(x[span],axis=0) for x in (base,inertia,mass_loss)))
        if np.any(np.linalg.norm(imbalance[span],axis=0)>
                  1e-7*bound+2e-12*np.linalg.norm(arithmetic[span],axis=0)):
            raise AnalysisError("Total spatial support forces or moments do not balance")
    mid=(v[:,1:]+v[:,:-1])/2.
    input_work=step*np.sum(mid*(input_force[:,1:]+input_force[:,:-1])/2.,axis=0)
    damping_loss=step*np.sum(mid*(cv[:,1:]+cv[:,:-1])/2.,axis=0)
    work=np.r_[0.,np.cumsum(input_work)]
    loss=np.r_[0.,np.cumsum(damping_loss)]
    energy=np.sum(u*ku+v*(M@v),axis=0)/2.
    remainder=energy+loss-work
    if np.any(abs(remainder)>1.e-7*np.maximum(1.,np.maximum(energy+loss,abs(work)))):
        raise AnalysisError("A spatial time step failed relative energy balance")
    summary=dict(max_relative_residual=float(max(error)),max_energy_error_J=float(max(abs(remainder))),
                 max_force_error_N=float(np.max(abs(imbalance[:3]))),max_moment_error_Nm=float(np.max(abs(imbalance[3:]))),
                 final_energy_J=float(energy[-1]),input_work_J=float(work[-1]),dissipation_J=float(loss[-1]))
    return dict(support=support,base=base,inertia=inertia,mass_damping=mass_loss,absolute=absolute,
                energy=energy,work=work,loss=loss,summary=summary)


def _channels(info,B,audit,u):
    """Signed physical outputs and simultaneous base norms for the complete grid."""
    base=audit["base"]
    labels={}
    signals={}
    def put(key,quantity,values,description,probe=None):
        labels[key]=dict(quantity=quantity,description=description,probe=probe)
        signals[key]=values
    for k,v in zip(("Fx","Fy","Fz","Mx","My","Mz"),base):
        put("base/"+k,"force_N" if k.startswith("F") else "moment_Nm",v,"Base "+k)
    put("base/force","force_N",np.linalg.norm(base[:3],axis=0),"Base force norm")
    put("base/moment","moment_Nm",np.linalg.norm(base[3:],axis=0),"Base moment norm")
    displ=B@u
    accel=B@audit["absolute"]
    for i,(name,row) in enumerate(info.items()):
        quantity={"N":"force_N","Nm":"moment_Nm","m":"movement_m"}[row["unit"]]
        put("probe/"+name,quantity,displ[i],name,name)
        if row["kind"] in ("translation","equipment"):
            put("acceleration/"+name,"acceleration_m_s2",accel[i],name+" absolute acceleration",name)
    return labels,signals


def _peak(values,times):
    i=int(np.argmax(abs(values)))
    return dict(sample=i+1,time_s=float(times[i]),magnitude=float(abs(values[i])),signed=float(values[i]),
                minimum=float(min(values)),maximum=float(max(values)))


def _compare(prior,signals,labels,peaks,n,limits):
    old,summary=prior
    stride=n//summary["subdivisions"]
    changes={}
    for key,now in signals.items():
        aligned=now[::stride]
        gap=abs(aligned-old[key])
        peak,previous=peaks[key],summary["peaks"][key]
        delta=max(abs(peak[k]-previous[k]) for k in ("minimum","maximum"))
        limit=limits[labels[key]["quantity"]]
        changes[key]=dict(max_aligned_error=float(max(gap)),sample=int(np.argmax(gap))*stride+1,
                          extrema_error=delta,limit=limit,within_limit=bool(max(max(gap),delta)<=limit))
    return dict(channels=changes,within_limits=all(c["within_limit"] for c in changes.values()))


def _retain(system,recover,peaks,g,times,u,v,a,audit):
    selected={r["sample"] for r in peaks.values()}|{1,len(times)}|set(recover)
    snapshots={}
    for sample in sorted(selected):
        i=sample-1
        row=system.shape(u[:,i])
        release_rates={key:dict(velocity_rad_s=v[j:j+3,i].tolist(),
                                acceleration_rad_s2=a[j:j+3,i].tolist())
                       for key,j in system.releases.items()}
        row.update(sample=sample,time_s=float(times[i]),ground_m_s2=g[:,i].tolist(),
                   released_rates=release_rates,
                   velocities=system.nodal(v[:,i]),relative_accelerations=system.nodal(a[:,i]),
                   absolute_accelerations=system.nodal(audit["absolute"][:,i]),
                   reactions=selected_components(system,audit["support"][:,i],support_nodes(system)),
                   absolute_inertia_N_Nm=audit["inertia"][:,i].tolist(),
                   mass_damping_N_Nm=audit["mass_damping"][:,i].tolist(),
                   base_N_Nm=audit["base"][:,i].tolist(),relative_energy_J=float(audit["energy"][i]),
                   input_work_J=float(audit["work"][i]),dissipation_J=float(audit["loss"][i]))
        snapshots[str(sample)]=row
    return snapshots


@numerical
def spatial_history(study,mass,divisions,context,directions,record,damping,probes,subdivisions,
                    absolute_tolerances,retain_samples):
    """All free coordinates. No modal truncation or inferred time, mass or load factors."""
    basis,system=_basis(study,mass,divisions,context,directions)
    t,ground=record_values(record,basis)
    a0,a1=_settings(system,subdivisions,t,damping,absolute_tolerances,retain_samples)
    _ids(probes,"time history probes")
    if not 1<=len(probes)<=24:
        raise AnalysisError("Select one to 24 signed time history probes")
    if ((len(t)-1)*subdivisions[-1]+1)*(8+2*len(probes))>480000:
        raise AnalysisError("Reduce the output channels or time resolution")
    free=system.free
    _solve(system.K[np.ix_(free,free)],np.zeros(len(free)))
    info,B=observations(system,basis["mass_basis"],probes,np.eye(len(system.K)))
    prior=None
    series=[]
    for n in subdivisions:
        times,h,g=_grid(t,ground,n)
        u,v,a=_march(system,h,g,a0,a1)
        audit=_audit(system,h,g,u,v,a,a0,a1)
        labels,signals=_channels(info,B,audit,u)
        peaks={key:_peak(values,times) for key,values in signals.items()}
        comparison=None if prior is None else _compare(prior,signals,labels,peaks,n,absolute_tolerances)
        summary=dict(subdivisions=n,count=len(times),maximum_interval_s=float(max(h)),peaks=peaks,
                     comparison=comparison,**audit["summary"])
        series.append(summary)
        prior=signals,summary
    complete=len(series)>=3 and all(r["comparison"]["within_limits"] for r in series[-2:])
    warnings=list(basis["mass_basis"]["warnings"])
    if not complete:
        warnings.append("Two successive time refinements did not meet all selected tolerances.")
    if np.any(ground[:,[0,-1]]):
        warnings.append("The supplied acceleration starts or ends away from zero. Review record boundaries.")
    snapshots=_retain(system,retain_samples,peaks,g,times,u,v,a,audit)
    outputs={key:dict(labels[key],values=vec.tolist(),peak=peaks[key]) for key,vec in signals.items()}
    return dict(basis=basis,record_sha256=fingerprint(record),record_source=record["source"],
                damping=damping,probes=info,time_s=times.tolist(),acceleration_m_s2=g.T.tolist(),
                channels=outputs,snapshots=snapshots,refinement=series,**system.layout(),
                two_successive_changes_within_tolerance=complete,solver="NumPy "+np.__version__+" / LAPACK",
                warnings=warnings,review_required=True,issue_allowed=False,
                scope="Elastic simultaneous uniform spatial base motion. Newmark average acceleration, full "
                      "consistent mass, initial relative rest, relative Rayleigh damping including spring "
                      "stiffness. Base moments refer to the mass centre. Peaks cover sample times only. "
                      "No baseline correction, missing record extension, hazard factors or design approval.")


def history_csv(request,report):
    """One physical time per row, including the ground vector and every signed output."""
    from ._ifc_civil import csv_label
    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale spatial motion export")
    result=report["result"]
    columns=result["channels"]
    stream=StringIO(newline="")
    writer=csv.writer(stream,lineterminator="\n")
    writer.writerow(["input_sha256","sample","time_s","gx_m_s2","gy_m_s2","gz_m_s2",
                     *(csv_label(key+" "+row["quantity"]) for key,row in columns.items()),
                     "retained","two_successive_changes_within_tolerance","issue_allowed"])
    for i,t in enumerate(result["time_s"]):
        writer.writerow([report["input_sha256"],i+1,t,*result["acceleration_m_s2"][i],
                         *(row["values"][i] for row in columns.values()),
                         int(str(i+1) in result["snapshots"]),
                         int(result["two_successive_changes_within_tolerance"]),0])
    return stream.getvalue().encode("utf-8")
