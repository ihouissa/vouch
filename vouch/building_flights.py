"""Straight solid stairs and ramps inside measured openings. No access or strength checks."""
from math import cos, fsum, radians, sin

from ._exchange_geometry import solid
from ._stock_common import _keys
from .civil_geometry import area, assert_area, bounds, clip, count, label, number, partition, require, sequence


def _rotation(spec):
    a = radians(spec['angle'])
    return cos(a),sin(a)


def _flight(spec,row,other,base,data,hole,mark):
    kind = data['kind']
    require(kind in ('stair','ramp'),'Choose a straight stair or ramp')
    _keys(data,'kind','area','lower','width','material','direction',*(['risers'] if kind=='stair' else []))
    material = label(data['material'],'Flight material',80)
    rise = number(spec['top']-other['top'],'Rise from lower level (m)',.001,100)
    x,y,u,v = bounds(hole)
    require(len(hole)==4 and set(hole)=={(x,y),(u,y),(u,v),(x,v)},
            'Use a rectangular opening aligned with the plan')
    directions = {'+X':(1,0),'-X':(-1,0),'+Y':(0,1),'-Y':(0,-1)}
    direction = data['direction']
    require(isinstance(direction,str) and direction in directions,'Choose the uphill direction')
    dx,dy = directions[direction]
    run,span = (u-x,v-y) if dx else (v-y,u-x)
    width = number(data['width'],'Flight width (m)',.001,span+1e-9)
    width = min(width,span)
    c,s = _rotation(spec)
    def point(a,b):
        return [(x+u)/2+(a-run/2)*dx+b*dy,(y+v)/2+(a-run/2)*dy-b*dx]
    def world(a,b):
        px,py = point(a,b)
        return spec['x']+px*c-py*s,spec['y']+py*c+px*s
    def lower(a,b):
        wx,wy = world(a,b)
        px,py = wx-other['x'],wy-other['y']
        ca,sa = _rotation(other)
        return (px*ca+py*sa,py*ca-px*sa)
    corners = [(0,width/2),(run,width/2),(run,-width/2),(0,-width/2)]
    foot = [lower(a,b) for a,b in corners]
    def covered(ring):
        return fsum(area(clip(p,foot)) for p in partition(ring))
    support = covered(base['outline'])-fsum(covered(h) for h in base['holes'])
    assert_area(run*width,max(0.,support),
                'Flight needs a continuous lower slab. Check the lower openings and alignment. Base')
    key = f"{row['id']}-{kind}-{mark}"
    vx,vy = dx*c-dy*s,dx*s+dy*c
    axes = [[vx,vy,0],[0,0,1],[vy,-vx,0]]
    elements = []
    def prism(uid,start,length,height,**extra):
        item = dict(id=uid,type=kind,material=material,storey=row['id'],axes=axes,
                    origin=[*world(start,-width/2),other['top']],size=[length,height,width],
                    sources=list(dict.fromkeys([spec['outline'],data['area'],other['outline'],*other['holes']])),
                    **extra)
        item['quantities'] = {kind+'_m3':solid(item).volume}
        elements.append(item)
    report = dict(id=key,kind=kind,mark=mark,lower=base['id'],rise=rise,run=run,width=width,
                  direction=direction,material=material,points=[point(a,b) for a,b in corners])
    if kind=='stair':
        n = count(data['risers'],'Risers including the upper landing',2,100)
        going = run/(n-1)
        report.update(risers=n,riser=rise/n,going=going)
        for i in range(1,n):
            prism(f'{key}-{i}',(i-1)*going,going,rise*i/n)
    else:
        prism(key,0,run,rise,profile=[[0,0],[run,0],[run,rise]])
        report.update(gradient=run/rise)
    report.update(parts=[e['id'] for e in elements],
                  volume=fsum(e['quantities'][kind+'_m3'] for e in elements))
    return report,elements


def add_flights(floors,rows,model,areas):
    levels = {f['id']:(f,row) for f,row in zip(floors,rows)}
    for spec,row in zip(floors,rows):
        used = set()
        for data in sequence(spec.get('flights',[]),'Flights',0,24):
            require(isinstance(data,dict) and 'kind' in data,'Specify a stair or ramp')
            ref = data.get('area')
            require(ref in spec['holes'] and ref not in used,'Use one flight per measured upper opening')
            used.add(ref)
            hole = row['holes'][spec['holes'].index(ref)]
            lower = count(data.get('lower'),'Lower level',1,999999)
            require(lower in levels,'Choose an existing lower floor')
            report,parts = _flight(spec,row,*levels[lower],data,hole,areas[ref]['mark'])
            row.setdefault('flights',[]).append(report)
            row['ids'].extend(report['parts'])
            model['elements'].extend(parts)
            require(len(model['elements'])<=1500,'Use up to 1,500 model parts')
        if used:
            for kind in ('stair','ramp'):
                row[kind] = fsum(f['volume'] for f in row['flights'] if f['kind']==kind)
