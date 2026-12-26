"""Read-only building questions. Answer only explicit intents with archived evidence."""
from contextlib import closing
from math import fsum
import re

from ._stock_common import _keys
from .building_programme import _db, _load, _study
from .civil_geometry import label, require
from .intake import Review

METRICS = {
    'net slab area':('net','m²','Net floor slab area after slab openings'),
    'gross slab area':('gross','m²','Slab area before openings'),
    'slab openings':('void','m²','Area of slab openings'),
    'slab volume':('volume','m³','Net slab volume'),
    'concrete in slabs':('concrete','m³','Net volume of slabs labelled Concrete'),
    'wall area':('wall_area','m²','Net perimeter wall area, one face'),
    'partition area':('partition_area','m²','Net partition area, one face'),
    'roof area':('roof','m²','Flat roof area'),
    'ceiling area':('ceiling','m²','Selected room ceilings'),
    'doors':('doors','each','Modelled doors'),
    'windows':('windows','each','Modelled windows'),
    'stair volume':('stair','m³','Solid stair volume'),
    'ramp volume':('ramp','m³','Solid ramp volume'),
    'rooms':('rooms','each','Measured room spaces'),
}
ALIASES = {'net floor area':'net slab area','slab area':'net slab area','floor area':'net slab area',
           'gross floor area':'gross slab area','area of slab openings':'slab openings',
           'exterior wall area':'wall area','perimeter wall area':'wall area','internal wall area':'partition area',
           'concrete is in the slabs':'concrete in slabs','concrete is in slabs':'concrete in slabs',
           'concrete in the slabs':'concrete in slabs','concrete':'concrete in slabs',
           'concrete do we need':'concrete in slabs','concrete is there':'concrete in slabs'}


def _value(row,spec,metric):
    if metric=='rooms':
        return len(row['rooms'])
    if metric=='concrete':
        return row['volume'] if spec['material'].casefold()=='concrete' else 0
    return row.get(metric,0)


def _floor(study,name):
    if not name:
        return list(zip(study['rows'],study['floors']))
    rows=[(r,f) for r,f in zip(study['rows'],study['floors']) if name in
          (r['id'].casefold(),'level '+str(f['id']),' '.join(r['name'].casefold().split()))]
    require(len(rows)==1,'Use a unique level name or ID from this revision')
    return rows


def _parts(row,metric,products):
    walls={run['id'] for run in row['runs']}
    for key in row['ids']:
        e=products[key]
        kind=e['type']
        if ((kind=='slab' and metric in ('volume','net','gross','void','concrete')) or
            (kind=='wall' and metric==('wall_area' if key in walls else 'partition_area')) or
            (kind=='space' and metric=='rooms') or
            (kind in ('door','window') and metric==kind+'s') or
            (kind in ('roof','ceiling','stair','ramp') and metric==kind)):
            yield key


def _quantity(text):
    query=re.fullmatch(r'(?:(?:what is|show|how many|how much) )?(?:the )?(.+?)(?: are there)?(?: (?:on|for|at) (.+))?',text)
    name=ALIASES.get(query[1],query[1]) if query else None
    if name not in METRICS:
        raise Review('Unsupported question. Ask for a listed quantity, part, planned date or revision change.')
    return name,query[2]


def _measure(study,index,name,level):
    metric,unit,title=METRICS[name]
    values=[]
    rows=[]
    keys=[]
    for row,spec in _floor(study,level):
        value=_value(row,spec,metric)
        values.append(value)
        rows.append(dict(label=f"{row['id']} · {row['name']}",value=f'{value:g} {unit}' if unit=='each' else f'{value:,.6f} {unit}'))
        if metric!='concrete' or value:
            keys.extend(_parts(row,metric,index))
    total=fsum(values)
    number=f'{total:g}' if unit=='each' else f'{total:,.6f}'.rstrip('0').rstrip('.')
    return f'{title} · {number} {unit}',rows,keys


