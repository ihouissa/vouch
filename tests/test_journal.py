import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from vouch.project import Project, Review
from tests.drawing_set import pack,drawing

EXTEND='Add another six-metre bay at the western end'
PITCH='Increase the warehouse roof pitch by five degrees'
BOTH=PITCH+', '+EXTEND.lower()+', retain the existing cladding specification and update all affected outputs.'


class Journal(TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.db=self.root/'case.sqlite'

    def test_public_cli(self):
        paths=[]
        for n,pdf in enumerate(pack()):
            file=self.root/f'anonymous{n}.pdf'
            file.write_bytes(pdf)
            paths.append(file)
        def run(op,*args):
            return json.loads(subprocess.check_output(['./run',op,self.db,*map(str,args)]))
        initial=run('new',*paths)
        self.assertEqual(initial['quantities']['slab_m3'],90)
        preview=run('preview',0,BOTH)
        self.assertEqual(preview['frames'],7)
        self.assertEqual(run('show')['revision'],0)
        extended=run('edit',0,'extend',EXTEND)
        self.assertEqual(extended['difference']['quantities']['slab_m3'],18)
        self.assertEqual(extended['quantities']['slab_m2'],720)
        self.assertEqual(extended,run('edit',0,'extend',EXTEND))
        self.assertEqual(7,extended['frames'])
        result=run('edit',1,'pitch',PITCH)
        self.assertEqual(108,result['quantities']['slab_m3'])
        self.assertNotIn('slab',result['difference']['changed'])
        self.assertEqual(preview['quantities'],result['quantities'])
        p=Project(self.db)
        before,after=p.read(0)['model'],p.read()['model']
        self.assertEqual(before['params']['cladding'],after['params']['cladding'])
        self.assertEqual(before['frames'],after['frames'][:6])
        self.assertEqual(-6,after['bounds']['west'])
        self.assertEqual(extended['quantities'],run('undo',2,'first')['quantities'])
        self.assertEqual(initial['quantities'],run('undo',3,'second')['quantities'])
        self.assertEqual(p.read(0)['model'],p.read()['model'])
        self.assertEqual(p.apply(4,'redo1','redo')['model'],p.read(1)['model'])
        self.assertEqual(p.apply(5,'redo2','redo')['model'],after)
        self.assertEqual(p.apply(6,'restore0','restore',0)['model'],before)
        self.assertEqual(len(run('history')),8)
        self.assertFalse(run('diff',0,7)['changed'])

    def test_conflicting_writers(self):
        p=Project.create(self.db,pack())
        def mutate(arg):
            try:
                return p.apply(0,arg,'edit',arg)['rev']
            except Review as exc:
                return str(exc).split()[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(mutate,[EXTEND,PITCH]))
        self.assertCountEqual([1,'Stale'],results)
        self.assertEqual(2,len(p.history()))

    def test_same_token_and_rollback(self):
        p=Project.create(self.db,pack())
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:p.apply(0,'token','edit',BOTH)['rev'],range(4)))
        self.assertEqual([1]*4,results)
        with self.assertRaisesRegex(Review,'already used'):
            p.apply(1,'token','edit',PITCH)
        for i,arg in enumerate([PITCH+' and send the file',EXTEND+' and '+EXTEND,
                                'Change pitch to 90 degrees','add 2m bay','lower roof pitch to 60 degrees']):
            with self.assertRaises(Review):
                p.apply(1,str(i),'edit',arg)
        self.assertEqual(len(p.history()),2)
        self.assertEqual(p.apply(1,'rev','set',{'pitch':11})['model']['params']['pitch'],11)
        with self.assertRaises(FileExistsError):
            Project.create(self.db,pack())
        self.assertEqual(p.read()['rev'],2)

    def test_resolve(self):
        p=Project.create(self.db,[drawing('A101'),drawing('A301',depth=120)])
        self.assertIsNone(p.read()['model'])
        decision={'thickness':{'value':.15,'reason':'Plan confirmed by test author'}}
        revised=p.apply(0,'review','resolve',decision)
        self.assertEqual(90,revised['model']['totals']['slab_m3'])
        self.assertEqual(revised['intake']['decisions'],decision)
        self.assertEqual(2,len(revised['intake']['conflicts']['thickness']))
        self.assertIsNone(p.apply(1,'undo','undo')['model'])
