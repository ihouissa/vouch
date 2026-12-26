"""Downward gravity load inventory from saved net solids. No transfer to supports."""
import csv
from io import StringIO
from math import fsum

from ._exchange_geometry import solid
from ._ifc_civil import csv_label
from ._stock_common import _keys
from .building_log import _events
from .building_programme import _study
from .civil_geometry import count, label, number, require
from .project import digest

EXCLUDED = ('space','window','door')
WARNING = ('Study only. Downward loads in kN. Excludes spaces and indicative doors and windows. '
           'Uniform extra loads apply only to net slabs and flat roofs. Flight weights belong to the upper '
           'level in this inventory. No load paths, support reactions, capacity or code checks.')
TOTALS = ('mass','weight','extra','dead','imposed','combined')


def _inputs(state):
    surfaces = [row['id']+'-'+kind for row in state['rows'] for kind in ('slab','roof')
                if kind=='slab' or row['roof']>0]
    materials = sorted({part['material'] for part in state['parts'].values() if part['type'] not in EXCLUDED})
    return materials,surfaces


def calculate(state,study,data):
    _keys(data,'seq','author','source','model','gravity','densities','pressures','factors','exclusive','checksum')
    require(state['model_hash']==data['model'],'Reload the selected model')
    require(data['exclusive'] is True,'Exclude modelled self-weight from extra loads')
    label(data['author'],'Reviewer',80)
    label(data['source'],'Source of assumptions',500)
    materials,surfaces = _inputs(state)
    densities = data['densities']
    _keys(densities,*materials)
    for m in materials:
        number(densities[m],m+' density (kg/m³)',.001,50000)
    loads = data['pressures']
    _keys(loads,*surfaces)
    for key,row in loads.items():
        _keys(row,'extra','imposed')
        for kind in row:
            number(row[kind],key+' '+kind+' (kPa)',0,10000)
    factors = data['factors']
    _keys(factors,'dead','imposed')
    for kind in factors:
        number(factors[kind],kind+' factor',0,10)
    require(any(factors.values()),'Supply at least one positive factor')
    gravity = number(data['gravity'],'Gravity (m/s²)',.001,100)
    levels = {r['id']:[] for r in state['rows']}
    for item in study['model']['elements']:
        kind = item['type']
        if kind in EXCLUDED:
            continue
        key = item['storey']+'-'+kind
        body = solid(item)
        mass = densities[item['material']]*body.volume
        weight = mass*gravity/1000
        surface = body.area if key in loads else 0.
        extra = loads[key]['extra']*surface if key in loads else 0.
        imposed = loads[key]['imposed']*surface if key in loads else 0.
        dead = weight+extra
        combined = dead*factors['dead']+imposed*factors['imposed']
        levels[item['storey']].append(dict(id=item['id'],kind=kind,material=item['material'],volume=body.volume,
                                          surface=surface,mass=mass,weight=weight,extra=extra,dead=dead,
                                          imposed=imposed,combined=combined))
    def total(rows):
        return {field:fsum(r[field] for r in rows) for field in TOTALS}
    rows = [dict(id=k,parts=parts,**total(parts)) for k,parts in levels.items()]
    report = dict(inputs={k:v for k,v in data.items() if k!='checksum'},rows=rows,totals=total(rows),warning=WARNING)
    return dict(report,checksum=digest(report))


def records(folder,pack,rev,data=None,version=None):
    def validate(state,history,job):
        require(len(history)<30,'Keep up to 30 gravity studies per revision')
        result = calculate(state,_study(folder,pack,rev),job)
        require(job.get('checksum')==result['checksum'],'Inputs changed. Preview the loads again.')
        return dict(report=result)
    preview = data is not None and data.get('checksum') is None
    state,_,history = _events(folder,pack,rev,'gravity',None if preview else data,validate)
    if version is not None:
        return history[count(version,'Gravity study',1,len(history))-1]
    materials,surfaces = _inputs(state)
    response = dict(materials=materials,surfaces=surfaces,model=state['model_hash'],warning=WARNING,
                    studies=[dict(seq=e['seq'],author=e['author'],source=e['source'],created=e['created'],
                                  combined=e['report']['totals']['combined']) for e in history])
    if preview:
        require(count(data.get('seq'),'Study number',0,30)==len(history),'Reload the saved studies')
        response['preview'] = calculate(state,_study(folder,pack,rev),data)
    elif history:
        response['latest'] = history[-1]['report']
    return response


