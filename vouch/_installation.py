"""Explicit assembly or product targets and dated visibility for an unissued study."""
from collections import defaultdict
from fractions import Fraction
from math import ceil,fsum

from ._assembly_exchange import _index
from ._bim import connections
from ._stock_common import _keys
from ._work_breakdown import at_date,breakdown
from ._work_cost_data import _calendar,_day,label

_SCOPE = ("Study dates show assigned products and link endpoints only. No erection method, lifting, temporary "
          "stability, installation completion or site approval.")


def _ids(values,limit,field):
    if not isinstance(values,list) or len(values)>limit:
        raise ValueError(f"Supply up to {limit} {field} per installation activity")
    keys = sorted(map(label,values))
    if len(set(keys))!=len(keys):
        raise ValueError(f"Duplicate installation {field}")
    return keys


def _activity(row,calendar,groups,products,used):
    _keys(row,"id","title","stage","zone","after","targets")
    task = {field:label(row[field]) for field in ("id","title","stage","zone")}
    task["after"] = _ids(row["after"],512,"predecessors")
    task["targets"] = _ids(row["targets"],1000,"targets")
    key = task["id"]
    if not task["targets"] or task["stage"] not in calendar["resources"]:
        raise ValueError(f"{key}: supply installation targets and a crew resource for the stage")
    parts = []
    for target in task["targets"]:
        if target not in groups and target not in products:
            raise ValueError(f"{key}: unknown installation target {target}")
        for uid in groups[target].leaves if target in groups else (target,):
            if uid in used:
                raise ValueError(f"{uid} belongs to two installation targets {target} and {used[uid]}")
            used[uid] = target
            parts.append(uid)
    return task,sorted(parts)


def _timing(programme,groups,products,links):
    """Summarize event days without representing a visible endpoint as a completed joint."""
    assigned = {}
    days = defaultdict(list)
    for task in programme["tasks"]:
        days[task["end"]].append(task)
        for uid in task["parts"]:
            item = products[uid]
            assigned[uid] = dict(activity=task["id"],visible=task["end"],type=item.element["type"],
                                 volume_m3=item.volume,ifc_guid=item.element.get("ifc_guid"))
    assemblies = {}
    completed = defaultdict(list)
    for key,group in sorted(groups.items()):
        ends = [assigned[uid]["visible"] for uid in group.leaves]
        done = max(ends)
        completed[done].append(key)
        assemblies[key] = dict(first_visible=min(ends),all_visible=done,products=len(ends),
                               activities=sorted({assigned[uid]["activity"] for uid in group.leaves}),
                               ifc_guid=group.element.get("ifc_guid"))
    interfaces = {}
    begin,close,both = defaultdict(list),defaultdict(list),defaultdict(list)
    for key,record in sorted(links.items()):
        ends = [record[k] for k in ("from","to")]
        a,b = sorted(ends,key=lambda uid:(assigned[uid]["visible"],uid))
        first,last = assigned[a]["visible"],assigned[b]["visible"]
        if first!=last:
            begin[first].append(key)
            close[last].append(key)
        both[last].append(key)
        interfaces[key] = dict(endpoints=ends,activities=[assigned[uid]["activity"] for uid in ends],
                               first_visible=first,both_visible=last,early_endpoint=a if first!=last else None,
                               ifc_guid=record.get("ifc_guid"))
    milestones = []
    pending,visible,complete,placed = set(),0,0,0
    volumes = []
    for day,tasks in sorted(days.items()):
        new = sorted(uid for t in tasks for uid in t["parts"])
        pending.update(begin[day])
        pending.difference_update(close[day])
        placed += len(both[day])
        visible += len(new)
        complete += len(completed[day])
        volumes.append(fsum(assigned[k]["volume_m3"] for k in new))
        milestones.append(dict(day=day,activities=[t["id"] for t in tasks],new_products=new,visible_products=visible,
                               new_assemblies=completed[day],visible_assemblies=complete,
                               new_pending_links=begin[day],ended_pending_links=close[day],
                               pending_links=len(pending),both_endpoints_visible=placed,visible_volume_m3=fsum(volumes)))
    if pending or (visible,complete,placed)!=(len(products),len(groups),len(links)):
        raise ValueError("The installation programme leaves incomplete product or connection assignments")
    return dict(products=assigned,assemblies=assemblies,links=interfaces,milestones=milestones)


def prepare_installation(model,specification):
    from .programme import schedule
    extra = ("breakdown",) if isinstance(specification,dict) and "breakdown" in specification else ()
    _keys(specification,"revision","source","calendar","activities",*extra)
    label(specification["source"])
    label(specification["revision"])
    settings = _calendar(specification["calendar"])
    rows = specification["activities"]
    if not isinstance(rows,list) or not 1<=len(rows)<=512:
        raise ValueError("Supply 1 to 512 installation activities")
    bodies,groups,_ = _index(model)
    products = {k:v for k,v in bodies.items() if v.element["type"]!="space"}
    used,source,tasks = {},[],[]
    for row in rows:
        task,parts = _activity(row,settings,groups,products,used)
        source.append(task)
        resource = settings["resources"][task["stage"]]
        n = len(task["targets"])
        duration = ceil(n/Fraction(str(resource["per_day"])))
        tasks.append(dict(task,**resource,quantity=n,duration=duration,metric="targets_each",parts=parts))
    if used.keys()!=products.keys():
        raise ValueError("Unscheduled installation products: "+", ".join(sorted(products.keys()-used.keys())[:8]))
    if {t["stage"] for t in tasks}!=settings["resources"].keys():
        raise ValueError("The installation study has unused crew resources")
    try:
        plan = schedule(tasks,settings)
    except OverflowError as error:
        raise ValueError("Installation dates exceed the calendar range") from error
    programme = dict(tasks=plan,calendar=settings,dated=True,warning=_SCOPE,title="Assembly installation review")
    spec = dict(revision=specification["revision"],source=specification["source"],calendar=settings,
                activities=sorted(source,key=lambda task:task["id"]))
    if extra:
        spec["breakdown"],programme["breakdown"] = breakdown(specification["breakdown"],plan)
    timeline = _timing(programme,groups,products,connections(model,bodies.values()))
    return dict(specification=spec,programme=programme,timeline=timeline,review_required=True,
                issue_allowed=False,scope=_SCOPE)


def installation_at(model,specification,day):
    """Recover the source IDs of scheduled products and assemblies visible at end of day."""
    _day(day)
    trial = prepare_installation(model,specification)
    stages = trial["timeline"]
    summary = (dict(work_packages=at_date(trial["programme"],day)) if "breakdown" in trial["programme"] else {})
    return dict(day=day,revision=trial["specification"]["revision"],
                products=sorted(k for k,v in stages["products"].items() if v["visible"]<=day),
                assemblies=sorted(k for k,v in stages["assemblies"].items() if v["all_visible"]<=day),
                partial_assemblies=sorted(k for k,v in stages["assemblies"].items() if v["first_visible"]<=day<v["all_visible"]),
                pending_links=sorted(k for k,v in stages["links"].items() if v["first_visible"]<=day<v["both_visible"]),
                review_required=True,issue_allowed=False,scope=_SCOPE,**summary)
