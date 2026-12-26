"""Review temporal conflicts as continuous date intervals and IFC / BCF snapshots."""
from collections import Counter
from datetime import date
from hashlib import sha256
from itertools import pairwise
import json

from ._bcf import coordination_files,read_bcf
from ._bcf_audit import audit_bcf
from ._coordination import clashes,compare_models
from ._ifc_civil import _json
from ._ifc_import import import_ifc
from ._laydown import laydown
from ._stock_common import _csv,_hash


def _files(files,summary,name):
    resolved = dict(summary,files={k:sha256(v).hexdigest() for k,v in files.items()})
    files[name] = _json(resolved)
    return files


def _actor(key,model):
    part = model[key]
    name = part["source_model"]
    if name=="installed":
        return ("installed",key)
    if name.startswith("delivery/"):
        return ("stored",name.partition("/")[2])
    return (part["type"].removeprefix("reservation_"),key)


def _roles(model,issues):
    elements = {e["id"]:e for e in model["elements"]}
    for item in sorted(issues,key=lambda x:x["id"]):
        a,b = sorted(item["elements"])
        first,first_name = _actor(a,elements)
        second,second_name = _actor(b,elements)
        row = dict(pair=item["id"],a=a,b=b,role_a=first,role_b=second,owner_a=first_name,owner_b=second_name)
        yield dict(row,**{k:item[k] for k in ("kind","gap_m","depth_m","mesh_uncertainty_m")})


def _days(begin,until):
    return (date.fromisoformat(until)-date.fromisoformat(begin)).days


def _check(study,model):
    if not model["elements"]:
        return dict(issues=[],candidates=0,part_checks=0,analytic_clearances=0)
    return clashes(model,cross_source_only=True,clearance_m=study.settings["clearance_m"])


def _timeline(study):
    prior,spans,states = {},[],[]
    checks = Counter()
    for begin,until in pairwise(study.dates):
        model,state = study.at(begin)
        findings = _check(study,model)
        checks.update({k:findings[k] for k in ("candidates","part_checks","analytic_clearances")})
        current = {}
        for issue in _roles(model,findings["issues"]):
            # The same steel part may later occupy its final position. Never merge
            # the two conflicts merely because the IFC identifiers are unchanged.
            key = tuple(issue[k] for k in ("pair","role_a","role_b","owner_a","owner_b","kind"))
            if key in prior:
                index = prior[key]
                spans[index]["until"] = until
            else:
                index = len(spans)
                spans.append(dict(issue,begin=begin,until=until))
            current[key] = index
        if len(spans)>10000:
            raise ValueError("Select a smaller site study with fewer conflict intervals")
        prior = current
        state.update(until=until,conflicts=len(current),pairs=sorted(k[0] for k in current))
        states.append(state)
    for row in spans:
        row["days"] = _days(row["begin"],row["until"])
    return states,spans,dict(checks)


def _state_rows(states):
    for row in states:
        yield [row["day"],row["until"],row["visible_products"],len(row["deliveries"]),row["stored_products"],
               row["stored_volume_m3"],row["groups"],row["same_location_links"],len(row["reservations"]),row["conflicts"]]


def _stage_rows(study):
    for key,row in sorted(study.stages.items()):
        group = row["assemblies"][key]
        yield [key,row["activity"],row["arrive"],row["release"],_days(row["arrive"],row["release"]),
               len(row["elements"]),row["volume_m3"],*group["origin"]]


def _reservation_rows(study):
    for key,row in sorted(study.reservations.items()):
        element = row["element"]
        yield [key,row["role"],row["begin"],row["until"],_days(row["begin"],row["until"]),element["storey"],
               *element["origin"],*element["size"]]


