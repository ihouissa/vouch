"""Explicit net pressures on longitudinal warehouse surfaces and transverse frames."""
from __future__ import annotations

from collections import defaultdict
import math

from .analysis import (
    AnalysisError, _GEOMETRY, _PROPERTIES, _ids, _number, _portal_stiffness, _vector,
    warehouse_analysis,
)
from ._analysis_loads import _keys, _label, fingerprint, model_hash, solve_combinations
from ._analysis_modes import numerical


_FACES = {
    "south_wall": "left_column", "south_roof": "left_rafter",
    "north_roof": "right_rafter", "north_wall": "right_column",
}
_ROOFS = {"south_roof", "north_roof"}
_AXES = ("transverse_N", "vertical_N", "moment_about_south_base_Nm",
         "transverse_first_moment_from_east_Nm", "vertical_first_moment_from_east_Nm")


@numerical
def portal_pressure_basis(portal, context):
    """Describe a load-free structure and context before assigning pressure zones."""
    _keys(portal, _GEOMETRY + _PROPERTIES[:3] +
          ("support", "joint", "roof_form", "ridge", "overhang"))
    _keys(context, ("site", "design_reference", "review_reference", "revision", "load_path"))
    for field, value in context.items():
        _label(value, field)
    if context["load_path"] != "simple_spans":
        raise AnalysisError("Only simple spans between adjoining transverse frames are supported")
    # Reuse all geometry and material validation without inventing a gravity load.
    partial = warehouse_analysis(portal)
    missing = [k for k in partial["missing"] if k != "line_load"]
    if partial["issues"] or missing or not partial["geometry"]:
        raise AnalysisError(f"Invalid pressure model. Missing {missing}. Issues {partial['issues']}")
    model = partial["geometry"]
    _portal_stiffness(model, partial["inputs"])
    frame = {k: model[k] for k in ("nodes", "members", "supports")}
    length, bay = portal["length"], portal["bay"]
    count = model["frame_count"]
    if count > 101 or abs(length - (count-1)*bay) > 1e-12*length:
        raise AnalysisError("Specify 1 to 100 whole pressure bays")
    positions = {f"F{i:03}": float(bay*i) if i < count-1 else float(length)
                 for i in range(count)}
    faces = {}
    for name, member in _FACES.items():
        row = frame["members"][member]
        start, end = [frame["nodes"][row[k]] for k in ("start", "end")]
        dx, dy = end[0]-start[0], end[1]-start[1]
        span = math.hypot(dx, dy)
        faces[name] = {
            "member": member, "element_suffix": model["element_suffixes"][member],
            "start": row["start"], "end": row["end"], "length_m": span,
            "outward_unit": [-dy/span, dx/span],
        }
    return {
        "basis_sha256": fingerprint(dict(schema="portal-pressure-v1", portal=portal, context=context)),
        "frame_model_sha256": model_hash(**frame),
        "frame_model": frame, "distance_from_east_m": positions, "faces": faces,
        "scope": "Transverse independent gable portals. Longitudinal transfer through simple spans. "
                 "No end walls or longitudinal actions. No implied pressure, weight or code factors.",
        "review_required": True,
    }


