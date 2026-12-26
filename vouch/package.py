"""Assemble an immutable, review-only package from a single snapshot."""
import json
import os
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from .changes import difference
from .project import encode,digest
from .intake import Review
from .drawings import drawing_files
from .estimate import estimate
from .basis import basis
from .rates import rate_csv
from .programme import sequence
from .reports import report_sections,report_files,tabular_files,tables
from .schedule_files import project_xml,xer
from .exchange import exchange_files
from .playback import playback


def compare(old,new,config,prior_config=None):
    diff=difference(old,new)
    lines=[]
    if not old or not new:
        return diff,lines
    for param,(a,b) in diff['parameters'].items():
        lines.append(f'{param} changed from {a} to {b} (SI or degrees).')
    for k in ('added','removed','changed'):
        lines.append(f'{len(diff[k])} elements {k}.')
    for k,v in sorted(diff['quantities'].items()):
        lines.append(f'{k} difference {v:+.7g}.')
    for k,v in sorted(diff['analysis'].items()):
        lines.append(f'Portal {k} difference {v:+.7g}.')
    before,after=estimate(old,prior_config or config),estimate(new,config)
    if prior_config and (before['basis']!=after['basis'] or prior_config.get('rates')!=config.get('rates')):
        diff['price_change']=True
        lines.append('Rate basis changed from '+str(before['basis'])+' to '+str(after['basis'])+'.')
    if before['total'] is not None and after['total'] is not None:
        diff['cost']=round(after['total']-before['total'],2)
        lines.append(f"Measured cost change {after['currency']} {diff['cost']:+.2f}.")
        prior={r['metric']:r['cost'] for r in before['rows']}
        current={r['metric']:r['cost'] for r in after['rows']}
        diff['cost_items']={k:round(current.get(k,0)-prior.get(k,0),2) for k in sorted(prior.keys()|current.keys())}
    if config.get('programme'):
        previous=(prior_config or {}).get('programme') or config['programme']
        def tasks(m,settings):
            return {t['id']:t for t in sequence(m,settings)['tasks']}
        a,b=tasks(old,previous),tasks(new,config['programme'])
        if previous!=config['programme']:
            diff['programme_change']=True
            lines.append('Programme settings changed. Compare the calendar and daily outputs.')
        def finish(table):
            return max(date.fromisoformat(t['end']) for t in table.values())
        diff['calendar_days']=(finish(b)-finish(a)).days
        diff['activities']={k:[a[k]['end'] if k in a else None,b[k]['end'] if k in b else None]
                            for k in sorted(a.keys()|b.keys()) if a.get(k)!=b.get(k)}
        lines.append(f"Completion changed from {finish(a)} to {finish(b)} ({diff['calendar_days']:+d} calendar days).")
    return diff,lines


def package_files(state,config,previous=None,formats=None,prior_config=None):
    model=state['model']
    if not model:
        raise Review('Resolve intake issues before export')
    bill=estimate(model,config)
    programme=sequence(model,config.get('programme'))
    changes,lines=compare(previous,model,config,prior_config)
    if state['rev'] and previous is None:
        lines.append('The preceding revision had no resolved model. Check the source decisions.')
    files={}
    if state.get('tender_pack'):
        files['tender-origin.json']=encode(state['tender_pack']).encode()
    if state.get('citations'):
        files['tender-decisions.json']=encode(state['citations']).encode()
    if state.get('price_book'):
        files['rates.csv']=rate_csv(config).encode()
    for name,value in {'model':model,'analysis':model['analysis'],'intake':state['intake'],
                       'study':config,'changes':changes,'bill':bill,'programme':programme,
                       'edits':state['edits']}.items():
        files[name+'.json']=encode(value).encode()
    files['assembly.gif']=playback(model,programme)
    files.update(tabular_files(tables(state,bill,programme)))
    files.update(report_files(report_sections(state,bill,programme,lines)))
    files.update(drawing_files(model,state['rev']))
    files.update(exchange_files(model) if formats is None else exchange_files(model,formats))
    if programme['dated']:
        files['project.xml']=project_xml(programme)
        files['activities.xer']=xer(programme)
    return files


def verify(directory):
    path=Path(directory)
    manifest=json.loads((path/'manifest.json').read_text())
    names={p.name for p in path.iterdir()}-{'manifest.json'}
    if names!=set(manifest['files']):
        raise Review('Missing or unexpected files')
    for name in names:
        item=path/name
        if item.is_symlink() or not item.is_file() or sha256(item.read_bytes()).hexdigest()!=manifest['files'][name]:
            raise Review('Invalid output hash for '+name)
    if digest(json.loads((path/'model.json').read_text()))!=manifest['model_hash']:
        raise Review('Model hash mismatch')
    return manifest


def export(project,rev,directory,config=None,formats=None):
    config=config or {}
    dest=Path(directory)
    if dest.exists():
        raise Review('Use a new output folder for each package')
    state=project.read(rev)
    previous=project.read(rev-1) if rev else None
    prior_config=basis(previous,config)
    config=basis(state,config)
    files=package_files(state,config,previous and previous['model'],formats,prior_config)
    manifest=dict(project_id=state['project_id'],revision=rev,model_hash=digest(state['model']),
                  snapshot_hash=digest(state),basis_hash=digest(config),status='review only',
                  limitations=['No professional approval or compliance determination.',
                               'XER is a draft activity and link subset without calendar exceptions.',
                               'Native target applications have not verified interchange.'],
                  files={n:sha256(b).hexdigest() for n,b in files.items()})
    dest.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=dest.parent,prefix='.proven-') as tmp:
        staging=Path(tmp)/'pack'
        staging.mkdir(mode=0o700)
        for name,data in files.items():
            if Path(name).name!=name:
                raise Review('Unexpected output filename')
            (staging/name).write_bytes(data)
        (staging/'manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True))
        verify(staging)
        if dest.exists():
            raise Review('Output path occupied')
        os.rename(staging,dest)
    return manifest
