"""Convex bounds on vector-valued Bernstein curves over a closed unit interval."""
from __future__ import annotations

import math

from .analysis import AnalysisError


def bernstein(coefficients):
    """Convert vector power coefficients to controls of the same degree."""
    order = len(coefficients)-1
    return tuple(tuple(math.fsum(row[j]*math.comb(i,j)/math.comb(order,j) for j in range(i+1))
                       for row in zip(*coefficients)) for i in range(order+1))


def _split(control):
    left,right = [control[0]],[control[-1]]
    while len(control)>1:
        control = tuple(tuple((x+y)/2 for x,y in zip(a,b))
                        for a,b in zip(control,control[1:]))
        left.append(control[0])
        right.append(control[-1])
    return tuple(left),tuple(reversed(right))


def hull_maximum(control,objective,tolerance):
    """Return a lower estimate, an upper bound and the number of tested intervals.

    The objective must be convex on the control hull, e.g. a norm or a linear
    functional. Its value anywhere on a subcurve is then no larger than the
    maximum at that subcurve's controls. Roundoff is outside the bound.
    """
    first,last = objective(control[0]),objective(control[-1])
    best,where = max((first,0.),(last,1.))
    upper = best
    queue = [(0.,1.,control,max(map(objective,control)))]
    count = 0
    while queue:
        count += 1
        if count>32768:
            raise AnalysisError("The polynomial search exceeded its subdivision limit")
        start,end,points,bound = queue.pop()
        if bound<=best+tolerance:
            upper = max(upper,bound)
            continue
        mid = (start+end)/2
        left,right = _split(points)
        current = objective(left[-1])
        if current>best:
            best,where = current,mid
        lo = (start,mid,left,max(map(objective,left)))
        hi = (mid,end,right,max(map(objective,right)))
        queue.extend((lo,hi) if lo[-1]<=hi[-1] else (hi,lo))
    return where,best,upper,count
