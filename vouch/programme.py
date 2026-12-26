"""Activity dependencies, calendar allocation and resource-constrained float."""
from collections import defaultdict
from datetime import date,timedelta
import heapq
import math
from .intake import Review

# This is a study sequence, never a site method or temporary stability check.
STAGES = [
 ('foundations','Pad preparation and concrete','pads_m3',[]),
 ('anchors','Anchor installation','bolts_each',['foundations']),
 ('floor','Floor concrete','slab_m3',['foundations','anchors']),
 ('plates','Base plates','plates_each',['floor']),
 ('frame','Portal erection','frame_kg',['plates','floor']),
 ('roof','Roof sheeting','roof_m2',['frame']),
 ('walls','Wall cladding','wall_m2',['frame']),
]
DAY=timedelta(days=1)


def ordered(tasks):
    index={t['id']:t for t in tasks}
    if len(tasks)!=len(index) or not tasks:
        raise Review('Empty or duplicate activities')
    pending={}
    outgoing=defaultdict(list)
    for uid,t in index.items():
        if len(t['after'])!=len(set(t['after'])) or set(t['after'])-index.keys():
            raise Review('Unknown or repeated predecessor for '+uid)
        starts=t.get('start_links',{})
        if not isinstance(starts,dict) or any(k not in index or type(v)!=int or not 1<=v<=365
                                               for k,v in starts.items()):
            raise Review('Use existing start predecessors with 1 to 365 site days of lag')
        dependencies=set(t['after'])|starts.keys()
        pending[uid]=len(dependencies)
        for prior in dependencies:
            outgoing[prior].append(uid)
    ready=[k for k,n in pending.items() if n==0]
    heapq.heapify(ready)
    result=[]
    while ready:
        uid=heapq.heappop(ready)
        result.append(index[uid])
        for child in outgoing[uid]:
            pending[child]-=1
            if pending[child]==0:
                heapq.heappush(ready,child)
    if len(result)!=len(tasks):
        raise Review('Activity cycle')
    return result


def calendar(settings):
    start=date.fromisoformat(settings['start'])
    days=set(settings['workdays'])
    if not days or not days<=set(range(7)):
        raise Review('Supply working weekdays 0 (Monday) to 6 (Sunday)')
    holidays=set(map(date.fromisoformat,settings.get('holidays',[])))
    exceptions={key:set(map(date.fromisoformat,dates))
                for key,dates in settings.get('crew_holidays',{}).items()}

    def valid(d,crew):
        return d.weekday() in days and d not in holidays and d not in exceptions.get(crew,())
    return start,valid


def schedule(tasks,settings):
    """Serial schedule generation with one capacity unit per named crew.

    Reverse pass retains resource order. Float is the number of allowable
    crew shifts in that particular order, not a claim of optimal sequencing.
    """
    start,valid=calendar(settings)
    index={}
    crew_last={}
    children=defaultdict(list)
    start_children=defaultdict(list)
    def shifts(d,n,crew,increment):
        result=[]
        if type(n) is not int or not 1<=n<=10000:
            raise Review('Duration must be 1 to 10000 shifts')
        while len(result)<n:
            if abs((d-start).days)>36500:
                raise Review('Calendar horizon exceeded')
            if valid(d,crew):
                result.append(d)
            d+=increment
        return result
    for t in ordered(tasks):
        uid,crew=t['id'],t['crew']
        if not isinstance(crew,str) or not crew.strip():
            raise Review('Missing crew for '+uid)
        prev=crew_last.get(crew)
        links=list(t['after'])
        if prev and prev not in links:
            links.append(prev)
        earliest=max([start]+[index[x]['end']+DAY for x in links])
        for prior,lag in t.get('start_links',{}).items():
            # The interval uses the site calendar. Crew availability still bounds the start itself.
            earliest=max(earliest,shifts(index[prior]['start']+DAY,lag,None,DAY)[-1])
            start_children[prior].append((uid,lag))
        dates=shifts(earliest,t['duration'],crew,DAY)
        index[uid]={**t,'links':links,'start':dates[0],'end':dates[-1],
                    'shifts':[d.isoformat() for d in dates]}
        crew_last[crew]=uid
        for x in links:
            children[x].append(uid)
    end=max(t['end'] for t in index.values())
    for uid,t in reversed(index.items()):
        latest=min([end]+[index[x]['latest_start']-DAY for x in children[uid]])
        late=shifts(latest,t['duration'],t['crew'],-DAY)[-1]
        for child,lag in start_children[uid]:
            limit=shifts(index[child]['latest_start']-DAY,lag,None,-DAY)[-1]
            late=min(late,shifts(limit,1,t['crew'],-DAY)[0])
        t['latest_start']=late
        slack=sum(valid(t['start']+i*DAY,t['crew']) for i in range((late-t['start']).days))
        t.update(float_days=slack,critical=slack==0)
    result=[]
    for t in index.values():
        result.append({k:v.isoformat() if isinstance(v,date) else v for k,v in t.items()})
    return result


