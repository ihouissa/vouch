"""Shape and frequency checks across nested spatial frame meshes."""
from __future__ import annotations

import math

from .analysis import AnalysisError, _ids, _number, np
from ._analysis_modes import numerical
from ._analysis_spatial_modes import _basis, _solve_modes
from ._analysis_spatial_system import division_record, interpolation


def prolongation(coarse,fine):
    """Embed every coarse displacement and independent release in the fine mesh."""
    P=np.zeros((len(fine.K),len(coarse.K)))
    # Node names on newly split members are mesh-local. Match by parent fraction.
    for parent,parts in fine.segments.items():
        old=list(coarse.segments[parent])
        count=len(parts)
        if count%len(old):
            raise AnalysisError("Use nested frame subdivisions")
        ratio=count//len(old)
        chain=list(parts)
        for station in range(count+1):
            previous=min(station//ratio,len(old)-1)
            cursor=min(station,count-1)
            before=coarse.elements[old[previous]]
            beam=before.beam
            now=fine.elements[chain[cursor]].beam
            new_node=now.end if station==count else now.start
            i=fine.indices[new_node]
            if station%ratio==0:
                old_node=beam.end if station==count else beam.start
                j=coarse.indices[old_node]
                P[i:i+6,j:j+6]=np.eye(6)
            else:
                if beam.bar:
                    raise AnalysisError("Axial links cannot introduce free transverse coordinates")
                t=(station%ratio)/ratio
                shear=[beam.shear[k] for k in ("phi_y","phi_z")] if beam.shear else None
                H=interpolation(beam.length,t,shear)
                P[i:i+6,before.dofs]=np.kron(np.eye(2),beam.axes.T) @ H @ before.transform
    released={coarse.elements[uid].parent:j for uid,j in coarse.releases.items()}
    for uid,i in fine.releases.items():
        j=released[fine.elements[uid].parent]
        P[i:i+3,j:j+3]=np.eye(3)
    free=P[np.ix_(fine.free,coarse.free)]
    if np.any(P[np.ix_(np.flatnonzero(fine.fixed),coarse.free)]):
        raise AnalysisError("A refined support is incompatible with its source")
    checks={}
    for label in ("K","M"):
        a=getattr(coarse,label)
        if a is None:
            continue
        c=a[np.ix_(coarse.free,coarse.free)]
        f=getattr(fine,label)[np.ix_(fine.free,fine.free)]
        ratios=1./np.sqrt(c.diagonal())
        err=float(np.max(abs((free.T @ f @ free-c)*ratios[:,None]*ratios[None,:])))
        if err>1e-7:
            raise AnalysisError("The fine mesh does not preserve coarse "+label+" energy")
        checks[label]=err
    return P,checks


def _settings(levels,modes,groups,frequency_tolerance,minimum_assurance,mass_targets=None):
    if not isinstance(levels,list) or not 3<=len(levels)<=6:
        raise AnalysisError("Supply three to six strictly increasing nested division counts")
    counts=[division_record(level) for level in levels]
    for earlier,later in zip(counts,counts[1:]):
        if (earlier.keys()!=later.keys() or earlier==later or
                any(later[key]%n for key,n in earlier.items())):
            raise AnalysisError("Use nested counts for the same frame members and refine at least one")
    if type(modes) is not int or not 1<=modes<=384:
        raise AnalysisError("Request one to 384 retained spatial modes")
    _ids(groups,"mode groups")
    if not 1<=len(groups)<=16:
        raise AnalysisError("Supply one to 16 mode groups")
    used=set()
    for key,band in groups.items():
        if (not isinstance(band,list) or not 1<=len(band)<=8 or
                any(type(j) is not int or not 1<=j<=modes for j in band) or
                any(j+1!=k for j,k in zip(band,band[1:])) or set(band)&used):
            raise AnalysisError("Supply disjoint consecutive ranks of up to eight modes per group")
        used.update(band)
    a=_number(frequency_tolerance,"relative frequency tolerance",positive=True)
    b=_number(minimum_assurance,"minimum shape assurance",positive=True)
    if not a<1. or b>1.:
        raise AnalysisError("Use a frequency tolerance below one and shape assurance at most one")
    if mass_targets is None:
        return
    _ids(mass_targets,"directional mass targets")
    if (not mass_targets or mass_targets.keys()-{"X","Y","Z","RX","RY","RZ"} or
            any(_number(v,"target mass fraction",positive=True)>1. for v in mass_targets.values())):
        raise AnalysisError("Choose named rigid directions and target fractions between zero and one")


def _admissible(result):
    return {0,*(group["ranks"][-1] for group in result["clusters"])}


def _assurance(C):
    # Eigenvalues of C^T C are squared cosines of the principal angles.
    lam=np.linalg.eigvalsh(C.T @ C)
    if lam[0]<-1e-7 or lam[-1]>1.+1e-6:
        raise AnalysisError("A mode subspace comparison failed normalisation")
    return [min(1.,max(0.,float(x))) for x in lam]


def _compare(old,new,groups,frequency_tolerance,minimum_assurance,*,tangent=None):
    prev_system,prev_result,prev_vectors=old
    system,result,vectors=new
    P,errors=prolongation(prev_system,system)
    wanted=sorted({j for band in groups.values() for j in band})
    first=np.array([prev_vectors[i-1] for i in wanted]).T
    metric=system.M if tangent is None else tangent
    parameter="frequency_Hz" if tangent is None else "critical_factor"
    differences="relative_frequency_changes" if tangent is None else "relative_factor_changes"
    worst="largest_relative_frequency_change" if tangent is None else "largest_relative_factor_change"
    C=(P @ first).T @ metric @ np.array(vectors).T
    valid=_admissible(result)
    checks={}
    for key,band in sorted(groups.items()):
        left,right=band[0]-1,band[-1]
        projection=C[[wanted.index(i) for i in band]]
        scores=_assurance(projection[:,left:right])
        best,score=left,scores[0]
        for j in sorted(valid):
            if j+len(band) not in valid or j==left:
                continue
            trial=_assurance(projection[:,j:j+len(band)])[0]
            if trial>score+1e-10:
                best,score=j,trial
        change=[abs(prev_result["modes"][i-1][parameter]/result["modes"][i-1][parameter]-1.)
                for i in band]
        checks[key]=dict(ranks=band,
                         minimum_assurance=scores[0],squared_principal_cosines=scores,
                         best_ranks=list(range(best+1,best+1+len(band))),best_assurance=score,
                         possible_rank_change=best!=left,**{differences:change},
                         within_limits=max(change)<=frequency_tolerance and scores[0]>=minimum_assurance and best==left)
    return dict(projection_residual=errors,groups=checks,**{worst:max(max(r[differences]) for r in checks.values())},
                lowest_assurance=min(r["minimum_assurance"] for r in checks.values()),
                within_limits=all(r["within_limits"] for r in checks.values()))


@numerical
def spatial_mode_refinement(study,mass,levels,modes,groups,frequency_tolerance,minimum_assurance,mass_targets):
    """Compare declared rank bands with a mass-weighted inner product on the refined mesh."""
    _ids(mass_targets,"directional mass targets")
    _settings(levels,modes,groups,frequency_tolerance,minimum_assurance,mass_targets)
    series=[]
    prior=None
    for n in levels:
        info,system=_basis(study,mass,n)
        if prior and len(prior[0].nodes)==len(system.nodes):
            raise AnalysisError("Select a source with frame members to refine")
        result,vectors=_solve_modes(info,system,modes)
        valid=_admissible(result)
        if any(band[0]-1 not in valid or band[-1] not in valid for band in groups.values()):
            raise AnalysisError("A tracked group splits a repeated frequency or exceeds the resolved mode count")
        directions=info["rigid_mass"]["coordinates"]
        fractions=dict(zip(directions,result["accessible_fraction"]))
        cumulative=[dict(rank=rank,fractions=dict(zip(directions,result["modes"][rank-1]["cumulative_fraction"])))
                    for rank in sorted(valid-{0})]
        targets={key:dict(target=target,actual=fractions[key],reached=fractions[key] is not None and
                          fractions[key]>=target,first_complete_rank=next((r["rank"] for r in cumulative
                          if r["fractions"][key] is not None and r["fractions"][key]>=target),None))
                 for key,target in sorted(mass_targets.items())}
        current=system,result,vectors
        comparison=None if prior is None else _compare(
            prior,current,groups,frequency_tolerance,minimum_assurance)
        series.append(dict(divisions=n,basis_sha256=info["basis_sha256"],nodes=len(system.nodes),
                           free_coordinates=len(system.free),mode_count=len(vectors),
                           frequencies_Hz=[r["frequency_Hz"] for r in result["modes"]],
                           modal_clusters=[r["ranks"] for r in result["clusters"] if len(r["ranks"])>1],
                           accessible_fraction=fractions,targets=targets,comparison=comparison,
                           accessible_mass=np.diag(info["rigid_mass"]["accessible"]).tolist()))
        prior=current
    last_checks=all(row["comparison"]["within_limits"] for row in series[-2:])
    final=all(r["reached"] for r in series[-1]["targets"].values())
    warnings=list(info["warnings"])
    if not final:
        warnings.append("The final mesh does not reach every supplied mass target.")
    if not last_checks:
        warnings.append("The last two mesh comparisons do not satisfy every selected group limit.")
    return dict(series=series,groups=groups,final_cumulative=cumulative,mass_targets=mass_targets,
                minimum_assurance=minimum_assurance,
                frequency_tolerance=frequency_tolerance,study_sha256=info["study_sha256"],
                total_mass_kg=info["total_mass_kg"],two_successive_changes_within_tolerance=last_checks,
                final_mass_targets_reached=final,checks_satisfied=final and last_checks,
                warnings=warnings,review_required=True,issue_allowed=False,
                scope="Ordered frequency groups at the supplied mesh levels only. Group assurance is the "
                      "smallest squared principal cosine with the refined mass metric. Higher assurance "
                      "at another rank blocks that comparison. Accuracy of untracked modes, material "
                      "data and dynamic response requires separate review.")
