"""Rebuild physical elements from a resolved set of warehouse dimensions."""
import math
from collections import defaultdict
from .intake import Review
from .analysis import warehouse_analysis

XYZ = [[1,0,0],[0,1,0],[0,0,1]]
YZX = [XYZ[1],XYZ[2],XYZ[0]]


def validate(p):
    for key,value in p.items():
        if isinstance(value,str):
            continue
        if (type(value) not in (int,float) or not math.isfinite(value) or
                value < 0 or (value==0 and key not in ('pitch','line_load','overhang','opening_offset'))):
            raise Review('Invalid '+key)
    for key in ('length','width','thickness'):
        if key not in p or type(p[key]) not in (float,int) or not 0<p[key]<=10000:
            raise Review('Missing or invalid '+key)
    if p.get('penetrations')!='none':
        raise Review('Confirm slab penetrations before computing a uniform slab')
    if p.get('pitch',0)>=89:
        raise Review('Pitch must be below 89 degrees')
    if 'bay' in p:
        count=p['length']/p['bay']
        if not 1<=count<=2000 or abs(count-round(count))>1e-7:
            raise Review('Expected 1 to 2000 whole equal bays')
    if 'opening_width' in p and 'opening_offset' in p:
        if p['opening_offset']+p['opening_width']>p['width']:
            raise Review('Opening exceeds east wall width')
    if 'opening_height' in p and 'height' in p and p['height']<p['opening_height']:
        raise Review('Opening exceeds eaves height')


