"""Elastic plate bending with distributed bolt heads and unilateral contact."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import heapq
from itertools import combinations,product
import math

from .analysis import AnalysisError,InstabilityError,_number,_vector,np
from ._analysis_continuum import _material,_plate_kinematics
from ._analysis_end_plate import end_plate
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical
from ._analysis_plate_loads import bearing,applied
from ._analysis_plate_strip import PlateGrid


def _knee(data,application):
    _keys(application,("kind","source","bearing_diameter_m","joint","combination","tension_stiffness_N_m","action_factor",
                       "contact_stiffness_Pa_m","shear_model"))
    if application["kind"]!="weld_lines" or application["shear_model"]!="equal_bolt_stiffness":
        raise AnalysisError("Use weld_lines and equal_bolt_stiffness for a portal knee")
    uid=_label(application["joint"],"joint")
    case=_label(application["combination"],"combination")
    basis=data["basis"]
    if uid not in basis["joints"] or case not in basis["cases"]:
        raise AnalysisError("Select a solved portal knee and combination")
    joint=basis["joints"][uid]
    detail=basis["templates"][joint["detail_sha256"]]
    t,bolt=detail["plate"],detail["bolt"]
    if application["bearing_diameter_m"]>bolt["clear_diameter_m"]:
        raise AnalysisError("The bearing area exceeds the checked bolt clearance diameter")
    plate=dict(size_m=[t["width_m"],t["height_m"]],thickness_m=t["thickness_m"])
    contact=dict(source=application["source"],bounds_xy_m=joint["footprint_xy_m"],
                 assumption="rigid_unpreloaded_no_friction",stiffness_Pa_m=application["contact_stiffness_Pa_m"])
    bolts={uid+"-bolt-"+key:dict(source=application["source"],xy_m=xy,diameter_m=bolt["diameter_m"],
                                     hole_diameter_m=bolt["hole_m"],relative_stiffness=1.,
                                     tension_stiffness_N_m=application["tension_stiffness_N_m"])
           for key,xy in sorted(joint["hole_centres_xy_m"].items())}
    action=joint["cases"][case]["action"]
    lines={}
    for key,line in sorted(data["responses"][uid][case]["welds"].items()):
        lines[key]=dict(area_m2=line["area_m2"],ends=[dict(xyz_m=p["xyz_m"],traction_Pa=p["traction_Pa"])
                                                       for p in line["ends"]])
    return dict(plate=plate,contact=contact,bolts=bolts,action=action,lines=lines,
                detail_sha256=joint["detail_sha256"],weld_basis_sha256=basis["basis_sha256"],
                warnings=[*data["warnings"],"The gross plate model omits local stiffener and column bending."])


@numerical
def flexible_plate_basis(study,application):
    """Bind the selected source and load spread before setting the analysis grid."""
    from .analysis_studies import run_study
    _keys(study,("operation","revision","source","input"))
    if study["operation"] not in ("end_plate","portal_knee_welds","warehouse_base_plates"):
        raise AnalysisError("Select a rigid end plate, a solved weld group or a warehouse column base")
    if not isinstance(application,dict):
        raise AnalysisError("Supply the loading and bearing assumptions")
    _label(application.get("source"),"application source")
    radius=_number(application.get("bearing_diameter_m"),"bearing diameter",positive=True)/2.
    factor=_number(application.get("action_factor"),"action factor",positive=True)
    data=run_study(study)["result"]
    return _from_result(study,application,data,radius,factor)


def _from_result(study,application,data,radius,factor):
    if study["operation"]=="end_plate":
        _keys(application,("kind","source","bounds_xy_m","bearing_diameter_m","action_factor"))
        if application["kind"]!="normal_patch":
            raise AnalysisError("Choose a normal_patch for the independent end plate")
        spec=study["input"]
        width,height=spec["plate"]["size_m"]
        x1,y1,x2,y2=_vector(application["bounds_xy_m"],4,"patch bounds")
        if not (-width/2<=x1<x2<=width/2 and -height/2<=y1<y2<=height/2):
            raise AnalysisError("Specify a positive area load patch within the plate")
        info=dict(plate=spec["plate"],contact=spec["contact"],bolts=spec["bolts"],action=spec["action"],
                  warnings=["The affine patch transfers only normal force and overturning moments. "
                                       "The supplied in-plane actions use the original shear group."])
    elif study["operation"]=="warehouse_base_plates":
        from ._analysis_column_loads import column_source
        info=column_source(study,data,application)
    else:
        info=_knee(data,application)
    info["unscaled_action"]=info.pop("action")
    action=deepcopy(info["unscaled_action"])
    for name in ("force_N","moment_Nm"):
        action[name]=[factor*v for v in action[name]]
    for line in info.get("lines",{}).values():
        for point in line["ends"]:
            point["traction_Pa"]=[factor*v for v in point["traction_Pa"]]
    if factor!=1.:
        info["warnings"].append(f"Trial load multiplier {factor:.8g} applies to all forces and moments.")
    info["action"]=action
    info["rigid"]=end_plate(info["plate"],info["bolts"],info["contact"],action)
    width,height=info["plate"]["size_m"]
    fasteners=info["bolts"]
    if len(fasteners)>24:
        raise AnalysisError("Use up to 24 bearing rings in one plate")
    for key,item in fasteners.items():
        x,y=item["xy_m"]
        if 2.*radius<=item["hole_diameter_m"] or radius>min(width/2-abs(x),height/2-abs(y)):
            raise AnalysisError("Place an annular bearing region around each hole inside the plate at "+key)
    for a,b in combinations(fasteners.values(),2):
        if math.dist(a["xy_m"],b["xy_m"])<2.*radius:
            raise AnalysisError("Bearing rings must not overlap")
    info.update(operation=study["operation"],revision=study["revision"],study_sha256=fingerprint(study),
                application=application,issue_allowed=False,review_required=True)
    info["basis_sha256"]=fingerprint(dict(schema="flexible-plate-basis-v1",**info))
    return deepcopy(info)


def _settings(material,limits):
    _keys(material,("source","model","elastic_modulus","poisson","shear_factor"))
    _label(material["source"],"plate material source")
    if material["model"]!="gross_mindlin_unpreloaded_no_friction":
        raise AnalysisError("Confirm gross_mindlin_unpreloaded_no_friction for the plate")
    E,nu=_material(material["elastic_modulus"],material["poisson"])
    factor=_number(material["shear_factor"],"shear factor",positive=True)
    if factor>1.:
        raise AnalysisError("The shear factor must be at most one")
    _keys(limits,("source","max_director_tilt_rad","max_w_thickness_ratio"))
    _label(limits["source"],"plate motion limits")
    for key in ("max_director_tilt_rad","max_w_thickness_ratio"):
        if _number(limits[key],key,positive=True)>=1.:
            raise AnalysisError("Set both motion limits below one")
    return E,nu,factor


@dataclass
class _State:
    motion:object
    compression:object
    separation:object
    tension:object
    pressure:object
    residual:object
    error:float
    energy:float
    plate:float
    bolts:float
    contact:float
    work:float
    potential:float
    face:object


class _Plate:
    def __init__(self,basis,settings,cells,contact_order=4,contact_boundary=None):
        self.basis=basis
        self.grid=g=PlateGrid(basis["plate"]["size_m"],cells)
        self.h=h=basis["plate"]["thickness_m"]
        E,nu,factor=settings
        self.D=E/(1.-nu**2)*np.array([[1.,nu,0.],[nu,1.,0.],[0.,0.,.5*(1.-nu)]])
        self.G=factor*h*E/(2.*(1.+nu))
        self.K=np.zeros((12,12))
        self.samples=[]
        a=1./math.sqrt(3.)
        for xi,eta in product((-a,a),repeat=2):
            bend,_,shear=_plate_kinematics(xi,eta,g.dx,g.dy,3)
            self.K+=(h**3/12.*(bend.T@self.D@bend)+self.G*(shear.T@shear))*g.dx*g.dy/4.
            self.samples.append((xi,eta,bend,shear))
        self.face,self.W,self.q=bearing(g,basis,contact_order)
        self.boundary=None
        if contact_boundary is not None:
            from ._analysis_plate_boundary import Boundary
            self.boundary=Boundary(g,basis,self.face,contact_boundary)
        self.load,self.action=applied(g,basis,self.W)
        self.k=basis["contact"]["stiffness_Pa_m"]
        self.keys=sorted(basis["bolts"])
        self.stiffness=np.array([basis["bolts"][key]["tension_stiffness_N_m"] for key in self.keys])
        self.U=np.zeros((g.count*3,len(self.keys)))
        self.U[::3]=self.W.T*np.sqrt(self.stiffness)
        self.scale=np.tile([1.,max(g.size),max(g.size)],g.count)
        self.scale*=max(1.,float(np.linalg.norm(self.load/self.scale)))

    def evaluate(self,u):
        g=self.grid
        element=u[g.dofs]
        local=element@self.K
        residual=-self.load.copy()
        np.add.at(residual,g.dofs,local)
        normal=u[::3]
        face=self.face if self.boundary is None else self.boundary.region(normal)[0]
        displacement=face.values(normal)
        compression=np.maximum(-displacement,0.)
        pressure=self.k*compression
        separation=self.W@normal
        tension=self.stiffness*np.maximum(separation,0.)
        residual[::3]+=self.W.T@tension-face.nodal(pressure)
        error=float(np.linalg.norm(residual/self.scale))
        bending=.5*float(np.sum(local*element))
        bolts=.5*float(np.dot(tension,separation))
        contact=.5*float(np.dot(pressure*compression,face.weights))
        work=.5*float(u@self.load)
        energy=bending+bolts+contact
        return _State(u,compression,separation,tension,pressure,residual,error,
                      energy,bending,bolts,contact,work,energy-2.*work,face)

    def tangent(self,state,load,certify=False):
        if state is None:
            support=np.ones(len(self.face.weights))
            springs=self.U
        else:
            support=state.compression>0.
            springs=self.U[:,state.separation>0.]
        active=self.face if state is None else state.face
        contact=active.contact(support,self.k,len(self.grid.nodes))
        return self.grid.solve(self.K,contact,load,springs,certify)

    def _step(self,state,move,derivative):
        """Evaluate the potential increment directly near stationarity.

        For a unilateral square the remainder after subtracting its tangent
        is nonnegative. Evaluate it per branch, avoiding subtraction of two
        nearly equal total energies on a fine grid.
        """
        def remainder(start,change):
            end=start+change
            return np.where(start>0.,np.where(end>0.,change**2,-start*(end+change)),
                            np.maximum(0.,end)**2)

        local=move[self.grid.dofs]
        plate=float(np.sum((local@self.K)*local))
        if self.boundary is not None:
            # Recompute the switched region on every trial move. Subtract only
            # the small contact energies, never two global strain energy totals.
            fp=float((state.face.weights*state.pressure)@state.face.values(move[::3]))
            dbolt=self.W@move[::3]
            for cut in range(30):
                step=.5**cut
                trial=self.evaluate(state.motion+step*move)
                bolt=float(self.stiffness@remainder(state.separation,step*dbolt))
                change=trial.contact-state.contact+step*fp
                eps=2.e-12*(trial.contact+state.contact)
                if change < -eps:
                    raise AnalysisError("The integrated plate contact energy lost convexity")
                increase=.5*(step**2*plate+bolt)+max(0.,change)
                if increase<=-(1.-1.e-4)*step*derivative+eps:
                    return trial,cut
            raise AnalysisError("The contact boundary iteration failed to reduce the plate potential")
        compression=-self.face.values(state.motion[::3])
        dface=-self.face.values(move[::3])
        dbolt=self.W@move[::3]
        for cut in range(30):
            step=.5**cut
            foundation=self.k*float(self.face.weights@remainder(compression,step*dface))
            fasteners=float(self.stiffness@remainder(state.separation,step*dbolt))
            if .5*(step**2*plate+foundation+fasteners)<=-(1.-1.e-4)*step*derivative:
                return self.evaluate(state.motion+step*move),cut
        raise AnalysisError("Plate contact failed to reduce the potential")

    def solve(self,tolerance,iterations):
        # The first step uses every spring. Only compressive integration
        # points and tensile annuli remain in the physical tangent.
        original=self.evaluate(np.zeros_like(self.load))
        if not np.any(self.load):
            return original,dict(method="Zero transverse load. Tangent not assessed."),[],0
        current=original
        history=[]
        fallback=0
        for i in range(iterations+1):
            if current.error<=tolerance:
                u,record=self.tangent(current,self.load,True)
                checked=self.evaluate(u)
                if checked.error<=tolerance:
                    return checked,record,history,fallback
            if i==iterations:
                break
            used_all=False
            try:
                target,_=self.tangent(current if i else None,self.load)
                move=target-current.motion
                if float(move@current.residual)>=0.:
                    raise InstabilityError("The contact tangent is not a descent direction")
            except (InstabilityError,np.linalg.LinAlgError):
                if i==0:
                    raise
                move,_=self.tangent(None,-current.residual)
                used_all=True
                fallback+=1
            derivative=float(move@current.residual)
            if derivative>=0.:
                raise AnalysisError("No descent direction in the flexible plate solve")
            current,cut=self._step(current,move,derivative)
            history.append(dict(iteration=i+1,relative_residual=current.error,
                                pressure_points=int(np.count_nonzero(current.pressure)),
                                bolts_in_tension=int(np.count_nonzero(current.tension)),
                                strain_energy_J=current.energy,potential_J=current.potential,
                                halvings=cut,all_spring_fallback=used_all))
        raise AnalysisError("The flexible plate failed to converge within the supplied iteration limit")


def _edge_pressure(g,nodal,holes,best,point,upper):
    """Bracket maxima on bore edges in the Q4 pressure field.

    Each bore lies inside the support and the circles are disjoint. Cut its
    circumference at each grid line. On each arc the signed pressure is
    a + b cos(t) + c sin(t) + d cos(t) sin(t). The second derivative has
    magnitude <= |b| + |c| + 2 |d|. An endpoint chord plus M dt² / 8
    therefore bounds the arc. A bounded search preserves an interval even
    if the subdivision budget runs out.
    """
    queue=[]
    serial=0
    def sample(profile,t):
        nonlocal best,point
        x,y,r,base,b,c,d=profile
        u,v=math.cos(t),math.sin(t)
        pressure=base+u*b+v*c+d*u*v
        if pressure>best:
            best=pressure
            point=[x+r*u,y+r*v]
        return pressure

    def add(profile,l,h,p,q):
        nonlocal serial
        _,_,_,base,b,c,d=profile
        pad=128.*math.ulp(max(1.,abs(base),abs(b),abs(c),abs(d)))
        bound=max(p,q)+(abs(b)+abs(c)+2.*abs(d))*(h-l)**2/8.+pad
        if bound>best:
            serial+=1
            heapq.heappush(queue,(-bound,serial,profile,l,h,p,q))

    for x,y,r in holes:
        angles={0.,math.pi/2.,math.pi,3.*math.pi/2.,2.*math.pi}
        for u in (g.x-x)/r:
            if abs(u)<1.:
                t=math.acos(u)
                angles.update((t,2.*math.pi-t))
        for v in (g.y-y)/r:
            if abs(v)<1.:
                t=math.asin(v)
                angles.update((t%(2.*math.pi),math.pi-t))
        angles=sorted(angles)
        for l,h in zip(angles,angles[1:]):
            m=(l+h)/2.
            i=int(np.clip(np.searchsorted(g.x,x+r*math.cos(m))-1,0,g.nx-1))
            j=int(np.clip(np.searchsorted(g.y,y+r*math.sin(m))-1,0,g.ny-1))
            a,b,c,d=map(float,nodal[g.nodes[i+g.nx*j]])
            cross=a-b+c-d
            u,v=float((x-g.x[i])/g.dx),float((y-g.y[j])/g.dy)
            profile=(x,y,r,a+u*(b-a)+v*(d-a)+u*v*cross,
                     r/g.dx*(b-a+v*cross),r/g.dy*(d-a+u*cross),
                     cross*r**2/(g.dx*g.dy))
            add(profile,l,h,sample(profile,l),sample(profile,h))
    steps=0
    while queue and -queue[0][0]>best+max(.0001,best*1.e-10) and steps<16000:
        _,_,profile,l,h,p,q=heapq.heappop(queue)
        mid=(l+h)/2.
        value=sample(profile,mid)
        add(profile,l,mid,p,value)
        add(profile,mid,h,value,q)
        steps+=1
    bound=max(best,min(upper,-queue[0][0])) if queue else best
    return best,point,bound,steps


def _pressure(model,state):
    """Bound the pressure on the numerical field, including clipped cell corners.

    Each clipped rectangle has a bilinear displacement. The four corners
    bound it on the complete rectangle. Removing bores can only reduce the
    maximum. Retain admissible corners and contact samples as a lower bound.
    """
    g=model.grid
    basis=model.basis
    x1,y1,x2,y2=basis["contact"]["bounds_xy_m"]
    lo,hi=(g.points[g.nodes[:,i]] for i in (0,2))
    lower=np.maximum(lo,[x1,y1])
    upper=np.minimum(hi,[x2,y2])
    present=np.all(upper>lower,axis=1)
    w=state.motion[::3][g.nodes]
    j=int(np.argmax(state.pressure))
    point=state.face.xy[j].tolist()
    sampled=best=float(state.pressure[j])
    bound=sampled
    for i,k in product((lower,upper),repeat=2):
        x,y=i[:,0],k[:,1]
        u,v=(x-lo[:,0])/g.dx,(y-lo[:,1])/g.dy
        normal=(1.-u)*((1.-v)*w[:,0]+v*w[:,3])+u*((1.-v)*w[:,1]+v*w[:,2])
        pressure=np.where(present,np.maximum(0.,-model.k*normal),0.)
        bound=max(bound,float(np.max(pressure)))
        for bolt in basis["bolts"].values():
            a,b=bolt["xy_m"]
            radius=bolt["hole_diameter_m"]/2.
            pressure[(x-a)**2+(y-b)**2<radius**2]=0.
        j=int(np.argmax(pressure))
        if pressure[j]>best:
            best,point=float(pressure[j]),[float(x[j]),float(y[j])]
    raw_bound=bound
    steps=0
    if bound>best:
        holes=[(*v["xy_m"],v["hole_diameter_m"]/2.) for v in basis["bolts"].values()]
        best,point,bound,steps=_edge_pressure(g,-model.k*state.motion[::3],holes,best,point,bound)
    return dict(sampled_peak_Pa=sampled,pressure_lower_Pa=best,pressure_upper_Pa=bound,
                uncut_corner_bound_Pa=raw_bound,bore_edge_subdivisions=steps,
                lower_point_xy_m=point if best else None,pressure_gap_Pa=bound-best)


def _bending(model,u):
    """Gross plate values. The face stresses are opposite through the thickness."""
    g=model.grid
    local=u[g.dofs]
    n=len(local)
    peak=np.zeros(n)
    places=np.zeros(n,dtype=int)
    for corner,(xi,eta) in enumerate(((-1.,-1.),(1.,-1.),(1.,1.),(-1.,1.))):
        B,_,_=_plate_kinematics(xi,eta,g.dx,g.dy,3)
        stress=(local@B.T)@model.D*(model.h/2.)
        x,y,xy=stress.T
        vm=np.sqrt(x*x+y*y-x*y+3.*xy*xy)
        places[vm>peak]=corner
        peak=np.maximum(peak,vm)
    B,_,S=_plate_kinematics(0.,0.,g.dx,g.dy,3)
    moment=(local@B.T)@model.D*(model.h**3/12.)
    shear=(local@S.T)*model.G
    # Reintegrate bending and transverse shear energies independently.
    bending=distortion=0.
    for _,_,B,S in model.samples:
        strain=local@B.T
        bending+=float(np.sum((strain@model.D)*strain))
        distortion+=float(np.sum((local@S.T)**2))
    bending*=model.h**3*g.dx*g.dy/96.
    distortion*=model.G*g.dx*g.dy/8.
    j=int(np.argmax(peak))
    return dict(peak_bending_Pa=float(peak[j]),peak_cell=j,
                peak_xy_m=g.points[g.nodes[j,places[j]]].tolist(),
                bending_energy_J=bending,shear_energy_J=distortion),dict(
                    bending_face_von_mises_Pa=peak,centre_moments_Nm_m=moment,centre_shear_N_m=shear)


def _normal(model,state):
    basis=model.basis
    face=state.face
    R=basis["rigid"]
    px=state.pressure*face.weights
    compression=float(np.sum(px))
    centre=px@face.xy
    # Components on the support. Bolt tension is positive and compression
    # at the face is negative in this convention.
    terms=[np.array([0.,0.,-compression,-centre[1],centre[0],0.])]
    bolts={}
    for key,T,separation in zip(model.keys,state.tension,state.separation):
        item=R["bolts"][key]
        x,y=item["xy_m"]
        fx,fy=item["shear_xy_N"]
        terms.append(np.array([fx,fy,T,y*T,-x*T,x*fy-y*fx]))
        area=math.pi*(basis["application"]["bearing_diameter_m"]**2-item["hole_diameter_m"]**2)/4.
        ref=item["tension_N"]
        bolts[key]=dict(xy_m=[x,y],tension_N=float(T),mean_separation_m=float(separation),
                        annulus_area_m2=area,mean_head_pressure_Pa=float(T/area),
                        rigid_shear_xy_N=[fx,fy],rigid_tension_N=ref,change_N=float(T-ref),
                        multiplier=float(T/ref) if ref>0. else None)
    target=np.array([*basis["action"]["force_N"],*basis["action"]["moment_Nm"]])
    residual=np.sum(terms,axis=0)-target
    relative=float(np.max(abs(residual)/np.maximum(1.,np.sum(abs(np.array(terms)),axis=0))))
    if relative>1.e-7:
        raise AnalysisError("The flexible plate failed the six-component equilibrium check")
    pressure=_pressure(model,state)
    pressure.update(compression_N=compression,
                    contact_area_m2=float(face.weights@(state.pressure>0.)),
                    centre_xy_m=(centre/compression).tolist() if compression>0. else None,
                    rigid_compression_N=R["normal"]["compression_N"],
                    rigid_max_pressure_Pa=R["normal"]["max_pressure_Pa"])
    return bolts,pressure,dict(residual_N_Nm=residual.tolist(),relative_residual=relative)


def _recover(model,state,record,history,fallback,limits,save):
    g=model.grid
    motion=state.motion.reshape((-1,3))
    w=motion[:,0]
    index=int(np.argmax(abs(w)))
    tilt=np.linalg.norm(motion[:,1:],axis=1)
    j=int(np.argmax(tilt))
    ratio=float(abs(w[index])/model.h)
    if ratio>limits["max_w_thickness_ratio"]:
        raise AnalysisError(f"Peak displacement divided by thickness {ratio:.8g} exceeds the supplied "
                            f"limit on grid {g.nx} by {g.ny}. Review plate kinematics")
    if tilt[j]>limits["max_director_tilt_rad"]:
        raise AnalysisError(f"Director tilt {tilt[j]:.8g} rad exceeds the supplied limit on grid {g.nx} by {g.ny}")
    response=dict(peak_abs_w_m=float(abs(w[index])),signed_w_m=float(w[index]),xy_m=g.points[index].tolist(),
                  peak_w_thickness_ratio=ratio,peak_director_tilt_rad=float(tilt[j]),
                  tilt_xy_m=g.points[j].tolist())
    bolts,pressure,equilibrium=_normal(model,state)
    bending,fields=_bending(model,state.motion)
    stored=bending["bending_energy_J"]+bending["shear_energy_J"]+state.bolts+state.contact
    error=max(abs(state.energy-stored),abs(state.work-stored))/max(stored,1.e-15)
    if error>1.e-7 or min(state.energy,stored)<0.:
        raise AnalysisError("The flexible plate failed its elastic work check")
    key=max(model.keys,key=lambda k:bolts[k]["tension_N"])
    result=dict(cells=[g.nx,g.ny],response=response,bolts=bolts,
                peak_bolt=key,peak_bolt_tension_N=bolts[key]["tension_N"],
                total_bolt_tension_N=float(np.sum(state.tension)),contact=pressure,plate=bending,
                strain_energy_J=stored,bolt_energy_J=state.bolts,contact_energy_J=state.contact,
                half_applied_work_J=state.work,relative_energy_error=error,equilibrium=equilibrium,
                relative_residual=state.error,solver=record,history=history,all_spring_fallbacks=fallback,
                quadrature=model.q,load_projection=model.action)
    if model.boundary is not None:
        result["contact_boundary"]=model.boundary.audit(state)
    if save:
        face=state.face
        scale=1./(g.dx*g.dy)
        fields.update(mean_pressure_Pa=np.bincount(face.cells,face.weights*state.pressure,
                                                  minlength=len(g.nodes))*scale,
                      contact_fraction=np.bincount(face.cells,face.weights*(state.pressure>0.),
                                                   minlength=len(g.nodes))*scale,
                      mean_w_m=np.mean(w[g.nodes],axis=1))
        result["mesh"]=dict(points_xy_m=g.points.tolist(),motion_m_rad_rad=motion.tolist(),
                            elements=g.nodes.tolist(),fields={k:v.tolist() for k,v in fields.items()})
    return result


def _change(a,b):
    return dict(peak_abs_w_m=abs(a["response"]["peak_abs_w_m"]-b["response"]["peak_abs_w_m"]),
                max_bolt_change_N=max(abs(a["bolts"][k]["tension_N"]-b["bolts"][k]["tension_N"]) for k in a["bolts"]),
                pressure_upper_Pa=abs(a["contact"]["pressure_upper_Pa"]-b["contact"]["pressure_upper_Pa"]),
                contact_area_m2=abs(a["contact"]["contact_area_m2"]-b["contact"]["contact_area_m2"]),
                strain_energy_J=abs(a["strain_energy_J"]-b["strain_energy_J"]),
                peak_bending_Pa=abs(a["plate"]["peak_bending_Pa"]-b["plate"]["peak_bending_Pa"]))


def _grids(refinement,cells):
    if refinement is None:
        return [cells],None
    _keys(refinement,("coarser","absolute_tolerances"))
    _keys(refinement["absolute_tolerances"],("peak_abs_w_m","max_bolt_change_N","pressure_upper_Pa",
          "contact_area_m2","strain_energy_J","peak_bending_Pa"))
    limits={k:_number(v,"absolute tolerance "+k,positive=True) for k,v in refinement["absolute_tolerances"].items()}
    sets=refinement["coarser"]
    if not isinstance(sets,list) or not 2<=len(sets)<=5:
        raise AnalysisError("Supply two to five coarser plate grids")
    levels=[*sets,cells]
    old=None
    total=0
    for level in levels:
        if (not isinstance(level,(list,tuple)) or len(level)!=2 or any(type(n) is not int or n<2 for n in level)
                or old and any(x<=y for x,y in zip(level,old))):
            raise AnalysisError("Increase both integer plate cell counts on each grid")
        total+=math.prod(level)
        old=level
    if total>24000:
        raise AnalysisError("Reduce the total number of plate cells across grids")
    return levels,limits


@numerical
def flexible_plate(study,application,basis_sha256,material,cells,motion_limits,*,
                   tolerance=1.e-8,max_iterations=48,refinement=None,contact_order=4,contact_boundary=None):
    """Gross elastic bending comparison. No through-hole stress or prying resistance."""
    options=dict(tolerance=tolerance,max_iterations=max_iterations,refinement=refinement,
                 contact_order=contact_order,contact_boundary=contact_boundary)
    controls=_controls(material,cells,motion_limits,**options)
    basis=flexible_plate_basis(study,application)
    if basis["basis_sha256"]!=basis_sha256:
        raise AnalysisError("Stale plate basis. Inspect the force, plate, support and bearing geometry")
    return _plate_trials(basis,material,motion_limits,controls,True)


def _controls(material,cells,motion_limits,*,tolerance=1.e-8,max_iterations=48,refinement=None,
              contact_order=4,contact_boundary=None):
    settings=_settings(material,motion_limits)
    if type(contact_order) is not int or not 2<=contact_order<=6:
        raise AnalysisError("Use a contact quadrature order from two to six")
    tol=_number(tolerance,"relative tolerance",positive=True)
    if not 1.e-11<=tol<=1.e-6 or type(max_iterations) is not int or not 1<=max_iterations<=100:
        raise AnalysisError("Specify a residual tolerance from 1e-11 to 1e-6 and 1 to 100 iterations")
    if contact_boundary is not None:
        from ._analysis_plate_boundary import check_curve
        check_curve(contact_boundary)
    grids,thresholds=_grids(refinement,cells)
    return settings,tol,max_iterations,grids,thresholds,contact_order,contact_boundary


def _plate_trials(basis,material,motion_limits,controls,save_mesh):
    settings,tol,max_iterations,grids,thresholds,contact_order,contact_boundary=controls
    previous=None
    series=[]
    for i,grid in enumerate(grids):
        model=_Plate(basis,settings,grid,contact_order,contact_boundary)
        result=_recover(model,*model.solve(tol,max_iterations),motion_limits,save_mesh and i+1==len(grids))
        changes=None if previous is None else _change(previous,result)
        series.append(dict(cells=result["cells"],coordinates=3*model.grid.count,iterations=len(result["history"]),
                           peak_bolt_tension_N=result["peak_bolt_tension_N"],
                           peak_abs_w_m=result["response"]["peak_abs_w_m"],
                           pressure_upper_Pa=result["contact"]["pressure_upper_Pa"],
                           contact_area_m2=result["contact"]["contact_area_m2"],
                           strain_energy_J=result["strain_energy_J"],
                           peak_bending_Pa=result["plate"]["peak_bending_Pa"],changes=changes,
                           within_limits=changes is not None and all(v<=thresholds[k] for k,v in changes.items())))
        if contact_boundary is not None:
            series[-1]["contact_boundary"]=result["contact_boundary"]
        previous=result
    passed=bool(thresholds and all(row["within_limits"] for row in series[-2:]))
    warnings=[*basis["warnings"],"Gross plate bending. The contact surface excludes holes. The plate stiffness does not.",
              "Check local strength, fit, washer contact and the support flexibility independently."]
    if thresholds and not passed:
        warnings.append("The last two plate comparisons do not both meet the supplied tolerances.")
    elif not thresholds:
        warnings.append("No finer or coarser plate comparison was requested.")
    result.update(basis=basis,material=deepcopy(material),motion_limits=deepcopy(motion_limits),warnings=warnings,
                  refinement=dict(series=series,absolute_tolerances=thresholds,
                                  two_successive_changes_within_tolerance=passed),
                  review_required=True,issue_allowed=False,
                  scope="Gross rectangular elastic plate. Positive opening stretches annular bolt springs. "
                        "Compression-only local support. Independent rigid shear group. No material nonlinearity, "
                        "pretension, local hole stiffness, stiffener restraint, column bending, slip or resistance check.")
    return result


def plate_csv(request,report):
    """Comparison by bolt. The input digest includes the load multiplier."""
    import csv
    from io import StringIO
    from ._ifc_civil import csv_label
    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale flexible plate export")
    result=report["result"]
    app=result["basis"]["application"]
    stream=StringIO(newline="")
    rows=csv.writer(stream,lineterminator="\n")
    fields=("mean_separation_m","annulus_area_m2","mean_head_pressure_Pa","tension_N","rigid_tension_N",
            "change_N","multiplier")
    rows.writerow(["input_sha256","joint","combination","action_factor","cells_x","cells_y","bolt",
                   "x_m","y_m","rigid_shear_x_N","rigid_shear_y_N",*fields,
                   "two_successive_changes_within_tolerance","issue_allowed"])
    for key,bolt in sorted(result["bolts"].items()):
        rows.writerow([report["input_sha256"],csv_label(app.get("joint",result["basis"].get("plate_id","plate"))),
                       csv_label(app.get("combination","static")),app["action_factor"],*result["cells"],
                       csv_label(key),*bolt["xy_m"],*bolt["rigid_shear_xy_N"],*(bolt[k] for k in fields),
                       int(result["refinement"]["two_successive_changes_within_tolerance"]),0])
    return stream.getvalue().encode("utf-8")
