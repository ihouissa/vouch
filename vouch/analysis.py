"""Small-displacement plane frames and trusses, in coherent SI units.

No building-code loads or implicit material properties. Element vectors use
the order [x displacement, y displacement, counterclockwise rotation] at
each end. Each local x axis runs from start to end. Positive y points up in
the global plane. See 12-engineering-analysis.md for scope and references.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass

from .standards import assess_basis

try:
    import numpy as np
except ImportError:
    np = None


class AnalysisError(ValueError):
    """The model or its numerical solution is unsuitable for reporting."""


class InstabilityError(AnalysisError):
    """This set of restraints and active members has no stable linear solution."""


def _number(x, key, *, positive=False):
    if (type(x) not in (int, float) or not (-1e100 < x < 1e100)
            or 0 < abs(x) < 1e-60):
        raise AnalysisError(f"{key} needs a finite number within the solver range")
    if positive and x <= 0:
        raise AnalysisError(f"{key} must be positive")
    return float(x)


def _vector(value, count, key, *, flags=False):
    if not isinstance(value, (list, tuple)) or len(value) != count:
        raise AnalysisError(f"{key} requires {count} components")
    if flags:
        if any(type(item) is not bool for item in value):
            raise AnalysisError(f"{key} requires true or false restraints")
        return tuple(value)
    return tuple(_number(item, key) for item in value)


def _ids(items, key):
    if not isinstance(items, dict) or any(
        not isinstance(k, str) or not k.strip() or len(k) > 256 for k in items
    ):
        raise AnalysisError(f"{key} requires a map with non-empty string identifiers")


def _finite(result):
    try:
        json.dumps(result, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise AnalysisError("Invalid number or data type in result") from error
    return result


@dataclass
class _Element:
    id: str
    kind: str
    start: str
    end: str
    length: float
    direction: tuple[float, float]
    modulus: float
    area: float
    inertia: float | None
    fibre: float | None
    dofs: list[int]
    rotation: object
    stiffness: object
    forces: object
    local_load: tuple[float, float]


@dataclass
class _System:
    nodes: dict
    indices: dict
    elements: dict
    fixed: object
    active: object
    K: object
    f: object

    @property
    def free(self):
        return np.flatnonzero(self.active & ~self.fixed)


def _element(name, member, coords, indices, active):
    if not isinstance(member, dict):
        raise AnalysisError(f"Member {name} must be a map")
    keys = {"kind", "start", "end", "elastic_modulus", "section_area"}
    required = keys | ({"inertia"} if member.get("kind") == "frame" else set())
    if required - member.keys():
        raise AnalysisError(f"{name} lacks {sorted(required - member.keys())}")
    kind = member["kind"]
    if kind not in ("frame", "truss"):
        raise AnalysisError(f"Unsupported member kind on {name}")
    allowed = required | ({"uniform", "released", "fibre"} if kind == "frame" else set())
    if member.keys() - allowed:
        raise AnalysisError(f"Unexpected properties on {name}: {list(member.keys() - allowed)}")
    start, end = member["start"], member["end"]
    if any(not isinstance(node, str) or node not in coords for node in (start, end)):
        raise AnalysisError(f"Unknown end node on {name}")
    dx, dy = (b - a for a, b in zip(coords[start], coords[end]))
    L = math.hypot(dx, dy)
    if L < 1e-9:
        raise AnalysisError(f"{name} length is below one nanometre")
    c, s = dx / L, dy / L
    E = _number(member["elastic_modulus"], name + " elastic_modulus", positive=True)
    A = _number(member["section_area"], name + " section_area", positive=True)
    I = fibre = None
    if kind == "frame":
        I = _number(member["inertia"], name + " inertia", positive=True)
        if "fibre" in member:
            fibre = _number(member["fibre"], name + " fibre", positive=True)
    # A free internal rotation represents each explicitly released end.
    released = _vector(member.get("released", (False, False)), 2, name, flags=True)
    dofs = []
    for node, hinge in zip((start, end), released):
        i = indices[node]
        dofs.extend((i, i + 1))
        if hinge:
            dofs.append(len(active))
            active.append(True)
        else:
            dofs.append(i + 2)
            if kind == "frame":
                active[i + 2] = True

    # Global displacements to local ones. Trusses have no bending stiffness.
    T = np.zeros((6, 6))
    T[:3, :3] = T[3:, 3:] = ((c, s, 0), (-s, c, 0), (0, 0, 1))
    k = np.zeros((6, 6))
    k[0, 0] = k[3, 3] = E * A / L
    k[3, 0] = k[0, 3] = -E * A / L
    if I is not None:
        B = E * I / L
        a, b, d = 12 * B / L**2, 6 * B / L, 2 * B
        bending = [1, 2, 4, 5]
        k[np.ix_(bending, bending)] = (
            (a, b, -a, b), (b, 2*d, -b, d), (-a, -b, a, -b), (b, d, -b, 2*d)
        )
    gx, gy = _vector(member.get("uniform", (0, 0)), 2, name + " uniform")
    qx, qy = c * gx + s * gy, -s * gx + c * gy
    N, V, M = qx * L / 2, qy * L / 2, qy * L**2 / 12
    load = np.array((N, V, M, N, V, -M))
    return _Element(name, kind, start, end, L, (c, s), E, A, I, fibre,
                    dofs, T, k, load, (qx, qy))


def _assemble(nodes, members, supports, loads):
    for key, items in (("nodes", nodes), ("members", members),
                       ("supports", supports), ("loads", loads)):
        _ids(items, key)
    if not nodes or not members or not supports:
        raise AnalysisError("Specify nodes, members and supports")
    if len(nodes) > 256 or len(members) > 512:
        raise AnalysisError("Dense solver limit is 256 nodes and 512 members")
    if (supports.keys() | loads.keys()) - nodes.keys():
        raise AnalysisError("Support or load refers to an unknown node")
    # The study digest canonicalises JSON keys. The solver must use the same
    # order for assembly so that permuted input maps reproduce the same result.
    coords = {n: _vector(nodes[n], 2, n) for n in sorted(nodes)}
    indices = {n: 3 * i for i, n in enumerate(coords)}
    active = [True, True, False] * len(coords)
    elements = {k: _element(k, members[k], coords, indices, active) for k in sorted(members)}
    connected = {n for e in elements.values() for n in (e.start, e.end)}
    if coords.keys() - connected:
        raise AnalysisError(f"Unconnected node(s): {sorted(coords.keys() - connected)}")
    n = len(active)
    K, f, fixed = np.zeros((n, n)), np.zeros(n), np.zeros(n, dtype=bool)
    for node, restraint in supports.items():
        i = indices[node]
        fixed[i:i+3] = _vector(restraint, 3, node + " support", flags=True)
        if fixed[i+2] and not active[i+2]:
            raise AnalysisError(f"{node} has no joint rotation to restrain")
    for node, load in loads.items():
        i = indices[node]
        f[i:i+3] = _vector(load, 3, node + " load")
        if f[i+2] and not active[i+2]:
            raise AnalysisError(f"{node} cannot receive a moment")
    for e in elements.values():
        K[np.ix_(e.dofs, e.dofs)] += e.rotation.T @ e.stiffness @ e.rotation
        f[e.dofs] += e.rotation.T @ e.forces
    return _System(coords, indices, elements, fixed, np.array(active), K, f)


def _solve(K, f):
    """Symmetric diagonal equilibration, supported SPD systems only."""
    if not len(f):
        return np.array([]), None
    diagonal = K.diagonal()
    if np.any(diagonal <= 0):
        raise InstabilityError("Unrestrained degree of freedom or zero stiffness")
    scale = 1 / np.sqrt(diagonal)
    scaled = K * scale[:, None] * scale[None, :]
    np.linalg.cholesky(scaled)
    condition = float(np.linalg.cond(scaled))
    if not math.isfinite(condition) or condition > 1e12:
        raise InstabilityError("Ill-conditioned system or unstable mechanism")
    u = scale * np.linalg.solve(scaled, f * scale)
    return u, condition


def _station(e, local, end_force, t):
    """Prismatic element solution at fraction t, with particular uniform-load terms."""
    L, E, A, I = e.length, e.modulus, e.area, e.inertia
    qx, qy = e.local_load
    x = t * L
    u1, v1, r1, u2, v2, r2 = map(float, local)
    axial = (1-t)*u1 + t*u2 + qx*x*(L-x)/(2*E*A)
    transverse = (1-t)*v1 + t*v2
    if I is not None:
        transverse = ((1-t)**2 * ((1+2*t)*v1 + x*r1)
                      + t**2 * ((3-2*t)*v2 - (L-x)*r2)
                      + qy*x**2*(L-x)**2/(24*E*I))
    c, s = e.direction
    N = float(-end_force[0] - qx*x)
    result = {
        "x_m": x, "ux_m": c*axial - s*transverse, "uy_m": s*axial + c*transverse,
        "axial_N": N, "axial_Pa": N/A, "axial_strain": N/(E*A),
    }
    if I is not None:
        M = float(-end_force[2] + end_force[1]*x + qy*x**2/2)
        result.update(moment_Nm=M, shear_N=float(end_force[1] + qy*x))
        if e.fibre is not None:
            result["stress_plus_Pa"] = N/A - M*e.fibre/I
            result["stress_minus_Pa"] = N/A + M*e.fibre/I
    return result


def _recover(system, u, stations):
    results = {}
    for name, e in system.elements.items():
        local = e.rotation @ u[e.dofs]
        end = e.stiffness @ local - e.forces
        points = [_station(e, local, end, j/(stations-1)) for j in range(stations)]
        results[name] = {
            "kind": e.kind, "start": e.start, "end": e.end, "length_m": e.length,
            "local_end_actions_N_N_Nm": end.tolist(), "stations": points,
        }
    return results


def _check_equilibrium(system, residual, reactions):
    """Report separate force and moment balances about the first node."""
    x0, y0 = next(iter(system.nodes.values()))
    terms = [[], [], []]
    for name, (x, y) in system.nodes.items():
        i = system.indices[name]
        fx, fy, moment = system.f[i:i+3]
        if name in reactions:
            rx, ry, rm = reactions[name]
        else:
            rx = ry = rm = 0.0
        terms[0].extend([fx, rx])
        terms[1].extend([fy, ry])
        terms[2].extend([moment, rm, (x-x0)*fy, (x-x0)*ry, -(y-y0)*fx, -(y-y0)*rx])
    # Released ends can carry an equivalent consistent load but no reaction.
    terms[2].extend(system.f[len(system.nodes)*3:])
    balances = [math.fsum(row) for row in terms]
    scales = [max(1.0, math.fsum(map(abs, row))) for row in terms]
    free_error = float(np.max(np.abs(residual[system.free]), initial=0))
    if (any(abs(x) > 1e-7 * scale for x, scale in zip(balances, scales))
            or free_error > 1e-7 * max(1.0, float(np.max(np.abs(system.f))))):
        raise AnalysisError("The solution failed the equilibrium residual check")
    return {"sum_fx_N": balances[0], "sum_fy_N": balances[1],
            "sum_m_Nm": balances[2], "max_free_residual": free_error}


def solve_frame(nodes, members, supports, loads, *, stations=9, boundary=None):
    """Solve global nodal and member-uniform loads on a 2D frame/truss.

    nodes: {id: [x_m, y_m]}. supports: {id: [fix_x, fix_y, fix_rotation]}.
    loads: {id: [Fx_N, Fy_N, M_Nm]}. members: {id: {kind, start, end,
    section_area, elastic_modulus, ...}}. Frames require inertia. Frame
    options are uniform [Fx, Fy] N/m of actual length, released [start, end]
    booleans and fibre distance in m. Omitted loads are zero. A frame end
    shares the node rotation unless released. Trusses are axial-only.
    Optional boundary entries declare a support motion or elastic matrix.
    """
    if np is None:
        raise AnalysisError("The local NumPy solver dependency is unavailable")
    if type(stations) is not int or not 2 <= stations <= 101:
        raise AnalysisError("Specify 2 to 101 member stations")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            system = _assemble(nodes, members, supports, loads)
            from ._analysis_boundary import static_solution, plane_work
            response = static_solution(system.K, system.f, system.active, system.fixed,
                                       system.indices, supports, 3, boundary)
            work = plane_work(system, response, loads) if response.boundary else {}
            return _finite({
                "review_required": True,
                "method": "Plane linear elastic frame and truss, Euler-Bernoulli bending",
                "solver": "NumPy " + np.__version__ + " / LAPACK",
                "scaled_condition_number": response.condition,
                "displacements": response.displacements, "reactions": response.reactions,
                "equilibrium": _check_equilibrium(system, response.residual, response.reactions),
                "members": _recover(system, response.u, stations), **work,
            })
    except np.linalg.LinAlgError as error:
        raise InstabilityError("Singular or unstable structural model") from error
    except ArithmeticError as error:
        raise AnalysisError("Model exceeds the supported numerical range") from error


_GEOMETRY = ("width", "height", "pitch", "bay", "length")
_PROPERTIES = ("elastic_modulus", "section_area", "inertia", "line_load")
_REQUIRED = _GEOMETRY + _PROPERTIES + ("support", "joint")


def _portal_stiffness(geometry, values):
    for member in geometry["members"].values():
        member.update({key: values[key] for key in _PROPERTIES[:3]})
    geometry["supports"] = {name: [True, True, values["support"] == "fixed"]
                            for name in ("left_base", "right_base")}


def warehouse_analysis(params: dict) -> dict:
    """Report a single symmetric gable portal under one supplied gravity load.

    Pitch in degrees. line_load is positive downward in N/m of rafter length.
    The result is neither a whole-building design nor a wind check.
    """
    missing, issues, values = [], [], {}
    out = {
        "status": "blocked", "missing": missing, "issues": issues, "inputs": values,
        "geometry": {}, "results": {}, "review_required": True,
        "standards": assess_basis(params),
        "scope": "One symmetric transverse portal, all joints rigid except specified bases. "
                 "Static vertical line load per metre of rafter. "
                 "No added self-weight, longitudinal action, stability or design check.",
        "wind": {"status": "blocked", "reason": "No approved site data, pressure zones, "
                 "load cases or code evaluation. Review on every geometry change."},
    }
    if not isinstance(params, dict):
        issues.append("Expected a project parameter map")
        return out
    for key, expected in (("roof_form", "gable"), ("ridge", "length"), ("overhang", 0)):
        if key in params and (type(params[key]) is bool or params[key] != expected):
            issues.append(f"Only {key} = {expected} is supported by this portal")
    if issues:
        return out
    for key in _REQUIRED:
        value = params.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            missing.append(key)
            continue
        try:
            if key in ("support", "joint"):
                allowed = ("fixed", "pinned") if key == "support" else ("rigid",)
                if not isinstance(value, str) or value not in allowed:
                    raise AnalysisError(f"{key} must be one of {allowed}")
                values[key] = value
            else:
                number = _number(value, key, positive=key not in ("pitch", "line_load"))
                if key == "pitch" and not 0 <= number < 90:
                    raise AnalysisError("pitch must be in [0, 90) degrees")
                if key == "line_load" and number < 0:
                    raise AnalysisError("line_load must be non-negative and acts downward")
                values[key] = number
        except AnalysisError as error:
            issues.append(str(error))
    if not all(key in values for key in _GEOMETRY):
        return out
    W, H, pitch, bay, length = (values[key] for key in _GEOMETRY)
    ratio = length / bay
    if not 1 <= ratio <= 10000 or abs(ratio-round(ratio)) > 1e-7:
        issues.append("length must describe 1 to 10000 whole bays")
        return out
    ridge = H + W/2 * math.tan(math.radians(pitch))
    nodes = {"left_base": [0., 0.], "left_eave": [0., H], "ridge": [W/2, ridge],
             "right_eave": [W, H], "right_base": [W, 0.]}
    ids = ("left_column", "left_rafter", "right_rafter", "right_column")
    members = {name: dict(kind="frame", start=a, end=b)
               for name, a, b in zip(ids, nodes, list(nodes)[1:])}
    out["geometry"] = {
        "nodes": nodes, "members": members, "frame_count": round(ratio)+1,
        "frame_spacing_m": bay, "axes": "x transverse from left base, y upward, metres",
        "element_suffixes": {"left_column": "-south-column", "left_rafter": "-south-rafter",
                             "right_rafter": "-north-rafter", "right_column": "-north-column"},
    }
    if missing or issues:
        return out
    _portal_stiffness(out["geometry"], values)
    for name, member in members.items():
        if name.endswith("_rafter"):
            member["uniform"] = [0., -values["line_load"]]
    supports = out["geometry"]["supports"]
    try:
        results = solve_frame(nodes, members, supports, {})
    except AnalysisError as error:
        issues.append(str(error))
        return out
    out.update(status="calculated", results=results)
    out["summary"] = {
        "ridge_vertical_m": results["displacements"]["ridge"][1],
        "applied_vertical_N": -values["line_load"] * math.hypot(W, 2*(ridge-H)),
        "left_vertical_N": results["reactions"]["left_base"][1],
        "right_vertical_N": results["reactions"]["right_base"][1],
    }
    return _finite(out)
