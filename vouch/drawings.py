"""Drawing views from one source of solids, in metres. Page coordinates in mm."""
from html import escape
from io import BytesIO
from math import tan,radians
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.colors import HexColor
from .typography import BODY
from ._exchange_geometry import solids
from .intake import Review

# Print convention. A2 layout and line widths in millimetres.
MM=72/25.4
PAGE=(594,420)
INK='#192d3a'
DIM='#365972'
FILL='#c8dae4'
PAPER='#ffffff'
LINE={'cut':.56,'edge':.28,'dimension':.20,'grid':.15}


def hull(points):
    """Monotone chain, omitting points collinear with a side."""
    pts=sorted(set((round(x,9),round(y,9)) for x,y in points))
    def half(seq):
        result=[]
        for p in seq:
            while len(result)>=2:
                a,b=result[-2:]
                if (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0])>1e-12:
                    break
                result.pop()
            result.append(p)
        return result
    return half(pts)[:-1]+half(reversed(pts))[:-1]


def cut(body,axis,at):
    """Intersect true extrusion edges with one axis plane and return the convex section."""
    vs=body.vertices()
    n=len(vs)//2
    edges=[(i,i+n) for i in range(n)]
    edges.extend((o+i,o+(i+1)%n) for i in range(n) for o in (0,n))
    def project(v):
        return [d for j,d in enumerate(v) if j!=axis]
    pts=[project(v) for v in vs if abs(v[axis]-at)<1e-9]
    for i,j in edges:
        a,b=vs[i],vs[j]
        if (a[axis]-at)*(b[axis]-at)<0:
            t=(at-a[axis])/(b[axis]-a[axis])
            pts.append(project([x+(y-x)*t for x,y in zip(a,b)]))
    return hull(pts)


def views(model):
    p=model['params']
    w,l=p['width'],p['length']
    x0,x1=model['bounds']['west'],model['bounds']['east']
    bodies=solids(model)
    # Paths store ids for browser picking and separate cut edges from projected edges.
    plan,section,elevation,roof=[],[],[],[]
    def record(target,b,pts,style):
        if len(pts)>=3:
            target.append(dict(id=b.id,points=pts,style=style))
    for b in bodies:
        typ=b.element['type']
        vs=b.vertices()
        if typ in ('slab','footing'):
            record(plan,b,hull((x,y) for x,y,z in vs),'edge')
        if typ in ('column','wall'):
            record(plan,b,cut(b,2,min(1,p.get('height',2)/2)),'cut')
        if typ in ('roof','rafter'):
            record(roof,b,hull((x,y) for x,y,z in vs),'edge')
        record(section,b,cut(b,0,x1-p.get('bay',l/2)),'cut')
        if typ in ('slab','roof') or max(x for x,y,z in vs)>=x1-1e-6:
            record(elevation,b,hull((y,z) for x,y,z in vs),'edge')
    result=[]
    for code,title,paths,u,v,a,b in [
        ('GA-01','Floor plan',plan,x0,0,l,w),
        ('GA-02','Roof framing',roof,x0,0,l,w),
        ('GA-03','East elevation',elevation,0,0,w,p.get('height',0)),
        ('GA-04','Section A-A',section,0,0,w,p.get('height',0))]:
        if not paths:
            continue
        dims=[('h',u,v,a)]
        if b:
            dims.append(('v',u,v,b))
        guides=[]
        if code in ('GA-01','GA-02'):
            for frame in model['frames']:
                guides.append((frame['x'],frame['id']))
        pts=[pt for path in paths for pt in path['points']]
        X,Y=zip(*pts)
        den=next((d for d in [10,20,25,50,75,100,125,150,200,250,500,1000,2000,5000,10000,50000]
                  if (max(X)-min(X))*1000/d<=465 and (max(Y)-min(Y))*1000/d<=280),None)
        if not den:
            raise Review('Sheet extents too large')
        mid=((max(X)+min(X))/2,(max(Y)+min(Y))/2)
        result.append(dict(code=code,title=title,paths=paths,dimensions=dims,
                           guides=guides,scale=den,centre=mid))
    return result


