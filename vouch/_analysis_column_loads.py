"""Consistent force and moment projection from rotated, split column faces."""
from __future__ import annotations

import math

from .analysis import AnalysisError,np
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_brick_loads import _clip,_polygon_rule,_rule
from ._analysis_plate_loads import _samples


def column_source(study,data,application):
    from ._analysis_base_plates import _job
    _keys(application,("kind","source","bearing_diameter_m","combination","support","action_factor","shear_model"))
    if application["kind"]!="column_faces" or application["shear_model"]!="uniform_plus_torsion":
        raise AnalysisError("Confirm column_faces with uniform_plus_torsion traction on the steel faces")
    if data["status"]!="calculated":
        raise AnalysisError("Resolve the base geometry and reactions before the flexure comparison")
    b=data["basis"]
    if b["revision"]!=study["revision"]:
        raise AnalysisError("The base plate and frame revisions differ")
    case=_label(application["combination"],"combination")
    support=_label(application["support"],"support")
    spec=study["input"]["definition"]
    req=_job(b,spec,case,support)
    item=data["combinations"][case][support]
    if item["request_sha256"]!=fingerprint(req):
        raise AnalysisError("The rigid plate checkpoint and selected forces differ")
    if application["bearing_diameter_m"]!=spec["anchor"]["collar_outer_m"]:
        raise AnalysisError("Match the bearing diameter to the physical collar")
    plate=req["input"]["plate"]
    row=b["layouts"][support]
    origin=np.array(row["origin_m"])
    Q=np.array(row["axes"])
    parts={p["id"]:p for p in data["detail_model"]["elements"]}
    faces={}
    for uid in row["column_parts"]:
        part=parts[uid]
        w,_,d=part["size"]
        P=np.asarray(part["axes"])
        p=np.asarray(part["origin"])-origin
        corners=np.array([[0.,0.,0.],[w,0.,0.],[w,0.,d],[0.,0.,d]])
        points=(p+corners@P)@Q.T
        if (max(abs(points[:,2]-plate["thickness_m"]))>1.e-9 or
                np.any(np.max(abs(points[:,:2]),axis=0)>np.array(plate["size_m"])/2.+1.e-9)):
            raise AnalysisError("A split column is outside the top plate face")
        faces[uid]=dict(corners_xy_m=points[:,:2].tolist(),area_m2=w*d)
    return dict(plate=plate,contact=req["input"]["contact"],bolts=req["input"]["bolts"],action=req["input"]["action"],
                plate_id=row["plate_id"],column_faces=faces,base_model_sha256=data["model_sha256"],
                rigid_study_sha256=item["request_sha256"],base_basis_sha256=b["basis_sha256"],
                warnings=["The column cut carries affine normal and in-plane tractions on three physical steel faces.",
                          "The top face transmits the column forces. The rod group takes shear at the underside.",
                          "The comparison ignores local weld strains, anchor slip, plate membrane strains and column flexibility.",
                          "The original frame, pad contact and reinforcement actions do not change with this local trial."])


