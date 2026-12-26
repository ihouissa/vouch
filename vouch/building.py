"""Build a local, editable storey model from calibrated drawing records."""
from math import cos, dist, fsum, radians, sin

from ._exchange_geometry import solid, transform
from ._stock_common import _keys
from .civil_geometry import (area, assert_area, bounds, clip, count, cross, intersect, label,
                             number, pairs, partition, require, ring, sequence, subtract)
from .exchange import clashes
from .building_flights import add_flights


def _rectangle(poly):
    x, y, u, v = bounds(poly)
    return len(poly) == 4 and set(poly) == {(x,y), (u,y), (u,v), (x,v)}


def _cut(outer, holes):
    parts = partition(outer)
    for hole in holes:
        require(not any(intersect(a,b,c,d) for a,b in pairs(outer) for c,d in pairs(hole)),
                'Each floor opening must be strictly inside its floor')
        before = fsum(map(area,parts))
        for cutter in partition(hole):
            parts = [piece for p in parts for piece in
                     (subtract(p,cutter) if clip(p,cutter) else [p])]
            require(len(parts) <= 512, 'Too many floor pieces. Simplify the outline or openings')
        assert_area(area(hole), before-fsum(map(area,parts)), 'Overlapping or outside opening')
    return parts


def _prism(key, kind, poly, z, height, place, axes, **kwargs):
    x,y,u,v = bounds(poly)
    item = dict(id=key, type=kind, origin=place(x,y,z), size=[u-x,v-y,height], axes=axes, **kwargs)
    if not _rectangle(poly):
        item['profile'] = [[a-x,b-y] for a,b in poly]
    return item


def _walls(spec, outer, level, place, sources, parts, *, room=None):
    """Butt joints. Horizontal runs span convex corners, verticals extend into re-entrant corners."""
    prefix = level['id']
    sides = set(range(1,len(outer)+1))
    if room:
        _keys(spec,'width','material','openings','sides')
        selected = sequence(spec['sides'],'Partition sides',1,4)
        sides = {count(i,'Partition side',1,4) for i in selected}
        require(len(sides)==len(selected),'Duplicate partition side')
        require(_rectangle(outer),'Partition walls need a rectangular room aligned with the drawing')
        prefix += '-'+room['mark']
        spec = dict(spec,height=room['height'])
    else:
        _keys(spec, 'height', 'width', 'material', 'openings')
    height = number(spec['height'], 'Wall height (m)', .1, 100)
    t = number(spec['width'], 'Wall width (mm)', 10, 2000)/1000
    material = label(spec['material'], 'Wall material', 80)
    cuts = sequence(spec['openings'], 'Wall openings', 0, 100)
    require(all(a[0]==b[0] or a[1]==b[1] for a,b in pairs(outer)),
            'Perimeter walls need right angles parallel to the drawing axes')
    walls = {}
    sizes = []
    for i,(a,b) in enumerate(pairs(outer)):
        if i+1 not in sides:
            continue
        length = dist(a,b)
        dx,dy = (b[0]-a[0])/length, (b[1]-a[1])/length
        start = end = 0
        if room:
            # The measured room is clear. Extend horizontal returns only at shared corners.
            if dx:
                start = -t if (i-1)%4+1 in sides else 0
                end = -t if (i+1)%4+1 in sides else 0
        elif dy:
            start = t if cross(outer[i-1],a,b)>0 else -t
            end = t if cross(a,b,outer[(i+2)%len(outer)])>0 else -t
        span = length-start-end
        require(span > .001, f'Wall {i+1} is too short for the corner joints')
        # Local X follows the edge, Y points up, Z points out to the external face.
        inset = 0 if room else t
        x,y = a[0]+dx*start-dy*inset, a[1]+dy*start+dx*inset
        foot = [(x,y),(x+dy*t,y-dx*t),(x+dx*span+dy*t,y+dy*span-dx*t),(x+dx*span,y+dy*span)]
        assert_area(span*t, fsum(area(clip(p,foot)) for p in parts), f'Wall {i+1} support')
        origin = place(x,y,level['elevation_m'])
        vx,vy,_ = place(dx,dy,0,vector=True)
        axes = [[vx,vy,0], [0,0,1], [vy,-vx,0]]
        key = f"{prefix}-W{i+1}"
        host = dict(id=key, type='wall', material=material, storey=level['id'], sources=sources,
                    origin=origin, axes=axes, size=[span,height,t], openings=[])
        walls[i+1] = host
        sizes.append(dict(id=key, length=span, start=[x+dy*t,y-dx*t], direction=[dx,dy]))
    fills = []
    for cut in cuts:
        _keys(cut,'id','wall','kind','offset','sill','width','height')
        index = count(cut['wall'], 'Wall number', 1, len(outer))
        require(index in walls, 'Move or delete the opening on the omitted partition side')
        host = walls[index]
        key = f"{prefix}-O{count(cut['id'], 'Opening number', 1, 999999)}"
        kind = cut['kind']
        require(kind in ('door','window','void'), 'Select a door, window or empty opening')
        w = number(cut['width'],'Opening width (m)', .001, 100)
        h = number(cut['height'],'Opening height (m)', .001, 100)
        u = number(cut['offset'],'Distance from wall start (m)', 0, host['size'][0]-w)
        v = number(cut['sill'],'Sill (m)', 0, height-h)
        require(kind!='door' or v==0, 'A door must start at the floor')
        opening = dict(id=key, origin=[u,v], size=[w,h], sources=sources)
        host['openings'].append(opening)
        if kind!='void':
            # A centred proxy locates the fill. Only its count is scheduled.
            depth = min(t, .04 if kind=='door' else .01)
            opening['filling'] = key+'-fill'
            fills.append(dict(id=opening['filling'], type=kind, material='Indicative '+kind,
                              storey=level['id'], axes=host['axes'], size=[w,h,depth], sources=sources,
                              origin=transform(host['origin'],host['axes'],[u,v,(t-depth)/2])))
    for item in walls.values():
        item['quantities'] = {'wall_m2':solid(item).area}
    return list(walls.values())+fills, sizes


