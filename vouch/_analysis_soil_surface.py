"""Unilateral Winkler contact on a biquadratic bottom face.

For each outer integration line, cut exactly at the real roots of the
normal movement along the inner coordinate. On compressed intervals the
quadrature integrates products of quadratic functions exactly.
"""
from __future__ import annotations

from functools import lru_cache
import math

from .analysis import AnalysisError,np
from ._analysis_brick_mesh import shape
from ._analysis_loads import _keys,_label
from .analysis import _number,_vector


def validate(data):
    _keys(data,("source","model","normal_N_m3","tangential_N_m3","ground_motion_m",
                "slices","absolute_tolerances","mesh_tolerances","max_penetration_m"))
    _label(data["source"],"ground support source")
    if data["model"]!="bilateral_xy_compression_z":
        raise AnalysisError("Confirm independent bilateral_xy_compression_z support springs")
    _number(data["normal_N_m3"],"normal spring modulus",positive=True)
    _number(data["max_penetration_m"],"maximum elastic indentation",positive=True)
    if min(_vector(data["tangential_N_m3"],2,"two independent horizontal spring moduli"))<=0.:
        raise AnalysisError("Both horizontal support moduli must be positive")
    _vector(data["ground_motion_m"],3,"uniform ground motion")
    if type(data["slices"]) is not int or not 1<=data["slices"]<=32:
        raise AnalysisError("Select 1 to 32 equal integration strips per ground cell and axis")
    limits=data["absolute_tolerances"]
    _keys(limits,("contact_area_m2","normal_force_N","overturning_Nm","nodal_force_N"))
    for key,value in limits.items():
        _number(value,key,positive=True)
    _keys(data["mesh_tolerances"],("contact_area_m2","pressure_upper_Pa"))
    for key,value in data["mesh_tolerances"].items():
        _number(value,key,positive=True)


def _intervals(a,b,c):
    """Open negative intervals for the quadratic with samples a, b, c."""
    control=2.*b-.5*(a+c)
    if min(a,control,c)>=0.:
        return ()
    if max(a,control,c)<=0.:
        return ((0.,1.),)
    z=max(abs(a),abs(b),abs(c))
    a,b,c=a/z,b/z,c/z
    A=2.*(a-2.*b+c)
    B=c-a-A
    cuts=[0.,1.]
    if abs(A)<1.e-15:
        if B:
            cuts.append(-a/B)
    else:
        D=B*B-4.*A*a
        if D>=0.:
            q=-.5*(B+math.copysign(math.sqrt(D),B))
            if q:
                cuts.extend((q/A,a/q))
            else:
                cuts.append(-B/(2.*A))
    cuts=sorted({x for x in cuts if 0.<=x<=1.})
    result=[]
    for l,r in zip(cuts,cuts[1:]):
        t=.5*(l+r)
        if a+t*(B+t*A)<0.:
            result.append((l,r))
    return result


@lru_cache(maxsize=40)
def _outer(slices):
    x,w=np.polynomial.legendre.leggauss(8)
    pos=(np.arange(slices)[:,None]+(1.+x)/2.).ravel()/slices
    weights=np.tile(w,slices)/(2.*slices)
    return pos,weights


def _breaks(f):
    """Partition the outer coordinate where the line roots change topology."""
    power=np.array([[1.,0.,0.],[-3.,4.,-1.],[2.,-4.,2.]])
    P=power@f@power.T
    C,B,A=P.T
    disc=np.convolve(B,B)-4.*np.convolve(A,C)
    cuts=[0.,1.]
    for coeff in (C,C+B+A,disc):
        count=np.flatnonzero(abs(coeff)>max(abs(coeff))*1.e-14)
        if len(count) and count[-1]>0:
            for root in np.roots(coeff[count[-1]::-1]):
                if abs(root.imag)<1.e-8 and 1.e-13<root.real<1.-1.e-13:
                    cuts.append(float(root.real))
    unique=[0.]
    for t in sorted(cuts):
        if t-unique[-1]>1.e-13:
            unique.append(t)
    unique[-1]=1.
    return np.array(unique)


def _line_mass(samples):
    """Exact 3 by 3 integral for each set of three line values."""
    size=samples.shape
    f=samples.reshape(-1,3)
    control=f.copy()
    control[:,1]=2.*f[:,1]-.5*(f[:,0]+f[:,2])
    full=np.max(control,axis=1)<=0.
    clear=np.min(control,axis=1)>=0.
    result=np.zeros((len(f),3,3))
    result[full&~clear]=np.array([[4.,2.,-1.],[2.,16.,2.],[-1.,2.,4.]])/30.
    mixed=np.flatnonzero(~(full|clear))
    if len(mixed):
        pieces=[(i,l,h) for i in mixed for l,h in _intervals(*map(float,f[i]))]
        if pieces:
            indices,lo,hi=map(np.array,zip(*pieces))
            r,w=np.polynomial.legendre.leggauss(3)
            h=.5*(hi-lo)
            s=shape(lo[:,None]+np.outer(h,1.+r))
            np.add.at(result,indices,np.swapaxes(s,1,2)@(s*(h[:,None]*w)[:,:,None]))
    return result.reshape((*size[:-1],3,3))


