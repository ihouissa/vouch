"""Measured quantities are never replaced with order allowances."""
from decimal import Decimal, ROUND_HALF_UP
from .intake import Review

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


def money(d):
    return float(d.quantize(Decimal('.01'),rounding=ROUND_HALF_UP))


def estimate(model,config=None):
    config=config or {}
    rates=config.get('rates',{})
    currency=config.get('currency')
    if rates and (currency not in ('NZD','AUD') or not config.get('basis')):
        raise Review('A rate source and NZD or AUD are required')
    if set(rates)-BILL.keys():
        raise Review('Unmapped rate items: '+', '.join(sorted(set(rates)-BILL.keys())))
    rows=[]
    unpriced=[]
    total=Decimal(0)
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
        if metric not in rates:
            unpriced.append(metric)
            continue
        rate=rates[metric]
        if rate.get('unit')!=unit or 'material' not in rate:
            raise Review('Wrong unit or missing material rate on '+metric)
        if set(rate)-{'unit','material','waste','labour_h','labour_rate','plant_h','plant_rate'}:
            raise Review('Unknown rate component for '+metric)
        waste=amount(rate.get('waste',0))
        unit_cost=amount(rate['material'])*(1+waste)
        for resource in ('labour','plant'):
            h,r=resource+'_h',resource+'_rate'
            if (h in rate)!=(r in rate):
                raise Review('Supply both hours and hourly rate for '+resource)
            hours=amount(rate.get(h,0))
            row[h]=float(hours*qty)
            unit_cost+=hours*amount(rate.get(r,0))
        cost=money(unit_cost*qty)
        row.update(order_quantity=float(qty*(1+waste)),rate=float(unit_cost),cost=cost,
                   build_up=rate)
        total+=Decimal(str(cost))
    return dict(rows=rows,currency=currency,unpriced=unpriced,basis=config.get('basis'),
                priced_subtotal=money(total) if len(unpriced)<len(rows) else None,
                total=money(total) if not unpriced and rows else None,
                scope='Selected measured work only. No tax, margin, reinforcement, engineering or temporary works allowance.')
