"""Repeat a saved clash check, independently of the workflow status of each topic."""
from hashlib import sha256
import json
from math import isclose

from ._bcf import _ids, _physical_ids, read_bcf
from ._coordination import clashes
from ._exchange_geometry import number
from ._ifc import ifc_bytes
from ._ifc_import import import_ifc


def _measure(issue):
    return {k:issue[k] for k in ("kind","depth_m","gap_m","mesh_uncertainty_m")}


def _records(pairs,lookup):
    records = {}
    for issue in pairs:
        key = tuple(sorted(lookup[i] for i in issue["elements"]))
        if key in records:
            raise ValueError("Duplicate pair in clash report")
        records[key] = issue
    return records


def _distinct(pairs):
    result = dict(pairs)
    if len(result)!=len(pairs):
        raise ValueError("Duplicate coordination report field")
    return result


def _reference(files,limit,expected):
    if not isinstance(files,dict) or not {"model.ifc","coordination.json","issues.bcf"}<=files.keys():
        raise ValueError("Supply the original three coordination files")
    data = files["coordination.json"]
    if not isinstance(data,bytes) or len(data)>64*1024*1024:
        raise ValueError("Expected a bounded coordination report")
    if expected is not None and expected!=sha256(data).hexdigest():
        raise ValueError("Coordination report digest mismatch")
    spec = json.loads(data,object_pairs_hook=_distinct)
    json.dumps(spec,allow_nan=False)
    if (not isinstance(spec,dict) or spec.get("ifc_sha256")!=sha256(files["model.ifc"]).hexdigest()
            or spec.get("bcf_sha256")!=sha256(files["issues.bcf"]).hexdigest()):
        raise ValueError("Coordination file digest mismatch")
    original = import_ifc(files["model.ifc"])
    if spec["ifc_project"]!=original["ifc_project_guid"]:
        raise ValueError("Coordination project mismatch")
    ids = {e["id"]:e["ifc_guid"] for e in original["elements"]}
    options = dict(tolerance_m=number(spec["tolerance_m"]),clearance_m=number(spec["clearance_m"]),
                   include_spaces=spec["include_spaces"],cross_source_only=spec["cross_source_only"])
    if any(type(options[key])!=bool for key in ("include_spaces","cross_source_only")):
        raise ValueError("Invalid saved coordination options")
    if "focus" in spec:
        if not isinstance(spec["focus"],list):
            raise ValueError("Invalid saved focus selection")
        options["focus"] = spec["focus"]
    if options["cross_source_only"]:
        sources = spec["source_models"]
        if (not isinstance(sources,dict) or sources.keys()!=ids.keys() or
                any(not isinstance(s,str) or not s.strip() for s in sources.values())):
            raise ValueError("Invalid source map for the original check")
        for element in original["elements"]:
            element["source_model"] = sources[element["id"]]
    prior = clashes(original,exclude=spec["excluded_pairs"],max_candidates=limit,**options)
    if spec.get("omitted_axis_members",[])!=prior.get("omitted_axis_members",[]):
        raise ValueError("Coordination axis omissions differ from the source model")
    if spec.get("omitted_alignments",[])!=prior.get("omitted_alignments",[]):
        raise ValueError("Coordination alignment omissions differ from the source model")
    if spec.get("omitted_terrains",[])!=prior.get("omitted_terrains",[]):
        raise ValueError("Coordination terrain omissions differ from the source model")
    for key in ("omitted_spaces","excluded_pairs"):
        if spec[key]!=prior[key]:
            raise ValueError("Coordination scope differs from source model")
    checked = _records(prior["issues"],ids)
    previous = {t["topic"]:t for t in read_bcf(files["issues.bcf"])["topics"]}
    saved = {row["bcf_topic"]:row for row in spec["issues"]}
    if len(spec["issues"])!=len(saved) or previous.keys()!=saved.keys() or len(checked)!=len(saved):
        raise ValueError("Coordination topic list differs from the original clash check")
    for uid,topic in previous.items():
        issue = saved[uid]
        key = tuple(sorted(topic["ifc_guids"]))
        if (topic["ifc_project"]!=spec["ifc_project"] or issue["bcf_view"]!=topic["viewpoint"]
                or topic["created_at"]!=spec["created_at"] or topic["author"]!=spec["author"]
                or issue["ifc_guids"]!=topic["ifc_guids"] or [ids[k] for k in issue["elements"]]!=issue["ifc_guids"]
                or key not in checked):
            raise ValueError("Original issue and selected IFC identifiers disagree")
        known = checked.pop(key)
        for name,value in _measure(known).items():
            if type(value) in (float,int):
                if not isclose(number(issue[name]),value,abs_tol=1e-8,rel_tol=1e-8):
                    raise ValueError("Original clash measurement differs from the reference IFC")
            elif value!=issue[name]:
                raise ValueError("Original issue kind or gap differs from the reference IFC")
    return spec,ids,previous,saved,options,original


