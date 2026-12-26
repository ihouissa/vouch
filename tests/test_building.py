"""Independent local plan dimensions, no inferred values from the model."""
from copy import deepcopy
from io import BytesIO
from unittest import TestCase

from reportlab.pdfgen.canvas import Canvas

from vouch.building import build
from vouch.exchange import exchange_files, import_ifc


def drawing():
    out=BytesIO()
    page=Canvas(out,invariant=True,pagesize=(760,560))
    page.drawString(40,510,'Office plan   SCALE 1:100')
    for rect in [(50,50,500,400),(200,200,100,50),(350,100,150,100)]:
        page.rect(*rect)
    page.showPage()
    page.save()
    return out.getvalue()


def story():
    door=dict(id=1,wall=1,kind='door',offset=1,sill=0,width=1,height=2.1)
    window=dict(id=2,wall=2,kind='window',offset=2,sill=1,width=1.5,height=1.2)
    return dict(id=1,name='Entry',outline='A',holes=['B'],x=3,y=-1,angle=0,top=0,thickness=150,
                material='Concrete',walls=dict(height=2.8,width=200,material='Brick',openings=[door,window]),
                rooms=[dict(area='C',height=2.7)])


def measure(key,points,value):
    return dict(receipt='plan',mark=key,points=points,subject=key,value=value)


