"""Linear transient response and geometrically nonlinear truss studies."""
from __future__ import annotations

import math

from .analysis import AnalysisError, _assemble, _ids, _number, _solve, _vector, np
from ._analysis_loads import _keys
from ._analysis_modes import _masses, _mesh, numerical


def _nodal(system, entries, label, *, initial=False):
    _ids(entries, label)
    vector = np.zeros_like(system.f)
    for node, row in entries.items():
        if node not in system.indices:
            raise AnalysisError(f"{label} refers to an unknown node")
        i = system.indices[node]
        vector[i:i+3] = _vector(row, 3, label)
    if np.any(vector[~system.active]):
        raise AnalysisError(f"{label} acts on an inactive rotation")
    if initial and np.any(vector[system.fixed]):
        raise AnalysisError(f"{label} moves a support")
    return vector


def _named(system, values):
    result = {}
    for name, i in system.indices.items():
        result[name] = values[i:i+3].tolist()
        if not system.active[i+2]:
            result[name][2] = None
    return result


def _newmark(system, supports, M, damping, u, v, loads):
    """Yield each state until the next update. Caller copies retained vectors."""
    free = system.free
    _keys(damping, ("mass_per_s", "stiffness_s"))
    alpha = _number(damping["mass_per_s"], "mass damping coefficient")
    beta = _number(damping["stiffness_s"], "stiffness damping coefficient")
    if min(alpha, beta) < 0:
        raise AnalysisError("Specify non-negative Rayleigh coefficients")
    K = system.K
    C = alpha*M + beta*K
    ix = np.ix_(free, free)
    Mf, Kf, Cf = M[ix], K[ix], C[ix]
    a = np.zeros_like(u)
    # Reject unconstrained or singular models even if inertia could mask them.
    _solve(Kf, np.zeros(len(free)))
    previous = None
    previous_load = None
    initial_energy = float((v @ M @ v + u @ K @ u)/2)
    work, loss = 0., 0.
    for t, f in loads:
        if previous is None:
            if t != 0:
                raise AnalysisError("The first time must be zero")
            a[free], _ = _solve(Mf, f[free] - Kf@u[free] - Cf@v[free])
        else:
            dt = t - previous
            if dt <= 0:
                raise AnalysisError("Sample times must increase strictly")
            # Newmark gamma = 1/2 and beta = 1/4. Solve for next acceleration.
            old_v = v[free]
            u_pred = u[free] + dt*v[free] + (dt**2/4)*a[free]
            v_pred = v[free] + (dt/2)*a[free]
            effective = Mf + (dt/2)*Cf + (dt**2/4)*Kf
            a[free] = np.linalg.solve(effective, f[free] - Kf@u_pred - Cf@v_pred)
            u[free] = u_pred + (dt**2/4)*a[free]
            v[free] = v_pred + (dt/2)*a[free]
            # Average acceleration gives du = dt * (v0 + v1)/2 exactly.
            vm = (old_v + v[free])/2
            work += float(dt * (vm @ (f[free]+previous_load[free]))/2)
            loss += float(dt * (vm @ Cf @ vm))
        inertia, viscous, elastic = M@a, C@v, K@u
        residual = inertia + viscous + elastic - f
        relative = float(max(abs(residual[free])) /
                         max(1., *(max(abs(vec[free])) for vec in (f, inertia, viscous, elastic))))
        if relative > 1e-7:
            raise AnalysisError(f"Time sample at {t} failed the dynamic residual check")
        reactions = {k: (residual[i:i+3]*system.fixed[i:i+3]).tolist()
                     for k, i in system.indices.items() if k in supports}
        energy = float((v @ M @ v + u @ K @ u)/2)
        balance = energy + loss - initial_energy - work
        if abs(balance) > 1e-7 * max(1., abs(work), loss, energy, initial_energy):
            raise AnalysisError(f"Time sample at {t} failed the energy balance check")
        yield t, u, v, a, reactions, relative, energy, work, loss, balance
        previous, previous_load = t, f


@numerical
def transient_analysis(nodes, members, supports, mass_kg_m, point_masses, damping,
                       initial_displacements, initial_velocities, history):
    """Newmark average acceleration with specified Rayleigh damping.

    SI units. Nodal loads at each supplied time are absolute, not increments.
    Omitted nodal entries in any explicit state map mean zero at that time.
    """
    system, segments = _mesh(nodes, members, supports, {}, 1)
    if any("uniform" in m for m in members.values()):
        raise AnalysisError("Only nodal histories are supported in transient analysis")
    free = system.free
    if not len(free):
        raise AnalysisError("The model has no free degrees of freedom")
    if (not isinstance(history, list) or not 2 <= len(history) <= 10000
            or len(history)*len(system.K) > 150000
            or len(history)*len(free)**3 > 1e9):
        raise AnalysisError("Choose 2 to 10000 time samples within the small-model limit")
    M = _masses(system, segments, mass_kg_m, point_masses)
    u = _nodal(system, initial_displacements, "initial displacements", initial=True)
    v = _nodal(system, initial_velocities, "initial velocities", initial=True)

    def loads():
        for row in history:
            _keys(row, ("time_s", "loads"))
            yield _number(row["time_s"], "time"), _nodal(system, row["loads"], "time-history load")

    samples = []
    for t, u, v, a, reactions, relative, energy, *_ in _newmark(system, supports, M, damping, u, v, loads()):
        samples.append({
            "time_s": t, "displacements": _named(system, u), "velocities": _named(system, v),
            "accelerations": _named(system, a), "reactions": reactions,
            "energy_J": energy, "relative_residual": relative,
        })
    return {
        "review_required": True, "samples": samples,
        "solver": "NumPy " + np.__version__ + " / LAPACK",
        "scope": "Linear Newmark average acceleration. Consistent mass, Rayleigh damping. "
                 "No base motion. Repeat with smaller time steps to verify accuracy.",
    }


