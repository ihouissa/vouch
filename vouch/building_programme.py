"""Revision-specific work plans for measured buildings. They are not construction instructions."""
from contextlib import closing
from datetime import date
from io import StringIO
from math import ceil, fsum, isclose
import csv

from ._ifc_civil import csv_label
from ._stock_common import _keys
from .building_files import _connect, _check, _read, download
from .civil_geometry import count, require
from .intake import Review
from .programme import project_calendar, schedule
from .project import digest, encode
from .schedule_checks import check_project_xml, check_xer
from .schedule_files import project_xml, xer


# Illustrative outputs only, with one crew per activity and one task per storey and trade.
GROUPS = {
    'slab': ('Floor slab','slab_m3','Concrete',20),
    'walls': ('Perimeter walls','wall_m2','Envelope',40),
    'roof': ('Flat roof','roof_m2','Roofing',60),
    'partition': ('Internal partitions','wall_m2','Interiors',35),
    'door': ('Doors','door_each','Joinery',4),
    'window': ('Windows','window_each','Joinery',4),
    'stair': ('Solid stairs','stair_m3','Concrete',5),
    'ramp': ('Solid ramps','ramp_m3','Concrete',10),
    'ceiling': ('Room ceilings','ceiling_m2','Interiors',30),
}


def example():
    return dict(start='2027-02-15',workdays=[0,1,2,3,4],holidays=[],crew_holidays={},
                resources={stage:dict(crew=s[2],per_day=s[3]) for stage,s in GROUPS.items()},
                source='Illustrative office sequence and outputs. Verify before use.')


def _shifts(quantity,output):
    ratio = quantity/output
    # Roundoff on an exact shift must not add a day.
    return max(1,round(ratio) if isclose(ratio,round(ratio),rel_tol=0,abs_tol=1e-10) else ceil(ratio))


def activities(study,cal):
    """Build structural levels in order, then finish spaces after the shell is complete."""
    model = study['model']
    levels = sorted(model['storeys'],key=lambda s:(s['elevation_m'],s['id']))
    perimeter = {run['id'] for row in study['rows'] for run in row['runs']}
    internal = {run['id'] for row in study['rows'] for room in row.get('partitions',[]) for run in room['runs']}
    require(not perimeter & internal,'Wall assigned to both shell and fit-out')
    parts = {}
    seen = set()
    for e in model['elements']:
        kind = e['type']
        if kind=='space':
            continue
        require(e['id'] not in seen,'Repeated physical product')
        seen.add(e['id'])
        if kind=='wall':
            require(e['id'] in perimeter or e['id'] in internal,'Unassigned wall')
            kind = 'walls' if e['id'] in perimeter else 'partition'
        require(kind in GROUPS,'No programme rule for '+kind)
        parts.setdefault((e['storey'],kind),[]).append(e)

    tasks = []
    def add(level,stage,after):
        zone = level['id']
        elements = parts.pop((zone,stage),[])
        if not elements:
            return after
        title,metric,*_ = GROUPS[stage]
        resource = cal['resources'][stage]
        qty = len(elements) if metric.endswith('each') else fsum(e['quantities'][metric] for e in elements)
        output = resource['per_day']
        key = zone+'-'+stage
        tasks.append(dict(id=key,title=title,zone=zone,level=level['name'],stage=stage,
                          metric=metric,quantity=qty,parts=[e['id'] for e in elements],after=after,
                          crew=resource['crew'],per_day=output,duration=_shifts(qty,output)))
        return [key]

    shell = []
    for level in levels:
        for stage in ('slab','stair','ramp','walls','roof'):
            shell = add(level,stage,shell)
    for level in levels:
        fitout = add(level,'partition',shell)
        add(level,'door',fitout)
        add(level,'window',fitout)
        add(level,'ceiling',fitout)
    require(not parts,'Unassigned physical products')
    return tasks


