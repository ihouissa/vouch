"""Review straight bar layers on rectangular local-coordinate concrete hosts."""
from __future__ import annotations

from collections import Counter
from fractions import Fraction
from itertools import combinations
import math

from .analysis import AnalysisError, _finite, _ids, _number, _vector
from ._analysis_loads import _keys, _label, fingerprint
from ._exchange_geometry import solid, transform


def _distribution(width, diameter, edge, spec):
    """Count bays in exact input decimals before placing the centre lines."""
    available = Fraction(str(width))-Fraction(str(diameter))-sum(Fraction(str(c)) for c in edge)
    if available <= 0:
        raise AnalysisError("No usable width remains between the two edge covers")
    if not isinstance(spec, dict) or len(spec) != 1:
        raise AnalysisError("Specify count or max_spacing_m")
    if "count" in spec:
        count = spec["count"]
    elif "max_spacing_m" in spec:
        spacing = _number(spec["max_spacing_m"], "maximum centre spacing", positive=True)
        count = 1+math.ceil(available/Fraction(str(spacing)))
    else:
        raise AnalysisError("Unknown reinforcement distribution")
    if type(count) is not int or not 2 <= count <= 1200:
        raise AnalysisError("Provide between two and 1200 bars per distributed layer")
    return count, float(available/(count-1))


def _plan_gap(bar, opening):
    """Conservative capsule clearance to a through-opening in the host XY plane."""
    u, v, s, t = opening.rect
    x, y = bar["start_m"][:2]
    a, b = bar["end_m"][:2]
    radius = bar["diameter_m"]/2
    if opening.centre is not None:
        i, j = opening.centre
        return math.hypot(max(0., i-a, x-i), max(0., j-b, y-j))-radius-opening.size[0]/2
    return math.hypot(max(0., u-a, x-s), max(0., v-b, y-t))-radius


def _clearance(a, b):
    """Distance of two axis-aligned segments minus their capsule radii."""
    p, q, s, t = a["start_m"], a["end_m"], b["start_m"], b["end_m"]
    dx = max(0., p[0]-t[0], s[0]-q[0])
    dy = max(0., p[1]-t[1], s[1]-q[1])
    dz = max(0., p[2]-t[2], s[2]-q[2])
    return math.hypot(dx, dy, dz)-(a["diameter_m"]+b["diameter_m"])/2


def _layer(body, label, layer, plane, stock_limit):
    fields = ("direction", "face", "material", "source", "diameter_m", "density_kg_m3",
              "face_cover_m", "end_covers_m", "edge_covers_m", "distribution")
    _keys(layer, fields)
    for key in ("direction", "face", "material", "source"):
        _label(layer[key], "layer "+key)
    if layer["direction"] not in tuple(plane) or layer["face"] not in ("low", "high"):
        raise AnalysisError("Choose one in-plane axis and the low or high host face")
    along = "xyz".index(layer["direction"])
    normal = (1+"xyz".index(plane[1])) % 3
    across = 3-along-normal
    d = _number(layer["diameter_m"], "bar diameter", positive=True)
    density = _number(layer["density_kg_m3"], "bar density", positive=True)
    cover = _number(layer["face_cover_m"], "face cover")
    edge = _vector(layer["edge_covers_m"], 2, "edge covers")
    end = _vector(layer["end_covers_m"], 2, "end covers")
    opposite = body.size[normal]-cover-d
    cut = body.size[along]-sum(end)
    if min(cover, *edge, *end) < 0 or opposite < -1e-12 or min(d, cut) < 1e-6:
        raise AnalysisError("Bar dimensions or covers place reinforcement outside the host")
    count, step = _distribution(body.size[across], d, edge, layer["distribution"])
    level = cover+d/2 if layer["face"] == "low" else body.size[normal]-cover-d/2
    mass = math.pi*d*d/4*density*cut
    cover_min = min(cover, opposite, *edge, *end)
    over = stock_limit is not None and cut > stock_limit+1e-10
    schedule = dict(
        bar_count=count, cut_length_m=cut, total_m=count*cut, spacing_m=step, diameter_m=d,
        centre_level_m=level, material=layer["material"], minimum_cover_m=cover_min,
        mass_kg=count*mass, steel_area_per_m=math.pi*d*d/(4*step),
        exceeds_stock_length=over if stock_limit is not None else None,
        source=layer["source"], direction=layer["direction"], face=layer["face"],
    )
    records, elements = {}, []
    x_axis, y_axis = (along+1) % 3, (along+2) % 3
    for index in range(count):
        start = [0., 0., 0.]
        start[along], start[normal] = end[0], level
        start[across] = edge[0]+d/2+index*step
        finish = start.copy()
        finish[along] = body.size[along]-end[1]
        corner = start.copy()
        corner[x_axis] -= d/2
        corner[y_axis] -= d/2
        uid = f"{body.id}-bar-{label}-{index+1:04}"
        records[uid] = dict(layer=label, start_m=start, end_m=finish, diameter_m=d)
        element = dict(
            id=uid, parent=body.id, type="rebar", material=layer["material"],
            origin=list(transform(body.origin, body.axes, corner)), size=[d, d, cut],
            axes=[list(body.axes[axis]) for axis in (x_axis, y_axis, along)], cylinder=True,
            sources=[layer["source"]], quantities=dict(bars_each=1, reinforcement_m=cut, rebar_kg=mass),
        )
        solid(element)
        elements.append(element)
    return records, elements, schedule


