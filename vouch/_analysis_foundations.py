"""Static screening of rigid rectangular bases under a no-tension pressure law."""
from __future__ import annotations

import math

from .analysis import AnalysisError, _ids, _number, _solve, _vector, np, warehouse_analysis
from ._analysis_loads import _keys, _label
from ._analysis_modes import numerical


_SQUARE = ((-1., -1.), (1., -1.), (1., 1.), (-1., 1.))


def _pressure(coeff, xy):
    return float(coeff[0]+coeff[1]*xy[0]+coeff[2]*xy[1])


def _contact(coeff):
    """Clip a dimensionless square by positive pressure. Integrate its moments."""
    polygon = []
    for a, b in zip(_SQUARE, _SQUARE[1:] + _SQUARE[:1]):
        start, end = _pressure(coeff, a), _pressure(coeff, b)
        if start >= 0:
            polygon.append(a)
        if (start < 0 < end) or (end < 0 < start):
            f = start/(start-end)
            polygon.append(tuple((1-f)*x+f*y for x, y in zip(a, b)))
    terms = []
    for (x, y), (s, t) in zip(polygon, polygon[1:]+polygon[:1]):
        cross = x*t-s*y
        terms.append((cross/2, cross*(x+s)/6, cross*(y+t)/6,
                      cross*(x*x+x*s+s*s)/12, cross*(y*y+y*t+t*t)/12,
                      cross*(2*x*y+x*t+s*y+2*s*t)/24))
    if not terms:
        return [], np.zeros((3, 3))
    area, sx, sy, xx, yy, xy = map(math.fsum, zip(*terms))
    return polygon, np.array([[area, sx, sy], [sx, xx, xy], [sy, xy, yy]])


def _criterion(criterion):
    if criterion is None:
        return None
    _keys(criterion, ("source", "allowable_Pa"))
    _label(criterion["source"], "pressure criterion source")
    return _number(criterion["allowable_Pa"], "pressure criterion", positive=True)


@numerical
def pad_contact(size_m, vertical_N, eccentricity_m, criterion=None):
    """Rigid rectangle on uniform linear compression-only springs.

    Loads enter as a positive downward magnitude and its resultant offsets
    from the base centre along local x and y. The load includes all weights.
    """
    width, length = _vector(size_m, 2, "size_m")
    if min(width, length) < 1e-8:
        raise AnalysisError("Specify positive footing dimensions")
    ex, ey = _vector(eccentricity_m, 2, "eccentricity_m")
    vertical = _number(vertical_N, "vertical_N", positive=True)
    limit = _criterion(criterion)
    hx, hy = width/2, length/2
    target = np.array([1., ex/hx, ey/hy])
    if max(abs(target[1:])) >= 1:
        raise AnalysisError("The resultant lies at or beyond an edge. No compressive equilibrium")
    # Start from the full-contact solution. The active-region moment matrix
    # is also the exact derivative because pressure vanishes at its boundary.
    coeff = target*np.array([.25, .75, .75])
    for iteration in range(61):
        polygon, jac = _contact(coeff)
        residual = target-jac@coeff
        error = float(np.linalg.norm(residual))
        if error < 1e-10:
            break
        if iteration == 60:
            raise AnalysisError("Partial footing contact did not converge")
        step, _ = _solve(jac, residual)
        for cut in range(16):
            trial = coeff + step/(2**cut)
            _, next_jac = _contact(trial)
            if np.linalg.norm(target-next_jac@trial) < error:
                coeff = trial
                break
        else:
            raise AnalysisError("No decreasing step for the partial footing contact")
    factor = vertical/(hx*hy)
    values = [_pressure(coeff, p)*factor for p in _SQUARE]
    peak = max(values)
    full = min(values) >= -1e-12*peak
    return {
        "review_required": True, "contact": "full" if full else "partial",
        "contact_area_m2": float(jac[0, 0]*hx*hy),
        "contact_fraction": float(jac[0, 0]/4),
        "positive_polygon_xy_m": [[x*hx, y*hy] for x, y in polygon],
        "pressure_coefficients": {"constant_Pa": float(coeff[0]*factor),
                                  "x_Pa_per_m": float(coeff[1]*factor/hx),
                                  "y_Pa_per_m": float(coeff[2]*factor/hy)},
        "corners": [{"xy_m": [x*hx, y*hy], "pressure_Pa": max(value, 0.)}
                    for (x, y), value in zip(_SQUARE, values)],
        "max_pressure_Pa": peak, "min_pressure_Pa": max(0., min(values)),
        "criterion_ratio": peak/limit if limit else None,
        "iterations": iteration, "normalized_equilibrium_error": error,
        "scope": "Pressure is the positive part of an affine field. Rigid pad, "
                 "uniform independent springs. No settlement, soil capacity or code assessment.",
    }


