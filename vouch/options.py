"""Compare independent, unsaved alternatives against the same journal head."""
from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from .drawings import drawing_files
from .estimate import estimate
from .intake import Review
from .programme import sequence
from .project import digest, encode


def _checks(project, state, keys, confirmation):
    from .study_runs import retrieve
    if not isinstance(keys, list) or len(keys)>3 or not all(isinstance(k,str) for k in keys):
        raise Review('Select up to one saved trial of each kind')
    if keys and confirmation is not True:
        raise Review('Confirm the trial inputs apply to every proposed option')
    checks = {}
    for key in keys:
        saved, _ = retrieve(project,key,'summary')
        kind = saved['kind']
        if saved['checksum']!=digest(state) or kind not in ('footings','pressure','earthworks') or kind in checks:
            raise Review('Choose distinct checks from the current revision')
        checks[kind] = dict(id=key,inputs=saved['inputs'],source=saved['source'])
    return checks


def _trial(state, config, checks, name, files):
    from .study_runs import _footings, _earthworks, _portal
    model = state['model']
    if len(model['elements'])>4000:
        raise Review('Option exceeds the browser limit of 4,000 products')
    bill = estimate(model,config)
    schedule = sequence(model,config['programme'])
    tasks = schedule['tasks']
    gravity = model['analysis']
    result = dict(checksum=digest(state),total=bill['total'],finish=max(t['end'] for t in tasks),
                  shifts=sum(t['duration'] for t in tasks), area=model['totals']['slab_m2'],
                  critical=[t['id'] for t in tasks if t['critical']], warnings=model['warnings'],
                  rows=[{k:r[k] for k in ('metric','label','quantity','unit','rate','cost')} for r in bill['rows']])
    if gravity['status']=='calculated':
        result['ridge_mm'] = gravity['summary']['ridge_vertical_m']*1000
    prefix=name+'/'
    files[prefix+'bill.json'] = encode(bill).encode()
    files[prefix+'programme.json'] = encode(schedule).encode()
    files[prefix+'geometry.json'] = encode(dict(parameters=model['params'],revision_checksum=digest(state))).encode()
    drawings = drawing_files(model,'Trial '+name)
    files[prefix+'drawings.pdf'] = drawings['drawings.pdf']
    files[name.lower()+'.svg'] = drawings['GA-01.svg']
    for kind,check in checks.items():
        case = dict(state,project_id=state['project_id']+'-trial-'+name)
        args = check['inputs'],check['source']
        if kind=='footings':
            summary, outputs = _footings(case,*args)
            sides = [side['bearing'] for side in summary['values'].values()]
            if any(s.get('status')=='blocked' for s in sides):
                raise Review('No compressive equilibrium on one or more pads')
            result['peak_kPa'] = max(s['max_pressure_Pa'] for s in sides)/1000
            result['contact_pct'] = min(s['contact_fraction'] for s in sides)*100
            if sides[0]['criterion_ratio'] is not None:
                result['limit_pct'] = max(s['criterion_ratio'] for s in sides)*100
        elif kind=='earthworks':
            summary, outputs = _earthworks(case,*args)
            result.update({k:summary['values'][k] for k in ('cut_m3','fill_m3')})
        else:
            summary, outputs = _portal(case,kind,*args)
            for axis in ('vertical','transverse'):
                result[axis+'_kN'] = summary['balance']['applied'][axis+'_N']/1000
        for file, body in outputs.items():
            files[prefix+kind+'/'+file] = body
    return result


METRICS = {
    'total':'Measured cost (NZD)', 'delta':'Cost change (NZD)', 'finish':'Study finish',
    'days':'Finish change (days)', 'shifts':'Crew shifts', 'area':'Floor area (m²)',
    'ridge_mm':'Gravity ridge movement (mm)', 'peak_kPa':'Peak pad pressure (kPa)',
    'contact_pct':'Minimum pad contact (%)', 'limit_pct':'Peak / trial limit (%)',
    'vertical_kN':'Vertical wind load (kN)', 'transverse_kN':'Transverse wind load (kN)',
    'cut_m3':'Cut (m³)', 'fill_m3':'Fill (m³)',
}


def _workbook(rows, cases, source, revision, config, checks):
    book = Workbook()
    sheet = book.active
    sheet.title = 'Review only'
    sheet.freeze_panes = 'B2'
    sheet.column_dimensions['A'].width = 40
    for col in 'BCDE':
        sheet.column_dimensions[col].width = 24
    sheet.append(['Measured scope', *[c['name'] for c in cases]])
    for row in rows:
        sheet.append([row['label'],*row['values']])
    sheet.append([f'Baseline R{revision}', 'Study '+source])
    sheet.append(['Price basis',config['basis']])
    sheet.append(['Programme', 'Source '+config['programme'].get('source','Sample calendar and daily outputs')])
    for c in cases[1:]:
        sheet.append([c['name'],'Edit '+c['edit']])
    for kind,check in checks.items():
        sheet.append([kind,'Trial '+check['source'],check['id']])
    for cell in sheet[1]:
        cell.font = Font(bold=True,color='FFFFFF')
        cell.fill = PatternFill('solid',fgColor='152D42')
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def compare_options(project,state,inputs,source,config):
    edits = inputs.get('edits')
    if (not isinstance(edits,list) or not 1<=len(edits)<=3 or
            not all(isinstance(s,str) and s.strip() and s.isprintable() and len(s)<=1000 for s in edits)):
        raise Review('Provide one to three single-line edit instructions')
    checks = _checks(project,state,inputs.get('checks',[]),inputs.get('confirmed'))
    files = {'basis.json':encode(config).encode(),'checks.json':encode(checks).encode()}
    cases, seen = [], set()
    for name,edit in zip(('Baseline','A','B','C'),[None,*edits]):
        try:
            candidate = state if edit is None else project.preview(state['rev'],'edit',edit)
            key = digest(candidate['model'])
            if key in seen:
                raise Review('This option repeats the same model')
            seen.add(key)
            summary = _trial(candidate,config,checks,name,files)
        except ValueError as exc:
            raise Review(f'{name} · {exc}') from exc
        base = cases[0] if cases else summary
        summary.update(name=name,edit=edit,delta=round(summary['total']-base['total'],2),
                       days=(date.fromisoformat(summary['finish'])-date.fromisoformat(base['finish'])).days)
        cases.append(summary)
    rows = [dict(label=label,key=key,values=[c.get(key) for c in cases])
            for key,label in METRICS.items() if any(key in c for c in cases)]
    for i,item in enumerate(cases[0]['rows']):
        for field,unit in [('quantity',item['unit']),('cost','NZD')]:
            rows.append(dict(label=f"{item['label']} ({unit})",key=field,values=[c['rows'][i][field] for c in cases]))
    files['comparison.xlsx'] = _workbook(rows,cases,source,state['rev'],config,checks)
    return dict(cases=cases,rows=rows,checks={k:c['source'] for k,c in checks.items()},
                scope='NZD · '+config['basis']+' · Same crew calendar for every case. Only measured items are priced. '
                      'Trial loads and survey quantities are separate from the estimated costs.'),files