def _kernel(w,slices,*,regularise_ends=False):
    # Bernstein signs establish fully open or closed cells without sampling.
    T=np.array([[1.,0.,0.],[-.5,2.,-.5],[0.,0.,1.]])
    control=T@w@T.T
    clear=np.min(control,axis=(1,2))>=0.
    full=np.max(control,axis=(1,2))<=0.
    m=np.array([[4.,2.,-1.],[2.,16.,2.],[-1.,2.,4.]])/30.
    out=np.zeros((len(w),3,3,3,3))
    out[full&~clear]=np.kron(m,m).reshape((3,3,3,3))
    pos,wt=_outer(slices)
    if regularise_ends:
        # A restricted cut can place a double pressure root at either
        # edge. The root position then varies as a square root. Use a
        # cubic parameter with zero slope at both interval boundaries.
        wt=wt*(6.*pos*(1.-pos))
        pos=pos*pos*(3.-2.*pos)
    for i in np.flatnonzero(~(clear|full)):
        cuts=_breaks(w[i])
        delta=np.diff(cuts)
        N=shape((cuts[:-1,None]+np.outer(delta,pos)).ravel())
        weight=np.outer(delta,wt).ravel()
        outer=N[:,:,None]*N[:,None,:]*weight[:,None,None]
        line=_line_mass(N@w[i])
        out[i]=(outer.reshape(-1,9).T@line.reshape(-1,9)).reshape(3,3,3,3).transpose(0,2,1,3)
    return out


class Soil:
    def __init__(self,g,spec):
        self.g=g
        self.spec=spec
        self.normal=spec["normal_N_m3"]
        self.horizontal=spec["tangential_N_m3"]
        self.slices=spec["slices"]
        self.bottom=g.boundary["z-"]
        if len(self.bottom)>441:
            raise AnalysisError("Use up to 441 nodes on the solid contact surface")
        self.rows=np.flatnonzero(g.ijk[:,2]==0)
        self.cells=g.nodes[self.rows,::3]
        self.areas=np.prod(g.sizes[self.rows,:2],axis=1)
        self.face=self.cells//g.shape[2]
        if not np.array_equal(self.bottom[self.face],self.cells):
            raise AnalysisError("The contact cell order is inconsistent")
        m=np.array([[4.,2.,-1.],[2.,16.,2.],[-1.,2.,4.]])/30.
        self.mass=self.areas[:,None,None]*np.kron(m,m)
        self.horizontal_mass=self.combine(self.mass)
        self.full=self.normal*self.horizontal_mass
        self.coords=g.points[self.bottom,:2]
        self.history=[]

    def combine(self,local):
        K=np.zeros((len(self.bottom),len(self.bottom)))
        rows=self.face
        np.add.at(K,(rows[:,:,None],rows[:,None,:]),local)
        return (K+K.T)/2.

    def local(self,w,slices=None):
        values=w[self.face].reshape(-1,3,3)
        slices=self.slices if slices is None else slices
        xy=_kernel(values,slices)
        yx=_kernel(np.swapaxes(values,1,2),slices).transpose(0,2,1,4,3)
        weight=(self.normal*self.areas)[:,None,None]
        return weight*xy.reshape(-1,9,9),weight*yx.reshape(-1,9,9)

    def stiffness(self,w):
        a,b=self.local(w)
        return self.combine((a+b)*.5)

    def compare(self,w,solution):
        def values(K):
            force=-(K@w)
            return float(np.sum(K)/self.normal),float(np.sum(force)),force@self.coords,force
        base=values(solution)
        details=[]
        for name,local in zip(("x","y"),self.local(w,2*self.slices)):
            record=values(self.combine(local))
            delta=dict(contact_area_m2=abs(record[0]-base[0]),normal_force_N=abs(record[1]-base[1]),
                       overturning_Nm=float(max(abs(record[2]-base[2]))),
                       nodal_force_N=float(max(abs(record[3]-base[3]))))
            details.append(dict(outer_axis=name,contact_area_m2=record[0],normal_force_N=record[1],
                                changes=delta,within_limits=all(v<=self.spec["absolute_tolerances"][k]
                                                               for k,v in delta.items())))
        return dict(slices=self.slices,check_slices=2*self.slices,checks=details,
                    within_limits=all(row["within_limits"] for row in details))
