"""Parametric reinforcement paths and continuous geometric checks in local SI axes."""
from __future__ import annotations

from collections import Counter
from itertools import combinations
import math

from .analysis import AnalysisError, _finite, _ids, _number, _vector
from ._analysis_bar_clearance import Distances, Piece, shift, union
from ._analysis_loads import _keys, _label, fingerprint
from ._exchange_geometry import cross, dot, solid, transform

_HOSTS = ("wall", "slab", "footing", "column", "beam", "pier", "abutment", "pad")


def _length(value, name):
    result = _number(value, name)
    if not 1e-6 <= result <= 1e6:
        raise AnalysisError(f"{name} must be between 1 micrometre and 1000 kilometres")
    return result


def _unit(value, name):
    v = _vector(value, 3, name)
    h = math.hypot(*v)
    if abs(h-1.) > 1e-10:
        raise AnalysisError(f"{name} must be a unit vector")
    return tuple(x/h for x in v)


def _body(host):
    try:
        body = solid(host)
    except ValueError as error:
        raise AnalysisError(str(error)) from error
    if body.shape != "rectangle" or host["type"] not in _HOSTS:
        raise AnalysisError("Choose a rectangular concrete host")
    ids = [body.id] + [v.id for v in body.voids]
    if len(ids) != len(set(ids)):
        raise AnalysisError("Opening and host identifiers must be unique")
    for i, a in enumerate(body.axes):
        _unit(a, "host axis")
        if abs(dot(a, body.axes[i-1])) > 1e-10:
            raise AnalysisError("Check the orthogonality of the host axes")
    return body


def _path(group, diameter):
    point = _vector(group["start_m"], 3, "bar start")
    tangent = _unit(group["direction"], "bar direction")
    if max(map(abs, point)) > 1e6:
        raise AnalysisError("Bar start exceeds the local coordinate range")
    segments = group["segments"]
    if not isinstance(segments, list) or not 1 <= len(segments) <= 31 or len(segments)%2 == 0:
        raise AnalysisError("Provide an odd number of segments between one and 31")
    lengths, pieces = [], []
    for i, step in enumerate(segments):
        if i%2:
            _keys(step, ("kind", "inside_radius_m", "normal", "angle_deg"))
            if step["kind"] != "bend":
                raise AnalysisError("Alternate straight and bend segments")
            normal = _unit(step["normal"], "bend normal")
            if abs(dot(normal, tangent)) > 1e-10:
                raise AnalysisError("The bend normal must be perpendicular to the entering tangent")
            angle = _number(step["angle_deg"], "bend angle")
            if not .01 <= abs(angle) <= 180.:
                raise AnalysisError("Bend angle magnitude must be between 0.01 and 180 degrees")
            radius = _length(step["inside_radius_m"], "inside bend radius")+diameter/2
            turn = math.radians(abs(angle))
            if radius*2*math.sin(turn/4)**2 < 1e-7:
                raise AnalysisError("The bend rise is too small for this geometric model")
            inward = tuple(x*math.copysign(1., angle) for x in cross(normal, tangent))
            curve = Piece.bend(point, tangent, inward, radius, turn)
            tangent = curve.at(1.)[1]
            lengths.append(radius*turn)
        else:
            _keys(step, ("kind", "length_m"))
            if step["kind"] != "line":
                raise AnalysisError("Begin and end with a line and alternate straight and bend segments")
            length = _length(step["length_m"], "straight length")
            curve = Piece(point, shift(point, tangent, length), tangent)
            lengths.append(length)
        pieces.append(curve)
        point = curve.end
    return pieces, lengths


def _path_data(pieces, world=None):
    def put(point):
        return list(point if world is None else transform(world.origin, world.axes, point))
    path = []
    for p in pieces:
        row = dict(kind="line", start=put(p.start), end=put(p.end))
        if p.angle:
            row.update(kind="arc", mid=put(p.at(.5)[0]))
        path.append(row)
    return path


