"""Elastic stress recovery, work and continuous triquadratic field bounds."""
from __future__ import annotations

from functools import lru_cache
import math

from .analysis import AnalysisError,np
from ._analysis_brick_mesh import shape,element,interpolation,resultant


@lru_cache(maxsize=3)
def _maps(depth):
    """Sample and Bernstein maps on uniform subboxes of one unit brick."""
    x=np.linspace(0.,1.,2*(2**depth)+1)
    samples=shape(x)
    controls=samples.copy()
    controls[1::2]=2.*samples[1::2]-.5*(samples[:-1:2]+samples[2::2])
    points=np.stack(np.meshgrid(x,x,x,indexing="ij"),axis=-1).reshape(-1,3)
    return points,np.kron(np.kron(samples,samples),samples),np.kron(np.kron(controls,controls),controls)


def _principal(data,scale):
    xx,yy,zz,xy,yz,zx=data.T
    matrix=np.zeros((len(data),3,3))
    matrix[:,0,0],matrix[:,1,1],matrix[:,2,2]=xx,yy,zz
    matrix[:,1,0],matrix[:,2,1],matrix[:,2,0]=scale*xy,scale*yz,scale*zx
    return np.linalg.eigvalsh(matrix)


def _quantities(data):
    stress,strain,motion=data[:,:6],data[:,6:12],data[:,12:]
    xx,yy,zz,xy,yz,zx=stress.T
    vm=np.sqrt(.5*((xx-yy)**2+(yy-zz)**2+(zz-xx)**2)+3.*(xy**2+yz**2+zx**2))
    a=_principal(stress,1.)
    b=_principal(strain,.5)
    return dict(von_mises_Pa=vm,tension_Pa=np.maximum(0.,a[:,2]),
                compression_Pa=np.maximum(0.,-a[:,0]),
                absolute_principal_strain=np.maximum(-b[:,0],b[:,2]),
                movement_m=np.linalg.norm(motion,axis=1))


def _bounds(samples,control,points,origin,h,index,cell,peaks):
    count=len(samples)
    for key,values in _quantities(np.vstack((samples,control))).items():
        n=int(np.argmax(values[:count]))
        low=float(values[n])
        high=max(low,float(np.max(values[count:])))
        if key not in peaks or low>peaks[key]["sample"]:
            best=dict(sample=low,point_m=(origin+points[n]*h).tolist(),cell=index)
            peaks.setdefault(key,{}).update(best)
        if high>peaks[key].get("upper",-1.):
            peaks[key].update(upper=high,upper_cell=index)
        cell[key+"_upper"]=high
        cell[key+"_sample"]=low


def _state(N,B,u,thermal,D):
    total=B@u.ravel()
    strain=total.copy()
    strain[:,:3]-=(N@thermal)[:,None]
    return total,strain,strain@D


def _probe(probe,g):
    if probe is None:
        return None
    candidates=np.flatnonzero(np.all((probe>=g.origin-g.resolution)&
                                     (probe<=g.origin+g.sizes+g.resolution),axis=1))
    if len(candidates)!=1:
        raise AnalysisError("Select a fixed stress probe inside one brick on every grid")
    return int(candidates[0])