def straight_reinforcement(project_id, host, plane, layers, criteria):
    """Unspliced flat-ended bars in local xy, yz or zx layers.

    Gap checks use circumscribed capsules to avoid missing a potential contact.
    Any geometric conflict preserves the draft schedule and blocks IFC geometry.
    """
    _label(project_id, "project_id")
    try:
        body = solid(host)
    except ValueError as error:
        raise AnalysisError(str(error)) from error
    if body.shape != "rectangle" or host["type"] not in (
            "wall", "slab", "footing", "column", "beam", "pier", "abutment", "pad"):
        raise AnalysisError("Choose a supported rectangular concrete host")
    if plane not in ("xy", "yz", "zx") or (body.voids and plane != "xy"):
        raise AnalysisError("Use xy, yz or zx. Through-openings require the xy layer plane")
    _ids(layers, "reinforcement layers")
    if not 1 <= len(layers) <= 24:
        raise AnalysisError("Specify one to 24 straight bar layers")
    _keys(criteria, ("source", "minimum_cover_m", "minimum_clear_m", "stock_limit_m"))
    _label(criteria["source"], "project detailing criteria")
    cover = _number(criteria["minimum_cover_m"], "minimum cover")
    gap = _number(criteria["minimum_clear_m"], "minimum clearance")
    if min(cover, gap) < 0:
        raise AnalysisError("Cover and clearance cannot be negative")
    stock = criteria["stock_limit_m"]
    if stock is not None:
        stock = _number(stock, "stock length", positive=True)
    schedule, bars, elements = {}, {}, []
    counts, examples, affected = Counter(), [], set()

    def check(kind, first, second, measured, target):
        if measured < target - 1e-10:
            counts[kind] += 1
            affected.add(first)
            if kind == "bar_gap":
                affected.add(second)
            if len(examples) < 128:
                examples.append(dict(kind=kind, first=first, second=second,
                                     measured_m=measured, required_m=target))

    for label, layer in sorted(layers.items()):
        try:
            records, items, totals = _layer(body, label, layer, plane, stock)
        except ValueError as error:
            raise AnalysisError(f"{label}: {error}") from error
        if len(records)+len(bars) > 1200:
            raise AnalysisError("The layout exceeds 1200 bars")
        bars.update(records)
        elements.extend(items)
        schedule[label] = totals
        for key, bar in records.items():
            check("outer_cover", key, body.id, totals["minimum_cover_m"], cover)
            for opening in body.voids:
                check("opening_cover", key, opening.id, _plan_gap(bar, opening), cover)
    closest = None
    for (a, first), (b, second) in combinations(bars.items(), 2):
        measured = _clearance(first, second)
        check("bar_gap", a, b, measured, gap)
        if closest is None or measured < closest["measured_m"]:
            closest = dict(first=a, second=b, measured_m=measured)
    long_layers = [k for k, row in schedule.items() if row["exceeds_stock_length"]]
    result = {
        "review_required": True, "host_sha256": fingerprint(host), "schedule": schedule,
        "host_id": body.id, "plane": plane, "bars": bars, "counts": dict(counts),
        "minimum_bar_gap": closest, "conflicts": examples, "affected_bars": sorted(affected),
        "conflicts_omitted": sum(counts.values())-len(examples),
        "overlength_layers": long_layers, "stock_checked": stock is not None,
        "total_m": math.fsum(row["total_m"] for row in schedule.values()),
        "total_kg": math.fsum(row["mass_kg"] for row in schedule.values()),
        "total_bars": len(bars), "status": "geometry_conflict" if counts else "modelled",
        "scope": "Straight unspliced layers. Cover to outer steel. Gap checks use conservative "
                 "capsules. Cut lengths are geometric continuous lengths only. No bends, lap, "
                 "development, coupler, steel resistance, concrete resistance or compliance check.",
    }
    if not counts:
        result["detail_model"] = dict(project_id=project_id, elements=elements)
    return _finite(result)
