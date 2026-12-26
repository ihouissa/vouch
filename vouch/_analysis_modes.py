"""Consistent mass, modal and eigenvalue buckling analysis for small plane models."""
from __future__ import annotations

import math
from functools import wraps

from .analysis import (
    AnalysisError, _assemble, _check_equilibrium, _finite, _ids, _number, _solve, _vector, np,
)
from ._analysis_loads import partition


def numerical(function):
    @wraps(function)
    def checked(*args, **kwargs):
        if np is None:
            raise AnalysisError("The local NumPy solver dependency is unavailable")
        try:
            with np.errstate(invalid="raise", over="raise", divide="raise"):
                return _finite(function(*args, **kwargs))
        except np.linalg.LinAlgError as error:
            raise AnalysisError("Singular or unstable structural model") from error
        except ArithmeticError as error:
            raise AnalysisError("Model exceeds the supported numerical range") from error
    return checked


def _mesh(nodes, members, supports, loads, divisions):
    if type(divisions) is not int or not 1 <= divisions <= 128:
        raise AnalysisError("Use 1 to 128 uniform divisions per frame member")
    initial = _assemble(nodes, members, supports, loads)
    if any(k.startswith("@") for k in list(nodes) + list(members)):
        raise AnalysisError("The @ prefix is reserved for internal identifiers")
    beams = [key for key, e in initial.elements.items() if e.kind == "frame"]
    if len(nodes) + len(beams)*(divisions-1) > 256:
        raise AnalysisError("Mesh exceeds the 256-node limit")
    cuts = {key: [i/divisions for i in range(1, divisions)] for key in beams}
    coords, refined, segments, _ = partition(nodes, members, cuts)
    return _assemble(coords, refined, supports, loads), segments


def _masses(system, segments, mass_kg_m, point_masses):
    _ids(mass_kg_m, "mass_kg_m")
    _ids(point_masses, "point_masses")
    if mass_kg_m.keys() != segments.keys():
        raise AnalysisError("Supply a linear mass in kg/m for every member")
    linear = {name: _number(mass_kg_m[parent], "mass_kg_m", positive=True)
              for parent, children in segments.items() for name in children}
    M = np.zeros_like(system.K)
    for name, member in system.elements.items():
        length = member.length
        mass = linear[name] * length
        local = np.zeros((6, 6))
        pair = np.array([[2., 1.], [1., 2.]]) * mass/6
        local[np.ix_([0, 3], [0, 3])] = pair
        if member.kind == "truss":
            local[np.ix_([1, 4], [1, 4])] = pair
        else:
            L = length
            flex = [1, 2, 4, 5]
            local[np.ix_(flex, flex)] = mass/420 * np.array([
                [156, 22*L, 54, -13*L],
                [22*L, 4*L**2, 13*L, -3*L**2],
                [54, 13*L, 156, -22*L],
                [-13*L, -3*L**2, -22*L, 4*L**2],
            ])
        M[np.ix_(member.dofs, member.dofs)] += member.rotation.T @ local @ member.rotation
    for node, added in point_masses.items():
        if node not in system.nodes or node.startswith("@"):
            raise AnalysisError("The point mass needs an original node")
        i = system.indices[node]
        values = _vector(added, 3, "point mass [kg, kg, kg m²]")
        if min(values) < 0 or (values[2] and not system.active[i+2]):
            raise AnalysisError("Negative mass or rotary inertia on an inactive rotation")
        M[i:i+3, i:i+3] += np.diag(values)
    return M


def _geometric(system, u):
    """Integrate N(x) times transverse shape-function gradients.

    The axial force is linear under uniform loading. A three-point Gauss
    rule integrates the resulting degree-five polynomial exactly.
    """
    G = np.zeros_like(system.K)
    axial = {}
    for name, e in system.elements.items():
        L = e.length
        qx = e.local_load[0]
        start = float(-(e.stiffness @ (e.rotation @ u[e.dofs]) - e.forces)[0])
        axial[name] = [start, start-qx*L]
        local = np.zeros((6, 6))
        if e.kind == "truss":
            local[np.ix_([1, 4], [1, 4])] = start/L*np.array([[1., -1.], [-1., 1.]])
        else:
            root = math.sqrt(3/5)
            for xi, weight in ((-root, 5/9), (0., 8/9), (root, 5/9)):
                t = (1+xi)/2
                d = 6*t*(1-t)/L
                gradient = [0, -d, 1-4*t+3*t*t, 0, d, 3*t*t-2*t]
                local += weight*L/2 * (start-qx*t*L) * np.outer(gradient, gradient)
        G[np.ix_(e.dofs, e.dofs)] += e.rotation.T @ local @ e.rotation
    return G, axial


