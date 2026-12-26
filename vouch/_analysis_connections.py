"""Planar elastic bolt and weld groups, without prescriptive design values."""
from __future__ import annotations

import math
from itertools import combinations

from .analysis import AnalysisError, _finite, _ids, _number, _vector
from ._analysis_loads import _keys, _label


def _actions(action, centre):
    _keys(action, ("xy_m", "force_N", "couple_Nm", "source"))
    _label(action["source"], "action source")
    x, y = _vector(action["xy_m"], 2, "point of action")
    fx, fy = _vector(action["force_N"], 2, "force_N")
    couple = _number(action["couple_Nm"], "couple_Nm")
    return fx, fy, couple+(x-centre[0])*fy-(y-centre[1])*fx


def _sum(actions, target):
    balance = []
    for row, expected in zip(zip(*actions), target):
        diff = math.fsum((*row, -expected))
        if abs(diff) > 1e-9*max(1., math.fsum(map(abs, row)), abs(expected)):
            raise AnalysisError("Connection group failed equilibrium")
        balance.append(diff)
    return balance


def _centroid(records):
    if len(records) == 1:
        # Preserve exact coincidence of a single fastener and a direct force.
        return records[0]
    total = math.fsum(weight for weight, x, y in records)
    x0 = math.fsum(weight*x for weight, x, y in records)/total
    y0 = math.fsum(weight*y for weight, x, y in records)/total
    return total, x0, y0


def bolt_group(plate, bolts, action, bearing_criterion=None):
    """Elastic shear on a rigid rectangular plate with declared fastener weights."""
    _keys(plate, ("size_m", "thickness_m"))
    w, h = _vector(plate["size_m"], 2, "plate size")
    t = _number(plate["thickness_m"], "plate thickness", positive=True)
    if min(w, h) <= 0:
        raise AnalysisError("Plate dimensions must be positive")
    bearing_limit = None
    if bearing_criterion is not None:
        _keys(bearing_criterion, ("source", "limit_Pa"))
        _label(bearing_criterion["source"], "plate bearing limit source")
        bearing_limit = _number(bearing_criterion["limit_Pa"], "plate bearing limit", positive=True)
    _ids(bolts, "bolts")
    if not 1 <= len(bolts) <= 256:
        raise AnalysisError("Specify 1 to 256 fasteners")
    details = {}
    for key, bolt in sorted(bolts.items()):
        _keys(bolt, ("xy_m", "diameter_m", "hole_diameter_m", "relative_stiffness", "source"),
              ("shear_limit_N",))
        _label(bolt["source"], "fastener data source")
        x, y = _vector(bolt["xy_m"], 2, "bolt location")
        d = _number(bolt["diameter_m"], "bolt diameter", positive=True)
        hole = _number(bolt["hole_diameter_m"], "hole diameter", positive=True)
        k = _number(bolt["relative_stiffness"], "relative shear stiffness", positive=True)
        if hole < d:
            raise AnalysisError("Bolt is larger than its hole")
        ligament = min(w/2-abs(x), h/2-abs(y))-hole/2
        if ligament <= 0:
            raise AnalysisError("A bolt hole reaches the plate edge")
        limit = None
        if "shear_limit_N" in bolt:
            limit = _number(bolt["shear_limit_N"], "bolt shear limit", positive=True)
        details[key] = dict(x=x, y=y, d=d, hole=hole, stiffness=k, limit=limit, edge=ligament)
    for a, b in combinations(details.values(), 2):
        if math.hypot(a["x"]-b["x"], a["y"]-b["y"]) <= (a["hole"]+b["hole"])/2:
            raise AnalysisError("Fastener holes touch or overlap")
    weights = [(row["stiffness"], row["x"], row["y"]) for row in details.values()]
    total, cx, cy = _centroid(weights)
    polar = math.fsum(k*((x-cx)**2+(y-cy)**2) for k, x, y in weights)
    fx, fy, torque = _actions(action, (cx, cy))
    if len(weights) == 1:
        polar = 0.
    if torque and not polar:
        raise AnalysisError("A single fastener cannot carry in-plane torsion in this model")
    rates = torque/polar if polar else 0.
    results, balance = {}, []
    for key, row in details.items():
        dx, dy = row["x"]-cx, row["y"]-cy
        k = row["stiffness"]
        px, py = k*(fx/total-rates*dy), k*(fy/total+rates*dx)
        demand = math.hypot(px, py)
        bearing = demand/(row["d"]*t)
        balance.append([px, py, dx*py-dy*px])
        results[key] = {
            "xy_m": [row["x"], row["y"]], "demand_N": [px, py], "resultant_N": demand,
            "clear_edge_m": row["edge"], "nominal_bearing_Pa": bearing,
            "shear_ratio": demand/row["limit"] if row["limit"] else None,
            "bearing_ratio": bearing/bearing_limit if bearing_limit else None,
        }
    voids = math.fsum(math.pi*row["hole"]**2/4 for row in details.values())
    return _finite({
        "review_required": True, "centre_xy_m": [cx, cy], "applied_torque_Nm": torque,
        "equilibrium_error_N_N_Nm": _sum(balance, (fx, fy, torque)),
        "net_plate_volume_m3": t*(w*h-voids), "bolts": results,
        "scope": "In-plane elastic shear only. Rigid plate and specified relative stiffness. "
                 "The pressure uses projected shank area. No tension, slip, prying, fatigue, "
                 "tear-out, block shear, anchors or code resistance check.",
    })


