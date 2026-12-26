"""Single-axis linear response spectrum under explicitly supplied pseudo-accelerations."""
from __future__ import annotations

from dataclasses import replace
import math

from .analysis import AnalysisError, _check_equilibrium, _number, _solve, _vector, np
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import _mesh, _masses, _modes, numerical
from ._analysis_transient import _named


def _source(model, context):
    _keys(model, ("nodes", "members", "supports", "mass_kg_m", "point_masses", "divisions"))
    _keys(context, ("site", "source", "revision", "review_reference", "direction"))
    for key, value in context.items():
        _label(value, key)
    if context["direction"] not in ("x", "y"):
        raise AnalysisError("Specify x or y as the uniform acceleration axis")
    axis = int(context["direction"] == "y")
    system, segments = _mesh(model["nodes"], model["members"], model["supports"], {}, model["divisions"])
    if any("uniform" in item for item in model["members"].values()):
        raise AnalysisError("Remove initial loads from the unstressed spectrum model")
    M = _masses(system, segments, model["mass_kg_m"], model["point_masses"])
    r = np.zeros_like(system.f)
    for i in system.indices.values():
        r[i+axis] = 1.
    # Consistent element mass connects supported translations to the free
    # coordinates. Project the *full* rigid translation before restriction.
    p = M @ r
    free = system.free
    if not len(free):
        raise AnalysisError("The spectrum model has no free degrees of freedom")
    ix = np.ix_(free, free)
    _solve(system.K[ix], np.zeros(len(free)))
    u, _ = _solve(M[ix], p[free])
    projected = float(u @ p[free])
    total = float(r @ p)
    if not 0 < projected <= total*(1+1e-8):
        raise AnalysisError("No valid dynamic mass available along this axis")
    basis = dict(
        basis_sha256=fingerprint(dict(schema="seismic-uniform-v1", model=model, context=context)),
        direction=context["direction"], total_mass_kg=total, accessible_modal_mass_kg=projected,
        support_constrained_mass_kg=max(0., total-projected), free_coordinates=len(free),
        review_required=True,
    )
    return system, segments, M, p, axis, basis


@numerical
def seismic_basis(model, context):
    """Identify the mass model, support constraints, direction, site and revision."""
    return _source(model, context)[-1]


def _spectrum(spectrum, digest):
    _keys(spectrum, ("basis_sha256", "source", "damping_ratio", "period_s_sa_m_s2"))
    if spectrum["basis_sha256"] != digest:
        raise AnalysisError("Missing or stale seismic basis. Check model, mass and site context")
    _label(spectrum["source"], "spectrum source")
    ratio = _number(spectrum["damping_ratio"], "modal damping ratio", positive=True)
    if ratio >= 1:
        raise AnalysisError("An underdamped spectrum is required")
    values = spectrum["period_s_sa_m_s2"]
    if not isinstance(values, list) or not 2 <= len(values) <= 4096:
        raise AnalysisError("Supply two to 4096 [period s, pseudo-acceleration m/s^2] pairs")
    rows = [_vector(row, 2, "spectrum point") for row in values]
    if any(min(row) < 0 for row in rows) or any(a[0] >= b[0] for a, b in zip(rows, rows[1:])):
        raise AnalysisError("Use increasing nonnegative periods and nonnegative accelerations")
    return ratio, rows


def _ordinate(values, period):
    for (a, low), (b, high) in zip(values, values[1:]):
        if a <= period <= b:
            t = (period-a)/(b-a)
            return (1-t)*low + t*high
    raise AnalysisError(f"Period {period:.10g} s lies outside the supplied spectrum")


def _correlation(frequencies, damping, combination):
    if combination not in ("CQC", "SRSS"):
        raise AnalysisError("Choose CQC or SRSS")
    rho = np.eye(len(frequencies))
    for i, first in enumerate(frequencies):
        for j, second in enumerate(frequencies[:i]):
            r = min(first, second)/max(first, second)
            if combination == "SRSS":
                if math.isclose(r, 1., rel_tol=1e-8):
                    raise AnalysisError("SRSS cannot separate repeated modes. Review CQC")
            else:
                coefficient = (8*damping**2*(1+r)*r**1.5 /
                               ((1-r*r)**2 + 4*damping**2*r*(1+r)**2))
                rho[i, j] = rho[j, i] = coefficient
    return rho


def _absolute(values, rho):
    """Each output component has its own independent peak estimate."""
    matrix = np.asarray(values, dtype=float)
    flat = matrix.reshape(len(matrix), -1)
    squared = np.sum(flat*(rho @ flat), axis=0)
    if np.any(squared < -1e-11*np.sum(flat**2, axis=0)):
        raise AnalysisError("Invalid modal peak combination")
    return np.sqrt(np.maximum(0., squared)).reshape(matrix.shape[1:])


def _reactions(system, supports, vector):
    return {key: vector[i:i+3].tolist() for key, i in system.indices.items() if key in supports}


