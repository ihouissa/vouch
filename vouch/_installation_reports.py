"""Trace a dated installation study to native IFC products. Playback is optional."""
from hashlib import sha256
from itertools import chain

from ._ifc_civil import _json
from ._installation_ifc import checked_installation
from ._stock_common import _csv,_hash


def _task_rows(tasks):
    for task in tasks:
        yield [*(task[k] for k in ("id","title","zone","stage","crew","quantity","per_day","duration",
                                  "start","end","latest_start","float_days","critical")),len(task["parts"])]


def _link_rows(tasks):
    for task in tasks:
        for prior in task["links"]:
            yield [prior,task["id"],"predecessor" if prior in task["after"] else "shared crew"]


def _milestone_rows(timeline):
    for step in timeline["milestones"]:
        yield [step["day"],len(step["activities"]),len(step["new_products"]),step["visible_products"],
               len(step["new_assemblies"]),step["visible_assemblies"],step["pending_links"],
               step["both_endpoints_visible"],step["visible_volume_m3"]]


def _playback(model,trial):
    from .playback import playback
    # Group only the display labels when multiple activities finish on the same day.
    # Retain the exact day, original target IDs and individual tasks in the register.
    timeline = trial["timeline"]
    tasks = []
    for stage in timeline["milestones"]:
        names = stage["activities"]
        title = " + ".join(names)
        if len(title)>36 or not title.isascii():
            title = f'Activities on this date   /   {len(names)}'
        tasks.append(dict(title=title,parts=stage["new_products"],end=stage["day"]))
    selected = [item for item in model["elements"] if item["type"]!="space"]
    return playback(dict(model,elements=selected),dict(dated=True,tasks=tasks))


def installation_files(model,specification,*,animation=False):
    """Return native dated task assignments, review tables and optional milestone animation."""
    if type(animation) is not bool:
        raise ValueError("Expected an explicit installation animation flag")
    raw,study = checked_installation(model,specification)
    timeline = study["timeline"]
    tasks = study["programme"]["tasks"]
    members = timeline["products"]
    assemblies = timeline["assemblies"]
    links = timeline["links"]
    days = timeline["milestones"]
    fields = ["id","title","zone","stage","crew","targets","targets_per_day","shifts","start","finish",
              "latest_start","float_shifts","critical","products"]
    files = {
        "installation.ifc":raw,
        "installation-input.json":_json(study["specification"]),
        "programme.json":_json(study["programme"]),
        "timeline.json":_json(timeline),
        "activities.csv":_csv(fields,_task_rows(tasks)),
        "dependencies.csv":_csv(["prior","activity","reason"],_link_rows(tasks)),
        "crew-shifts.csv":_csv(["crew","activity","day"],
            ([task["crew"],task["id"],day] for task in tasks for day in task["shifts"])),
        "target-activities.csv":_csv(["target","assembly","activity"],
            ([uid,uid in assemblies,task["id"]] for task in tasks for uid in task["targets"])),
        "product-activities.csv":_csv(["id","ifc_guid","type","activity","visible","volume_m3"],
            ([k,m["ifc_guid"],m["type"],m["activity"],m["visible"],m["volume_m3"]] for k,m in members.items())),
        "assembly-dates.csv":_csv(["id","ifc_guid","first_visible","all_visible","products","activities"],
            ([k,m["ifc_guid"],m["first_visible"],m["all_visible"],m["products"],len(m["activities"])]
             for k,m in assemblies.items())),
        "connection-dates.csv":_csv(["id","ifc_guid","a","b","activity_a","activity_b","first_visible",
                                      "both_visible","early_endpoint"],
            ([k,m["ifc_guid"],*m["endpoints"],*m["activities"],m["first_visible"],m["both_visible"],m["early_endpoint"]]
             for k,m in links.items())),
        "milestones.csv":_csv(["day","activities","new_products","visible_products","new_assemblies","visible_assemblies",
                                "pending_links","both_endpoints_visible","visible_volume_m3"],_milestone_rows(timeline))
    }
    if animation:
        files["installation.gif"] = _playback(study["model"],study)
    shifts = [(t["crew"],d) for t in tasks for d in t["shifts"]]
    parts = list(chain.from_iterable(t["parts"] for t in tasks))
    if len(set(shifts))!=len(shifts) or len(set(parts))!=len(parts) or set(parts)!=members.keys():
        raise ValueError("Repeated crew shift or missing installation products")
    report = {k:study[k] for k in ("checked_roots","review_required","issue_allowed","scope")}
    if "breakdown" in study["programme"]:
        from ._work_breakdown import tables
        outline = study["programme"]["breakdown"]
        files.update(tables(outline))
        report.update(root_package=outline["root"],work_packages=len(outline["summaries"]),
                      package_levels=max(p["depth"] for p in outline["summaries"].values()))
    report.update(revision=study["specification"]["revision"],model_sha256=_hash(model),
                  source_sha256=model.get("source_sha256"),specification_sha256=_hash(specification),
                  tasks=len(tasks),crews=len({crew for crew,_ in shifts}),assigned_shifts=len(shifts),
                  targets=sum(len(t["targets"]) for t in tasks),products=len(members),assemblies=len(assemblies),
                  links=len(links),milestones=len(days),peak_pending_links=max(t["pending_links"] for t in days),
                  start=min(t["start"] for t in tasks),finish=days[-1]["day"],
                  sha256={name:sha256(data).hexdigest() for name,data in files.items()})
    files["installation-check.json"] = _json(report)
    return files