def _overlap(a, b):
    """Reject overlapping collinear weld centre lines, allowing shared endpoints."""
    x0, y0 = a["start"]
    dx, dy = a["end"][0]-x0, a["end"][1]-y0
    L = a["length"]
    points = [(x-x0, y-y0) for x, y in (b["start"], b["end"])]
    if any(abs(x*dy-y*dx) > 1e-12*L*L for x, y in points):
        return False
    left, right = sorted((x*dx+y*dy)/L for x, y in points)
    return min(right, L)-max(left, 0.) > 1e-12*L


def weld_group(welds, action, criterion=None):
    """Planar elastic weld-line model with an explicit effective throat per segment."""
    limit = None
    if criterion is not None:
        _keys(criterion, ("source", "limit_Pa"))
        _label(criterion["source"], "weld criterion source")
        limit = _number(criterion["limit_Pa"], "weld stress criterion", positive=True)
    _ids(welds, "welds")
    if not 1 <= len(welds) <= 256:
        raise AnalysisError("Specify 1 to 256 weld segments")
    segments = {}
    weights = []
    for key, row in sorted(welds.items()):
        _keys(row, ("start_m", "end_m", "effective_throat_m", "source"))
        _label(row["source"], "weld source")
        a = _vector(row["start_m"], 2, "start_m")
        b = _vector(row["end_m"], 2, "end_m")
        throat = _number(row["effective_throat_m"], "effective throat", positive=True)
        L = math.dist(a, b)
        if L < 1e-9:
            raise AnalysisError("Weld line is too short")
        x, y = (a[0]+b[0])/2, (a[1]+b[1])/2
        weights.append((L*throat, x, y))
        segments[key] = dict(start=a, end=b, centre=(x, y), length=L, area=L*throat)
    if any(_overlap(a, b) for a, b in combinations(segments.values(), 2)):
        raise AnalysisError("Overlapping weld lines")
    area, cx, cy = _centroid(weights)
    polar = math.fsum(row["area"]*(row["length"]**2/12 + math.dist(row["centre"], (cx, cy))**2)
                      for row in segments.values())
    fx, fy, torque = _actions(action, (cx, cy))
    results, actions = {}, []
    for key, row in segments.items():
        endpoints = []
        # Simpson integration independently sums line forces and their moments.
        for factor, location in ((1, row["start"]), (4, row["centre"]), (1, row["end"])):
            dx, dy = location[0]-cx, location[1]-cy
            sx, sy = fx/area-torque*dy/polar, fy/area+torque*dx/polar
            increment = row["area"]*factor/6
            actions.append((sx*increment, sy*increment, (dx*sy-dy*sx)*increment))
            if factor == 1:
                endpoints.append(dict(xy_m=list(location), stress_Pa=[sx, sy],
                                      resultant_Pa=math.hypot(sx, sy)))
        peak = max(r["resultant_Pa"] for r in endpoints)
        results[key] = {"length_m": row["length"], "area_m2": row["area"], "ends": endpoints,
                        "peak_Pa": peak, "stress_ratio": peak/limit if limit else None}
    return _finite({
        "review_required": True, "centre_xy_m": [cx, cy], "applied_torque_Nm": torque,
        "equilibrium_error_N_N_Nm": _sum(actions, (fx, fy, torque)),
        "total_effective_area_m2": area, "polar_m4": polar, "welds": results,
        "scope": "Linear in-plane weld-line stress with uniform stiffness per effective area. "
                 "No out-of-plane bending, weld direction factors, end reductions or fatigue check.",
    })
