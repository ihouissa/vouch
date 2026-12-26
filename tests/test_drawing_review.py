from io import BytesIO
from reportlab.pdfgen import canvas
from unittest import TestCase
from vouch.intake import ingest,Review
from vouch.model import build


def alternate(dimension='18,000', width='12,500', depth='180', geometry=True):
    # A3 landscape, no shared drawing generator, explicitly stated dimensions and scale.
    output = BytesIO()
    mm = 72 / 25.4
    pdf = canvas.Canvas(output,pagesize=(420*mm,297*mm))
    pdf.drawString(50,777,'GENERAL ARRANGEMENT / SLAB PLAN')
    pdf.drawString(50,30,'DWG NO. ST-12')
    pdf.drawString(500,30,'SCALE 1 : 100')
    pdf.drawString(865,30,'REVISION: B')
    for i, line in enumerate([f'OVERALL LENGTH: {dimension} mm',f'OVERALL WIDTH = {width} mm',
                              f'SLAB THK. {depth} mm','SLAB PENETRATIONS: NONE','CONCRETE GRADE: C35']):
        pdf.drawString(735,680-22*i,line)
    if geometry:
        pdf.rect(100,238,180*mm,125*mm)
    pdf.showPage()
    pdf.save()
    return output.getvalue()


class Alternate(TestCase):
    def test_new_layout(self):
        intake=ingest([alternate()])
        model=build(intake,'alternate')
        self.assertEqual(intake['documents'][0]['sheet'],'ST-12')
        self.assertEqual(intake['documents'][0]['revision'],'B')
        self.assertEqual(model['params']['concrete'],'c35')
        self.assertEqual(model['totals']['slab_m2'],225)
        self.assertEqual(model['totals']['slab_m3'],40.5)
        self.assertEqual(len(intake['facts']['width']),2)
        self.assertIn('box',intake['facts']['width'][1])

    def test_invalid_grouping_and_geometry(self):
        for length in ('18,00','18.000,00','18 00','-1','18,000.0.3'):
            with self.subTest(length=length),self.assertRaises(Review):
                build(ingest([alternate(dimension=length)]),'invalid')
        self.assertIn('width',ingest([alternate(width='12,000')])['conflicts'])
