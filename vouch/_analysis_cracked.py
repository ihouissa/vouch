"""Elastic strain compatibility with compression-only concrete.

The rectangular host and circular reinforcing bars share a linear axial
strain field. Integrate concrete on the compression side of the neutral line.
Explicitly subtract each embedded disk segment before adding the full
steel strain energy. No tensile concrete or steel yield law is inferred.
"""
from __future__ import annotations

import math

from .analysis import AnalysisError,_number,np
from ._analysis_curvature import _disk
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical
from ._analysis_sections import _properties,section_analysis


def _settings(settings):
    _keys(settings,("source","matrix","law","relative_tolerance","max_iterations","strain_bound"))
    _label(settings["source"],"section comparison source")
    _label(settings["matrix"],"concrete host")
    if settings["law"]!="elastic_no_tension":
        raise AnalysisError("Declare elastic_no_tension concrete for this section comparison")
    _number(settings["strain_bound"],"explicit absolute strain bound",positive=True)
    tolerance=_number(settings["relative_tolerance"],"section tolerance")
    iterations=settings["max_iterations"]
    if not 1.e-12<=tolerance<=1.e-5 or type(iterations) is not int or not 1<=iterations<=100:
        raise AnalysisError("Use a section tolerance from 1e-12 to 1e-5 and one to 100 updates")


def _clip(v,q):
    """Clip the rectangle in scaled coordinates to q dot [1,x,y] <= 0."""
    values=v@q
    if max(values)<=0.:
        return v
    if min(values)>=0.:
        return v[:0]
    result=[]
    for j,b in enumerate(values):
        a=values[j-1]
        if (a<0.<b) or (b<0.<a):
            result.append(v[j-1]+(v[j]-v[j-1])*(a/(a-b)))
        if b<=0.:
            result.append(v[j])
    return np.array(result)


def _integrate(v,scale):
    """Integral of [1,x,y] [1,x,y]^T over a convex polygon by triangles."""
    total=np.zeros((3,3))
    for j in range(1,len(v)-1):
        points=v[[0,j,j+1]]
        a,b=points[1:]-points[0]
        area=abs(a[1]*b[2]-a[2]*b[1])*(scale/2.)
        s=points.sum(axis=0)
        total+=area/12.*(points.T@points+np.outer(s,s))
    return total


