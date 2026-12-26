"""Explicit support motion and bilateral elastic supports for linear static frames."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .analysis import AnalysisError, _ids, _solve, _station, _vector, np
from ._analysis_loads import _keys, _label


@dataclass
class _Static:
    u: object
    condition: float | None
    residual: object
    displacements: dict
    reactions: dict
    boundary: dict
    roundoff: float


def _spring(spec, node, n, available):
    _keys(spec, ("matrix", "ground"))
    data = spec["matrix"]
    if not isinstance(data, (list, tuple)) or len(data) != n:
        raise AnalysisError(f"{node} needs a {n} by {n} elastic support matrix")
    matrix = np.array([_vector(row, n, node+" spring matrix row") for row in data])
    ground = np.array(_vector(spec["ground"], n, node+" spring ground motion"))
    if not np.array_equal(matrix, matrix.T):
        raise AnalysisError(f"{node} spring matrix must be symmetric")
    diag = matrix.diagonal()
    present = diag > 0.
    if not any(present) or np.any(matrix[~present] != 0.):
        raise AnalysisError(f"{node} needs positive stiffness on every participating axis")
    if any(present & ~available):
        raise AnalysisError(f"{node} cannot have a spring on a fixed or inactive component")
    if any(ground[~present]):
        raise AnalysisError(f"{node} has ground motion on an axis without a spring")
    # Check dimensionless coordinates so rotations and translations have
    # comparable numerical tolerances. A skew roller may be rank deficient.
    normalise = diag[present]**-.5
    check = matrix[np.ix_(present, present)]*normalise[:, None]*normalise[None, :]
    if np.linalg.eigvalsh(check)[0] < -1e-12:
        raise AnalysisError(f"{node} spring matrix has a negative elastic mode")
    return matrix, ground


def static_solution(stiffness, load, active, fixed, indices, supports, n, boundary):
    """Keep the member stiffness and original loads for independent recovery."""
    free = np.flatnonzero(active & ~fixed)
    u = np.zeros_like(load)
    matrix, rhs = stiffness, load
    details, springs = {}, {}
    if boundary is not None:
        _ids(boundary, "boundary")
        if not boundary or boundary.keys()-supports.keys():
            raise AnalysisError("Identify each changed support in the support flags")
        matrix, rhs = stiffness.copy(), load.copy()
        for node, spec in sorted(boundary.items()):
            _keys(spec, ("source",), ("prescribed", "spring"))
            source = _label(spec["source"], node+" support source")
            if len(spec) == 1:
                raise AnalysisError(f"{node} must specify a support motion or elastic support")
            part = slice(indices[node], indices[node]+n)
            if "prescribed" in spec:
                prescribed = np.array(_vector(spec["prescribed"], n, node+" prescribed motion"))
                if any(prescribed[~fixed[part]]) or not any(fixed[part]):
                    raise AnalysisError(f"{node} prescribed motion requires fixed components")
                u[part] = prescribed
            if "spring" in spec:
                k, ground = _spring(spec["spring"], node, n, active[part] & ~fixed[part])
                matrix[part, part] += k
                rhs[part] += k @ ground
                springs[node] = k, ground
            details[node] = dict(source=source, prescribed=u[part].tolist())
        rhs -= matrix @ u
    u[free], condition = _solve(matrix[np.ix_(free, free)], rhs[free])
    residual = stiffness @ u - load
    displacements, reactions = {}, {}
    magnitude = 0.
    if details:
        magnitude = float(abs(u) @ (np.abs(stiffness) @ abs(u) + abs(load)))
    for uid, i in indices.items():
        part = slice(i, i+n)
        displacements[uid] = [float(v) if enabled else None for v, enabled in zip(u[part], active[part])]
        if uid not in supports:
            continue
        reaction = np.where(fixed[part], residual[part], 0.)
        if uid in details:
            row = details[uid]
            row.update(fixed_reaction=reaction.tolist(), prescribed_work_J=float(reaction @ u[part])/2)
            if uid in springs:
                k, g = springs[uid]
                extension = u[part]-g
                restoring = -k @ extension
                movement = abs(u[part])+abs(g)
                magnitude += float(movement @ np.abs(k) @ movement)
                stored = -float(restoring @ extension)/2
                if stored < -1e-12*float(abs(extension) @ np.abs(k) @ abs(extension)):
                    raise AnalysisError(f"{uid} elastic support released negative strain energy")
                residual[part] -= restoring
                reaction += restoring
                row.update(ground=g.tolist(), relative_motion=extension.tolist(),
                           spring_reaction=restoring.tolist(), spring_strain_energy_J=max(0., stored),
                           ground_work_J=float(restoring @ g)/2)
        reactions[uid] = reaction.tolist()
    return _Static(u, condition, residual, displacements, reactions, details,
                   float(64*np.finfo(float).eps*magnitude))


def energy_check(solution, member_energy, load_work):
    """Include work at prescribed coordinates and at moving spring anchors."""
    boundary = solution.boundary
    extra = {}
    if boundary:
        strain = math.fsum(r.get("spring_strain_energy_J", 0.) for r in boundary.values())
        increments = [r[key] for r in boundary.values() for key in ("prescribed_work_J", "ground_work_J")
                      if key in r]
        extra = dict(boundary=boundary, member_strain_energy_J=math.fsum(member_energy),
                     mechanical_load_work_J=math.fsum(load_work), spring_strain_energy_J=strain,
                     boundary_work_J=math.fsum(increments), energy_roundoff_estimate_J=solution.roundoff)
        member_energy = [*member_energy, strain]
        load_work = [*load_work, *increments]
    total, applied = math.fsum(member_energy), math.fsum(load_work)
    scale = max(1e-12, total, math.fsum(map(abs, load_work)))
    error = abs(total-applied)
    # A rigid settlement can generate roundoff reactions on a zero-energy
    # mechanism of the unsupported structure. Never call it a relative pass.
    if error > 1e-7*scale and error > solution.roundoff:
        raise AnalysisError("The elastic solution failed the strain energy check")
    relative = error/scale
    if boundary:
        extra.update(energy_balance="roundoff_limited" if relative > 1e-7 else "within_tolerance",
                     energy_difference_J=error)
    return dict(strain_energy_J=total, external_work_J=applied, relative_energy_residual=relative, **extra)


def plane_work(system, solution, loads):
    """Integrate strain and force work, including motion within a loaded member."""
    work = [float(solution.u[system.indices[k]:system.indices[k]+3] @ loads[k])/2
            for k in sorted(loads)]
    strain = []
    a = math.sqrt(.6)
    for member in system.elements.values():
        local = member.rotation @ solution.u[member.dofs]
        end_force = member.stiffness @ local - member.forces
        c, s = member.direction
        qx, qy = member.local_load
        for xi, weight in ((-a, 5/9), (0., 8/9), (a, 5/9)):
            cut = _station(member, local, end_force, (1.+xi)/2)
            integrand = cut["axial_N"]**2/member.area
            if member.inertia is not None:
                integrand += cut["moment_Nm"]**2/member.inertia
            factor = member.length*weight/4
            strain.append(factor*integrand/member.modulus)
            work.append(factor*((c*qx-s*qy)*cut["ux_m"]+(s*qx+c*qy)*cut["uy_m"]))
    return energy_check(solution, strain, work)