def render(view,model,rev,c):
    """One layout for both PDF and SVG. Coordinates in page mm from the bottom left."""
    den=view['scale']
    k=1000/den
    def xy(x,y):
        return 300+(x-view['centre'][0])*k,220+(y-view['centre'][1])*k
    svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="594mm" height="420mm" viewBox="0 0 594 420">',
         f'<rect width="594" height="420" fill="{PAPER}"/>']
    c.scale(MM,MM)
    def text(x,y,msg,size=4,centre=False):
        msg=str(msg)
        anchor='middle' if centre else 'start'
        svg.append(f'<text x="{x}" y="{420-y}" font-family="Inter,Arial,sans-serif" font-size="{size}" '
                   f'text-anchor="{anchor}" fill="{INK}">{escape(msg)}</text>')
        c.setFont(BODY,size)
        c.setFillColor(HexColor(INK))
        (c.drawCentredString if centre else c.drawString)(x,y,msg)
    def line(points,style='edge',closed=False,uid=''):
        colour=DIM if style in ('dimension','grid') else INK
        shade={'door':'#516982','window':'#93c6e4','slab':'#c8dae4','roof':'#9cafc1'}.get(style)
        fill=shade or (FILL if closed and style=='cut' else 'none')
        if shade:
            colour='none'
        coords=' '.join(f'{x:.5f},{420-y:.5f}' for x,y in points)
        tag='polygon' if closed else 'polyline'
        dash=' stroke-dasharray="4 2"' if style=='grid' else ''
        svg.append(f'<{tag} data-element="{escape(uid)}" points="{coords}" stroke="{colour}" '
                   f'stroke-width="{LINE.get(style,0)}" fill="{fill}"{dash}/>')
        c.setLineWidth(LINE.get(style,0))
        c.setStrokeColor(HexColor(INK if shade else colour))
        c.setDash([4,2] if style=='grid' else [])
        c.setFillColor(HexColor(shade or FILL))
        path=c.beginPath()
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        if closed:
            path.close()
        c.drawPath(path,stroke=int(not shade),fill=int(fill!='none'))
    line([(10,10),(584,10),(584,410),(10,410)],closed=True)
    line([(10,44),(584,44)])
    for x in (310,446,516):
        line([(x,10),(x,44)])
    text(18,29,'VOUCH   /   '+view['title'].upper(),7)
    text(18,17,'Review only. No construction or fabrication approval.')
    text(317,30,'PROJECT  '+str(model['project_id'])[:24])
    text(317,17,'Dimensions in mm   /   A2 at 100%')
    text(453,30,'SCALE  1:'+str(den))
    text(453,17,'REV  '+str(rev))
    text(525,22,view['code'],8)
    text(22,396,view.get('legend','Cut edges shaded   /   Projected edges thin   /   Grid dashed'))
    p=model.get('params',{})
    if 'pitch' in p and view['code']!='GA-01':
        text(480,396,f"Roof pitch {p['pitch']:g} deg")
    for x,name in view['guides']:
        a,b=xy(x,0)
        top=xy(x,p['width'])[1]
        line([(a,b-5),(a,top+9)],'grid')
        if p['bay']*k>=14:
            text(a,top+12,name,3.6,True)
    for path in view['paths']:
        line([xy(*pt) for pt in path['points']],path['style'],not path.get('open'),path['id'])
    if view['guides'] and view['code']=='GA-01':
        sx=model['bounds']['east']-p['bay']
        x,y=xy(sx,0)
        top=xy(sx,p['width'])[1]
        line([(x,y-9),(x,top+5)],'dimension')
        text(x+3,y-8,'A',4)
        text(x+3,top+5,'A   /   GA-04',4)
    for axis,u,v,dist in view['dimensions']:
        x,y=xy(u,v)
        label=f'{dist*1000:.2f}'.rstrip('0').rstrip('.')
        if axis=='h':
            low=min(xy(*pt)[1] for path in view['paths'] for pt in path['points'])-13
            line([(x,low),(x+k*dist,low)],'dimension')
            for a in (x,x+k*dist):
                line([(a,y),(a,low-3)],'dimension')
                line([(a-1.5,low-1.5),(a+1.5,low+1.5)],'edge')
            text(x+k*dist/2,low-6,label,4,True)
        else:
            left=x-18
            line([(left,y),(left,y+k*dist)],'dimension')
            for a in (y,y+k*dist):
                line([(x,a),(left-3,a)],'dimension')
                line([(left-1.5,a-1.5),(left+1.5,a+1.5)],'edge')
            text(left-13,y+k*dist/2,label,4,True)
    c.showPage()
    return ('\n'.join(svg)+'\n</svg>').encode()


def drawing_files(model,rev):
    buffer=BytesIO()
    c=Canvas(buffer,pagesize=tuple(d*MM for d in PAGE),invariant=1)
    c.setTitle('Vouch | Unissued general arrangement')
    data={v['code']+'.svg':render(v,model,rev,c) for v in views(model)}
    c.save()
    data['drawings.pdf']=buffer.getvalue()
    return data