@numerical
def portal_contact(params, foundation):
    """Transfer the gravity portal reactions to explicitly centred foundation bases."""
    _keys(foundation, ("size_m", "reaction_height_m", "centred_weight_N", "source"), ("criterion",))
    _label(foundation["source"], "foundation load source")
    size = _vector(foundation["size_m"], 2, "transverse and longitudinal dimensions")
    height = _number(foundation["reaction_height_m"], "reaction_height_m")
    weight = _number(foundation["centred_weight_N"], "centred_weight_N")
    if height < 0 or weight < 0 or min(size) <= 0:
        raise AnalysisError("Invalid foundation dimensions, reaction lever or centred weight")
    _criterion(foundation.get("criterion"))
    portal = warehouse_analysis(params)
    if portal["status"] != "calculated":
        raise AnalysisError(f"Complete the portal study first: {portal['missing']} {portal['issues']}")
    bases = {}
    for name, (rx, ry, moment) in portal["results"]["reactions"].items():
        load = ry+weight
        if load <= 0:
            raise AnalysisError("The support has no net downward load")
        # The frame applies the opposite of its support reactions to the pad.
        ecc = (moment-height*rx)/load
        if abs(ecc) >= size[0]/2:
            contact = {"status": "blocked", "reason": "Resultant at or beyond the pad edge"}
        else:
            contact = pad_contact(size, load, [ecc, 0.], foundation.get("criterion"))
        bases[name] = {
            "transverse_force_N": -rx, "downward_N": load,
            "counterclockwise_moment_at_contact_Nm": height*rx-moment,
            "transverse_eccentricity_m": ecc, "bearing": contact,
        }
    return {"review_required": True, "portal": portal["summary"], "bases": bases,
            "scope": "Frame reaction transfer to separate centred pads. Add all other centred "
                     "loads explicitly. No resistance to horizontal sliding is assumed."}


@numerical
def retaining_wall(ground, base_width_m, vertical_actions, pressure_base_height_m,
                   base_friction, criterion=None):
    """One metre of a vertical wall. Position x increases from toe toward heel."""
    from .civil_ground import rankine

    _criterion(criterion)
    width = _number(base_width_m, "base_width_m", positive=True)
    rise = _number(pressure_base_height_m, "pressure_base_height_m")
    _keys(base_friction, ("coefficient", "source"))
    mu = _number(base_friction["coefficient"], "base friction coefficient")
    _label(base_friction["source"], "base_friction source")
    if mu < 0 or rise < 0:
        raise AnalysisError("Base friction and offset cannot be negative")
    _ids(vertical_actions, "vertical_actions")
    if not 1 <= len(vertical_actions) <= 128:
        raise AnalysisError("Supply wall weights and vertical actions")
    loads, resistance, uplift = [], [], []
    for name, row in sorted(vertical_actions.items()):
        _keys(row, ("source", "downward_kN_m", "from_toe_m"))
        _label(row["source"], "vertical action source")
        load = _number(row["downward_kN_m"], "downward_kN_m")
        offset = _number(row["from_toe_m"], "from_toe_m")
        if not 0 <= offset <= width:
            raise AnalysisError(f"{name} is outside the base")
        loads.append(load)
        (resistance if load >= 0 else uplift).append(abs(load)*offset)
    thrust = rankine(ground)
    horizontal = thrust["total_horizontal_kN_m"]
    overturn = thrust["overturning_kNm_m"] + horizontal*rise + math.fsum(uplift)
    resisting = math.fsum(resistance)
    vertical = math.fsum(loads)
    x = (resisting-overturn)/vertical if vertical > 0 else None
    if x is None or not 0 < x < width:
        bearing = {"status": "blocked", "reason": "No positive vertical contact equilibrium"}
    else:
        bearing = pad_contact([width, 1.], 1000*vertical, [x-width/2, 0.], criterion)
    return {
        "review_required": True, "lateral": thrust, "downward_kN_m": vertical,
        "resisting_kNm_m": resisting, "overturning_kNm_m": overturn,
        "resultant_from_toe_m": x, "bearing": bearing,
        "resistance_to_overturning_ratio": resisting/overturn if overturn > 0 else None,
        "friction_to_thrust_ratio": mu*vertical/horizontal if vertical > 0 and horizontal > 0 else None,
        "scope": "One-metre strip under static Rankine pressure. No passive or cohesion credit. "
                 "Supply all uplift explicitly as negative vertical action. "
                 "No resistance factors, global slope, stem, sliding key or seismic assessment.",
    }
