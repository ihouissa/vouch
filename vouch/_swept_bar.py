"""Open, flat-ended steel bar envelopes. Ordered 3D lines and tangent circular arcs."""
from dataclasses import dataclass
from functools import cached_property
from math import atan2,ceil,cos,dist,fsum,hypot,isclose,pi,sin

from ._exchange_geometry import CIRCLE_SEGMENTS,IDENTITY,cross,dot,number,vector


def _diff(a,b):
    return tuple(x-y for x,y in zip(a,b))


def _unit(v):
    length = hypot(*v)
    if length<1e-12:
        raise ValueError("Degenerate bar direction")
    return tuple(x/length for x in v)


def _basis(tangent,hint=None):
    if hint is None:
        hint = min(IDENTITY,key=lambda v:abs(dot(v,tangent)))
    v = _unit(cross(tangent,hint))
    return _unit(cross(v,tangent)),v


def _point(value):
    point = vector(value)
    if max(map(abs,point))>1e8:
        raise ValueError("Bar coordinates outside the local model")
    return point


def _pieces(path,radius):
    from ._analysis_bar_clearance import Piece
    if not isinstance(path,(list,tuple)) or not 1<=len(path)<=63:
        raise ValueError("Expected 1 to 63 bar path segments")
    previous = None
    for row in path:
        if not isinstance(row,dict) or row.get("kind") not in ("line","arc"):
            raise ValueError("Expected a straight or circular bar path segment")
        arc = row["kind"]=="arc"
        if set(row)!={"kind","start","end"}|({"mid"} if arc else set()):
            raise ValueError("Invalid bar path fields")
        a,b = _point(row["start"]),_point(row["end"])
        if previous is not None:
            if dist(previous.end,a)>1e-8:
                raise ValueError("Gap in a bar path")
            a = previous.end
        width = dist(a,b)
        if not 1e-6<=width<=1e6:
            raise ValueError("Bar chord outside the supported range")
        along = _unit(_diff(b,a))
        if not arc:
            current = Piece(a,b,along)
        else:
            # The point midway along the arc fixes both the bend plane and
            # the sign of the turn. Work in chord coordinates near the bar.
            mid = _point(row["mid"])
            sag = _diff(_diff(mid,a),tuple(v/2 for v in _diff(b,a)))
            rise = hypot(*sag)
            half = width/2
            if (rise<1e-7 or rise>half+1e-9 or abs(dot(sag,along))>1e-8):
                raise ValueError("A bar arc requires a midpoint and a bend of at most 180 degrees")
            bend = (half**2+rise**2)/(2*rise)
            if not radius+1e-7<=bend<=1e6:
                raise ValueError("Bar bend has an invalid inside radius")
            normal = _unit(cross(along,sag))
            outward = cross(normal,along)
            turn = min(pi,4*atan2(rise,half))
            c,s = cos(turn/2),sin(turn/2)
            tangent = tuple(c*u+s*v for u,v in zip(along,outward))
            inward = tuple(s*u-c*v for u,v in zip(along,outward))
            current = Piece(a,b,tangent,inward,bend,turn)
            if dist(current.at(.5)[0],mid)>1e-8 or dist(current.at(1.)[0],b)>1e-8:
                raise ValueError("Bar arc coordinates do not describe a stable circle")
        if previous and dist(previous.at(1.)[1],current.tangent)>1e-7:
            raise ValueError("Bar path joins must be tangent")
        yield current
        previous = current


def _steps(p):
    return max(1,ceil(p.angle*CIRCLE_SEGMENTS/(2*pi)-1e-10))


