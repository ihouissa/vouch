"""Read checked area measurements and keep immutable building revisions per tender pack."""
import base64
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
import sqlite3
from zipfile import ZipFile, ZIP_DEFLATED

from . import paper_takeoff, tender
from ._stock_common import _keys
from .building import build
from .building_plans import plans
from .civil_geometry import count, require
from .exchange import exchange_files
from .intake import Review
from .quantities import building_schedule
from .project import digest, encode


def catalogue(folder,pack):
    areas = {}
    for doc in pack['documents']:
        if doc['kind']!='pdf':
            continue
        key = doc['sha256']
        for page in range(1,len(doc['pages'])+1):
            root = folder/'measurements'/pack['id']/key/str(page)
            paths = paper_takeoff._saved_sets(root)
            if not paths:
                continue
            tender.original(folder,pack,key)
            for path in sorted(paths):
                record = paper_takeoff._record(path)
                require((key,page,pack['id'])==(record['file'],record['page'],record['pack']),
                        'Measurement belongs to another document')
                factor = record['calibration']['metres_per_pt']
                for mark in record['marks']:
                    if mark['kind']=='area':
                        ref = record['id']+':'+mark['id']
                        areas[ref] = dict(ref=ref,file=key,file_name=doc['name'],page=page,
                                          receipt=record['id'],created=record['created'],mark=mark['id'],
                                          subject=mark['subject'],value=mark['value'],scale=mark['scale'],
                                          source=mark['source'],edges=mark['edges'],sheet=mark['sheet'],
                                          points=[[x*factor,y*factor] for x,y in mark['points_pt']])
    return areas


def _connect(folder, pack):
    db = sqlite3.connect(folder/('building-'+pack['id']+'.db'),timeout=10)
    db.execute('''CREATE TABLE IF NOT EXISTS revisions(
        rev INTEGER PRIMARY KEY, checksum TEXT UNIQUE, summary TEXT, archive BLOB, sha TEXT,
        created TEXT DEFAULT CURRENT_TIMESTAMP)''')
    return db


def _check(db,rev):
    row = db.execute('SELECT rev,summary,checksum FROM revisions ORDER BY rev DESC LIMIT 1').fetchone()
    if row:
        require(_read(row[1:])['rev']==row[0],'Building revision integrity check failed')
    if (row[0] if row else 0)!=rev:
        raise Review('Stale revision. Reopen the building to load the most recent changes.')


def _read(row):
    text,checksum = row
    require(sha256(text.encode()).hexdigest()==checksum,'Building record failed its integrity check')
    return json.loads(text)


def state(folder,pack):
    with closing(_connect(folder,pack)) as db:
        saved = db.execute('SELECT summary,checksum,created FROM revisions ORDER BY rev DESC')
        history = []
        current = None
        for text,checksum,created in saved:
            item = _read((text,checksum))
            if not current:
                current = item
            history.append(dict(rev=item['rev'],created=created,totals=item['totals']))
    return dict(history=history,current=current,areas=list(catalogue(folder,pack).values()))


def download(folder,pack,rev,name):
    with closing(_connect(folder,pack)) as db:
        saved = db.execute('SELECT summary,checksum,archive,sha FROM revisions WHERE rev=?',(rev,)).fetchone()
    require(saved,'Unknown building revision')
    result = _read(saved[:2])
    if name=='state':
        return result
    body = saved[2]
    require(sha256(body).hexdigest()==saved[3],'Building archive failed its integrity check')
    if name=='review.zip':
        return body
    with ZipFile(BytesIO(body)) as archive:
        return archive.read(name)


def _package(folder,pack,study,summary,files):
    files['quantities.xlsx'] = building_schedule(study,summary['rev'])
    files['plans.pdf'] = plans(study,summary['rev'])
    files['study.json'] = encode(dict(study,rev=summary['rev'],pack=pack['id'])).encode()
    files['revision.json'] = encode(summary).encode()
    for m in study['measurements'].values():
        path = 'measurements/'+m['receipt']+'.json'
        if path not in files:
            files[path] = paper_takeoff.download(folder,pack,m['file'],m['page'],m['receipt'],'measurements.json')
    files['manifest.json'] = encode(dict(pack=pack['id'],rev=summary['rev'],review_only=True,
                                        files={k:sha256(v).hexdigest() for k,v in files.items()})).encode()
    out = BytesIO()
    with ZipFile(out,'w',ZIP_DEFLATED) as archive:
        for name,body in files.items():
            archive.writestr(name,body)
    return out.getvalue()


