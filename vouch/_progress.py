"""Compare explicit target observations with a checked installation baseline."""
from collections import Counter
from datetime import datetime
from math import fsum

from ._assembly_exchange import _index
from ._stock_common import _hash,_keys
from ._work_cost_data import label

SCOPE = ("Observed dates refer to whole assigned targets at the stated local project time. A missing record "
         "is unknown. Counts and sums of individual product volumes do not measure labour, cost or earned value. "
         "The baseline remains fixed. No forecast, site verification or approval.")


def _stamp(value):
    if not isinstance(value,str) or len(value)!=19 or datetime.fromisoformat(value).isoformat()!=value:
        raise ValueError("Use YYYY-MM-DDTHH:MM:SS on the local project clock")
    return value


def _difference(actual,planned):
    if not actual:
        return None
    return int((datetime.fromisoformat(actual)-datetime.fromisoformat(planned)).total_seconds())


def _collect(spec,eligible):
    _keys(spec,"installation_sha256","revision","source","status_time","observations")
    moment = _stamp(spec["status_time"])
    label(spec["revision"])
    label(spec["source"])
    records = spec["observations"]
    if not isinstance(records,list) or len(records)>len(eligible):
        raise ValueError("Supply at most one observation per installation target")
    selected = {}
    for row in records:
        _keys(row,"target","source","start","finish")
        key = label(row["target"])
        label(row["source"])
        if key in selected or key not in eligible:
            raise ValueError(f"{key}: repeated or unknown installation target")
        a,b = row["start"],row["finish"]
        if a is not None and _stamp(a)>moment:
            raise ValueError(f"{key}: start after the report time")
        if b is not None and (not a or not a<=_stamp(b)<=moment):
            raise ValueError(f"{key}: finish requires a start and must be within the report period")
        selected[key] = dict(row)
    return selected


def _times(task):
    return task["start"]+"T08:00:00",task["end"]+"T17:00:00"


def _item(uid,task,ids,record,volumes,status):
    begin,end = _times(task)
    a,b = (record["start"],record["finish"]) if record else (None,None)
    if record is None:
        state = "unreported"
    elif b:
        state = "late" if b>end else "met"
    elif end<=status:
        state = "overdue"
    else:
        state = "active" if a else "pending"
    return dict(target=uid,activity=task["id"],products=ids,product_count=len(ids),
                volume_m3=fsum(volumes[k] for k in ids),state=state,reported=record is not None,
                source=record["source"] if record else None,planned_start=begin,planned_finish=end,
                due=end<=status,start=a,finish=b,start_variance_s=_difference(a,begin),
                finish_variance_s=_difference(b,end))


def _summary(items):
    n = len(items)
    sources = [row for row in items if row["reported"]]
    done = [row for row in items if row["finish"]]
    unknown = [row for row in items if not row["reported"]]
    due = [row for row in items if row["due"]]
    starts = [row["start"] for row in sources if row["start"]]
    if unknown:
        status = "PARTIAL_REPORT" if sources else "UNREPORTED"
    else:
        status = "COMPLETE" if len(done)==n else "IN_PROGRESS" if starts else "NOT_STARTED"
    def count(rows):
        return sum(row["product_count"] for row in rows)
    def volume(rows):
        return fsum(row["volume_m3"] for row in rows)
    return dict(status=status,targets=n,reported=len(sources),planned_done=len(due),finished=len(done),
                unknown=len(unknown),started=len(starts),overdue=sum(row["state"]=="overdue" for row in items),
                due_unknown=sum(row["due"] for row in unknown),late=sum(row["state"]=="late" for row in items),
                finished_before_due=sum(not row["due"] for row in done),
                actual_start=min(starts,default=None) if not unknown else None,
                actual_finish=max(row["finish"] for row in done) if len(done)==n else None,
                completion=None if unknown else len(done)/n,
                minimum_completion=len(done)/n,maximum_completion=(len(done)+len(unknown))/n,
                products=count(items),planned_products=count(due),finished_products=count(done),
                unknown_products=count(unknown),volume_m3=volume(items),planned_m3=volume(due),
                finished_m3=volume(done),unknown_m3=volume(unknown))


def _exceptions(programme,by_task):
    """Keep contrary events. Never rewrite observations to fit a planned calendar."""
    from .programme import calendar
    _,working = calendar(programme["calendar"])
    for task in programme["tasks"]:
        uid = task["id"]
        starts = []
        for row in by_task[uid]:
            if row["start"]:
                starts.append(row["start"])
            for field in ("start","finish"):
                value = row[field]
                if value and not working(datetime.fromisoformat(value).date(),task["crew"]):
                    yield dict(activity=uid,target=row["target"],event=value,kind="nonwork_day_"+field,
                               prior=None,relation=None)
        if starts:
            for prior in task["links"]:
                reason = "predecessor" if prior in task["after"] else "shared_crew"
                prior_rows = by_task[prior]
                if any(r["reported"] and (not r["finish"] or r["finish"]>min(starts)) for r in prior_rows):
                    issue = "prior_incomplete_at_start"
                elif any(not r["reported"] for r in prior_rows):
                    issue = "prior_status_unknown"
                else:
                    continue
                yield dict(activity=uid,target=None,event=min(starts),kind=issue,prior=prior,relation=reason)