def _detail(body, key, group, pieces, length, mass):
    d = group["diameter_m"]
    element = dict(id=key, parent=body.id, type="rebar", material=group["material"],
                   sources=[group["source"]], quantities=dict(bars_each=1, reinforcement_m=length,
                                                              rebar_kg=mass))
    if len(pieces) == 1:
        z = pieces[0].tangent
        unit = tuple(float(i == min(range(3), key=lambda j: abs(z[j]))) for i in range(3))
        x = cross(unit, z)
        x = tuple(v/math.hypot(*x) for v in x)
        y = cross(z, x)
        corner = shift(shift(pieces[0].start, x, -d/2), y, -d/2)
        axes = [list(transform((0.,)*3, body.axes, v)) for v in (x, y, z)]
        element.update(origin=list(transform(body.origin, body.axes, corner)), size=[d, d, length],
                       axes=axes, cylinder=True)
    else:
        element.update(diameter_m=d, path=_path_data(pieces, body))
    return element


def _group(body, mark, group, criteria, stock, bars, elements, paths, check):
    _keys(group, ("start_m", "direction", "segments", "diameter_m", "material",
                  "density_kg_m3", "source", "distribution"))
    for key in ("source", "material"):
        _label(group[key], key)
    distribution = group["distribution"]
    _keys(distribution, ("count", "last_offset_m"))
    count = distribution["count"]
    offset = _vector(distribution["last_offset_m"], 3, "distribution offset")
    if type(count) is not int or count < 1 or len(bars)+count > 256:
        raise AnalysisError("Provide between one and 256 bars in total")
    if max(map(abs, offset)) > 1e6 or (count == 1) != (not any(offset)):
        raise AnalysisError("Use zero offset for one bar only and keep offsets within the host range")
    density = _number(group["density_kg_m3"], "bar density", positive=True)
    d = _length(group["diameter_m"], "bar diameter")
    pieces, lengths = _path(group, d)
    if count*len(pieces)+sum(len(v["pieces"]) for v in paths.values()) > 2048:
        raise AnalysisError("The path model exceeds 2048 straight and curved segments")
    cut = math.fsum(lengths)
    mass = math.pi*d*d/4*density*cut
    bends = [dict(segment=i+1, inside_radius_m=seg["inside_radius_m"],
                  centreline_radius_m=pieces[i].radius, angle_deg=seg["angle_deg"],
                  arc_length_m=lengths[i]) for i, seg in enumerate(group["segments"]) if i%2]
    inside = min((b["inside_radius_m"] for b in bends), default=None)
    spacing = math.hypot(*offset)/(count-1) if count > 1 else None
    minimum = math.inf
    for index in range(count):
        key = f"{body.id}-bar-{mark}-{index+1:04}"
        if len(key) > 255 or any(key == v.id for v in body.voids):
            raise AnalysisError("A generated bar identifier is too long or conflicts with an opening")
        move = tuple(index*x/max(1, count-1) for x in offset)
        curve = [p.translate(move) for p in pieces]
        steel = union([p.box(d/2) for p in curve])
        cover = min(min(lo, face-hi) for (lo, hi), face in zip(steel, body.size))
        minimum = min(minimum, cover)
        bars[key] = dict(mark=mark, diameter_m=d, offset_m=list(move), minimum_cover_m=cover,
                         steel_bounds_m=[list(interval) for interval in steel])
        nodes = [(p, p.box()) for p in curve]
        paths[key] = dict(box=union([b for _, b in nodes]), pieces=nodes)
        check("outer_cover", key, body.id, (cover, cover), criteria["minimum_cover_m"])
        if inside is not None:
            check("inside_radius", key, mark, (inside, inside), criteria["minimum_inside_radius_m"])
        elements.append(_detail(body, key, group, curve, cut, mass))
    return dict(bar_count=count, cut_length_m=cut, total_m=count*cut, spacing_m=spacing,
                diameter_m=d, material=group["material"], mass_kg=count*mass,
                source=group["source"], minimum_cover_m=minimum, minimum_inside_radius_m=inside,
                exceeds_stock_length=stock is not None and cut > stock+1e-10,
                straight_m=math.fsum(lengths[::2]), curved_m=math.fsum(lengths[1::2]),
                bends=bends, segment_lengths_m=lengths, first_path=_path_data(pieces))