@dataclass(frozen=True)
class Bar:
    element: dict
    origin: tuple
    size: tuple
    radius: float
    pieces: tuple
    length: float
    axes = IDENTITY
    shape = "swept_disk"
    profile = ()
    voids = ()
    recesses = ()
    cuts = ()
    annular = False
    round_outer = False
    outer_margin = 0.
    cavity_margin = 0.

    @property
    def id(self):
        return self.element["id"]

    @property
    def area(self):
        return pi*self.radius**2

    @property
    def volume(self):
        return self.area*self.length

    @property
    def face_count(self):
        return 2*CIRCLE_SEGMENTS*(1+sum(map(_steps,self.pieces)))-4

    def _rings(self):
        """Parallel transport around each bend avoids a twist at a plane change."""
        u,v = _basis(self.pieces[0].tangent)
        yield self.pieces[0].start,u,v
        for piece in self.pieces:
            steps = _steps(piece)
            if piece.angle:
                binormal = cross(piece.tangent,piece.inward)
                a,b = dot(u,piece.inward),dot(u,binormal)
            for i in range(1,steps+1):
                p,tangent = piece.at(i/steps)
                if piece.angle:
                    n = cross(binormal,tangent)
                    u = tuple(a*x+b*y for x,y in zip(n,binormal))
                u,v = _basis(tangent,u)
                yield piece.end if i==steps else p,u,v

    @cached_property
    def _mesh(self):
        angles = [2*pi*i/CIRCLE_SEGMENTS for i in range(CIRCLE_SEGMENTS)]
        circle = [(self.radius*cos(a),self.radius*sin(a)) for a in angles]
        points = []
        for centre,u,v in self._rings():
            for x,y in circle:
                points.append(tuple(p+x*i+y*j for p,i,j in zip(centre,u,v)))
        return tuple(points)

    def vertices(self,local=False):
        return [_diff(p,self.origin) for p in self._mesh] if local else list(self._mesh)

    def faces(self):
        n = CIRCLE_SEGMENTS
        end = len(self._mesh)-n
        for i in range(1,n-1):
            yield 0,i+1,i
            yield end,end+i,end+i+1
        for start in range(0,end,n):
            for i in range(n):
                a,b = start+i,start+(i+1)%n
                yield a,b,b+n
                yield a,b+n,a+n

    @cached_property
    def path_bounds(self):
        from ._analysis_bar_clearance import union
        pairs = [(p,p.box()) for p in self.pieces]
        return dict(pieces=pairs,box=union([box for _,box in pairs]))

    @cached_property
    def ifc_frame(self):
        """Keep a planar bar in local XY to avoid nearly coplanar 3D curve fits."""
        bend = next((p for p in self.pieces if p.angle),None)
        if not bend:
            return self.origin,self.axes,False
        z = _unit(cross(bend.tangent,bend.inward))
        a = self.pieces[0].start
        for part in self.element["path"]:
            for key in ("start","end","mid"):
                if key in part and abs(dot(_diff(part[key],a),z))>1e-12:
                    return self.origin,self.axes,False
        line = max(self.pieces,key=lambda p:dist(p.start,p.end) if not p.angle else 0.)
        y = _unit(cross(z,line.tangent))
        return a,(cross(y,z),y,z),True

    def parts(self):
        """Short cylinders for collision review, with a conservative bend error."""
        from ._exchange_geometry import Solid
        r = self.radius
        profile = tuple((r*(1+cos(2*pi*i/CIRCLE_SEGMENTS)),r*(1+sin(2*pi*i/CIRCLE_SEGMENTS)))
                        for i in range(CIRCLE_SEGMENTS))
        for piece in self.pieces:
            steps = _steps(piece)
            angle = piece.angle/steps
            error = piece.radius*2*sin(angle/4)**2+2*r*sin(angle/4)
            a = piece.start
            for i in range(1,steps+1):
                b = piece.end if i==steps else piece.at(i/steps)[0]
                z = _unit(_diff(b,a))
                u,v = _basis(z)
                origin = tuple(p-r*(x+y) for p,x,y in zip(a,u,v))
                yield Solid(self.element,origin,(u,v,z),(2*r,2*r,dist(a,b)),"circle",profile,(),
                            cavity_margin=error,outer_margin=error)
                a = b


def bar_solid(item):
    from ._analysis_bar_clearance import Distances,union
    forbidden = ("origin","axes","size","cylinder","profile","openings","material_layers","section_profile",
                 "section_axis","extrusion_axis")
    if item["type"]!="rebar" or any(k in item for k in forbidden):
        raise ValueError("A swept bar requires a path and diameter without a second body definition")
    diameter = number(item.get("diameter_m"))
    if not 1e-6<=diameter<=1e3:
        raise ValueError("Expected a positive bar diameter")
    pieces = tuple(_pieces(item["path"],diameter/2))
    if dist(pieces[0].start,pieces[-1].end)<1e-6:
        raise ValueError("The bar path must be open")
    length = fsum(p.angle*p.radius if p.angle else dist(p.start,p.end) for p in pieces)
    if not 1e-6<=length<=1e6:
        raise ValueError("Bar length outside the supported range")
    if ("centreline_length_m" in item
            and not isclose(number(item["centreline_length_m"]),length,abs_tol=1e-8,rel_tol=1e-10)):
        raise ValueError("The declared centreline length differs from the bar path")
    box = union([p.box(diameter/2) for p in pieces])
    body = Bar(item,tuple(lo for lo,_ in box),tuple(hi-lo for lo,hi in box),diameter/2,pieces,length)
    if Distances(1e-8).self_gap(body.path_bounds,diameter,0.) is not None:
        raise ValueError("The bar path intersects itself or has unconfirmed self-clearance")
    return body
