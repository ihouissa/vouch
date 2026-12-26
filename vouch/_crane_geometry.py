"""Conservative bounds for synthetic station and assembly motion studies in project metres."""
from dataclasses import dataclass
from functools import cached_property
from itertools import product
from math import dist,hypot,ulp

from ._coordination import _axes
from ._exchange_geometry import IDENTITY,cross,dot,transform

ZERO = (0.,0.,0.)


def plus(a,b):
    return tuple(x+y for x,y in zip(a,b))


def minus(a,b):
    return tuple(x-y for x,y in zip(a,b))


def lerp(a,b,fraction):
    return tuple(x+fraction*(y-x) for x,y in zip(a,b))


@dataclass(frozen=True)
class Box:
    center: tuple
    half: tuple
    axes: tuple = IDENTITY

    @classmethod
    def body(cls,body):
        if body.shape=="swept_disk":
            raise ValueError("Use explicit prism envelopes for bent bars in a motion trial")
        x,y,z = body.size
        u,v,w = (d*z for d in body.extrusion_axis)
        # Include the entire profile rectangle and any vertex that lies just
        # outside its nominal extents within the polygon input tolerance.
        a,b = 0.,0.
        if body.shape=="polygon":
            xs,ys = zip(*body.profile)
            a,b = min(a,*xs),min(b,*ys)
            x,y = max(x,*xs),max(y,*ys)
        center = transform(body.origin,body.axes,((x+a+u)/2,(y+b+v)/2,w/2))
        return cls(center,((x-a+abs(u))/2,(y-b+abs(v))/2,abs(w)/2),body.axes)

    def translated(self,offset):
        return Box(plus(self.center,offset),self.half,self.axes)

    @cached_property
    def corners(self):
        return tuple(transform(self.center,self.axes,p) for p in product(*[(-h,h) for h in self.half]))

    def radius(self,normal):
        return sum(abs(dot(a,normal))*h for a,h in zip(self.axes,self.half))

    @cached_property
    def extents(self):
        return tuple(self.radius(n) for n in IDENTITY)

    @cached_property
    def error(self):
        return max(1.e-9,8*max(map(ulp,self.center)))


def sweep(moving,delta,fixed,buffer):
    """Overlap interval of two oriented boxes during one constant translation.

    Each axis permits a closed interval of path fractions. Add the supplied
    distance in metres to each projected width. Near-contact and uncertain
    cases remain review candidates. No time sampling or positive clearance claim.
    """
    offset = minus(moving.center,fixed.center)
    extra = buffer+moving.error+fixed.error
    for i in range(3):
        width = moving.extents[i]+fixed.extents[i]+extra
        if max(offset[i],offset[i]+delta[i]) < -width or min(offset[i],offset[i]+delta[i]) > width:
            return None
    lower,upper = 0.,1.
    directions = [cross(a,b) for a,b in product(moving.axes,fixed.axes)]
    for axis in _axes([*moving.axes,*fixed.axes,*directions]):
        width = moving.radius(axis)+fixed.radius(axis)+extra
        base,speed = dot(offset,axis),dot(delta,axis)
        if max(base,base+speed)<-width or min(base,base+speed)>width:
            return None
        if abs(speed)<1.e-15:
            continue
        first,last = sorted(((-width-base)/speed,(width-base)/speed))
        lower,upper = max(lower,first),min(upper,last)
        if lower>upper:
            return None
    return lower,upper


def sphere_hits(center,radius,box,buffer):
    """A whole turn stays in a sphere about the chosen load reference."""
    offset = minus(center,box.center)
    nearest = tuple(max(0.,abs(dot(axis,offset))-box.radius(axis)) for axis in box.axes)
    # The supplied basis can differ slightly from exact orthogonality.
    # The largest absolute Gram row sum bounds the squared projection norm.
    scale = max(sum(abs(dot(a,b)) for a in box.axes) for b in box.axes)**.5
    return hypot(*nearest)<=(radius+buffer+box.error)*scale


def disc_hits(center,radius,depth,box,buffer):
    """Full rotation cylinder against a world-aligned enclosure of an obstacle."""
    extra = buffer+box.error
    offset = minus(center,box.center)
    if abs(offset[2])>depth/2+box.extents[2]+extra:
        return False
    return hypot(*(max(abs(offset[i])-box.extents[i],0.) for i in (0,1)))<=radius+extra


def radial_limits(pivot,start,finish):
    """Exact planar extrema along the straight horizontal reference path."""
    a,b,p = start[:2],finish[:2],pivot[:2]
    delta = minus(b,a)
    length2 = dot(delta,delta)
    fraction = min(1.,max(0.,dot(minus(p,a),delta)/length2)) if length2 else 0.
    first,last = dist(p,a),dist(p,b)
    return dict(pick_radius_m=first,set_radius_m=last,min_radius_m=dist(p,lerp(a,b,fraction)),
                max_radius_m=max(first,last),min_at_fraction=fraction)