def sequence(model,settings=None):
    tasks=[]
    groups={}
    for stage,title,metric,deps in STAGES:
        elements=[e for e in model['elements'] if metric in e['quantities']]
        if not elements:
            continue
        groups[stage]=[]
        zones=defaultdict(list)
        for e in elements:
            zone=e['parent'] if stage=='frame' else 'all'
            zones[zone].append(e)
        for zone,parts in sorted(zones.items()):
            uid=stage if zone=='all' else stage+'-'+zone
            after=[key for dep in deps for key in groups.get(dep,[])]
            qty=math.fsum(e['quantities'][metric] for e in parts)
            task=dict(id=uid,title=title,zone=zone,stage=stage,metric=metric,quantity=qty,
                      after=after,parts=[e['id'] for e in parts])
            if settings:
                resource=settings.get('resources',{}).get(stage,{})
                rate=resource.get('per_day')
                if type(rate) not in (float,int) or not math.isfinite(rate) or rate<=0:
                    raise Review('Missing positive daily productivity for '+stage)
                task.update(crew=resource.get('crew'),per_day=rate,duration=math.ceil(qty/rate))
            tasks.append(task)
            groups[stage].append(uid)
    if settings:
        tasks=schedule(tasks,settings)
    return {'tasks':tasks,'calendar':settings,'dated':bool(settings),
            'warning':'Study sequence only. Verify curing, access, staging, temporary stability and safe work methods separately.'}


def visible(programme,day):
    if not programme['dated']:
        raise Review('No calendar for date replay')
    when=date.fromisoformat(day)
    return [uid for t in programme['tasks'] if date.fromisoformat(t['end'])<=when for uid in t['parts']]


def project_calendar(data, *, stages=None):
    """Validate a complete, user-editable calendar before it enters the journal."""
    fields={'start','workdays','holidays','crew_holidays','resources','source'}
    if not isinstance(data,dict) or set(data)!=fields:
        raise Review('Supply all programme settings and their source')

    def label(value,field,limit):
        if not isinstance(value,str) or not value.strip() or not value.isprintable() or len(value)>limit:
            raise Review(f'Supply a {field} of up to {limit} characters')
        return value.strip()

    def day(value):
        try:
            parsed=date.fromisoformat(value)
        except (TypeError,ValueError):
            raise Review('Enter dates as YYYY-MM-DD') from None
        if not 1900<=parsed.year<=2200 or parsed.isoformat()!=value:
            raise Review('Use YYYY-MM-DD between 1900 and 2200')
        return value

    def dates(values):
        if not isinstance(values,list) or len(values)>366:
            raise Review('Use a list of up to 366 days off per calendar')
        ordered=sorted(day(v) for v in values)
        if len(set(ordered))!=len(ordered):
            raise Review('Remove repeated dates in each calendar')
        return ordered

    days=data['workdays']
    if (not isinstance(days,list) or not 1<=len(days)<=7 or
            any(type(d)!=int or not 0<=d<=6 for d in days) or len(set(days))!=len(days)):
        raise Review('Select one or more working weekdays without duplicates')
    resources=data['resources']
    if not isinstance(resources,dict) or set(resources)!=(set(stages) if stages is not None else {s[0] for s in STAGES}):
        raise Review('Set the crew and daily output for every activity group')
    crews={}
    result={}
    for stage,row in resources.items():
        if not isinstance(row,dict) or set(row)!={'crew','per_day'}:
            raise Review('Supply crew and daily output for '+stage)
        crew=label(row['crew'],'crew name',60)
        if crews.setdefault(crew.casefold(),crew)!=crew:
            raise Review('Use consistent capitalisation for the same crew')
        rate=row['per_day']
        if type(rate) not in (int,float) or not 0.000001<=rate<=1e9:
            raise Review('Enter a positive daily output between 0.000001 and 1 billion for '+stage)
        result[stage]=dict(crew=crew,per_day=rate)
    exceptions=data['crew_holidays']
    if not isinstance(exceptions,dict) or set(exceptions)-set(crews.values()):
        raise Review('Assign days off only to named crews on this programme')
    return dict(start=day(data['start']),workdays=sorted(days),holidays=dates(data['holidays']),
                crew_holidays={k:dates(v) for k,v in exceptions.items()},
                resources=result,source=label(data['source'],'programme source',120))
