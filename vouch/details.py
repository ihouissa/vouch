"""Concrete detail studies derived from one physical host in a saved model."""
from datetime import datetime, timezone
from hashlib import sha256
import json

from ._stock_common import _csv, _keys, _text
from .intake import Review
from .project import encode


def _host(state,inputs):
    host=next((e for e in state['model']['elements'] if e['id']==inputs.get('host')
               and e['type'] in ('slab','footing')),None)
    if not host:
        raise Review('Select a slab or pad from this revision')
    return host


def _dimension(value):
    if type(value) not in (int,float) or not 0<=value<=100000:
        raise Review('Enter dimensions in mm between 0 and 100,000')
    return value/1000


def reinforcement(state,inputs,source):
    from .analysis_studies import run_study
    from ._analysis_report import study_report
    from ._analysis_views import rebar_sheet
    from .exchange import ifc_bytes
    _keys(inputs,'host','layers','density','material','stock','cover','clear')
    host=_host(state,inputs)
    material=_text(inputs['material'])
    if type(inputs['density']) not in (int,float) or not 0<inputs['density']<=100000:
        raise Review('Enter a positive material density in kg/m³ up to 100,000')
    if not isinstance(inputs['layers'],list) or not 1<=len(inputs['layers'])<=8:
        raise Review('Supply one to eight bar layers')
    layers={}
    for i,row in enumerate(inputs['layers'],1):
        _keys(row,'axis','face','diameter','spacing','depth','edge','end')
        layers['l'+str(i)]=dict(direction=row['axis'],face=row['face'],source=source,
            material=material,density_kg_m3=inputs['density'],diameter_m=_dimension(row['diameter']),
            face_cover_m=_dimension(row['depth']),edge_covers_m=[_dimension(row['edge'])]*2,
            end_covers_m=[_dimension(row['end'])]*2,distribution=dict(max_spacing_m=_dimension(row['spacing'])))
    criteria=dict(source=source,minimum_cover_m=_dimension(inputs['cover']),
                  minimum_clear_m=_dimension(inputs['clear']),stock_limit_m=_dimension(inputs['stock']))
    revision=f"{state['project_id']}-R{state['rev']}"
    job=dict(operation='straight_reinforcement',source=source,revision=revision,
             input=dict(project_id=revision,host=host,plane='xy',layers=layers,criteria=criteria))
    report=run_study(job)
    result=report['result']
    files={'request.json':encode(job).encode(),'results.json':encode(report).encode(),
           'review.pdf':study_report(job,report,'pdf')}
    for key in layers:
        files[key+'.svg']=rebar_sheet(job,report,key)
    fields=('direction','face','bar_count','diameter_m','spacing_m','cut_length_m','total_m',
            'mass_kg','minimum_cover_m','exceeds_stock_length')
    files['bars.csv']=_csv(['host','layer',*fields,'status'],
        ([host['id'],k,*[row[f] for f in fields],'Review only · '+result['status']]
         for k,row in result['schedule'].items()))
    if 'detail_model' in result:
        files['bars.ifc']=ifc_bytes(result['detail_model'])
    summary={k:v for k,v in result.items() if k not in ('detail_model','bars','affected_bars')}
    return dict(summary,size=host['size'],can_export=not result['counts'] and not result['overlength_layers']),files


def formwork(state,inputs,source):
    from .exchange import formwork_files, ifc_bytes
    _keys(inputs,'host','faces','thickness','material','width','height','stock_width',
          'stock_height','count','gap','margin','turn')
    host=_host(state,inputs)
    revision=f"{state['project_id']}-R{state['rev']}"
    # Only the selected concrete body is included. Do not imply a site-wide clash check.
    model=dict(project_id=revision,elements=[{k:v for k,v in host.items() if k!='parent'}])
    raw=ifc_bytes(model)
    material=_text(inputs['material'])
    common=dict(source=source,material=material,thickness_mm=inputs['thickness'])
    panel=dict(common,max_width_mm=inputs['width'],max_height_mm=inputs['height'],
               opening_margin_mm=1,allow_quarter_turn=inputs['turn'])
    stock=dict(common,id='sheet',width_mm=inputs['stock_width'],height_mm=inputs['stock_height'],
               count=inputs['count'])
    spec=dict(source_sha256=sha256(raw).hexdigest(),source=source,author='Vouch study',revision=revision,
              created_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
              panel=panel,hosts=[dict(id=host['id'],faces=inputs['faces'],formers=[])],
              stock=[stock],gap_mm=inputs['gap'],edge_margin_mm=inputs['margin'])
    files=formwork_files(raw,spec)
    files['host.ifc']=raw
    result=json.loads(files['formwork.json'])
    layout=json.loads(files['layout.json'])
    stats=result['summary']
    if any(not c['agrees'] for c in result['quantity_checks']):
        raise Review('Temporary face areas disagree with the measured model')
    return dict(host_id=host['id'],size=host['size'],values=stats,faces=result['faces'],
                scope=result['scope']+' Other building elements are excluded from coordination.',
                checks=result['quantity_checks'],sheets=layout['sheets'],
                parts=[{k:row.get(k) for k in ('id','placement','unplaced')} for row in layout['parts']],
                can_export=stats['complete_placement'] and not stats['issues']),files
