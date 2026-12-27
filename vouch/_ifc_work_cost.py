"""IFC4 work and cost schedules for the measured warehouse exchange."""
from collections import defaultdict
from datetime import date,timedelta
from hashlib import sha256
import json

from ._ifc import _build_ifc
from ._step_write import _list,_real,_text
from ._work_cost_data import prepare


def management_units(f,units,bill):
    by_kind = dict(zip(("m","m2","m3","kg"),units[:4]))
    units.append(f.add("IFCSIUNIT","*",".TIMEUNIT.","$",".SECOND."))
    if bill["currency"]:
        units.append(f.add("IFCMONETARYUNIT",_text(bill["currency"])))
    return by_kind


def _attributes(f,ref,scope,key,fields):
    values = []
    for name,val in fields.items():
        if val is None:
            continue
        if isinstance(val,str):
            value = f"IFCTEXT({_text(val)})"
        elif type(val) is bool:
            value = "IFCBOOLEAN(.T.)" if val else "IFCBOOLEAN(.F.)"
        else:
            value = f"IFCREAL({_real(val)})"
        values.append(f.add("IFCPROPERTYSINGLEVALUE",_text(name),"$",value,"$"))
    data = f.add("IFCPROPERTYSET",f.guid("study-fields",[scope,key]),"$",_text(scope),"$",_list(values))
    f.add("IFCRELDEFINESBYPROPERTIES",f.guid("study-link",[scope,key]),"$","$","$",_list([ref]),data)


def _control(f,control,kind,items):
    f.add("IFCRELASSIGNSTOCONTROL",f.guid("manage",kind),"$","$","$",_list(items),"$",control)


def _date(value,end=False):
    from .schedule_files import day_stamp
    return _text(day_stamp(value,end))


def _duration(days):
    return _text(f"P{days}D")


def _calendar(f,team,settings):
    periods = [f.distinct("IFCTIMEPERIOD",_text(start),_text(end))
               for start,end in (("08:00:00","12:00:00"),("13:00:00","17:00:00"))]
    weekdays = _list(str(i+1) for i in settings["workdays"])
    pattern = f.distinct("IFCRECURRENCEPATTERN",".WEEKLY.","$",weekdays,"$","$","1","$",_list(periods))
    work = f.add("IFCWORKTIME","'Regular shifts'",".PREDICTED.","$",pattern,_text(settings["start"]),"$")
    common = set(settings["holidays"])
    local = set(settings["crew_holidays"].get(team,[]))
    off = []
    for d in sorted(common|local):
        reason = "Project and crew" if d in common&local else "Project" if d in common else "Crew"
        off.append(f.add("IFCWORKTIME",_text(reason),".PREDICTED.","$","$",_text(d),_text(d)))
    return f.add("IFCWORKCALENDAR",f.guid("calendar",team),"$",_text(team),"$","$",_text(team),
                 _list([work]),_list(off) if off else "$",".FIRSTSHIFT.")


def _task_time(f,task,valid):
    start,end = _date(task["start"]),_date(task["end"],True)
    current = date.fromisoformat(task["latest_start"])
    remaining = task["duration"]-1
    while remaining:
        current += timedelta(days=1)
        if valid(current,task["crew"]):
            remaining -= 1
    return f.add("IFCTASKTIME",_text(task["id"]),".PREDICTED.","$",".WORKTIME.",_duration(task["duration"]),
                 start,end,start,end,_date(task["latest_start"]),_date(current.isoformat(),True),"$",
                 _duration(task["float_days"]),".T." if task["critical"] else ".F.","$","$","$","$","$","$")


def _packages(f,outline,activities):
    """Only the top summary belongs directly to the schedule. Children are ordered."""
    refs = dict(activities)
    for key,p in outline["summaries"].items():
        days = p["calendar_days"]-1
        duration = _text(f"P{days}DT9H" if days else "PT9H")
        timing = f.add("IFCTASKTIME",_text(key),".PREDICTED.","$",".ELAPSEDTIME.",duration,
                       _date(p["start"]),_date(p["end"],True),*(["$"]*13))
        refs[key] = f.add("IFCTASK",f.guid("work-package",key),"$",_text(p["title"]),"$","$",_text(key),
                          "$","'DRAFT'","$",".F.","$",timing,".CONSTRUCTION.")
    for key,p in outline["summaries"].items():
        f.add("IFCRELNESTS",f.guid("package-children",key),"$","$","$",refs[key],
              _list(refs[uid] for uid in p["children"]))
    return refs[outline["root"]]