def audit_bcf(data,model,reference,*,max_candidates=100_000,expected_report_sha256=None,split_map=None):
    """Compare a reviewed archive to current geometry. A missing pair is not an approval."""
    try:
        return _audit(data,model,reference,max_candidates,expected_report_sha256,split_map)
    except (KeyError,TypeError,AttributeError,IndexError,OverflowError,RecursionError) as error:
        raise ValueError(f"Invalid BCF review comparison: {error}") from error


def _audit(data,model,reference,limit,expected,split_map):
    spec,ids,previous,saved,options,original = _reference(reference,limit,expected)
    reviewed = read_bcf(data)
    if previous.keys()!={t["topic"] for t in reviewed["topics"]}:
        raise ValueError("Expected the same topic IDs as the original BCF")
    if isinstance(model,bytes):
        file = model
        model = import_ifc(file)
        project,refs = _physical_ids(model)
    else:
        file = ifc_bytes(model)
        project,refs = _ids(file)
    if project!=spec["ifc_project"]:
        raise ValueError("The revised model has a different project identity")
    lookup = {guid:key for key,guid in refs.items()}
    carried,retired = [],[]
    for pair in spec["excluded_pairs"]:
        target = [lookup.get(ids[k]) for k in pair]
        if None in target:
            retired.append(pair)
        else:
            carried.append(target)
    changes = {}
    if "focus" in options:
        former = options["focus"]
        options["focus"] = sorted(lookup[ids[k]] for k in former if ids[k] in lookup)
        changes = dict(prior_focus=former,retired_focus=[k for k in former if ids[k] not in lookup])
    if options.get("focus")==[]:
        # No current product can match the retained scope. Never widen it to the full model.
        current = dict(issues=[],omitted_spaces=[])
    else:
        current = clashes(model,exclude=carried,max_candidates=limit,**options)
    remaining = _records(current["issues"],refs)
    source = {e["id"]:e.get("source_model") for e in model["elements"]}
    states = dict(detected=0,not_detected=0,missing_products=0,outside_scope=0)
    records = []
    for topic in reviewed["topics"]:
        uid = topic["topic"]
        if any(previous[uid][k]!=topic[k] for k in ("ifc_project","ifc_guids","viewpoint","snapshot_sha256",
                                                    "camera","viewpoint_sha256","created_at","author")):
            raise ValueError("Reviewed BCF changes the original selection, viewpoint or origin")
        old = _measure(saved[uid])
        guids = topic["ifc_guids"]
        pair = [lookup.get(k) for k in guids]
        new = remaining.pop(tuple(sorted(guids)),None)
        change = {}
        if None in pair:
            state = "missing_products"
        elif (any(k in current["omitted_spaces"] for k in pair)
              or (options["cross_source_only"] and source[pair[0]]==source[pair[1]])):
            state = "outside_scope"
        elif new is None:
            state = "not_detected"
        else:
            state = "detected"
            for key in ("depth_m","gap_m"):
                if old[key] is not None and new[key] is not None:
                    change[key] = new[key]-old[key]
        states[state] += 1
        records.append(dict(topic=uid,status=topic["status"],assigned_to=topic["assigned_to"],
                            comment_count=len(topic["comments"]),ifc_guids=guids,check=state,
                            prior_elements=saved[uid]["elements"],current_elements=pair,
                            prior=old,current=_measure(new) if new else None,delta=change))
    new_issues = [dict(issue,ifc_guids=[refs[e] for e in issue["elements"]]) for issue in remaining.values()]
    report = dict(counts=dict(states,new=len(new_issues)),topics=records,new_issues=new_issues,
                ifc_project=project,baseline_ifc_sha256=spec["ifc_sha256"],current_ifc_sha256=sha256(file).hexdigest(),
                original_bcf_sha256=spec["bcf_sha256"],reviewed_bcf_sha256=reviewed["source_sha256"],
                report_sha256=sha256(reference["coordination.json"]).hexdigest(),options=options,
                excluded_pairs=carried,retired_exclusions=retired,review_required=True,issue_allowed=False,**changes)
    if split_map is not None:
        from ._bcf_splits import split_review
        report["split_review"] = split_review(split_map,original,model,ids,refs,report,current)
    return report
