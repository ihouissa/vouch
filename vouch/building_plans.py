"""Local-axis review plans and size schedules. Drawing lengths come from the rebuilt model."""
from io import BytesIO
from reportlab.pdfgen.canvas import Canvas

from .typography import BODY
from .civil_geometry import bounds


def plans(study,rev):
    out = BytesIO()
    pdf = Canvas(out,pagesize=(842,595),invariant=True)
    navy,blue,grey = '#152D42','#1557A5','#D4E3F3'
    pdf.setTitle(f'Vouch | Building review R{rev}')
    def text(x,y,s,size=10,limit=750):
        while size>6 and pdf.stringWidth(s,BODY,size)>limit:
            size-=1
        while pdf.stringWidth(s,BODY,size)>limit:
            s=s[:-1]
        pdf.setFillColor(navy)
        pdf.setFont(BODY,size)
        pdf.drawString(x,y,s)
    for row,spec in zip(study['rows'],study['floors']):
        source = study['measurements'][spec['outline']]
        def frame(title):
            text(32,555,f"{row['id']}   {row['name']}    /    {title}",17,610)
            text(650,555,f"VOUCH    /    R{rev}    /    REVIEW",11,160)
            text(32,532,f"{source['file_name']}   /   Page {source['page']}   /   {source['subject']}   /   {spec['outline']}")
            text(32,27,'Review only. Do not scale. Check site placement, thickness, heights and all opening dimensions before use.')
            pdf.setStrokeColor(navy)
            pdf.line(32,516,810,516)
            pdf.line(32,48,810,48)
        frame('Floor plan')
        _,_,w,h = bounds(row['outline'])
        scale = min(472/w,358/h)
        x,y = 289-w*scale/2,282-h*scale/2
        def polygon(points,fill):
            path=pdf.beginPath()
            path.moveTo(x+points[0][0]*scale,y+points[0][1]*scale)
            for u,v in points[1:]:
                path.lineTo(x+u*scale,y+v*scale)
            path.close()
            pdf.setFillColor(fill)
            pdf.setStrokeColor(navy)
            pdf.drawPath(path,fill=1)
        polygon(row['outline'],grey)
        for poly in row['holes']:
            polygon(poly,'#FFFFFF')
        for flight in row.get('flights',[]):
            polygon(flight['points'],'#FFE3BF')
            a,b,c,d = flight['points']
            def line(p,q):
                pdf.line(x+scale*p[0],y+scale*p[1],x+scale*q[0],y+scale*q[1])
            def mix(p,q,t):
                return [(1-t)*v+t*w for v,w in zip(p,q)]
            pdf.setLineWidth(.5)
            for i in range(1,flight.get('risers',2)-1):
                t = i/(flight['risers']-1)
                line(mix(a,b,t),mix(d,c,t))
            end = mix(b,c,.5)
            pdf.setStrokeColor(blue)
            pdf.setLineWidth(1.2)
            line(mix(a,d,.5),end)
            for side in (b,c):
                line(mix(mix(a,d,.5),side,.8),end)
            pdf.setLineWidth(1)
        for room in row['rooms']:
            polygon(room['points'],'#B4DED2')
            a,b,c,d=bounds(room['points'])
            text(x+a*scale+3,y+(b+d)*scale/2,room['name'],9,max(1,(c-a)*scale-6))
        walls=spec['walls']
        groups = [(walls,row['runs'],'')] if walls else []
        groups.extend((p,p['runs'],p['mark']+'-') for p in row.get('partitions',[]))
        for group,runs,prefix in groups:
            for run in runs:
                i=int(run['id'].split('-W')[-1])
                a,b=run['start']
                dx,dy=run['direction']
                width=group['width']*.001*scale
                length=run['length']*scale
                pdf.saveState()
                pdf.transform(dx,dy,-dy,dx,x+a*scale,y+b*scale)
                pdf.setFillColor(navy)
                pdf.rect(0,0,length,width,stroke=0,fill=1)
                for cut in group['openings']:
                    if cut['wall']==i:
                        pdf.setFillColor(blue if cut['kind']=='window' else '#FFFFFF')
                        pdf.rect(cut['offset']*scale,0,cut['width']*scale,width,stroke=0,fill=1)
                text(length/2-7,-12,f'{prefix}W{i}',7 if prefix else 9)
                pdf.restoreState()
        text(45,68,f"Drawing axes    /    Overall {w:.4f} x {h:.4f} m    /    White = void or doorway    /    Blue = window",9)
        lines = [
            'Placement and quantities',
            f"Top {spec['top']:g} m   /   rotation {spec['angle']:g} degrees",
            f"Origin X {spec['x']:g} m   /   Y {spec['y']:g} m",
            f"{spec['material']}   /   {spec['thickness']:g} mm",
            f"Gross slab     {row['gross']:.4f} m²", f"Openings     {row['void']:.4f} m²",
            f"Net slab         {row['net']:.4f} m²", f"Volume         {row['volume']:.4f} m³",
            f"Outer walls    {row['wall_area']:.4f} m²",
            f"Partitions    {row.get('partition_area',0):.4f} m²",
            f"Doors   {row['doors']}    /    Windows   {row['windows']}",
            f"Measured rooms   {len(row['rooms'])}",
            'Wall numbers run anticlockwise.',
            'Offsets start at the trimmed wall end.',
            'Room areas exclude unmarked space.',
            f"Flat roof    {row['roof']:.4f} m²",
            f"Ceilings     {row['ceiling']:.4f} m²"]
        for i,line in enumerate(lines):
            text(567,475-24*i,line,13 if i==0 else 10,236)
        pdf.showPage()
        rows=[]
        for f in row.get('flights',[]):
            rows.append(f"{f['id']}    /    From {f['lower']} uphill {f['direction']}    /    "
                        f"Rise {f['rise']:.4f} m    /    Run {f['run']:.4f} m    /    Width {f['width']:.4f} m")
            detail = (f"{f['risers']} risers of {f['riser']:.4f} m, going {f['going']:.4f} m"
                      if f['kind']=='stair' else f"Gradient 1 in {f['gradient']:.4f}")
            rows.append(f"{detail}    /    {f['material']} solid to base {f['volume']:.4f} m³")
            if f['rise']>=f['run']:
                rows.append('Steep flight. Rise equals or exceeds run. Review the opening and levels before use.')
            rows.append('Check headroom, landings, guards, access and structural support separately.')
        for group,runs,prefix in groups:
            if prefix:
                rows.append(f"Partitions   /   {group['name']}   /   {group['area']:.4f} m² net face")
            rows.append(f"{group['material']}   /   {group['width']:g} mm wide   /   {group['height']:g} m high")
            for run in runs:
                index=int(run['id'].split('-W')[-1])
                rows.append(f"{prefix}W{index}     Length {run['length']:.4f} m     /     Start XY {run['start'][0]:.4f}, {run['start'][1]:.4f} m")
                for cut in group['openings']:
                    if cut['wall']==index:
                        rows.append(f"    {prefix}W{index}   O{cut['id']}   {cut['kind']}    /    {cut['width']:g} x {cut['height']:g} m    /    Offset {cut['offset']:g} m    /    Sill {cut['sill']:g} m")
        for kind in ('roof','ceiling'):
            if layer:=spec.get(kind):
                rows.append(f"{kind.title()}    /    {layer['material']}    /    {layer['thickness']:g} mm")
        for room in row['rooms']:
            rows.append(f"{room['id']}     {room['name']}    /    {room['area']:.4f} m²    /    Clear height {room['height']:g} m")
        for i in range(0,len(rows),20):
            frame('Wall, opening and room schedule')
            for n,line in enumerate(rows[i:i+20]):
                text(40,487-22*n,line)
            pdf.showPage()
    pdf.save()
    return out.getvalue()


