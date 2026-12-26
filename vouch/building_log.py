"""Revision-bound notes and reported completions. Names are supplied by the local reviewer."""
from contextlib import closing
from datetime import date, datetime, timezone
from io import StringIO
from math import fsum
import csv

from ._ifc_civil import csv_label
from ._stock_common import _keys
from .building_files import _check, _read, download
from .building_programme import _db, _load
from .civil_geometry import count, require, label, sequence
from .project import digest, encode


def _date(value):
    require(isinstance(value,str),'Supply a date')
    day = date.fromisoformat(value)
    require(day.isoformat()==value and 1900<=day.year<=2300,'Use YYYY-MM-DD between 1900 and 2300')
    return value


def _log_db(folder,pack):
    db = _db(folder,pack)
    db.execute('''CREATE TABLE IF NOT EXISTS building_log(
        rev INTEGER, stream TEXT, seq INTEGER, body TEXT, checksum TEXT,
        PRIMARY KEY(rev,stream,seq))''')
    return db


def _events(folder,pack,rev,stream,data,validate,version=None):
    state = download(folder,pack,rev,'state')
    with closing(_log_db(folder,pack)) as db, db:
        db.execute('BEGIN IMMEDIATE' if data is not None else 'BEGIN')
        plan = _load(db,pack,rev,version) if version else None
        history = []
        previous = None
        for seq,body,checksum in db.execute(
                'SELECT seq,body,checksum FROM building_log WHERE rev=? AND stream=? ORDER BY seq',(rev,stream)):
            event = _read((body,checksum))
            require(seq==len(history)+1 and seq==event['seq'] and event['previous']==previous and
                    event['model']==state['model_hash'] and event['pack']==pack['id'] and
                    event['rev']==rev and event['stream']==stream,'Record history mismatch')
            history.append(event)
            previous = checksum
        if data is not None:
            _check(db,rev)
            if version:
                require(_load(db,pack,rev)['version']==version,'Stale revision. Reload the programme.')
            seq = count(data.get('seq'),'Record number',0,9999)
            require(seq==len(history),'Stale revision. Reload the record before adding an entry.')
            fields = validate(state,history,data)
            event = _append(db,state,pack,rev,stream,seq,previous,data,fields)
            history.append(event)
    return state,plan,history


def _append(db,state,pack,rev,stream,seq,previous,data,fields):
    event = dict(seq=seq+1,rev=rev,pack=pack['id'],model=state['model_hash'],stream=stream,
                 previous=previous,created=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                 author=label(data['author'],'Reviewer',80),source=label(data['source'],'Note',500),
                 **fields)
    db.execute('INSERT INTO building_log VALUES(?,?,?,?,?)',
               (rev,stream,seq+1,encode(event),digest(event)))
    return event


def _reported(history):
    latest = {}
    for item in history:
        for part in item['parts']:
            latest[part] = item
    return latest


def _completion(state,history,data):
    _keys(data,'seq','author','source','parts','completed')
    parts = sequence(data['parts'],'Completed parts',1,200)
    require(all(isinstance(k,str) and k in state['parts'] and state['parts'][k]['type']!='space'
                for k in parts),'Select physical products from this revision')
    require(len(set(parts))==len(parts),'Remove duplicate parts')
    when = data['completed']
    if when is not None:
        _date(when)
    latest = _reported(history)
    require(all(latest.get(k,{}).get('completed')!=when for k in parts),
            'Each selected product needs a change of completion date or status')
    return dict(parts=parts,completed=when)


def progress(folder,pack,rev,version,as_of=None,data=None,through=None):
    if as_of is not None:
        _date(as_of)
    state,plan,history = _events(folder,pack,rev,'progress',data,_completion,version)
    if through is not None:
        history = history[:count(through,'Progress record',0,len(history))]
    latest = _reported(history)
    when = as_of or plan['end']
    rows = []
    for task in plan['tasks']:
        metric = task['metric']
        parts = []
        for key in task['parts']:
            info = state['parts'][key]
            actual = latest.get(key,{}).get('completed')
            qty = 1 if metric.endswith('_each') else info['quantities'][metric]
            parts.append(dict(id=key,quantity=qty,completed=actual,record=latest.get(key,{}).get('seq'),
                              reported=bool(actual and actual<=when)))
        due = task['end']<=when
        total = fsum(p['quantity'] for p in parts if p['reported'])
        planned = task['quantity'] if due else 0
        finished = all(p['reported'] for p in parts)
        actual = max(p['completed'] for p in parts) if finished else None
        delay = (date.fromisoformat(actual)-date.fromisoformat(task['end'])).days if actual else None
        rows.append(dict(id=task['id'],level=task['level'],title=task['title'],parts=parts,metric=metric,
                         quantity=task['quantity'],planned=planned,reported=total,end=task['end'],
                         due=due,finished=finished,completed=actual,delay=delay))
    return dict(pack=pack['id'],rev=rev,version=version,as_of=when,rows=rows,history=history,
                warning='Reported whole products only. Dates are user entries. Missing records do not establish delay. '
                        'Corrections replace earlier entries in all date views for this building revision.')


def progress_workbook(folder,pack,report,scope):
    from .building_programme import _study
    from .quantities import progress_schedule
    rev = report['rev']
    return progress_schedule(_study(folder,pack,rev),report,download(folder,pack,rev,'quantities.xlsx'),scope)


def progress_csv(report):
    out = StringIO()
    target = csv.writer(out)
    target.writerow(['Pack','Revision','Programme','As of','Activity','Level','Part','Quantity','Metric',
                     'Due','Planned quantity','Reported quantity','Reported finish','Record','Author','Source','Scope','Through record'])
    for row in report['rows']:
        for p in row['parts']:
            note = report['history'][p['record']-1] if p['record'] else {}
            qty = round(p['quantity'],9)
            target.writerow([report['pack'],report['rev'],report['version'],report['as_of'],row['id'],
                             csv_label(row['level']),p['id'],qty,row['metric'],row['end'],
                             qty if row['due'] else 0,qty if p['reported'] else 0,p['completed'],p['record'],
                             csv_label(note.get('author','')),csv_label(note.get('source','')),report['warning'],len(report['history'])])
    return out.getvalue().encode('utf-8-sig')