def _floor(spec, areas):
    require(isinstance(spec,dict),'Select a floor')
    spec = {'roof':None,'ceiling':None,**spec}
    _keys(spec,'roof','ceiling','id','name','outline','holes','x','y','angle','top','thickness','material','walls','rooms',
          *(['flights'] if 'flights' in spec else []))
    uid = 'L'+str(count(spec['id'],'Floor number',1,999999))
    name = label(spec['name'],'Floor name',80)
    top = number(spec['top'],'Floor top (m)',-1000,10000)
    depth = number(spec['thickness'],'Slab thickness (mm)',1,5000)/1000
    material = label(spec['material'],'Slab material',80)
    level = dict(id=uid,name=name,elevation_m=top)
    ox,oy = [number(spec[k],k+' offset (m)',-10000,10000) for k in ('x','y')]
    theta = radians(number(spec['angle'],'Rotation (degrees)',-360,360))
    c,s = cos(theta),sin(theta)
    axes = [[c,s,0],[-s,c,0],[0,0,1]]
    def place(x,y,z,vector=False):
        return [c*x-s*y+(0 if vector else ox),s*x+c*y+(0 if vector else oy),z]

    key = label(spec['outline'],'Floor outline',80)
    require(key in areas, 'Choose a saved area in this pack')
    source = areas[key]
    x0,y0,*_ = bounds(source['points'])
    refs = {}
    def shape(k):
        label(k,'Measurement reference',80)
        require(k in areas and areas[k]['receipt']==source['receipt'],
                'Use one calibrated measurement set per floor')
        require(k not in refs,'Repeated area on this floor')
        refs[k] = areas[k]
        poly = ring([(x-x0,y-y0) for x,y in areas[k]['points']],areas[k]['subject'])
        assert_area(areas[k]['value'],area(poly),'Saved outline')
        return poly

    outer = shape(key)
    holes = [shape(k) for k in sequence(spec['holes'],'Floor openings',0,24)]
    parts = _cut(outer,holes)
    gross = area(outer)
    void = fsum(map(area,holes))
    net = gross-void
    assert_area(net,fsum(map(area,parts)),'Net slab')
    sources = list(refs)
    if _rectangle(outer) and all(map(_rectangle,holes)):
        host = _prism(uid+'-S1','slab',outer,top-depth,depth,place,axes,storey=uid,
                      material=material,sources=sources,openings=[])
        for k,hole in zip(spec['holes'],holes):
            x,y,u,v = bounds(hole)
            host['openings'].append(dict(id=uid+'-cut-'+areas[k]['mark'],origin=[x,y],
                                         size=[u-x,v-y], sources=[k]))
        slabs = [host]
    else:
        slabs = [_prism(f'{uid}-S{i}','slab',part,top-depth,depth,place,axes,storey=uid,
                         material=material,sources=sources) for i,part in enumerate(parts,1)]
    for item in slabs:
        body = solid(item)
        item['quantities'] = dict(slab_m2=body.area,slab_m3=body.volume)
    volume = fsum(item['quantities']['slab_m3'] for item in slabs)
    assert_area(net,volume/depth,'Model slab')
    elements = slabs[:]
    sizes = []
    if spec['walls'] is not None:
        walls,sizes = _walls(spec['walls'],outer,level,place,[key],parts)
        elements.extend(walls)
    def cover(kind,polys,z,ref,tag):
        layer = spec[kind]
        _keys(layer,'material','thickness')
        thickness = number(layer['thickness'],kind+' thickness (mm)',1,2000)/1000
        finish = label(layer['material'],kind+' material',80)
        for i,p in enumerate(polys,1):
            item = _prism(f'{uid}-{tag}-{i}',kind,p,z,thickness,place,axes,material=finish,
                          storey=uid,sources=[ref],quantities={kind+'_m2':area(p)})
            assert_area(area(p),solid(item).area,kind)
            elements.append(item)

    if spec['roof'] is not None:
        require(spec['walls'] is not None,'A flat roof needs perimeter wall heights')
        cover('roof',partition(outer),top+spec['walls']['height'],key,'roof')
    if spec['ceiling'] is not None:
        require(spec['rooms'],'Select a room before adding ceilings')
    rooms = []
    partitions = []
    for room in sequence(spec['rooms'],'Rooms',0,100):
        require(isinstance(room,dict),'Select a measured room')
        _keys(room,'area','height',*(['partition'] if 'partition' in room else []))
        k = room['area']
        poly = shape(k)
        height = number(room['height'],'Room height (m)',.1,100)
        require(len(partition(poly))==1,'Use convex room boundaries')
        assert_area(area(poly),fsum(area(clip(p,poly)) for p in parts),'Room on net slab')
        space = _prism(uid+'-room-'+refs[k]['mark'],'space',poly,top,height,place,axes,
                       sources=[k],storey=uid,quantities=dict(floor_m2=area(poly)))
        elements.append(space)
        if room.get('partition') is not None:
            wall = room['partition']
            mark = refs[k]['mark']
            pieces,runs = _walls(wall,poly,level,place,[k],parts,room=dict(height=height,mark=mark))
            elements.extend(pieces)
            partitions.append(dict(mark=mark,name=refs[k]['subject'],runs=runs,height=height,
                                   material=wall['material'],width=wall['width'],openings=wall['openings'],
                                   area=fsum(p['quantities']['wall_m2'] for p in pieces if p['type']=='wall'),
                                   doors=sum(p['type']=='door' for p in pieces),
                                   windows=sum(p['type']=='window' for p in pieces)))
        if spec['ceiling'] is not None:
            cover('ceiling',[poly],top+height,k,'ceiling-'+refs[k]['mark'])
        rooms.append(dict(id=space['id'],name=refs[k]['subject'],points=poly,area=area(poly),height=height))
    shell = [e for e in elements if e['id'].startswith((uid+'-W',uid+'-O'))]
    row = dict(id=uid,name=name,gross=gross,void=void,net=net,volume=volume,outline=outer,holes=holes,
               runs=sizes,rooms=rooms,wall_area=fsum(e['quantities']['wall_m2'] for e in shell
                                                  if e['type']=='wall'),
               doors=sum(e['type']=='door' for e in elements),
               windows=sum(e['type']=='window' for e in elements),ids=[e['id'] for e in elements])
    if partitions:
        row['partitions'] = partitions
        row['partition_area'] = fsum(p['area'] for p in partitions)
    for kind in ('roof','ceiling'):
        row[kind] = fsum(e['quantities'][kind+'_m2'] for e in elements if e['type']==kind)
    return level,elements,row,refs


