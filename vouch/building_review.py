"""Internal checks of a specific saved design. No authorisation to issue work."""
from contextlib import closing
from ._stock_common import _keys
from .building_views import surface_mark
from .building_log import _events, _log_db
from .civil_geometry import count, label, require
from .reports import report_files

ACTIONS = {
    'submit':'Submit for review',
    'question':'Raise a question',
    'resolve':'Resolve a question',
    'return':'Request changes',
    'accept':'Accept for internal study',
    'reopen':'Reopen review',
}
TRANSITIONS = {
    'Draft': {'submit':'In review'},
    'In review': {'question':'In review','resolve':'In review','return':'Changes requested',
                  'accept':'Accepted for study'},
    'Changes requested': {'question':'Changes requested','resolve':'Changes requested','submit':'In review'},
    'Accepted for study': {'reopen':'Changes requested'},
}
WARNING = ('Draft for internal discussion only. Scope covers this model revision. '
           'No technical approval, verified identity, signature or authority to issue. '
           'Check prior revisions, engineering, quantities and programme separately.')


def _status(history):
    status = 'Draft'
    pending = {}
    submitter = None
    for event in history:
        action = event['action']
        status = TRANSITIONS[status][action]
        if action=='question':
            pending[event['seq']] = event
        elif action=='resolve':
            del pending[event['question']]
        elif action=='submit':
            submitter = event['author']
            for issue in event.get('inherited',[]):
                pending[issue['ref']] = issue
    return status,pending,submitter


def _decision(state,history,data):
    _keys(data,'seq','author','source','action','part','question')
    status,pending,submitter = _status(history)
    action = label(data['action'],'Action',30)
    require(action in TRANSITIONS[status],'Choose an available review action')
    part = data['part']
    ref = data['question']
    if action=='question':
        require(part is None or isinstance(part,str) and part in state['parts'],'Choose a model part')
    else:
        require(part is None,'Attach a part only when raising a question')
    if action=='resolve':
        require(type(ref) in (int,str) and ref in pending,'Select an open question')
        if type(ref) is int:
            part = pending[ref]['part']
    else:
        require(ref is None,'Select a question only for a resolution')
    if action=='accept':
        require(not pending,'Resolve all questions before accepting this revision')
        author = label(data['author'],'Reviewer',80)
        require(' '.join(author.split()).casefold()!=' '.join(submitter.split()).casefold(),
                'Enter a reviewer other than the submitter')
    return dict(action=action,part=part,question=ref,
                sources=state['parts'][part]['sources'] if part else [])


def _previous(folder,pack,rev):
    # Older models are read-only. An unreviewed intermediate revision must not erase questions.
    with closing(_log_db(folder,pack)) as db:
        prior = db.execute("SELECT max(rev) FROM building_log WHERE stream='review' AND rev<?",
                           (rev,)).fetchone()[0]
    if not prior:
        return []
    _,_,history = _events(folder,pack,prior,'review',None,_decision)
    status,pending,_ = _status(history)
    if status=='Changes requested':
        request = next(e for e in reversed(history) if e['action'] in ('return','reopen'))
        pending[request['seq']] = request
    return [dict(ref=f"R{e['rev']}.{e['seq']}",**{k:e[k] for k in
                 ('author','source','part','sources','rev','seq','model')}) for e in pending.values()]


def review(folder,pack,rev,data=None,through=None):
    def validate(state,history,entry):
        fields = _decision(state,history,{k:v for k,v in entry.items() if k!='mark'})
        if entry.get('mark') is not None:
            require(fields['action']=='question' and fields['part'],'Attach a mark to a part question')
            fields['mark'] = surface_mark(folder,pack,rev,fields['part'],entry['mark'])
        if not history and rev>1:
            fields['inherited'] = _previous(folder,pack,rev)
        return fields
    state,_,history = _events(folder,pack,rev,'review',data,validate)
    if through is not None:
        history = history[:count(through,'Decision number',1,len(history))]
    status,pending,submitter = _status(history)
    available = {k:ACTIONS[k] for k in TRANSITIONS[status]
                 if (k!='resolve' or pending) and (k!='accept' or not pending)}
    inherited = history[0].get('inherited',[]) if history else _previous(folder,pack,rev)
    return dict(inherited=inherited,pack=pack['id'],title=pack['title'],rev=rev,model=state['model_hash'],history=history,
                status=status,actions=available,pending=list(pending),submitter=submitter,warning=WARNING)


def files(record):
    history = record['history']
    sections = [('Scope and status',[
        record['warning'],record['title'],f"Building R{record['rev']} / record {len(history)} / {record['status']}",
        'Open questions: '+(', '.join('#'+str(n) for n in record['pending']) or 'None'),
        'Model: '+record['model'],'Pack: '+record['pack']])]
    for e in history:
        lines = [e['created']+' / '+e['author']]
        for issue in e.get('inherited',[]):
            lines.append(f"From {issue['ref']} / {issue['author']} / {issue['part'] or 'Whole model'}")
            lines.append(issue['source'])
            lines.extend('Prior source mark '+s for s in issue['sources'])
        if e['question']:
            lines.append('Response to #'+str(e['question']))
        if e['part']:
            lines.append('Part '+e['part'])
            lines.extend('Source mark '+s for s in e['sources'])
        if e.get('mark'):
            lines.append('Marked point X, Y, Z (m): '+', '.join(f'{v:.4f}' for v in e['mark']['point']))
            lines.append('GLB triangle '+str(e['mark']['face'])+' / camera in review JSON')
        lines.append(e['source'])
        sections.append((f"#{e['seq']}   /   {ACTIONS[e['action']]}",lines))
    return report_files(sections,title='Design review record - DRAFT')
