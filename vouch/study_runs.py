"""Explicit review calculations attached to one verified journal snapshot."""
import csv
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO, StringIO
import json
from math import isfinite
from zipfile import ZIP_DEFLATED, ZipFile

from .intake import Review
from .project import digest, encode


def _number(value, label):
    if type(value) not in (int,float) or not isfinite(value):
        raise Review(f'Enter a number for {label}')
    return value


def _portal(state, kind, inputs, source):
    from .analysis_studies import render_study, run_study
    from ._analysis_pressures import portal_pressure_basis
    from ._analysis_views import as_svg, pressure_map, study_mesh
    model=state['model']
    params=model['params']
    revision=f"{state['project_id']}-R{state['rev']}"
    if kind=='gravity':
        if model['analysis']['status']!='calculated':
            raise Review('The source drawings do not define a complete gravity model')
        job=dict(operation='warehouse',source=source,revision=revision,input=dict(params=params))
    else:
        names=('width','height','pitch','bay','length','elastic_modulus','section_area',
               'inertia','support','joint','roof_form','ridge','overhang')
        missing=[k for k in names if k not in params]
        if missing:
            raise Review('Missing pressure inputs: '+', '.join(missing))
        portal={k:params[k] for k in names}
        context=dict(site=state['project_id'],revision=revision,review_reference='Unapproved trial',
                     design_reference=source,load_path='simple_spans')
        basis=portal_pressure_basis(portal,context)
        if set(inputs)!=set(basis['faces']):
            raise Review('Specify net pressure in Pa on each wall and roof face')
        zones={face:dict(face=face,from_east_m=[0,params['length']],member_fraction=[0,1],
                         pressure_Pa=_number(value,face)) for face,value in inputs.items()}
        case=dict(category='wind',source=source,direction='outward_normal',
                  basis_sha256=basis['basis_sha256'],zones=zones)
        job=dict(operation='portal_pressures',revision=revision,source=source,
                 input=dict(portal=portal,context=context,cases=dict(W=case),
                            combinations=dict(wind=dict(source='Unfactored net pressures only',factors=dict(W=1.)))))
    report=run_study(job)
    result=report['result']
    files={'request.json':encode(job).encode(),'results.json':encode(report).encode()}
    if kind=='gravity':
        if result!=model['analysis']:
            raise Review('The stored analysis differs from the current calculation')
        files['gravity.svg']=as_svg(study_mesh(job,report),report)
        summary=dict(scope=result['scope'],values=result['summary'])
    else:
        files['surface.svg']=pressure_map(job,report,'W')
        frames={}
        for uid,row in result['frames'].items():
            analysis=row['combinations']['wind']['results']
            files[uid.lower()+'.svg']=as_svg(study_mesh(job,report,uid+'/wind'),report)
            frames[uid]=dict(distance=row['distance_from_east_m'],
                             ridge=analysis['displacements']['ridge'][:2],
                             left=analysis['reactions']['left_base'][:2],
                             right=analysis['reactions']['right_base'][:2])
        summary=dict(scope=result['scope'],balance=result['balance']['wind'],frames=frames)
    files['review.pdf']=render_study(job,'pdf')
    return summary,files