def laydown_files(installation,specification):
    """Report continuous intervals of cross-group interference at end-of-day milestones."""
    study = laydown(installation,specification)
    states,spans,checks = _timeline(study)
    affected = sum(_days(state["day"],state["until"]) for state in states if state["conflicts"])
    report = dict(study.settings,specification_sha256=_hash(specification),begin=study.dates[0],until=study.dates[-1],
                  states=len(states),deliveries=len(study.stages),delivered_products=len(study.sources),
                  reservations=len(study.reservations),max_stored_products=max(s["stored_products"] for s in states),
                  peak_conflicts=max(s["conflicts"] for s in states),conflict_intervals=len(spans),days_with_conflicts=affected,
                  conflicts_by_kind=dict(Counter(row["kind"] for row in spans)),checks=checks)
    fields = ["begin","until","days","pair","a","role_a","owner_a","b","role_b","owner_b",
              "kind","gap_m","depth_m","mesh_uncertainty_m"]
    files = {
        "site-input.json":_json(specification),
        "site-timeline.json":_json(dict(states=states,intervals=spans)),
        "site-states.csv":_csv(["begin","until","installed","deliveries","stored","stored_volume_m3","groups",
                                 "same_location_links","reservations","conflicts"],_state_rows(states)),
        "deliveries.csv":_csv(["assembly","task","arrive","release","days","products","volume_m3","x_m","y_m","z_m"],
                              _stage_rows(study)),
        "reservations.csv":_csv(["id","role","begin","until","days","storey","x_m","y_m","z_m","dx_m","dy_m","dz_m"],
                                _reservation_rows(study)),
        "conflicts.csv":_csv(fields,([row[k] for k in fields] for row in spans)),
    }
    return _files(files,report,"site-check.json")


def laydown_at(installation,specification,day):
    """Export the visible site geometry and coordination issues for one end-of-day state."""
    study = laydown(installation,specification)
    model,state = study.at(day)
    settings = study.settings
    files,issues,assignments = {},[],{}
    if model["elements"]:
        files = coordination_files(model,author=settings["author"],created_at=settings["created_at"],
                                   cross_source_only=True,clearance_m=settings["clearance_m"])
        reopened = import_ifc(files["model.ifc"])
        delta = compare_models(model,reopened)
        if any(delta.get(k) for k in ("added","removed","changed","assemblies","connections")):
            raise ValueError("The reopened site snapshot changed geometry or relationships")
        report = json.loads(files["coordination.json"])
        issues = list(_roles(model,report["issues"]))
        if issues:
            topics = read_bcf(files["issues.bcf"],reopened)["topics"]
            by_pair = {issue["id"]:issue["bcf_topic"] for issue in report["issues"]}
            if {topic["topic"] for topic in topics}!=set(by_pair.values()):
                raise ValueError("Reopened site BCF topics differ from the checked model")
            for issue in issues:
                issue["bcf_topic"] = by_pair[issue["pair"]]
        elements = {p["id"]:p for p in model["elements"]}
        products = study.programme["timeline"]["products"]
        for part in reopened["elements"]:
            key = part["id"]
            role,owner = _actor(key,elements)
            ref = products.get(key,{})
            if ref and ref["ifc_guid"]!=part["ifc_guid"]:
                raise ValueError("The site snapshot lost an installation product identity")
            assignments[key] = dict(role=role,owner=owner,ifc_guid=part["ifc_guid"],activity=ref.get("activity"),
                                    final_placement_day=ref.get("visible"))
    summary = dict(settings,**state,specification_sha256=_hash(specification),issues=issues,assignments=assignments)
    return _files(files,summary,"site-state.json")


def audit_laydown(installation,previous,current,day,*,reviewed=None):
    """Repeat a dated BCF check with the original study threshold and product identities."""
    original = laydown_at(installation,previous,day)
    if "issues.bcf" not in original:
        raise ValueError("The original site date has no BCF conflict topics")
    updated = laydown(installation,current)
    if updated.settings["clearance_m"]!=previous["clearance_m"]:
        raise ValueError("Use the same clearance for the original and revised site studies")
    model,state = updated.at(day)
    if not model["elements"]:
        raise ValueError("The revised site date has no geometry to compare")
    outcome = audit_bcf(original["issues.bcf"] if reviewed is None else reviewed,model,original)
    outcome.update(day=state["day"],original_revision=previous["revision"],revision=current["revision"],
                   original_specification_sha256=_hash(previous),specification_sha256=_hash(current),
                   installation_sha256=updated.settings["installation_sha256"],scope=updated.settings["scope"])
    return outcome