def bent_reinforcement(project_id, host, groups, criteria):
    """Straight tangents and signed circular bends. No detailing rule is inferred."""
    _label(project_id, "project_id")
    body = _body(host)
    _ids(groups, "bar marks")
    if not 1 <= len(groups) <= 32:
        raise AnalysisError("Specify one to 32 bar marks")
    _keys(criteria, ("source", "minimum_cover_m", "minimum_clear_m", "minimum_inside_radius_m",
                     "stock_limit_m", "clearance_tolerance_m"))
    _label(criteria["source"], "geometric criteria source")
    for field in ("minimum_cover_m", "minimum_clear_m", "minimum_inside_radius_m"):
        if _number(criteria[field], field) < 0.:
            raise AnalysisError(f"{field} cannot be negative")
    stock = criteria["stock_limit_m"]
    if stock is not None:
        stock = _length(stock, "stock length")
    tol = _number(criteria["clearance_tolerance_m"], "clearance search tolerance")
    if not 1e-8 <= tol <= .005:
        raise AnalysisError("Clearance tolerance must be between 1e-8 and 0.005 m")
    search = Distances(tol)
    counts, affected, examples = Counter(), set(), []
    closest = dict(self_gap=None, opening_cover=None, bar_gap=None)

    def cutoff(kind):
        record = closest[kind]
        return record["upper_m"] if record else math.inf

    def check(kind, first, second, bounds, target):
        if bounds is None:
            return
        low, high = bounds
        row = dict(first=first, second=second, measured_m=low, upper_m=high,
                   required_m=target, uncertainty_m=high-low)
        if kind in closest and (not closest[kind] or low < closest[kind]["measured_m"]):
            closest[kind] = row
        if low < target-1e-10:
            counts[kind] += 1
            affected.add(first)
            if kind == "bar_gap":
                affected.add(second)
            if len(examples) < 128:
                examples.append(dict(row, kind=kind, uncertain=high >= target-1e-10))

    bars, elements, paths, schedule = {}, [], {}, {}
    for mark, group in sorted(groups.items()):
        schedule[mark] = _group(body, mark, group, criteria, stock, bars, elements, paths, check)
    gap, cover = criteria["minimum_clear_m"], criteria["minimum_cover_m"]
    self_cache = {}
    for key, path in paths.items():
        d = bars[key]["diameter_m"]
        mark = bars[key]["mark"]
        if mark not in self_cache:
            self_cache[mark] = search.self_gap(path, d, cutoff("self_gap"))
        check("self_gap", key, key, self_cache[mark], 0.)
        for opening in body.voids:
            bounds = search.opening(path, opening, d/2, cover, cutoff("opening_cover"))
            check("opening_cover", key, opening.id, bounds, cover)
    for (first, a), (second, b) in combinations(paths.items(), 2):
        radius = (bars[first]["diameter_m"]+bars[second]["diameter_m"])/2
        bounds = search.bars(a, b, radius, gap, cutoff("bar_gap"))
        check("bar_gap", first, second, bounds, gap)
    result = dict(
        review_required=True, host_sha256=fingerprint(host), host_id=body.id, schedule=schedule,
        bars=bars, counts=dict(counts), conflicts=examples, affected_bars=sorted(affected),
        conflicts_omitted=sum(counts.values())-len(examples),
        minimum_bar_gap=closest["bar_gap"], minimum_self_gap=closest["self_gap"],
        minimum_opening_cover=closest["opening_cover"],
        clearance_search=dict(actual_chord_checks=search.tested, splits=search.splits,
                              tolerance_m=tol),
        overlength_layers=[k for k, row in schedule.items() if row["exceeds_stock_length"]],
        stock_checked=stock is not None, total_bars=len(bars),
        total_m=math.fsum(row["total_m"] for row in schedule.values()),
        total_kg=math.fsum(row["mass_kg"] for row in schedule.values()),
        status="geometry_conflict" if counts else "modelled",
        scope="Geometric trial only. Lengths follow tangent lines and circular centrelines. "
              "Clearance uses conservative capsule bounds and the enclosing circle of faceted holes. "
              "Adjacent tangents share a continuous bend. No lap, anchorage, bend allowance, "
              "strength, fabrication or compliance approval.",
    )
    if not counts:
        result["detail_model"] = dict(project_id=project_id, elements=elements)
    return _finite(result)


