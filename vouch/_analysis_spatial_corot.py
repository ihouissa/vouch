"""Conservative spatial frame response with finite rigid motion and small local strain."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .analysis import AnalysisError, InstabilityError, _number, np
from ._analysis_modes import numerical
from ._analysis_loads import _keys
from ._analysis_spatial_source import source_basis,split_source
from ._analysis_spatial_system import division_record,system_mesh
from ._analysis_spatial_rotation import exponential,relative,RotationError


@dataclass
class _State:
    u: object
    R: object
    extension: object
    relative: object
    triads: object
    basic: object
    axial: object
    energy: object
    spring: float
    loads: object
    internal: object
    ends: object
    residual: object
    tangent: object
    potential: float
    work: float
    spin_derivatives: object


def _basis(study,combination):
    basis,mechanical=source_basis(study,combination,purpose="corotational")
    for node,flags in basis["supports"].items():
        if sum(flags[3:])==1:
            raise AnalysisError("Use zero, one or three free rotation axes at "+node)
    for node,row in (basis["boundary"] or {}).items():
        if any(row.get("prescribed",())) or any(row.get("spring",{}).get("ground",())):
            raise AnalysisError("Use stationary reference supports for corotational loads")
        if "spring" in row and any(any(line) for line in row["spring"]["matrix"][3:]):
            raise AnalysisError("Only translational springs have a supported finite motion potential")
    for node,action in basis["mechanical_loads"]["nodal"].items():
        if any(action[3:]) and sum(basis["supports"].get(node,[False]*6)[3:])<2:
            raise AnalysisError("A nodal couple requires a fixed or single-axis rotation at "+node)
    return basis,mechanical


@numerical
def spatial_corotational_basis(study,combination):
    """Bind the reference geometry, joints, material, support and mechanical load pattern."""
    return _basis(study,combination)[0]


def _model(basis,mechanical,divisions):
    counts=division_record(divisions)
    frames={k for k,m in basis["members"].items() if m["kind"]=="frame"}
    if None in counts:
        counts={k:counts[None] for k in frames}
    if counts.keys()!=frames:
        raise AnalysisError("Supply division counts for every frame and no axial link")
    cuts={k:{i/counts[k] for i in range(1,counts.get(k,1))} for k in basis["members"]}
    nodes,parts,sources,segments,_=split_source(basis,mechanical,cuts,purpose="corotational")
    model=dict(nodes=nodes,members=parts,supports=basis["supports"],
               loads=basis["mechanical_loads"]["nodal"],boundary=basis["boundary"])
    return model,sources,segments


class _Elements:
    """Assemble through chord differences. End spins use independent global axes."""

    def __init__(self,model):
        self.system=s=system_mesh(model,1)
        elements=list(s.elements.values())
        self.dofs=np.array([e.dofs for e in elements])
        self.frames=j=np.array([i for i,e in enumerate(elements) if not e.beam.bar],dtype=int)
        self.L=np.array([e.beam.length for e in elements])
        self.k=np.array([e.beam.EA/e.beam.length for e in elements])
        self.initial=np.array([s.nodes[e.beam.end]-s.nodes[e.beam.start] for e in elements])
        self.axes=np.array([elements[i].beam.axes for i in j]).reshape((-1,3,3))
        self.rotation_ids=self.dofs[j][:,[3,9]]//3
        mask=np.ix_([3,4,5,9,10,11],[3,4,5,9,10,11])
        self.B=np.array([elements[i].beam.stiffness[mask] for i in j]).reshape((-1,6,6))
        self.Bnorm=np.linalg.norm(self.B,axis=(1,2))
        T=self.T=np.zeros((9,12))
        T[:3,:3]=-np.eye(3)
        T[:3,6:9]=T[3:6,3:6]=T[6:,9:]=np.eye(3)
        self.size=len(s.active)
        self.fixed_load=np.zeros(self.size)
        for uid,force in model["loads"].items():
            i=s.indices[uid]
            self.fixed_load[i:i+6]=force
        self.q=np.array([model["members"][key].get("uniform",[0.,0.,0.]) for key in s.elements])
        self.line_force=self.q*self.L[:,None]/2.
        self.qrot=self.q[j]*(self.L[j,None]**2/12.)
        for e,v in zip(elements,self.line_force):
            self.fixed_load[e.dofs[:3]]+=v
            self.fixed_load[e.dofs[6:9]]+=v
        self.indices=(self.dofs[:,:,None],self.dofs[:,None,:])

    def zero(self):
        return np.zeros(self.size),np.tile(np.eye(3),(self.size//3,1,1))

    def update(self,state,increment):
        # u stores translations and signed spin sums. A spin sum can enter
        # external work only at a joint restricted to one fixed global axis.
        spin=increment.reshape((-1,3)).copy()
        spin[:2*len(self.system.nodes):2]=0.
        return state.u+increment,exponential(spin)@state.R

    def state(self,u,R,factor):
        """Consistent first and second variations at the specified configuration."""
        s=self.system
        local=u[self.dofs]
        du=local[:,6:9]-local[:,:3]
        chord=self.initial+du
        length=np.linalg.norm(chord,axis=1)
        if np.any(length<1.e-9):
            raise RotationError("A spatial member has a collapsed chord")
        direction=chord/length[:,None]
        # Rationalised difference in lengths remains accurate near zero.
        extension=np.sum((2.*self.initial+du)*du,axis=1)/(length+self.L)
        axial=self.k*extension
        density=axial/length
        elastic=np.zeros((len(axial),9,9))
        elastic[:,:3,:3]=(density[:,None,None]*np.eye(3)+
                          (self.k-density)[:,None,None]*direction[:,:,None]*direction[:,None,:])
        actions=np.zeros((len(axial),9))
        actions[:,:3]=axial[:,None]*direction
        energy=.5*axial*extension
        j=self.frames
        loads=self.fixed_load.copy()
        work=float(u@loads)
        line=np.zeros_like(actions)
        triads=np.empty((0,3,3))
        angle,basic=np.empty((0,6)),np.empty((0,6))
        hforce=np.zeros_like(elastic)
        derivatives=None
        if len(j):
            left,right=(self.axes@R[idx].transpose(0,2,1) for idx in self.rotation_ids.T)
            triads,angle,J,H=relative(chord[j],left,right)
            derivatives=(J,H,.5*np.sum((left[:,2]+right[:,2])*triads[:,2],axis=1))
            basic=np.einsum("nij,nj->ni",self.B,angle)
            energy[j]+=.5*np.sum(angle*basic,axis=1)
            actions[j]+=np.einsum("nij,ni->nj",J,basic)
            elastic[j]+=J.transpose(0,2,1)@self.B@J+np.einsum("ni,nijk->njk",basic,H)

            # Exact integral of the assumed cubic centreline against a
            # constant global load per unit undeformed member length.
            for block,side,q in ((slice(3,6),left,self.qrot),(slice(6,9),right,-self.qrot)):
                tangent=side[:,0,:]
                work+=float(np.sum((tangent-self.axes[:,0,:])*q))
                line[j,block]=np.cross(tangent,q)
                outer=tangent[:,:,None]*q[:,None,:]
                product=np.sum(tangent*q,axis=1)
                hforce[j,block,block]=.5*(outer+outer.transpose(0,2,1))-product[:,None,None]*np.eye(3)
            np.add.at(loads,self.dofs,line@self.T)

        internal=np.zeros_like(u)
        tangent=np.zeros_like(s.K)
        np.add.at(internal,self.dofs,actions@self.T)
        np.add.at(tangent,self.indices,self.T.T@(elastic-factor*hforce)@self.T)
        spring=0.
        for key,stiffness in s.springs.items():
            i=s.indices[key]
            idx=slice(i,i+6)
            action=stiffness@u[idx]
            internal[idx]+=action
            tangent[idx,idx]+=stiffness
            spring+=float(u[idx]@action)/2
        total=float(np.sum(energy))+spring
        ends=(actions-factor*line)@self.T
        ends[:,:3]-=factor*self.line_force
        ends[:,6:9]-=factor*self.line_force
        return _State(u,R,extension,angle,triads,basic,axial,energy,spring,loads,internal,ends,
                      internal-factor*loads,(tangent+tangent.T)*.5,total-factor*work,work,derivatives)


def _norm(rows):
    return np.linalg.norm(rows,axis=-1)


class _ProjectedStep:
    """Lower bound for d² potential/dt² on one translational and spin update.

    Each end moves by t du and rotates by exp(t dw). The axial bound is
    exact per element. We use a bound on the third derivative of rotational
    energy for the remainder. Only the update direction is tested here.
    """
    def __init__(self,e,state,step,factor,curvature):
        self.curvature=curvature
        self.e=e
        local=step[e.dofs]
        base=state.u[e.dofs]
        r=self.r=e.initial+(base[:,6:9]-base[:,:3])
        d=self.d=local[:,6:9]-local[:,:3]
        self.start=_norm(r)
        self.rd=np.sum(r*d,axis=1)
        self.dd=np.sum(d*d,axis=1)
        self.near=np.maximum(-self.rd/np.where(self.dd>0.,self.dd,1.),0.)
        cross=np.cross(r,d)
        self.c=_norm(cross)
        j=e.frames
        if not len(j):
            return
        self.spin=local[j][:,[3,4,5,9,10,11]].reshape((-1,2,3))
        self.twist=np.cross(cross[j,None,:],self.spin)
        self.spin0=cross[j,None,:]/self.start[j,None,None]**2
        self.b0=_norm(state.relative.reshape((-1,2,3)))
        J,H,self.director=state.spin_derivatives
        v=local[j]@e.T.T
        g=np.einsum("nij,nj->ni",J,v)
        self.g2=_norm(np.einsum("nijk,nj,nk->ni",H,v,v))
        self.m0=_norm(state.basic)
        self.m1=_norm(np.einsum("nij,nj->ni",e.B,g))
        self.line=abs(factor)*float(_norm(e.qrot)@np.sum(_norm(self.spin)**3,axis=1))

    def positive(self,h):
        t=np.minimum(h,self.near)
        low=_norm(self.r+t[:,None]*self.d)
        if np.any(low<1.e-9):
            return False
        # k |d|² - EA |r x d|² / |r+t d|³. Compute the loss from t=0
        # without cancellation when the two lengths nearly coincide.
        r=self.start
        loss=-t*(2.*self.rd+t*self.dd)*(r*r+r*low+low*low)/((r+low)*(r*low)**3)
        lower=self.curvature-float(self.e.k@(self.e.L*self.c**2*loss))
        if lower<=0. or not len(self.e.frames):
            return lower>0.
        return self._turns(h,low,lower)

    def _turns(self,h,low,lower):
        j=self.e.frames
        # Transport the initial x axis with angular velocity w=(r x d)/l².
        # Supremum bounds for w, w', w'' from l >= low.
        l2=low[j,None]**2
        rate=np.maximum(abs(self.rd[j]),abs(self.rd[j]+h*self.dd[j]))[:,None]/l2
        w=self.c[j,None]/l2
        w1=2.*rate*w
        w2=(8.*rate**2+2.*self.dd[j,None]/l2)*w
        # Relative spin v_i of each end in that transported frame.
        v=_norm(self.spin-self.spin0)+h*w1
        cross=_norm(self.twist)/l2
        v1=cross+w1
        v2=(2.*rate+w)*cross+w2
        # The mean section z projected onto the transverse plane defines
        # an additional twist. Bound its derivatives by those of Im log z.
        a=np.mean(v,axis=1,keepdims=True)
        b=np.mean(v1+v*v,axis=1,keepdims=True)
        c=np.mean(v2+3.*v*v1+v**3,axis=1,keepdims=True)
        radius=self.director[:,None]-h*a
        if np.any(radius<1.e-8):
            return False
        twist=a/radius
        twist1=b/radius+twist**2
        twist2=c/radius+3.*twist*b/radius+2.*twist**3
        # Spin of an end relative to the actual chord triad, then bounds
        # on the first three derivatives of the relative rotation vector.
        spin=v+twist
        spin1=v1+twist1+twist*v
        spin2=v2+twist2+twist1*v+2.*twist*v1+twist**2*v
        inv=math.pi/(2.*math.sqrt(2.))
        b1=inv*spin
        if np.any(self.b0+h*b1>=math.pi/2.):
            return False
        b2=inv*(spin1+.5*b1**2)
        b3=_norm(inv*(spin2+1.5*b1*b2+b1**3/3.))
        # For bending energy, E''' = 3 (B b') . b'' + (B b) . b'''.
        # Taylor bounds about the known initial directional derivatives
        # avoid large penalties on near-rigid rotations.
        m1=self.m1+self.e.Bnorm*h*(self.g2+.5*h*b3)
        m=self.m0+h*m1
        third=float(3.*(m1@(self.g2+h*b3))+m@b3)+self.line
        return lower>h*third


def _scale(elements,state):
    s=elements.system
    free=s.free
    rotation=(free%6>=3)|(free>=6*len(s.nodes))
    span=float(max(np.ptp(np.array(list(s.nodes.values())),axis=0)))
    scale=max(1.,float(np.linalg.norm(state.loads[free]/np.where(rotation,span,1.))))
    return np.where(rotation,scale*span,scale)


def _positive(matrix,check=False):
    diagonal=matrix.diagonal()
    if np.any(diagonal<=0.):
        raise InstabilityError("An active tangent diagonal is not positive")
    scale=1./np.sqrt(diagonal)
    scaled=matrix*scale[:,None]*scale[None,:]
    np.linalg.cholesky(scaled)
    if check:
        values=np.linalg.eigvalsh(scaled)
        if values[0]<=1.e-12*values[-1]:
            raise InstabilityError("The scaled tangent is singular or poorly conditioned")
        return float(values[-1]/values[0])
    return scaled,scale


def _iterate(elements,config,step,factor,scale,tolerance,max_iterations):
    s=elements.system
    free=s.free
    ix=np.ix_(free,free)
    state=elements.state(*config,factor)
    cuts=0
    for it in range(max_iterations+1):
        force=-state.residual[free]
        error=float(np.linalg.norm(force/scale))
        if error<=tolerance:
            condition=_positive(state.tangent[ix],True)
            return state,error,condition,it,cuts
        if it==max_iterations:
            raise AnalysisError(f"No spatial convergence at increment {step} after {it} iterations")
        A,d=_positive(state.tangent[ix])
        dx=np.zeros_like(state.u)
        dx[free]=d*np.linalg.solve(A,d*force)
        # The Hessian is exact for the scalar energy along the spin update.
        # A line search controls both descent and the local rotation chart.
        descent=float(dx[free]@force)
        noise=128.*np.finfo(float).eps*max(1.,abs(state.potential),float(np.sum(state.energy)))
        rotation=dx.reshape((-1,3))[len(s.nodes)*2:]
        interval=_ProjectedStep(elements,state,dx,factor,descent)
        largest=float(np.max(np.linalg.norm(dx[:len(s.nodes)*6].reshape((-1,6))[:,3:],axis=1)))
        if len(rotation):
            largest=max(largest,float(np.max(np.linalg.norm(rotation,axis=1))))
        for cut in range(21):
            ratio=.5**cut
            if ratio*largest>1. or not interval.positive(ratio):
                continue
            try:
                candidate=elements.state(*elements.update(state,ratio*dx),factor)
                if candidate.potential>state.potential-1.e-4*ratio*descent+noise:
                    continue
                _positive(candidate.tangent[ix])
            except (RotationError,InstabilityError,np.linalg.LinAlgError):
                continue
            cuts+=cut
            state=candidate
            break
        else:
            raise InstabilityError(f"No positive tangent and energy decrease at spatial increment {step}")


def _balance(elements,state,factor):
    s=elements.system
    reactions={}
    start=s.nodes[min(s.nodes)]
    forces,moments=[],[]
    for key,i in s.indices.items():
        block=slice(i,i+6)
        movement=state.u[block]
        reaction=np.where(s.fixed[block],state.residual[block],0.)
        if key in s.springs:
            reaction-=s.springs[key]@movement
        if key in s.springs or np.any(s.fixed[block]):
            reactions[key]=reaction.tolist()
        arm=s.nodes[key]-start+movement[:3]
        for term in (factor*state.loads[block],reaction):
            forces.append(term[:3])
            moments.extend([term[3:],np.cross(arm,term[:3])])
    for i in s.releases.values():
        moments.append(factor*state.loads[i:i+3])
    # Pure couples have no net applied force. Include the force equivalent
    # of a couple over the original model span in the reference scale.
    span=float(max(np.ptp(np.array(list(s.nodes.values())),axis=0)))
    F,M=([math.fsum(values) for values in zip(*items)] for items in (forces,moments))
    scale=max(1.,math.fsum(math.hypot(*x) for x in forces),math.fsum(math.hypot(*x) for x in moments)/span)
    rf,rm=math.hypot(*F)/scale,math.hypot(*M)/(scale*span)
    return reactions,dict(origin_m=start.tolist(),sum_force_N=F,sum_moment_Nm=M,
                          reference_force_N=scale,reference_length_m=span,relative_force_residual=rf,relative_moment_residual=rm)


def _magnitudes(elements,state):
    strain=state.extension/elements.L
    rotations=np.linalg.norm(state.relative.reshape((-1,3)),axis=1)
    return float(np.max(abs(strain))),float(np.max(rotations,initial=0.))


def _report(elements,state,factor,index,quality,work,limits):
    s=elements.system
    error,condition,iterations,cuts=quality
    reactions,balance=_balance(elements,state,factor)
    force_limit=max(1.e-7,limits["tolerance"]*math.sqrt(len(s.free))*10.)
    if max(balance["relative_force_residual"],balance["relative_moment_residual"])>force_limit:
        raise AnalysisError("The spatial solution failed deformed equilibrium at increment "+str(index))
    stretch,rotation=_magnitudes(elements,state)
    if stretch>limits["max_axial_strain"]:
        raise AnalysisError(f"Axial strain exceeds the supplied limit at increment {index}")
    if rotation>limits["max_relative_rotation_rad"]:
        raise AnalysisError(f"Refine the mesh. Relative end rotation exceeds the supplied limit at increment {index}")
    members={}
    j=0
    for i,(key,e) in enumerate(s.elements.items()):
        record=dict(chord_extension_m=float(state.extension[i]),axial_strain=float(state.extension[i]/e.beam.length),
                    axial_N=float(state.axial[i]),strain_energy_J=float(state.energy[i]),
                    global_end_actions_N_Nm=state.ends[i].reshape((2,6)).tolist())
        if not e.beam.bar:
            record.update(current_axes_global=state.triads[j].tolist(),
                          relative_rotations_rad=state.relative[j].reshape((2,3)).tolist(),
                          basic_moments_Nm=state.basic[j].reshape((2,3)).tolist())
            j+=1
        members[key]=record
    polar={}
    single={}
    for uid,i in s.indices.items():
        if s.active[i+3]:
            polar[uid]=state.R[i//3+1].tolist()
            mask=s.fixed[i+3:i+6]
            if np.count_nonzero(mask)==2:
                k=int(np.argmin(mask))
                single[uid]=dict(axis="XYZ"[k],rotation_rad=float(state.u[i+3+k]))
    rotations={uid:state.R[i//3].tolist() for uid,i in s.releases.items()}
    energy=float(np.sum(state.energy))+state.spring
    return dict(increment=index,load_factor=factor,iterations=iterations,halvings=cuts,
                relative_residual=error,scaled_tangent_condition_number=condition,
                max_abs_axial_strain=stretch,max_relative_rotation_rad=rotation,
                strain_energy_J=energy,spring_energy_J=state.spring,
                potential_J=state.potential,unit_load_work_J=state.work,accumulated_work_J=work,
                work_difference_J=work-energy,displacements={k:state.u[i:i+3].tolist() for k,i in s.indices.items()},
                rotation_matrices=polar,single_axis_rotations=single,release_rotation_matrices=rotations,
                reactions=reactions,equilibrium=balance,members=members)


def _settings(increments,tolerance,max_iterations,max_axial_strain,max_relative_rotation_rad):
    if type(increments) is not int or not 1<=increments<=128:
        raise AnalysisError("Specify one to 128 load increments")
    if type(max_iterations) is not int or not 1<=max_iterations<=100:
        raise AnalysisError("Use one to 100 iterations per load increment")
    tol=_number(tolerance,"relative force tolerance",positive=True)
    strain=_number(max_axial_strain,"axial strain limit",positive=True)
    angle=_number(max_relative_rotation_rad,"local end rotation limit",positive=True)
    if not 1.e-12<=tol<=1.e-6:
        raise AnalysisError("Use a relative force tolerance between 1e-12 and 1e-6")
    if angle>=math.pi/2 or strain>=1.:
        raise AnalysisError("Use a relative rotation limit below pi/2 and a strain limit below one")
    return dict(tolerance=tol,max_axial_strain=strain,max_relative_rotation_rad=angle)


def _comparison(mechanical,last):
    report={}
    for uid,values in mechanical["displacements"].items():
        linear=values[:3]
        nonlinear=last["displacements"][uid]
        change=[x-y for x,y in zip(nonlinear,linear)]
        report[uid]=dict(linear_m=linear,nonlinear_m=nonlinear,difference_m=change,
                         change_m=math.hypot(*change))
    winner=max(report,key=lambda uid:report[uid]["change_m"])
    return dict(existing_nodes=report,largest_change_node=winner,largest_change_m=report[winner]["change_m"])


@numerical
def spatial_corotational(study,combination,basis_sha256,divisions,increments,
                         max_axial_strain,max_relative_rotation_rad,*,line_load_mode=None,
                         tolerance=1.e-8,max_iterations=40,refinement=None):
    """Follow one stable load-controlled path with objective element energy."""
    limits=_settings(increments,tolerance,max_iterations,max_axial_strain,max_relative_rotation_rad)
    basis,mechanical=_basis(study,combination)
    if basis["basis_sha256"]!=basis_sha256:
        raise AnalysisError("Stale corotational basis. Recheck mechanical case, material, loads and joints")
    levels,thresholds=_refinement(refinement,divisions,increments)
    previous=None
    previous_segments=None
    series=[]
    for n,count in levels:
        result=_path(basis,mechanical,n,count,limits,line_load_mode,max_iterations)
        if thresholds is None:
            return result
        if previous_segments==result["segments"] and series[-1]["increments"]==count:
            raise AnalysisError("The effective mesh and load steps both repeat the preceding comparison")
        previous_segments=result["segments"]
        step=result["steps"][-1]
        changes=None if previous is None else _changes(basis,previous,step)
        gap=max(abs(row["work_difference_J"]) for row in result["steps"])
        series.append(dict(divisions=n,increments=count,nodes=len(result["nodes"]),elements=len(step["members"]),
                           strain_energy_J=step["strain_energy_J"],max_work_gap_J=gap,changes=changes,
                           largest_change_from_linear_m=result["comparison_to_linear"]["largest_change_m"],
                           within_limits=changes is not None and gap<=thresholds["work_gap_J"]
                           and all(value<=thresholds[k] for k,value in changes.items())))
        previous=step
    accepted=all(s["within_limits"] for s in series[-2:])
    result["refinement"]=dict(absolute_tolerances=thresholds,series=series,
                              two_successive_changes_within_tolerance=accepted)
    if not accepted:
        result["warnings"].append("The last two comparisons do not both meet the supplied tolerances.")
    return result


def _path(basis,mechanical,divisions,increments,limits,line_load_mode,max_iterations):
    model,sources,segments=_model(basis,mechanical,divisions)
    e=_Elements(model)
    s=e.system
    if line_load_mode not in (None,"cubic_per_reference_length") or (line_load_mode is None and np.any(e.q)):
        raise AnalysisError("Choose cubic_per_reference_length for global dead line loads")
    if len(s.elements)*increments>15000 or len(s.free)**3*increments*max_iterations>1.5e11:
        raise AnalysisError("Reduce the spatial mesh, increment count or iteration limit")
    config=e.zero()
    reference=e.state(*config,0.)
    stiffness_error=float(np.max(abs(reference.tangent-s.K))/np.max(abs(s.K)))
    if stiffness_error>1.e-10:
        raise AnalysisError("The zero-state tangent does not reproduce elastic stiffness")
    scale=_scale(e,reference)
    last_work=accumulated=0.
    steps=[]
    for i in range(1,increments+1):
        factor=i/increments
        state,*quality=_iterate(e,config,i,factor,scale,limits["tolerance"],max_iterations)
        config=state.u,state.R
        accumulated+=(i-.5)/increments*(state.work-last_work)
        last_work=state.work
        steps.append(_report(e,state,factor,i,quality,accumulated,limits))
    geometry=s.layout()
    geometry.update(segments=segments,mechanical_segments=sources)
    return dict(basis=basis,**geometry,steps=steps,divisions=divisions,
                zero_state_stiffness_error=stiffness_error,line_load_mode=line_load_mode,limits=limits,
                comparison_to_linear=_comparison(mechanical,steps[-1]),
                warnings=[*basis["warnings"],
                          "Compare finer spatial meshes and load increments before interpreting the response.",
                          "Basic moments are energy conjugates to local rotations. Use global end actions for equilibrium."],
                solver="NumPy "+np.__version__+" / LAPACK",review_required=True,issue_allowed=False,
                scope="Spatial conservative corotational frame. Finite rigid rotation with linear elastic local strain. "
                      "Dead actions per reference length and fixed single-axis couples. Positive tangent branch only. "
                      "No follower loading, yielding, member failure, warping, contact or post-critical path tracking.")


def _refinement(spec,divisions,increments):
    if spec is None:
        return [(divisions,increments)],None
    _keys(spec,("coarser","absolute_tolerances"))
    _keys(spec["absolute_tolerances"],("translation_m","rotation_rad","force_N","moment_Nm","energy_J","work_gap_J"))
    thresholds={k:_number(v,"absolute tolerance "+k,positive=True)
                for k,v in spec["absolute_tolerances"].items()}
    if not isinstance(spec["coarser"],list) or not 2<=len(spec["coarser"])<=5:
        raise AnalysisError("Supply two to five coarser spatial models")
    levels=[]
    before=None
    for item in [*spec["coarser"],dict(divisions=divisions,increments=increments)]:
        _keys(item,("divisions","increments"))
        n=item["increments"]
        record=division_record(item["divisions"])
        if type(n) is not int or not 1<=n<=128:
            raise AnalysisError("Use one to 128 steps in every load path")
        if before is not None:
            if (before.keys()!=record.keys() or n<levels[-1][1] or
                    any(v<before[k] for k,v in record.items()) or record==before and n==levels[-1][1]):
                raise AnalysisError("Increase at least one division count or the number of load increments")
        levels.append((item["divisions"],n))
        before=record
    return levels,thresholds


def _angle(R,S):
    delta=np.array(R)@np.array(S).T
    cos=(float(np.trace(delta))-1.)*.5
    sin=float(np.linalg.norm(delta-delta.T))/math.sqrt(8.)
    return math.atan2(sin,cos)


def _changes(basis,previous,current):
    def diff(name,index,keys):
        return max(math.dist(previous[name][k][index],current[name][k][index]) for k in keys)
    rotations=[_angle(previous["rotation_matrices"][k],current["rotation_matrices"][k])
               for k in basis["nodes"] if k in current["rotation_matrices"]]
    return dict(translation_m=diff("displacements",slice(None),basis["nodes"]),
                rotation_rad=max(rotations,default=0.),
                force_N=diff("reactions",slice(3),current["reactions"]),
                moment_Nm=diff("reactions",slice(3,6),current["reactions"]),
                energy_J=abs(current["strain_energy_J"]-previous["strain_energy_J"]))