def _eigenpairs(K, B, count, *, modal, preserve_clusters=False, max_count=32):
    """Solve a constrained symmetric pencil with positive definite stiffness."""
    if type(count) is not int or not 1 <= count <= max_count:
        raise AnalysisError(f"Request 1 to {max_count} modes")
    if not len(K):
        raise AnalysisError("The model has no free degrees of freedom")
    # Solve B phi = mu K phi. Positive mu gives omega² or critical factor = 1/mu.
    if np.any(K.diagonal() <= 0):
        raise AnalysisError("Unstable model or zero stiffness")
    scale = 1 / np.sqrt(K.diagonal())
    balanced = scale[:, None]*K*scale[None, :]
    L = np.linalg.cholesky(balanced)
    if np.linalg.cond(balanced) > 1e12:
        raise AnalysisError("Ill-conditioned or unstable structural model")
    X = np.linalg.solve(L, B * scale[:, None] * scale[None, :])
    sym = np.linalg.solve(L, X.T)
    # Average the two numerical triangles before the symmetric eigensolve.
    values, vectors = np.linalg.eigh((sym + sym.T)/2)
    cutoff = max(abs(values)) * np.finfo(float).eps * len(values) * 10
    indices = np.flatnonzero(values > cutoff)[::-1]
    if modal and len(indices) < count and len(indices) < len(K):
        raise AnalysisError("The requested mass modes are poorly resolved")
    if (preserve_clusters and len(indices) > count and
            math.isclose(values[indices[count-1]], values[indices[count]], rel_tol=1e-8)):
        label = "frequency" if modal else "buckling factor"
        raise AnalysisError(f"The response would split a repeated {label}. Include all tied modes")
    pairs = []
    # The same triangular factor maps every retained mode back to physical coordinates.
    transformed = np.linalg.solve(L.T,vectors[:,indices[:count]]) if max_count>32 else None
    for rank,index in enumerate(indices[:count]):
        eig = float(1/values[index])
        phi = scale * (transformed[:,rank] if transformed is not None else np.linalg.solve(L.T,vectors[:,index]))
        if modal:
            phi /= math.sqrt(float(phi @ B @ phi))
        else:
            phi /= max(abs(phi))
        # Pick one deterministic orientation for display. Repeated eigenvalues
        # can still rotate within their common subspace across solver builds.
        if phi[np.argmax(abs(phi))] < 0:
            phi = -phi
        a = K @ phi
        b = eig * (B @ phi)
        residual = float(np.linalg.norm(a-b)/(np.linalg.norm(a)+np.linalg.norm(b)))
        if residual > 1e-6:
            raise AnalysisError("An eigenpair failed its relative residual check")
        pairs.append((eig, phi, residual))
    return pairs, len(indices)


def _modes(system, metric, count, *, modal, response_vectors=None):
    free = system.free
    ix = np.ix_(free, free)
    B = metric[ix]
    pairs, resolved = _eigenpairs(system.K[ix], B, count, modal=modal,
                                  preserve_clusters=response_vectors is not None)
    modes = []
    global_shifts = [((free < 3*len(system.nodes)) & (free % 3 == k)).astype(float)
                     for k in (0, 1)]
    for rank, (eig, phi, residual) in enumerate(pairs):
        full = np.zeros_like(system.f)
        full[free] = phi
        if response_vectors is not None:
            response_vectors.append(full)
        nodal = {}
        for key, i in system.indices.items():
            nodal[key] = full[i:i+3].tolist()
            if not system.active[i+2]:
                nodal[key][2] = None
        mode = {"rank": rank+1, "relative_residual": residual, "shape": nodal,
                "end_rotations": {k: [float(full[e.dofs[2]]), float(full[e.dofs[5]])]
                                  for k, e in system.elements.items() if e.kind == "frame"}}
        if modal:
            mode["frequency_Hz"] = math.sqrt(eig)/(2*math.pi)
            ratios = []
            for r in global_shifts:
                mass = float(r @ B @ r)
                ratios.append(float((phi @ B @ r)**2 / mass) if mass else None)
            mode["free_mass_participation_xy"] = ratios
        else:
            mode["critical_factor"] = eig
        modes.append(mode)
    return {
        "review_required": True, "solver": "NumPy " + np.__version__ + " / LAPACK",
        "requested_modes": count, "resolved_positive_modes": resolved, "modes": modes,
        "nodes": {key: list(coords) for key, coords in system.nodes.items()},
        "element_nodes": {key: [e.start, e.end] for key, e in system.elements.items()},
    }


