"""Continuous-time extrema of linear oscillators under piecewise-linear excitation."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError, _number
from ._analysis_loads import fingerprint
from ._analysis_modes import _modes, numerical
from ._analysis_motion import _record
from ._analysis_seismic import _source, _spectrum


def _turns(a, b, zeta, d, h):
    """Interior zeros of a damped homogeneous response with initial y=a, y'=b."""
    if a == b == 0.:
        return []
    phase = math.atan2(-a*d, b+zeta*a) % math.pi
    if phase == 0.:
        phase = math.pi
    result = []
    while phase < d*h:
        result.append(min(h, phase/d))
        phase += math.pi
    return result


def _stationary(derivative, knots):
    """Bracket each zero with successive turning points of the derivative."""
    a = knots[0]
    va = derivative(a)
    for b in knots[1:]:
        vb = derivative(b)
        if va == 0.:
            yield a
        elif (va < 0. < vb) or (vb < 0. < va):
            lo, hi = a, b
            for _ in range(57):
                mid = (lo+hi)/2
                if mid == lo or mid == hi:
                    break
                vm = derivative(mid)
                if vm == 0.:
                    lo = hi = mid
                    break
                if (vm < 0.) == (va < 0.):
                    lo = mid
                else:
                    hi = mid
            yield (lo+hi)/2
        a, va = b, vb


def _interval(q, p, g, slope, zeta, d, h):
    """Propagate q=omega² u and p=omega v in dimensionless time x=omega t.

    With ground acceleration g + x*slope, r=q'' solves a homogeneous oscillator.
    The short-step series avoids cancellation of the particular solution.
    """
    r = -q-2*zeta*p-g
    s = -p-2*zeta*r-slope
    initial = q+g-2*zeta*slope
    velocity = p+slope
    coefficients = [q, p, r/2, s/6]

    def state(x):
        if x == 0.:
            return q, p, r
        if x < .25:
            if len(coefficients) == 4:
                for i in range(4, 24):
                    coefficients.append(-(2*zeta*(i-1)*coefficients[-1]+coefficients[-2])/(i*(i-1)))
            u, v, a = coefficients[-1], 0., 0.
            for c in reversed(coefficients[:-1]):
                u, v, a = c+x*u, u+x*v, 2*v+x*a
            return u, v, a
        e = math.exp(-zeta*x)
        ec, es = e*math.cos(d*x), e*math.sin(d*x)/d
        return (initial*ec+(velocity+zeta*initial)*es-g+(2*zeta-x)*slope,
                velocity*ec-(initial+zeta*velocity)*es-slope,
                r*ec+(s+zeta*r)*es)

    # q'=p. Absolute acceleration = -q - 2*zeta*p. Its second derivative,
    # -r-2*zeta*r', also solves the homogeneous oscillator equation.
    rp = _turns(r, s, zeta, d, h)
    ap = _turns(-r-2*zeta*s, -s+2*zeta*(r+2*zeta*s), zeta, d, h)

    def da(x):
        _, v, a = state(x)
        return -v-2*zeta*a

    candidates = set(rp)
    candidates.update(_stationary(lambda x: state(x)[1], [0., *rp, h]))
    candidates.update(_stationary(da, [0., *ap, h]))
    candidates.add(h)
    for x in sorted(candidates):
        yield x, state(x)


def _oscillator(rows, period, zeta):
    if period == 0.:
        time, ground = max(rows, key=lambda row: abs(row[1]))
        return dict(period_s=0., relative_displacement_m=0., relative_velocity_m_s=0.,
                    pseudo_velocity_m_s=0., pseudo_acceleration_m_s2=abs(ground),
                    absolute_acceleration_m_s2=abs(ground), sampled_pseudo_acceleration_m_s2=abs(ground),
                    displacement_peak_time_s=0., velocity_peak_time_s=0., absolute_peak_time_s=time)
    omega = math.tau/period
    d = math.sqrt((1.-zeta)*(1.+zeta))
    q = p = qmax = pmax = amax = sampled = tq = tp = ta = 0.
    for (start, low), (end, high) in zip(rows, rows[1:]):
        h = omega*(end-start)
        if h < 1e-12:
            raise AnalysisError("Record interval too short relative to the requested vibration period")
        slope = (high-low)/h
        for x, (q, p, _) in _interval(q, p, low, slope, zeta, d, h):
            time = end if x == h else start+x/omega
            absolute = abs(q+2*zeta*p)
            if abs(q) > qmax:
                qmax, tq = abs(q), time
            if abs(p) > pmax:
                pmax, tp = abs(p), time
            if absolute > amax:
                amax, ta = absolute, time
        sampled = max(sampled, abs(q))
    return dict(period_s=period, relative_displacement_m=qmax/omega**2,
                relative_velocity_m_s=pmax/omega, pseudo_velocity_m_s=qmax/omega,
                pseudo_acceleration_m_s2=qmax, absolute_acceleration_m_s2=amax,
                sampled_pseudo_acceleration_m_s2=sampled, displacement_peak_time_s=tq,
                velocity_peak_time_s=tp, absolute_peak_time_s=ta)