class Building(TestCase):
    def setUp(self):
        self.areas={'A':measure('A',[(1,1),(11,1),(11,9),(1,9)],80),
                    'B':measure('B',[(3,3),(3,4),(5,4),(5,3)],2),
                    'C':measure('C',[(6,2),(9,2),(9,4),(6,4)],6)}
        self.first=story()
        self.second=dict(deepcopy(self.first),id=2,name='Office',top=3,thickness=200)
        self.pack=dict(id='study',title='Multilevel office')

    def model(self,*floors):
        return build(self.pack,list(floors),self.areas)

    def test_straight_flights_use_rotated_opening_and_net_base(self):
        from vouch.building_plans import section
        from vouch.elevations import sheets
        self.first['holes']=[]
        for kind in ('stair','ramp'):
            spec=dict(area='B',kind=kind,direction='+X',lower=1,width=.9,material='Concrete')
            self.second['flights']=[spec]
            if kind=='stair':
                spec['risers']=11
            for angle in (0,31,90):
                self.first['angle']=self.second['angle']=angle
                for sign in ('+X','-X','+Y','-Y'):
                    spec['direction']=sign
                    study=self.model(self.second,self.first)
                    flight=study['rows'][0]['flights'][0]
                    length=2 if 'X' in sign else 1
                    self.assertEqual(flight['run'],length)
                    self.assertAlmostEqual(study['totals'][kind],length*.9*3/2)
                    self.assertAlmostEqual(study['totals']['volume'],27.6)
                    if kind=='stair':
                        self.assertAlmostEqual(flight['going'],length/10)
                        self.assertAlmostEqual(flight['riser'],3/11)
                    else:
                        self.assertAlmostEqual(flight['gradient'],length/3)
                    if sign!='+X':
                        continue
                    model=study['model']
                    files=exchange_files(model,['glb','ifc'])
                    parts=[p for p in import_ifc(files['model.ifc'])['elements'] if p['type']==kind]
                    self.assertEqual(len(parts),10 if kind=='stair' else 1)
                    self.assertAlmostEqual(sum(p['body_volume_m3'] for p in parts),2.7)
                    self.assertEqual(len(sheets(model,2)['views']),4)
                    if not angle:
                        cut=section(model,2,'Y',1.5)
                        self.assertAlmostEqual(sum(cut['parts'][k] for k in flight['parts']),3)
                        isolated=dict(model,elements=[e for e in model['elements'] if e['type']==kind])
                        views=sheets(isolated,2)['views']
                        self.assertAlmostEqual(sum(views[0]['parts'].values()),3)
                        self.assertAlmostEqual(sum(views[1]['parts'].values()),.9*(3 if kind=='ramp' else 30/11))

    def test_flight_checks_and_void_conflict(self):
        spec=dict(kind='stair',area='B',direction='+X',lower=1,width=.9,risers=11,material='Stone')
        self.second['flights']=[spec]
        with self.assertRaisesRegex(ValueError,'continuous lower slab'):
            self.model(self.first,self.second)
        self.first['holes']=[]
        for patch in (dict(kind='bridge'),dict(direction='up'),dict(width=1.5),dict(risers=1),
                      dict(lower=2),dict(lower=3),dict(area='A'),dict(material=''),dict(kind='ramp')):
            self.second['flights']=[dict(spec,**patch)]
            with self.assertRaises(ValueError):
                self.model(self.first,self.second)
        self.second['flights']=[spec,spec]
        with self.assertRaisesRegex(ValueError,'one flight'):
            self.model(self.first,self.second)
        self.second['flights']=[spec]
        self.first['x']+=3
        with self.assertRaisesRegex(ValueError,'continuous lower slab'):
            self.model(self.first,self.second)
        self.first['x']-=3
        self.first['rooms']=[dict(area='B',height=2.5)]
        with self.assertRaisesRegex(ValueError,'Overlapping'):
            self.model(self.first,self.second)

    def test_clear_room_with_return_partitions_and_door(self):
        settings=dict(material='Stud',width=100,sides=[1,2,3,4],
                      openings=[dict(id=1,wall=1,kind='door',height=2.1,width=.9,sill=0,offset=.35)])
        self.first['rooms'][0]['partition']=settings
        self.first['angle']=31
        result=self.model(self.first)
        self.assertEqual(result['rows'][0]['rooms'][0]['area'],6)
        self.assertAlmostEqual(result['totals']['partition_area'],10.4*2.7-.9*2.1)
        self.assertAlmostEqual(result['totals']['wall_area'],35.2*2.8-3.9)
        self.assertEqual(result['totals']['doors'],2)
        files=exchange_files(result['model'],'ifc')
        self.assertEqual(files['model.ifc'].count(b'=IFCRELFILLSELEMENT('),3)
        parts=import_ifc(files['model.ifc'])['elements']
        self.assertAlmostEqual(sum(e['body_volume_m3'] for e in parts if e.get('material')=='Stud'),2.619)
        settings['sides']=[1,2]
        self.assertAlmostEqual(self.model(self.first)['totals']['partition_area'],5.1*2.7-.9*2.1)
        for sides in ([],[1,1],[2,3,4],[1,5]):
            settings['sides']=sides
            with self.assertRaises(ValueError):
                self.model(self.first)

    def test_partitions_cannot_overlap_room_or_hole(self):
        self.first['rooms'][0]['partition']=dict(width=100,material='Stud',sides=[1,2,3,4],openings=[])
        self.areas['D']=measure('D',[(5,2),(6,2),(6,3),(5,3)],1)
        self.first['rooms'].append(dict(area='D',height=2.7))
        with self.assertRaisesRegex(ValueError,'Overlapping'):
            self.model(self.first)
        self.first['rooms'].pop()
        self.areas['B']=measure('B',[(4,2),(6,2),(6,3),(4,3)],2)
        with self.assertRaisesRegex(ValueError,'support'):
            self.model(self.first)

    def test_rotated_two_storey_and_fill_round_trip(self):
        for angle in (0,90,31):
            self.first['angle']=self.second['angle']=angle
            study=self.model(self.first,self.second)
            totals=study['totals']
            self.assertAlmostEqual(totals['volume'],78*.35)
            self.assertAlmostEqual(totals['wall_area'],2*((20+15.2)*2.8-2.1-1.5*1.2))
            self.assertEqual([totals['net'],totals['void'],totals['doors'],totals['windows']],[156,4,2,2])
            files=exchange_files(study['model'],['glb','ifc'])
            self.assertTrue(files['model.glb'].startswith(b'glTF'))
            check=import_ifc(files['model.ifc'])
            self.assertEqual(len(check['storeys']),2)
            self.assertEqual(len(check['elements']),16)
            self.assertEqual(files['model.ifc'].count(b'=IFCRELFILLSELEMENT('),4)
            self.assertEqual(files['model.ifc'].count(b'=IFCRELVOIDSELEMENT('),6)
            for element in check['elements']:
                if element['type']=='slab':
                    self.assertAlmostEqual(element['body_volume_m3'],78*element['size'][2])

    def test_concave_and_polygonal_opening(self):
        self.areas['A']=measure('A',[(1,1),(11,1),(11,5),(7,5),(7,9),(1,9)],64)
        self.areas['B']=measure('B',[(3,3),(3,4),(5,3)],1)
        study=self.model(self.first)
        self.assertAlmostEqual(study['totals']['volume'],63*.15)
        self.assertAlmostEqual(study['totals']['wall_area'],35.2*2.8-3.9)
        saved=import_ifc(exchange_files(study['model'],'ifc')['model.ifc'])
        self.assertAlmostEqual(sum(e['body_volume_m3'] for e in saved['elements'] if e['type']=='slab'),9.45)

    def test_reject_invalid_hosts_and_clashes(self):
        for patch in [dict(thickness=0),dict(volume=5),dict(outline='X'),dict(holes=['B','B']),
                      dict(holes=['C']),dict(holes=['A']),dict(angle=True),dict(rooms=[] ,top=None)]:
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                self.model(dict(self.first,**patch))
        for patch in [dict(top=2.95),dict(id=1),dict(name='ENTRY'),dict(top=.1)]:
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                self.model(self.first,dict(self.second,**patch))
        for patch in [dict(sill=1),dict(offset=12),dict(wall=6),dict(height=3),dict(kind='arch')]:
            floor=story()
            floor['walls']['openings'][0].update(patch)
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                self.model(floor)

    def test_outside_overlapping_and_wrong_source(self):
        for p in [[(1,1),(1,2),(3,2),(3,1)],[(4,3),(4,4),(6,4),(6,3)],
                  [(21,1),(21,2),(23,2),(23,1)]]:
            self.areas['D']=measure('D',p,2)
            with self.assertRaises(ValueError):
                self.model(dict(self.first,holes=['B','D']))
        self.areas['C']['receipt']='unrelated'
        with self.assertRaisesRegex(ValueError,'one calibrated'):
            self.model(self.first)

    def test_flat_roof_and_ceiling_clearance(self):
        self.second['roof']=dict(material='Timber',thickness=200)
        self.second['ceiling']=dict(material='Lining',thickness=13)
        model=self.model(self.first,self.second)
        self.assertAlmostEqual(model['totals']['ceiling'],6)
        self.assertAlmostEqual(model['totals']['roof'],80)
        data=exchange_files(model['model'],'ifc')['model.ifc']
        check=import_ifc(data)
        self.assertEqual(len(check['elements']),18)
        self.assertIn(b'.CEILING.',data)
        self.assertIn(b'.ROOF.',data)
        for patch in [dict(walls=None),dict(rooms=[]),dict(ceiling=dict(material='Lining',thickness=200))]:
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                self.model(dict(self.second,**patch))