def spreadsheet(event):
    report = event['report']
    data = report['inputs']
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(['Pack','Revision','Study','Model','Reviewer','Assumptions','Level','Product','Material',
                     'Volume m3','Density kg/m3','Gravity m/s2','Mass kg','Self-weight kN','Loaded area m2',
                     'Extra kPa','Imposed kPa','Extra kN','Dead kN','Imposed kN','Dead factor','Imposed factor',
                     'Combined kN','Scope'])
    for row in report['rows']:
        for part in row['parts']:
            pressure = data['pressures'].get(row['id']+'-'+part['kind'],{})
            writer.writerow([event['pack'],event['rev'],event['seq'],event['model'],csv_label(event['author']),
                             csv_label(event['source']),row['id'],part['id'],csv_label(part['material']),
                             part['volume'],data['densities'][part['material']],data['gravity'],part['mass'],
                             part['weight'],part['surface'],pressure.get('extra',''),pressure.get('imposed',''),
                             part['extra'],part['dead'],part['imposed'],data['factors']['dead'],
                             data['factors']['imposed'],part['combined'],report['warning']])
    return out.getvalue().encode('utf-8-sig')


def documents(event):
    """Render only the values held in the saved study, without recalculating the model."""
    from .reports import report_files
    result = event['report']
    data = result['inputs']
    factors = data['factors']
    def summary(row):
        return [f"Mass {row['mass']:,.6f} kg. Self-weight {row['weight']:,.6f} kN.",
                f"Extra permanent {row['extra']:,.6f} kN. Total dead {row['dead']:,.6f} kN.",
                f"Imposed {row['imposed']:,.6f} kN. Combined {row['combined']:,.6f} kN."]
    sections = [
        (f"Building R{event['rev']} / gravity study G{event['seq']}",[
            result['warning'],event['created']+' / '+event['author'],event['source'],
            'Pack '+event['pack'],'Model '+event['model']]),
        ('Building totals',summary(result['totals'])),
        ('Method and assumptions',[
            f"Self-weight (kN) = net solid volume (m³) × density (kg/m³) × {data['gravity']:g} m/s² / 1000.",
            'Extra permanent and imposed loads (kN) = net loaded area (m²) × pressure (kPa).',
            'Dead load = self-weight + extra permanent load. Reviewer excluded self-weight from extra loads.',
            f"Combined load = {factors['dead']:g} × dead + {factors['imposed']:g} × imposed.",
            'Totals use full precision. Parts below use rounded values.']),
        ('Material densities',[f"{m} / {value:g} kg/m³" for m,value in data['densities'].items()]),
        ('Uniform downward loads',[f"{k} / extra {p['extra']:g} kPa / imposed {p['imposed']:g} kPa"
                                   for k,p in data['pressures'].items()])]
    for row in result['rows']:
        lines = summary(row)
        for p in row['parts']:
            lines.append(f"{p['id']} / {p['material']} / {p['volume']:.6f} m³ / {p['mass']:,.6f} kg")
            if p['surface']:
                lines.append(f"Loaded area {p['surface']:.6f} m² / extra {p['extra']:.6f} kN / imposed {p['imposed']:.6f} kN")
            lines.append(f"Dead {p['dead']:,.6f} kN / combined {p['combined']:,.6f} kN")
        sections.append((row['id']+' / products',lines))
    return report_files(sections,title='Gravity loads - DRAFT')