class Concrete:
    def __init__(self,materials,parts,matrix):
        shapes,self.props=_properties(materials,parts)
        if matrix not in shapes or shapes[matrix]["circle"] or len(shapes)<2:
            raise AnalysisError("Use one concrete rectangle with embedded round bars")
        host=shapes[matrix]
        if materials[host["material"]]["class"]!="concrete":
            raise AnalysisError("The selected rectangle must have material class concrete")
        self.matrix=matrix
        self.E=materials[host["material"]]["elastic_modulus"]
        y0,z0=self.props["elastic_centroid_yz_m"]
        # The scaled curvature coordinates have the same units as strain.
        H,W=2.*host["hz"],2.*host["hy"]
        self.scales=np.array([1.,H,W])
        self.area=H*W
        self.origin=np.array([y0,z0])
        self.B=np.array([[0.,0.],[0.,1./H],[-1./W,0.]])
        self.vertices=np.array([[1.,(host["z"]+z-z0)/H,-(host["y"]+y-y0)/W]
                                for y,z in ((-W/2.,-H/2.),(W/2.,-H/2.),(W/2.,H/2.),(-W/2.,H/2.))])
        self.host=_integrate(self.vertices,self.area)
        self.ids=[]
        centres=[]
        radii=[]
        moduli=[]
        for uid,row in shapes.items():
            if uid==matrix:
                continue
            if (not row["circle"] or row["host"]!=matrix or row["material"] is None
                    or materials[row["material"]]["class"]!="steel"):
                raise AnalysisError("All inserts must be round steel bars inside the concrete host")
            self.ids.append(uid)
            centres.append([1.,(row["z"]-z0)/H,-(row["y"]-y0)/W])
            radii.append(row["hy"])
            moduli.append(materials[row["material"]]["elastic_modulus"])
        self.v=np.array(centres)
        self.r=np.array(radii)
        self.Es=np.array(moduli)
        self.disk=(math.pi*self.r**2)[:,None,None]*(self.v[:,:,None]*self.v[:,None,:]+
                    (self.r**2/4.)[:,None,None]*(self.B@self.B.T))
        self.steel=(self.Es[:,None,None]*self.disk).sum(axis=0)
        self.net=self.host-self.disk.sum(axis=0)
        self.elastic=self.E*self.net+self.steel
        if np.linalg.cond(self.steel)>1.e13 or np.linalg.cond(self.elastic)>1.e13:
            raise AnalysisError("The scaled section is too poorly conditioned for a strain comparison")

    def active(self,q):
        """Compressed concrete integral after partial and full bar deductions."""
        strains=self.vertices@q
        if min(strains)>=0.:
            return np.zeros((3,3)),self.vertices[:0]
        if max(strains)<=0.:
            return self.net,self.vertices
        poly=_clip(self.vertices,q)
        active=_integrate(poly,self.area)
        slope=self.B.T@q
        k=math.hypot(*slope)
        n=slope/k
        p=self.B@n
        h=self.B@np.array([-n[1],n[0]])
        distance=-(self.v@q)/k
        active-=self.disk[distance>=self.r].sum(axis=0)
        for i in np.flatnonzero(abs(distance)<self.r):
            radius=float(self.r[i])
            A,I,_,J,_=_disk(radius,-radius,float(distance[i]))
            other=(radius**2*A-J)/3.
            v=self.v[i]
            active-=A*np.outer(v,v)+I*(np.outer(v,p)+np.outer(p,v))+J*np.outer(p,p)+other*np.outer(h,h)
        return active,poly

    def evaluate(self,q):
        active,poly=self.active(q)
        return self.steel+self.E*active,active,poly

    def solve(self,actions,tolerance,iterations):
        load=np.asarray(actions)/self.scales
        size=math.hypot(*load)
        history=[]
        q=np.linalg.solve(self.elastic,load)
        initial=q.copy()
        K,active,poly=self.evaluate(q)
        for step in range(iterations+1):
            force=K@q
            residual=force-load
            norm=math.hypot(*residual)
            relative=norm/size if size else norm
            if relative<=tolerance:
                break
            if step==iterations:
                raise AnalysisError("No equilibrium within the selected section updates")
            delta=np.linalg.solve(K,-residual)
            descent=float(delta@residual)
            if descent>=0.:
                raise AnalysisError("The section tangent lost its descent direction")
            energy=q@(.5*force-load)
            # In a thin compression zone the terms q_i K_ij q_j nearly
            # cancel. Bound roundoff from the magnitudes before summing.
            magnitude=abs(q)@(.5*abs(K)@abs(q)+abs(load))
            for i in range(41):
                scale=.5**i
                candidate=q+scale*delta
                trial,zone,boundary=self.evaluate(candidate)
                value=candidate@(.5*trial@candidate-load)
                change=value-energy
                next_magnitude=abs(candidate)@(.5*abs(trial)@abs(candidate)+abs(load))
                rounding_limit=64.*np.finfo(float).eps*max(magnitude,next_magnitude)
                sufficient=change<=1.e-4*scale*descent
                near=(abs(change)<=rounding_limit and abs(scale*descent)<=rounding_limit
                      and math.hypot(*(trial@candidate-load))<.8*norm)
                if sufficient or near:
                    break
            else:
                raise AnalysisError("The section potential did not decrease under step subdivision")
            history.append(dict(update=step+1,residual_before=relative,step_factor=scale,
                                compression_fraction_before=float(active[0,0]/self.net[0,0]),potential_change_N=float(change),
                                potential_resolution_N=float(rounding_limit),residual_check=not bool(sufficient)))
            K,active,poly=trial,zone,boundary
            q=candidate
        condition=float(np.linalg.cond(K))
        if condition>1.e13:
            raise AnalysisError("The compressed section tangent is too poorly conditioned")
        strain=self.vertices@q
        centre=self.v@q
        spread=self.r*math.hypot(*(self.B.T@q))
        steel_low,steel_high=self.Es*(centre-spread),self.Es*(centre+spread)
        steel_actions=((self.disk@q)*self.Es[:,None])*self.scales
        matrix_action=self.E*(active@q)*self.scales
        recovered=matrix_action+steel_actions.sum(axis=0)
        error=(recovered-actions)/self.scales
        if math.hypot(*error)>max(tolerance*2.,1.e-12)*size:
            raise AnalysisError("Individual bar and concrete actions did not balance the section")
        stiffness=K*self.scales[:,None]*self.scales[None,:]
        state=("zero_action" if not size else "open" if not len(poly)
               else "compression" if max(strain)<=0. else "partial")
        boundary=self.origin+np.column_stack((-poly[:,2]*self.scales[2],poly[:,1]*self.scales[1]))
        bars={}
        for j,uid in enumerate(self.ids):
            bars[uid]=dict(min_Pa=float(steel_low[j]),max_Pa=float(steel_high[j]),action_N_Nm=steel_actions[j].tolist(),
                           centre_strain=float(centre[j]),strain_radius=float(spread[j]))
        hi,lo=int(np.argmax(steel_high)),int(np.argmin(steel_low))
        peak_strain=max(float(max(abs(strain))),float(max(abs(centre)+spread)))
        return dict(state=state,applied_N_Nm=list(actions),recovered_N_Nm=recovered.tolist(),
                    residual_N_Nm=(recovered-actions).tolist(),relative_residual=relative,condition_scaled=condition,
                    history=history,uncracked_strain_curvature=(initial/self.scales).tolist(),
                    strain_curvature=(q/self.scales).tolist(),tangent=stiffness.tolist(),
                    stored_energy_J_m=float(.5*q@force),greatest_absolute_strain=peak_strain,
                    compression=dict(net_area_m2=float(active[0,0]),net_fraction=float(active[0,0]/self.net[0,0]),
                                     outer_polygon_yz_m=boundary.tolist(),host_id=self.matrix,
                                     action_N_Nm=matrix_action.tolist(),minimum_Pa=self.E*min(0.,float(min(strain))),
                                     maximum_Pa=self.E*min(0.,float(max(strain)))),
                    bars=bars,minimum_bar_Pa=float(steel_low[lo]),minimum_bar=self.ids[lo],
                    maximum_bar_Pa=float(steel_high[hi]),maximum_bar=self.ids[hi])


