"""Traceable member loads, exact load boundaries and signed combinations."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from copy import deepcopy

from .analysis import AnalysisError, _assemble, _ids, _finite, _number, _vector, np, solve_frame


def fingerprint(data):
    try:
        encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError) as error:
        raise AnalysisError("Expected bounded, finite JSON values") from error
    return hashlib.sha256(encoded.encode()).hexdigest()


def _keys(row, required, optional=()):
    required = set(required)
    if not isinstance(row, dict) or not required <= row.keys() <= required | set(optional):
        raise AnalysisError(f"Expected {sorted(required)}, optional {sorted(optional)}")


def _label(value, key):
    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise AnalysisError(f"{key} requires text")
    return value


def _model(nodes, members, supports):
    if np is None:
        raise AnalysisError("The local NumPy solver dependency is unavailable")
    system = _assemble(nodes, members, supports, {})
    if any("uniform" in m for m in members.values()):
        raise AnalysisError("Define all distributed actions in the load cases")
    if any(k.startswith("@") for k in list(nodes) + list(members)):
        raise AnalysisError("The @ prefix is reserved for generated segment identifiers")
    return system


def model_hash(nodes, members, supports):
    """Identify the load-free analysis model to which a pressure study applies."""
    _model(nodes, members, supports)
    return fingerprint({"nodes": nodes, "members": members, "supports": supports})


def partition(nodes, members, fractions):
    """Split frame elements at known cut fractions without adding extra hinges."""
    coordinates = deepcopy(nodes)
    refined, segments, locations = {}, {}, {}
    for index, (name, member) in enumerate(sorted(members.items())):
        cuts = sorted({0., 1., *fractions.get(name, ())})
        a, b = member["start"], member["end"]
        end_nodes = [a]
        for pos, t in enumerate(cuts[1:-1]):
            node = f"@n{index}.{pos}"
            coordinates[node] = [(1-t)*x + t*y for x, y in zip(nodes[a], nodes[b])]
            locations[name, t] = node
            end_nodes.append(node)
        end_nodes.append(b)
        segments[name] = {}
        for pos, (u, v) in enumerate(zip(cuts, cuts[1:])):
            uid = f"@m{index}.{pos}" if len(cuts) > 2 else name
            part = dict(member, start=end_nodes[pos], end=end_nodes[pos+1])
            if "joints" in member:
                joints = member["joints"]
                part["joints"] = [joints[0] if u == 0. else "rigid",
                                  joints[1] if v == 1. else "rigid"]
            if "released" in member:
                flags = member["released"]
                part["released"] = [flags[0] and u == 0., flags[1] and v == 1.]
            refined[uid] = part
            segments[name][uid] = [u, v]
    return coordinates, refined, segments, locations


def _piece(row, element):
    """Return start, end, global line load or global point action."""
    kind = row.get("kind")
    if element.kind != "frame":
        raise AnalysisError("Apply truss loads at nodes only")
    if kind == "point":
        _keys(row, ("kind", "member", "at", "action"))
        t = _number(row["at"], "member point position")
        if not 0 < t < 1:
            raise AnalysisError("Use a nodal load for end actions")
        return t, t, _vector(row["action"], 3, "member point action")
    if kind == "weight":
        _keys(row, ("kind", "member", "mass_kg_m", "gravity_m_s2"))
        g = _number(row["gravity_m_s2"], "gravity", positive=True)
        mass = _number(row["mass_kg_m"], "linear mass", positive=True)
        return 0., 1., (0., -g*mass)
    base = ("kind", "member", "start", "end")
    if kind == "line":
        _keys(row, base + ("global_N_m",))
        vector = _vector(row["global_N_m"], 2, "global line action")
    elif kind == "pressure":
        _keys(row, base + ("axis", "pressure_Pa", "tributary_width_m"))
        pressure = _number(row["pressure_Pa"], "net pressure")
        width = _number(row["tributary_width_m"], "tributary width", positive=True)
        c, s = element.direction
        axes = {"global_x": (1, 0), "global_y": (0, 1), "local_y": (-s, c)}
        axis = _label(row["axis"], "axis")
        if axis not in axes:
            raise AnalysisError("Pressure axis must be global_x, global_y or local_y")
        vector = tuple(pressure*width*x for x in axes[axis])
    else:
        raise AnalysisError("Unknown member action")
    start, end = _number(row["start"], "start"), _number(row["end"], "end")
    if not 0 <= start < end <= 1:
        raise AnalysisError("Use increasing fractions from 0 to 1")
    return start, end, vector


def _prepare(system, cases, digest):
    _ids(cases, "cases")
    if not 1 <= len(cases) <= 32:
        raise AnalysisError("Supply 1 to 32 load cases")
    cuts, records = defaultdict(set), {}
    categories = {"dead", "imposed", "wind", "snow", "seismic_static", "other"}
    for name, case in cases.items():
        _keys(case, ("source", "category", "nodal", "members"), ("model_sha256",))
        _label(case["source"], "case source")
        kind = _label(case["category"], "category")
        if kind not in categories:
            raise AnalysisError(f"Unknown category. Choose one of {sorted(categories)}")
        _ids(case["nodal"], "nodal loads")
        if case["nodal"].keys() - system.nodes.keys():
            raise AnalysisError("Unknown loaded node")
        for node, action in case["nodal"].items():
            if _vector(action, 3, "nodal load")[2] and not system.active[system.indices[node]+2]:
                raise AnalysisError(f"{node} cannot receive a moment in {name}")
        if not isinstance(case["members"], list) or len(case["members"]) > 512:
            raise AnalysisError("Expected a list of no more than 512 member actions")
        if not case["nodal"] and not case["members"]:
            raise AnalysisError("An empty load case cannot establish an action")
        pin_required = kind in ("wind", "snow", "seismic_static")
        records[name] = []
        zones = defaultdict(list)
        weighted = set()
        for row in case["members"]:
            if not isinstance(row, dict):
                raise AnalysisError("Expected a member action object")
            key = _label(row.get("member"), "member")
            if key not in system.elements:
                raise AnalysisError("Load refers to an unknown member")
            start, end, vector = _piece(row, system.elements[key])
            if row["kind"] == "pressure":
                pin_required = True
                if any(start < b and end > a for a, b in zones[key]):
                    raise AnalysisError("Combine overlapping net pressures in separate cases")
                zones[key].append((start, end))
            if row["kind"] == "weight":
                if key in weighted:
                    raise AnalysisError("The same member weight appeared twice")
                weighted.add(key)
            records[name].append((key, start, end, vector))
            cuts[key].update((start, end))
        if (pin_required or "model_sha256" in case) and case.get("model_sha256") != digest:
            raise AnalysisError(f"Missing or stale analysis model fingerprint in {name}")
    return cuts, records


def _add(mapping, key, vector):
    existing = mapping.get(key, [0.]*len(vector))
    mapping[key] = [x+y for x, y in zip(existing, vector, strict=True)]


def _case_loads(cases, records, segments, locations, *, dimensions=3):
    prepared = {}
    for name, case in cases.items():
        nodal = {k: list(_vector(v, dimensions, "nodal load")) for k, v in case["nodal"].items()}
        lines = {}
        for key, a, b, vector in records[name]:
            if a == b:
                _add(nodal, locations[key, a], vector)
            else:
                for segment, (x1, x2) in segments[key].items():
                    if x1 >= a and x2 <= b:
                        _add(lines, segment, vector)
        prepared[name] = {"nodal": nodal, "uniform": lines}
    return prepared


def _mix(loads, factors):
    result = {"nodal": {}, "uniform": {}}
    if not isinstance(factors, dict) or factors.keys() != loads.keys():
        raise AnalysisError("Specify one factor per case, including zero factors")
    for name in sorted(factors):
        scale = _number(factors[name], "factor")
        for category in result:
            for key, vector in loads[name][category].items():
                _add(result[category], key, [scale*x for x in vector])
    return result


def _envelope(solutions, nodes, *, dimensions=3):
    result = {}
    for field in ("displacements", "reactions"):
        result[field] = {}
        for node in nodes:
            if node not in next(iter(solutions.values()))["results"][field]:
                continue
            extremes = []
            for i in range(dimensions):
                entries = [(data["results"][field][node][i], label)
                           for label, data in solutions.items()]
                if entries[0][0] is None:
                    extremes.append(None)
                    continue
                low, low_id = min(entries)
                high, high_id = max(entries)
                extremes.append({"min": low, "min_case": low_id, "max": high, "max_case": high_id})
            result[field][node] = extremes
    return result


def solve_combinations(nodes, members, supports, cases, combinations, stations=9):
    """Split piecewise loads and solve each explicit linear combination."""
    system = _model(nodes, members, supports)
    digest = fingerprint({"nodes": nodes, "members": members, "supports": supports})
    cuts, records = _prepare(system, cases, digest)
    if sum(len(points - {0, 1}) for points in cuts.values()) + len(nodes) > 256:
        raise AnalysisError("Load boundaries exceed the 256-node limit")
    coords, parts, segments, locations = partition(nodes, members, cuts)
    prepared = _case_loads(cases, records, segments, locations)
    _ids(combinations, "combinations")
    if not 1 <= len(combinations) <= 32:
        raise AnalysisError("Supply 1 to 32 combinations")
    if type(stations) is not int or stations * len(parts) * len(combinations) > 50000:
        raise AnalysisError("Reduce the station count or the number of combinations")
    solutions = {}
    for label, record in combinations.items():
        _keys(record, ("source", "factors"))
        _label(record["source"], "combination source")
        loads = _mix(prepared, record["factors"])
        loaded = deepcopy(parts)
        for key, vector in loads["uniform"].items():
            loaded[key]["uniform"] = vector
        result = solve_frame(coords, loaded, supports, loads["nodal"], stations=stations)
        solutions[label] = {
            "source": record["source"], "factors": dict(record["factors"]),
            "loads": loads, "results": result,
        }
    return _finite({
        "review_required": True, "model_sha256": digest,
        "scope": "Linear combinations of supplied actions. No site pressure or code calculation. "
                 "Each envelope component may have a different governing combination.",
        "nodes": coords, "segments": segments, "cases": deepcopy(cases),
        "case_loads": prepared, "combinations": solutions,
        "envelope": _envelope(solutions, nodes),
    })
