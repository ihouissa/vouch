"""Original metric tender drawings. No production imports or embedded answer table."""
from io import BytesIO
from pathlib import Path
from math import tan, radians
from argparse import ArgumentParser
import subprocess
from reportlab.pdfgen.canvas import Canvas
from PIL import Image

MM = 72/25.4
SHEETS = {'A101':'Floor plan','A102':'Roof plan','A201':'East elevation',
          'A301':'Section A-A','S101':'Portal framing','S201':'Foundation detail',
          'G101':'Material specification','S301':'Connection detail'}


def drawing(sheet, *, length=30, width=20, bay=6, height=6, depth=150, pitch=10,
            rev=1, scale=True, scan=False, drawing_width=None, note='', omit=(), opening=True):
    buf = BytesIO()
    drawing_width = width if drawing_width is None else drawing_width
    denominator = {'S301': 5, 'S201': 20}.get(sheet, 100 if max(length,width)<=40 else 200)
    k = 1000*MM/denominator
    c = Canvas(buf, pagesize=(594*MM,420*MM), invariant=1)
    c.setTitle(SHEETS[sheet])
    c.setLineWidth(1.5)

    def text(x,y,value,sz=17):
        c.setFont("Helvetica",sz)
        c.drawString(x,y,str(value))

    def spec(lines):
        for i,value in enumerate(lines):
            if not any(value.startswith(v) for v in omit):
                text(1230,990-i*34,value,16)

    def rect(x,y,w,h):
        c.rect(x,y,w*k,h*k)

    text(70,1110,SHEETS[sheet].upper(),28)
    text(70,66,f'SHEET {sheet}   REV {rev}',20)
    text(70,32,'ORIGINAL STUDY   /   FOR TEST ONLY',14)
    text(1120,66,('SCALE 1:'+str(denominator)) if scale and sheet!='G101' else 'NOT TO SCALE',18)
    if note:
        text(90,135,note)
    x,y=132,245
    if sheet in ('A101','A102','S101'):
        rect(x,y,length,drawing_width)
        top = y+drawing_width*k
        end = x+length*k
        for i in range(round(length/bay)+1):
            gx = x+i*bay*k
            c.setLineWidth(.65)
            c.line(gx,y-15,gx,top+20)
            text(gx-4,top+32,i+1,13)
            if sheet=='S101':
                for gy in (y,top):
                    c.rect(gx-4,gy-4,8,8,fill=1)
        c.line(x,y-32,end,y-32)
        for gx in (x,end):
            c.line(gx-5,y-37,gx+5,y-27)
        text((x+end)/2-45,y-56,f'{length*1000:g} mm')
        text(x-100,(y+top)/2,f'{width*1000:g} mm')
        if sheet=='A101':
            spec([f'Slab length {length:g} m',f'Slab width {width:g} m',
                  f'Slab thickness {depth:g} mm','Slab penetrations none','See S201'])
        elif sheet=='A102':
            c.line(x,(y+top)/2,end,(y+top)/2)
            spec([f'Roof pitch {pitch:g} deg', 'Roof form gable', 'Ridge along length',
                  'Eaves projection 0 mm', 'See A301'])
        else:
            spec([f'Bay spacing {bay:g} m',f'Frame span {width:g} m',
                  'Frame section width 200 mm','Frame section depth 300 mm',
                  'Steel unit mass 52 kg/m','Base support pinned','All frame joints rigid',
                  'Downward rafter load 4500 N/m','See S301'])
    elif sheet in ('A201','A301'):
        peak = height+width/2*tan(radians(pitch))
        rect(x,y,width,height)
        c.line(x,y+height*k,x+width*k/2,y+peak*k)
        c.line(x+width*k,y+height*k,x+width*k/2,y+peak*k)
        if sheet=='A201':
            if opening:
                rect(x+2*k,y,3,4)
            spec([f'Eaves height {height:g} m']+
                 (['East opening width 3000 mm','East opening height 4000 mm',
                   'Opening offset 2000 mm'] if opening else ['Wall openings none']))
        else:
            rect(x,y-depth*k/1000,width,depth/1000)
            spec([f'Frame span {width:g} m', f'Roof pitch {pitch:g} deg',
                  f'Slab thickness {depth:g} mm','See A101'])
    elif sheet=='S201':
        rect(x,y,1.2,.5)
        rect(x+.5*k,y+.5*k,.2,.8)
        spec(['Pad length 1200 mm','Pad width 1200 mm','Pad depth 500 mm',
              'One pad per column','Pad top at slab soffit','See S101'])
    elif sheet=='S301':
        rect(x,y,.36,.44)
        for dx in (.04,.32):
            for dy in (.04,.40):
                c.circle(x+dx*k,y+dy*k,.01*k)
        spec(['Base plate length 360 mm','Base plate width 440 mm',
              'Plate thickness 20 mm','Bolt diameter 20 mm','Bolt length 300 mm',
              'Bolt edge distance 40 mm','Bolts per plate 4','One plate per column'])
    else:
        text(x,885,'MATERIALS AND ANALYSIS INPUTS',22)
        text(x,835,'Separate idealisation for one planar portal.')
        text(x,800,'Member axes meet at the ridge. Load acts vertically per metre of slope.')
        text(x,765,'For sensitivity tests only. No design code applied.')
        spec(['Concrete grade C30','Frame material Steel','Cladding material Zinc',
              'Roof thickness 1 mm','Wall thickness 1 mm','Steel density 7850 kg/m3',
              'Elastic modulus 200 GPa','Section area 6624 mm2','Major inertia 95000000 mm4'])
    c.showPage()
    c.save()
    if not scan:
        return buf.getvalue()
    image = subprocess.run(['pdftoppm','-r','120','-gray','-singlefile','-'],
                           input=buf.getvalue(),capture_output=True,check=True).stdout
    result = BytesIO()
    Image.open(BytesIO(image)).save(result,format='PDF',resolution=120,quality=95)
    return result.getvalue()


def pack(**kw):
    return [drawing(s,**kw) for s in SHEETS]


if __name__ == '__main__':
    parser = ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('--scan',action='store_true')
    args = parser.parse_args()
    args.folder.mkdir(parents=True,exist_ok=True)
    for name, data in zip(SHEETS,pack(scan=args.scan)):
        (args.folder/(name+'.pdf')).write_bytes(data)
