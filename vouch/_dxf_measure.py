"""Exact horizontal straight and circular boundary measurements in metres."""
from dataclasses import dataclass
from math import atan, atan2, cos, degrees, dist, fsum, hypot, pi, sin, sqrt, tau

_EPS = 1e-8


def _difference(a,b):
    return a[0]-b[0],a[1]-b[1]


def _cross(a,b):
    return a[0]*b[1]-a[1]*b[0]


def _dot(a,b):
    return a[0]*b[0]+a[1]*b[1]


def bounds(points):
    return [list(map(min,zip(*points))),list(map(max,zip(*points)))]


@dataclass(frozen=True)
class Edge:
    a: tuple
    b: tuple
    centre: tuple | None = None
    radius: float = 0.
    start: float = 0.
    sweep: float = 0.

    @classmethod
    def from_bulge(cls,a,b,bulge):
        dx,dy = _difference(b,a)
        length = hypot(dx,dy)
        if length<=_EPS:
            raise ValueError("Polyline contains a zero-length edge")
        if not bulge:
            return cls(a,b)
        if not 1e-10<=abs(bulge)<=1e7:
            raise ValueError("Bulge outside the supported circular range")
        shift = (1/bulge-bulge)/4
        centre = ((a[0]+b[0])/2-shift*dy,(a[1]+b[1])/2+shift*dx)
        radius = length*(1/abs(bulge)+abs(bulge))/4
        if not _EPS<radius<=1e8:
            raise ValueError("Bulge radius outside the supported range")
        return cls(a,b,centre,radius,atan2(a[1]-centre[1],a[0]-centre[0]),4*atan(bulge))

    def at(self,angle):
        return (self.centre[0]+self.radius*cos(angle),self.centre[1]+self.radius*sin(angle))

    def within(self,angle):
        travel = ((angle-self.start) if self.sweep>0 else (self.start-angle))%tau
        return travel<=abs(self.sweep)+_EPS/self.radius or tau-travel<=_EPS/self.radius

    def contains(self,p):
        x,y = _difference(p,self.centre)
        return abs(hypot(x,y)-self.radius)<=_EPS and self.within(atan2(y,x))

    def extrema(self):
        yield self.a
        yield self.b
        if self.centre:
            for a in (0.,pi/2,pi,3*pi/2):
                if self.within(a):
                    yield self.at(a)

    def segment_area(self):
        # The area between a circle and its chord. Keep the sign of
        # the directed sweep. A series avoids cancellation on shallow arcs.
        angle = self.sweep
        delta = (angle**3*(1/6-angle**2/120+angle**4/5040) if abs(angle)<1e-3 else angle-sin(angle))
        return self.radius*self.radius*delta/2


def _along(p,d,k):
    return p[0]+k*d[0],p[1]+k*d[1]


def _straight(a,b):
    u,v = _difference(a.b,a.a),_difference(b.b,b.a)
    w = _difference(b.a,a.a)
    l,m = hypot(*u),hypot(*v)
    det = _cross(u,v)
    if abs(det)<1e-12*l*m:
        if abs(_cross(w,u))>_EPS*l:
            return []
        low,high = sorted((_dot(u,w)/l,_dot(u,_difference(b.b,a.a))/l))
        low,high = max(0.,low),min(l,high)
        if high-low>_EPS:
            raise ValueError("Overlapping straight edges in DXF boundary")
        return [] if low>high+_EPS else [_along(a.a,u,low/l)]
    t,s = _cross(w,v)/det,_cross(w,u)/det
    if -_EPS<=l*t<=l+_EPS and -_EPS<=m*s<=m+_EPS:
        return [_along(a.a,u,t)]
    return []


def _line_arc(line,arc):
    u = _difference(line.b,line.a)
    length = hypot(*u)
    d = (u[0]/length,u[1]/length)
    w = _difference(arc.centre,line.a)
    gap = abs(_cross(w,d))
    if gap>arc.radius+_EPS:
        return []
    half = sqrt(max(0.,(arc.radius-gap)*(arc.radius+gap)))
    k = _dot(w,d)
    result = []
    for t in (k-half,k+half):
        if -_EPS<=t<=length+_EPS:
            p = _along(line.a,d,t)
            if arc.contains(p):
                result.append(p)
    return result


def _arcs(a,b):
    gap = dist(a.centre,b.centre)
    r,s = a.radius,b.radius
    if gap<=_EPS:
        if abs(r-s)>_EPS:
            return []
        start = (a.start+min(0.,a.sweep))%tau
        other = (b.start+min(0.,b.sweep))%tau
        for k in (-tau,0.,tau):
            if min(start+abs(a.sweep),other+k+abs(b.sweep))-max(start,other+k)>_EPS/r:
                raise ValueError("Overlapping circular edges in DXF boundary")
        return [p for p in (a.a,a.b) if b.contains(p)]
    if gap>r+s+_EPS or gap<abs(r-s)-_EPS:
        return []
    dx,dy = _difference(b.centre,a.centre)
    u = dx/gap,dy/gap
    offset = ((r-s)*(r+s)/gap+gap)/2
    half = sqrt(max(0.,(r-offset)*(r+offset)))
    base = _along(a.centre,u,offset)
    candidates = [_along(base,(-u[1],u[0]),d) for d in (-half,half)]
    return [p for p in candidates if a.contains(p) and b.contains(p)]


