"""Contact, annular bearing, distributed normal patches and weld-line actions."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .analysis import AnalysisError,np


@dataclass
class Area:
    cells: object
    xy: object
    weights: object
    shape: object
    nodes: object
    size: int

    def values(self,nodal):
        return np.sum(self.shape*nodal[self.nodes],axis=1)

    def nodal(self,pressure):
        force=self.shape*(self.weights*pressure)[:,None]
        return np.bincount(self.nodes.ravel(),force.ravel(),minlength=self.size)

    def moments(self):
        x,y=self.xy.T
        return np.column_stack((np.ones_like(x),x,y,x*x,x*y,y*y)).T@self.weights

    def contact(self,compression,stiffness,count):
        k=self.weights*compression*stiffness
        out=np.zeros((count,4,4))
        for i in range(4):
            for j in range(i,4):
                values=k*self.shape[:,i]*self.shape[:,j]
                out[:,i,j]=out[:,j,i]=np.bincount(self.cells,values,minlength=count)
        return out


def _samples(grid,cells,xy,weights):
    indices=np.array(cells,dtype=int)
    if not len(indices) or len(indices)>400000:
        raise AnalysisError("Check the nonzero plate area and integration point count")
    xy=np.array(xy)
    x,y=xy.T
    left=grid.x[indices%grid.nx]
    bottom=grid.y[indices//grid.nx]
    a,b=(x-left)/grid.dx,(y-bottom)/grid.dy
    if min(a.min(),b.min())< -1.e-10 or max(a.max(),b.max())>1.+1.e-10:
        raise AnalysisError("An integration point is outside its plate cell")
    a,b=np.clip(a,0.,1.),np.clip(b,0.,1.)
    shape=np.column_stack(((1.-a)*(1.-b),a*(1.-b),a*b,(1.-a)*b))
    return Area(indices,xy,np.array(weights),shape,grid.nodes[indices],grid.count)


def _slice(circle,x,y1,y2):
    cx,cy,r=circle
    h=(r-(x-cx))*(r+(x-cx))
    if h<=0.:
        return None
    h=math.sqrt(h)
    a,b=max(y1,cy-h),min(y2,cy+h)
    return None if a>=b else (a,b)


def _lobes(points,x1,y1,x2,y2,circles,disk,rule,vertical,index):
    # Partition where circle arcs meet cell edges. A sine substitution
    # smooths the square-root behaviour at the ends of every x interval.
    cuts={x1,x2}
    extremes=[]
    for x,y,r in ([disk] if disk else [])+circles:
        extremes.extend((x-r,x+r))
        for dy in (0.,y1-y,y2-y):
            if abs(dy)<=r:
                delta=math.sqrt(max(0.,(r-dy)*(r+dy)))
                for t in (x-delta,x+delta):
                    if x1<t<x2:
                        cuts.add(t)
    # A circle may be almost tangent just outside a cell boundary. A
    # square-root branch point then lies very close to the integration
    # interval even after a change of variable. Split the near ends in
    # geometric lengths until the analytic continuation is well separated.
    xs=sorted(cuts)
    for a,b in zip(xs,xs[1:]):
        for edge in extremes:
            distance=max(a-edge,edge-b)
            if distance<=1.e-12*(b-a):
                continue
            while 8.*distance<b-a:
                distance*=8.
                cuts.add(a+distance if edge<a else b-distance)
    xs=sorted(cuts)
    for lo,hi in zip(xs,xs[1:]):
        if hi<=lo:
            continue
        for xi,wt in rule:
            x=lo+(hi-lo)*xi
            outer=_slice(disk,x,y1,y2) if disk else (y1,y2)
            if outer is None:
                continue
            holes=sorted(q for c in circles if (q:=_slice(c,x,*outer)) is not None)
            a,b=outer
            for bottom,top in [*holes,(b,b)]:
                if bottom>a:
                    weight=(bottom-a)*wt*(hi-lo)
                    points.extend((index,x,a+(bottom-a)*v,weight*wv) for v,wv in vertical)
                a=max(a,top)


def region(grid,bounds,holes=(),disk=None,order=2):
    """Positive area quadrature for a rectangle or disk, less circle interiors."""
    x0,y0,x3,y3=bounds
    rule=[(.5*(1.+math.sin(t*math.pi/2)),w*math.pi/4.*math.cos(t*math.pi/2))
          for t,w in zip(*np.polynomial.legendre.leggauss(24))]
    quadrature=[(.5*(1.+float(x)),.5*float(w)) for x,w in zip(*np.polynomial.legendre.leggauss(order))]
    points=[]
    for j in range(grid.ny):
        y1,y2=max(y0,float(grid.y[j])),min(y3,float(grid.y[j+1]))
        if y1>=y2:
            continue
        relevant=[(x,y,r) for x,y,r in holes if y-r<y2 and y+r>y1]
        for i in range(grid.nx):
            x1,x2=max(x0,float(grid.x[i])),min(x3,float(grid.x[i+1]))
            if x1>=x2:
                continue
            index=j*grid.nx+i
            circles=[(x,y,r) for x,y,r in relevant if x-r<x2 and x+r>x1]
            if circles or disk:
                _lobes(points,x1,y1,x2,y2,circles,disk,rule,quadrature,index)
            else:
                weight=(x2-x1)*(y2-y1)
                for tx,wx in quadrature:
                    for ty,wy in quadrature:
                        points.append((index,x1+(x2-x1)*tx,y1+(y2-y1)*ty,weight*wx*wy))
        if len(points)>400000:
            raise AnalysisError("Use a coarser plate grid or fewer holes")
    return _samples(grid,[p[0] for p in points],[(x,y) for _,x,y,_ in points],[p[3] for p in points])


def _integrals(bounds,holes):
    x1,y1,x2,y2=bounds
    x,y=.5*(x1+x2),.5*(y1+y2)
    w,h=x2-x1,y2-y1
    total=w*h*np.array([1.,x,y,x*x+w*w/12.,x*y,y*y+h*h/12.])
    for cx,cy,r in holes:
        total-=math.pi*r*r*np.array([1.,cx,cy,cx*cx+r*r/4.,cx*cy,cy*cy+r*r/4.])
    return total


def bearing(grid,basis,order=4):
    holes=[]
    profiles=[]
    radius=basis["application"]["bearing_diameter_m"]/2.
    errors=[]
    for uid,bolt in sorted(basis["bolts"].items()):
        x,y=bolt["xy_m"]
        bore=bolt["hole_diameter_m"]/2.
        hole=(x,y,bore)
        zone=region(grid,(x-radius,y-radius,x+radius,y+radius),[hole],(x,y,radius))
        area=math.pi*(radius-bore)*(radius+bore)
        weights=zone.nodal(1.)/area
        expected=np.array([1.,x,y,x*x+(radius**2+bore**2)/4.,x*y,y*y+(radius**2+bore**2)/4.])
        errors.append(float(max(abs(zone.moments()/area-expected))))
        profiles.append(weights)
        holes.append(hole)
    bounds=basis["contact"]["bounds_xy_m"]
    face=region(grid,bounds,holes,order=order)
    exact=_integrals(bounds,holes)
    estimate=face.moments()
    errors.append(float(max(abs(estimate-exact))/exact[0]))
    if max(errors)>1.e-9:
        raise AnalysisError("The hole or annular bearing integration failed the moment checks")
    return face,np.array(profiles),dict(net_support_area_m2=float(exact[0]),
        integrated_support_area_m2=float(estimate[0]),max_normalized_quadrature_error=max(errors),
        contact_order=order,integration_points=len(face.weights))


def _patch(grid,basis,force):
    bounds=basis["application"]["bounds_xy_m"]
    holes=[(*item["xy_m"],item["hole_diameter_m"]/2.) for item in basis["bolts"].values()]
    patch=region(grid,bounds,holes)
    x,y=patch.xy.T
    basis_functions=np.column_stack((np.ones_like(x),y,-x))
    gram=basis_functions.T@(patch.weights[:,None]*basis_functions)
    scale=1./np.sqrt(gram.diagonal())
    scaled=gram*scale[:,None]*scale[None,:]
    if np.linalg.cond(scaled)>1.e10:
        raise AnalysisError("The normal load patch is too small or poorly conditioned")
    coeff=scale*np.linalg.solve(scaled,force*scale)
    pressure=basis_functions@coeff
    loads=np.zeros((grid.count,3))
    loads[:,0]=patch.nodal(pressure)
    return loads,dict(kind="normal_patch",net_area_m2=float(gram[0,0]),coefficients_Pa_Pa_m_Pa_m=coeff.tolist(),
                      formula="a + b y - c x",integration_points=len(x))


def _welds(grid,basis,washers):
    # Integrate on the throat. Split at every crossed grid line so the
    # bilinear test functions are smooth on each interval of integration.
    rows,values=[],[]
    middle=basis["plate"]["thickness_m"]/2.
    g=1./math.sqrt(3.)
    for uid,line in sorted(basis["lines"].items()):
        p,q=(np.array(e["xyz_m"]) for e in line["ends"])
        a,b=(np.array(e["traction_Pa"]) for e in line["ends"])
        cuts={0.,1.}
        for j,axis in enumerate((grid.x,grid.y)):
            if q[j]!=p[j]:
                cuts.update(float(t) for t in (axis-p[j])/(q[j]-p[j]) if 0.<t<1.)
        cuts=sorted(cuts)
        for start,end in zip(cuts,cuts[1:]):
            for xi in (-g,g):
                t=start+.5*(end-start)*(1.+xi)
                x,y,z=p+t*(q-p)
                i=int(np.clip(math.floor((x-grid.x[0])/grid.dx),0,grid.nx-1))
                j=int(np.clip(math.floor((y-grid.y[0])/grid.dy),0,grid.ny-1))
                rows.append((i+grid.nx*j,x,y,.5*(end-start)*line["area_m2"]))
                fx,fy,fz=a+t*(b-a)
                values.append([fz,(z-middle)*fx,(z-middle)*fy])
    area=_samples(grid,[v[0] for v in rows],[(v[1],v[2]) for v in rows],[v[3] for v in rows])
    loads=np.column_stack([area.nodal(v) for v in np.array(values).T])
    # Rigid shear-group reactions act on the supported face. Their work on
    # the two director tilts uses the offset from the plate mid-plane.
    shear=np.array([item["shear_xy_N"] for _,item in sorted(basis["rigid"]["bolts"].items())])
    loads[:,1:]+=middle*(washers.T@shear)
    return loads,dict(kind="weld_lines",integration_points=len(rows),throat_lines=len(basis["lines"]),
                      shear_transfer="Equal shear springs at bolt centres on the supported face")


def applied(grid,basis,washers):
    action=basis["action"]
    target=np.array([action["force_N"][2],*action["moment_Nm"][:2]])
    if basis["application"]["kind"]=="normal_patch":
        loads,info=_patch(grid,basis,target)
    elif basis["application"]["kind"]=="column_faces":
        from ._analysis_column_loads import applied_column
        loads,info=applied_column(grid,basis,washers)
    else:
        loads,info=_welds(grid,basis,washers)
    x,y=grid.points.T
    terms=np.column_stack((loads[:,0],y*loads[:,0]-loads[:,2],-x*loads[:,0]+loads[:,1]))
    total=np.array([math.fsum(column) for column in terms.T])
    residual=total-target
    if max(abs(residual)/np.maximum(1.,np.sum(abs(terms),axis=0)))>1.e-9:
        raise AnalysisError("The plate load projection lost force or moment")
    info.update(resultant_N_Nm_Nm=total.tolist(),residual_N_Nm_Nm=residual.tolist())
    return loads.ravel(),info
