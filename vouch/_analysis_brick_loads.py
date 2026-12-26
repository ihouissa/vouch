"""Face tractions, clipped support pressure, gravity and thermal expansion."""
from __future__ import annotations

from itertools import product
import math

from .analysis import AnalysisError,_ids,_number,_vector,np
from ._analysis_brick_mesh import FACES,shape,resultant
from ._analysis_loads import _keys,_label


def thermal_strain(g,thermal):
    if thermal is None:
        return np.zeros(g.count)
    _keys(thermal,("source","alpha_per_K","origin_change_K","gradient_K_m"))
    _label(thermal["source"],"temperature source")
    alpha=_number(thermal["alpha_per_K"],"thermal expansion coefficient")
    base=_number(thermal["origin_change_K"],"temperature change at the origin")
    gradient=np.array(_vector(thermal["gradient_K_m"],3,"temperature gradient"))
    return (g.points@gradient+base)*alpha


def _clip(corners,coeff):
    """Clip a rectangle to the positive side of one affine pressure field."""
    vertices=[]
    for lhs,rhs in zip(corners,[*corners[1:],corners[0]]):
        p,q=(coeff[0]+pt@coeff[1:] for pt in (lhs,rhs))
        if p>=0.:
            vertices.append(lhs)
        if (p>0. and q<0.) or (q>0. and p<0.):
            vertices.append(lhs+(p/(p-q))*(rhs-lhs))
    return vertices


def _rule(order):
    x,w=np.polynomial.legendre.leggauss(order)
    a,b=np.meshgrid((x+1.)/2.,(x+1.)/2.)
    return a.ravel(),b.ravel(),np.outer(w,w).ravel()/4.


def _quadrature(low,high,clip,regular,triangle):
    if clip is None:
        r,s,w=regular
        return low+(high-low)*np.column_stack((r,s)),w*math.prod(high-low)
    a,b=low
    c,d=high
    points=_clip([np.array(pair) for pair in ((a,b),(c,b),(c,d),(a,d))],clip)
    return _polygon_rule(points,triangle)


def _polygon_rule(points,triangle):
    """Positive triangle quadrature on a convex clipped polygon."""
    if len(points)<3:
        return None,None
    x,y,w=triangle
    xy,area=[],[]
    for i in range(1,len(points)-1):
        u,v=points[i]-points[0],points[i+1]-points[0]
        determinant=abs(u[0]*v[1]-u[1]*v[0])
        if determinant>0.:
            xy.append(points[0]+np.outer(x,u)+np.outer((1.-x)*y,v))
            area.append(w*(1.-x)*determinant)
    return (np.vstack(xy),np.concatenate(area)) if xy else (None,None)


def _traction(g,data):
    _keys(data,("source","face","model","bounds_m","origin_Pa","gradient_Pa_m"),("contact_Pa_Pa_m_Pa_m",))
    _label(data["source"],"traction source")
    face=data["face"]
    if face not in FACES:
        raise AnalysisError("Select a signed Cartesian brick face")
    axis="xyz".index(face[0])
    side=face[1]=="+"
    tangents=[i for i in range(3) if i!=axis]
    x,y=tangents
    lo=np.array(_vector(data["bounds_m"],4,"face bounds")).reshape(2,2)
    if np.any(lo[0]<0.) or np.any(lo[1]>g.size[tangents]) or np.any(lo[1]<=lo[0]):
        raise AnalysisError("Specify a positive rectangular area inside the chosen face")
    origin=np.array(_vector(data["origin_Pa"],3,"traction at the face origin"))
    rows=data["gradient_Pa_m"]
    if not isinstance(rows,(list,tuple)) or len(rows)!=3:
        raise AnalysisError("Specify three pairs of traction gradients")
    gradient=np.array([_vector(v,2,"traction gradient") for v in rows])
    if data["model"]!="contact_shear" and "contact_Pa_Pa_m_Pa_m" in data:
        raise AnalysisError("Use a contact clipping law only with contact_shear")
    if data["model"]=="compression_only":
        if np.any(origin[tangents]) or np.any(gradient[tangents]):
            raise AnalysisError("Compression-only tractions must be normal to the face")
        clip=np.array([origin[axis],*gradient[axis]])*(-1. if side else 1.)
        if not np.any(clip):
            clip=np.array([-1.,0.,0.])
    elif data["model"]=="contact_shear":
        if origin[axis] or np.any(gradient[axis]):
            raise AnalysisError("Exclude normal traction from the separate contact shear")
        clip=np.array(_vector(data.get("contact_Pa_Pa_m_Pa_m"),3,"contact pressure equation"))
        if not np.any(clip):
            raise AnalysisError("A contact shear patch requires a nonzero clipping field")
    elif data["model"]=="affine":
        clip=None
    else:
        raise AnalysisError("Select affine, compression_only or contact_shear traction")
    shape3=g.shape
    plane=np.arange(g.count).reshape(shape3).take(-1 if side else 0,axis=axis)
    force=np.zeros_like(g.points)
    area=0.
    regular,triangle=_rule(3),_rule(4)
    samples=0
    exact=[]
    for i,j in product(range(g.n[x]),range(g.n[y])):
        origin_face=np.array([g.edges[x][i],g.edges[y][j]])
        last=np.array([g.edges[x][i+1],g.edges[y][j+1]])
        lower=np.maximum(origin_face,lo[0])
        upper=np.minimum(last,lo[1])
        if np.any(upper<=lower):
            continue
        coords,weights=_quadrature(lower,upper,clip,regular,triangle)
        if coords is None:
            continue
        a,b=shape((coords-origin_face)/(last-origin_face)).transpose(1,0,2)
        N=(a[:,:,None]*b[:,None,:]).reshape(-1,9)
        positions=np.zeros((len(weights),3))
        positions[:,axis]=g.size[axis] if side else 0.
        positions[:,tangents]=coords
        tractions=origin+coords@gradient.T
        if data["model"]=="compression_only":
            tractions[:,axis]=np.minimum(0.,tractions[:,axis]) if side else np.maximum(0.,tractions[:,axis])
        loads=weights[:,None]*tractions
        nodes=plane[2*i:2*i+3,2*j:2*j+3].ravel()
        force[nodes]+=N.T@loads
        exact.append(np.sum(np.column_stack((loads,np.cross(positions,loads))),axis=0))
        area+=float(np.sum(weights))
        samples+=len(weights)
    recovered,_=resultant(g.points,force)
    target=np.sum(np.array(exact),axis=0) if exact else np.zeros(6)
    error=np.array(recovered)-target
    scale=np.maximum(1.,np.sum(abs(np.array(exact)),axis=0)) if exact else 1.
    if np.max(abs(error)/scale)>1.e-8:
        raise AnalysisError("Brick face interpolation failed to preserve force and moment")
    return force,dict(face=face,model=data["model"],area_m2=area,points=samples,
                      resultant_N_Nm=recovered,residual_N_Nm=error.tolist())


def actions(g,body_N_m3,tractions):
    body=np.array(_vector(body_N_m3,3,"body force per cubic metre"))
    _ids(tractions,"face loads")
    if len(tractions)>64:
        raise AnalysisError("Use up to 64 solid face tractions")
    force=np.outer(g.weights,body)
    contributions={}
    gravity,_=resultant(g.points,force)
    for key,spec in sorted(tractions.items()):
        local,record=_traction(g,spec)
        force+=local
        contributions[key]=record
    return force,dict(tractions=contributions,body_resultant_N_Nm=gravity,
                      total_resultant_N_Nm=resultant(g.points,force)[0])
