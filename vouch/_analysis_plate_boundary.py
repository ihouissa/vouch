"""Positive integration on the compressed portion of a bilinear plate cell.

On any line of fixed x the separation is affine in y. The pressure vanishes
at a rational boundary. Split x at every topology change, then subtract
circular bore chords from the active part of each vertical line.
"""
from __future__ import annotations

from functools import lru_cache
import math

from .analysis import AnalysisError,_number,np
from ._analysis_loads import _keys,_label
from ._analysis_plate_loads import Area,_samples


def check_curve(settings):
    _keys(settings,("source","method","absolute_tolerances"))
    _label(settings["source"],"contact boundary source")
    if settings["method"]!="bilinear_zero_curve":
        raise AnalysisError("Choose bilinear_zero_curve for the resolved contact boundary")
    terms=settings["absolute_tolerances"]
    _keys(terms,("contact_area_m2","normal_force_N","overturning_Nm","nodal_force_N"))
    for name,value in terms.items():
        _number(value,name,positive=True)


@lru_cache(maxsize=2)
def _gauss(order):
    z,w=np.polynomial.legendre.leggauss(order)
    return tuple((.5*(1.+math.sin(t*math.pi/2.)),wgt*math.pi/4.*math.cos(t*math.pi/2.))
                 for t,wgt in zip(z.tolist(),w.tolist()))


def _breaks(a,b,c,d,circles):
    """Dimensionless separation a + b x + c y + d x y on a unit square."""
    cuts={0.,1.}
    limits=[]
    for u,v in ((a,b),(a+c,b+d),(c,d)):
        if v and 0.<-u/v<1.:
            cuts.add(-u/v)
    if d:
        limits.append(-c/d)
    for x,y,rx,ry in circles:
        limits.extend((x-rx,x+rx))
        for offset in (0.,y,1.-y):
            if abs(offset)>ry:
                continue
            delta=rx*math.sqrt(max(0.,1.-(offset/ry)**2))
            cuts.update(t for t in (x-delta,x+delta) if 0.<t<1.)
        if c or d:
            # Eliminate the y coordinate between the zero field and ellipse.
            # A repeated root may split an interval unnecessarily. The chord
            # clipping below still evaluates the sign at every Gauss point.
            q=np.convolve([x*x-rx*rx,-2.*x,1.],[c*c,2.*c*d,d*d])
            v=np.array([a+y*c,b+y*d])
            q[:3]+=(rx/ry)**2*np.convolve(v,v)
            for root in np.roots(q[::-1]):
                if abs(root.imag)<=1.e-7 and 0.<root.real<1.:
                    cuts.add(float(root.real))
    # A pole just outside a strip can still make the zero height vary rapidly.
    # Split geometrically as well as using the sine rule at arc endpoints.
    ordered=sorted(cuts)
    for l,r in zip(ordered,ordered[1:]):
        for bound in limits:
            gap=max(l-bound,bound-r)
            if gap<=1.e-13*(r-l):
                continue
            while gap*4.<r-l:
                gap*=4.
                cuts.add(l+gap if bound<l else r-gap)
    return sorted(cuts)


def _strip(corners,holes,order):
    a,right,far,top=map(float,corners)
    b,c,d=right-a,top-a,(far-top)-(right-a)
    scale=max(abs(a),abs(b),abs(c),abs(d))
    if scale==0.:
        return
    a,b,c,d=(v/scale for v in (a,b,c,d))
    cuts=_breaks(a,b,c,d,holes)
    gauss=_gauss(order)
    k=.5/math.sqrt(3.)
    for start,end in zip(cuts,cuts[1:]):
        if end<=start:
            continue
        for t,w in gauss:
            x=start+t*(end-start)
            lower=a+b*x
            upper=lower+c+d*x
            if lower>=0. and upper>=0.:
                continue
            lo=0. if lower<=0. else lower/(lower-upper)
            hi=1. if upper<=0. else lower/(lower-upper)
            removed=[]
            for cx,cy,rx,ry in holes:
                if abs(x-cx)<rx:
                    h=ry*math.sqrt(max(0.,1.-((x-cx)/rx)**2))
                    if cy+h>lo and cy-h<hi:
                        removed.append((max(lo,cy-h),min(hi,cy+h)))
            for first,last in [*sorted(removed),(hi,hi)]:
                if first>lo:
                    mid=.5*(first+lo)
                    half=k*(first-lo)
                    weight=.5*w*(end-start)*(first-lo)
                    yield x,mid-half,weight
                    yield x,mid+half,weight
                lo=max(lo,last)