def _intersections(a,b):
    if not a.centre and not b.centre:
        return _straight(a,b)
    if a.centre and b.centre:
        return _arcs(a,b)
    return _line_arc(b,a) if a.centre else _line_arc(a,b)


def _simple(edges,budget):
    ordered = []
    for i,edge in enumerate(edges):
        (x,y),(u,v) = bounds(list(edge.extrema()))
        ordered.append((x,u,y,v,i))
    active = []
    for x,u,y,v,i in sorted(ordered):
        budget[0] -= len(active)
        if budget[0]<0:
            raise ValueError("Too many candidate edge pairs for one plan")
        active = [entry for entry in active if entry[0]>=x-_EPS]
        for right,low,high,j in active:
            if y>high+_EPS or low>v+_EPS:
                continue
            allowed = []
            if (i+1)%len(edges)==j:
                allowed.append(edges[j].a)
            if (j+1)%len(edges)==i:
                allowed.append(edges[i].a)
            for point in _intersections(edges[i],edges[j]):
                if not any(dist(p,point)<=_EPS for p in allowed):
                    raise ValueError("DXF boundary crosses or touches itself")
        active.append((u,y,v,i))


def polyline(points,bulges,closed,budget):
    if not 2<=len(points)<=8192 or len(points)!=len(bulges):
        raise ValueError("Expected two to 8192 polyline vertices")
    if closed and points[0]==points[-1] and not bulges[-1]:
        points,bulges = points[:-1],bulges[:-1]
    if not closed and bulges[-1]:
        raise ValueError("Unexpected terminal bulge on an open DXF polyline")
    if closed and len(set(map(tuple,points)))!=len(points):
        raise ValueError("Repeated DXF boundary vertex")
    z = points[0][2]
    flat = all(p[2]==z for p in points)
    if not flat and any(bulges):
        raise ValueError("A DXF bulge needs a horizontal plane")
    count = len(points) if closed else len(points)-1
    result = dict(points=points,bulges=bulges,closed=closed,arcs=[],area_m2=None,signed_area_m2=None,
                  elevation_m=z if flat else None)
    pairs = [(points[i],points[(i+1)%len(points)]) for i in range(count)]
    if not flat:
        lengths = [dist(a,b) for a,b in pairs]
        if min(lengths)<=_EPS:
            raise ValueError("Polyline contains a zero-length edge")
        result.update(length_m=fsum(lengths),bounds_m=bounds(points))
        return result
    edges = [Edge.from_bulge(tuple(a[:2]),tuple(b[:2]),k) for (a,b),k in zip(pairs,bulges)]
    if closed:
        _simple(edges,budget)
        origin = edges[0].a
        area = fsum(_cross(_difference(e.a,origin),_difference(e.b,origin))/2+e.segment_area() for e in edges)
        if abs(area)<1e-12:
            raise ValueError("Degenerate closed DXF boundary")
        result.update(area_m2=abs(area),signed_area_m2=area)
    result.update(bounds_m=bounds([(*v,z) for edge in edges for v in edge.extrema()]),
                  length_m=fsum(edge.radius*abs(edge.sweep) if edge.centre else dist(edge.a,edge.b) for edge in edges))
    result["arcs"] = [dict(vertex=i,centre_m=[*edge.centre,z],radius_m=edge.radius,
                           sweep_deg=degrees(edge.sweep),length_m=edge.radius*abs(edge.sweep))
                      for i,edge in enumerate(edges) if edge.centre]
    return result


def circular(point,radius,angles=None):
    if not _EPS<radius<=1e8:
        raise ValueError("Invalid DXF radius")
    x,y,z = point
    result = dict(centre_m=list(point),radius_m=radius,elevation_m=z,closed=angles is None)
    if angles is None:
        return dict(result,area_m2=pi*radius**2,signed_area_m2=None,length_m=tau*radius,
                    bounds_m=[[x-radius,y-radius,z],[x+radius,y+radius,z]])
    start,end = angles
    sweep = (end-start)%tau
    if not 1e-10<sweep<tau-1e-10:
        raise ValueError("A DXF arc needs distinct end angles")
    a = x+radius*cos(start),y+radius*sin(start)
    b = x+radius*cos(end),y+radius*sin(end)
    edge = Edge(a,b,(x,y),radius,start,sweep)
    return dict(result,area_m2=None,signed_area_m2=None,length_m=radius*sweep,start_deg=degrees(start)%360,
                sweep_deg=degrees(sweep),points=[[*a,z],[*b,z]],
                bounds_m=bounds([(*p,z) for p in edge.extrema()]))