def _zone_calendar(calendar,zones):
    require(isinstance(zones,list) and len(zones)<=200,'Use up to 200 split activities')
    # Saved calendars from before flights have no productivity entries for them.
    if isinstance(calendar,dict) and isinstance(calendar.get('resources'),dict):
        saved = calendar['resources']
        if set(saved)==set(GROUPS)-{'stair','ramp'}:
            calendar = dict(calendar,resources={**example()['resources'],**saved})
    resources = {}
    for i,z in enumerate(zones):
        _keys(z,'task','parts','crew','per_day','order')
        require(isinstance(z['task'],str) and z['order'] in ('parallel','A-B','B-A'),
                'Choose a task and zone order')
        resources[f'zone{i}'] = dict(crew=z['crew'],per_day=z['per_day'])
    if not resources:
        return project_calendar(calendar,stages=GROUPS)
    require(isinstance(calendar,dict) and isinstance(calendar.get('resources'),dict)
            and set(calendar['resources'])==set(GROUPS),'Supply all original trade crews')
    combined = {**calendar['resources'],**resources}
    cal = project_calendar(dict(calendar,resources=combined),stages=combined)
    for key in resources:
        cal['resources'].pop(key)
    return cal


def _split(study,tasks,zones):
    """Each dependency on a split activity waits for all of its products in both zones."""
    splits = {z['task']:z for z in zones}
    require(len(splits)==len(zones) and splits.keys()<={t['id'] for t in tasks},
            'Select each existing activity at most once')
    products = {p['id']:p for p in study['model']['elements']}
    result = []
    for task in tasks:
        key = task['id']
        deps = [item for dep in task['after'] for item in ([dep,dep+'.B'] if dep in splits else [dep])]
        if key not in splits:
            result.append(dict(task,after=deps))
            continue
        z = splits[key]
        ids = z['parts']
        require(isinstance(ids,list) and all(isinstance(k,str) for k in ids)
                and len(set(ids))==len(ids) and 0<len(ids)<len(task['parts'])
                and set(ids)<=set(task['parts']),'Choose distinct products and leave work in both zones')
        chosen = set(ids)
        for zone in ('A','B'):
            parts = [p for p in task['parts'] if (p in chosen)==(zone=='B')]
            metric = task['metric']
            qty = len(parts) if metric.endswith('_each') else fsum(products[p]['quantities'][metric] for p in parts)
            resource = task if zone=='A' else z
            wait = []
            if z['order']=='A-B' and zone=='B':
                wait = [key]
            elif z['order']=='B-A' and zone=='A':
                wait = [key+'.B']
            result.append(dict(task,id=key if zone=='A' else key+'.B',group=key,
                               title=task['title']+' / Zone '+zone,after=deps+wait,
                               parts=parts,quantity=qty,crew=resource['crew'].strip(),per_day=resource['per_day'],
                               duration=_shifts(qty,resource['per_day'])))
    return result


def calculate(study,calendar,links,zones=None,cycle=0):
    zones = [] if zones is None else zones
    cal = _zone_calendar(calendar,zones)
    tasks = activities(study,cal)
    index = {t['id']:t for t in tasks}
    require(isinstance(links,list) and len(links)<=500,'Use up to 500 additional predecessors')
    for link in links:
        _keys(link,'before','after')
        a,b = link['before'],link['after']
        require(all(isinstance(k,str) and k in index for k in (a,b)),'Choose existing activities')
        index[b]['after'] = [*index[b]['after'],a]
    if zones:
        tasks = _split(study,tasks,zones)
    if count(cycle,'Floor cycle',0,365):
        # Preserve the original elevation order, regardless of the order on screen.
        slabs = {}
        for task in tasks:
            if task['stage']=='slab':
                slabs.setdefault(task['zone'],[]).append(task)
        previous = []
        for current_floor in slabs.values():
            if previous:
                for task in current_floor:
                    task['start_links'] = {t['id']:cycle for t in previous}
            previous = current_floor
    require(sum(t['duration'] for t in tasks)<=50000,'Use up to 50,000 total crew shifts')
    dated = schedule(tasks,cal)
    return dict(pack=study['pack'],rev=study['rev'],dated=True,calendar=cal,extra=links,zones=zones,cycle=cycle,tasks=dated,
                start=min(t['start'] for t in dated),end=max(t['end'] for t in dated),
                warning='Study only. Floors ascend by elevation, then fit-out follows the shell. '
                        'Check curing, access, temporary stability, groundworks and omitted trades separately.')


def _db(folder,pack):
    db = _connect(folder,pack)
    db.execute('''CREATE TABLE IF NOT EXISTS programmes(
        rev INTEGER, version INTEGER, body TEXT, checksum TEXT, PRIMARY KEY(rev,version))''')
    return db