def ask(folder,pack,rev,data):
    _keys(data,'question','part')
    text=' '.join(label(data['question'],'Question',300).casefold().rstrip('?.').split())
    study=_study(folder,pack,rev)
    index={p['id']:p for p in study['model']['elements']}
    part=data['part']
    require(part is None or isinstance(part,str) and part in index,'Choose a part from this revision')
    def answer(summary,rows,keys,**extra):
        refs=sorted({ref for k in keys for ref in index[k]['sources']})
        citations=[{k:study['measurements'][ref][k] for k in
                    ('ref','file','file_name','page','receipt','mark','subject','scale')} for ref in refs]
        return dict(rev=rev,summary=summary,rows=rows,parts=keys,sources=citations,
                    scope='Measured outlines come from marked drawings. Levels, materials, heights and openings are model inputs.',
                    **extra)
    def identify(token):
        if token in ('this','this part','the selected part'):
            require(part,'Select a model part first')
            return part
        match=[k for k in index if k.casefold()==token]
        require(len(match)==1,'Enter an exact part ID from this revision')
        return match[0]
    if text.startswith('compare '):
        from .building_impact import alternatives
        result = alternatives(folder,pack,rev,study,text,part)
        valid = sum('error' not in c for c in result['choices'])
        return answer(f"R{rev} · {valid} of {len(result['choices'])} alternatives calculated",[],result['parts'],
                      alternatives=result['choices'],baseline=result['baseline'],
                      basis='Each option uses the same saved model. Prices are NZD excluding GST. '
                            'Check the latest rates and dates again in preview. No changes saved.')
    if text in ('export deliverables','download review package','export the review package'):
        from .building_handoff import snapshot
        info = snapshot(folder,pack,rev)
        rows = [dict(label='Model',value='IFC, GLB, plans and quantities')]
        for key,prefix in [('estimate','E'),('programme','P'),('gravity','G'),('review','#'),('progress','#')]:
            rows.append(dict(label=key.title(),value=prefix+str(info[key]) if info[key] else 'None saved'))
        return answer(f'R{rev} · Draft review package',rows,[],handoff=info,
                      basis='Includes saved records and reviewer names. Keep this draft for internal review.')
    sequence = re.fullmatch(r'(?:show |what is )?(?:the )?construction sequence(?: in p([1-9][0-9]{0,5}))?',text)
    if sequence:
        with closing(_db(folder,pack)) as db:
            plan = _load(db,pack,rev,int(sequence[1]) if sequence[1] else None)
        require(plan,'Save a programme on this revision before asking for the sequence')
        tasks = sorted(plan['tasks'],key=lambda t:(t['start'],t['end'],t['id']))
        rows = [dict(label=t['id']+' · '+t['crew'],value=t['start']+' to '+t['end']+
                     (' · critical' if t['critical'] else '')) for t in tasks]
        return answer(f"Planned P{plan['version']} · {len(tasks)} activities",rows,
                      [uid for t in tasks for uid in t['parts']],programme=plan['version'],
                      basis=plan['calendar']['source']+' '+plan['warning'])

    price = re.fullmatch(r'(?:what is |show )?(?:the )?(priced subtotal|unpriced items|cost of (.+?)) in e([1-9][0-9]?)',text)
    if price:
        from .building_costs import records
        version = int(price[3])
        event = records(folder,pack,rev,version=version)
        estimate = event['estimate']
        def money(value):
            return 'Unpriced' if value is None else f"NZD {value:,.2f}"
        basis = event['source']+' · '+estimate['warning']
        if price[2] and not re.fullmatch(r'(?:this|this part|the selected part|l[0-9]+-[a-z0-9-]+)',price[2]):
            name,level = _quantity(price[2])
            require(name not in ('slab openings','gross slab area','rooms'),
                    'No separate price for that quantity. Ask for the net slab area or a model part.')
            _,_,keys = _measure(study,index,name,level)
            require(keys,'No matching products to price in this revision')
            products = {p['id']:p for row in estimate['rows'] for p in row['parts']}
            amounts = [products.get(key,{}).get('amount') for key in keys]
            priced = [value for value in amounts if value is not None]
            title = 'Priced subtotal '+money(fsum(priced)) if priced else 'No priced products'
            return answer(f"E{version} · {price[2]} · {title} · {len(keys)-len(priced)} unpriced",
                          [dict(label=key,value=money(value)) for key,value in zip(keys,amounts)],keys,
                          basis='Full product amounts for the matching items. '+basis,estimate=version,quantity=price[2])
        if price[2]:
            key = identify(price[2])
            found = next(((r,p) for r in estimate['rows'] for p in r['parts'] if p['id']==key),None)
            require(found,'No cost line for this product')
            row,product = found
            lines = [dict(label=row['code'],value=row['name']),
                     dict(label='Product quantity',value=f"{product['quantity']:.6f} {row['unit']}"),
                     dict(label='Rate',value='Unpriced' if row['rate'] is None else f"NZD {row['rate']} per {row['unit']}"),
                     dict(label='Whole line',value=money(row['amount']))]
            return answer(f"E{version} · {key} · {money(product.get('amount'))}",lines,[key],
                          basis=basis,estimate=version)
        missing = price[1]=='unpriced items'
        items = [r for r in estimate['rows'] if (r['amount'] is None)==missing]
        title = '' if missing else 'Priced subtotal '+money(estimate['subtotal'])+' · '
        return answer(f"E{version} · {title}{len(estimate['missing'])} unpriced lines",
                      [dict(label=r['code']+' · '+r['name'],value=money(r['amount'])) for r in items],
                      [p['id'] for row in items for p in row['parts']],basis=basis,estimate=version)

    load = re.fullmatch(r'(?:what is |show )?(?:the )?(mass|self-weight|dead load|imposed load|combined load)'
                        r'(?: (on|of|for) (.+?))? in g([1-9][0-9]?)',text)
    if load:
        from .building_loads import records
        version = int(load[4])
        report = records(folder,pack,rev,version=version)['report']
        inputs = report['inputs']
        field = {'mass':'mass','self-weight':'weight','dead load':'dead',
                 'imposed load':'imposed','combined load':'combined'}[load[1]]
        unit = 'kg' if field=='mass' else 'kN'
        rows,keys,values = [],[],[]
        def add(name,row):
            values.append(row[field])
            rows.append(dict(label=name,value=f"{row[field]:,.6f} {unit}"))
        if load[2] in ('of','for'):
            key = identify(load[3])
            item = next((p for r in report['rows'] for p in r['parts'] if p['id']==key),None)
            require(item,'This part is excluded from the gravity inventory')
            add(key,item)
            keys.append(key)
            rows.append(dict(label=item['material'],value=f"{inputs['densities'][item['material']]:g} kg/m³"))
            rows.append(dict(label='Solid volume',value=f"{item['volume']:.6f} m³"))
            if item['surface']:
                rows.append(dict(label='Loaded area',value=f"{item['surface']:.6f} m²"))
        else:
            selected = {r['id'] for r,_ in _floor(study,load[3])}
            for row in report['rows']:
                if row['id'] in selected:
                    add(row['id'],row)
                    keys.extend(p['id'] for p in row['parts'])
        factors = inputs['factors']
        return answer(f"G{version} · {load[1].capitalize()} · {fsum(values):,.6f} {unit}",rows,keys,
                      gravity=version,basis=f"{inputs['source']} · Gravity {inputs['gravity']:g} m/s². "
                      f"Combined = {factors['dead']:g} × dead + {factors['imposed']:g} × imposed. "
                      +report['warning'])

    info=re.fullmatch(r'(?:describe|show sources for|what is|where did) (this|this part|the selected part|l[0-9]+-[a-z0-9-]+)(?: made of| come from)?',text)
    if info:
        key=identify(info[1])
        e=index[key]
        detail=[dict(label='Local bounds',value=' × '.join(f'{v:g}' for v in e['size'])+' m')]
        for metric,value in e.get('quantities',{}).items():
            unit='m³' if metric.endswith('m3') else 'm²'
            detail.append(dict(label=metric.rsplit('_',1)[0].title(),value=f'{value:,.6f} {unit}'))
        return answer(f"{key} · {e['type']} · {e.get('material','Reference space')}",detail,[key])

    when=re.fullmatch(r'when (?:is|does|will) (this|this part|the selected part|l[0-9]+-[a-z0-9-]+|the programme|the project)(?: due| scheduled| start| finish)(?: in p([1-9][0-9]{0,5}))?',text)
    if when:
        with closing(_db(folder,pack)) as db:
            plan=_load(db,pack,rev,int(when[2]) if when[2] else None)
        require(plan,'Save a programme on this revision before asking for dates')
        all_work=when[1] in ('the programme','the project')
        key=None if all_work else identify(when[1])
        tasks=[t for t in plan['tasks'] if all_work or key in t['parts']]
        require(tasks,'Reference spaces have no construction date')
        rows=[dict(label=t['id']+' · '+t['crew'],value=t['start']+' to '+t['end']) for t in tasks]
        return answer(f"Planned P{plan['version']} · {min(t['start'] for t in tasks)} to {max(t['end'] for t in tasks)}",
                      rows,[uid for t in tasks for uid in t['parts']] if all_work else [key],
                      basis=plan['calendar']['source'])

    compare=re.fullmatch(r'what (?:has )?changed (?:since|from) r([1-9][0-9]{0,6})',text)
    if compare:
        prior=int(compare[1])
        require(prior<rev,'Choose a revision earlier than the open building')
        old=_study(folder,pack,prior)
        previous={p['id']:p for p in old['model']['elements']}
        keys=[k for k,e in index.items() if e!=previous.get(k)]
        removed=sorted(previous.keys()-index.keys())
        rows=[]
        for metric,unit,name in METRICS.values():
            def total(model):
                return fsum(_value(row,spec,metric) for row,spec in _floor(model,None))
            a,b=total(old),total(study)
            if abs(a-b)>1e-8:
                rows.append(dict(label=name,value=f'{a:,.6f} → {b:,.6f} {unit} ({b-a:+,.6f})'))
        return answer(f"R{prior} to R{rev} · {len(keys)} new or changed model parts · {len(removed)} removed",
                      rows,keys,removed=removed,basis='Compares model parts by ID and net quantity totals. Names and planning changes are excluded.')

    name,level = _quantity(text)
    title,rows,keys = _measure(study,index,name,level)
    return answer(title,rows,keys,quantity=name+(' on '+level if level else ''))