def _face_samples(grid,faces):
    """Cut every rotated rectangle at the plate grid. Only interior area carries traction."""
    rule=_rule(3)
    cells,xy,weights=[],[],[]
    expected=np.zeros(6)
    for part in faces.values():
        p=np.array(part["corners_xy_m"])
        centre=p.mean(axis=0)
        # Uniform rectangular area moments from the two actual orthogonal edges.
        e,f=p[1]-p[0],p[3]-p[0]
        moment=np.outer(centre,centre)+(np.outer(e,e)+np.outer(f,f))/12.
        expected+=part["area_m2"]*np.array([1.,*centre,moment[0,0],moment[0,1],moment[1,1]])
        low=p.min(axis=0)
        high=p.max(axis=0)
        js=np.flatnonzero((grid.y[:-1]<high[1])&(grid.y[1:]>low[1]))
        ii=np.flatnonzero((grid.x[:-1]<high[0])&(grid.x[1:]>low[0]))
        for j in js:
            row=_clip(list(p),np.array([-grid.y[j],0.,1.]))
            if len(row)<3:
                continue
            row=_clip(row,np.array([grid.y[j+1],0.,-1.]))
            if len(row)<3:
                continue
            for i in ii:
                piece=_clip(row,np.array([-grid.x[i],1.,0.]))
                if len(piece)<3:
                    continue
                piece=_clip(piece,np.array([grid.x[i+1],-1.,0.]))
                points,w=_polygon_rule(piece,rule)
                if points is not None:
                    xy.append(points)
                    weights.append(w)
                    cells.extend([j*grid.nx+i]*len(w))
    if not cells:
        raise AnalysisError("The steel faces have no integration area")
    area=_samples(grid,cells,np.vstack(xy),np.concatenate(weights))
    scale=max(1.,max(grid.size))
    limits=expected[0]*np.array([1.,scale,scale,scale**2,scale**2,scale**2])
    error=float(max(abs(area.moments()-expected)/limits))
    if error>1.e-9:
        raise AnalysisError("The integrated and physical column area moments differ")
    return area,error


def applied_column(grid,basis,washers):
    """The cut and rod reactions work through opposite sides of the plate."""
    face,area_error=_face_samples(grid,basis["column_faces"])
    t=basis["plate"]["thickness_m"]
    force=np.array(basis["action"]["force_N"])
    moment=np.array(basis["action"]["moment_Nm"])-np.cross([0.,0.,t],force)
    x,y=face.xy.T
    B=np.column_stack([np.ones_like(x),y,-x])
    gram=B.T@(face.weights[:,None]*B)
    scale=1./np.sqrt(gram.diagonal())
    gram_scaled=gram*scale[:,None]*scale[None,:]
    if np.linalg.cond(gram_scaled)>1.e10:
        raise AnalysisError("The column traction region is poorly conditioned")
    coeff=scale*np.linalg.solve(gram_scaled,np.r_[force[2],moment[:2]]*scale)
    normal=B@coeff
    area=gram[0,0]
    cx,cy=-gram[0,2]/area,gram[0,1]/area
    polar=gram[1,1]+gram[2,2]-area*(cx*cx+cy*cy)
    if polar<=0.:
        raise AnalysisError("The column traction needs a positive polar area moment")
    twist=(moment[2]-cx*force[1]+cy*force[0])/polar
    tx=force[0]/area-twist*(y-cy)
    ty=force[1]/area+twist*(x-cx)
    target=np.r_[force,moment]
    terms=face.weights[:,None]*np.column_stack((tx,ty,normal,y*normal,-x*normal,x*ty-y*tx))
    residual=np.array([math.fsum(col) for col in terms.T])-target
    if max(abs(residual)/np.maximum(1.,np.sum(abs(terms),axis=0)))>1.e-9:
        raise AnalysisError("The steel face tractions lost a force or a moment")
    shear=np.array([item["shear_xy_N"] for _,item in sorted(basis["rigid"]["bolts"].items())])
    loads=np.column_stack((face.nodal(normal),face.nodal(tx),face.nodal(ty)))
    loads[:,1:]=.5*t*(loads[:,1:]+washers.T@shear)
    info=dict(kind="column_faces",net_area_m2=float(area),centroid_xy_m=[float(cx),float(cy)],
              polar_m4=float(polar),mean_shear_xy_Pa=(force[:2]/area).tolist(),
              torsional_gradient_Pa_m=float(twist),coefficients_Pa_Pa_m_Pa_m=coeff.tolist(),
              formula="normal = a + b y - c x. Shear adds gradient times [-(y-cy), x-cx] to the mean.",
              column_cut_N_Nm=target.tolist(),column_residual_N_Nm=residual.tolist(),
              area_moment_error=area_error,integration_points=len(x))
    return loads,info
