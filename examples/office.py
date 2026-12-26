"""Synthetic practice drawing and explicit reviewer choices for the local workspace."""
import base64
from io import BytesIO

from reportlab.pdfgen.canvas import Canvas

from vouch import building_files, paper_takeoff, tender
from vouch.intake import Review


def drawing(worked=False):
    out = BytesIO()
    pdf = Canvas(out,invariant=True,pagesize=(590,430))
    pdf.setTitle('Training office | synthetic floor plan')
    pdf.setFont('Helvetica-Bold',15)
    pdf.drawString(32,390,'Office plan    /    Training example')
    pdf.setFont('Helvetica',11)
    pdf.drawString(430,390,'SCALE 1:100')
    pdf.setLineWidth(1.5)
    pdf.rect(62,56,360,288)
    pdf.drawCentredString(242,351,'12.70 m')
    pdf.saveState()
    pdf.translate(50,200)
    pdf.rotate(90)
    pdf.drawCentredString(0,0,'10.16 m')
    pdf.restoreState()
    pdf.setLineWidth(.8)
    pdf.rect(179 if worked else 206,164,126 if worked else 72,36)
    pdf.rect(296,74,108,72)
    pdf.rect(80,218,108,108)
    pdf.setFont('Helvetica',9)
    for x,y,text in [(242,179,'Stair void'),(350,108,'Kitchen'),(134,271,'Meeting room')]:
        pdf.drawCentredString(x,y,text)
    pdf.drawString(62,29,'Synthetic training drawing only. No engineering approval.')
    for i,line in enumerate(['Example choices','Two storeys','Top levels 0 and 3 m','Slabs 150 and 200 mm',
                             'Walls 200 mm wide','Wall height 2.8 m','Clear rooms 2.7 m','Flat roof 150 mm']):
        pdf.drawString(440,310-17*i,line)
    if worked:
        pdf.drawString(440,154,'Upper opening only')
        pdf.drawString(440,137,'Solid stair, 16 risers')
        pdf.drawString(440,120,'5 windows per level')
    pdf.showPage()
    pdf.save()
    return out.getvalue()


def open_office(folder):
    """Use the same intake, measurement, preview and commit paths as a user edit."""
    file = dict(name='Training-office.pdf',body=base64.b64encode(drawing()).decode())
    pack = tender.create(folder,dict(title='Office example',files=[file]))
    if building_files.state(folder,pack)['current']:
        return pack
    return _create_model(folder,pack)


def _create_model(folder,pack,worked=False):
    source = folder,pack,pack['documents'][0]['sha256'],1
    page = paper_takeoff.inspect(*source)
    if len(page['outlines'])!=4:
        raise Review('Recheck the example drawing boundaries')
    controls = [dict(edge='S000001',length_m=12.7),dict(edge='S000002',length_m=10.16)]
    subjects = ['Office footprint','Meeting room','Kitchen','Stair void']
    marks = [dict(subject=name,kind='area',edges=candidate['edges'])
             for name,candidate in zip(subjects,page['outlines'])]
    record = paper_takeoff.measure(*source,dict(scale=100,source='Training plan dimensions',
                                               controls=controls,marks=marks))
    outline,meeting,kitchen,void = [record['id']+':'+m['id'] for m in record['marks']]
    openings = [dict(id=1,wall=1,kind='door',offset=1,sill=0,width=1,height=2.1),
                dict(id=2,wall=2,kind='window',offset=1,sill=.9,width=2.4,height=1.2),
                dict(id=3,wall=1,kind='window',offset=6,sill=.9,width=3,height=1.2)]
    lower = dict(id=1,name='Entry',outline=outline,holes=[void],x=0,y=0,angle=0,top=0,thickness=150,
                 material='Concrete',rooms=[dict(area=k,height=2.7) for k in (meeting,kitchen)],
                 walls=dict(material='Brick',height=2.8,width=200,openings=openings),
                 ceiling=dict(thickness=13,material='Plasterboard'))
    upper = dict(lower,id=2,name='Upper',top=3,thickness=200,roof=dict(thickness=150,material='Concrete'),
                 walls=dict(lower['walls'],openings=openings[1:]))
    if worked:
        for level in (lower,upper):
            level['walls']['openings'].extend(
                dict(id=i,wall=4,kind='window',offset=offset,sill=.9,width=2.8,height=1.2)
                for i,offset in enumerate((1,4.8,8.6),4))
        lower['holes'] = []
        upper['flights'] = [dict(area=void,kind='stair',direction='+X',lower=1,
                                 width=1,material='Concrete',risers=16)]
    job = dict(rev=0,floors=[lower,upper])
    preview = building_files.edit(folder,pack,job,False)
    building_files.edit(folder,pack,dict(job,checksum=preview['checksum']),True)
    return pack