class OutlineDetection(TestCase):
    def test_nested_independent_strokes_and_diagonal(self):
        from vouch.paper_takeoff import outlines
        from vouch.exchange import pdf_vectors
        from tests.test_exchange_measurement import sheet
        candidates=outlines(pdf_vectors(drawing())['pages'][0]['edges'],100)
        self.assertEqual([len(c['edges']) for c in candidates],[4,4,4])
        self.assertAlmostEqual(candidates[0]['estimated_m2'],500*400*(.0254*100/72)**2)
        cross=outlines(pdf_vectors(sheet())['pages'][0]['edges'],200)
        self.assertTrue(any(abs(item['estimated_m2']-516.128)<1e-6 for item in cross))

    def test_no_bridging_and_no_repeated_area(self):
        from vouch.paper_takeoff import outlines
        points=[(0,0),(0,5),(3,5),(3,0),(0,0)]
        edges={str(i):dict(points_pt=[a,b]) for i,(a,b) in enumerate(zip(points,points[1:]))}
        edges['4']=edges['0']
        edges['5']=dict(points_pt=[(0,5),(0,10)])
        self.assertEqual(len(outlines(edges,100)),1)
        edges['3']=dict(points_pt=[(3,0),(.001,0)])
        self.assertEqual(outlines(edges,100),[])
        self.assertFalse(outlines({str(i):dict(points_pt=[points[a],points[b]]) for i,(a,b) in
                                   enumerate([(0,2),(2,3),(3,1),(1,0)])},100))


