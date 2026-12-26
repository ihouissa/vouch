from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from openpyxl import load_workbook
from vouch.intake import Review
from vouch.project import Project
from vouch.quantities import schedule
from vouch.schedule_review import reconcile_schedule,read_rows
from tests.drawing_set import pack,drawing
from tests.test_journal import EXTEND


def priced(data, override=None, manual=True):
    book=load_workbook(BytesIO(data))
    sheet=book.active
    for row in sheet.iter_rows():
        if row[0].value=='3.1':
            row[4].value=210.55
            row[6].value+=' · Estimator note'
            for col,value in (override or {}).items():
                row[col].value=value
    if manual:
        sheet.append(['6','ADDITIONAL WORK'])
        sheet.append(['6.1','Pump',2,'ea',100,200,'Keep this line'])
    out=BytesIO()
    book.save(out)
    return out.getvalue()


class Schedule(TestCase):
    def setUp(self):
        root=TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root=Path(root.name)
        self.project=Project.create(self.root/'one',pack(),'sample')
        self.original=schedule(self.project.read())
        self.project.apply(0,'extend','edit',EXTEND)

    def test_prior_export_carries_rates_forward(self):
        book=load_workbook(BytesIO(priced(self.original)))
        book.active.title='Perfect SoQ'
        for cell,heading in zip(book.active[1],['Code','Description','Qty','Unit','Rate','Amount','Notes']):
            cell.value=heading
        for row in book.active.iter_rows(min_row=2):
            if row[6].value:
                row[6].value=row[6].value.replace('Vouch ', 'Proven ',1)
        stream=BytesIO()
        book.save(stream)
        _,updated=reconcile_schedule(self.project,1,stream.getvalue())
        row=read_rows(updated)['3.1']
        self.assertEqual(row[4],210.55)
        self.assertTrue(row[6].startswith('Vouch sample R1'))

    def test_keep_rates_manual_work_and_notes(self):
        data=priced(self.original)
        result,output=reconcile_schedule(self.project,1,data)
        rows=read_rows(output)
        self.assertEqual(rows['3.1'][2:6],[108,'m3',210.55,22739.4])
        self.assertIn('Vouch sample R1',rows['3.1'][6])
        self.assertIn('Estimator note',rows['3.1'][6])
        self.assertEqual(rows['6.1'],read_rows(data)['6.1'])
        self.assertEqual(result['manual'],['6','6.1'])
        self.assertEqual(self.project.read()['rev'],1)
        item=next(x for x in result['changes'] if x['code']=='3.1')
        self.assertEqual(item['oldAmount'],18949.50)
        review,_=reconcile_schedule(self.project,1,output)
        self.assertTrue(all(c['status']=='unchanged' for c in review['changes']))

    def test_wrong_project_units_rate_and_untrusted_inputs(self):
        other=Project.create(self.root/'other',pack())
        invalid=[schedule(other.read()),b'invalid workbook']
        for change in [{0:'1.1'},{0:'9.1'},{2:50},{3:'kg'},{4:'=1+1'},{5:100},{6:'missing'}]:
            invalid.append(priced(self.original,change))
        for i,data in enumerate(invalid):
            with self.subTest(i=i),self.assertRaises(Review):
                reconcile_schedule(self.project,1,data)
        self.assertEqual(self.project.read()['rev'],1)

    def test_new_and_removed_scopes(self):
        p=Project.create(self.root/'partial',[drawing('A101')])
        base=priced(schedule(p.read()))
        p.apply(0,'add','sheets',dict(files=pack()[1:]))
        added,full=reconcile_schedule(p,1,base)
        self.assertEqual(sum(c['status']=='added' for c in added['changes']),6)
        self.assertIsNone(read_rows(full)['4.1'][4])
        p.apply(1,'back','undo')
        removed,final=reconcile_schedule(p,2,full)
        self.assertEqual(sum(c['status']=='removed' for c in removed['changes']),6)
        self.assertNotIn('4.1',read_rows(final))
        self.assertEqual(read_rows(final)['6.1'],read_rows(base)['6.1'])