def build(pack, floors, areas):
    model = dict(project_id=pack['id'],building=dict(name=pack['title']),storeys=[],elements=[])
    rows,used = [],{}
    for spec in sequence(floors,'Floors',1,40):
        level,elements,row,refs = _floor(spec,areas)
        require(all(level['id']!=p['id'] and level['name'].casefold()!=p['name'].casefold()
                    for p in model['storeys']),'Use unique floor numbers and names')
        model['storeys'].append(level)
        model['elements'].extend(elements)
        require(len(model['elements'])<=1500,'Use up to 1,500 model parts')
        rows.append(row)
        used.update(refs)
    add_flights(floors,rows,model,used)
    conflicts = clashes(model,include_spaces=True,max_candidates=50000)['issues']
    if conflicts:
        raise ValueError('Overlapping building parts. Check levels, walls and rooms near '+
                         ', '.join(conflicts[0]['elements']))
    totals = {k:fsum(row[k] for row in rows)
              for k in ('gross','void','net','volume','wall_area','doors','windows','roof','ceiling')}
    for kind in ('stair','ramp'):
        if any(kind in row for row in rows):
            totals[kind] = fsum(r.get(kind,0) for r in rows)
    if any('partitions' in r for r in rows):
        totals['partition_area'] = fsum(r.get('partition_area',0) for r in rows)
    return dict(model=model,floors=floors,rows=rows,totals=totals,measurements=used)