def _footings(state, inputs, source):
    from .analysis_studies import render_study, run_study
    model = state['model']
    p = model['params']
    pads = [e for e in model['elements'] if e['type']=='footing']
    if not pads or len(pads)!=2*len(model['frames']) or model['analysis']['status']!='calculated':
        raise Review('The gravity frame and both column pads must be defined by the drawing set')
    length, width, depth = pads[0]['size']
    height = -pads[0]['origin'][2]
    if length >= p['bay'] or width >= p['width']:
        raise Review('The separate pad calculation excludes touching or overlapping footings')
    if any(e['size']!=pads[0]['size'] or e['origin'][2]!=-height for e in pads):
        raise Review('A single frame study requires uniform pad sizes and levels')
    if set(inputs)-{'unit_weight','additional_load','pressure_limit'}:
        raise Review('Use only the pad loads and optional pressure limit')
    unit_weight = _number(inputs.get('unit_weight'), 'pad unit weight')
    extra = _number(inputs.get('additional_load'), 'other centred load')
    if unit_weight <= 0 or extra < 0:
        raise Review('Use a positive pad unit weight and a nonnegative additional load')
    weight = length*width*depth*unit_weight
    # Local structural x is transverse (building Y). Column bases are at z=0.
    foundation = dict(size_m=[width,length], reaction_height_m=height, source=source,
                      centred_weight_N=1000*(weight+extra))
    if inputs.get('pressure_limit') is not None:
        limit = _number(inputs['pressure_limit'], 'pressure limit')
        if limit <= 0:
            raise Review('Use a positive pressure limit or leave it blank')
        foundation['criterion'] = dict(source=source, allowable_Pa=1000*limit)
    job = dict(operation='portal_contact',source=source,revision=f"{state['project_id']}-R{state['rev']}",
               input=dict(params=p,foundation=foundation))
    report = run_study(job)
    result = report['result']
    if result['portal'] != model['analysis']['summary']:
        raise Review('Gravity reactions disagree with this revision')
    files = {'request.json':encode(job).encode(), 'results.json':encode(report).encode(),
             'review.pdf':render_study(job,'pdf')}
    return dict(values=result['bases'],weight=weight,height=height,size=[width,length,depth],
                scope=result['scope']+' Rigid pads on uniform compression-only springs. '
                      'No settlement, sliding, bearing capacity or code assessment.'), files


def _earthworks(state, inputs, source):
    from .civil import _study
    from .civil_exchange import _files
    from .intake import run
    if set(inputs)!={'csv','drop'} or not isinstance(inputs['csv'],str):
        raise Review('Supply x,y,z survey points in local metres and a subgrade depth')
    drop=_number(inputs['drop'],'subgrade depth')
    if not 0<=drop<=100:
        raise Review('Subgrade depth must be between 0 and 100 m below the slab')
    reader=csv.reader(StringIO(inputs['csv'].lstrip('\ufeff')))
    if [s.lower().strip() for s in next(reader,[])]!=['x','y','z']:
        raise Review('Expected the header x,y,z. Use metres relative to the model origin.')
    points=[]
    for i,row in enumerate(reader,2):
        if not row:
            continue
        try:
            if len(row)!=3:
                raise ValueError()
            points.append([_number(float(x),f'row {i}') for x in row])
        except ValueError:
            raise Review(f'Check the three coordinates in survey row {i}') from None
        if len(points)>1000:
            raise Review('Use up to 1,000 survey points for an interactive study')
    slab=next(e for e in state['model']['elements'] if e['id']=='slab')
    x,y,z=slab['origin']
    dx,dy,_=slab['size']
    boundary=[[x,y],[x+dx,y],[x+dx,y+dy],[x,y+dy]]
    request=dict(id=f"{state['project_id']}-R{state['rev']}",source=source,units='m',
                 crs='LOCAL',vertical_datum='LOCAL',survey={'points':points},trace=True,
                 pads=[dict(id='formation',boundary=boundary,elevation_m=z-drop,grade=[0,0])])
    report,terrain,designs=_study(request)
    def check():
        if report['issues']:
            raise Review(' / '.join(str(i.get('reason',i)) for i in report['issues'][:3]))
    check()
    files=_files(request,report,terrain,designs,datetime.now(timezone.utc),drawings=True)
    check()
    files['plan.png']=run(['pdftoppm','-singlefile','-png','-scale-to','1600','-'],files['civil.pdf'])
    return dict(values=report['designs']['formation']['quantities'],level=z-drop,
                points=len(terrain.points),triangles=len(terrain.faces),
                scope='Local levels only. Vertical cuts at the slab edges. No batters, shrinkage, '
                      'swell, pad excavations or allowances for material suitability.'),files


