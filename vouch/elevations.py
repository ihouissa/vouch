"""Orthographic exterior views of measured building solids. World +Y is drawing north."""
import base64
from collections import defaultdict
from io import BytesIO
from itertools import pairwise

from reportlab.pdfgen.canvas import Canvas

from ._exchange_geometry import solids
from .civil_geometry import Plane, area, bounds, clip, overlaps, pairs, require, split, subtract
from .drawings import hull, render, MM, PAGE

VIEWS = {'South':(0,-1),'East':(1,0),'North':(0,1),'West':(-1,0)}


def _faces(pieces, normal):
    """Each convex prism presents one or more straight front edges over a vertical interval."""
    nx,ny = normal
    for uid,kind,points in pieces:
        plan = hull((-ny*x+nx*y,nx*x+ny*y) for x,y,_ in points)
        levels = {round(z,9) for _,_,z in points}
        require(len(levels)==2 and len(plan)>=3,'Expected upright building pieces')
        bottom,top = sorted(levels)
        for (right,d1),(left,d0) in pairs(plan):
            if right-left<=1e-9:
                continue
            slope = (d1-d0)/(right-left)
            intercept = d0-slope*left
            yield (bottom,top,left,right,slope,intercept,uid,kind)


def _visible(faces):
    """Sweep each height band. Non-overlapping material forbids depth swaps inside a band cell."""
    events = defaultdict(list)
    for i,face in enumerate(faces):
        events[face[0]].append(i)
        events[face[1]].append(i)
    band = set()
    checks = 0
    for z,top in pairwise(sorted(events)):
        band.symmetric_difference_update(events[z])
        edges = defaultdict(list)
        for i in band:
            for endpoint in faces[i][2:4]:
                edges[endpoint].append(i)
        active = set()
        for x,right in pairwise(sorted(edges)):
            active.symmetric_difference_update(edges[x])
            if not active:
                continue
            checks += len(active)
            require(checks<=3000000,'Too many projected faces. Use a smaller study for elevations.')
            mid = (x+right)/2
            nearest = max(active,key=lambda i:(faces[i][4]*mid+faces[i][5],-i))
            _,_,_,_,slope,intercept,uid,kind = faces[nearest]
            yield (uid,kind,slope,intercept),x,z,right,top


def _surfaces(pieces,normal):
    """Use the fast vertical sweep for upright parts. Ramp faces have affine depth."""
    upright = [piece for piece in pieces if piece[1]!='ramp']
    for plane,x,y,u,v in _visible(list(_faces(upright,normal))):
        uid,kind,slope,intercept = plane
        yield uid,kind,[(x,y),(u,y),(u,v),(x,v)],Plane((0,0),intercept,slope,0)
    nx,ny = normal
    for uid,kind,points in pieces:
        if kind!='ramp':
            continue
        vertices = [(-ny*x+nx*y,z,nx*x+ny*y) for x,y,z in points]
        # Two triangular ends and the three faces along the extrusion.
        require(len(points)==6,'Expected a triangular solid ramp')
        for indices in ((0,2,1),(3,4,5),(0,1,4,3),(1,2,5,4),(2,0,3,5)):
            pts = [vertices[i] for i in indices]
            poly = [p[:2] for p in pts]
            if area(poly)>1e-9:
                yield uid,kind,poly,Plane.through(*pts[:3])


def _patches(pieces,normal):
    """Trim overlapping projections at their depth intersection before measuring area."""
    if not any(kind=='ramp' for _,kind,_ in pieces):
        yield from _surfaces(pieces,normal)
        return
    faces = [(uid,kind,p,d,bounds(p)) for uid,kind,p,d in _surfaces(pieces,normal)]
    ramps = [face for face in faces if face[1]=='ramp']
    require(len(faces)*len(ramps)<=1500000,'Too many ramp surfaces for this elevation')
    for uid,kind,poly,depth,box in faces:
        fragments = [poly]
        for other,_,mask,front,extent in faces if kind=='ramp' else ramps:
            if uid==other or not overlaps(box,extent):
                continue
            # Clip the mask to the half plane in which it is nearer to the viewer.
            nearer,_ = split(mask,lambda p:front(p)-depth(p))
            if nearer:
                fragments = [piece for fragment in fragments for piece in
                             (subtract(fragment,nearer) if clip(fragment,nearer) else [fragment])]
                require(len(fragments)<=4096,'Simplify the ramp elevation')
                if not fragments:
                    break
        for fragment in fragments:
            yield uid,kind,fragment,depth


def elevation(pieces,name):
    """Cancel matching edges in each visible plane so split opening meshes have no seams."""
    contours = defaultdict(set)
    projected = defaultdict(float)
    patches = []
    for uid,kind,poly,depth in _patches(pieces,VIEWS[name]):
        projected[uid] += area(poly)
        plane = (uid,kind,round(depth.east,7),round(depth.north,7),round(depth((0,0)),7))
        if kind in ('window','door','slab','roof'):
            patches.append(dict(id=uid,style=kind,points=poly))
        for (x,y),(u,v) in pairs(poly):
            if abs(u-x)+abs(v-y)<1e-9:
                continue
            horizontal = abs(u-x)>=abs(v-y)
            if not horizontal:
                x,y,u,v = y,x,v,u
            slope = (v-y)/(u-x)
            line = (horizontal,round(slope,8),round(y-slope*x,8))
            ends = (round(x,9),round(u,9))
            if ends[0]!=ends[1]:
                contours[plane,line].symmetric_difference_update(ends)
    require(projected,'No visible physical geometry')
    paths = []
    for (plane,(horizontal,slope,intercept)),ends in contours.items():
        points = iter(sorted(ends))
        for a,b in zip(points,points):
            coords = [(t,slope*t+intercept) for t in (a,b)]
            if not horizontal:
                coords = [(y,x) for x,y in coords]
            paths.append(dict(id=plane[0],points=coords,style='edge',open=True))
    x,y,u,v = bounds([p for path in paths for p in path['points']])
    den = next((n for n in [1,2,5,10,20,25,50,75,100,125,150,200,250,500,1000,2000,5000,10000,50000]
                if (u-x)*1000/n<=465 and (v-y)*1000/n<=280),None)
    require(den,'Elevation too large for the review sheet')
    return dict(code='E-'+name[0],title=name+' elevation',paths=patches+paths,guides=[],scale=den,
                projected=dict(projected),centre=[(x+u)/2,(y+v)/2],
                dimensions=[('h',x,y,u-x),('v',x,y,v-y)],
                legend='World +Y taken as north   /   Visible faces only   /   Blue windows, dark doors   /   Indicative fills')


def sheets(model,rev):
    pieces = [(body.id,body.element['type'],part.vertices()) for body in solids(model)
              if body.element['type']!='space' for part in body.parts()]
    out = BytesIO()
    pdf = Canvas(out,pagesize=tuple(d*MM for d in PAGE),invariant=1)
    pdf.setTitle(f'Vouch | Exterior elevations R{rev}')
    views = []
    for name in VIEWS:
        view = elevation(pieces,name)
        svg = render(view,model,rev,pdf)
        views.append(dict(name=name,scale=view['scale'],parts=view['projected'],
                          svg=base64.b64encode(svg).decode()))
    pdf.save()
    return dict(rev=rev,views=views,pdf=base64.b64encode(out.getvalue()).decode())
