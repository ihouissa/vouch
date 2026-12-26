"""Continuous clearance bounds for piecewise straight and circular bar paths.

All coordinates and radii are local to one concrete host, in metres.
"""
from __future__ import annotations

from dataclasses import dataclass
import heapq
from itertools import combinations
import math

from .analysis import AnalysisError
from ._exchange_geometry import cross, dot


def diff(p, q):
    return (p[0]-q[0], p[1]-q[1], p[2]-q[2])


def shift(p, v, length=1.):
    return (p[0]+v[0]*length, p[1]+v[1]*length, p[2]+v[2]*length)


@dataclass(frozen=True)
class Piece:
    start: tuple
    end: tuple
    tangent: tuple
    inward: tuple = ()
    radius: float = 0.
    angle: float = 0.

    @classmethod
    def bend(cls, start, tangent, inward, radius, angle):
        # Evaluate 1 - cos(theta) without cancellation at small angles.
        end = shift(shift(start, tangent, radius*math.sin(angle)),
                    inward, radius*2*math.sin(angle/2)**2)
        return cls(start, end, tangent, inward, radius, angle)

    def at(self, fraction):
        if not self.angle:
            return shift(self.start, diff(self.end, self.start), fraction), self.tangent
        turn = self.angle*fraction
        c, s = math.cos(turn), math.sin(turn)
        t = tuple(c*u+s*v for u, v in zip(self.tangent, self.inward))
        p = shift(shift(self.start, self.tangent, self.radius*s),
                  self.inward, self.radius*2*math.sin(turn/2)**2)
        return p, t

    def split(self):
        middle, tangent = self.at(.5)
        inward = tuple(math.cos(self.angle/2)*v-math.sin(self.angle/2)*u
                       for u, v in zip(self.tangent, self.inward))
        return (Piece(self.start, middle, self.tangent, self.inward, self.radius, self.angle/2),
                Piece(middle, self.end, tangent, inward, self.radius, self.angle/2))

    def translate(self, offset):
        return Piece(shift(self.start, offset), shift(self.end, offset), self.tangent,
                     self.inward, self.radius, self.angle)

    def sagitta(self):
        return self.radius*2*math.sin(self.angle/4)**2

    def box(self, steel_radius=0.):
        """Exact bounds of a flat-ended disk sweep, including interior extrema."""
        ends = [self.at(0.), self.at(1.)]
        result = []
        for i in range(3):
            checks = ends
            if self.angle:
                turn = math.atan2(-self.tangent[i], self.inward[i]) % math.pi
                if 0. < turn < self.angle:
                    checks = ends+[self.at(turn/self.angle)]
            # Disk offset along i is r sqrt(1-t_i²). Over the arc its two
            # envelopes are monotone in the centre coordinate since R > r.
            def reach(t):
                return steel_radius*math.hypot(t[(i+1)%3], t[(i+2)%3])
            result.append((min(p[i]-reach(t) for p, t in checks),
                           max(p[i]+reach(t) for p, t in checks)))
        return tuple(result)


def union(boxes):
    return tuple((min(b[i][0] for b in boxes), max(b[i][1] for b in boxes)) for i in range(3))


def separation(first, second):
    return math.hypot(*(max(0., a-d, c-b) for (a, b), (c, d) in zip(first, second)))


def _point(p, a, u):
    den = dot(u, u)
    if den == 0.:
        return math.dist(a, p)
    t = min(1., max(0., dot(diff(p, a), u)/den))
    return math.dist(p, shift(a, u, t))


def chord_distance(a, b, c, d):
    """Minimum 3D distance, including collapsed projected chords."""
    u, v, w = diff(b, a), diff(d, c), diff(c, a)
    n = cross(u, v)
    nn = dot(n, n)
    if nn:
        x, y = dot(cross(w, v), n), dot(cross(w, u), n)
        if 0. <= x <= nn and 0. <= y <= nn:
            return abs(dot(w, n))/math.sqrt(nn)
    return min(_point(a, c, v), _point(b, c, v), _point(c, a, u), _point(d, a, u))


def void_distance(a, b, opening):
    """Distance to an infinite through-void in the support's local Z direction."""
    a, b = (a[0], a[1], 0.), (b[0], b[1], 0.)
    if opening.centre is not None:
        return _point((*opening.centre, 0.), a, diff(b, a))
    x, y, u, v = opening.rect
    if any(x <= i <= u and y <= j <= v for i, j, _ in (a, b)):
        return 0.
    corners = [(x, y, 0.), (u, y, 0.), (u, v, 0.), (x, v, 0.)]
    return min(chord_distance(a, b, corners[i-1], corners[i]) for i in range(4))


class Distances:
    """Bound every potentially critical gap, pruning proven-distant boxes."""
    def __init__(self, tolerance):
        self.tolerance = tolerance
        self.splits = 0
        self.tested = 0

    def minimum(self, pairs, radius, cutoff):
        """Bracket a minimum by chord errors. Return None only above cutoff."""
        queue = []
        best = math.inf

        def add(left, right, floor):
            nonlocal best
            self.tested += 1
            if self.tested > 1_000_000:
                raise AnalysisError("The geometry exceeds the clearance search limit. Divide the study.")
            if isinstance(right, Piece):
                distance = chord_distance(left.start, left.end, right.start, right.end)
                err = left.sagitta()+right.sagitta()
            else:
                distance = void_distance(left.start, left.end, right)
                err = left.sagitta()
            low = max(floor, distance-err)-radius
            if low <= min(best, cutoff):
                best = min(best, distance+err-radius)
                heapq.heappush(queue, (low, self.tested, left, right, floor))

        for left, right, floor in pairs:
            if floor-radius <= min(best, cutoff):
                add(left, right, floor)
        while queue:
            low, _, left, right, floor = heapq.heappop(queue)
            if low > cutoff:
                return None
            if best-low <= self.tolerance:
                return min(low, best), best
            # The Hausdorff distance from a circular subarc to its chord
            # bounds the corresponding error in any nearest-point distance.
            if isinstance(right, Piece) and right.sagitta() > left.sagitta():
                left, right = right, left
            if not left.angle:
                raise AnalysisError("Insufficient precision for the requested clearance tolerance")
            self.splits += 1
            if self.splits > 150_000:
                raise AnalysisError("Clearance refinement limit reached. Review the requested tolerance.")
            for sub in left.split():
                add(sub, right, floor)
        return None

    def bars(self, first, second, radius, required, best):
        cutoff = max(required, best)
        if separation(first["box"], second["box"])-radius > cutoff:
            return None
        pairs = ((a, b, separation(x, y)) for a, x in first["pieces"]
                 for b, y in second["pieces"])
        return self.minimum(pairs, radius, cutoff)

    def self_gap(self, path, diameter, best):
        # Adjacent tangent pieces are one continuous sweep. The two tangents
        # of a single simple bend also cannot intersect for 0 < angle <= pi.
        pairs = ((a, b, separation(x, y))
                 for (i, (a, x)), (j, (b, y)) in combinations(enumerate(path["pieces"]), 2)
                 if j-i > 1 and (j-i != 2 or a.angle or b.angle))
        return self.minimum(pairs, diameter, max(0., best))

    def opening(self, path, opening, radius, required, best):
        x, y, u, v = opening.rect
        if opening.centre is not None:
            radius += opening.size[0]/2
            x, y = u, v = opening.centre
        box = ((x, u), (y, v))
        pairs = ((a, opening, separation(b, box)) for a, b in path["pieces"])
        return self.minimum(pairs, radius, max(required, best))