def edit(folder,pack,data,save,*,impact=False):
    typed = isinstance(data,dict) and 'change' in data
    linked = save and isinstance(data,dict) and 'impact' in data
    _keys(data,'rev','change' if typed else 'floors',*(['checksum'] if save or impact else []),
          *(['impact'] if linked else []))
    rev = count(data['rev'],'Revision',0,999999)
    connect = _connect
    if linked or impact:
        from . import building_impact
        from .building_log import _log_db
        connect = _log_db
    with closing(connect(folder,pack)) as db:
        _check(db,rev)
        if typed:
            from .building_changes import apply
            require(rev,'Save the first revision before typing a change')
            floors,change = apply(download(folder,pack,rev,'state'),data['change'])
        else:
            floors = data['floors']
        study = build(pack,floors,catalogue(folder,pack))
        parts = {e['id']:{field:e[field] for field in ('type','material','size','sources','quantities')
                          if field in e} for e in study['model']['elements']}
        summary = dict(rev=rev+1,parts=parts,floors=study['floors'],rows=study['rows'],totals=study['totals'],
                       model_hash=digest(study))
        if typed:
            summary['change'] = change
        checksum = digest(summary)
        if save or impact:
            require(data['checksum']==checksum,'The building changed. Preview again before saving.')
        if impact:
            return building_impact.calculate(db,folder,pack,study,summary)[0]
        files = exchange_files(study['model'],['glb','ifc'])
        if not save:
            return dict(summary,checksum=checksum,mesh=base64.b64encode(files['model.glb']).decode())
        if linked:
            report,estimate,plan = building_impact.calculate(db,folder,pack,study,summary)
            require(data['impact']==report['checksum'],'Rates or dates changed. Check the impact again.')
            require(estimate or plan,'No matching rates or programme. Save the model on its own.')
            summary['impact'] = report
            checksum = digest(summary)
        body = _package(folder,pack,study,summary,files)
        with db:
            db.execute('BEGIN IMMEDIATE')
            _check(db,rev)
            if linked:
                building_impact.check_versions(db,rev,report)
            db.execute('INSERT INTO revisions(rev,checksum,summary,archive,sha) VALUES (?,?,?,?,?)',
                       (rev+1,checksum,encode(summary),body,sha256(body).hexdigest()))
            if linked:
                building_impact.insert(db,pack,summary,report,estimate,plan)
    return summary


def schedule_review(folder,pack,data):
    from .schedule_review import reconcile_building
    _keys(data,'rev','workbook')
    rev = count(data['rev'],'Revision',1,1000000)
    raw = data['workbook']
    require(isinstance(raw,str) and len(raw)<=2_700_000,'Use a workbook up to 2 MB')
    def load(version,name):
        return download(folder,pack,version,name)
    with closing(_connect(folder,pack)) as db:
        _check(db,rev)
        review,book = reconcile_building(base64.b64decode(raw,validate=True),rev,load)
        _check(db,rev)
    return dict(review,workbook=base64.b64encode(book).decode())


def elevations(folder,pack,rev):
    from .elevations import sheets
    study = json.loads(download(folder,pack,rev,'study.json'))
    require(study['rev']==rev and study['pack']==pack['id'],'Wrong building elevation source')
    return sheets(study['model'],rev)


def section_view(folder,pack,data):
    from .building_plans import section
    _keys(data,'rev','axis','at')
    rev = count(data['rev'],'Revision',1,1000000)
    study = json.loads(download(folder,pack,rev,'study.json'))
    require(study['rev']==rev and study['pack']==pack['id'],'Wrong building section source')
    return section(study['model'],rev,data['axis'],data['at'])
