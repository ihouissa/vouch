"""Three-dimensional modal response to externally supplied uniform support spectra."""
from __future__ import annotations

import math

from .analysis import AnalysisError, _ids, _number, np
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical
from ._analysis_seismic import _absolute, _correlation, _ordinate, _spectrum
from ._analysis_spatial_modes import _basis as modal_basis, _solve_modes
from ._analysis_spatial_response import direction, observations, reactions, selected_components, support_nodes


def _basis(study,mass,divisions,context,directions):
    _keys(context,("site","revision","source","review_reference"))
    for key,value in context.items():
        _label(value,key)
    _ids(directions,"spectrum directions")
    if not 1<=len(directions)<=3:
        raise AnalysisError("Supply one to three named spatial acceleration directions")
    info,system=modal_basis(study,mass,divisions)
    if context["revision"]!=study["revision"]:
        raise AnalysisError("The spatial actions and physical source need the same revision")
    if study["operation"]=="warehouse_space" and context["site"]!=study["input"]["context"]["site"]:
        raise AnalysisError("The spatial action and warehouse sites differ")
    digest=fingerprint(dict(schema="spatial-spectra-v1",mass_basis=info["basis_sha256"],context=context,
                            directions=directions))
    axes={}
    for name,raw in sorted(directions.items()):
        d=direction(raw,name)
        gross=float(d@np.array(info["rigid_mass"]["whole_body"])[:3,:3]@d)
        accessible=float(d@np.array(info["rigid_mass"]["accessible"])[:3,:3]@d)
        if accessible<=1e-14*gross:
            raise AnalysisError("No accessible mass along "+name)
        axes[name]=dict(direction=d.tolist(),total_mass_kg=gross,accessible_mass_kg=accessible,
                        support_constrained_mass_kg=max(0.,gross-accessible),
                        basis_sha256=fingerprint(dict(basis=digest,direction=name)))
    return dict(context=context,directions=axes,mass_basis=info,basis_sha256=digest,review_required=True,
                issue_allowed=False),system


@numerical
def spatial_seismic_basis(study,mass,divisions,context,directions):
    """Bind all selected directions to a mass, support, site, mesh and revision basis."""
    return _basis(study,mass,divisions,context,directions)[0]


def _unit_response(system,basis,solutions,shapes,probes):
    """Signed actions for each mode at unit displacement coordinate."""
    V=np.array(shapes).T
    omega2=np.array([m["omega_squared"] for m in solutions["modes"]])
    load=(system.M@V)*omega2
    residual=system.K@V-load
    support=reactions(system,V,residual)
    # The rigid motion columns sum forces and moments about the same mass centre.
    rigid=system.rigid.T
    base=rigid@support
    imbalance=base+rigid@load
    scale=abs(rigid)@(abs(load)+abs(support))
    arithmetic=abs(rigid)@(abs(system.K)@abs(V)+abs(system.M)@abs(V)*omega2)
    # An eigenvector can leak numerical noise into an exactly inactive
    # direction. Check the force vector and moment vector separately.
    for rows in (slice(0,3),slice(3,6)):
        norm=lambda array: np.linalg.norm(array[rows],axis=0)
        if np.any(norm(imbalance)>1.e-7*norm(scale)+2.e-12*norm(arithmetic)):
            raise AnalysisError("Spatial mode support forces or moments do not balance")
    meta,measurements=observations(system,basis["mass_basis"],probes,V)
    return dict(Phi=V,omega2=omega2,base=base,support=support,imbalance=imbalance,scale=scale,
                probes=measurements,details=meta)


def _fields(system,unit,data):
    n=len(system.K)
    active=[uid for uid in system.indices if not uid.startswith("@")]
    peaks={}
    for (name,info),v in zip(unit["details"].items(),data[2*n+6:]):
        peaks[name]=dict(value=float(v),unit=info["unit"])
        if info["kind"]=="difference":
            peaks[name]["ratio"]=float(v/info["reference_length_m"])
    return dict(displacements=selected_components(system,data[:n],active),
                reactions=selected_components(system,data[n:2*n],support_nodes(system)),
                base_components_N_Nm=data[2*n:2*n+6].tolist(),probes=peaks)