def build(intake, project_id, edits=None):
    if intake['issues']:
        raise Review(' / '.join(intake['issues']))
    p={**intake['params'],**(edits or {})}
    validate(p)
    elements, warnings, totals = [],list(intake['warnings']),defaultdict(list)
    frames=[]
    L,W,T = (p[k] for k in ('length','width','thickness'))
    east=intake['params']['length']
    west=east-L  # Maintain survey coordinates when extending towards the west.
    def need(name,keys):
        missing=sorted(set(keys.split())-p.keys())
        if missing:
            warnings.append(name+' omitted. Missing '+', '.join(missing))
        return not missing

    def put(uid,kind,material,origin,size,keys,quantities,axes=XYZ,**extra):
        if not all(math.isfinite(d) and d>0 for d in size):
            raise Review('Invalid solid '+uid)
        if not material:
            warnings.append('Unknown material for '+uid)
        sources=sorted(set(keys.split()).intersection(p))
        for metric,v in quantities.items():
            totals[metric].append(v)
        elements.append(dict(id=uid,type=kind,material=material or 'unknown',
                             origin=origin,axes=axes,size=size,sources=sources,quantities=quantities,
                             basis='derived',**extra))
    put('slab','slab',p.get('concrete'),[west,0,-T],[L,W,T],
        'length width thickness penetrations concrete',
        {'slab_m2':L*W,'slab_m3':L*W*T,'slab_edge_form_m2':2*(L+W)*T})

    envelope='width height pitch roof_form ridge overhang'
    if need('Gable',envelope):
        if p['roof_form']!='gable' or p['ridge']!='length' or p['overhang']!=0:
            raise Review('Only a longitudinal gable without overhang is supported')
        H=p['height']
        angle=math.radians(p['pitch'])
        c,s=math.cos(angle),math.sin(angle)
        rise=W/2*math.tan(angle)
        slope=W/2/c
        def rotation(sign):
            return [[1,0,0],[0,c,sign*s],[0,-sign*s,c]]
        sides=[('south',0,0,1),('north',W/2,rise,-1)]
        if need('Roof', 'roof_thickness'):
            for side,y,z,sign in sides:
                put('roof-'+side,'roof',p.get('cladding'),[west,y,H+z],[L,slope,p['roof_thickness']],
                    envelope+' length cladding roof_thickness',{'roof_m2':L*slope},rotation(sign))
        if need('Walls','wall_thickness'):
            t=p['wall_thickness']
            wall='width height cladding wall_thickness'
            for name,y in [('south',-t),('north',W)]:
                put('wall-'+name,'wall',p.get('cladding'),[west,y,0],[L,t,H],
                    wall+' length',{'wall_m2':L*H})
            for name,x in [('east',east),('west',west-t)]:
                if rise:
                    put('gable-'+name,'wall',p.get('cladding'),[x,0,H],[W,rise,t],
                        wall+' length '+envelope,{'wall_m2':W*rise/2},YZX,
                        profile=[[0,0],[W,0],[W/2,rise]])
                sections=[('full',0,0,W,H)]
                if name=='east' and p.get('openings')!='none':
                    if not need('East wall','opening_height opening_offset opening_width'):
                        continue
                    off,w,h=(p[k] for k in ('opening_offset','opening_width','opening_height'))
                    sections=[('left',0,0,off,H),('right',off+w,0,W-off-w,H),('head',off,h,w,H-h)]
                for part,y,z,dy,dz in sections:
                    if dy>0 and dz>0:
                        put('wall-'+name+'-'+part,'wall',p.get('cladding'),[x,y,z],[dy,dz,t],
                            wall+' length opening_height opening_width opening_offset openings',
                            {'wall_m2':dy*dz},YZX,parent='end-'+name)
        frame=envelope+' length bay frame_width frame_depth frame_material mass_per_m'
        pads='pad_length pad_width pad_depth pads_per_column pad_top'
        plates='plate_width plate_length plate_thickness plates_per_column density'
        bolts='bolt_count bolt_edge bolt_diameter bolt_length'
        if need('Frames',frame):
            pad_ok=need('Pads',pads) and p['pad_top']=='soffit' and p['pads_per_column']==1
            plate_ok=need('Plates',plates) and p['plates_per_column']==1
            bolt_ok=plate_ok and need('Bolts',bolts)
            if bolt_ok and (p['bolt_count']!=4 or p['bolt_edge']<p['bolt_diameter']/2 or
                            2*p['bolt_edge']+p['bolt_diameter']>min(p['plate_width'],p['plate_length'])):
                raise Review('Unsupported or overlapping four-bolt layout')
            a,b=p['frame_width'],p['frame_depth']
            steel=p['frame_material']
            def member(length):
                return {'frame_m':length,'frame_kg':length*p['mass_per_m']}
            for i in range(round(L/p['bay'])+1):
                x=east-i*p['bay']
                fid=f'F{i:03}'
                frames.append({'id':fid,'x':x})
                for name,y,z,sign in sides:
                    root=f'{fid}-{name}'
                    cy=0 if sign==1 else W
                    put(root+'-column','column',steel,[x-a/2,cy-b/2,0],[a,b,H],
                        frame,member(H),parent=fid,representation='section envelope')
                    put(root+'-rafter','rafter',steel,[x-a/2,y+sign*s*b/2,H+z-c*b/2],
                        [a,slope,b],frame,member(slope),rotation(sign),parent=fid,
                        representation='section envelope')
                    location='length width bay thickness'
                    if pad_ok:
                        u,v,d=p['pad_length'],p['pad_width'],p['pad_depth']
                        put(root+'-pad','footing',p.get('concrete'),[x-u/2,cy-v/2,-T-d],
                            [u,v,d],location+' concrete '+pads,{'pads_m3':u*v*d,'pads_each':1},
                            parent=fid)
                    if plate_ok:
                        u,v,d=p['plate_length'],p['plate_width'],p['plate_thickness']
                        put(root+'-plate','plate',steel,[x-u/2,cy-v/2,0],[u,v,d],
                            location+' frame_material '+plates,{'plates_kg':u*v*d*p['density'],'plates_each':1},
                            parent=root+'-column')
                        if bolt_ok:
                            diameter,depth,edge=p['bolt_diameter'],p['bolt_length'],p['bolt_edge']
                            for j,(sx,sy) in enumerate([(1,1),(1,-1),(-1,-1),(-1,1)]):
                                put(root+'-bolt-'+str(j+1),'bolt',steel,
                                    [x+sx*(u/2-edge)-diameter/2,cy+sy*(v/2-edge)-diameter/2,d-depth],
                                    [diameter,diameter,depth],location+' frame_material '+plates+' '+bolts,
                                    {'bolts_each':1,'bolts_kg':math.pi*diameter**2/4*depth*p['density']},
                                    cylinder=True,parent=root+'-plate')
    analysis=warehouse_analysis(p)
    if frames:
        warnings.append('Member solids show section envelopes. Mass uses specified kg/m. '
                        'Base plates, anchor interfaces and member ends are untrimmed.')
    return dict(project_id=project_id,params=p,bounds={'west':west,'east':east},elements=elements,frames=frames,
                totals={k:round(math.fsum(v),9) for k,v in totals.items()},analysis=analysis,
                warnings=warnings,review_required=True)