class Sections(TestCase):
    def test_scale_opening_fill_and_edge_convention(self):
        from base64 import b64decode
        from xml.etree import ElementTree
        from pypdf import PdfReader
        from vouch.building_plans import section
        model=dict(project_id='test',elements=[
            dict(id='slab',type='slab',origin=[0,0,-.15],size=[10,8,.15],
                 openings=[dict(id='void',origin=[3,2],size=[2,1])]),
            dict(id='wall',type='wall',origin=[0,0,0],size=[10,3,.2],
                 axes=[[1,0,0],[0,0,1],[0,-1,0]],
                 openings=[dict(id='cut',origin=[1,0],size=[1,2],filling='door')]),
            dict(id='door',type='door',origin=[1,-.12,0],size=[1,.04,2]),
            dict(id='room',type='space',origin=[.2,.2,0],size=[2,2,2])])
        plan=section(model,2,'Z',-.08)
        self.assertAlmostEqual(plan['parts']['slab'],78)
        across=section(model,2,'X',4)
        self.assertAlmostEqual(across['parts']['slab'],7*.15)
        door=section(model,2,'X',1.5)
        self.assertAlmostEqual(door['parts']['door'],.08)
        self.assertAlmostEqual(door['parts']['wall'],.2)
        self.assertNotIn('room',door['parts'])
        self.assertNotIn('slab',section(model,2,'Z',0)['parts'])
        page=PdfReader(BytesIO(b64decode(plan['pdf']))).pages[0]
        self.assertAlmostEqual(float(page.mediabox.width)*25.4/72,594,places=3)
        self.assertIn('REV  2',page.extract_text())
        svg=ElementTree.fromstring(b64decode(plan['svg']))
        x=[float(p.split(',')[0]) for el in svg if el.get('data-element')=='slab'
           for p in el.get('points').split()]
        self.assertAlmostEqual((max(x)-min(x))*plan['scale'],10000)
        for axis,value in [('X',11),('Z',True),('A',1)]:
            with self.assertRaises(ValueError):
                section(model,2,axis,value)


class BuildingHistory(TestCase):
    def setUp(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from examples.office import open_office
        from vouch import building_files
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.pack=open_office(self.folder)
        self.args=self.folder,self.pack
        self.floors=building_files.state(*self.args)['current']['floors']

    def test_only_one_writer_commits_from_same_preview(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from vouch import building_files
        from vouch.intake import Review
        jobs=[]
        for thickness in (175,190):
            floors=deepcopy(self.floors)
            floors[0]['thickness']=thickness
            data=dict(rev=1,floors=floors)
            jobs.append(dict(data,checksum=building_files.edit(*self.args,data,False)['checksum']))
        barrier=Barrier(2)
        def write(job):
            barrier.wait(timeout=10)
            try:
                return building_files.edit(*self.args,job,True)
            except Review as exc:
                self.assertIn('Stale revision',str(exc))
        with ThreadPoolExecutor(2) as pool:
            winners=[r for r in pool.map(write,jobs) if r]
        self.assertEqual(len(winners),1)
        state=building_files.state(*self.args)
        from vouch.project import encode
        self.assertEqual(encode(state['current']),encode(winners[0]))
        self.assertEqual([r['rev'] for r in state['history']],[2,1])

    def test_failed_integrity_blocks_new_revision(self):
        import sqlite3
        from contextlib import closing
        from vouch import building_files
        path=self.folder/('building-'+self.pack['id']+'.db')
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE revisions SET summary='{}'")
            db.commit()
            for read in [lambda:building_files.state(*self.args),
                         lambda:building_files.edit(*self.args,dict(floors=self.floors,rev=1),False),
                         lambda:building_files.download(*self.args,1,'model.ifc')]:
                with self.assertRaisesRegex(ValueError,'integrity'):
                    read()

    def test_bad_archive_or_source(self):
        import sqlite3
        from contextlib import closing
        from vouch import building_files
        with closing(sqlite3.connect(self.folder/('building-'+self.pack['id']+'.db'))) as db:
            db.execute("UPDATE revisions SET archive=X'0102'")
            db.commit()
        with self.assertRaisesRegex(ValueError,'integrity'):
            building_files.download(*self.args,1,'plans.pdf')
        measure=next((self.folder/'measurements').rglob('receipt.json'))
        measure.write_text('{}')
        with self.assertRaisesRegex(ValueError,'integrity'):
            building_files.catalogue(*self.args)