def _truss_state(system, displacement):
    """Engineering axial strain with exact current directions and tangent."""
    tangent = np.zeros_like(system.K)
    internal = np.zeros_like(system.f)
    bars = {}
    for key, e in system.elements.items():
        a, b = system.indices[e.start], system.indices[e.end]
        relative = (np.array(system.nodes[e.end]) - system.nodes[e.start]
                    + displacement[b:b+2] - displacement[a:a+2])
        length = float(np.linalg.norm(relative))
        if length < 1e-9:
            raise AnalysisError("A deformed truss member collapsed to zero length")
        axis = relative/length
        strain = (length-e.length)/e.length
        force = e.modulus * e.area * strain
        normal = np.outer(axis, axis)
        block = (e.modulus*e.area/e.length)*normal + (force/length)*(np.eye(2)-normal)
        tangent[a:a+2, a:a+2] += block
        tangent[b:b+2, b:b+2] += block
        tangent[a:a+2, b:b+2] -= block
        tangent[b:b+2, a:a+2] -= block
        internal[a:a+2] -= force*axis
        internal[b:b+2] += force*axis
        bars[key] = {
            "length_m": length, "axial_N": force,
            "axial_strain": strain, "axial_Pa": force/e.area,
        }
    return tangent, internal, bars


def _positive_direction(system, u, increment):
    """Conservatively reject a step that could cross a descending branch.

    On a straight Newton update the element direction vector is r+t*d.
    Projecting the tangent onto d yields a constant less EA times the
    squared cross product divided by |r+t*d|³. The cross product is constant.
    The shortest distance gives a lower bound over the *entire* update.
    """
    lower = []
    for e in system.elements.values():
        a, b = system.indices[e.start], system.indices[e.end]
        r = np.array(system.nodes[e.end]) - system.nodes[e.start] + u[b:b+2] - u[a:a+2]
        d = increment[b:b+2] - increment[a:a+2]
        dsq = float(d @ d)
        if not dsq:
            continue
        t = max(0., min(1., -float(r @ d)/dsq))
        nearest = float(np.linalg.norm(r+t*d))
        if nearest < 1e-9:
            return False
        cross = float(r[0]*d[1] - r[1]*d[0])
        lower.append(e.modulus*e.area*(dsq/e.length - cross**2/nearest**3))
    return math.fsum(lower) > 0


@numerical
def nonlinear_truss(nodes, members, supports, loads, increments, tolerance=1e-8, max_iterations=30):
    """Stable branches of planar elastic trusses under proportional dead load."""
    system = _assemble(nodes, members, supports, loads)
    if any(e.kind != "truss" for e in system.elements.values()):
        raise AnalysisError("Nonlinear analysis currently accepts truss members only")
    if type(increments) is not int or not 1 <= increments <= 128:
        raise AnalysisError("Choose 1 to 128 load increments")
    if type(max_iterations) is not int or not 1 <= max_iterations <= 100:
        raise AnalysisError("Choose 1 to 100 iterations per load increment")
    tolerance = _number(tolerance, "relative tolerance", positive=True)
    if not 1e-12 <= tolerance <= 1e-4:
        raise AnalysisError("Choose a relative tolerance from 1e-12 to 1e-4")
    free = system.free
    if not len(free):
        raise AnalysisError("The truss has no free degrees of freedom")
    if len(free)**3 * increments * max_iterations > 2e9:
        raise AnalysisError("Reduce the truss model or analysis limits")
    ix = np.ix_(free, free)
    u = np.zeros_like(system.f)
    steps = []
    for step in range(1, increments+1):
        fraction = step/increments
        external = fraction*system.f
        norm = max(1., float(np.linalg.norm(external[free])))
        for iteration in range(max_iterations+1):
            tangent, internal, bars = _truss_state(system, u)
            residual = external-internal
            error = float(np.linalg.norm(residual[free]))/norm
            # Positive definiteness is required even at the converged state.
            du, condition = _solve(tangent[ix], residual[free])
            if error <= tolerance:
                break
            if iteration == max_iterations:
                raise AnalysisError(f"Truss failed to converge at increment {step}")
            for cut in range(13):
                trial = u.copy()
                trial[free] += du/(2**cut)
                if not _positive_direction(system, u, trial-u):
                    continue
                trial_K, trial_f, _ = _truss_state(system, trial)
                trial_error = float(np.linalg.norm((external-trial_f)[free]))/norm
                if trial_error < error:
                    try:
                        np.linalg.cholesky(trial_K[ix])
                    except np.linalg.LinAlgError:
                        continue
                    u = trial
                    break
            else:
                raise AnalysisError(f"No stable residual decrease at increment {step}")
        reactions = {n: (-residual[i:i+3] * system.fixed[i:i+3]).tolist()
                     for n, i in system.indices.items() if n in supports}
        # Moment equilibrium is about current coordinates for this formulation.
        moment = 0.
        for n, i in system.indices.items():
            x, y = system.nodes[n]
            fx, fy = external[i:i+2] - residual[i:i+2]*system.fixed[i:i+2]
            moment += (x+u[i])*fy - (y+u[i+1])*fx
        steps.append({
            "fraction": fraction, "iterations": iteration, "relative_residual": error,
            "scaled_condition_number": condition, "sum_m_Nm": float(moment),
            "displacements": _named(system, u), "reactions": reactions, "members": bars,
        })
    return {
        "review_required": True, "steps": steps, "solver": "NumPy " + np.__version__ + " / LAPACK",
        "scope": "Geometrically nonlinear, linearly elastic truss. Fixed-direction nodal "
                 "loads. Stable load-controlled increments only. No post-buckling solution.",
    }
