"""Read back the local schedule exchange subset and compare it with the source plan."""
from xml.etree import ElementTree as ET

from .civil_geometry import require


def _expected(programme):
    """Resolve marker identities by code, independent of the writer and its row order."""
    source={t["id"]:t for t in programme["tasks"]}
    rows=dict(source)
    edges=[]
    for uid,t in source.items():
        edges.extend((uid,p,"FS",0) for p in t["links"])
        for prior,lag in t.get("start_links",{}).items():
            marker=prior+".start"
            if marker not in rows:
                first=source[prior]
                rows[marker]=dict(id=marker,title="Floor cycle start",start=first["start"],end=first["start"],
                                  duration=0,critical=first["critical"],crew=None)
                edges.append((marker,prior,"SS",0))
            edges.append((uid,marker,"SS",lag))
    return rows,edges


def check_project_xml(data,programme):
    """Read each emitted date, working shift, predecessor and crew assignment."""
    xml=ET.fromstring(data)
    prefix="{http://schemas.microsoft.com/project}"
    nodes=xml.findall(prefix+"Tasks/"+prefix+"Task")
    resources={r.findtext(prefix+"UID"):r.findtext(prefix+"Name")
               for r in xml.findall(prefix+"Resources/"+prefix+"Resource")}
    cal=programme["calendar"]
    calendars={}
    for node in xml.findall(prefix+"Calendars/"+prefix+"Calendar"):
        uid=node.findtext(prefix+"UID")
        crew=resources.get(uid)
        require(uid not in calendars and (uid=="1" or crew),"Unknown or repeated MSPDI calendar")
        require(node.findtext(prefix+"Name")== (crew or "Project"),"MSPDI calendar identity changed")
        week=node.findall(prefix+"WeekDays/"+prefix+"WeekDay")
        require(len(week)==7,"MSPDI calendar has the wrong number of weekdays")
        for i,entry in enumerate(week):
            work=(i+6)%7 in cal["workdays"]
            require(entry.findtext(prefix+"DayType")==str(i+1) and
                    entry.findtext(prefix+"DayWorking")==str(int(work)),"MSPDI workweek changed")
            periods=entry.findall(prefix+"WorkingTimes/"+prefix+"WorkingTime")
            times=[(s.findtext(prefix+"FromTime"),s.findtext(prefix+"ToTime")) for s in periods]
            expected=[("08:00:00","12:00:00"),("13:00:00","17:00:00")] if work else []
            require(times==expected,"MSPDI daily hours changed")
        off=set(cal.get("holidays",[]))|set(cal.get("crew_holidays",{}).get(crew,[]))
        dates=node.findall(prefix+"Exceptions/"+prefix+"Exception")
        for exc,d in zip(dates,sorted(off)):
            period=exc.find(prefix+"TimePeriod")
            require(exc.findtext(prefix+"DayWorking")=="0" and period is not None and
                    period.findtext(prefix+"FromDate")==d+"T00:00:00" and
                    period.findtext(prefix+"ToDate")==d+"T23:59:00","MSPDI calendar exception changed")
        require(len(dates)==len(off),"MSPDI holiday count changed")
        calendars[uid]=crew
    require(set(calendars)==set(resources)|{"1"},"MSPDI crew calendar missing")
    workers={r.findtext(prefix+"TaskUID"):r.findtext(prefix+"ResourceUID")
             for r in xml.findall(prefix+"Assignments/"+prefix+"Assignment")}
    tasks,edges=_expected(programme)
    assignments=xml.findall(prefix+"Assignments/"+prefix+"Assignment")
    require(len(nodes)==len(tasks) and len(assignments)==len(workers)==len(programme["tasks"]),
            "MSPDI activity or assignment count changed")
    titles={uid+" / "+t["title"]:uid for uid,t in tasks.items()}
    names={node.findtext(prefix+"UID"):titles.get(node.findtext(prefix+"Name")) for node in nodes}
    require(len(names)==len(tasks) and set(names.values())==tasks.keys(),"MSPDI activity identities changed")
    links=[]
    for node in nodes:
        def prop(k):
            return node.findtext(prefix+k)
        uid=names[prop("UID")]
        task=tasks[uid]
        require(prop("Name")==uid+" / "+task["title"],"MSPDI task identity changed")
        marker=task["duration"]==0
        require((prop("Milestone")=="1")==marker,"MSPDI milestone changed")
        require(resources.get(workers.get(prop("UID")))==task["crew"],"MSPDI crew changed")
        require(prop("CalendarUID") in calendars and calendars[prop("CalendarUID")]==task["crew"],
                "MSPDI crew calendar changed")
        require(prop("Critical")==str(int(task["critical"])),"MSPDI float status changed")
        require(prop("Start")==task["start"]+"T08:00:00" and
                prop("Finish")==task["end"]+("T08:00:00" if marker else "T17:00:00"),"MSPDI dates changed")
        require(prop("Duration")==f'PT{task["duration"]*8}H0M0S',"MSPDI duration changed")
        for item in node.findall(prefix+"PredecessorLink"):
            prior=item.findtext(prefix+"PredecessorUID")
            require(prior in names and item.findtext(prefix+"LagFormat")=="7","Invalid MSPDI predecessor")
            links.append((uid,names[prior],item.findtext(prefix+"Type"),item.findtext(prefix+"LinkLag")))
    expected=[(k,p,"1" if kind=="FS" else "3",str(days*8*60*10)) for k,p,kind,days in edges]
    require(sorted(links)==sorted(expected),"MSPDI dependencies or lag changed")
    return dict(tasks=len(nodes),links=len(links),crews=len(resources),calendars=len(calendars))