def _damping(damping_ratio):
    zeta = _number(damping_ratio, "oscillator damping ratio", positive=True)
    if zeta >= 1.:
        raise AnalysisError("Specify a positive underdamped oscillator ratio below one")
    return zeta


def _periods(periods_s):
    if not isinstance(periods_s, list) or not 2 <= len(periods_s) <= 4000:
        raise AnalysisError("Provide two to 4000 increasing sample periods from zero seconds")
    periods = [_number(t, "oscillator period") for t in periods_s]
    if periods[0] != 0. or any(a >= b for a, b in zip(periods, periods[1:])):
        raise AnalysisError("Provide increasing sample periods from zero seconds")
    return periods


def _budget(duration, count, periods, directions=1):
    if (len(periods)>4096 or directions*len(periods)*count > 250000 or
            directions*sum(duration/t for t in periods[1:]) > 50000):
        raise AnalysisError("Reduce record length, high frequencies or number of oscillator periods")


@numerical
def record_spectrum(model, context, record, periods_s, damping_ratio, modal_samples):
    """Generate an identified elastic spectrum from a recorded or synthetic trace."""
    system, _, M, _, _, basis = _source(model, context)
    rows = _record(record, basis["basis_sha256"])
    zeta = _damping(damping_ratio)
    periods = _periods(periods_s)
    if type(modal_samples) is not int or not 0 <= modal_samples <= 32:
        raise AnalysisError("Choose zero to 32 additional periods at model frequencies")
    modes = []
    if modal_samples:
        modal = _modes(system, M, modal_samples, modal=True, response_vectors=[])
        if len(modal["modes"]) != modal_samples:
            raise AnalysisError("The model has fewer positive modes than requested")
        modes = [1./entry["frequency_Hz"] for entry in modal["modes"]]
        periods = sorted(set(periods+modes))
    _budget(rows[-1][0],len(rows),periods)
    results = [_oscillator(rows, period, zeta) for period in periods]
    record_id = fingerprint(record)
    pairs = [[item["period_s"], item["pseudo_acceleration_m_s2"]] for item in results]
    table = dict(basis_sha256=basis["basis_sha256"], damping_ratio=zeta,
                 source="Piecewise linear record SHA-256 " + record_id, period_s_sa_m_s2=pairs,
                 origin=dict(record=deepcopy(record), periods_s=list(periods_s), modal_samples=modal_samples))
    _spectrum({k: v for k, v in table.items() if k != "origin"}, basis["basis_sha256"])
    warnings = []
    if rows[0][1] != 0. or rows[-1][1] != 0.:
        warnings.append("The supplied record begins or ends at nonzero acceleration.")
    if max(b[0]-a[0] for a, b in zip(rows, rows[1:]))*2 >= periods[1]:
        warnings.append("Short periods reach twice the widest record interval or less. Review bandwidth.")
    return dict(
        basis=basis, record_sha256=record_id, review_required=True, warnings=warnings,
        modal_periods_s=modes, results=results, spectrum=table, spectrum_sha256=fingerprint(table),
        scope="Finite-duration elastic oscillator response to piecewise-linear support acceleration. "
              "Zero relative initial conditions. Peaks include stationary points between samples. "
              "Pseudo-acceleration comes from maximum relative displacement. The zero-period entry "
              "is the peak ground acceleration. No extrapolated decay, scaling, hazard or code factors.",
    )
