"""Measured quantities are never replaced with order allowances."""
from decimal import Decimal
from .intake import Review
from .price_check import totals

BILL = {
    'pads_m3':('Groundworks','Pad concrete'),
    'slab_edge_form_m2':('Formwork','Slab edge forms'),
    'slab_m3':('Concrete','Floor slab'),
    'frame_kg':('Steel','Portal steel'),
    'plates_kg':('Steel','Base plates, gross'),
    'bolts_each':('Steel','Anchors'),
    'roof_m2':('Envelope','Roof cover'),
    'wall_m2':('Envelope','External walls, net'),
}


def amount(x):
    if type(x) not in (float,int):
        raise Review('Expected a numeric rate component')
    d=Decimal(str(x))
    if not d.is_finite() or not 0<=d<=10**9:
        raise Review('Rate component outside supported range')
    return d


def unit_inputs(rate):
    """Map one validated build-up to the same inputs for pricing and file exchange."""
    wage=amount(rate.get('labour_rate',0))
    return dict(hours=amount(rate.get('labour_h',0)),charge=wage,wage=wage,
                mat=amount(rate['material'])*(1+amount(rate.get('waste',0))),
                out=amount(rate.get('plant_h',0))*amount(rate.get('plant_rate',0)))


def estimate(model,config=None):
    config=config or {}
    rates=config.get('rates',{})
    currency=config.get('currency')
    if rates and (currency not in ('NZD','AUD') or not config.get('basis')):
        raise Review('A rate source and NZD or AUD are required')
    if set(rates)-BILL.keys():
        raise Review('Unmapped rate items: '+', '.join(sorted(set(rates)-BILL.keys())))
    rows=[]
    lines=[]
    for metric,(trade,label) in BILL.items():
        if metric not in model['totals']:
            continue
        unit=metric.split('_')[-1]
        qty=amount(model['totals'][metric])
        parts=[{'id':e['id'],'quantity':e['quantities'][metric],'sources':e['sources']}
               for e in model['elements'] if metric in e['quantities']]
        if abs(sum(amount(e['quantity']) for e in parts)-qty)>Decimal('0.000001'):
            raise Review('Totals disagree with components for '+metric)
        row=dict(metric=metric,trade=trade,label=label,unit=unit,quantity=float(qty),
                 parts=parts,rate=None,cost=None)
        rows.append(row)
        line=dict(id=metric,qty=qty)
        lines.append(line)
        if metric not in rates:
            continue
        rate=rates[metric]
        if rate.get('unit')!=unit or 'material' not in rate:
            raise Review('Wrong unit or missing material rate on '+metric)
        if set(rate)-{'unit','material','waste','labour_h','labour_rate','plant_h','plant_rate'}:
            raise Review('Unknown rate component for '+metric)
        for resource in ('labour','plant'):
            h,r=resource+'_h',resource+'_rate'
            if (h in rate)!=(r in rate):
                raise Review('Supply both hours and hourly rate for '+resource)
        line.update(unit_inputs(rate))
        # Show the unrounded unit rate. The shared rules round only the extended line.
        unit_cost=line['mat']+line['hours']*line['wage']+line['out']
        row.update(labour_h=float(line['hours']*qty),plant_h=float(amount(rate.get('plant_h',0))*qty),
                   order_quantity=float(qty*(1+amount(rate.get('waste',0)))),
                   rate=float(unit_cost),build_up=rate)
    result=totals(dict(sections=[dict(lines=lines)]),{})
    for row,price in zip(rows,result['rows'],strict=True):
        if not price['lack']:
            row['cost']=float(price['sell'])
    subtotal=float(result['together']) if any(r['cost'] is not None for r in rows) else None
    bill=dict(rows=rows,currency=currency,unpriced=result['unpriced'],basis=config.get('basis'),
                priced_subtotal=subtotal,total=subtotal if result['complete'] else None,
                scope='Selected measured work only. No tax, margin, reinforcement, engineering or temporary works allowance.')
    if result['missing']:
        bill['missing']=result['missing']
    return bill
