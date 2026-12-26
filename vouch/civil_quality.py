"""Vertical checkpoint residuals on a fixed TIN. No fit, offset or datum estimation."""
from __future__ import annotations

from math import fsum, sqrt

from .civil_geometry import CivilError, count, label, mapping, named, number, require, xyz
from .civil_terrain import Frame


def _metrics(residuals):
    if not residuals:
        return None
    n=len(residuals)
    values=sorted(abs(v) for v in residuals)
    return dict(count=n,mean_signed_m=fsum(residuals)/n,mean_absolute_m=fsum(values)/n,
                rmse_m=sqrt(fsum(r*r for r in residuals)/n),max_absolute_m=values[-1],
                p95_absolute_nearest_rank_m=values[(95*n+99)//100-1])


def checkpoints(spec,frame,terrain):
    """Preserve individual errors, declared independence and coverage failures."""
    mapping(spec,"checkpoints","source crs vertical_datum units points minimum_points max_absolute_m max_rmse_m")
    require(terrain is not None,"A valid survey is required for checkpoints")
    control=Frame.read(spec)
    control.check_terrain(terrain)
    frame.check_terrain(terrain)
    minimum=count(spec.get("minimum_points"),"minimum checkpoint count",1,10000)
    limit=number(spec.get("max_absolute_m"),"maximum absolute error",0,100)
    rms_limit=number(spec.get("max_rmse_m"),"maximum root mean square error",0,100)
    references=set()
    observed={(x,y):z for x,y,z in terrain.points}
    residuals=[]
    rows=[]
    missing=[]
    failures=[]
    for key,item in named(spec.get("points"),"checkpoints",10000):
        mapping(item,"checkpoint","id source reference_xyz mark_to_ground_m independent")
        source=label(item.get("source"),"checkpoint source")
        x,y,z=xyz(item.get("reference_xyz"),"checkpoint")
        control.check([(x,y)])
        shift=number(item.get("mark_to_ground_m"),"vertical offset from mark to ground",-100,100)
        ground=z+shift
        require(-12000<=ground<=12000,"Checkpoint ground level exceeds supported range")
        independent=item.get("independent")
        require(type(independent) is bool,"Declare each checkpoint's independence")
        require((x,y) not in references,"Repeated checkpoint XY would distort the statistics")
        references.add((x,y))
        row=dict(id=key,source=source,reference_xyz=[x,y,z],mark_to_ground_m=shift,
                 expected_ground_m=ground,independent=independent,included=False)
        rows.append(row)
        try:
            level,face=terrain.sample((x,y))
        except CivilError as exc:
            row["exclusion"]=str(exc)
            missing.append(key)
            continue
        delta=level-ground
        row.update(terrain_m=level,ground_face=face,signed_error_m=delta,
                   within_absolute_limit=abs(delta)<=limit)
        if not independent:
            row["exclusion"]="Diagnostic point, supplied as dependent"
        elif (x,y) in observed and abs(observed[x,y]-ground)<1e-9:
            row["exclusion"]="Matches a source vertex. Confirm independent evidence"
        else:
            row["included"]=True
            residuals.append(delta)
            if abs(delta)>limit:
                failures.append(key)
    require(rows,"Supply at least one checkpoint")
    stats=_metrics(residuals)
    flags=[]
    if missing:
        flags.append("Survey coverage gap")
    if len(residuals)<minimum:
        flags.append("Insufficient independent checkpoints")
    if failures:
        flags.append("Absolute error limit exceeded")
    if stats and stats["rmse_m"]>rms_limit:
        flags.append("Root mean square error limit exceeded")
    return dict(source=control.source,points=rows,outside_survey=missing,absolute_exceedances=failures,
                minimum_points=minimum,max_absolute_m=limit,max_rmse_m=rms_limit,
                statistics=stats,flags=flags,within_supplied_limits=not flags,
                assumptions=["Error is terrain minus reference ground. Positive means the model is higher.",
                             "Ground reference equals the mark level plus the supplied vertical offset.",
                             "Only declared independent covered checkpoints enter the unweighted statistics.",
                             "Identical source vertices are excluded. Confirm independence and representativeness.",
                             "No allowance for horizontal error, mark movement or measurement uncertainty."],
                review_required=True,issue_allowed=False)
