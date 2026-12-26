"""Offline civil study entry point. All geometry is metric and review-only."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

from .civil_cadastre import load_parcels
from .civil_csd import audit as audit_csd, connect_planning, load_csd
from .civil_epanet import analyse as hydraulic_study, load_network
from .civil_geoid import geoid, ground_survey, load_grid
from .civil_geometry import CivilError, label, mapping, named, require, sequence, xy
from .civil_grading import pad, plan, road, surface
from .civil_ground import infinite_slope, rankine
from .civil_groundwater import groundwater
from .civil_levels import adjust as adjust_levels
from .civil_options import load_rates, schemes
from .civil_ortho import load_orthophoto, register
from .civil_penetrations import load_assets, review as penetration_review
from .civil_platform import site
from .civil_project import attach_revision, compare_revisions, project_pad
from .civil_quality import checkpoints
from .civil_rainwater import load_daily, rainwater
from .civil_sections import section
from .civil_site import assets, planning
from .civil_stability import stability
from .civil_storm import stormwater
from .civil_sketch import load_sketches, wall
from .civil_support import inspect as inspect_support, retain as retained_terrain
from .civil_survey import check_controls, load_surveys
from .civil_sweep import sweep
from .civil_terrain import Frame, Terrain
from .civil_traffic import traffic_network
from .civil_transport import bridge, traffic
from .civil_water import drainage, utilities
from .civil_watershed import watershed


def _encode(data):
    try:
        return json.dumps(data,sort_keys=True,allow_nan=False,separators=(",",":")).encode()
    except (ValueError,TypeError,RecursionError) as exc:
        raise CivilError("Civil data must contain only finite, serialisable JSON values") from exc


def _study(request):
    mapping(request,"study","id source units crs vertical_datum survey samples contour_levels_m "
            "pads roads sites surfaces plans controls trace slope retaining drainage hydraulics utilities "
            "planning assets bridge traffic project sections checkpoints wall_sections orthophoto "
            "watershed stormwater groundwater stability schemes penetrations rainwater survey_support traffic_network "
            "swept_path cadastre geoid")
    request_hash = sha256(_encode(request)).hexdigest()
    ident = label(request.get("id"),"study id",100)
    frame = Frame.read(request)
    trace = request.get("trace",False)
    require(type(trace) is bool,"trace must be a boolean")
    issues = []
    report = dict(id=ident,input_sha256=request_hash,frame=frame.report(),issues=issues,
                  review_required=True,issue_allowed=False,regulatory_compliance="not assessed",
                  limitations=["A qualified professional must verify the inputs, methods and results.",
                               "Grid distances exclude ground scale effects.",
                               "In-place cut and fill exclude topsoil, bulking and compaction.",
                               "Confirm terrain coverage, breaklines, control points and vertical uncertainty."])
    metadata = set(report)
    terrain = None
    if "controls" in request:
        try:
            checks = check_controls(frame,request["controls"])
            report["controls"] = checks
            if not checks["all_within_tolerance"]:
                issues.append(dict(task="controls",reason="Projected control exceeds supplied tolerance"))
        except CivilError as exc:
            issues.append(dict(task="controls",reason=str(exc)))
    if "geoid" in request:
        try:
            report["geoid"]=geoid(request["geoid"],frame)
            issues.extend(dict(task="geoid",**error) for error in report["geoid"]["errors"])
        except CivilError as exc:
            issues.append(dict(task="geoid",reason=str(exc)))
    if "survey" in request:
        try:
            ground=ground_survey(request["survey"],report.get("geoid"))
            ground,levels=adjust_levels(ground,frame)
            if levels:
                report["level_change"]=levels
            candidate = Terrain(ground,frame)
            if "survey_support" in request:
                review=inspect_support(candidate,request["survey_support"])
                report["survey_support"]=review
                terrain=retained_terrain(candidate,review)
            else:
                terrain=candidate
            if terrain is not None:
                report["survey"] = terrain.report()
                if "geoid_points" in request["survey"]:
                    report["geoid"]["terrain_observation_ids"]=list(request["survey"]["geoid_points"])
        except CivilError as exc:
            issues.append(dict(task="survey",reason=str(exc)))
    elif "survey_support" in request:
        issues.append(dict(task="survey support",reason="Supply the survey to inspect"))
    if "samples" in request:
        samples = []
        for index,raw in enumerate(sequence(request["samples"],"samples",1,10000)):
            try:
                require(terrain is not None,"A valid survey is required")
                pos = xy(raw,"sample")
                z,face = terrain.sample(pos)
                samples.append(dict(index=index,xy=list(pos),level_m=z,ground_face=face))
            except CivilError as exc:
                issues.append(dict(task="sample",index=index,reason=str(exc)))
        report["samples"] = samples
    if "contour_levels_m" in request:
        try:
            require(terrain is not None,"A valid survey is required")
            report["contours"] = terrain.contours(request["contour_levels_m"])
        except CivilError as exc:
            issues.append(dict(task="contours",reason=str(exc)))
    designs,seen = {},set()
    if "project" in request:
        try:
            require(terrain is not None,"A valid survey is required")
            linked,receipt = project_pad(request["project"],frame)
            basis = request | {"project":{k:v for k,v in request["project"].items() if k!="snapshot"}}
            receipt["study_basis_sha256"] = sha256(_encode(basis)).hexdigest()
            report["project"] = receipt
            seen.add(linked["id"])
            designs[linked["id"]] = pad(terrain,linked)
        except CivilError as exc:
            issues.append(dict(task="project",reason=str(exc)))
    parts = (("pads",pad),("roads",road),("sites",site),("surfaces",surface),("plans",plan))
    for category,method in parts:
        for key,spec in named(request.get(category,[]),category):
            require(key not in seen,f"Duplicate design id {key}")
            seen.add(key)
            try:
                require(terrain is not None,"A valid survey is required")
                if method is plan:
                    obj = method(spec,{k:v for k,v in designs.items() if v.kind!="combined"})
                    if obj.details["level_conflicts"]:
                        issues.append(dict(task=category,id=key,
                                           reason="Overlapping design levels differ. Review the tie-ins"))
                else:
                    obj = method(terrain,spec)
                if method is site and any(obj.details["checks"].values()):
                    issues.append(dict(task=category,id=key,
                                       reason="Driveway exceeds supplied grade or entrance tolerance"))
                designs[key] = obj
            except CivilError as exc:
                issues.append(dict(task=category,id=key,reason=str(exc)))
    if seen:
        report["designs"] = {k:d.report(terrain,trace) for k,d in designs.items()}
    for key,spec in named(request.get("sections",[]),"sections",100):
        try:
            result=section(spec,terrain,designs)
            report.setdefault("sections",{})[key]=result
        except CivilError as exc:
            issues.append(dict(task="sections",id=key,reason=str(exc)))
    for key,spec in named(request.get("wall_sections",[]),"wall sections",12):
        report.setdefault("sketch_observations",{})[key]=spec.get("drawing")
        try:
            result=wall(spec)
            report.setdefault("wall_sections",{})[key]=result
        except CivilError as exc:
            issues.append(dict(task="wall sections",id=key,reason=str(exc)))
    for task,method in (("orthophoto",lambda spec:register(spec,frame,terrain)),
                        ("checkpoints",lambda spec:checkpoints(spec,frame,terrain)),
                        ("slope",infinite_slope),("retaining",rankine),
                        ("drainage",lambda spec:drainage(spec,frame,terrain)),
                        ("watershed",lambda spec:watershed(spec,terrain)),
                        ("stormwater",lambda spec:stormwater(spec,frame,terrain,report.get("watershed"))),
                        ("groundwater",lambda spec:groundwater(spec,frame,report.get("sections",{}))),
                        ("swept_path",lambda spec:sweep(spec,report.get("designs",{}),frame)),
                        ("stability",lambda spec:stability(spec,report.get("sections",{}),report.get("groundwater"))),
                        ("hydraulics",hydraulic_study),
                        ("cadastre",lambda spec:audit_csd(spec,frame)),
                        ("planning",lambda spec:planning(connect_planning(spec,report.get("cadastre")),frame,terrain)),
                        ("rainwater",lambda spec:rainwater(spec,report)),
                        ("schemes",lambda spec:schemes(spec,report,request)),
                        ("assets",lambda spec:assets(spec,frame)),
                        ("penetrations",lambda spec:penetration_review(spec,frame)),
                        ("bridge",lambda spec:bridge(spec,frame,terrain)),
                        ("traffic",traffic),
                        ("traffic_network",traffic_network),
                        ("utilities",lambda spec:utilities(spec,frame,terrain,report.get("drainage")))):
        if task in request:
            try:
                report[task] = method(request[task])
                if task=="orthophoto" and not report[task]["controls"]["all_within_tolerance"]:
                    issues.append(dict(task=task,reason="Orthophoto control exceeds the declared tolerance"))
                if task=="checkpoints" and report[task]["flags"]:
                    issues.append(dict(task=task,reason=". ".join(report[task]["flags"])))
                if task=="watershed" and report[task]["flags"]:
                    issues.append(dict(task=task,reason=". ".join(report[task]["flags"])))
                if task in ("stormwater","groundwater","stability","schemes","traffic_network","swept_path","cadastre"):
                    issues.extend(dict(task=task,**error) for error in report[task]["errors"])
                if task=="stability":
                    for key in report[task].get("flagged_trials",[]):
                        issues.append(dict(task=task,id=key,reason=", ".join(report[task]["trials"][key]["flags"])))
                if task=="planning" and "height_issue" in report[task]["envelope"]:
                    issues.append(dict(task=task,reason=report[task]["envelope"]["height_issue"]))
                if task=="planning":
                    for search in report[task]["layout_searches"]:
                        if not search["exhausted"] or search["unresolved_heights"]:
                            issues.append(dict(task=task,id=search["id"],reason="Layout search "+search["status"]))
                if task=="bridge" and "clearance_issue" in report[task]:
                    issues.append(dict(task=task,reason=report[task]["clearance_issue"]))
                if task in {"drainage","utilities"}:
                    rows=report[task]["pipes" if task=="drainage" else "cover"]
                    for key,row in rows.items():
                        if "cover_issue" in row:
                            issues.append(dict(task=task,id=key,reason=row["cover_issue"]))
            except CivilError as exc:
                issues.append(dict(task=task,reason=str(exc)))
    require(issues or set(report)-metadata,"Supply a survey or an analysis task")
    report["status"] = "review required" if not issues else "incomplete"
    _encode(report)
    return report,terrain,designs


def run_study(request: dict) -> dict:
    """Return a JSON-safe report. The API never opens request-supplied paths."""
    return _study(request)[0]


def main(argv=None):
    parser=argparse.ArgumentParser(description="Local civil options for technical review")
    parser.add_argument("request",type=Path,help="Metric civil study JSON")
    parser.add_argument("--out",type=Path,help="New local directory for review files")
    parser.add_argument("--sheets",action="store_true",help="Add scaled grading and section PDF sheets")
    parser.add_argument("--verify",action="store_true",help="Verify a package directory in place of JSON")
    parser.add_argument("--project",type=Path,help="Local building journal to read")
    parser.add_argument("--revision",type=int,help="Explicit journal revision")
    parser.add_argument("--compare",type=int,help="Prior revision on the same survey basis")
    args=parser.parse_args(argv)
    require(not args.sheets or args.out is not None,"--sheets requires --out")
    require((args.project is None)==(args.revision is None),"Supply both --project and --revision")
    require(args.compare is None or args.project is not None,"--compare requires a project")
    if args.verify:
        require(args.out is None and args.project is None,"Use --verify only with an existing package")
        from .civil_exchange import verify
        return verify(args.request)
    raw=args.request.read_bytes()
    request,receipts=load_surveys(json.loads(raw),args.request.parent,partial=True)
    request,rate_source=load_rates(request,args.request.parent,partial=True)
    request,asset_sources=load_assets(request,args.request.parent,partial=True)
    request,daily_source=load_daily(request,args.request.parent,partial=True)
    request,network_source=load_network(request,args.request.parent,partial=True)
    request,parcel_source=load_parcels(request,args.request.parent,partial=True)
    request,cadastre_source=load_csd(request,args.request.parent,partial=True)
    request,geoid_source=load_grid(request,args.request.parent,partial=True)
    request=load_orthophoto(request,args.request.parent,partial=True)
    if "wall_sections" in request:
        request=load_sketches(request,args.request.parent,partial=True)
    before=None
    if args.project is not None:
        try:
            from .project import Project
        except ImportError as exc:
            raise CivilError("Install the Python requirements to read the building journal") from exc
        journal=Project(args.project)
        if args.compare is not None:
            before=run_study(attach_revision(request,journal.read(args.compare)))
        request=attach_revision(request,journal.read(args.revision))
    result,terrain,designs=_study(request)
    if before is not None:
        try:
            result["project_comparison"]=compare_revisions(before,result)
        except CivilError as exc:
            result["issues"].append(dict(task="project comparison",reason=str(exc)))
            result["status"]="incomplete"
    result["request_file_sha256"]=sha256(raw).hexdigest()
    result["survey_files"]=receipts
    if rate_source is not None:
        result["rate_source"]=rate_source
    if asset_sources:
        result["asset_sources"]=asset_sources
    if daily_source is not None:
        result["station_source"]=daily_source
    if network_source is not None:
        result["network_source"]=network_source
    if parcel_source is not None:
        result["parcel_source"]=parcel_source
    if cadastre_source is not None:
        result["cadastre_source"]=cadastre_source
    if geoid_source is not None:
        result["geoid_source"]=geoid_source
    if args.out is not None:
        from .civil_exchange import export
        export(args.out,request,result,terrain,designs,drawings=args.sheets)
    return result


if __name__=="__main__":
    try:
        answer=main()
        print(json.dumps(answer,indent=2,allow_nan=False))
        if answer.get("issues"):
            sys.exit(2)
    except (OSError,ValueError,sqlite3.Error) as error:
        print(str(error),file=sys.stderr)
        sys.exit(2)