def check_xer(data,programme,currency):
    rows=data.decode("cp1252").splitlines()
    require(rows and rows[-1]=="%E" and rows[0].split("\t")[-1]==currency,
            "Inconsistent XER header or currency")
    tables={}
    current=None
    columns=[]
    for line in rows[1:-1]:
        token,*values=line.split("\t")
        if token=="%T":
            require(len(values)==1 and values[0] not in tables,"Invalid XER table")
            current=values[0]
            tables[current]=[]
            columns=[]
        elif token=="%F":
            require(current and not columns,"Unexpected XER fields")
            columns=values
        else:
            require(token=="%R" and current and columns and len(columns)==len(values),
                    "Invalid XER record shape")
            tables[current].append(dict(zip(columns,values)))
    lookup,edges=_expected(programme)
    actual=tables.get("TASK",[])
    names={t["task_id"]:t["task_code"] for t in actual}
    require(len(actual)==len(names)==len(lookup) and set(names.values())==lookup.keys(),
            "XER activity identities changed")
    for record in actual:
        task=lookup[record["task_code"]]
        marker=task["duration"]==0
        require(record["task_type"]==("TT_Mile" if marker else "TT_Task"),"XER activity type changed")
        require(record["task_name"]==task["title"] and record["target_start_date"]==task["start"]+" 08:00"
                and record["target_end_date"]==task["end"]+(" 08:00" if marker else " 17:00"),"XER dates or names changed")
        require(int(record["target_drtn_hr_cnt"])==8*task["duration"],"XER shift count changed")
    expected=sorted((k,p,"PR_"+kind,str(days*8)) for k,p,kind,days in edges)
    links=tables.get("TASKPRED",[])
    require(all(t["task_id"] in names and t["pred_task_id"] in names for t in links),"Unknown XER activity")
    actual_links=sorted((names[t["task_id"]],names[t["pred_task_id"]],t["pred_type"],t["lag_hr_cnt"])
                        for t in links)
    require(actual_links==expected,"XER dependencies or lag changed")
    return dict(tasks=len(lookup),links=len(links))