def fields(g,E,nu,u,thermal,external,fixed,limits,depth,probe,*,relative_motion=None):
    local_points,S,C=_maps(depth)
    peaks={}
    cells=[]
    internal=np.zeros_like(u)
    heat_work=0.
    energy=0.
    thermal_reference=0.
    probe_id=_probe(probe,g)
    observation=None
    strain_motion=u if relative_motion is None else relative_motion
    for i,(h,origin,nodes) in enumerate(zip(g.sizes,g.origin,g.nodes)):
        _,_,D,w,N,B,at_nodes=element(tuple(h),E,nu)
        v,temperature=u[nodes],thermal[nodes]
        relative=strain_motion[nodes]
        _,strain,stress=_state(N,B,relative,temperature,D)
        weighted=w[:,None]*stress
        stored=.5*float(np.sum(weighted*strain))
        heat_work-=.5*float(np.sum(weighted[:,:3].sum(axis=1)*(N@temperature)))
        thermal_reference+=float(np.sum(w*(N@temperature)**2)*E)
        energy+=stored
        internal[nodes]+=(B.reshape(-1,81).T@weighted.ravel()).reshape(27,3)
        total,elastic,sigma=_state(np.eye(27),at_nodes,relative,temperature,D)
        row=dict(centre_stress_Pa=sigma[13].tolist(),centre_elastic_strain=elastic[13].tolist(),
                 centre_total_strain=total[13].tolist(),centre_free_thermal_strain=float(temperature[13]),
                 strain_energy_J=stored,volume_m3=float(g.volumes[i]))
        nodal=np.column_stack((sigma,elastic,v))
        _bounds(S@nodal,C@nodal,local_points,origin,h,i,row,peaks)
        cells.append(row)
        if probe_id==i:
            P,G=interpolation(((probe-origin)/h)[None,:],h)
            eps,eps_elastic,sig=_state(P,G,relative,temperature,D)
            observation=dict(point_m=probe.tolist(),cell=i,displacement_m=(P@v)[0].tolist(),
                             stress_Pa=sig[0].tolist(),strain=eps[0].tolist(),elastic_strain=eps_elastic[0].tolist())
    for item in peaks.values():
        item["gap"]=item["upper"]-item["sample"]
    strain=peaks["absolute_principal_strain"]["upper"]
    ratio=peaks["movement_m"]["upper"]/max(g.size)
    if strain>limits["max_elastic_strain"]:
        raise AnalysisError(f"Principal elastic strain bound {strain:.9g} exceeds the supplied solid limit")
    if ratio>limits["max_motion_span_ratio"]:
        raise AnalysisError(f"Solid movement bound divided by span {ratio:.9g} exceeds the supplied limit")
    # A thermal gradient can mask large stresses even when the resultant
    # mechanical load is small. Use the actual expansion as a force scale.
    reaction=np.where(fixed,internal-external,0.)
    net=external+reaction
    scale=max(1.,float(np.max(abs(external))),float(np.max(abs(internal))))
    residual=float(np.max(abs(internal-net)))
    near_zero=1.e-13*E*max(g.size)**2*max(np.max(abs(thermal)),1.e-15)
    if residual>max(1.e-7*scale,near_zero):
        raise AnalysisError("The solid free-coordinate residual exceeds tolerance")
    balance,_=resultant(g.points,net)
    # For exactly balanced, co-located reactions the net vector can vanish
    # at almost all nodes. Scale with both actions before their cancellation.
    terms=np.vstack((external,reaction))
    coords=np.vstack((g.points,g.points))
    _,relative=resultant(coords,terms)
    if relative>1.e-7 and max(map(abs,balance))>near_zero*max(1.,max(g.size)):
        raise AnalysisError("The solid load and support moments failed the equilibrium check")
    mechanical=.5*float(np.sum(external*strain_motion))
    prescribed=.5*float(np.sum(reaction*u))
    error=abs(mechanical+prescribed+heat_work-energy)
    magnitude=max(1.e-16,energy,abs(mechanical)+abs(prescribed)+abs(heat_work))
    allowance=max(1.e-14*thermal_reference,1.e-15)
    if energy<0. or error>max(allowance,1.e-7*magnitude):
        raise AnalysisError("The solid failed the thermoelastic work check")
    work=dict(mechanical_J=mechanical,support_J=prescribed,thermal_J=heat_work,
              strain_energy_J=energy,absolute_difference_J=error,relative_difference=error/magnitude,
              under_roundoff_floor=magnitude<=allowance,absolute_roundoff_floor_J=allowance)
    equilibrium=dict(residual_N_Nm=balance,relative_residual=relative,max_free_residual_N=residual,
                     supports_N_Nm=resultant(g.points,reaction)[0],
                     absolute_force_roundoff_N=float(near_zero))
    supports={str(i):dict(xyz_m=g.points[i].tolist(),fixed=fixed[i].tolist(),
                          reaction_N=reaction[i].tolist(),movement_m=u[i].tolist())
              for i in np.flatnonzero(np.any(fixed,axis=1))}
    return dict(peaks=peaks,max_motion_span_ratio=float(ratio),support_nodes=supports,probe=observation,
                equilibrium=equilibrium,work=work,fields={k:[row[k] for row in cells] for k in cells[0]})
