"""Metric planar geometry for civil studies. XY always means east, north.

Subtract local coordinates before products. All clipped polygons are convex
and have counterclockwise winding. Retain source coordinates for output.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import dist, fsum, isfinite
from typing import Callable, Sequence

XY = tuple[float, float]
XYZ = tuple[float, float, float]
Polygon = list[XY]
Field = Callable[[XY], float]
EPS = 1e-8  # metres, numerical coincidence only. Never a survey tolerance.
AREA_EPS = 1e-10


class CivilError(ValueError):
    """Missing, inconsistent or unsupported study data."""


def require(ok, message: str):
    if not ok:
        raise CivilError(message)


def number(value, name: str, low=-1e9, high=1e9) -> float:
    require(type(value) in (int, float) and low <= value <= high and isfinite(value),
            f"{name} must be a finite number in [{low}, {high}]")
    return float(value)


def positive(value, name: str, high=1e9) -> float:
    return number(value, name, 1e-10, high)


def count(value, name: str, low=1, high=100000) -> int:
    require(type(value) is int and low <= value <= high, f"{name} must be an integer in [{low}, {high}]")
    return value


def label(value, name: str, limit=2048) -> str:
    require(isinstance(value, str) and value.strip() == value and 0 < len(value) <= limit
            and all(c.isprintable() for c in value), f"{name} must be text")
    return value


def sequence(value, name: str, low=1, high=100000) -> Sequence:
    require(isinstance(value, (list, tuple)) and low <= len(value) <= high,
            f"{name} must have {low} to {high} entries")
    return value


def mapping(value, name: str, fields: str | None = None) -> dict:
    require(isinstance(value, dict) and all(isinstance(k, str) for k in value),
            f"{name} must be an object")
    if fields is not None:
        extra = set(value) - set(fields.split())
        if extra:
            raise CivilError(f"Unsupported {name} fields {sorted(extra)}")
    return value


def named(items, name: str, maximum=100):
    seen = set()
    for item in sequence(items, name, 0, maximum):
        ident = label(mapping(item, name).get("id"), f"{name} id", 100)
        require(ident not in seen, f"Duplicate {name} id {ident}")
        seen.add(ident)
        yield ident, item


def xy(value, name="XY") -> XY:
    a, b = sequence(value, name, 2, 2)
    return number(a, f"{name} east"), number(b, f"{name} north")


def xyz(value, name="XYZ") -> XYZ:
    a, b, z = sequence(value, name, 3, 3)
    return *xy((a, b), name), number(z, f"{name} level", -12000, 12000)


def cross(a, b, c):
    """Oriented twice-area ABC, independent of the remote grid origin."""
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def pairs(ring):
    return zip(ring, ring[1:] + ring[:1])


def fan(poly):
    for i in range(1, len(poly)-1):
        yield poly[0], poly[i], poly[i+1]


def area(poly):
    return fsum(cross(*tri) for tri in fan(poly)) * .5


def on_segment(a, b, p):
    return (abs(cross(a,b,p)) <= EPS*dist(a,b)
            and all(min(i,j)-EPS <= k <= max(i,j)+EPS for i,j,k in zip(a,b,p)))


def intersect(a, b, c, d):
    if on_segment(a,b,c) or on_segment(a,b,d) or on_segment(c,d,a) or on_segment(c,d,b):
        return True
    return cross(a,b,c)*cross(a,b,d) < 0 and cross(c,d,a)*cross(c,d,b) < 0


def ring(coords, name="boundary", *, convex=False) -> Polygon:
    """Open or closed simple ring. Reject repeated corners and ambiguous bends."""
    points = [xy(p, name) for p in sequence(coords, name, 3, 512)]
    if points[0] == points[-1]:
        points.pop()
    require(len(set(points)) == len(points) >= 3, f"Repeated {name} vertex")
    edges = list(pairs(points))
    for i, (a,b) in enumerate(edges):
        require(dist(a,b) > EPS, f"Short {name} edge")
        require(abs(cross(points[i-1],a,b)) > EPS*(dist(points[i-1],a)+dist(a,b)),
                f"Collinear or reversed {name} edges")
        for j in range(i+2, len(edges)):
            if i or j < len(edges)-1:
                require(not intersect(a,b,*edges[j]), f"Self-intersecting {name}")
    require(abs(area(points)) > AREA_EPS, f"Degenerate {name}")
    if area(points) < 0:
        points = points[:1] + points[:0:-1]
    if convex:
        require(all(cross(points[i-1], a, b) > 0 for i,(a,b) in enumerate(pairs(points))),
                f"{name} must be convex")
    return points


def partition(poly: Polygon) -> list[Polygon]:
    """One convex polygon or a non-overlapping ear triangulation of a simple ring."""
    if all(cross(poly[i-1], a, b) > 0 for i,(a,b) in enumerate(pairs(poly))):
        return [poly]
    rest = poly[:]
    parts = []
    while len(rest)>3:
        for i,b in enumerate(rest):
            a, c = rest[i-1], rest[(i+1) % len(rest)]
            tri = [a,b,c]
            if area(tri) <= AREA_EPS:
                continue
            if any(all(cross(s,t,p) >= -EPS*dist(s,t) for s,t in pairs(tri))
                   for p in rest if p not in tri):
                continue
            parts.append(tri)
            rest.pop(i)
            break
        else:
            raise CivilError("Ambiguous boundary triangulation")
    parts.append(rest)
    assert_area(area(poly), fsum(map(area, parts)), "boundary triangulation")
    return parts


def assert_area(expected, actual, name):
    require(abs(expected-actual) <= max(1e-8, expected*2e-8),
            f"{name} area mismatch. Expected {expected:.10g} m², obtained {actual:.10g} m²")


def side(a: XY, b: XY) -> Field:
    """Signed distance to a directed edge, positive on its left."""
    length = dist(a,b)
    require(length > EPS, "Zero length clipping edge")
    return lambda p: cross(a,b,p)/length


def line_interval(polygon: Polygon, start: XY, end: XY):
    """Parameter range of a directed segment in a convex polygon."""
    lo,hi = 0.,1.
    for s,t in pairs(polygon):
        field = side(s,t)
        p,q = field(start),field(end)
        if p < -EPS and q < -EPS:
            return None
        if p < -EPS:
            lo = max(lo,p/(p-q))
        elif q < -EPS:
            hi = min(hi,p/(p-q))
    return (lo,hi) if hi>lo else None


def valid(poly):
    cleaned = []
    for p in poly:
        if not cleaned or dist(p,cleaned[-1]) > EPS:
            cleaned.append(p)
    if len(cleaned)>1 and dist(cleaned[0], cleaned[-1]) <= EPS:
        cleaned.pop()
    return cleaned if area(cleaned) > AREA_EPS else []


def split(poly: Polygon, field: Field, tolerance=EPS) -> tuple[Polygon, Polygon]:
    """Partition a convex polygon at an affine zero contour. Coplanar goes first."""
    values = [field(p) for p in poly]
    if not poly or min(values) >= -tolerance:
        return poly, []
    if max(values) <= tolerance:
        return [], poly
    inside, outside = [], []
    for i,b in enumerate(poly):
        a = poly[i-1]
        da, db = values[i-1], values[i]
        if da*db < 0:
            t = da/(da-db)
            pt = (a[0]+(b[0]-a[0])*t, a[1]+(b[1]-a[1])*t)
            inside.append(pt)
            outside.append(pt)
        if db >= 0:
            inside.append(b)
        if db <= 0:
            outside.append(b)
    return valid(inside), valid(outside)


def clip(poly: Polygon, boundary: Polygon) -> Polygon:
    """Intersection of counterclockwise convex rings."""
    for a,b in pairs(boundary):
        poly, _ = split(poly, side(a,b))
        if not poly:
            break
    return poly


def subtract(poly: Polygon, boundary: Polygon) -> list[Polygon]:
    """Disjoint convex pieces of poly outside another convex ring."""
    pieces = []
    for a,b in pairs(boundary):
        poly, out = split(poly, side(a,b))
        if out:
            pieces.append(out)
        if not poly:
            break
    return pieces


def integral(poly: Polygon, field: Field) -> float:
    """Integral of an affine field, by triangle vertex means."""
    return fsum(cross(*tri)*fsum(map(field, tri))/6 for tri in fan(poly))


def bounds(vertices):
    xs, ys = zip(*(v[:2] for v in vertices))
    return min(xs), min(ys), max(xs), max(ys)


def overlaps(a,b):
    return a[0] <= b[2]+EPS and a[1] <= b[3]+EPS and b[0] <= a[2]+EPS and b[1] <= a[3]+EPS


@dataclass(frozen=True)
class Plane:
    """z = reference elevation plus east and north rise per metre."""
    at: XY
    level: float
    east: float = 0.
    north: float = 0.

    def __call__(self, p):
        return self.level + self.east*(p[0]-self.at[0]) + self.north*(p[1]-self.at[1])

    @classmethod
    def through(cls, a: XYZ, b: XYZ, c: XYZ):
        det = cross(a,b,c)
        require(abs(det)>2*AREA_EPS, "Degenerate surface triangle")
        dx = ((b[2]-a[2])*(c[1]-a[1])-(c[2]-a[2])*(b[1]-a[1]))/det
        dy = ((c[2]-a[2])*(b[0]-a[0])-(b[2]-a[2])*(c[0]-a[0]))/det
        return cls(a[:2],a[2],dx,dy)

    def shift(self, change: float):
        return Plane(self.at,self.level+change,self.east,self.north)