def _zones(case, basis, length):
    _keys(case, ("basis_sha256", "source", "category", "direction", "zones"))
    if case["basis_sha256"] != basis["basis_sha256"]:
        raise AnalysisError("Missing or stale pressure basis. Reassess geometry and context")
    _label(case["source"], "pressure source")
    wind = case["category"] == "wind"
    if wind:
        if case["direction"] != "outward_normal":
            raise AnalysisError("Wind requires signed net pressure positive along the outward normal")
        target = set(_FACES)
    elif case["category"] in ("snow", "dead", "imposed"):
        if case["direction"] not in ("downward_plan", "downward_surface"):
            raise AnalysisError("Declare the projected plan or sloping area for downward loads")
        target = _ROOFS
    else:
        raise AnalysisError("Use wind, snow, dead or imposed cases")
    _ids(case["zones"], "zones")
    if not 1 <= len(case["zones"]) <= 128:
        raise AnalysisError("Provide 1 to 128 pressure zones per case")
    zones, faces = {}, defaultdict(list)
    for tag, row in sorted(case["zones"].items()):
        _keys(row, ("face", "from_east_m", "member_fraction", "pressure_Pa"))
        name = _label(row["face"], "face")
        if name not in target:
            raise AnalysisError(f"Unknown pressure face {name} for {case['category']}")
        a, b = _vector(row["from_east_m"], 2, "distance west from east end")
        u, v = _vector(row["member_fraction"], 2, "member fraction")
        if not (0 <= a < b <= length and 0 <= u < v <= 1):
            raise AnalysisError("Every pressure zone must lie within the named surface")
        pressure = _number(row["pressure_Pa"], "pressure_Pa")
        face = basis["faces"][name]
        nx, ny = face["outward_unit"]
        if wind:
            vector = [pressure*nx, pressure*ny]
        else:
            if pressure < 0:
                raise AnalysisError("Downward pressure must be nonnegative")
            vector = [0., -pressure * (ny if case["direction"] == "downward_plan" else 1.)]
        record = dict(face=name, member=face["member"], east=a, west=b, start=u, end=v,
                      pressure_Pa=pressure, global_Pa=vector)
        zones[tag] = record
        faces[name].append(record)
    # For each longitudinal strip sweep the perimeter from start to end.
    # The shared boundaries must be identical, including between explicit zero zones.
    for name in sorted(target):
        rows = faces[name]
        cuts = sorted({0., length, *(p[k] for p in rows for k in ("east", "west"))})
        for a, b in zip(cuts, cuts[1:]):
            intervals = sorted((p["start"], p["end"]) for p in rows if p["east"] <= a and p["west"] >= b)
            cursor = 0.
            for u, v in intervals:
                if u != cursor:
                    raise AnalysisError(f"Pressure gap or overlap on {name} from {a:g} to {b:g} m")
                cursor = v
            if cursor != 1.:
                raise AnalysisError(f"Incomplete pressure coverage on {name} from {a:g} to {b:g} m")
    return zones


def _widths(positions, a, b):
    """Integrate both simply supported beam influence lines over each loaded interval."""
    parts = defaultdict(list)
    supports = list(positions.items())
    for (east, x), (west, y) in zip(supports, supports[1:]):
        u, v = max(x, a), min(y, b)
        if v > u:
            fraction = (v-u)/(2*(y-x))
            parts[east].append(fraction*((y-u)+(y-v)))
            parts[west].append(fraction*((u-x)+(v-x)))
    return {name: math.fsum(terms) for name, terms in parts.items()}


def _action(pressure, basis, width, station):
    face = basis["faces"][pressure["face"]]
    a, b = [basis["frame_model"]["nodes"][face[key]] for key in ("start", "end")]
    t = (pressure["start"] + pressure["end"])/2
    x, y = [(1-t)*i + t*j for i, j in zip(a, b)]
    area = width * face["length_m"] * (pressure["end"]-pressure["start"])
    fx, fy = [component*area for component in pressure["global_Pa"]]
    return fx, fy, x*fy-y*fx, station*fx, station*fy


def _total(rows):
    return [math.fsum(col) for col in zip(*rows, strict=True)]


def _check(rows, step, tolerance):
    residual = []
    for col in zip(*rows, strict=True):
        difference = math.fsum(col)
        if abs(difference) > tolerance*max(1., math.fsum(map(abs, col))):
            raise AnalysisError(f"{step} failed the building equilibrium check")
        residual.append(difference)
    return dict(zip(_AXES, residual, strict=True))


def _loads(case, zones, basis):
    applied, delivered = [], []
    frame_cases, paths = {}, {}
    stations = basis["distance_from_east_m"]
    for frame_id in stations:
        paths[frame_id] = {}
        frame_cases[frame_id] = dict(source=case["source"], category=case["category"], nodal={},
                                     members=[], model_sha256=basis["frame_model_sha256"])
    for tag, row in zones.items():
        a, b = row["east"], row["west"]
        applied.append(_action(row, basis, b-a, (a+b)/2))
        suffix = basis["faces"][row["face"]]["element_suffix"]
        for frame_id, width in _widths(stations, a, b).items():
            line = [pressure*width for pressure in row["global_Pa"]]
            frame_cases[frame_id]["members"].append(dict(
                kind="line", member=row["member"], start=row["start"],
                end=row["end"], global_N_m=line))
            paths[frame_id][tag] = dict(effective_width_m=width, global_N_m=line,
                                        physical_member=frame_id+suffix)
            delivered.append(_action(row, basis, width, stations[frame_id]))
    error = _check(applied+[[-v for v in row] for row in delivered], "Pressure transfer", 1e-10)
    return frame_cases, paths, {
        "applied": dict(zip(_AXES, _total(applied), strict=True)),
        "transfer_error": error, "zones": zones,
    }


