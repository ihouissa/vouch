"""Finite-record spectra for a pinned frame and one to three signed input axes."""
from __future__ import annotations

from copy import deepcopy

from .analysis import AnalysisError,_ids
from ._analysis_loads import _keys,fingerprint
from ._analysis_modes import numerical
from ._analysis_seismic import _spectrum
from ._analysis_spatial_history import record_values
from ._analysis_spatial_modes import _solve_modes
from ._analysis_spatial_spectrum import _basis
from ._analysis_spectra import _budget,_damping,_oscillator,_periods


_SOURCE="Derived from spatial record SHA-256 "


def _derive(basis,system,record,periods_s,damping_ratios,modal_samples,modal=None):
    axes=basis["directions"]
    times,_=record_values(record,basis)
    _ids(damping_ratios,"damping ratios")
    if damping_ratios.keys()!=axes.keys():
        raise AnalysisError("Supply a damping ratio for each input axis")
    ratios={k:_damping(damping_ratios[k]) for k in axes}
    periods=_periods(periods_s)
    if type(modal_samples) is not int or not 0<=modal_samples<=384:
        raise AnalysisError("Choose zero to 384 spatial modal sample periods")
    sampled=[]
    warnings=list(basis["mass_basis"]["warnings"])
    if modal_samples:
        if modal is None or len(modal["modes"])!=modal_samples:
            modal,_=_solve_modes(basis["mass_basis"],system,modal_samples)
        if len(modal["modes"])!=modal_samples:
            raise AnalysisError("The selected mode count must be available and preserve complete groups")
        sampled=[row["period_s"] for row in modal["modes"]]
        periods=sorted(set(periods+sampled))
    _budget(float(times[-1]),len(times),periods,len(axes))
    digest=fingerprint(record)
    origin=dict(record=record,periods_s=periods_s,modal_samples=modal_samples)
    spectra,results,summary={},{},{}
    widest=max(b-a for a,b in zip(times,times[1:]))
    if periods[1]<=2.*widest:
        warnings.append("Some periods are at most twice the widest record interval. Review input bandwidth.")
    for key,axis in axes.items():
        acceleration=record["acceleration_m_s2"][key]
        rows=list(zip(times.tolist(),map(float,acceleration),strict=True))
        if acceleration[0] or acceleration[-1]:
            warnings.append(key+" starts or ends away from zero. Review record boundaries.")
        data=[_oscillator(rows,t,ratios[key]) for t in periods]
        results[key]=data
        pairs=[[item["period_s"],item["pseudo_acceleration_m_s2"]] for item in data]
        table=dict(basis_sha256=axis["basis_sha256"],source=_SOURCE+digest,damping_ratio=ratios[key],
                   period_s_sa_m_s2=pairs)
        _spectrum(table,axis["basis_sha256"])
        table["origin"]=deepcopy(origin)
        spectra[key]=table
        loss=lambda row:row["pseudo_acceleration_m_s2"]-row["sampled_pseudo_acceleration_m_s2"]
        worst=max(data,key=loss)
        summary[key]=dict(direction=axis["direction"],damping_ratio=ratios[key],
                          spectrum_sha256=fingerprint(table),peak_ground_m_s2=data[0]["pseudo_acceleration_m_s2"],
                          largest_endpoint_miss_m_s2=loss(worst),miss_period_s=worst["period_s"])
    return dict(basis=basis,record_sha256=digest,record_source=record["source"],modal_periods_s=sampled,
                spectra=spectra,results=results,directions=summary,spectra_sha256=fingerprint(spectra),
                warnings=warnings,review_required=True,issue_allowed=False,
                scope="Independent finite-duration linear oscillators along each declared input axis. "
                      "Relative rest, linear interpolation, continuous extrema during the supplied record. "
                      "No phase relationships between curves, automatic extension or hazard scaling.")


@numerical
def spatial_record_spectrum(study,mass,divisions,context,directions,record,periods_s,
                            damping_ratios,modal_samples):
    """Spectral ordinates at the supplied periods and optionally the frame periods."""
    basis,system=_basis(study,mass,divisions,context,directions)
    return _derive(basis,system,record,periods_s,damping_ratios,modal_samples)


def check_origin(spectra,basis,system,modal):
    """Recompute every derived ordinate before a modal response calculation."""
    rows=list(spectra.values())
    if not all(isinstance(row,dict) for row in rows):
        raise AnalysisError("Expected one identified spectrum per direction")
    if not any("origin" in row or str(row.get("source","")).startswith(_SOURCE) for row in rows):
        return None
    if not all("origin" in row for row in rows):
        raise AnalysisError("Supply one complete spatial record origin for every derived spectrum")
    origin=rows[0]["origin"]
    _keys(origin,("record","periods_s","modal_samples"))
    if any(fingerprint(row["origin"])!=fingerprint(origin) for row in rows[1:]):
        raise AnalysisError("The directional spectra must have the same spatial record origin")
    ratios={k:row.get("damping_ratio") for k,row in spectra.items()}
    result=_derive(basis,system,damping_ratios=ratios,modal=modal,**origin)
    if result["spectra_sha256"]!=fingerprint(spectra):
        raise AnalysisError("Derived spatial spectrum changed. Recompute from its original record")
    return result
