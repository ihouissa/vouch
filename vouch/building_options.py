"""Named alternatives linked to a fixed building revision. Densities are reviewer inputs."""
from contextlib import closing
import csv
from io import StringIO
from math import fsum

from ._ifc_civil import csv_label
from ._stock_common import _keys
from .building_files import _check, _connect, _read, download, edit
from .civil_geometry import count, label, number, require
from .project import digest, encode

SCOPES = ('slab','wall','roof','ceiling','partition','stair','ramp')


def _database(folder,pack):
    db = _connect(folder,pack)
    db.execute('''CREATE TABLE IF NOT EXISTS options(
        rev INTEGER, title TEXT, summary TEXT, checksum TEXT, PRIMARY KEY (rev,title))''')
    return db


def _components(study):
    """Use actual net volumes and face quantities. Exclude spaces and indicative fills."""
    rows = []
    for floor,row in zip(study['floors'],study['rows']):
        for kind in SCOPES:
            if kind in ('stair','ramp'):
                for flight in row.get('flights',[]):
                    if flight['kind']==kind:
                        rows.append(dict(level=row['id'],kind=kind,material=flight['material'],
                                         volume=flight['volume']))
                continue
            if kind=='partition':
                for p in row.get('partitions',[]):
                    rows.append(dict(level=row['id'],kind=kind,material=p['material'],
                                     volume=p['area']*p['width']/1000))
                continue
            if kind=='slab':
                layer,volume = floor,row['volume']
            elif kind=='wall':
                layer = floor['walls']
                if not layer:
                    continue
                volume = row['wall_area']*layer['width']/1000
            else:
                layer = floor.get(kind)
                if not layer:
                    continue
                volume = row[kind]*layer['thickness']/1000
            rows.append(dict(level=row['id'],kind=kind,material=layer['material'],volume=volume))
    return rows


def _saved(db,rev):
    for text,checksum in db.execute('SELECT summary,checksum FROM options WHERE rev=? ORDER BY rowid',(rev,)):
        entry = _read((text,checksum))
        require(entry['rev']==rev,'Option revision mismatch')
        yield entry


def listing(folder,pack,rev):
    base = download(folder,pack,rev,'state')
    with closing(_database(folder,pack)) as db:
        entries = [dict(name='Baseline',rev=rev,model_hash=base['model_hash'],totals=base['totals'],
                        components=_components(base)),*_saved(db,rev)]
    return dict(rev=rev,options=[{k:v for k,v in e.items() if k!='floors'} for e in entries],
                checksum=digest(entries))


def save(folder,pack,data):
    field = 'change' if isinstance(data,dict) and 'change' in data else 'floors'
    _keys(data,'rev',field,'checksum','name')
    rev = count(data['rev'],'Revision',1,999999)
    name = label(data['name'],'Option name',80)
    preview = edit(folder,pack,{'rev':rev,field:data[field]},False)
    require(preview['checksum']==data['checksum'],'Preview this option again before saving')
    base = download(folder,pack,rev,'state')
    require(base['model_hash']!=preview['model_hash'],'Change the baseline before saving an alternative')
    entry = dict(rev=rev,name=name,model_hash=preview['model_hash'],floors=preview['floors'],
                 totals=preview['totals'],components=_components(preview))
    if 'change' in preview:
        entry['change'] = preview['change']['request']
    with closing(_database(folder,pack)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        _check(db,rev)
        saved = list(_saved(db,rev))
        require(len(saved)<20,'Use up to 20 alternatives per baseline')
        require(name.casefold() not in ['baseline',*(e['name'].casefold() for e in saved)],
                'Use a unique option name for this revision')
        require(not any(e['model_hash']==entry['model_hash'] for e in saved),'This option is already saved')
        db.execute('INSERT INTO options VALUES (?,?,?,?)',(rev,name,encode(entry),digest(entry)))
    return listing(folder,pack,rev)


def reopen(folder,pack,data):
    _keys(data,'rev','name')
    rev = count(data['rev'],'Revision',1,999999)
    with closing(_database(folder,pack)) as db:
        _check(db,rev)
        entry = next((e for e in _saved(db,rev) if e['name']==data['name']),None)
    require(entry,'Choose a saved option from this revision')
    field = 'change' if 'change' in entry else 'floors'
    preview = edit(folder,pack,{'rev':rev,field:entry[field]},False)
    require(entry['model_hash']==preview['model_hash'],'Option no longer reproduces its saved geometry')
    return preview


def compare(folder,pack,data):
    _keys(data,'rev','checksum','scope','densities','basis')
    rev = count(data['rev'],'Revision',1,999999)
    result = listing(folder,pack,rev)
    require(result['checksum']==data['checksum'],'The options changed. Reload the comparison.')
    scope = data['scope']
    require(scope in SCOPES,'Choose a building quantity to compare')
    basis = label(data['basis'],'Source of densities',180)
    options = result['options']
    require(len(options)>1,'Save an alternative first')
    materials = {c['material'] for opt in options for c in opt['components'] if c['kind']==scope}
    densities = data['densities']
    require(materials and isinstance(densities,dict) and set(densities)==materials,
            'Supply a density for each selected material')
    for key,val in densities.items():
        number(val,key+' density (kg/m³)',.001,50000)
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(['Pack','Revision','Review option','Model hash','Level','Scope','Material','Volume m3',
                     'Density kg/m3','Mass kg','Option total kg','Change kg','Density basis','Limit'])
    rows = []
    for opt in options:
        parts = [dict(c,density=densities[c['material']],mass=c['volume']*densities[c['material']])
                 for c in opt['components'] if c['kind']==scope]
        mass = fsum(p['mass'] for p in parts)
        change = mass-rows[0]['mass'] if rows else 0.
        rows.append(dict(name=opt['name'],mass=mass,change=change,
                         volume=fsum(p['volume'] for p in parts),parts=parts))
        for p in parts or [dict(level='',material='',volume=0,density='',mass=0)]:
            writer.writerow([pack['id'],rev,csv_label(opt['name']),opt['model_hash'],p['level'],scope,
                             csv_label(p['material']),round(p['volume'],9),p['density'],round(p['mass'],9),
                             round(mass,9),round(change,9),
                             csv_label(basis),'Review only. Uniform density. Excludes other elements and loads.'])
    return dict(rev=rev,scope=scope,basis=basis,rows=rows,csv=out.getvalue())
