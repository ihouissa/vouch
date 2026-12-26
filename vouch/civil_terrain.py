"""Measured terrain, regular DEM samples and exact-predicate Delaunay TINs.

Globe positions and level datums are declarations, never guessed. The
triangulator works in XY only. Every source elevation remains unchanged.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import dist, fsum, hypot, isqrt
from typing import Iterable

from .civil_geometry import (AREA_EPS, EPS, CivilError, Plane, Polygon, XY, XYZ,
                             area, assert_area, bounds, clip, count, cross, integral,
                             label, mapping, number, on_segment, overlaps, pairs,
                             positive, require, sequence, xy, xyz)

MGA = {f"EPSG:{7800+zone}" for zone in range(49,57)}
MAX_GRID = 100000
MAX_CLOUD = 25000


@dataclass(frozen=True)
class Frame:
    crs: str
    vertical_datum: str
    source: str

    @classmethod
    def read(cls, data):
        require(data.get("units") == "m", "Set units to m for horizontal and vertical coordinates")
        crs = label(data.get("crs"), "crs")
        datum = label(data.get("vertical_datum"), "vertical_datum")
        source = label(data.get("source"), "source")
        require(crs in {"LOCAL", "EPSG:2193"} | MGA, "Use LOCAL, EPSG:2193 or EPSG:7849..7856")
        expected = "AHD" if crs in MGA else "NZVD2016" if crs == "EPSG:2193" else "LOCAL"
        require(datum == expected, f"{crs} study requires vertical_datum {expected}. Reconcile levels first")
        return cls(crs, datum, source)

    def check(self, points: Iterable):
        # Broad sanity windows only. An independent control check remains essential.
        for p in points:
            x, y = p[:2]
            if self.crs == "EPSG:2193":
                require(950000 <= x <= 2200000 and 4500000 <= y <= 6300000,
                        "Check NZTM east/north axis order and survey extent")
            elif self.crs in MGA:
                require(100000 <= x <= 900000 and 5000000 <= y <= 9000000,
                        "Check MGA2020 east/north axis order, zone and survey extent")

    def report(self):
        return dict(crs=self.crs, vertical_datum=self.vertical_datum, source=self.source,
                    units="m", axis_order=["east","north","height"],
                    control_verified=False, distance_basis="grid, no ground scale correction")

    def check_terrain(self, terrain):
        if terrain is not None:
            require((terrain.frame.crs,terrain.frame.vertical_datum)==(self.crs,self.vertical_datum),
                    "Study and terrain coordinate references differ")


def _circle(vertices, face):
    """Integer-scaled circumcentre and squared radius. No floating division."""
    a,b,c = (vertices[i] for i in face)
    if cross(a,b,c)<0:
        face = face[1],face[0],face[2]
        a,b = b,a
    d = 2*cross(a,b,c)
    require(d>0, "Collinear Delaunay cavity edge")
    x1,y1 = b[0]-a[0],b[1]-a[1]
    x2,y2 = c[0]-a[0],c[1]-a[1]
    r1,r2 = x1*x1+y1*y1,x2*x2+y2*y2
    u,v = r1*y2-r2*y1,x1*r2-x2*r1
    return face, d, a[0]*d+u, a[1]*d+v, u*u+v*v


def _hull(points):
    ordered = sorted(p[:2] for p in points)

    def chain(items):
        stack = []
        for p in items:
            while len(stack)>=2 and cross(stack[-2], stack[-1], p)<=0:
                stack.pop()
            stack.append(p)
        return stack[:-1]

    return chain(ordered)+chain(reversed(ordered))


def _integer_xy(points):
    """Lift the exact finite input coordinates to one integer lattice."""
    coords = [[v.as_integer_ratio() for v in p[:2]] for p in points]
    scale = max(d for p in coords for _,d in p)
    return [tuple(x*(scale//d) for x,d in p) for p in coords]


def delaunay(points: list[XYZ]) -> list[tuple[int,int,int]]:
    """Incremental Bowyer-Watson in sorted XY order with a retiring sweep.

    Lift all binary XY coordinates to a common exact dyadic lattice for
    topology only. Points on a shared circle resolve in sorted input order.
    """
    n = count(len(points), "unstructured ground point count", 3, MAX_CLOUD)
    vertices = _integer_xy(points)
    require(len(set(vertices)) == n, "Duplicate XY in triangulation")
    order = sorted(range(n), key=vertices.__getitem__)
    x0,y0 = vertices[order[0]]
    vertices = [(x-x0,y-y0) for x,y in vertices]
    # For distinct lattice points, a nonzero oriented twice-area is at
    # least one. The enclosing vertices must clear all finite circumcircles.
    span = max(max(abs(x),abs(y)) for x,y in vertices)
    extent = 32 * span**3
    vertices.extend([(-extent,-extent),(extent,-extent),(0,extent)])
    active = [_circle(vertices,(n,n+1,n+2))]
    complete = []
    for idx in order:
        x,y = vertices[idx]
        boundary = Counter()
        retained = []
        for record in active:
            face,scale,cx,cy,r2 = record
            dx = x*scale-cx
            if dx>0 and dx*dx>r2:
                if max(face)<n:
                    complete.append(face)
            elif dx*dx+(y*scale-cy)**2 <= r2:
                for a,b in pairs(face):
                    boundary[min(a,b), max(a,b)] += 1
            else:
                retained.append(record)
        require(boundary, "Point outside triangulation cavity")
        for (a,b),copies in boundary.items():
            if copies == 1:
                retained.append(_circle(vertices,(a,b,idx)))
        active = retained
    complete.extend(face for face,*_ in active if max(face)<n)
    require(len({i for face in complete for i in face}) == n,
            "Survey is collinear or has unused points")
    assert_area(area(_hull(points)),fsum(cross(*(points[i] for i in f))/2 for f in complete),
                "Delaunay convex hull")
    return complete


class Index:
    """Coarse bins for candidate triangles. Mathematical clips decide coverage."""
    def __init__(self, boxes):
        self.boxes = boxes
        self.x0 = min(b[0] for b in boxes)
        self.y0 = min(b[1] for b in boxes)
        self.n = max(1, isqrt(len(boxes)//4))
        self.dx = max(EPS,(max(b[2] for b in boxes)-self.x0)/self.n)
        self.dy = max(EPS,(max(b[3] for b in boxes)-self.y0)/self.n)
        self.bins = defaultdict(list)
        self.large = []
        for i,b in enumerate(boxes):
            xs,ys = self._ranges(b)
            if len(xs)*len(ys) > 64:
                self.large.append(i)
                continue
            for x in xs:
                for y in ys:
                    self.bins[x,y].append(i)

    def _ranges(self, b):
        def span(a,z,origin,step):
            return range(max(0,int((a-origin-EPS)/step)),min(self.n-1,int((z-origin+EPS)/step))+1)
        return span(b[0],b[2],self.x0,self.dx),span(b[1],b[3],self.y0,self.dy)

    def candidates(self, b):
        xs,ys = self._ranges(b)
        indices = set(self.large)
        for x in xs:
            for y in ys:
                indices.update(self.bins.get((x,y),()))
        return (i for i in sorted(indices) if overlaps(b, self.boxes[i]))


def _grid(spec):
    mapping(spec,"grid","origin spacing heights")
    x0,y0 = xy(spec.get("origin"), "southwest sample centre")
    dx,dy = (positive(x, "sample spacing") for x in sequence(spec.get("spacing"),"spacing",2,2))
    table = sequence(spec.get("heights"),"grid rows",2,MAX_GRID)
    cols = len(sequence(table[0],"grid columns",2,MAX_GRID))
    require(len(table)*cols <= MAX_GRID, f"Crop grid to {MAX_GRID} samples")
    points, faces = [], []
    for j,row in enumerate(table):
        for i,z in enumerate(sequence(row,"grid row",cols,cols)):
            require(z is not None, "Grid contains NoData. Crop to a complete patch")
            points.append(xyz((x0+i*dx,y0+j*dy,z), "grid sample"))
            if i and j:
                d = j*cols+i
                a,b,c = d-cols-1,d-cols,d-1
                faces.extend([(a,b,d),(a,d,c)])
    return points, faces


def _measured(data):
    source = sequence(data.get("points"),"points",3,MAX_GRID)
    points, unique, remap = [], {}, []
    for idx,raw in enumerate(source):
        p = xyz(raw,f"survey point {idx}")
        k = p[:2]
        if k in unique:
            require(points[unique[k]][2]==p[2], f"Conflicting survey heights at {k}")
        else:
            unique[k] = len(points)
            points.append(p)
        remap.append(unique[k])
    if "faces" not in data:
        return points, delaunay(points), len(source)-len(points),remap
    faces = []
    for raw in sequence(data["faces"],"faces",1,MAX_GRID*2):
        faces.append(tuple(remap[count(v,"zero-based face index",0,len(source)-1)]
                           for v in sequence(raw,"face",3,3)))
    return points, faces, len(source)-len(points),remap


@dataclass(frozen=True)
class Facet:
    polygon: Polygon
    ground: Plane
    face: int

    def samples(self):
        return [(*p,self.ground(p)) for p in self.polygon]


class Terrain:
    """A single measured height per XY within a bounded TIN, with provenance."""
    def __init__(self, data, frame: Frame):
        mapping(data,"survey","points faces grid breaklines vertical_uncertainty_m unavailable")
        if "unavailable" in data:
            reason = label(data["unavailable"],"file error",512)
            raise CivilError(f"Survey file unavailable. {reason}")
        self.frame = frame
        self.grid=None
        self.uncertainty = (number(data["vertical_uncertainty_m"],"vertical uncertainty",0,12000)
                            if "vertical_uncertainty_m" in data else None)
        if "grid" in data:
            require("points" not in data and "faces" not in data, "Choose a grid or point survey")
            self.points, faces = _grid(data["grid"])
            grid=data["grid"]
            self.grid=dict(columns=len(grid["heights"][0]),rows=len(grid["heights"]),
                           spacing=list(grid["spacing"]),origin=list(self.points[0][:2]))
            remap=range(len(self.points))
            self.duplicates = 0
            self.method = "regular samples, SW to NE diagonal"
        else:
            self.points, faces, self.duplicates,remap = _measured(data)
            self.method = ("supplied TIN" if "faces" in data else
                           "unconstrained Delaunay, convex hull, sorted XY ties")
        self.frame.check(self.points)
        self.breaklines=None
        if "breaklines" in data:
            from .civil_breaklines import constrain
            faces,self.breaklines=constrain(self.points,faces,remap,data["breaklines"],"faces" in data)
            self.method=("supplied TIN with checked breaklines" if "faces" in data else
                         "constrained Delaunay with measured breaklines")
        self.faces = []
        self.polygons = []
        self.planes = []
        used = set()
        for face in faces:
            a,b,c = (self.points[i] for i in face)
            if cross(a,b,c)<0:
                b,c = c,b
                face = face[0],face[2],face[1]
            poly = [p[:2] for p in (a,b,c)]
            require(cross(a,b,c)>max(2*AREA_EPS, EPS*max(dist(s,t) for s,t in pairs(poly))),
                    "Degenerate or unresolved TIN triangle")
            self.faces.append(face)
            self.polygons.append(poly)
            self.planes.append(Plane.through(a,b,c))
            used.update(face)
        require(len(used) == len(self.points), "Survey has points unused by any face")
        self.index = Index(list(map(bounds,self.polygons)))
        if "faces" in data or self.breaklines is not None:
            self._validate_topology()

    def _validate_topology(self):
        edges = Counter(tuple(sorted(e)) for f in self.faces for e in pairs(f))
        require(max(edges.values())<=2, "A terrain edge has more than two faces")
        for i,a in enumerate(self.polygons):
            for j in self.index.candidates(self.index.boxes[i]):
                if j>=i:
                    break
                b = self.polygons[j]
                common = set(a) & set(b)
                if len(common)==2:
                    s,t = common
                    pa,pb = next(p for p in a if p not in common),next(p for p in b if p not in common)
                    require(cross(s,t,pa)*cross(s,t,pb)<0, "Overlapping faces share an edge")
                    continue
                require(len(common)<3, "Duplicate terrain face")
                for source,target in ((a,b),(b,a)):
                    for p in source:
                        if p not in common:
                            require(not any(on_segment(s,t,p) for s,t in pairs(target)),
                                    "TIN has a hanging vertex. Split the adjacent triangle")
                require(not clip(a,b), "Overlapping TIN faces")

    def sample(self, point) -> tuple[float,int]:
        p = xy(point)
        for i in self.index.candidates((*p,*p)):
            if all(cross(a,b,p) >= -EPS*dist(a,b) for a,b in pairs(self.polygons[i])):
                return self.planes[i](p),i
        raise CivilError(f"Survey does not cover {p}. No extrapolation")

    def overlay(self, polygon: Polygon) -> list[Facet]:
        """Clip to a convex footprint. Exterior gaps and interior holes fail closed."""
        parts = []
        for i in self.index.candidates(bounds(polygon)):
            part = clip(self.polygons[i],polygon)
            if part:
                parts.append(Facet(part,self.planes[i],i))
        require(parts,"Study area outside survey")
        assert_area(area(polygon),fsum(area(f.polygon) for f in parts),"Survey coverage")
        return parts

    def report(self):
        low,high = min(p[2] for p in self.points),max(p[2] for p in self.points)
        plan = fsum(map(area,self.polygons))
        surface = fsum(area(p)*hypot(1,z.east,z.north) for p,z in zip(self.polygons,self.planes))
        volume = fsum(integral(p,z) for p,z in zip(self.polygons,self.planes))
        result=dict(method=self.method, point_count=len(self.points), triangle_count=len(self.faces),
                    duplicates_removed=self.duplicates, bounds_m=list(bounds(self.points)),
                    min_level_m=low,max_level_m=high,mean_level_m=volume/plan,plan_m2=plan,
                    surface_m2=surface,vertical_uncertainty_m=self.uncertainty,
                    max_edge_m=max(dist(a,b) for p in self.polygons for a,b in pairs(p)))
        if self.breaklines is not None:
            result["breaklines"]=self.breaklines
        return result

    def mesh(self):
        return dict(points=[list(p) for p in self.points],faces=[list(f) for f in self.faces])

    def contours(self, levels):
        """Exact linear isolines. Retain junctions and boundaries of flat facets."""
        values = [number(x,"contour level",-12000,12000)
                  for x in sequence(levels,"contour levels",1,250)]
        require(len(values)==len(set(values)), "Duplicate contour height")
        require(len(values)*len(self.faces)<=10000000, "Reduce contour levels or crop the terrain")
        return [self._contour(z) for z in sorted(values)]

    def _contour(self, level):
        vertices, segments, flat_edges = {}, set(), Counter()
        flat = 0
        for face in self.faces:
            heights = [self.points[i][2] for i in face]
            if not min(heights)<=level<=max(heights):
                continue
            if min(heights)==max(heights):
                flat += 1
                for s,t in pairs(face):
                    flat_edges[tuple(sorted((s,t)))] += 1
                    vertices[s,s] = self.points[s][:2]
                continue
            hits = []
            for s,t in pairs(face):
                a,b = self.points[s],self.points[t]
                if a[2]==level:
                    hits.append((s,s))
                    vertices[s,s] = a[:2]
                elif (a[2]-level)*(b[2]-level)<0:
                    edge = tuple(sorted((s,t)))
                    hits.append(edge)
                    if edge not in vertices:
                        ratio = (level-a[2])/(b[2]-a[2])
                        vertices[edge] = tuple(a[i]+(b[i]-a[i])*ratio for i in (0,1))
            if len(hits)==2:
                segments.add(tuple(sorted(hits)))
        for (a,b),copies in flat_edges.items():
            if copies==1:
                segments.add(((a,a),(b,b)))
        links = defaultdict(set)
        for a,b in segments:
            links[a].add(b)
            links[b].add(a)
        ends = {k for k in links if len(links[k])!=2}
        branches = sum(len(v)>2 for v in links.values())
        lines = []
        for start in sorted(ends)+sorted(set(links)-ends):
            while links[start]:
                keys = [start]
                at = start
                while links[at]:
                    following = min(links[at])
                    links[at].remove(following)
                    links[following].remove(at)
                    keys.append(following)
                    at = following
                    if at in ends or at==start:
                        break
                lines.append([list(vertices[k]) for k in keys])
        return dict(level_m=level,lines=lines,segments=len(segments),
                    flat_faces=flat,junctions=branches)
