import json
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree
from PIL import Image
from openpyxl import load_workbook
from pypdf import PdfReader
from docx import Document
from vouch import package
from vouch.project import Project,Review
from vouch.drawings import views,cut
from vouch.playback import Camera
from vouch._exchange_geometry import solids
from tests.drawing_set import pack
from tests.test_journal import EXTEND,PITCH


class Package(TestCase):
    @classmethod
    def setUpClass(cls):
        temp=TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root=Path(temp.name)
        cls.project=Project.create(cls.root/'project.sqlite',pack())
        cls.config=json.loads(Path('examples/study.json').read_text())
        cls.model=cls.project.read()['model']
        cls.project.apply(0,'extend','edit',EXTEND)
        cls.project.apply(1,'pitch','edit',PITCH)

    def test_drawings(self):
        floor,roof,east,section=views(self.model)
        self.assertEqual([p['id'] for p in section['paths'] if p['id'].endswith('column')],
                         ['F001-south-column','F001-north-column'])
        self.assertEqual(floor['dimensions'][0][-1],30)
        self.assertEqual(floor['dimensions'][1][-1],20)
        self.assertEqual(len(roof['guides']),6)
        self.assertIn('wall-east-head',[p['id'] for p in east['paths']])
        slab=solids(self.model)[0]
        self.assertEqual([],cut(slab,2,1))
        self.assertEqual(sorted(cut(slab,0,1)),[(0,-.15),(0,0),(20,-.15),(20,0)])
        self.assertGreater(Camera([slab]).rotation[2,1],0)

    def test_reopen(self):
        d=self.root/'v1'
        m=package.export(self.project,1,d,self.config)
        self.assertEqual(m,package.verify(d))
        self.assertEqual(m['revision'],1)
        drawings=PdfReader(d/'drawings.pdf')
        self.assertEqual(4,len(drawings.pages))
        self.assertEqual(Document(d/'report.docx').styles['Normal'].font.name, 'Inter')
        if (Path('ui/node_modules/@expo-google-fonts/inter')).is_dir():
            for name in ('report.pdf', 'drawings.pdf'):
                self.assertIn(b'Inter-Regular', (d/name).read_bytes())
        self.assertIn('36000',drawings.pages[0].extract_text())
        self.assertIn('20000',drawings.pages[3].extract_text())
        root=ElementTree.parse(d/'GA-04.svg')
        self.assertTrue(root.findall(".//*[@data-element='F001-north-rafter']"))
        with Image.open(d/'assembly.gif') as image:
            self.assertEqual(image.n_frames,12) # 13 activities share a final handover date.
            image.seek(image.n_frames-1)
            self.assertEqual(image.size,(1000,640))
        workbook=load_workbook(d/'schedules.xlsx',read_only=True)
        rows=list(workbook['Bill'].values)
        self.assertEqual(rows[3][3],108)
        self.assertEqual(rows[3][6],28080)
        self.assertEqual(8,len(list(workbook['Sources'].values))-1)
        workbook.close()
        text=' '.join(p.text for p in Document(d/'report.docx').paragraphs)
        self.assertIn('108 m3',text)
        self.assertIn('22020.91',text)
        self.assertIn('108 m3',' '.join(p.extract_text() for p in PdfReader(d/'report.pdf').pages))
        xml=ElementTree.parse(d/'project.xml')
        tasks=xml.findall('.//{*}Task')
        self.assertEqual(len(tasks),13)
        self.assertEqual(tasks[-1].find('{*}Finish').text,'2027-03-22T17:00:00')
        self.assertEqual(len(tasks[-1].findall('{*}PredecessorLink')),7)
        xer=(d/'activities.xer').read_text(encoding='cp1252')
        self.assertEqual(13,xer.split('%T\tTASK\n')[1].split('%T')[0].count('%R\t'))
        delta=json.loads((d/'changes.json').read_text())
        self.assertEqual(delta['calendar_days'],6)
        self.assertEqual(delta['cost_items']['slab_m3'],4680)
        with self.assertRaises(Review):
            package.export(self.project,0,d)
        (d/'model.json').write_bytes(b'x')
        with self.assertRaisesRegex(Review,'hash'):
            package.verify(d)

    def test_interrupted(self):
        d=self.root/'broken'
        original=Path.write_bytes
        def interrupt(path,data):
            if path.name=='report.pdf':
                raise InterruptedError
            return original(path,data)
        with patch.object(Path,'write_bytes',interrupt):
            with self.assertRaises(InterruptedError):
                package.export(self.project,0,d,formats=['ifc'])
        self.assertFalse(d.exists())
        self.assertFalse(list(self.root.glob('.proven-*')))
        self.assertEqual(self.project.read()['rev'],2)