def _one(system,entry,spectrum,target,combination,modal,unit):
    zeta,table=_spectrum({k:v for k,v in spectrum.items() if k!="origin"},entry["basis_sha256"])
    threshold=_number(target,"minimum fraction of total mass",positive=True)
    if threshold>1.:
        raise AnalysisError("A target mass fraction must not exceed one")
    freq=[r["frequency_Hz"] for r in modal["modes"]]
    correlation=_correlation(freq,zeta,combination)
    axis=np.array(entry["direction"])
    participation=unit["Phi"].T@(system.M @ (system.rigid[:,:3]@axis))
    accelerations=np.array([_ordinate(table,1./f) for f in freq])
    amplitudes=accelerations*participation/unit["omega2"]
    base=axis@unit["base"][:3]*amplitudes
    mismatch=base+accelerations*participation**2
    if np.any(abs(mismatch)>1e-7*np.maximum(1.,abs(amplitudes)*np.sum(unit["scale"][:3],axis=0))):
        raise AnalysisError("The spatial base action disagrees with effective modal mass")
    all_values=np.vstack((unit["Phi"],unit["support"],unit["base"],unit["probes"]))
    estimates=_absolute((all_values*amplitudes).T,correlation)
    peak=_fields(system,unit,estimates)
    peak["base_along_input_N"]=float(_absolute(base,correlation))
    total=entry["total_mass_kg"]
    included=math.fsum(float(g*g) for g in participation)
    if included>entry["accessible_mass_kg"]*(1.+1.e-7):
        raise AnalysisError("The selected direction exceeds the accessible mass")
    fraction=included/total
    records=[]
    cumulative=0.
    complete={r["ranks"][-1] for r in modal["clusters"]}
    for j,(g,amplitude) in enumerate(zip(participation,amplitudes)):
        cumulative+=g*g
        records.append(dict(rank=j+1,period_s=1./freq[j],pseudo_acceleration_m_s2=float(accelerations[j]),
                            participation_sqrt_kg=float(g),effective_mass_kg=float(g*g),
                            complete_fraction=float(cumulative/total) if j+1 in complete else None,
                            modal_coordinate_sqrt_kg_m=float(amplitude),base_along_input_N=float(base[j]),
                            base_components_N_Nm=(unit["base"][:,j]*amplitude).tolist(),
                            equilibrium_N_Nm=(unit["imbalance"][:,j]*amplitude).tolist(),
                            probes={k:float(v*amplitude) for k,v in zip(unit["details"],unit["probes"][:,j])}))
    return dict(source=spectrum["source"],spectrum_sha256=fingerprint(spectrum),direction=axis.tolist(),
                damping_ratio=zeta,total_mass_kg=total,included_mass_kg=included,mass_fraction=fraction,
                missing_accessible_mass_kg=max(0.,entry["accessible_mass_kg"]-included),
                min_mass_fraction=threshold,target_reached=fraction>=threshold,absolute_peaks=peak,modes=records),estimates


@numerical
def spatial_spectrum(study,mass,divisions,context,directions,spectra,modes,combination,
                     directional_combination,min_mass_fraction,probes):
    """Component peak estimates. Modal combination precedes independent directional SRSS."""
    basis,system=_basis(study,mass,divisions,context,directions)
    _ids(spectra,"spatial spectra")
    _ids(min_mass_fraction,"mass targets")
    if spectra.keys()!=directions.keys() or min_mass_fraction.keys()!=directions.keys():
        raise AnalysisError("Supply one spectrum and one mass target for each selected input")
    if directional_combination not in ("independent","SRSS"):
        raise AnalysisError("Choose independent or SRSS for the input directions")
    if directional_combination=="SRSS":
        D=np.array([r["direction"] for r in basis["directions"].values()])
        if len(D)<2 or np.max(abs(D@D.T-np.eye(len(D))))>1.e-8:
            raise AnalysisError("Directional SRSS requires distinct orthogonal input directions")
    modal,shapes=_solve_modes(basis["mass_basis"],system,modes)
    from ._analysis_spatial_records import check_origin
    derived=check_origin(spectra,basis,system,modal)
    unit=_unit_response(system,basis,modal,shapes,probes)
    warnings=list(modal["warnings"])
    if derived:
        warnings.extend(w for w in derived["warnings"] if w not in warnings)
        warnings.append("The record spectra omit phase relationships. Use spatial_history for simultaneous response.")
    details,estimates={},[]
    for name,entry in basis["directions"].items():
        row,fields=_one(system,entry,spectra[name],min_mass_fraction[name],combination,modal,unit)
        details[name]=row
        estimates.append(fields)
        if not row["target_reached"]:
            warnings.append(name+" misses the supplied whole-mass participation target. Review mode count and supports.")
    combined=None
    if combination=="SRSS":
        warnings.append("Modal SRSS ignores cross-correlation. Review close frequencies.")
    if directional_combination=="SRSS":
        combined=_fields(system,unit,np.sqrt(np.sum(np.array(estimates)**2,axis=0)))
        warnings.append("Directional SRSS assumes independent orthogonal excitations for the same response component.")
    all_modes=[{k:r[k] for k in ("rank","cluster","frequency_Hz","period_s","relative_residual",
                                  "shape","released_rotations")} for r in modal["modes"]]
    return dict(basis=basis,combination=combination,directional_combination=directional_combination,
                **({"record_sha256":derived["record_sha256"]} if derived else {}),
                directions=details,combined_peaks=combined,probes=unit["details"],modes=all_modes,
                **system.layout(),solver=modal["solver"],review_required=True,issue_allowed=False,
                warnings=warnings,mass_targets_reached=all(r["target_reached"] for r in details.values()),
                scope="Elastic uniform ground acceleration spectra. Signed modal responses combine independently "
                      "for each scalar. Base moments refer to the mass centre. Section probes use elastic "
                      "displacement fields. No concurrent envelope vector, residual mass correction, accidental "
                      "eccentricity, site hazard, scaling, combination factors, ductility or approval.")