def cage_basis(host, axis, links, bottom, top):
    """Create an explicit bar-group plan in cyclic width and depth axes."""
    from ._analysis_rebar import _distribution

    body = _body(host)
    if axis not in ("x", "y", "z"):
        raise AnalysisError("Specify the local longitudinal axis x, y or z")
    i = "xyz".index(axis)
    j, k = (i+1)%3, (i+2)%3
    length, width, depth = (body.size[n] for n in (i, j, k))

    def xyz(x, y, z):
        return [float((x, y, z)[(n-i)%3]) for n in range(3)]

    def limits(row):
        d = _length(row["diameter_m"], "bar diameter")
        end = _vector(row["end_covers_m"], 2, "end covers")
        side = _number(row["side_cover_m"], "side cover")
        if min(*end, side) < 0.:
            raise AnalysisError("Cage cover dimensions must be nonnegative")
        return d, end, side

    def line(size):
        if size < 1e-6:
            raise AnalysisError("Insufficient length remains after bends and cover")
        return dict(kind="line", length_m=size)

    def group(row, start, tangent, pieces, count, final):
        values = {k: row[k] for k in ("material", "source", "diameter_m", "density_kg_m3")}
        return dict(values, start_m=start, direction=tangent, segments=pieces,
                    distribution=dict(count=count, last_offset_m=final))

    common = ("material", "source", "diameter_m", "density_kg_m3", "side_cover_m",
              "end_covers_m", "distribution")
    _keys(links, (*common, "face_covers_m", "inside_radius_m", "return"))
    d, end, side = limits(links)
    low, high = _vector(links["face_covers_m"], 2, "link bottom and top covers")
    if min(low, high) < 0.:
        raise AnalysisError("Link face covers must be nonnegative")
    inner = _length(links["inside_radius_m"], "link inside radius")
    r = inner+d/2
    x, y, z = end[0]+d/2, side+d/2, low+d/2
    top_z = depth-high-d/2
    count, step = _distribution(length, d, end, links["distribution"])
    normal = xyz(1., 0., 0.)

    def bend(angle):
        return dict(kind="bend", normal=normal, inside_radius_m=inner, angle_deg=angle)

    start, tangent = xyz(x, y, top_z), xyz(0., 0., -1.)
    run = top_z-z-r
    prefix, suffix = [], []
    hook = links["return"]
    if hook is not None:
        _keys(hook, ("angle_deg", "tail_m"))
        angle = _number(hook["angle_deg"], "return angle")
        if not 90. <= angle <= 180.:
            raise AnalysisError("Use an inward return angle between 90 and 180 degrees")
        tail = _length(hook["tail_m"], "return tail")
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        tangent = xyz(0., -s, -c)
        start = xyz(x, y+r*(1-c)+s*tail, top_z-r+r*s+c*tail)
        run -= r
        prefix, suffix = [line(tail), bend(angle)], [bend(angle), line(tail)]
    centre = [line(run), bend(90.), line(width-2*(y+r)), bend(90.), line(run)]
    groups = {"links": group(links, start, tangent, prefix+centre+suffix, count,
                              xyz(step*(count-1), 0., 0.))}
    for mark, row in (("bottom", bottom), ("top", top)):
        _keys(row, (*common, "face_cover_m"))
        d, end, side = limits(row)
        cover = _number(row["face_cover_m"], mark+" face cover")
        if cover < 0.:
            raise AnalysisError("Main bar cover must be nonnegative")
        level = cover+d/2 if mark == "bottom" else depth-cover-d/2
        count, step = _distribution(width, d, [side, side], row["distribution"])
        groups[mark] = group(row, xyz(end[0], side+d/2, level), normal,
                             [line(length-sum(end))], count, xyz(0., step*(count-1), 0.))
    _ids(groups, "generated groups")
    return _finite(groups)


def reinforcement_cage(project_id, host, axis, links, bottom, top, criteria):
    """Generate a trial open-link cage and return the explicit editable bar groups."""
    groups = cage_basis(host, axis, links, bottom, top)
    result = bent_reinforcement(project_id, host, groups, criteria)
    result.update(groups=groups, axis=axis)
    return _finite(result)