class Boundary:
    def __init__(self,grid,basis,full_face,settings):
        check_curve(settings)
        self.grid=grid
        self.full=full_face
        self.settings=settings
        self.k=basis["contact"]["stiffness_Pa_m"]
        x1,y1,x2,y2=basis["contact"]["bounds_xy_m"]
        lo,hi=grid.points[grid.nodes[:,0]],grid.points[grid.nodes[:,2]]
        self.low=np.maximum(lo,[x1,y1])
        self.high=np.minimum(hi,[x2,y2])
        self.extent=self.high-self.low
        self.good=np.all(self.extent>0.,axis=1)
        self.shape=[]
        for A,B in ((self.low,self.low),(self.high,self.low),(self.high,self.high),(self.low,self.high)):
            u=(A[:,0]-lo[:,0])/grid.dx
            v=(B[:,1]-lo[:,1])/grid.dy
            self.shape.append(np.column_stack(((1.-u)*(1.-v),u*(1.-v),u*v,(1.-u)*v)))
        self.shape=np.array(self.shape)
        self.circles={}
        for item in basis["bolts"].values():
            p=np.asarray(item["xy_m"])
            r=item["hole_diameter_m"]/2.
            hits=np.flatnonzero(self.good & np.all((p+r>self.low)&(p-r<self.high),axis=1))
            for i in hits:
                x,y=(p-self.low[i])/self.extent[i]
                rx,ry=r/self.extent[i]
                self.circles.setdefault(i,[]).append((float(x),float(y),float(rx),float(ry)))

    def region(self,values,reverse=False):
        """Reuse uncut cell samples. Recompute only cells with both signs."""
        w=values[self.grid.nodes]
        levels=np.sum(self.shape*w,axis=2).T
        low,high=levels.min(axis=1),levels.max(axis=1)
        full=self.good & (high<=0.) & (low<0.)
        partial=np.flatnonzero(self.good & (low<0.) & (high>0.))
        base=self.full
        use=full[base.cells]
        coords,weights,cells=[],[],[]
        for i in partial:
            L,H=map(float,self.low[i])
            dx,dy=map(float,self.extent[i])
            holes=self.circles.get(i,())
            corners=levels[i]
            if reverse:
                holes=[(b,a,d,c) for a,b,c,d in holes]
                corners=corners[[0,3,2,1]]
            for u,v,wgt in _strip(corners,holes,28 if reverse else 22):
                if reverse:
                    u,v=v,u
                coords.append((L+u*dx,H+v*dy))
                weights.append(wgt*dx*dy)
                cells.append(i)
            if len(cells)>400000:
                raise AnalysisError("Reduce the grid before the contact curve comparison")
        if not cells and not use.any():
            # Preserve the same field shapes for a completely open plate.
            return Area(base.cells[:1],base.xy[:1],np.zeros(1),base.shape[:1],base.nodes[:1],base.size),len(partial)
        if not cells and use.all():
            return base,len(partial)
        cut=_samples(self.grid,cells,coords,weights) if cells else None
        def take(name):
            keep=getattr(base,name)[use]
            return np.concatenate([keep,getattr(cut,name)]) if cut is not None else keep
        return Area(*(take(name) for name in ("cells","xy","weights","shape","nodes")),base.size),len(partial)

    def audit(self,state):
        values=state.motion[::3]
        opposite,n=self.region(values,True)
        fixed=self.full
        def terms(face):
            p=self.k*np.maximum(0.,-face.values(values))
            force=face.weights*p
            return np.r_[face.weights@(p>0.),force.sum(),force@face.xy],face.nodal(p)
        a,f=terms(state.face)
        b,g=terms(opposite)
        c,h=terms(fixed)
        def errors(b,g):
            delta=np.abs(b-a)
            return dict(contact_area_m2=float(delta[0]),normal_force_N=float(delta[1]),
                        overturning_Nm=float(max(delta[2:])),nodal_force_N=float(max(abs(g-f))))
        discrepancy=errors(b,g)
        limits=self.settings["absolute_tolerances"]
        failed=[field for field,diff in discrepancy.items() if diff>limits[field]]
        if failed:
            raise AnalysisError("The two contact curve directions disagree on "+", ".join(failed))
        return dict(source=self.settings["source"],method=self.settings["method"],partial_cells=n,
                    compressed_points=int(np.count_nonzero(state.face.weights)),
                    directional_difference=discrepancy,fixed_sample_difference=errors(c,h),
                    absolute_tolerances=limits,active_area_m2=float(a[0]),fixed_sample_area_m2=float(c[0]))