def _load(db,pack,rev,version=None):
    row = db.execute('''SELECT body,checksum,version FROM programmes
        WHERE rev=? AND (? IS NULL OR version=?) ORDER BY version DESC LIMIT 1''',(rev,version,version)).fetchone()
    if not row:
        require(version is None,'Unknown saved programme')
        return None
    plan = _read(row[:2])
    require(plan['pack']==pack['id'] and plan['rev']==rev and plan['version']==row[2],'Programme revision mismatch')
    return plan


def _study(folder,pack,rev):
    import json
    study = json.loads(download(folder,pack,rev,'study.json'))
    require(study['pack']==pack['id'] and study['rev']==rev,'Programme source mismatch')
    return study


def _compare(plan,previous):
    if not previous:
        return None
    return dict(rev=previous['rev'],version=previous['version'],end=previous['end'],
                calendar_days=(date.fromisoformat(plan['end'])-date.fromisoformat(previous['end'])).days)


def current(folder,pack,rev,version=None):
    with closing(_db(folder,pack)) as db:
        saved = _load(db,pack,rev,version)
        if saved:
            return saved
        prior = db.execute('SELECT max(rev) FROM programmes WHERE rev<?',(rev,)).fetchone()[0]
        previous = _load(db,pack,prior) if prior else None
    study = _study(folder,pack,rev)
    # Only productivity and calendar settings carry over. Extra links refer to particular tasks.
    inherited = previous is not None
    try:
        calendar = previous['calendar'] if previous else example()
        crews = {r['crew'] for r in calendar['resources'].values()}
        holidays = {k:v for k,v in calendar['crew_holidays'].items() if k in crews}
        plan = calculate(study,dict(calendar,crew_holidays=holidays),[],cycle=previous.get('cycle',0) if previous else 0)
    except Review:
        if not previous:
            raise
        plan = calculate(study,example(),[])
        inherited = False
    return dict(plan,version=0,inherited=inherited,comparison=_compare(plan,previous))


def change(folder,pack,data):
    _keys(data,'rev','version','calendar','extra','checksum',*(key for key in ('zones','cycle') if key in data))
    rev = count(data['rev'],'Revision',1,1000000)
    version = count(data['version'],'Programme version',0,999999)
    with closing(_db(folder,pack)) as db, db:
        _check(db,rev)
        prior = current(folder,pack,rev)
        if prior['version']!=version:
            raise Review('Stale revision. Reload the building programme.')
        zones = data.get('zones',prior.get('zones',[]))
        require(isinstance(zones,list),'Supply a list of work zones')
        plan = calculate(_study(folder,pack,rev),data['calendar'],data['extra'],zones,
                         data.get('cycle',prior.get('cycle',0)))
        comparison = prior
        if not version and prior['comparison']:
            ref = prior['comparison']
            comparison = _load(db,pack,ref['rev'],ref['version'])
        plan.update(version=version+1,comparison=_compare(plan,comparison))
        checksum = digest(plan)
        if data['checksum'] is None:
            return dict(plan,checksum=checksum)
        require(data['checksum']==checksum,'Programme changed. Preview again.')
        db.execute('BEGIN IMMEDIATE')
        _check(db,rev)
        latest = _load(db,pack,rev)
        if (latest['version'] if latest else 0)!=version:
            raise Review('Stale revision. Reload the building programme.')
        _insert(db,plan)
        return plan


def _insert(db,plan):
    db.execute('INSERT INTO programmes VALUES(?,?,?,?)',(plan['rev'],plan['version'],encode(plan),digest(plan)))


def export(plan,name):
    if name=='project.xml':
        body = project_xml(plan)
        check_project_xml(body,plan)
        return body,'application/xml'
    if name=='activities.xer':
        body = xer(plan)
        check_xer(body,plan,'NZD')
        return body,'application/octet-stream'
    if name=='programme.json':
        return encode(plan).encode(),'application/octet-stream'
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(['Pack','Revision','Programme','Activity','Level','Trade','Quantity','Metric',
                     'Crew','Daily output','Start','Finish','Shifts','Float','Links','Parts','Basis','Scope','Start links (site days)'])
    for t in plan['tasks']:
        writer.writerow([plan['pack'],plan['rev'],plan['version'],t['id'],csv_label(t['level']),t['title'],
                         round(t['quantity'],9),t['metric'],csv_label(t['crew']),t['per_day'],t['start'],
                         t['end'],t['duration'],t['float_days'],', '.join(t['links']),', '.join(t['parts']),
                         csv_label(plan['calendar']['source']),plan['warning'],
                         ', '.join(f'{k} +{v}' for k,v in t.get('start_links',{}).items())])
    return out.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8'