def _reaction_rows(results, station, width):
    out = []
    for key, (fx, fy, moment) in results["reactions"].items():
        arm = 0. if key == "left_base" else width
        out.append([fx, fy, arm*fy+moment, station*fx, station*fy])
    return out


def _extremes(frames):
    values = defaultdict(list)
    for uid, frame in frames.items():
        for combination, record in frame["combinations"].items():
            result = record["results"]
            for node, vector in result["reactions"].items():
                for key, value in zip(("base_transverse_N", "base_vertical_N", "base_moment_Nm"), vector):
                    values[key].append((value, uid, combination, node))
            displacement = result["displacements"]
            values["ridge_vertical_m"].append((displacement["ridge"][1], uid, combination, "ridge"))
            for node in ("left_eave", "right_eave"):
                values["eave_transverse_m"].append((displacement[node][0], uid, combination, node))

    def describe(row):
        return dict(value=row[0], frame=row[1], combination=row[2], node=row[3])

    return {k: {"min": describe(min(entries)), "max": describe(max(entries))}
            for k, entries in values.items()}


@numerical
def portal_pressures(portal, context, cases, combinations, stations=7):
    """Transfer explicit net pressure zones to frame loads and solve each combination."""
    basis = portal_pressure_basis(portal, context)
    _ids(cases, "cases")
    _ids(combinations, "combinations")
    if not (1 <= len(cases) <= 16 and 1 <= len(combinations) <= 16):
        raise AnalysisError("Supply 1 to 16 cases and 1 to 16 combinations")
    if type(stations) is not int or not 2 <= stations <= 101:
        raise AnalysisError("Specify 2 to 101 member stations")
    all_zones = {label: _zones(cases[label], basis, portal["length"]) for label in sorted(cases)}
    frames = {k: dict(distance_from_east_m=v, transfers={})
              for k, v in basis["distance_from_east_m"].items()}
    zone_total = 0
    cuts = set()
    for zones in all_zones.values():
        zone_total += len(zones)*len(frames)
        for zone in zones.values():
            for fraction in (zone["start"], zone["end"]):
                if 0 < fraction < 1:
                    cuts.add((zone["face"], fraction))
    station_total = stations*(len(cuts)+len(_FACES))*len(combinations)*len(frames)
    if zone_total > 12000 or station_total > 40000 or len(cuts) > 96:
        raise AnalysisError("Reduce frames, pressure zones, combinations or member stations")
    actions, frame_cases = {}, defaultdict(dict)
    for case, zones in all_zones.items():
        loads, paths, actions[case] = _loads(cases[case], zones, basis)
        for uid, frame in frames.items():
            frame["transfers"][case] = paths[uid]
            frame_cases[uid][case] = loads[uid]
    for uid, frame in frames.items():
        solved = solve_combinations(**basis["frame_model"], cases=frame_cases[uid],
                                    combinations=combinations, stations=stations)
        frame.update({k: solved[k] for k in ("nodes", "segments", "combinations")})
    balance = {}
    for name, record in sorted(combinations.items()):
        applied = [[record["factors"][label]*actions[label]["applied"][key] for key in _AXES]
                   for label in actions]
        reactions = [row for uid, frame in frames.items() for row in _reaction_rows(
            frame["combinations"][name]["results"], frame["distance_from_east_m"], portal["width"])]
        balance[name] = {
            "applied": dict(zip(_AXES, _total(applied), strict=True)),
            "reaction": dict(zip(_AXES, _total(reactions), strict=True)),
            "residual": _check(applied+reactions, name, 1e-7),
        }
    return {
        "review_required": True, "basis": basis, "actions": actions, "frames": frames,
        "balance": balance, "extremes": _extremes(frames),
        "scope": basis["scope"] + " Net pressures and combinations are supplied. Verify site, "
                 "directions, boundary load transfer and all missing actions separately.",
    }
