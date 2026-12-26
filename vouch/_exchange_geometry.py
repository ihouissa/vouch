"""Validated local-section extrusions used by every solid exchange format.

The model's origin is the bottom corner of the local bounding box. Local X
and Y define the profile. Local Z is the default direction of extrusion.
"""
from dataclasses import dataclass
from functools import cached_property
from math import cos, dist, hypot, isclose, isfinite, pi, sin, sqrt
from typing import Iterator

IDENTITY = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))
CIRCLE_SEGMENTS = 48
EPS = 1e-7


def number(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise ValueError("Expected a finite number")
    try:
        value = float(value)
    except OverflowError as error:
        raise ValueError("Number outside supported range") from error
    if not isfinite(value):
        raise ValueError("Expected a finite number")
    return value


def vector(value, length=3):
    if not isinstance(value, (tuple, list)) or len(value) != length:
        raise ValueError(f"Expected {length} coordinates")
    return tuple(map(number, value))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    x, y, z = a
    u, v, w = b
    return y*w - z*v, z*u - x*w, x*v - y*u


def normal(a, b, c):
    n = cross(tuple(y-x for x, y in zip(a, b)), tuple(z-x for x, z in zip(a, c)))
    length = sqrt(dot(n, n))
    if not length:
        raise ValueError("Degenerate triangle")
    return tuple(component / length for component in n)


def basis(axes):
    if not isinstance(axes, (list, tuple)) or len(axes) != 3:
        raise ValueError("Expected three local axes")
    x, y, z = map(vector, axes)
    if (any(abs(dot(v, v) - 1) > EPS for v in (x, y, z))
            or abs(dot(x, y)) > EPS or dist(cross(x, y), z) > EPS):
        raise ValueError("Expected orthonormal right-handed axes")
    return x, y, z


def transform(origin, axes, point):
    return tuple(o + sum(v * a[i] for a, v in zip(axes, point))
                 for i, o in enumerate(origin))


def _turn(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def _convex_profile(vertices, dx, dy):
    if not isinstance(vertices, (list, tuple)) or not 3 <= len(vertices) <= 256:
        raise ValueError("Expected a convex profile with 3 to 256 points")
    points = tuple(vector(v, 2) for v in vertices)
    if points[0] == points[-1]:
        points = points[:-1]
    if len(set(points)) != len(points) or len(points) < 3:
        raise ValueError("Repeated or missing profile point")
    for coord, size in zip(zip(*points), (dx, dy)):
        if abs(min(coord)) > EPS or abs(max(coord) - size) > EPS:
            raise ValueError("Profile bounds disagree with size")
    if _turn(*points[:3]) < 0:
        points = points[::-1]
    # Every remaining point must lie strictly to the left of each edge.
    # A same-turn-only check also admits self-intersecting star polygons.
    if any(_turn(a, b, p) <= 0 for a, b in zip(points, points[1:] + points[:1])
           for p in points if p != a and p != b):
        raise ValueError("Profile must be simple and strictly convex")
    return points


@dataclass(frozen=True)
class Opening:
    item: dict
    rect: tuple
    centre: tuple | None = None

    @property
    def id(self):
        return self.item["id"]

    @property
    def size(self):
        x,y,u,v = self.rect
        return (u-x,u-x) if self.centre else (u-x,v-y)

    @property
    def area(self):
        w,h = self.size
        if self.faceted:
            return CIRCLE_SEGMENTS/2*(w/2)**2*sin(2*pi/CIRCLE_SEGMENTS)
        return pi*(w/2)**2 if self.centre else w*h

    @property
    def faceted(self):
        return "facets" in self.item

    def polygon(self):
        """Counterclockwise boundary of the inscribed display polygon."""
        return [a for (_,_,a),_,_ in self.corners()]

    def clearance(self,point,radius):
        """Signed gap of a circular insert to a circular or polygonal bore."""
        offset = tuple(u-v for u,v in zip(point,self.centre))
        if self.faceted:
            limit = self.size[0]/2*cos(pi/CIRCLE_SEGMENTS)-radius
            directions = ((cos(a),sin(a)) for a in
                          ((2*i+1)*pi/CIRCLE_SEGMENTS for i in range(CIRCLE_SEGMENTS)))
            return min((limit-dot(n,offset),n) for n in directions)
        distance = hypot(*offset)
        direction = tuple(x/distance for x in offset) if distance else (1.,0.)
        return self.size[0]/2-radius-distance,direction

    def corners(self):
        """Fill the four corners between a square exclusion and a round bore."""
        if self.centre is None:
            return
        x,y,u,v = self.rect
        cx,cy = self.centre
        r = self.size[0]/2
        tips = [(u,cy),(cx,v),(x,cy),(cx,y),(u,cy)]
        quarter = CIRCLE_SEGMENTS//4
        for n,corner in enumerate(((u,v),(x,v),(x,y),(u,y))):
            arc = [tips[n]]
            for i in range(1,quarter):
                angle = (n*quarter+i)*2*pi/CIRCLE_SEGMENTS
                arc.append((cx+r*cos(angle),cy+r*sin(angle)))
            arc.append(tips[n+1])
            for i,(a,b) in enumerate(zip(arc,arc[1:])):
                # Point order is counterclockwise from the material side.
                yield (corner,b,a), i==0, i==quarter-1


def _openings(element,shape,size):
    records = element.get("openings",[])
    if not isinstance(records,(list,tuple)) or len(records) > 24:
        raise ValueError("Expected at most 24 through-openings")
    if records and (shape != "rectangle" or element["type"] == "space"):
        raise ValueError("A through-opening requires a rectangular physical host")
    result = []
    levels = [[0.,s] for s in size[:2]]

    def snap(value,axis):
        # Avoid a zero-width strip where expressions such as 0.1+0.2 and
        # 0.3 describe the same coordinate on separate openings.
        nearest = min(levels[axis],key=lambda v:abs(value-v))
        if abs(value-nearest) <= EPS:
            return nearest
        if abs(value-nearest) < 1e-6:
            raise ValueError("Opening leaves a strip below the minimum model size")
        levels[axis].append(value)
        return value

    for item in records:
        if (not isinstance(item,dict) or not isinstance(item.get("id"),str)
                or not item["id"].strip() or len(item["id"]) > 255):
            raise ValueError("An opening needs an ID")
        if set(item).difference(("id","origin","size","filling","ifc_guid","sources","cylinder","facets")):
            raise ValueError("Only explicit through-openings are supported")
        if not isinstance(item.get("cylinder",False),bool):
            raise ValueError("A circular opening requires a boolean cylinder flag")
        if "facets" in item and (type(item["facets"]) is not int or item["facets"]!=CIRCLE_SEGMENTS
                                 or item.get("cylinder")):
            raise ValueError(f"Only a {CIRCLE_SEGMENTS}-sided polygonal bore is supported")
        if "filling" in item and (not isinstance(item["filling"],str) or not item["filling"].strip()):
            raise ValueError("Invalid opening fill reference")
        if not isinstance(item.get("sources",[]),list):
            raise ValueError("Expected opening source references")
        x,y = vector(item.get("origin"),2)
        w,h = vector(item.get("size"),2)
        u,v = x+w,y+h
        if min(w,h) < 1e-6 or min(x,y) < -EPS or u > size[0]+EPS or v > size[1]+EPS:
            raise ValueError("Opening outside host bounds")
        x,y,u,v = snap(x,0),snap(y,1),snap(u,0),snap(v,1)
        if min(u-x,v-y) < 1e-6:
            raise ValueError("Opening is below the minimum model size")
        if u-x >= size[0] or v-y >= size[1]:
            raise ValueError("Opening splits the host")
        for prior in result:
            a,b,c,d = prior.rect
            if prior.id == item["id"] or (max(x-c,a-u) < EPS and max(y-d,b-v) < EPS):
                raise ValueError("Repeated, touching or overlapping openings")
        centre = None
        if item.get("cylinder") or "facets" in item:
            if (not isclose(w,h,rel_tol=1e-9) or not isclose(u-x,v-y,abs_tol=1e-10)
                    or min(x,y,size[0]-u,size[1]-v)<1e-6):
                raise ValueError("Circular opening needs equal diameters and a positive edge distance")
            centre = (snap((x+u)/2,0),snap((y+v)/2,1))
        result.append(Opening(item,(x,y,u,v),centre))
    return tuple(result)


@dataclass(frozen=True)
class Solid:
    element: dict
    origin: tuple
    axes: tuple
    size: tuple
    shape: str
    profile: tuple
    voids: tuple
    cavity_margin: float = 0.
    recesses: tuple = ()
    outer_margin: float = 0.
    extrusion_axis: tuple = IDENTITY[2]

    @property
    def cuts(self):
        return self.voids or self.recesses

    @property
    def id(self):
        return self.element["id"]

    @property
    def annular(self):
        return self.shape=="section" and self.element["section_profile"]["shape"] in ("chs","faceted_tube")

    @property
    def round_outer(self):
        return self.shape=="circle" or (self.annular and not self.recesses[0].faceted)

    @property
    def area(self):
        if self.shape == "circle":
            return pi*(self.size[0]/2)**2
        if self.annular:
            wall = self.element["section_profile"]["wall_thickness_m"]
            scale = CIRCLE_SEGMENTS/2*sin(2*pi/CIRCLE_SEGMENTS) if self.recesses[0].faceted else pi
            return scale*wall*(self.size[0]-wall)
        p = self.profile
        gross = sum(a[0]*b[1] - a[1]*b[0] for a, b in zip(p, p[1:] + p[:1]))/2
        return gross - sum(o.area for o in self.cuts)

    @property
    def volume(self):
        return self.area * self.size[2] * self.extrusion_axis[2]

    @cached_property
    def _grid(self):
        # Subdivide both caps at every opening boundary. Adjacent cells
        # share vertices, with side walls only on outer or cut boundaries.
        xs = sorted({0.,self.size[0],*(x for o in self.cuts for x in o.rect[::2]),
                     *(o.centre[0] for o in self.cuts if o.centre)})
        ys = sorted({0.,self.size[1],*(y for o in self.cuts for y in o.rect[1::2]),
                     *(o.centre[1] for o in self.cuts if o.centre)})
        cells = set()
        for i,(a,b) in enumerate(zip(xs,xs[1:])):
            for j,(c,d) in enumerate(zip(ys,ys[1:])):
                if not any(x <= a and b <= u and y <= c and d <= v for x,y,u,v in
                           (opening.rect for opening in self.cuts)):
                    cells.add((i,j))
        return xs,ys,cells

    def _sectors(self):
        outer = self.profile
        inner = self.recesses[0].polygon()
        for i in range(CIRCLE_SEGMENTS):
            j = (i+1)%CIRCLE_SEGMENTS
            yield outer[i],outer[j],inner[j],inner[i]

    def _cap(self):
        if self.annular:
            for a,b,c,d in self._sectors():
                yield a,b,c
                yield a,c,d
            return
        xs,ys,cells = self._grid
        for i,j in sorted(cells):
            a,b,c,d = (xs[i],ys[j]),(xs[i+1],ys[j]),(xs[i+1],ys[j+1]),(xs[i],ys[j+1])
            yield a,b,c
            yield a,c,d
        for opening in self.cuts:
            for (corner,b,a),first,last in opening.corners():
                if not (first or last):
                    yield corner,b,a
                    continue
                # Other openings may subdivide the outer edge of this fan.
                # Match all these vertices to avoid cracks in the cap.
                p,q,apex = (a,corner,b) if first else (corner,b,a)
                if p[0]==q[0]:
                    edge = [(p[0],v) for v in ys if min(p[1],q[1])<=v<=max(p[1],q[1])]
                else:
                    edge = [(u,p[1]) for u in xs if min(p[0],q[0])<=u<=max(p[0],q[0])]
                if edge[0]!=p:
                    edge.reverse()
                for u,v in zip(edge,edge[1:]):
                    yield u,v,apex

    @cached_property
    def _pierced_mesh(self):
        ring,cap,boundary = {},[],{}
        for triangle in self._cap():
            a,b,c = (ring.setdefault(p,len(ring)) for p in triangle)
            cap.append((a,b,c))
            for u,v in ((a,b),(b,c),(c,a)):
                if (v,u) in boundary:
                    del boundary[v,u]
                else:
                    boundary[u,v] = None
        n = len(ring)
        points = [(x,y,z) for z in (0.,self.size[2]) for x,y in ring]
        triangles = [(a,c,b) for a,b,c in cap]+[(a+n,b+n,c+n) for a,b,c in cap]
        for a,b in boundary:
            triangles.extend(((a,b,b+n),(a,b+n,a+n)))
        return points,triangles

    @property
    def face_count(self):
        return len(self._pierced_mesh[1]) if self.cuts else 4*len(self.profile)-4

    def parts(self):
        """Convex pieces for coordination. A cut never acts as a solid."""
        if not self.cuts:
            yield self
            return
        if self.annular:
            scale = 0. if self.recesses[0].faceted else .5*(1-cos(pi/CIRCLE_SEGMENTS))
            for sector in self._sectors():
                xs,ys = zip(*sector)
                x,y = min(xs),min(ys)
                origin = transform(self.origin,self.axes,(x,y,0.))
                size = max(xs)-x,max(ys)-y,self.size[2]
                profile = tuple((u-x,v-y) for u,v in sector)
                yield Solid(self.element,origin,self.axes,size,"polygon",profile,(),
                            cavity_margin=scale*self.recesses[0].size[0],outer_margin=scale*self.size[0])
            return
        xs,ys,cells = self._grid
        pending = set(cells)
        for i,j in sorted(cells):
            if (i,j) not in pending:
                continue
            u,v = i+1,j+1
            while (u,j) in pending:
                u += 1
            while all((k,v) in pending for k in range(i,u)):
                v += 1
            pending.difference_update((k,t) for k in range(i,u) for t in range(j,v))
            origin = transform(self.origin,self.axes,(xs[i],ys[j],0.))
            size = (xs[u]-xs[i],ys[v]-ys[j],self.size[2])
            part = dict(self.element,origin=origin,size=size,openings=[])
            part.pop("section_profile",None)
            part.pop("section_axis",None)
            yield solid(part)
        for opening in self.cuts:
            for triangle,_,_ in opening.corners():
                xx,yy = zip(*triangle)
                x,y = min(xx),min(yy)
                origin = transform(self.origin,self.axes,(x,y,0.))
                size = max(xx)-x,max(yy)-y,self.size[2]
                profile = tuple((u-x,v-y) for u,v in triangle)
                error = 0. if opening.faceted else opening.size[0]/2*(1-cos(pi/CIRCLE_SEGMENTS))
                yield Solid(self.element,origin,self.axes,size,"polygon",profile,(),error)

    def vertices(self, local=False):
        points = (self._pierced_mesh[0] if self.cuts else
                  [(x, y, z) for z in (0., self.size[2]) for x, y in self.profile])
        if self.extrusion_axis!=IDENTITY[2]:
            u,v,w = self.extrusion_axis
            points = [(x+u*z,y+v*z,w*z) for x,y,z in points]
        return points if local else [transform(self.origin, self.axes, p) for p in points]

    def faces(self) -> Iterator[tuple[int, int, int]]:
        """Outward, counter-clockwise triangles in the right-handed basis."""
        if self.cuts:
            yield from self._pierced_mesh[1]
            return
        n = len(self.profile)
        for i in range(1, n-1):
            yield (0, i+1, i)
            yield (n, i+n, i+1+n)
        for i in range(n):
            j = (i+1) % n
            yield (i, j, j+n)
            yield (i, j+n, i+n)


def solid(element):
    if not isinstance(element, dict):
        raise ValueError("Each element must be an object")
    for key in ("id", "type"):
        value = element.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 255:
            raise ValueError(f"Expected element {key} of 1 to 255 characters")
    if "ifc_rebar" in element and element["type"]!="rebar":
        raise ValueError("Only reinforcing bars support reinforcing bar attributes")
    if "path" in element:
        from ._swept_bar import bar_solid
        return bar_solid(element)
    if element["type"]=="rebar" and ("diameter_m" in element or "centreline_length_m" in element):
        raise ValueError("A centreline and diameter require an explicit bar path")
    origin = vector(element.get("origin"))
    axes = basis(element.get("axes", IDENTITY))
    size = vector(element.get("size"))
    dx, dy, dz = size
    if min(size) < 1e-6 or max(size) > 1e6 or max(map(abs, origin)) > 1e8:
        raise ValueError(f"{element['id']}: invalid size or coordinates for local SI model")
    if element.get("cylinder", False) is True:
        if not isclose(dx, dy, rel_tol=1e-9) or element.get("profile") is not None:
            raise ValueError("A cylinder requires equal diameters and no polygon")
        shape = "circle"
        profile = tuple((dx*(1+cos(2*pi*i/CIRCLE_SEGMENTS))/2,
                         dy*(1+sin(2*pi*i/CIRCLE_SEGMENTS))/2)
                        for i in range(CIRCLE_SEGMENTS))
    elif element.get("cylinder", False) is not False:
        raise ValueError("Cylinder flag must be true or false")
    elif element.get("profile") is not None:
        shape = "polygon"
        profile = _convex_profile(element["profile"], dx, dy)
    else:
        shape = "rectangle"
        profile = ((0., 0.), (dx, 0.), (dx, dy), (0., dy))
    voids = _openings(element,shape,size)
    if "extrusion_axis" in element:
        axis = vector(element["extrusion_axis"])
        if (element["type"] not in ("course","pavement","earthworks_fill","deck") or voids
                or "section_profile" in element or "section_axis" in element or "material_layers" in element
                or shape not in ("rectangle","polygon")):
            raise ValueError("An oblique extrusion requires a solid polygonal civil layer")
        if abs(hypot(*axis)-1.)>1e-10 or axis[2]<1e-6 or axis[2]*size[2]<1e-6:
            raise ValueError("Expected a local unit extrusion axis with positive through-thickness")
        return Solid(element,origin,axes,size,shape,profile,voids,extrusion_axis=axis)
    if "section_axis" in element and ("section_profile" not in element or element["section_axis"] not in ("box","centroid")):
        raise ValueError("A section axis requires a section profile and box or centroid")
    if "section_profile" in element:
        from ._section_profiles import recesses
        if shape!="rectangle" or voids or element["type"]=="space" or "material_layers" in element:
            raise ValueError("A section profile needs a clear unlayered physical product")
        items = recesses(element["section_profile"],dx,dy)
        if items[0].get("cylinder") or items[0].get("facets"):
            if items[0].get("facets") and "section_axis" in element:
                raise ValueError("A faceted tube has no analytical section axis")
            centre = (dx/2,dy/2)
            wall = items[0]["origin"][0]
            pieces = (Opening(items[0],(wall,wall,dx-wall,dy-wall),centre),)
            profile = tuple(Opening({},(0.,0.,dx,dy),centre).polygon())
        else:
            pieces = _openings(dict(type=element["type"],openings=items),shape,size)
        return Solid(element,origin,axes,size,"section",profile,(),recesses=pieces)
    return Solid(element,origin,axes,size,shape,profile,voids)


def _check_fill(host,opening,fill):
    if fill.shape=="swept_disk" or fill.extrusion_axis!=IDENTITY[2]:
        raise ValueError("Cannot use a swept bar or oblique layer as a through-opening fill")
    if fill.id == host.id or fill.voids or fill.element["type"] == "space":
        raise ValueError("An opening cannot fill itself or contain a nested opening")
    def local_point(p):
        offset = tuple(u-v for u,v in zip(p,host.origin))
        return tuple(dot(offset,v) for v in host.axes)
    if fill.round_outer:
        radius = fill.size[0]/2
        local = [local_point(transform(fill.origin,fill.axes,(radius,radius,z))) for z in (0.,fill.size[2])]
        # Project the exact radius, including the case where a rectangular
        # opening's edges fall between the display polygon's vertices.
        extents = [radius*hypot(dot(v,fill.axes[0]),dot(v,fill.axes[1])) for v in host.axes]
        xs,ys,zs = [(min(values)-r,max(values)+r) for values,r in zip(zip(*local),extents)]
    else:
        local = [local_point(p) for p in fill.vertices()]
        xs,ys,zs = zip(*local)
    x,y,u,v = opening.rect
    if opening.centre is not None:
        if fill.round_outer:
            if hypot(*cross(fill.axes[2],host.axes[2]))>1e-10:
                raise ValueError("A circular fill must align with the opening direction")
            gap = min(opening.clearance(p[:2],radius)[0] for p in local)
        else:
            gap = min(opening.clearance(p[:2],0.)[0] for p in local)
        if gap < -EPS:
            raise ValueError(f"{fill.id} does not fit circular opening {opening.id}")
    if (min(xs) < x-EPS or max(xs) > u+EPS or min(ys) < y-EPS or max(ys) > v+EPS
            or max(zs) <= 0 or min(zs) >= host.size[2]):
        raise ValueError(f"{fill.id} does not fit opening {opening.id}")


def solids(model, *, allow_reference=False):
    if not isinstance(model, dict) or not isinstance(model.get("elements"), (list, tuple)):
        raise ValueError("Expected a model with an elements list")
    if model.get("issues"):
        raise ValueError("Resolve incomplete model issues before exchange")
    if not model["elements"]:
        # Solid-only callers still require volume. Other consumers can
        # accept a checked alignment or an open terrain surface.
        if allow_reference:
            from ._alignment import alignments
            from ._terrain_exchange import surfaces
            if alignments(model) or surfaces(model):
                return []
        raise ValueError("Cannot exchange an empty model")
    bodies = [solid(element) for element in model["elements"]]
    by_id = {body.id:body for body in bodies}
    if len(by_id) != len(bodies):
        raise ValueError("Duplicate element id")
    openings,filled = set(),set()
    for host in bodies:
        for opening in host.voids:
            if opening.id in by_id or opening.id in openings:
                raise ValueError("Duplicate opening or product identity")
            openings.add(opening.id)
            if fill := opening.item.get("filling"):
                if fill not in by_id or fill in filled:
                    raise ValueError(f"Missing or repeated opening fill {fill}")
                _check_fill(host,opening,by_id[fill])
                filled.add(fill)
    return bodies