@numerical
def seismic_spectrum(model, context, spectrum, modes, combination, min_mass_fraction):
    """Pseudo-acceleration spectrum response with equal modal damping and uniform supports."""
    system, segments, mass, influence, axis, basis = _source(model, context)
    table, record_source = spectrum, None
    if isinstance(spectrum, dict) and "origin" in spectrum:
        # Recompute the curve before trusting any imported ordinate or provenance.
        from ._analysis_spectra import record_spectrum

        table = {k: v for k, v in spectrum.items() if k != "origin"}
        _keys(spectrum["origin"], ("record", "periods_s", "modal_samples"))
        record_source = record_spectrum(model, context, damping_ratio=table.get("damping_ratio"),
                                        **spectrum["origin"])
        if fingerprint(spectrum) != record_source["spectrum_sha256"]:
            raise AnalysisError("The derived spectrum changed. Recompute it from its record")
    damping, points = _spectrum(table, basis["basis_sha256"])
    threshold = _number(min_mass_fraction, "minimum fraction of total mass", positive=True)
    if threshold > 1:
        raise AnalysisError("Minimum mass fraction cannot exceed one")
    shapes = []
    results = _modes(system, mass, modes, modal=True, response_vectors=shapes)
    frequencies = [mode["frequency_Hz"] for mode in results["modes"]]
    rho = _correlation(frequencies, damping, combination)
    if not shapes:
        raise AnalysisError("No resolved modal response")
    displacements, reactions, totals, actions = [], [], [], []
    participated = []
    for mode, phi in zip(results["modes"], shapes, strict=True):
        omega = 2*math.pi*mode["frequency_Hz"]
        period = 1/mode["frequency_Hz"]
        acceleration = _ordinate(points, period)
        participation = float(phi @ influence)
        amplitude = participation*acceleration/omega**2
        movement = amplitude*phi
        modal_load = (mass @ phi)*(participation*acceleration)
        residual = system.K @ movement - modal_load
        support = system.fixed*residual
        reaction = _reactions(system, model["supports"], support)
        balance = _check_equilibrium(replace(system, f=modal_load), residual, reaction)
        m = participation**2
        shear = math.fsum(vector[axis] for vector in reaction.values())
        if abs(shear + m*acceleration) > 1e-7*max(
                1., math.fsum(abs(v[axis]) for v in reaction.values()), m*acceleration):
            raise AnalysisError("Modal base action disagrees with participating mass")
        internal = {name: element.stiffness @ (element.rotation @ movement[element.dofs])
                    for name, element in system.elements.items()}
        displacements.append(movement)
        reactions.append(support)
        totals.append(shear)
        actions.append(internal)
        participated.append(m)
        mode.update(
            period_s=period, pseudo_acceleration_m_s2=acceleration,
            participation_sqrt_kg=participation, effective_mass_kg=m,
            mass_fraction=m/basis["total_mass_kg"], modal_coordinate_sqrt_kg_m=amplitude,
            base_reaction_N=shear, displacements=_named(system, movement), reactions=reaction,
            local_end_actions={k: v.tolist() for k, v in internal.items()}, equilibrium=balance,
        )
    resolved = math.fsum(participated)
    if resolved > basis["accessible_modal_mass_kg"]*(1+1e-7):
        raise AnalysisError("Inconsistent modal mass closure")
    fraction = resolved/basis["total_mass_kg"]
    warnings = []
    if record_source:
        results["record_sha256"] = record_source["record_sha256"]
        warnings.extend(record_source["warnings"])
        if len(record_source["modal_periods_s"]) < modes:
            warnings.append("Some requested modal periods may use linear interpolation between ordinates.")
    if fraction < threshold:
        warnings.append("The selected modes miss the project mass target. Review support mass and truncation.")
    if combination == "SRSS":
        warnings.append("SRSS omits cross-correlation. Confirm adequate frequency separation independently.")
    # Static end actions of an axial-only truss have no moment components.
    peaks = {
        "base_reaction_N": float(_absolute(totals, rho)),
        "displacements": _named(system, _absolute(displacements, rho)),
        "reactions": _reactions(system, model["supports"], _absolute(reactions, rho)),
        "local_end_actions": {
            name: _absolute([row[name] for row in actions], rho).tolist() for name in system.elements
        },
    }
    results.update(
        basis=basis, segments=segments, spectrum_sha256=fingerprint(spectrum),
        resolved_mass_kg=resolved, mass_fraction=fraction,
        unresolved_modal_mass_kg=max(0., basis["accessible_modal_mass_kg"]-resolved),
        meets_declared_mass_target=fraction >= threshold,
        combination=combination, correlation=rho.tolist(), warnings=warnings, absolute_peaks=peaks,
        scope="Uniform one-axis linear spectrum. Supplied pseudo-acceleration with equal modal damping. "
              "Component peaks have no simultaneous sign or time. End actions are elastic restoring "
              "actions in local axes. No residual-mass correction, multiple-support motion, "
              "direction combination, code scaling, capacity or site-hazard calculation.",
    )
    return results