def _work(f,programme,by_id):
    from .programme import calendar
    tasks,settings = programme["tasks"],programme["calendar"]
    _,valid = calendar(settings)
    finish = max(t["end"] for t in tasks)
    work = f.add("IFCWORKSCHEDULE",f.guid("study","programme"),"$",_text(programme.get("title","Warehouse programme")),
                 _text(programme["warning"]),"$","'Programme'","'1970-01-01T00:00:00'","$",
                 "'Internal unissued study'","$","$",_date(settings["start"]),_date(finish,True),".PLANNED.")
    resources,calendars = {},{}
    for team in sorted({t["crew"] for t in tasks}):
        resources[team] = f.add("IFCCREWRESOURCE",f.guid("crew",team),"$",_text(team),"$","$",_text(team),
                                "$","$","$","$",".SITE.")
        calendars[team] = _calendar(f,team,settings)
    refs = {}
    assignments = defaultdict(list)
    for t in tasks:
        key,team = t["id"],t["crew"]
        timing = _task_time(f,t,valid)
        ref = f.add("IFCTASK",f.guid("activity",key),"$",_text(t["title"]),"$","$",_text(key),"$",
                    "'DRAFT'","$",".F.","$",timing,".CONSTRUCTION.")
        fields = dict(stage=t["stage"],zone=t["zone"],metric=t["metric"],quantity=t["quantity"],
                      per_day=t["per_day"])
        for n,uid in enumerate(t.get("targets",()),1):
            fields[f"Target{n:04d}"] = uid
        _attributes(f,ref,"Vouch_Activity",key,fields)
        refs[key] = ref
        assignments[team].append(ref)
        f.add("IFCRELASSIGNSTOPROCESS",f.guid("activity-team",key),"$","$","$",_list([resources[team]]),
              "$",ref,"$")
        for uid in t["parts"]:
            # A newly installed product is an output of the task.
            f.add("IFCRELASSIGNSTOPRODUCT",f.guid("activity-product",[key,uid]),"$","$","$",_list([ref]),
                  "$",by_id[uid])
    for team,items in assignments.items():
        _control(f,calendars[team],["calendar",team],items)
    summary = [_packages(f,programme["breakdown"],refs)] if "breakdown" in programme else []
    _control(f,work,["programme"],summary or refs.values())
    for t in tasks:
        key = t["id"]
        for prior in t["links"]:
            kind = "Predecessor" if prior in t["after"] else "Shared crew"
            f.add("IFCRELSEQUENCE",f.guid("dependency",[prior,key]),"$",_text(kind),"$",
                  refs[prior],refs[key],"$",".FINISH_START.","$")
    return [work,*resources.values(),*calendars.values(),*summary]


def _costs(f,bill,units,by_id,measurements):
    schedule = f.add("IFCCOSTSCHEDULE",f.guid("study","bill"),"$","'Measured estimate'",
                     _text(bill["basis"]) if bill["basis"] is not None else "$","$","'Estimate'",
                     ".ESTIMATE.","'DRAFT'","$","$")
    items = []
    for row in bill["rows"]:
        key = row["metric"]
        parts = [part["id"] for part in row["parts"]]
        amount = "$"
        if row["rate"] is not None:
            basis = "$"
            if row["unit"]!="each":
                measure = {"kg":"IFCMASSMEASURE","m2":"IFCAREAMEASURE","m3":"IFCVOLUMEMEASURE"}[row["unit"]]
                basis = f.add("IFCMEASUREWITHUNIT",f"{measure}(1.)",units[row["unit"]])
            amount = _list([f.add("IFCCOSTVALUE","'Unit rate'","$",f'IFCMONETARYMEASURE({_real(row["rate"])})',
                                  basis,"$","$","$","$","$","$")])
        measured = _list(measurements[uid][key] for uid in parts)
        item = f.add("IFCCOSTITEM",f.guid("cost-line",key),"$",_text(row["label"]),"$",_text(row["trade"]),
                     _text(key),".USERDEFINED.",amount,measured)
        items.append(item)
        _control(f,item,["cost-line",key],[by_id[k] for k in parts])
        fields = dict(metric=key,unit=row["unit"],quantity=row["quantity"],priced=row["rate"] is not None,
                      rounded_cost=row["cost"],order_quantity=row.get("order_quantity"),
                      labour_total_h=row.get("labour_h"),plant_total_h=row.get("plant_h"))
        fields.update({k:v for k,v in row.get("build_up",{}).items() if k!="unit"})
        _attributes(f,item,"Vouch_Cost",key,fields)
    _control(f,schedule,["estimate"],items)
    _attributes(f,schedule,"Vouch_Estimate","bill",dict(scope=bill["scope"],complete=bill["total"] is not None,
                priced_subtotal=bill["priced_subtotal"],total=bill["total"]))
    return schedule


def write_work_cost(f,project,units,by_id,measurements,data):
    roots = _work(f,data["programme"],by_id)
    roots.append(_costs(f,data["bill"],units,by_id,measurements))
    f.add("IFCRELDECLARES",f.guid("study","declarations"),"$","$","$",project,_list(roots))


def _encode(data):
    return _build_ifc(data["model"],data["bodies"],work_cost=data)


def work_cost_ifc_bytes(model,config):
    """Export an unissued IFC4 study with calculated dates, product links and measured costs."""
    return _encode(prepare(model,config))


def work_cost_files(model,config):
    """Save a fresh local schedule, reopen it and compare the project calculations."""
    from ._ifc_work_read import read_work_cost_ifc
    original = prepare(model,config)
    raw = _encode(original)
    verified = read_work_cost_ifc(raw)
    def encode(value):
        return (json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+"\n").encode()
    files = {"work-cost.ifc":raw}
    for field in ("study","programme","bill"):
        body = encode(original[field])
        if json.loads(body)!=verified[field]:
            raise ValueError(f"The IFC4 exchange changed the project {field}")
        files[f"work-cost-{field}.json"] = body
    report = {k:verified[k] for k in ("source_sha256","checked_roots","scope","review_required","issue_allowed")}
    tasks = verified["programme"]["tasks"]
    bill = verified["bill"]
    report.update(products=len(verified["model"]["elements"]),start=min(t["start"] for t in tasks),
                  finish=max(t["end"] for t in tasks),assigned_shifts=sum(t["duration"] for t in tasks),
                  crew_order_links=sum(len(t["links"])-len(t["after"]) for t in tasks),
                  priced_subtotal=bill["priced_subtotal"],total=bill["total"],currency=bill["currency"],
                  unpriced=bill["unpriced"],files={k:sha256(v).hexdigest() for k,v in files.items()})
    files["work-cost-check.json"] = encode(report)
    return files