def section(model,rev,axis,at):
    """Intersect convex material pieces, ignoring the empty volume of each space and opening."""
    import base64
    from ._exchange_geometry import solids
    from .civil_geometry import area, number, require
    from .drawings import cut, render, MM, PAGE
    require(axis in ('X','Y','Z'),'Choose an X, Y or Z section')
    index = 'XYZ'.index(axis)
    bodies = [body for body in solids(model) if body.element['type']!='space']
    coordinates = [pt[index] for body in bodies for pt in body.vertices()]
    lo,hi = min(coordinates),max(coordinates)
    at = (lo+hi)/2 if at is None else number(at,'Cut position (m)',lo,hi)
    paths,quantities = [],{}
    # At a shared boundary use the positive side. At the high outer face use the negative side.
    high = abs(hi-at)<1e-9
    for body in bodies:
        for part in body.parts():
            values = [pt[index] for pt in part.vertices()]
            if (high and min(values)>=at-1e-9) or (not high and max(values)<=at+1e-9):
                continue
            if min(values)>at+1e-9 or max(values)<at-1e-9:
                continue
            points = cut(part,index,at)
            if len(points)<3 or area(points)<=1e-10:
                continue
            paths.append(dict(id=body.id,points=points,style='cut'))
            quantities[body.id] = quantities.get(body.id,0.)+area(points)
    require(paths,'This plane misses the physical model. Try another position.')
    x,y,u,v = bounds([pt for path in paths for pt in path['points']])
    scales = [1,2,5,10,20,25,50,75,100,125,150,200,250,500,1000,2000,5000,10000,50000]
    denominator = next((n for n in scales if (u-x)*1000/n<=465 and (v-y)*1000/n<=280),None)
    require(denominator,'Section too large for the review sheet')
    axes = 'XYZ'.replace(axis,'')
    view = dict(code='S-'+axis,title=f'{axes} section   /   {axis} = {at:.6f} m',
                paths=paths,scale=denominator,centre=[(x+u)/2,(y+v)/2],guides=[],
                dimensions=[('h',x,y,u-x),('v',x,y,v-y)],
                legend=f'World {axes[0]} horizontal, {axes[1]} vertical   /   Material cut only   /   '
                       'Internal edges may show subdivisions   /   Fills indicative')
    out = BytesIO()
    pdf = Canvas(out,pagesize=tuple(d*MM for d in PAGE),invariant=1)
    pdf.setTitle(f'Vouch | Review section R{rev}')
    svg = render(view,model,rev,pdf)
    pdf.save()
    return dict(axis=axis,at=at,range=[lo,hi],axes=axes,scale=denominator,parts=quantities,
                svg=base64.b64encode(svg).decode(),pdf=base64.b64encode(out.getvalue()).decode())
