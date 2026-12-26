"""Draft file exchanges. Dates are study dates, never an issue record."""
from datetime import date,timedelta
from xml.etree.ElementTree import Element,SubElement,tostring
from .intake import Review


def day_stamp(value,finish=False):
    return value+('T17:00:00' if finish else 'T08:00:00')


def _exchange_tasks(programme):
    # Some receiving tools permit only one link between the same pair of tasks.
    # Put cycle lags through a zero-duration start marker, preserving all finish links.
    tasks = programme['tasks']
    starts = {key for t in tasks for key in t.get('start_links',{})}
    if not starts:
        return tasks
    result = []
    for t in tasks:
        links = {k+'.start':lag for k,lag in t.get('start_links',{}).items()}
        result.append(dict(t,start_links=links))
        if t['id'] in starts:
            result.append(dict(id=t['id']+'.start',title='Floor cycle start',crew=None,duration=0,
                               start=t['start'],end=t['start'],critical=t['critical'],links=[],
                               start_links={t['id']:0}))
    return result


def project_xml(programme):
    """MSPDI subset with dated 8-hour day calendars and finish or start predecessors."""
    if not programme['dated']:
        raise Review('Schedule requires a calendar')
    tasks=_exchange_tasks(programme)
    cal=programme['calendar']
    doc=Element('Project',xmlns='http://schemas.microsoft.com/project')
    def prop(parent,**values):
        for k,v in values.items():
            SubElement(parent,k).text=str(v)
    prop(doc,SaveVersion=14,Name='Vouch review',ScheduleFromStart=1,
         StartDate=day_stamp(min(t['start'] for t in tasks)),
         FinishDate=day_stamp(max(t['end'] for t in tasks),True),
         CalendarUID=1,DefaultStartTime='08:00:00',DefaultFinishTime='17:00:00',
         MinutesPerDay=480,MinutesPerWeek=480*len(cal['workdays']))
    crew_ids={crew:i+2 for i,crew in enumerate(sorted(set(t['crew'] for t in tasks if t['crew'])))}
    calendars=SubElement(doc,'Calendars')
    for crew,cid in [(None,1),*crew_ids.items()]:
        calendar=SubElement(calendars,'Calendar')
        prop(calendar,UID=cid,Name=crew or 'Project',IsBaseCalendar=1,BaseCalendarUID=-1)
        week=SubElement(calendar,'WeekDays')
        for n in range(7):
            entry=SubElement(week,'WeekDay')
            working=(n+6)%7 in cal['workdays']
            prop(entry,DayType=n+1,DayWorking=int(working))
            if working:
                times=SubElement(entry,'WorkingTimes')
                for start,end in [('08:00:00','12:00:00'),('13:00:00','17:00:00')]:
                    prop(SubElement(times,'WorkingTime'),FromTime=start,ToTime=end)
        off=set(cal.get('holidays',[]))|set(cal.get('crew_holidays',{}).get(crew,[]))
        if off:
            exceptions=SubElement(calendar,'Exceptions')
            for d in sorted(off):
                entry=SubElement(exceptions,'Exception')
                prop(entry,EnteredByOccurrences=0)
                prop(SubElement(entry,'TimePeriod'),FromDate=d+'T00:00:00',ToDate=d+'T23:59:00')
                prop(entry,Occurrences=1,Name='Unavailable',Type=1,DayWorking=0)
    ids={t['id']:i for i,t in enumerate(tasks,1)}
    block=SubElement(doc,'Tasks')
    for t in tasks:
        task=SubElement(block,'Task')
        n=ids[t['id']]
        prop(task,UID=n,ID=n,Name=t['id']+' / '+t['title'],Type=1,IsNull=0,
             WBS=n,OutlineNumber=n,OutlineLevel=1,Start=day_stamp(t['start']),
             Finish=day_stamp(t['end'],bool(t['duration'])),Duration=f'PT{8*t["duration"]}H0M0S',
             DurationFormat=7,Critical=int(t['critical']),CalendarUID=crew_ids[t['crew']] if t['crew'] else 1)
        if not t['duration']:
            prop(task,Milestone=1)
        for predecessor in t['links']:
            prop(SubElement(task,'PredecessorLink'),PredecessorUID=ids[predecessor],
                 Type=1,CrossProject=0,LinkLag=0,LagFormat=7)
        for predecessor,lag in t.get('start_links',{}).items():
            prop(SubElement(task,'PredecessorLink'),PredecessorUID=ids[predecessor],
                 Type=3,CrossProject=0,LinkLag=lag*4800,LagFormat=7)
    resources=SubElement(doc,'Resources')
    for name,n in crew_ids.items():
        prop(SubElement(resources,'Resource'),UID=n,ID=n,Name=name,Type=1,MaxUnits=1,CalendarUID=n)
    assignments=SubElement(doc,'Assignments')
    for t in tasks:
        if not t['crew']:
            continue
        n=ids[t['id']]
        prop(SubElement(assignments,'Assignment'),UID=n,TaskUID=n,ResourceUID=crew_ids[t['crew']],Units=1)
    return tostring(doc,encoding='utf-8',xml_declaration=True)


def xer(programme):
    """P6 task exchange subset. Calendar exceptions stay in the JSON and MSPDI exports."""
    if not programme['dated']:
        raise Review('Schedule requires a calendar')
    tasks=_exchange_tasks(programme)
    out=[]
    def line(*fields):
        values=list(map(str,fields))
        if any(set('\t\r\n') & set(v) for v in values):
            raise Review('Schedule values must be single-line')
        out.append('\t'.join(values))
    def table(name,cols):
        line('%T',name)
        line('%F',*cols.split())
    start=min(t['start'] for t in tasks)+' 08:00'
    end=max(t['end'] for t in tasks)+' 17:00'
    line('ERMHDR','20.12',start[:10],'Project','Vouch','Vouch','dbxDatabaseNoName','Project Management','NZD')
    table('PROJECT','proj_id proj_short_name proj_name plan_start_date plan_end_date last_recalc_date')
    line('%R',1,'VOUCH','Vouch review',start,end,start)
    table('PROJWBS','wbs_id proj_id seq_num proj_node_flag wbs_short_name wbs_name status_code')
    line('%R',1,1,1,'Y','VOUCH','Vouch review','WS_Open')
    table('TASK','task_id proj_id wbs_id task_code task_name task_type status_code duration_type '
          'target_drtn_hr_cnt remain_drtn_hr_cnt target_start_date target_end_date early_start_date early_end_date')
    ids={t['id']:i for i,t in enumerate(tasks,1)}
    for t in tasks:
        a,b=t['start']+' 08:00',t['end']+(' 17:00' if t['duration'] else ' 08:00')
        line('%R',ids[t['id']],1,1,t['id'],t['title'],'TT_Task' if t['duration'] else 'TT_Mile','TK_NotStart','DT_FixedDrtn',
             t['duration']*8,t['duration']*8,a,b,a,b)
    table('TASKPRED','task_pred_id task_id pred_task_id proj_id pred_proj_id pred_type lag_hr_cnt')
    n=0
    for t in tasks:
        for link in t['links']:
            n+=1
            line('%R',n,ids[t['id']],ids[link],1,1,'PR_FS',0)
        for link,lag in t.get('start_links',{}).items():
            n+=1
            line('%R',n,ids[t['id']],ids[link],1,1,'PR_SS',lag*8)
    line('%E')
    return ('\r\n'.join(out)+'\r\n').encode('cp1252')
