"""Uniform base acceleration. Explicit samples, source, mass and time refinement."""
from __future__ import annotations

from .analysis import AnalysisError, _number, _vector, np
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical
from ._analysis_seismic import _source
from ._analysis_transient import _named, _newmark


_MEASURES = ("relative_displacement_m", "absolute_acceleration_m_s2", "base_reaction_N")


def _record(record, digest):
    _keys(record, ("basis_sha256", "source", "time_s_acceleration_m_s2"))
    if record["basis_sha256"] != digest:
        raise AnalysisError("Missing or stale motion basis. Check model, axis, site and revision")
    _label(record["source"], "acceleration record source")
    values = record["time_s_acceleration_m_s2"]
    if not isinstance(values, list) or not 2 <= len(values) <= 10000:
        raise AnalysisError("Supply two to 10000 [time s, ground acceleration m/s^2] pairs")
    rows = [_vector(row, 2, "ground acceleration sample") for row in values]
    if rows[0][0] != 0 or any(a[0] >= b[0] for a, b in zip(rows, rows[1:])):
        raise AnalysisError("Use strictly increasing record times from zero")
    return rows


def _grid(rows, n):
    yield rows[0]
    for (t0, g0), (t1, g1) in zip(rows, rows[1:]):
        for k in range(1, n):
            x = k / n
            yield t0 + x*(t1-t0), (1-x)*g0 + x*g1
        yield t1, g1


def _levels(levels, rows, system):
    if (not isinstance(levels, list) or not 1 <= len(levels) <= 7
            or any(type(n) is not int or not 1 <= n <= 256 for n in levels)
            or any(a >= b or b % a for a, b in zip(levels, levels[1:]))):
        raise AnalysisError("Use one to seven increasing nested integer subdivisions from 1 to 256")
    steps = len(levels)+(len(rows)-1)*sum(levels)
    if steps > 20000 or steps*len(system.f) > 200000 or steps*len(system.free)**3 > 1e9:
        raise AnalysisError("Time refinement exceeds the small-model limit")


def _peak(history, key):
    i, row = max(enumerate(history), key=lambda pair: abs(pair[1][key]))
    return dict(sample=i+1, time_s=row["time_s"], signed=row[key], magnitude=abs(row[key]))


def _solve_record(system, model, mass, p, direction, probe, damping, grid, retain):
    r = np.zeros_like(system.f)
    for i in system.indices.values():
        r[i+direction] = 1.
    loads = ((t, -g * p) for t, g in grid)
    states = _newmark(system, model["supports"], mass, damping,
                      np.zeros_like(r), np.zeros_like(r), loads)
    samples, history = [], []
    max_residual = max_energy_error = max_force_error = 0.
    for (t, u, v, a, reactions, residual, energy, work, loss, balance), (_, g) in zip(states, grid, strict=True):
        absolute = a + g*r
        # Sum the support forces at the same instant. The mass-proportional
        # damping term acts relative to the base, including the support rows.
        reaction = sum(force[direction] for force in reactions.values())
        inertial_sum = float(p @ absolute)
        mass_damping = float(damping["mass_per_s"] * (p @ v))
        error = reaction - inertial_sum - mass_damping
        if abs(error) > 1e-7*max(1., abs(reaction), abs(inertial_sum), abs(mass_damping)):
            raise AnalysisError(f"Time sample at {t} failed the total force check")
        history.append(dict(time_s=t, ground_m_s2=g,
                            relative_displacement_m=float(u[probe]),
                            absolute_acceleration_m_s2=float(absolute[probe]),
                            base_reaction_N=reaction))
        max_force_error = max(max_force_error, abs(error))
        max_energy_error = max(max_energy_error, abs(balance))
        max_residual = max(max_residual, residual)
        if retain:
            samples.append(dict(
                time_s=t, ground_m_s2=g, displacements=_named(system, u), velocities=_named(system, v),
                relative_accelerations=_named(system, a), absolute_accelerations=_named(system, absolute),
                reactions=reactions, absolute_inertia_N=inertial_sum, mass_damping_N=mass_damping,
                relative_mechanical_energy_J=energy, input_work_J=work, dissipation_J=loss,
                energy_error_J=balance, relative_residual=residual,
                end_rotations={name: [float(u[e.dofs[2]]), float(u[e.dofs[5]])]
                               for name, e in system.elements.items() if e.kind == "frame"},
            ))
    summary = dict(
        count=len(history), max_relative_residual=max_residual,
        max_force_error_N=max_force_error, max_energy_error_J=max_energy_error,
        peaks={key: _peak(history, key) for key in _MEASURES},
    )
    return samples, history, summary


@numerical
def seismic_history(model, context, record, damping, probe, subdivisions, absolute_tolerances):
    """Integrate relative coordinates for a ground acceleration applied to all supports."""
    system, segments, mass, p, axis, basis = _source(model, context)
    rows = _record(record, basis["basis_sha256"])
    _levels(subdivisions, rows, system)
    _keys(probe, ("node", "axis"))
    name = _label(probe["node"], "probe node")
    if name not in model["nodes"] or probe["axis"] not in ("x", "y"):
        raise AnalysisError("Select one original node and an x or y probe axis")
    position = system.indices[name] + int(probe["axis"] == "y")
    _keys(absolute_tolerances, _MEASURES)
    limits = {k: _number(absolute_tolerances[k], k+" time tolerance", positive=True) for k in _MEASURES}
    series, previous = [], None
    for n in subdivisions:
        grid = list(_grid(rows, n))
        samples, history, info = _solve_record(system, model, mass, p, axis, position,
                                                damping, grid, n == subdivisions[-1])
        info.update(subdivisions=n, common_time_max_change=None, peak_change=None,
                    within_tolerances=None)
        if previous:
            ratio = n // series[-1]["subdivisions"]
            change = {k: max(abs(new[k]-old[k]) for old, new in zip(previous, history[::ratio], strict=True))
                      for k in _MEASURES}
            delta = {k: abs(info["peaks"][k]["magnitude"] - series[-1]["peaks"][k]["magnitude"])
                     for k in _MEASURES}
            info.update(common_time_max_change=change, peak_change=delta,
                        within_tolerances=all(max(change[k], delta[k]) <= limits[k] for k in _MEASURES))
        previous = history
        series.append(info)
    converged = len(series) >= 3 and all(row["within_tolerances"] for row in series[-2:])
    warnings = [] if converged else ["Two successive time refinements within tolerance remain unverified."]
    if any(rows[k][1] != 0. for k in (0, -1)):
        warnings.append("The record begins or ends with nonzero ground acceleration. Check its boundaries.")
    return dict(
        review_required=True, solver="NumPy " + np.__version__ + " / LAPACK",
        basis=basis, record_sha256=fingerprint(record), segments=segments,
        nodes={k: list(xy) for k, xy in system.nodes.items()},
        element_nodes={k: [e.start, e.end] for k, e in system.elements.items()},
        probe=dict(probe), history=history, samples=samples, peaks=series[-1]["peaks"], refinement=series,
        two_successive_changes_within_tolerance=converged, warnings=warnings,
        scope="Uniform single-axis support acceleration from a supplied piecewise-linear record. "
              "Zero initial relative motion and linear Newmark average acceleration. "
              "Displacements, velocities and Rayleigh damping are relative to the ground. "
              "Base reactions include support inertia. Peaks cover sampled times only. "
              "No baseline correction, record extension, scale factors, nonlinear response or hazard model.",
    )