@numerical
def modal_analysis(nodes, members, supports, mass_kg_m, point_masses, modes=3, divisions=1):
    """Undamped free-vibration modes of an unprestressed plane structure."""
    system, segments = _mesh(nodes, members, supports, {}, divisions)
    if any("uniform" in member for member in members.values()):
        raise AnalysisError("Remove static member loads from the unprestressed modal model")
    mass = _masses(system, segments, mass_kg_m, point_masses)
    result = _modes(system, mass, modes, modal=True)
    result.update(segments=segments, scope="Unprestressed free vibration. Consistent mass. "
                  "Unit modal mass. Participation relative to free DOFs only.")
    return result


@numerical
def buckling_analysis(nodes, members, supports, loads, modes=3, divisions=1):
    """Infinitesimal elastic buckling along one proportional reference load."""
    system, segments = _mesh(nodes, members, supports, loads, divisions)
    ix = np.ix_(system.free, system.free)
    u = np.zeros_like(system.f)
    u[system.free], _ = _solve(system.K[ix], system.f[system.free])
    residual = system.K @ u - system.f
    reactions = {node: (residual[i:i+3] * system.fixed[i:i+3]).tolist()
                 for node, i in system.indices.items() if node in supports}
    balance = _check_equilibrium(system, residual, reactions)
    G, reference_axial = _geometric(system, u)
    result = _modes(system, -G, modes, modal=False)
    result.update(segments=segments, reference_axial_N=reference_axial,
                  reference_equilibrium=balance, reference_reactions=reactions,
                  scope="Positive elastic load multipliers for a proportional load. "
                  "No imperfections, material failure, follower loads or out-of-plane buckling.")
    if not result["modes"]:
        result["warning"] = "No resolved positive eigenvalue. This does not establish stability."
    return result


def convergence(operation, model, levels, tolerance):
    """Compare the first resolved positive eigenvalue across nested meshes."""
    if operation not in ("modal", "buckling") or not isinstance(model, dict):
        raise AnalysisError("Choose a modal or buckling model")
    if "divisions" in model or "modes" in model:
        raise AnalysisError("Specify refinement controls through levels only")
    if (not isinstance(levels, list) or not 3 <= len(levels) <= 8
            or any(type(i) is not int or not 1 <= i <= 128 for i in levels)
            or any(a >= b or b % a for a, b in zip(levels, levels[1:]))):
        raise AnalysisError("Use three to eight increasing nested levels")
    tolerance = _number(tolerance, "relative tolerance", positive=True)
    if tolerance >= 1:
        raise AnalysisError("Choose a relative tolerance less than 1")
    method = modal_analysis if operation == "modal" else buckling_analysis
    metric = "frequency_Hz" if operation == "modal" else "critical_factor"
    series = []
    for n in levels:
        result = method(**model, modes=1, divisions=n)
        if not result["modes"]:
            raise AnalysisError("No first positive mode to compare")
        if n != 1 and len(result["nodes"]) == len(model["nodes"]):
            raise AnalysisError("No frame members available to refine")
        value = result["modes"][0][metric]
        delta = abs(value - series[-1][metric])/value if series else None
        series.append({"divisions": n, "nodes": len(result["nodes"]), metric: value,
                       "relative_change": delta})
    return {
        "review_required": True, "metric": metric, "series": series, "tolerance": tolerance,
        "two_successive_changes_within_tolerance":
            all(row["relative_change"] <= tolerance for row in series[-2:]),
        "scope": "First positive result only. Check mode identity and model assumptions separately.",
    }