def _solve(study,settings):
    _settings(settings)
    _keys(study,("operation","source","revision","input"))
    if study["operation"]!="section":
        raise AnalysisError("Choose a linear elastic section request as the comparison basis")
    _label(study["source"],"section source")
    _label(study["revision"],"section revision")
    raw=study["input"]
    _keys(raw,("materials","parts","axial_N","moment_y_Nm","moment_z_Nm"))
    baseline=section_analysis(**raw)
    actions=[raw[k] for k in ("axial_N","moment_y_Nm","moment_z_Nm")]
    matrix=settings["matrix"]
    material=Concrete(raw["materials"],raw["parts"],matrix)
    d=material.solve(actions,settings["relative_tolerance"],settings["max_iterations"])
    checked=np.r_[baseline["strain_at_elastic_centre"],baseline["curvature_yz_per_m"]]
    diff=max(abs(material.scales*(checked-d["uncracked_strain_curvature"])))
    if diff>1.e-8*max(max(abs(material.scales*checked)),1.e-15):
        raise AnalysisError("The gross strain field does not match the original section")
    stresses={uid:v for uid,v in baseline["stress"].items() if uid!=matrix}
    before_high=max(stresses,key=lambda k:stresses[k]["max_Pa"])
    before_low=min(stresses,key=lambda k:stresses[k]["min_Pa"])
    delta=np.asarray(d["strain_curvature"])-checked
    permitted=d["greatest_absolute_strain"]<=settings["strain_bound"]
    warnings=[
        "Compression-only concrete and fully elastic steel share a linear axial strain field. The comparison has no tensile concrete.",
        "Review the strain bound and all properties. No prediction of cracking load, crack width, reinforcement yield or bond.",
        "The reported tangent uses the active compression region. At zero action the tangent is not unique.",
    ]
    if not permitted:
        warnings.append("The absolute strain exceeds the supplied comparison range. Do not extrapolate this trial.")
    d.update(basis=dict(source=study["source"],revision=study["revision"],study_sha256=fingerprint(study),
                        settings_sha256=fingerprint(settings),strain_bound=settings["strain_bound"],matrix=matrix,
                        bar_count=len(material.ids),properties=material.props),
             comparison=dict(uncracked_bar_max_id=before_high,uncracked_bar_max_Pa=stresses[before_high]["max_Pa"],
                             uncracked_bar_min_id=before_low,uncracked_bar_min_Pa=stresses[before_low]["min_Pa"],
                             uncracked_concrete=baseline["stress"][matrix],strain_curvature_change=delta.tolist(),
                             curvature_change_per_m=math.hypot(*delta[1:]),uncracked_recovery_error=float(diff)),
             within_strain_bound=permitted,warnings=warnings,issue_allowed=False,review_required=True,
             scope="Prescribed axial force and biaxial moments at the original elastic centre. "
                   "No nonlinear frame feedback, shear verification, tension stiffening, history or resistance model.")
    return d


@numerical
def cracked_section(study,settings):
    return _solve(study,settings)
