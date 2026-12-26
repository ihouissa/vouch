"""Bounded triquadratic solid study for an explicit axis-aligned block."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,_number,_vector,np
from ._analysis_brick_fields import fields
from ._analysis_brick_loads import actions,thermal_strain
from ._analysis_brick_mesh import grid_axes,Grid
from ._analysis_continuum import _material
from ._analysis_loads import _keys,_label
from ._analysis_modes import numerical


def _settings(material,limits,depth):
    _keys(material,("source","model","elastic_modulus","poisson"))
    _label(material["source"],"solid material")
    if material["model"]!="homogeneous_isotropic":
        raise AnalysisError("Choose homogeneous_isotropic for the rectangular solid")
    E,nu=_material(material["elastic_modulus"],material["poisson"])
    _keys(limits,("source","max_elastic_strain","max_motion_span_ratio"))
    _label(limits["source"],"small motion assumptions")
    for key in ("max_elastic_strain","max_motion_span_ratio"):
        if _number(limits[key],key,positive=True)>=1.:
            raise AnalysisError("Use solid motion and elastic strain limits below one")
    if type(depth) is not int or not 0<=depth<=2:
        raise AnalysisError("Use zero, one or two subdivisions for the continuous field bounds")
    return E,nu


def _steps(axes,refinement,depth):
    base=grid_axes(axes)
    if refinement is None:
        return [1],None,None
    _keys(refinement,("factors","probe_m","absolute_tolerances"))
    probe=np.array(_vector(refinement["probe_m"],3,"solid response probe"))
    tol=refinement["absolute_tolerances"]
    _keys(tol,("displacement_m","stress_Pa","strain_energy_J"))
    for key,value in tol.items():
        _number(value,key,positive=True)
    sequence=refinement["factors"]
    if not isinstance(sequence,list) or not 2<=len(sequence)<=6:
        raise AnalysisError("Specify two to six increasing solid refinement factors")
    factors=[1,*sequence]
    if any(type(b) is not int or not a<b<=24 for a,b in zip(factors,factors[1:])):
        raise AnalysisError("Increase all solid subdivision factors and limit them to 24")
    count=sum(i**3 for i in factors)*math.prod(len(line)-1 for line in base)
    if count>4200 or depth==2 and count>2500:
        raise AnalysisError("Reduce the total number of solid cells across all grids")
    return factors,probe,deepcopy(tol)


def _lines(axes,factor):
    if factor==1:
        return axes
    return [[*[a+(b-a)*(i/factor) for a,b in zip(line,line[1:]) for i in range(factor)],line[-1]]
            for line in axes]


def _difference(previous,item):
    a,b=previous["probe"],item["probe"]
    return dict(displacement_m=math.dist(a["displacement_m"],b["displacement_m"]),
                stress_Pa=max(abs(x-y) for x,y in zip(a["stress_Pa"],b["stress_Pa"])),
                strain_energy_J=abs(previous["strain_energy_J"]-item["strain_energy_J"]))


@numerical
def quadratic_solid(axes_m,material,restraint,body_N_m3,tractions,motion_limits,*,
                    thermal=None,refinement=None,bound_subdivisions=1):
    """Full 3 × 3 × 3 integration. SI quantities and engineering shear xy, yz, zx."""
    E,nu=_settings(material,motion_limits,bound_subdivisions)
    factors,probe,tolerance=_steps(axes_m,refinement,bound_subdivisions)
    series=[]
    # Validate the largest grid before solving the earlier levels.
    Grid(_lines(axes_m,factors[-1]))
    for factor in factors:
        g=Grid(_lines(axes_m,factor))
        external,loads=actions(g,body_N_m3,tractions)
        expansion=thermal_strain(g,thermal)
        u,fixed,solver=g.solve(E,nu,expansion,external,restraint)
        data=fields(g,E,nu,u,expansion,external,fixed,motion_limits,bound_subdivisions,probe)
        item=dict(factor=factor,cells=list(g.n),free_dofs=solver["free_dofs"],
                  strain_energy_J=data["work"]["strain_energy_J"],probe=data["probe"],
                  von_mises_upper_Pa=data["peaks"]["von_mises_Pa"]["upper"],
                  motion_upper_m=data["peaks"]["movement_m"]["upper"])
        delta=_difference(series[-1],item) if series else None
        item.update(changes=delta,within_limits=bool(delta and all(v<=tolerance[k] for k,v in delta.items())))
        series.append(item)
    ok=bool(tolerance and all(r["within_limits"] for r in series[-2:]))
    warnings=["Continuous bounds refer to the calculated field within these bricks.",
              "Check singular edges, load spread, support conditions, material limits and mesh quality independently."]
    if refinement is None:
        warnings.append("No solid refinement was requested.")
    elif not ok:
        warnings.append("The last two solid comparisons do not both meet the supplied tolerances.")
    if solver["self_equilibrated"]:
        warnings.append("Volume translation and angular moment are zero by choice of reference. No support reactions.")
    if data["work"]["under_roundoff_floor"]:
        warnings.append("The stored energy is below the absolute roundoff allowance. Review the absolute work residual.")
    data.update(cells=list(g.n),axes_m=[line.tolist() for line in g.edges],node_count=g.count,
                element_count=len(g.nodes),volume_m3=float(np.sum(g.volumes)),material=deepcopy(material),
                motion_limits=deepcopy(motion_limits),restraint=deepcopy(restraint),thermal=deepcopy(thermal),
                loads=loads,solver=solver,bound_subdivisions=bound_subdivisions,
                mesh=dict(points_m=g.points.tolist(),elements=g.nodes.tolist(),motion_m=u.tolist(),
                          applied_N=external.tolist(),free_thermal_strain=expansion.tolist()),
                components=["xx","yy","zz","xy","yz","zx"],shear_convention="engineering strain",
                refinement=dict(series=series,absolute_tolerances=tolerance,two_successive_changes_within_tolerance=ok),
                warnings=warnings,review_required=True,issue_allowed=False,
                scope="Linear homogeneous triquadratic rectangular solid. Affine boundary data and prescribed "
                      "temperature change. No fracture, reinforcement, contact iteration or resistance check.")
    return data