def calculate(state,kind,inputs,source,project=None,config=None):
    if not state['model']:
        raise Review('Resolve the drawing set before calculating')
    if not isinstance(inputs,dict) or kind not in ('gravity','pressure','earthworks','ifc','footings','options','rebar','formwork'):
        raise Review('Choose a supported study')
    if kind=='gravity':
        if inputs:
            raise Review('Gravity inputs come from the current model')
        source='Recorded rafter line load and portal properties from the model revision'
    if not isinstance(source,str) or not source.strip() or len(source)>200 or not source.isprintable():
        raise Review('Describe the source of the trial inputs in up to 200 characters')
    try:
        if kind=='options':
            from .options import compare_options
            if not project or not config:
                raise Review('Select a saved model and estimate basis')
            from .basis import basis
            config=basis(state,config)
            summary,files=compare_options(project,state,inputs,source,config)
            inputs={**inputs,'basis':digest(config)}
        elif kind in ('rebar','formwork'):
            from .details import reinforcement, formwork
            summary,files=(reinforcement if kind=='rebar' else formwork)(state,inputs,source)
        elif kind=='ifc':
            from .bim_review import run
            summary,files,inputs=run(state,inputs)
        elif kind=='footings':
            summary,files=_footings(state,inputs,source)
        elif kind=='earthworks':
            summary,files=_earthworks(state,inputs,source)
        else:
            summary,files=_portal(state,kind,inputs,source)
    except (ValueError,csv.Error) as exc:
        raise Review(str(exc)) from exc
    identity=dict(project=state['project_id'],rev=state['rev'],checksum=digest(state),
                  kind=kind,source=source,inputs=inputs,issue_allowed=False)
    key=digest(identity)
    files['revision.json']=encode(identity).encode()
    summary.update(identity,id=key)
    files['summary.json']=encode(summary).encode()
    out=BytesIO()
    with ZipFile(out,'w',ZIP_DEFLATED) as archive:
        for name,body in files.items():
            archive.writestr(name,body)
    return summary,out.getvalue()


TABLE="""CREATE TABLE IF NOT EXISTS studies(
 id TEXT PRIMARY KEY, rev INTEGER NOT NULL, body TEXT NOT NULL, archive BLOB NOT NULL,
 checksum TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"""


def submit(project, data, config=None):
    state=project.read()
    if data.get('checksum')!=digest(state):
        raise Review('Stale revision. Reopen the model and check the inputs.')
    result,archive=calculate(state,data.get('kind'),data.get('inputs'),data.get('source'),project,config)
    with project._db(write=True) as db:
        if project._get(db)['rev']!=state['rev']:
            raise Review('Stale revision. The model changed during the calculation.')
        db.execute(TABLE)
        db.execute('INSERT OR IGNORE INTO studies(id,rev,body,archive,checksum) VALUES (?,?,?,?,?)',
                   (result['id'],state['rev'],encode(result),archive,sha256(archive).hexdigest()))
    return retrieve(project,result['id'],'summary')[0]


def records(project, rev=None):
    with project._db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studies'").fetchone():
            return []
        return [dict(id=k,kind=kind,source=source,created=t,rev=r) for k,kind,source,t,r in db.execute(
            "SELECT id,json_extract(body,'$.kind'),json_extract(body,'$.source'),created,rev FROM studies "
            "WHERE (? IS NULL OR rev=?) ORDER BY rowid DESC",(rev,rev))]


def retrieve(project, key, name):
    with project._db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studies'").fetchone():
            raise Review('Study unavailable')
        row=db.execute('SELECT rev,body,archive,checksum FROM studies WHERE id=?',(key,)).fetchone()
        if not row:
            raise Review('Study unavailable')
        rev,body,archive,checksum=row
        result=json.loads(body)
        if digest(project._get(db,rev))!=result['checksum'] or sha256(archive).hexdigest()!=checksum:
            raise Review('Study integrity check failed')
    with ZipFile(BytesIO(archive)) as pack:
        identity=json.loads(pack.read('revision.json'))
        if (digest(identity)!=key or any(result.get(k)!=v for k,v in identity.items()) or
                ('summary.json' in pack.namelist() and json.loads(pack.read('summary.json'))!=result)):
            raise Review('Study integrity check failed')
    if name=='summary':
        return result,'application/json'
    if name=='review.zip':
        return archive,'application/zip'
    with ZipFile(BytesIO(archive)) as pack:
        if name not in pack.namelist():
            raise Review('Output unavailable')
        return pack.read(name),{'pdf':'application/pdf','svg':'image/svg+xml','png':'image/png',
                               'ifc':'application/octet-stream','glb':'model/gltf-binary',
                               'bcf':'application/octet-stream'}[name.split('.')[-1]]