def prepare_progress(study,spec):
    """One explicit, dated report. Missing targets retain unknown status."""
    programme = study["programme"]
    tasks = {t["id"]:t for t in programme["tasks"]}
    assigned = {target:key for key,t in tasks.items() for target in t["targets"]}
    observed = _collect(spec,assigned)
    if spec["installation_sha256"]!=study["source_sha256"]:
        raise ValueError("The report requires the original installation IFC digest")
    status = spec["status_time"]
    spec = dict(spec,observations=[observed[k] for k in sorted(observed)])
    members,groups,_ = _index(study["model"])
    volumes = {k:item.volume for k,item in members.items()}
    targets,products = {},{}
    for uid in sorted(assigned):
        task = tasks[assigned[uid]]
        parts = sorted(groups[uid].leaves) if uid in groups else [uid]
        row = _item(uid,task,parts,observed.get(uid),volumes,status)
        targets[uid] = row
        for key in parts:
            item = members[key]
            products[key] = dict(target=uid,activity=task["id"],state=row["state"],volume_m3=volumes[key],
                                 ifc_guid=item.element["ifc_guid"])
    if products.keys()!=study["timeline"]["products"].keys():
        raise ValueError("Observation map differs from the scheduled product set")
    by_task = {k:[targets[uid] for uid in t["targets"]] for k,t in tasks.items()}
    packages = programme.get("breakdown",{}).get("summaries",{})
    summaries = {k:dict(kind="activity",**_summary(rows)) for k,rows in by_task.items()}
    for key,package in packages.items():
        rows = [r for activity in package["activities"] for r in by_task[activity]]
        summaries[key] = dict(kind="package",**_summary(rows))
    for key,row in summaries.items():
        a,b = _times(tasks.get(key) or packages[key])
        row.update(planned_start=a,planned_finish=b,start_variance_s=_difference(row["actual_start"],a),
                   finish_variance_s=_difference(row["actual_finish"],b))
    links = study["timeline"]["links"]
    def category(uid):
        item = targets[products[uid]["target"]]
        return "unknown" if not item["reported"] else "complete" if item["finish"] else "incomplete"
    counts = Counter()
    for entry in links.values():
        state = sorted(category(k) for k in entry["endpoints"])
        counts[" + ".join(state)] += 1
    return dict(specification=spec,specification_sha256=_hash(spec),installation_revision=study["specification"]["revision"],
                status_time=status,totals=_summary(list(targets.values())),tasks=summaries,targets=targets,
                products=products,link_endpoint_states=dict(counts),exceptions=list(_exceptions(programme,by_task)),
                scope=SCOPE,review_required=True,issue_allowed=False)


def difference(previous,current):
    """Separate new evidence from physical events during the period between reports."""
    start,end = previous["status_time"],current["status_time"]
    if start>=end:
        raise ValueError("Choose two reports in increasing observation time")
    if previous["specification"]["revision"]==current["specification"]["revision"]:
        raise ValueError("The two progress reports need distinct revisions")
    buckets = {k:[] for k in ("new_record","missing_record","start_reported","finish_reported",
                   "start_backdated","finish_backdated","start_changed","finish_changed",
                   "start_withdrawn","finish_withdrawn","source_changed","now_due")}
    changes = {}
    for key,a in previous["targets"].items():
        b = current["targets"][key]
        flags = []
        if a["reported"]!=b["reported"]:
            flags.append("new_record" if b["reported"] else "missing_record")
        elif a["source"]!=b["source"]:
            flags.append("source_changed")
        if b["reported"]:
            for name in ("start","finish"):
                if not a[name] and b[name]:
                    flags.append(name+("_backdated" if b[name]<=start else "_reported"))
                elif a[name]!=b[name]:
                    flags.append(name+("_changed" if b[name] else "_withdrawn"))
        if a["due"]!=b["due"]:
            flags.append("now_due")
        if flags:
            changes[key] = dict(previous=a,current=b,events=flags)
            for flag in flags:
                buckets[flag].append(key)
    def events(keys):
        rows = [current["targets"][k] for k in keys]
        return dict(targets=len(rows),products=sum(r["product_count"] for r in rows),
                    volume_m3=fsum(r["volume_m3"] for r in rows))
    def describe(r):
        return dict(revision=r["specification"]["revision"],time=r["status_time"],sha256=r["ifc_sha256"],
                    totals=r["totals"],exceptions=r["exceptions"])
    delta = {k:current["totals"][k]-previous["totals"][k] for k in
             ("finished","finished_products","finished_m3","overdue","unknown","due_unknown","planned_done")}
    return dict(installation_sha256=previous["specification"]["installation_sha256"],
                previous=describe(previous),current=describe(current),difference=delta,
                new_finishes_in_period=events(buckets["finish_reported"]),
                newly_reported_earlier_finishes=events(buckets["finish_backdated"]),
                target_events=buckets,changed=changes,review_required=True,issue_allowed=False,
                scope="Compare independent dated reports on one plan. A missing or corrected record does not "
                      "establish physical removal. Dates and sources require separate review.")
