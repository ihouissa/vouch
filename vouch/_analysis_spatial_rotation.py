"""Local second derivatives for conservative spatial corotational beams.

Each row is one beam. The nine coordinates are a change in global chord and
two independent infinitesimal global spins, evaluated about the current state.
Global translations and physical rotations enter only at assembly.
"""
from __future__ import annotations

import math

from .analysis import AnalysisError,np


class RotationError(AnalysisError):
    """An incremental state lies outside the local rotation chart."""


class _Field:
    """A scalar on each element, its differential and symmetric second variation."""
    __slots__=("v","d","h")

    def __init__(self,value,first,second):
        self.v,self.d,self.h=value,first,second

    def __add__(self,other):
        return _Field(self.v+other.v,self.d+other.d,self.h+other.h)

    def __sub__(self,other):
        return _Field(self.v-other.v,self.d-other.d,self.h-other.h)

    def __mul__(self,other):
        if not isinstance(other,_Field):
            return _Field(self.v*other,self.d*other,self.h*other)
        mixed=self.d[:,:,None]*other.d[:,None,:]
        return _Field(self.v*other.v,
                      self.d*other.v[:,None]+other.d*self.v[:,None],
                      self.h*other.v[:,None,None]+other.h*self.v[:,None,None]+mixed+mixed.transpose(0,2,1))

    def compose(self,value,first,second):
        return _Field(value,self.d*first[:,None],
                      self.h*first[:,None,None]+self.d[:,:,None]*self.d[:,None,:]*second[:,None,None])


def skew(v):
    """Return the matrix of the cross product with each input row."""
    A=np.zeros((len(v),3,3))
    A[:,0,1],A[:,1,2],A[:,2,0]=-v[:,2],-v[:,0],-v[:,1]
    return A-A.transpose(0,2,1)


def exponential(spin):
    """Finite rotations for accepted iterations, including zero increments."""
    length=np.linalg.norm(spin,axis=1)
    J=skew(spin)
    one=np.sinc(length/math.pi)
    two=.5*np.sinc(length/(2.*math.pi))**2
    return np.eye(3)+one[:,None,None]*J+two[:,None,None]*(J@J)


def _vector(x):
    return [_Field(x[:,i],np.broadcast_to(np.eye(9)[i],(len(x),9)),np.zeros((len(x),9,9)))
            for i in range(3)]


def _rotated(x,offset):
    """Exact derivatives of exp(spin) @ x at zero incremental spin."""
    identity=np.eye(3)
    dt=-skew(x)
    interval=slice(offset,offset+3)
    result=[]
    for i in range(3):
        g,h=np.zeros((len(x),9)),np.zeros((len(x),9,9))
        g[:,interval]=dt[:,i]
        mixed=identity[i][None,:,None]*x[:,None,:]
        h[:,interval,interval]=.5*(mixed+mixed.transpose(0,2,1))-x[:,i,None,None]*identity
        result.append(_Field(x[:,i],g,h))
    return result


def _dot(a,b):
    return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]


def _cross(a,b):
    return [a[i]*b[j]-a[j]*b[i] for i,j in ((1,2),(2,0),(0,1))]


def _normalise(v):
    q=_dot(v,v)
    if np.any(q.v<1.e-18):
        raise RotationError("Coincident beam ends or an undefined local section direction")
    r=q.v**-.5
    inv=q.compose(r,-.5*r**3,.75*r**5)
    return [x*inv for x in v]


def _scale(cosine):
    """Return theta/sin(theta) and derivatives in a smooth chart about zero.

    The recurrence for theta/sin(theta) as a function of 1-cos(theta)
    follows by differentiating the identity sin(theta) f = theta.
    """
    c=cosine.v
    if np.any(c<=0.) or np.any(c>1.+1.e-10):
        raise RotationError("Subdivide beams to keep relative end rotations below a right angle")
    small=c>.97
    result,first,second=np.zeros((3,len(c)))
    if np.any(small):
        t=1.-c[small]
        a,b,d=np.zeros((3,len(t)))
        coefficient=1.
        for n in range(12):
            a+=coefficient*t**n
            if n>=1:
                b+=coefficient*n*t**(n-1)
            if n>=2:
                d+=coefficient*n*(n-1)*t**(n-2)
            coefficient*=(n+1)/(2*n+3)
        result[small],first[small],second[small]=a,-b,d
    if np.any(~small):
        z=c[~small]
        denominator=1.-z*z
        a=np.arccos(z)/np.sqrt(denominator)
        b=(1.-z*a)/denominator
        d=(a-3.*z*b)/denominator
        result[~small],first[~small],second[~small]=a,-b,d
    return cosine.compose(result,first,second)


def _log(frame,orientation):
    matrix=[[_dot(a,b) for b in orientation] for a in frame]
    trace=matrix[0][0]+matrix[1][1]+matrix[2][2]
    c=_Field((trace.v-1.)*.5,trace.d*.5,trace.h*.5)
    factor=_scale(c)*.5
    return [(matrix[i][j]-matrix[j][i])*factor for i,j in ((2,1),(0,2),(1,0))]


def rows(values):
    return np.column_stack([v.v for v in values])


def relative(chords,left,right):
    """Current triad and two local rotation vectors about that triad.

    Each orientation has material basis vectors in its rows. The mean local
    z axis fixes the orientation of the plane normal to the current chord.
    """
    i=[_rotated(v,3) for v in left.transpose(1,0,2)]
    j=[_rotated(v,6) for v in right.transpose(1,0,2)]
    x=_normalise(_vector(chords))
    y=_normalise(_cross([a+b for a,b in zip(i[2],j[2])],x))
    z=_cross(x,y)
    frame=(x,y,z)
    local=_log(frame,i)+_log(frame,j)
    values=rows(local)
    grad=np.stack([v.d for v in local],axis=1)
    hess=np.stack([v.h for v in local],axis=1)
    return np.stack([rows(v) for v in frame],axis=1),values,grad,hess
