import base64
import gzip
from hashlib import sha256
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from zipfile import ZipFile

from openpyxl import load_workbook
from pypdf import PdfReader

from vouch.workspace import server
from tests.drawing_set import drawing, pack
from tests.test_journal import EXTEND, PITCH, BOTH


class Workspace(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.http = server(('127.0.0.1', 0), Path(tmp.name))
        cls.addClassCleanup(cls.http.server_close)
        cls.addClassCleanup(cls.http.shutdown)
        Thread(target=cls.http.serve_forever, daemon=True).start()

    def call(self, path, data=None, status=200, origin=None):
        client = HTTPConnection(*self.http.server_address, timeout=30)
        headers = {'Origin': origin or 'http://%s:%s' % self.http.server_address,
                   'Content-Type': 'application/json', 'Cookie': self.cookie}
        try:
            client.request('POST' if data is not None else 'GET', '/api/'+path,
                           None if data is None else json.dumps(data), headers)
            response = client.getresponse()
            self.chat_scope = response.getheader('X-Vouch-Workspace')
            body = response.read()
            self.assertEqual(response.status, status, body[:200])
            if response.getheader('Set-Cookie'):
                self.cookie = response.getheader('Set-Cookie').split(';')[0]
            return json.loads(body) if response.getheader('Content-Type') == 'application/json' else body
        finally:
            client.close()

    def setUp(self):
        self.cookie = ''
        self.assertEqual(self.call('projects'), ['demo'])

    def apply(self, rev, action, arg=None):
        op = dict(rev=rev, action=action, arg=arg)
        preview = self.call('demo/preview', op)
        self.assertEqual(self.call('demo/state')['rev'], rev)
        result = self.call('demo/save', dict(op, checksum=preview['checksum'], token=str(rev)))
        for k in ('model', 'programme', 'bill', 'sheets', 'checksum'):
            self.assertEqual(preview[k], result[k])
        return result

    def test_family_assets_are_local_and_allowlisted(self):
        from vouch.workspace import ASSETS
        from unittest.mock import patch
        assets={name:value for name,value in ASSETS.items() if name.startswith(('/logos/','/fonts/'))}
        self.assertEqual(len(assets),21)
        self.assertNotIn('/inter.woff2',ASSETS)
        with TemporaryDirectory() as tmp,patch('vouch.workspace.STATIC',Path(tmp)):
            for url,(filename,mime) in assets.items():
                self.assertEqual(url,'/'+filename)
                file=Path(tmp)/filename
                file.parent.mkdir(parents=True,exist_ok=True)
                file.write_bytes(b'local asset')
                client=HTTPConnection(*self.http.server_address,timeout=5)
                try:
                    client.request('GET',url)
                    response=client.getresponse()
                    self.assertEqual(response.status,200)
                    self.assertIsNone(response.getheader('Set-Cookie'))
                    self.assertEqual(response.getheader('Content-Type'),mime)
                    self.assertEqual(response.read(),b'local asset')
                finally:
                    client.close()

    def fetch(self, path, **headers):
        client = HTTPConnection(*self.http.server_address, timeout=30)
        try:
            client.request('GET', path, headers={k.replace('_', '-'): v for k, v in headers.items()})
            response = client.getresponse()
            return response, response.read()
        finally:
            client.close()

    def test_interface_files_are_compressed_and_kept_until_a_new_build(self):
        from unittest.mock import patch
        script = b'const room = "Hall"\n' * 200
        with TemporaryDirectory() as tmp, patch('vouch.workspace.STATIC', Path(tmp)):
            file = Path(tmp) / 'app.js'
            file.write_bytes(script)
            (Path(tmp) / 'fonts').mkdir()
            font = 'fonts/inter-latin-wght-normal.woff2'
            (Path(tmp) / font).write_bytes(b'packed already' * 200)

            plain, body = self.fetch('/app.js')
            self.assertEqual(body, script)
            self.assertIsNone(plain.getheader('Content-Encoding'))
            for refused in ('br', 'gzip;q=0', 'gzip; q=0.0, br', 'xgzip'):
                self.assertEqual(self.fetch('/app.js', Accept_Encoding=refused)[1], script)

            small, body = self.fetch('/app.js', Accept_Encoding='gzip, deflate, br;q=0.5')
            self.assertEqual(small.getheader('Content-Encoding'), 'gzip')
            self.assertEqual(int(small.getheader('Content-Length')), len(body))
            self.assertLess(len(body), len(script) / 4)
            self.assertEqual(gzip.decompress(body), script)
            self.assertEqual(small.getheader('Vary'), 'Accept-Encoding')
            self.assertEqual(small.getheader('Cache-Control'), 'no-cache')
            self.assertIsNone(self.fetch('/' + font, Accept_Encoding='gzip')[0].getheader('Content-Encoding'))

            # A browser keeps a tag between visits only from HTTP/1.1.
            self.assertEqual((small.version, small.getheader('Connection')), (11, 'close'))
            tag = small.getheader('ETag')
            same, body = self.fetch('/app.js', If_None_Match='"old", ' + tag, Accept_Encoding='gzip')
            self.assertEqual((same.status, body), (304, b''))
            self.assertEqual(same.getheader('ETag'), tag)

            file.write_bytes(script + b'// new build')
            new, body = self.fetch('/app.js', If_None_Match=tag)
            self.assertEqual((new.status, body), (200, script + b'// new build'))
            self.assertNotEqual(new.getheader('ETag'), tag)

    def test_project_data_is_compressed_but_never_kept(self):
        plain, body = self.fetch('/api/demo/state', Cookie=self.cookie)
        small, packed = self.fetch('/api/demo/state', Cookie=self.cookie, Accept_Encoding='gzip')
        self.assertEqual(small.getheader('Content-Encoding'), 'gzip')
        self.assertEqual(gzip.decompress(packed), body)
        self.assertLess(len(packed), len(body) / 4)
        for response in (plain, small):
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            self.assertIsNone(response.getheader('ETag'))
        book, _ = self.fetch('/api/demo/0/soq.xlsx', Cookie=self.cookie, Accept_Encoding='gzip')
        self.assertIsNone(book.getheader('Content-Encoding'))
        self.assertEqual(book.getheader('Cache-Control'), 'no-store')

    def test_revision_cycle(self):
        first = self.call('demo/state')
        added = self.apply(0, 'edit', EXTEND)
        self.assertEqual(added['diff']['cost'], 22020.91)
        self.assertEqual(added['diff']['calendar_days'], 6)
        self.assertEqual(added['model']['totals']['slab_m2'], 720)
        pitched = self.apply(1, 'edit', PITCH)
        self.assertEqual(pitched['model']['totals']['slab_m3'], 108)
        self.assertNotEqual(pitched['sheets']['GA-04'], added['sheets']['GA-04'])
        self.assertEqual(self.apply(2, 'undo')['model'], added['model'])
        self.assertEqual(self.apply(3, 'undo')['model'], first['model'])
        self.assertEqual(self.apply(4, 'redo')['model'], added['model'])
        self.assertEqual(self.apply(5, 'restore', 0)['bill'], first['bill'])

    def test_quantities_and_review_files(self):
        result = self.apply(0, 'edit', BOTH)
        for rev, expected in [(0, 90), (1, 108)]:
            book = load_workbook(BytesIO(self.call(f'demo/{rev}/soq.xlsx')))
            rows = list(book['Quantities'].values)
            self.assertEqual(rows[0], ('Item','Description','Quantity','Unit','Unit rate','Amount','Evidence'))
            self.assertEqual(len(set(row[0] for row in rows)), 14)
            items = {row[0]:row for row in rows[1:] if row[2] is not None}
            self.assertEqual(len(items), 8)
            self.assertEqual(items['3.1'][2:4], (expected,'m3'))
            self.assertEqual(items['4.3'][3], 'ea')
            self.assertIn('A101', items['3.1'][6])
            self.assertTrue(all(r[4:6] == (None, None) and f'R{rev}' in r[6] for r in items.values()))
        self.assertIn('Edited', items['3.1'][6])
        self.assertEqual(len(PdfReader(BytesIO(self.call('demo/1/drawings.pdf'))).pages),4)
        with ZipFile(BytesIO(self.call('demo/1/review.zip'))) as archive:
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['snapshot_hash'],result['checksum'])
            for name, digest in manifest['files'].items():
                self.assertEqual(sha256(archive.read(name)).hexdigest(),digest)

    def test_documented_dimensions_and_relative_edits(self):
        result = self.apply(0,'edit','Add another bay and increase slab thickness by 25 mm')
        self.assertEqual(result['model']['totals']['slab_m3'],126)
        edited = self.apply(1,'edit','Set width to 18 m and reduce eaves height by 0.5 m')
        self.assertEqual(edited['model']['totals']['slab_m2'],648)
        self.assertEqual(edited['model']['params']['height'],5.5)
        for message in ['add a bay at the east','change length by 6 m','increase thickness to 8 m',
                        'increase width by 3','add a bay and submit the tender']:
            self.call('demo/preview',dict(action='edit',rev=2,arg=message),422)
        self.assertEqual(self.call('demo/state')['rev'],2)

    def test_reject_invalid_changes(self):
        op = dict(action='edit', rev=0, arg=PITCH, token='test')
        self.call('demo/save',op,422)
        self.call('demo/preview',op,403,origin='https://example.org')
        self.call('demo/preview',dict(op,arg='Make it bigger'),422)
        self.call('demo/preview',dict(op,rev=9),409)
        self.assertEqual(self.call('demo/state')['rev'],0)

    def test_import_isolation_and_evidence(self):
        def body(files):
            return dict(files=[base64.b64encode(f).decode() for f in files])
        self.call('projects',body([drawing('A101',scale=False)]),422)
        self.assertEqual(self.call('projects'),['demo'])
        result = self.call('projects',body(pack(length=24, width=16)))
        self.assertEqual(result['model']['totals']['slab_m2'],384)
        fact = result['facts']['length'][0]
        self.assertEqual(fact['text'],'Slab length 24 m')
        self.assertEqual(result['documents'][0]['hash'],fact['hash'])
        path = result['id']+'/source/0'
        self.assertTrue(self.call(path).startswith(b'\x89PNG'))
        self.cookie = ''
        self.assertEqual(self.call('projects'),['demo'])
        self.call(path,status=422)

    def upload(self,*pdfs):
        return [base64.b64encode(data).decode() for data in pdfs]

    def commit(self, study, action, arg=None):
        path=study['id']+'/'
        op=dict(rev=study['rev'],action=action,arg=arg)
        preview=self.call(path+'preview',op)
        self.assertEqual(self.call(path+'state')['rev'],study['rev'])
        saved=self.call(path+'save',dict(op,token='save-'+str(study['rev']),checksum=preview['checksum']))
        self.assertEqual(saved['checksum'],preview['checksum'])
        return saved

    def test_conflicts_citations_and_undo(self):
        files=self.upload(drawing('A101'),drawing('A301',depth=125))
        blocked=self.call('projects',dict(files=files))
        path=blocked['id']+'/'
        self.assertIsNone(blocked['model'])
        self.assertNotIn('bill',blocked)
        self.assertEqual(blocked['issues'],['Conflicting thickness'])
        for file in ('soq.xlsx','drawings.pdf','review.zip'):
            self.call(path+'0/'+file,status=422)
        reason='Section confirmed by reviewer'
        decision=dict(index=1,value=.125,reason=reason)
        for other in (dict(index=0),dict(index=False),dict(reason='  '),dict(reason=1),dict(value=.09)):
            self.call(path+'preview',dict(rev=0,action='resolve',arg={'thickness':decision|other}),422)
        choice=self.commit(blocked,'resolve',{'thickness':decision})
        self.assertEqual(choice['selected']['thickness']['sheet'],'A301')
        self.assertEqual(choice['model']['totals']['slab_m3'],75)
        book=load_workbook(BytesIO(self.call(path+'1/soq.xlsx')))
        self.assertIn('Selected thickness from A301',str(list(book.active.values)))
        with ZipFile(BytesIO(self.call(path+'1/review.zip'))) as packfile:
            self.assertIn(reason,packfile.read('evidence.csv').decode())
            report = ' '.join(p.extract_text() for p in PdfReader(BytesIO(packfile.read('report.pdf'))).pages)
            self.assertIn(reason,' '.join(report.split()))
            self.assertIn('no resolved model',report)
        undone=self.commit(choice,'undo')
        self.assertIsNone(undone['model'])
        self.assertEqual(self.commit(undone,'redo')['model'],choice['model'])

    def test_new_sheet_requires_fresh_review(self):
        first=self.call('demo/state')
        arg=dict(files=self.upload(drawing('A301',depth=120,rev=2)))
        conflict=self.commit(first,'sheets',arg)
        self.assertIsNone(conflict['model'])
        self.assertEqual(conflict['documents'][3]['state'],'superseded')
        self.assertIsNone(self.call('demo/state')['model'])
        self.assertEqual(len(PdfReader(BytesIO(self.call('demo/0/drawings.pdf'))).pages),4)
        self.assertTrue(self.call('demo/source/8/1').startswith(b'\x89PNG'))
        self.call('demo/source/8/0',status=422)
        resolved=self.commit(conflict,'resolve',dict(thickness=dict(value=.12,index=1,reason='Later detail')))
        self.assertEqual(resolved['model']['totals']['slab_m3'],72)
        unchanged=self.commit(resolved,'sheets',dict(files=self.upload(drawing('S201',rev=2))))
        self.assertEqual(unchanged['decisions'],resolved['decisions'])
        revised=self.commit(unchanged,'sheets',dict(files=self.upload(drawing('A301',depth=120,rev=3))))
        self.assertIsNone(revised['model'])
        self.assertEqual(revised['decisions'],{})
        self.assertEqual(self.commit(revised,'restore',0)['model'],first['model'])

    def test_sheets_require_explicit_handling_of_design_changes(self):
        first=self.apply(0,'edit',EXTEND)
        arg=dict(files=self.upload(drawing('A101',rev=2)))
        self.call('demo/preview',dict(action='sheets',rev=1,arg=arg),422)
        kept=self.commit(first,'sheets',arg|dict(edits='keep'))
        self.assertEqual(kept['model']['totals']['slab_m2'],720)
        self.call('demo/preview',dict(action='sheets',rev=2,arg=arg|dict(edits='reset')),422)
        reset=self.commit(kept,'sheets',dict(files=self.upload(drawing('A101',rev=3)),edits='reset'))
        self.assertEqual(reset['model']['totals']['slab_m2'],600)

    def test_priced_schedule_handoff(self):
        from tests.test_schedule_review import priced
        data=priced(self.call('demo/0/soq.xlsx'))
        self.apply(0,'edit',EXTEND)
        query=dict(rev=0,workbook=base64.b64encode(data).decode())
        self.call('demo/schedule',query,409)
        result=self.call('demo/schedule',query|dict(rev=1))
        self.assertEqual(result['source'],0)
        book=load_workbook(BytesIO(base64.b64decode(result['workbook'])))
        rows={r[0]:r for r in book.active.values}
        self.assertEqual(rows['3.1'][2:6],(108,'m3',210.55,22739.4))
        self.assertEqual(rows['6.1'][5],200)
        self.assertEqual(self.call('demo/state')['rev'],1)

    def test_saved_wind_gravity_and_rerun(self):
        state=self.call('demo/state')
        pressure=dict(south_wall=0,north_wall=0,south_roof=400,north_roof=400)
        job=dict(kind='pressure',checksum=state['checksum'],inputs=pressure,source='Uniform trial')
        self.call('demo/studies',job|dict(inputs={'south_wall':1}),422)
        self.call('demo/studies',job|dict(source=''),422)
        self.assertEqual(self.call('demo/studies/0'),[])
        first=self.call('demo/studies',job)
        self.assertAlmostEqual(first['balance']['applied']['vertical_N'],400*30*20)
        self.assertAlmostEqual(first['balance']['reaction']['vertical_N'],-400*30*20)
        self.assertAlmostEqual(first['frames']['F000']['left'][1],-400*3*10)
        self.assertEqual(self.call('demo/studies',job),first)
        self.assertEqual(len(self.call('demo/studies/0')),1)
        path='demo/studies/'+first['id']+'/'
        self.assertEqual(self.call(path+'summary'),first)
        for image in ('surface.svg','f000.svg'):
            self.assertIn(b'<svg',self.call(path+image))
        with ZipFile(BytesIO(self.call(path+'review.zip'))) as z:
            self.assertEqual(json.loads(z.read('revision.json'))['checksum'],state['checksum'])
            self.assertIn('results.json',PdfReader(BytesIO(z.read('review.pdf'))).attachments)
        updated=self.apply(0,'edit',BOTH)
        self.call('demo/studies',job,409)
        self.assertEqual(self.call('demo/studies/1'),[])
        second=self.call('demo/studies',job|dict(checksum=updated['checksum']))
        self.assertNotEqual(first['id'],second['id'])
        self.assertEqual([(r['rev'],r['id']) for r in self.call('demo/studies')],
                         [(1,second['id']),(0,first['id'])])
        self.assertAlmostEqual(second['balance']['applied']['vertical_N'],400*36*20)
        self.assertEqual(self.call(path+'summary'),first)
        gravity=self.call('demo/studies',dict(kind='gravity',inputs={},checksum=updated['checksum']))
        self.assertEqual(gravity['values'],updated['model']['analysis']['summary'])
        self.cookie=''
        self.call('projects')
        self.call(path+'summary',status=422)

    def test_survey_separate_slopes_and_coverage(self):
        state=self.call('demo/state')
        # Ground z = 0.04 x - 0.6. Formation at -0.30 crosses at x=7.5.
        csv='x,y,z\n-10,-10,-1\n-10,40,-1\n40,40,1\n40,-10,1'
        job=dict(kind='earthworks',inputs=dict(csv=csv,drop=.15),checksum=state['checksum'],source='Local trial')
        result=self.call('demo/studies',job)
        self.assertAlmostEqual(result['values']['fill_m3'],.5*7.5*20*.3)
        self.assertAlmostEqual(result['values']['cut_m3'],.5*22.5*20*.9)
        path='demo/studies/'+result['id']+'/'
        self.assertTrue(self.call(path+'plan.png').startswith(b'\x89PNG'))
        with ZipFile(BytesIO(self.call(path+'review.zip'))) as archive:
            self.assertTrue({'civil.pdf','civil.gpkg','design-001.xml','design-001.dxf'}<=set(archive.namelist()))
        for invalid in ['x,y,z\n0,0,0\n1,0,0\n0,1,0',csv+'\n40,40,2',csv+'\n10,10,nan']:
            self.call('demo/studies',job|dict(inputs=dict(csv=invalid,drop=.15)),422)
        self.assertEqual(len(self.call('demo/studies/0')),1)

    def ifc_job(self, mode, **args):
        return dict(kind='ifc', source='Independent IFC review', checksum=self.call('demo/state')['checksum'],
                    inputs=dict(mode=mode,clearance=0,**args))

    def test_review_independent_ifc_and_compare(self):
        from tests.test_exchange_import import FOREIGN
        file, moved = self.upload(FOREIGN, FOREIGN.replace(b'1000.,2000.,0.',b'1300.,2000.,0.'))
        job=self.ifc_job('inspect',file=file)
        result=self.call('demo/studies',job)
        self.assertEqual(result['elements'][0]['origin'],[11,2,2])
        self.assertAlmostEqual(result['elements'][0]['body_volume_m3'],2.4)
        self.assertEqual(result['inputs']['source']['metres'],.001)
        self.assertNotIn('file',result['inputs'])
        self.assertEqual(result['report']['issues'],[])
        path='demo/studies/'+result['id']+'/'
        self.assertEqual(self.call(path+'model.ifc'),FOREIGN)
        self.assertTrue(self.call(path+'model.glb').startswith(b'glTF'))
        self.call(path+'topics',status=422)
        compare=self.ifc_job('compare',file=moved,previous=file)
        revised=self.call('demo/studies',compare)
        changes=revised['changes']['changed']
        self.assertAlmostEqual(changes[result['elements'][0]['id']]['translation_m'][0],.3)
        self.assertTrue(self.call('demo/studies/'+revised['id']+'/previous.glb').startswith(b'glTF'))
        other=self.upload(FOREIGN.replace(b'1WxuVX',b'2WxuVX'))[0]
        self.call('demo/studies',self.ifc_job('compare',file=other,previous=file),422)
        self.call('demo/studies',self.ifc_job('inspect',file='eA=='),422)
        self.assertEqual(len(self.call('demo/studies')),2)

    def test_cross_model_review_with_bcf_history(self):
        from tests.test_exchange_import import FOREIGN
        from vouch.exchange import read_bcf, import_ifc
        job=self.ifc_job('combine',file=self.upload(FOREIGN)[0],placement=[0,0,-2.05,0])
        self.call('demo/studies',job,422)
        job['inputs']['evidence']='Test grid 1'
        result=self.call('demo/studies',job)
        issue,=result['report']['issues']
        self.assertAlmostEqual(issue['depth_m'],.05)
        self.assertIn('local::slab',issue['elements'])
        self.assertTrue(result['report']['cross_source_only'])
        path='demo/studies/'+result['id']+'/'
        before=self.call(path+'topics')
        topic=before['topics'][0]
        self.assertEqual(topic['status'],'Open')
        note=dict(author='Reviewer',status='In progress',topic=topic['topic'],
                  comment='Check wall level',checksum=before['checksum'])
        self.call(path+'topics',note|dict(comment=''),422)
        updated=self.call(path+'topics',note)
        self.call(path+'topics',note,409)
        self.call(path+'topics',note|dict(status='Resolved',comment='Moved in next design',checksum=updated['checksum']))
        reviewed=self.call(path+'reviewed.bcf')
        self.assertEqual(sha256(reviewed).hexdigest(),self.call(path+'topics')['checksum'])
        exported=import_ifc(self.call(path+'model.ifc'))
        final=read_bcf(reviewed,exported)['topics'][0]
        self.assertEqual(final['status'],'Resolved')
        self.assertEqual(len(final['comments']),2)
        self.assertEqual(final['comments'][0]['text'],note['comment'])
        with ZipFile(BytesIO(self.call(path+'review.zip'))) as archive:
            self.assertEqual(archive.read('source.ifc'),FOREIGN)
            self.assertEqual(sha256(archive.read('issues.bcf')).hexdigest(),before['checksum'])
            self.assertEqual(json.loads(archive.read('alignment.json'))['incoming']['transform']['origin'],[0,0,-2.05])
        self.assertEqual(self.call('demo/state')['rev'],0)
        job['inputs'].update(placement=[0,0,-1.95,0],clearance=60)
        gap,=self.call('demo/studies',job)['report']['issues']
        self.assertAlmostEqual(gap['gap_m'],.05)
        self.cookie=''
        self.call('projects')
        self.call(path+'reviewed.bcf',status=422)

    def test_legacy_ifc_review_and_current_model(self):
        from tests.test_exchange_import import training_ifc2x3
        from vouch.exchange import import_ifc
        legacy=self.call('demo/studies',self.ifc_job('inspect',file=self.upload(training_ifc2x3())[0]))
        self.assertEqual(legacy['inputs']['source']['schema'],'IFC2X3')
        self.assertEqual(len(import_ifc(self.call('demo/studies/'+legacy['id']+'/model.ifc'))['elements']),
                         len(legacy['elements']))
        job=self.ifc_job('current')
        result=self.call('demo/studies',job)
        self.assertTrue(result['report']['issues'])
        self.assertEqual(len(result['elements']),len(self.call('demo/state')['model']['elements']))
        self.assertEqual(self.call('demo/studies',job),result)
        self.assertEqual(len(self.call('demo/studies')),2)

    def test_study_quantity_handoff(self):
        from tests.test_exchange_import import FOREIGN
        from vouch.schedule_review import read_rows
        def export(result,selected):
            path='demo/studies/'+result['id']+'/quantities'
            return read_rows(base64.b64decode(self.call(path,dict(selected=selected))['workbook']))
        source=self.upload(FOREIGN)[0]
        incoming=self.call('demo/studies',self.ifc_job('inspect',file=source))
        uid=incoming['elements'][0]['id']
        result=export(incoming,[uid])
        row,=[r for r in result.values() if r[2] is not None]
        self.assertAlmostEqual(row[2],2.4)
        self.assertEqual(row[3:6],['m3',None,None])
        self.assertIn(uid,row[6])
        self.assertIn(sha256(FOREIGN).hexdigest(),row[6])
        path='demo/studies/'+incoming['id']+'/quantities'
        for body in [dict(selected=[uid,uid]),dict(selected=['unknown']),dict(selected=[]),
                     dict(selected=[uid],volume=1),dict(selected=None)]:
            self.call(path,body,422)
        revised=self.upload(FOREIGN.replace(b'#14,3000.',b'#14,4000.'))[0]
        comparison=self.call('demo/studies',self.ifc_job('compare',file=revised,previous=source))
        self.assertAlmostEqual(export(comparison,[uid])[row[0]][2],3.2)
        state=self.call('demo/state')
        points='x,y,z\n-10,-10,-1\n-10,40,-1\n40,40,1\n40,-10,1'
        study=self.call('demo/studies',dict(kind='earthworks',inputs=dict(csv=points,drop=.15),
                                            checksum=state['checksum'],source='Survey trial'))
        self.apply(0,'edit',EXTEND)
        earth=export(study,None)
        self.assertEqual(earth['E.1'][2],202.5)
        self.assertEqual(earth['E.2'][2],22.5)
        self.assertIn('R0',earth['E.1'][6])
        self.assertIn(study['id'],earth['E.1'][6])
        self.assertEqual(export(incoming,[uid]),result)

    def test_gravity_to_footing_contact_and_geometry_change(self):
        import math
        initial=self.call('demo/state')
        trial=dict(unit_weight=24,additional_load=0,pressure_limit=80)
        job=dict(kind='footings',inputs=trial,checksum=initial['checksum'],source='Trial concrete and pressure')
        first=self.call('demo/studies',job)
        # One half of the total downward rafter load plus one concrete pad.
        expected=4500*10/math.cos(math.radians(10))+24000*1.2*1.2*.5
        for base in first['values'].values():
            self.assertAlmostEqual(base['downward_N'],expected)
            bearing=base['bearing']
            self.assertEqual(bearing['contact'],'partial')
            # No-tension strip. Triangle centroid is one third of the loaded width from the edge.
            contact=3*(.6-abs(base['transverse_eccentricity_m']))*1.2
            self.assertAlmostEqual(bearing['max_pressure_Pa'],2*expected/contact,places=5)
            self.assertGreater(bearing['criterion_ratio'],1)
        self.assertAlmostEqual(first['height'],.65)
        pdf=self.call('demo/studies/'+first['id']+'/review.pdf')
        self.assertIn('results.json',PdfReader(BytesIO(pdf)).attachments)
        for invalid in [dict(unit_weight=0),dict(additional_load=-1),dict(pressure_limit=0),dict(width=20)]:
            self.call('demo/studies',job|dict(inputs=trial|invalid),422)
        wider=self.apply(0,'edit','Set pad width to 1.8 m')
        self.call('demo/studies',job,409)
        second=self.call('demo/studies',job|dict(checksum=wider['checksum'],inputs=trial|dict(pressure_limit=None)))
        self.assertEqual(second['size'],[1.8,1.2,.5])
        self.assertAlmostEqual(second['weight'],25.92)
        self.assertAlmostEqual(wider['model']['totals']['pads_m3'],12*1.8*1.2*.5)
        for base in second['values'].values():
            bearing=base['bearing']
            self.assertEqual(bearing['contact'],'full')
            self.assertIsNone(bearing['criterion_ratio'])
            e=abs(base['transverse_eccentricity_m'])
            self.assertAlmostEqual(bearing['max_pressure_Pa'],base['downward_N']*(1+6*e/1.8)/(1.8*1.2))
        touching=self.apply(1,'edit','Set pad length to 6 m')
        self.call('demo/studies',job|dict(checksum=touching['checksum']),422)
        self.assertEqual(self.call('demo/studies/'+first['id']+'/summary'),first)

    def test_alternatives_share_one_baseline_and_recheck_assumptions(self):
        state=self.call('demo/state')
        key=state['checksum']
        def study(kind,inputs):
            return self.call('demo/studies',dict(kind=kind,checksum=key,source='Trial '+kind,inputs=inputs))['id']
        pads=study('footings',dict(unit_weight=24,additional_load=0,pressure_limit=80))
        wind=study('pressure',dict(south_wall=0,north_wall=0,south_roof=400,north_roof=400))
        terrain=study('earthworks',dict(csv='x,y,z\n-10,-10,-1\n-10,40,-1\n40,40,1\n40,-10,1',drop=.15))
        args=dict(edits=['Set pad width to 1.8 m',EXTEND],checks=[pads,wind,terrain],confirmed=True)
        job=dict(kind='options',source='Design alternatives',inputs=args,checksum=key)
        for override in [dict(confirmed=False),dict(checks=[wind,wind]),dict(edits=[]),dict(edits=['set width to 80 m'])]:
            self.call('demo/studies',job|dict(inputs=args|override),422)
        result=self.call('demo/studies',job)
        base,a,b=result['cases']
        self.assertEqual(self.call('demo/state')['checksum'],key)
        self.assertEqual(base['total'],state['bill']['total'])
        self.assertAlmostEqual(a['delta'],round(4.32*(205*1.06+1.2*50+.3*90),2))
        self.assertAlmostEqual(a['contact_pct'],100)
        self.assertGreater(base['peak_kPa'],a['peak_kPa'])
        self.assertAlmostEqual(a['vertical_kN'],240)
        self.assertAlmostEqual(b['vertical_kN'],288)
        self.assertAlmostEqual(a['fill_m3'],22.5)
        self.assertAlmostEqual(b['fill_m3'],.5*13.5*20*.54)
        self.assertEqual(b['total'],153258.99)
        self.assertEqual(b['peak_kPa'],base['peak_kPa'])
        path='demo/studies/'+result['id']+'/'
        self.assertIn(b'<svg',self.call(path+'a.svg'))
        with ZipFile(BytesIO(self.call(path+'review.zip'))) as archive:
            self.assertIn('B/pressure/review.pdf',archive.namelist())
            sheet=load_workbook(BytesIO(archive.read('comparison.xlsx'))).active
            self.assertEqual(sheet.cell(2,4).value,b['total'])
        draft=dict(rev=0,action='edit',arg=a['edit'],expected=a['checksum'])
        self.call('demo/preview',draft|dict(arg=EXTEND),422)
        self.assertEqual(self.call('demo/preview',draft)['checksum'],a['checksum'])
        saved=self.call('demo/save',draft|dict(checksum=a['checksum'],token='choose-a'))
        self.assertEqual(saved['bill']['total'],a['total'])
        self.call('demo/studies',job|dict(checksum=saved['checksum']),422)
        self.assertEqual(self.call(path+'summary'),result)

    def test_custom_rates_change_estimates_options_and_report_only(self):
        import csv
        from io import StringIO
        before=self.call('demo/state')
        self.assertEqual(before['priceInputs']['slab_m3'],
                         dict(mat=210,hours=0.8,charge=50,wage=50,out=10))
        self.assertEqual(before['priceInputs']['wall_m2']['mat'],31.9)
        raw=self.call('demo/0/rates.csv').decode()
        table=list(csv.reader(StringIO(raw)))
        slab=next(r for r in table if r[0]=='slab_m3')
        prior=next(r for r in before['bill']['rows'] if r['metric']=='slab_m3')
        def rates():
            out=StringIO()
            csv.writer(out).writerows(table)
            return dict(basis='Internal NZD trial',csv=out.getvalue())
        for index,value in [(1,'kg'),(2,'=SUM(1)'),(2,'-1'),(2,''),(3,'5'),(4,'')]:
            original=slab[index]
            slab[index]=value
            self.call('demo/preview',dict(action='rates',rev=0,arg=rates()),422)
            slab[index]=original
        self.call('demo/preview',dict(action='rates',rev=0,arg=dict(basis='Rates',csv=raw+raw)),422)
        from vouch.rates import rate_csv,read_rates
        slab[4]='0.000000001'
        small=read_rates(rates())
        self.assertEqual(small['rates']['slab_m3']['labour_h'],1e-9)
        self.assertEqual(read_rates(dict(basis='Small',csv=rate_csv(small)))['rates'],small['rates'])
        slab[2:]=['250','0.05','0.8','50','0.1','100']
        after=self.commit(before,'rates',rates())
        self.assertEqual(before['model'],after['model'])
        self.assertTrue(after['customRates'])
        self.assertIn('7 of 8 rates match the sample',after['bill']['basis'])
        self.assertEqual(after['programme'],before['programme'])
        self.assertEqual(after['diff']['cost'],90*(312.5-prior['rate']))
        self.assertTrue(after['diff']['price_change'])
        self.assertEqual(after['diff']['cost_items']['slab_m3'],after['diff']['cost'])
        self.assertEqual(self.call('demo/0/rates.csv').decode(),raw)
        self.assertIn('slab_m3,m3,250',self.call('demo/1/rates.csv').decode())
        with ZipFile(BytesIO(self.call('demo/1/review.zip'))) as archive:
            self.assertEqual(json.loads(archive.read('bill.json'))['total'],after['bill']['total'])
            self.assertEqual(archive.read('rates.csv'),self.call('demo/1/rates.csv'))
            self.assertEqual(json.loads(archive.read('changes.json'))['cost'],after['diff']['cost'])
            self.assertIn('Internal NZD trial',archive.read('bill.csv').decode())
        unpriced=load_workbook(BytesIO(self.call('demo/1/soq.xlsx'))).active
        self.assertIsNone(next(r for r in unpriced.values if r[0]=='3.1')[4])
        trial=self.call('demo/studies',dict(kind='options',checksum=after['checksum'],source='Bays',
                                            inputs=dict(edits=[EXTEND])))
        self.assertEqual(trial['cases'][0]['total'],after['bill']['total'])
        enlarged=self.commit(after,'edit',EXTEND)
        self.assertEqual(enlarged['bill']['total'],trial['cases'][1]['total'])
        self.assertEqual(enlarged['bill']['total'],153258.99+108*(312.5-prior['rate']))
        reset=self.commit(enlarged,'rates',None)
        self.assertFalse(reset['customRates'])
        self.assertEqual(reset['bill']['total'],153258.99)
        self.assertEqual(self.commit(reset,'undo')['bill'],enlarged['bill'])

    def test_programme_calendar_replay_and_exchange(self):
        from copy import deepcopy
        from xml.etree import ElementTree
        first=self.call('demo/state')
        initial=first['programme']['calendar']
        plan=dict(deepcopy(initial),source='Crew plan A',crew_holidays={'Roofers':['2027-03-10','2027-03-11']})
        plan['resources']['roof']['per_day']=100
        invalid=[dict(plan,start='2027-02-29'),dict(plan,workdays=[]),dict(plan,workdays=[True]),
                 dict(plan,workdays=[2,2]),dict(plan,source='  '),dict(plan,holidays=['2027-01-01']*2),
                 dict(plan,crew_holidays={'Other':[]}),dict(plan,resources={})]
        for key,value in [('crew',''),('per_day',True),('per_day',0),('per_day',1e-6)]:
            bad=deepcopy(plan)
            bad['resources']['roof'][key]=value
            invalid.append(bad)
        for bad in invalid:
            self.call('demo/preview',dict(rev=0,action='programme',arg=bad),422)
        after=self.commit(first,'programme',plan)
        self.assertTrue(after['customProgramme'])
        self.assertEqual(after['bill'],first['bill'])
        self.assertEqual(after['model'],first['model'])
        self.assertTrue(after['diff']['programme_change'])
        tasks={t['id']:t for t in after['programme']['tasks']}
        roof=tasks['roof']
        self.assertEqual(roof['shifts'],['2027-03-09','2027-03-12','2027-03-15','2027-03-16',
                                         '2027-03-17','2027-03-18','2027-03-19'])
        self.assertEqual(after['diff']['calendar_days'],3)
        self.assertTrue(roof['critical'])
        self.assertFalse(tasks['walls']['critical'])
        xml=self.call('demo/1/project.xml')
        old_xml=self.call('demo/0/project.xml')
        self.assertNotIn(b'2027-03-11T00:00:00',old_xml)
        root=ElementTree.fromstring(xml)
        item=next(t for t in root.findall('.//{*}Task') if t.findtext('{*}Name').startswith('roof /'))
        self.assertEqual(item.findtext('{*}Finish'),'2027-03-19T17:00:00')
        self.assertEqual(len(item.findall('{*}PredecessorLink')),6)
        self.assertIn(b'2027-03-11T00:00:00',xml)
        xer=self.call('demo/1/activities.xer')
        self.assertIn(b'2027-03-19 17:00',xer)
        with ZipFile(BytesIO(self.call('demo/1/review.zip'))) as archive:
            self.assertEqual(archive.read('project.xml'),xml)
            self.assertEqual(archive.read('activities.xer'),xer)
            self.assertEqual(json.loads(archive.read('changes.json'))['calendar_days'],3)
            self.assertIn(b'Crew plan A',archive.read('programme.csv'))
        trial=self.call('demo/studies',dict(kind='options',checksum=after['checksum'],source='Test',
                                            inputs=dict(edits=[EXTEND])))
        self.assertEqual(trial['cases'][0]['finish'],roof['end'])
        larger=self.commit(after,'edit',EXTEND)
        self.assertEqual(max(t['end'] for t in larger['programme']['tasks']),trial['cases'][1]['finish'])
        shared=deepcopy(plan)
        shared.update(workdays=list(range(7)),crew_holidays={},holidays=[])
        shared['resources']['walls']['crew']='Roofers'
        saved=self.commit(larger,'programme',shared)
        linked={t['id']:t for t in saved['programme']['tasks']}
        self.assertIn('roof',linked['walls']['links'])
        self.assertGreater(linked['walls']['start'],linked['roof']['end'])
        reset=self.commit(saved,'programme',None)
        self.assertEqual(reset['programme']['calendar'],initial)
        self.assertEqual(self.commit(reset,'undo')['programme'],saved['programme'])

    def detail(self,state,kind,inputs,status=200):
        return self.call('demo/studies',dict(kind=kind,checksum=state['checksum'],source='Synthetic test',
                                             inputs=inputs),status)

    def detail_rows(self,record):
        result=self.call('demo/studies/'+record['id']+'/quantities',dict(selected=None))
        return list(load_workbook(BytesIO(base64.b64decode(result['workbook']))).active.values)[2:]

    def test_reinforcement_layers_quantity_and_blocked_exports(self):
        from math import pi
        from vouch.exchange import import_ifc
        state=self.call('demo/state')
        layer=dict(axis='x',face='low',diameter=12,spacing=200,depth=35,edge=50,end=40)
        data=dict(host='F000-south-pad',material='Trial steel',density=7850,cover=30,clear=5,stock=12000,
                  layers=[layer,dict(layer,axis='y',depth=55)])
        for patch in (dict(host='missing'),dict(layers=[]),dict(layers=[dict(layer,edge=-1)]),
                      dict(layers=[dict(layer,axis='z')]),dict(stock=None),dict(cover=True)):
            self.detail(state,'rebar',dict(data,**patch),422)
        ok=self.detail(state,'rebar',data)
        self.assertEqual(ok['total_bars'],14)
        self.assertAlmostEqual(ok['total_m'],14*1.12)
        expected=14*1.12*pi*.006**2*7850
        self.assertAlmostEqual(ok['total_kg'],expected)
        self.assertAlmostEqual(ok['minimum_bar_gap']['measured_m'],.008)
        root='demo/studies/'+ok['id']+'/'
        self.assertEqual(len(import_ifc(self.call(root+'bars.ifc'))['elements']),14)
        self.assertEqual(self.call(root+'l2.svg').count(b'data-bar='),7)
        self.assertTrue(PdfReader(BytesIO(self.call(root+'review.pdf'))).pages)
        rows=self.detail_rows(ok)
        self.assertEqual(len(rows),2)
        self.assertAlmostEqual(sum(row[2] for row in rows),expected)
        self.assertTrue(all(r[3:6]==('kg',None,None) and data['host'] in r[6] for r in rows))
        conflict=self.detail(state,'rebar',dict(data,clear=10))
        self.assertEqual(conflict['counts'],{'bar_gap':49})
        path='demo/studies/'+conflict['id']+'/'
        self.call(path+'quantities',dict(selected=None),422)
        self.call(path+'bars.ifc',status=422)
        with ZipFile(BytesIO(self.call(path+'review.zip'))) as pack:
            self.assertIn(b'geometry_conflict',pack.read('bars.csv'))
            self.assertNotIn('bars.ifc',pack.namelist())
        large=self.detail(state,'rebar',dict(data,host='slab'))
        self.assertEqual(large['total_bars'],252)
        self.assertEqual(large['overlength_layers'],['l1','l2'])
        self.call('demo/studies/'+large['id']+'/quantities',dict(selected=None),422)
        later=self.commit(state,'edit',EXTEND)
        self.detail(state,'rebar',data,409)
        updated=self.detail(later,'rebar',dict(data,host='slab'))
        self.assertEqual(updated['total_bars'],282)
        self.assertEqual(self.call(root+'summary'),ok)

    def test_panel_layout_and_insufficient_sheet_stock(self):
        state=self.call('demo/state')
        data=dict(host='slab',faces=['x-','x+','y-','y+'],material='Trial plywood',thickness=17,
                  width=2400,height=1200,stock_width=2500,stock_height=1250,count=20,gap=5,margin=8,turn=True)
        for patch in (dict(faces=[]),dict(faces=['x-','x-']),dict(count=0),dict(host='missing'),dict(thickness=-1)):
            self.detail(state,'formwork',dict(data,**patch),422)
        study=self.detail(state,'formwork',data)
        self.assertEqual(study['values']['panel_count'],2*(13+9))
        self.assertEqual(study['values']['contact_m2'],2*(30+20)*.15)
        self.assertTrue(study['checks'][0]['agrees'])
        self.assertAlmostEqual(study['values']['board_m2'],15+4*.017*.15)
        rows=self.detail_rows(study)
        self.assertEqual([r[2] for r in rows],[3,3,4.5,4.5])
        self.assertTrue(all('Do not count twice' in r[6] for r in rows))
        for count in (1,20):
            result=self.detail(state,'formwork',dict(data,count=count))
            path='demo/studies/'+result['id']+'/'
            with ZipFile(BytesIO(self.call(path+'review.zip'))) as pack:
                self.assertIn('model.ifc',pack.namelist())
                self.assertIn('cuts.csv',pack.namelist())
                drawings=[k for k in pack.namelist() if k.endswith('.dxf')]
                if count==1:
                    self.assertGreater(result['values']['unplaced'],0)
                    self.assertFalse(drawings)
                    self.call(path+'quantities',dict(selected=None),422)
                else:
                    self.assertEqual(len(drawings),result['values']['sheets'])
                    self.assertEqual(result['values']['unplaced'],0)

    def test_document_chat_training_pack_and_source_integrity(self):
        doc=self.call('packs/source-review',{})
        self.assertEqual(doc['conflicts'],['thickness'])
        self.assertEqual(self.call('packs/source-review',{})['id'],doc['id'])
        selected=[d['sha256'] for d in doc['documents'] if d['kind']=='pdf']
        study=self.call('projects',dict(pack=doc['id'],selected=selected))
        path=study['id']+'/evidence'
        query=dict(question='Do the documents agree on slab thickness?',rev=0)
        self.assertEqual(self.call(path,query)['matches'][0]['value'],.125)
        source=self.http.root/self.cookie.split('=')[1]/'packs'/doc['id']/doc['documents'][-1]['sha256']
        source.write_bytes(b'changed')
        self.assertIn('integrity',self.call(path,query,422)['error'])

    def test_document_chat_model_conflict_review_and_undo(self):
        files=[dict(name=f'{i}.pdf',body=base64.b64encode(raw).decode()) for i,raw in enumerate(pack())]
        files += [dict(name=name,body=base64.b64encode(raw).decode()) for name,raw in [
            ('Pricing.csv',b'Note,Value,Unit\nSlab thickness,125,mm'),
            ('Notes.txt',b'Fire doors to stairwell\nSave revision\nRoof pitch: 10 degrees')]]
        origin=self.call('packs',dict(title='Review test',files=files))
        saved=self.call('projects',dict(pack=origin['id'],selected=[d['sha256'] for d in origin['documents'][:-2]]))
        root=saved['id']+'/'
        ask=root+'evidence'
        question=dict(question='How thick is the slab?',rev=0)
        answer=self.call(ask,question)
        self.assertIn('different values',answer['summary'])
        self.assertEqual(answer['modelValue'],.15)
        ref=answer['matches'][0]
        self.assertEqual((ref['name'],ref['location'],ref['value']),('Pricing.csv','Row 2',.125))
        self.assertTrue(ref['canPreview'])
        self.assertFalse(ref['agrees'])
        self.assertEqual({h['sheet'] for h in answer['matches'] if h.get('agrees')},{'A101','A301'})
        self.assertTrue(all(h['box'] for h in answer['matches'] if h.get('agrees')))
        self.assertIn('matches',self.call(ask,dict(question='What about roof pitch?',rev=0))['summary'])
        self.assertEqual(self.call(ask,dict(question='Find fire doors',rev=0))['matches'][0]['text'],
                         'Fire doors to stairwell')
        self.assertEqual(self.call(ask,dict(question='Find save revision',rev=0))['matches'][0]['location'],'Line 2')
        self.assertEqual(self.call(ask,dict(question='Find lead paint',rev=0))['count'],0)
        for change in [dict(rev=False),dict(question=' '),dict(question='slab width and roof pitch'),
                       dict(question='x'*1001),dict(pack=origin['id'])]:
            self.call(ask,dict(question,**change),422)
        self.assertEqual(self.call(root+'state')['checksum'],saved['checksum'])
        arg=dict(file=ref['hash'],index=ref['index'],reason='Price only the alternative slab')
        revised=self.commit(saved,'cite',arg)
        self.assertEqual(revised['model']['totals']['slab_m3'],30*20*125/1000)
        # The reduced depth also removes a 25 mm strip around the slab perimeter.
        slab=30*20*(125-150)/1000*260
        edge=2*(30+20)*(125-150)/1000*60
        self.assertEqual(revised['diff']['cost'],slab+edge)
        self.call(ask,question,422)
        latest=self.call(ask,dict(question,rev=1))
        self.assertEqual(latest['modelValue'],.125)
        self.assertIn('Pricing.csv · Row 2',latest['basis'])
        self.assertTrue(next(h for h in latest['matches'] if h['name']=='Pricing.csv')['agrees'])
        self.assertEqual(self.commit(revised,'undo')['model']['totals']['slab_m3'],30*20*150/1000)
        self.cookie=''
        self.call('projects')
        self.call(ask,dict(question,rev=2),422)

    def test_document_chat_without_pack_and_superseded_drawings(self):
        result=self.call('demo/evidence',dict(question='What do the drawings say about slab thickness?',rev=0))
        self.assertTrue(all(hit['agrees'] and not hit['canPreview'] for hit in result['matches']))
        files=[drawing('A101',rev=1,depth=125),drawing('A101',rev=2)]
        study=self.call('projects',dict(files=[base64.b64encode(raw).decode() for raw in files]))
        data=self.call(study['id']+'/evidence',dict(question='slab depth',rev=0))
        self.assertIn('matches',data['summary'])
        self.assertEqual([h['role'] for h in data['matches']],['active','superseded'])
        self.assertNotIn('agrees',data['matches'][1])

    def test_tender_pack_mixed_evidence_and_selected_sources(self):
        from docx import Document
        from openpyxl import Workbook
        from tests.test_drawing_review import alternate
        def upload(name,body):
            return dict(name=name,body=base64.b64encode(body).decode())
        book=Workbook()
        sheet=book.active
        sheet.title='Takeoff'
        sheet.append(['Slab thickness',125,'mm'])
        sheet.append(['=2+3'])
        stream=BytesIO()
        book.save(stream)
        doc=Document()
        doc.add_paragraph('Synthetic site report')
        doc.add_table(rows=1,cols=1).cell(0,0).text='Trial bearing value'
        word=BytesIO()
        doc.save(word)
        pdf=alternate()
        files=[upload('ST-12.pdf',pdf),upload('again.pdf',pdf),upload('Measures.xlsx',stream.getvalue()),
               upload('Notes.docx',word.getvalue()),upload('notes.txt',b'Slab thickness: 180 mm'),
               upload('rates.csv',b'Trade,Amount\nConcrete,5020')]
        args=dict(title='Example',files=files)
        result=self.call('packs',args)
        uid=result['id']
        root='packs/'+uid
        self.assertEqual(self.call(root),result)
        self.assertEqual(self.call('packs',args),result)
        self.assertEqual(self.call('packs'),[dict(id=uid,title='Example')])
        self.assertEqual(result['conflicts'],['thickness'])
        self.assertEqual(len(result['documents']),5)
        self.assertEqual(result['duplicates'][0]['original'],'ST-12.pdf')
        plan,rates,notes,text,csv=result['documents']
        self.assertEqual(plan['pages'][0]['sheet'],'ST-12')
        self.assertEqual(rates['entries'][0]['location'],'Takeoff row 1')
        self.assertEqual(rates['entries'][0]['value'],.125)
        self.assertEqual(text['entries'][0]['value'],.18)
        self.assertEqual(notes['entries'][1]['text'],'Trial bearing value')
        self.assertEqual(csv['entries'][1]['location'],'Row 2')
        self.assertIn(b"'=2+3",self.call(root+'/register.csv'))
        key=plan['sha256']
        self.assertTrue(self.call(root+'/'+key+'/1').startswith(b'\x89PNG'))
        self.call(root+'/'+key+'/2',status=422)
        for selection in ([],[key,key],[rates['sha256']],['bad']):
            self.call('projects',dict(pack=uid,selected=selection),422)
        saved=self.call('projects',dict(pack=uid,selected=[key]))
        self.assertEqual(saved['model']['totals']['slab_m3'],40.5)
        self.assertEqual(saved['documents'][0]['hash'],key)
        self.assertEqual(saved['tender'],dict(id=uid,title='Example',conflicts=['thickness'],selected=[key],excluded=4))
        revised=self.commit(saved,'edit','Increase slab thickness by 25 mm')
        self.assertEqual(revised['tender'],saved['tender'])
        with ZipFile(BytesIO(self.call(saved['id']+'/1/review.zip'))) as archive:
            self.assertEqual(json.loads(archive.read('tender-origin.json')),saved['tender'])
        book=load_workbook(BytesIO(self.call(saved['id']+'/1/soq.xlsx')))
        self.assertIn(uid[:12],book.active['G3'].value)
        self.cookie=''
        self.call('projects')
        self.assertEqual(self.call('packs'),[])
        self.call(root,status=422)
        self.call('projects',dict(pack=uid,selected=[key]),422)

    def test_tender_pack_scans_and_atomic_rejection(self):
        def upload(name,body):
            return dict(name=name,body=base64.b64encode(body).decode())
        for name,body in [('../a.pdf',b'bad'),('bad.xlsx',b'not zip'),('empty.txt',b''),
                          ('bad.zip',b'x'),('broken.pdf',b'bad pdf'),('table.csv',b'"broken')]:
            self.call('packs',dict(title='Trial',files=[upload('a.txt',b'valid'),upload(name,body)]),422)
            self.assertEqual(self.call('packs'),[])
        scan=drawing('A101',scan=True)
        result=self.call('packs',dict(title='Scan',files=[upload('scan.pdf',scan)]))
        doc=result['documents'][0]
        self.assertEqual(doc['pages'][0]['method'],'ocr')
        self.assertTrue(any('SLAB' in x['text'].upper() for x in doc['entries']))
        self.assertTrue(all('confidence' in x and len(x['box'])==4 for x in doc['entries']))

    def test_cited_tender_override_undo_manual_edits_and_report(self):
        from docx import Document
        files=[dict(name=f'{i}.pdf',body=base64.b64encode(raw).decode()) for i,raw in enumerate(pack())]
        files.append(dict(name='Pricing.csv',body=base64.b64encode(b'Note,Value,Unit\nSlab thickness,125,mm').decode()))
        result=self.call('packs',dict(title='Thickness check',files=files))
        pdfs=[d['sha256'] for d in result['documents'][:-1]]
        start=self.call('projects',dict(pack=result['id'],selected=pdfs))
        root=start['id']+'/'
        arg=dict(file=result['documents'][-1]['sha256'],index=1,reason='Trial pricing basis')
        for patch in [dict(index=0),dict(index=True),dict(index=-1),dict(reason=' '),dict(value=.12),dict(file='0'*64)]:
            self.call(root+'preview',dict(action='cite',rev=0,arg=dict(arg,**patch)),422)
        cited=self.commit(start,'cite',arg)
        self.assertEqual(cited['model']['totals']['slab_m3'],75)
        self.assertEqual(cited['citations']['thickness']['location'],'Row 2')
        with ZipFile(BytesIO(self.call(root+'1/review.zip'))) as review:
            self.assertEqual(json.loads(review.read('tender-decisions.json')),cited['citations'])
            self.assertIn('Trial pricing basis',review.read('evidence.csv').decode())
            report=Document(BytesIO(review.read('report.docx')))
            self.assertIn('Pricing.csv / Row 2',' '.join(p.text for p in report.paragraphs))
        book=load_workbook(BytesIO(self.call(root+'1/soq.xlsx')))
        row=next(r for r in book.active.values if r[0]=='3.1')
        self.assertEqual(row[2],75)
        self.assertIn('Pricing.csv / Row 2',row[6])
        larger=self.commit(cited,'edit',EXTEND)
        self.assertEqual(larger['citations'],cited['citations'])
        changed=self.commit(larger,'edit','Increase slab thickness by 25 mm')
        self.assertFalse(changed['citations'])
        self.assertEqual(self.commit(changed,'undo')['citations'],cited['citations'])

    def test_image_citation_and_corrupt_pack_detection(self):
        from PIL import Image,ImageDraw,ImageFont
        image=Image.new('RGB',(1150,190),'white')
        ImageDraw.Draw(image).text((50,45),'Slab thickness 125 mm',font=ImageFont.truetype('DejaVuSans.ttf',76),fill='black')
        stream=BytesIO()
        image.save(stream,format='PNG')
        data=dict(name='screen.png',body=base64.b64encode(stream.getvalue()).decode())
        result=self.call('packs',dict(title='Image',files=[data]))
        key=result['id']
        doc=result['documents'][0]
        self.assertEqual(doc['entries'][0]['value'],.125)
        path='packs/'+key+'/'+doc['sha256']+'/1'
        self.assertEqual(Image.open(BytesIO(self.call(path))).size,image.size)
        folder=self.http.root/self.cookie.split('=')[1]/'packs'/key
        (folder/doc['sha256']).write_bytes(b'changed')
        self.call(path,status=422)
        (folder/'index.json').write_bytes(b'{}')
        self.call('packs/'+key,status=422)

    def test_building_estimator_changes(self):
        from vouch.schedule_review import read_rows
        pack=self.call('packs/office',{})
        base='packs/'+pack['id']+'/building'
        first=self.call(base)['current']
        source=self.call(base+'/1/quantities.xlsx')
        book=load_workbook(BytesIO(source))
        sheet=book.active
        for row in list(sheet.iter_rows())[2:]:
            row[4].value=100
            row[6].value+=' · Local pricing'
        sheet.append(['X','MANUAL'])
        sheet.append(['X.1','Pump',1,'ea',500,500,'Allowance'])
        def review(status=200,rev=2):
            out=BytesIO()
            book.save(out)
            return self.call(base+'/schedule',dict(rev=rev,workbook=self.upload(out.getvalue())[0]),status)
        self.assertEqual(len(review(rev=1)['changes']),10)
        lower,upper=first['floors']
        lower['thickness']=180
        lower['walls']['material']='Timber'
        upper['walls']['openings'][0]['width']=1.8
        upper['roof']=None
        upper['walls']['openings'].append(dict(lower['walls']['openings'][0]))
        job=dict(rev=1,floors=[lower,upper])
        preview=self.call(base+'/preview',job)
        self.call(base+'/save',dict(job,checksum=preview['checksum']))
        review(409,1)
        result=review()
        changes={r['code']:r for r in result['changes']}
        self.assertEqual(changes['L.1.1']['status'],'changed')
        self.assertEqual(changes['L.2.5']['status'],'removed')
        self.assertEqual(changes['L.2.3']['status'],'added')
        self.assertEqual(changes['L.1.2']['status'],'reprice')
        self.assertEqual(changes['L.2.4']['status'],'reprice')
        self.assertEqual(changes['L.1.4']['status'],'unchanged')
        rows=read_rows(base64.b64decode(result['workbook']))
        self.assertEqual(rows['L.1.1'][2:6],[22.645116,'m3',100,2264.51])
        self.assertEqual(rows['L.1.2'][4:6],[None,None])
        self.assertEqual(rows['L.2.4'][4:6],[None,None])
        self.assertIn('Local pricing',rows['L.2.4'][6])
        self.assertEqual(rows['X.1'][1:],['Pump',1,'ea',500,500,'Allowance'])
        self.assertNotIn('L.2.5',rows)
        self.assertEqual(rows['L.2.3'][4:6],[None,None])
        self.assertEqual(self.call(base+'/1/quantities.xlsx'),source)
        self.assertTrue(all(r['status']=='unchanged' for r in self.call(
            base+'/schedule',dict(rev=2,workbook=result['workbook']))['changes']))
        for column,bad in [('C',13),('D','kg'),('E','=1+1'),('G','Review only · R1 · wrong receipt')]:
            cell=sheet[column+'3']
            old=cell.value
            cell.value=bad
            review(422)
            cell.value=old
        sheet.append(['L.4.1','Manual',1,'ea',1,1,'Manual'])
        review(422)

    def test_fixed_baseline_building_options_and_mass(self):
        pack=self.call('packs/office',{})
        base='packs/'+pack['id']+'/building'
        start=self.call(base+'/1/state')
        self.assertEqual(len(self.call(base+'/1/options')['options']),1)
        floors=start['floors']
        roof=floors[1]['roof']
        roof.update(material='Timber',thickness=100)
        job=dict(rev=1,floors=floors)
        preview=self.call(base+'/preview',job)
        save=dict(job,checksum=preview['checksum'],name='Timber roof')
        self.call(base+'/option',dict(save,checksum='bad'),422)
        first=self.call(base+'/option',save)
        self.call(base+'/option',save,422)
        self.assertEqual(self.call(base)['current']['rev'],1)
        reopened=self.call(base+'/reopen',dict(rev=1,name='Timber roof'))
        self.assertEqual(reopened['mesh'],preview['mesh'])
        self.assertEqual(reopened['checksum'],preview['checksum'])
        roof.update(material='Steel',thickness=12)
        other=self.call(base+'/preview',job)
        second=self.call(base+'/option',dict(job,checksum=other['checksum'],name='=Steel trial'))
        self.assertEqual([e['name'] for e in second['options']],['Baseline','Timber roof','=Steel trial'])
        params=dict(rev=1,checksum=second['checksum'],scope='roof',
                    densities={'Timber':500,'Steel':7850,'Concrete':2400},basis='Illustrative test only')
        for patch in [dict(checksum=first['checksum']),dict(scope='room'),dict(basis=''),
                      dict(densities={'Timber':500}),dict(densities=dict(params['densities'],Steel=True))]:
            self.call(base+'/mass',dict(params,**patch),422)
        result=self.call(base+'/mass',params)
        self.assertIn("'=Steel trial",result['csv'])
        for row,expected in zip(result['rows'],[360,50,94.2]):
            self.assertAlmostEqual(row['mass'],129.032*expected)
            self.assertAlmostEqual(row['change'],129.032*(expected-360))
        commit=dict(rev=1,floors=reopened['floors'],checksum=reopened['checksum'])
        self.call(base+'/save',commit)
        self.call(base+'/reopen',dict(rev=1,name='Timber roof'),409)
        self.call(base+'/option',save,409)
        self.assertEqual(self.call(base+'/mass',params),result)
        self.assertEqual(len(self.call(base+'/2/options')['options']),1)
        self.assertEqual(self.call(base+'/1/state')['floors'][1]['roof']['material'],'Concrete')
        self.assertEqual(self.call(base+'/2/state')['floors'][1]['roof']['material'],'Timber')

    def test_partition_deductions_and_priced_revisions(self):
        from vouch.schedule_review import read_rows
        from vouch.exchange import import_ifc
        pack=self.call('packs/office',{})
        path='packs/'+pack['id']+'/building'
        first=self.call(path+'/1/state')
        floors=first['floors']
        room=floors[0]['rooms'][0]
        room['partition']=dict(material='Stud wall',width=100,sides=[1,2,3,4],
                               openings=[dict(id=1,wall=1,offset=1,width=1,height=2.1,sill=0,kind='door')])
        def commit(rev):
            job=dict(rev=rev,floors=floors)
            preview=self.call(path+'/preview',job)
            return self.call(path+'/save',dict(job,checksum=preview['checksum']))
        second=commit(1)
        self.assertAlmostEqual(second['totals']['partition_area'],40.128)
        for key in ['volume','wall_area','ceiling','net']:
            self.assertEqual(second['totals'][key],first['totals'][key])
        data=self.call(path+'/2/model.ifc')
        self.assertEqual(sum(p['type']=='door' for p in import_ifc(data)['elements']),2)
        workbook=self.call(path+'/2/quantities.xlsx')
        lines=read_rows(workbook)
        self.assertEqual(lines['L.1.3'][2],1)
        self.assertEqual(lines['L.1.8.M2'][2],1)
        self.assertEqual(lines['L.1.7.M2'][2],40.128)
        self.assertIn('M2-W1',PdfReader(BytesIO(self.call(path+'/2/plans.pdf'))).pages[1].extract_text())
        views=self.call(path+'/2/elevations')
        self.assertEqual(len(views['views']),4)
        self.assertTrue(all(not any('-M2-' in key for key in v['parts']) for v in views['views']))
        for prior,current in zip(self.call(path+'/1/elevations')['views'],views['views']):
            self.assertEqual(prior['parts'].keys(),current['parts'].keys())
            for key,value in prior['parts'].items():
                self.assertAlmostEqual(value,current['parts'][key])
        self.call(path+'/3/elevations',status=422)
        room['partition']['width']=125
        floors[0]['walls']['openings'][0]['width']=1.25
        commit(2)
        amended=self.call(path+'/3/elevations')
        def area_of_door(data):
            return sum(view['parts'].get('L1-O1-fill',0) for view in data['views'])
        self.assertAlmostEqual(area_of_door(amended)-area_of_door(views),.25*2.1)
        self.assertEqual(self.call(path+'/2/elevations'),views)
        result=self.call(path+'/schedule',dict(rev=3,workbook=self.upload(workbook)[0]))
        self.assertEqual({r['code'] for r in result['changes'] if r['status']=='reprice'},
                         {'L.1.7.M2','L.1.8.M2','L.1.3'})
        self.assertEqual(self.call(path+'/2/quantities.xlsx'),workbook)

    def test_review_surface_point_requires_matching_saved_triangle(self):
        base='packs/'+self.call('packs/office',{})['id']+'/building/1/review'
        job=dict(seq=0,author='Example',source='Review first slab',part=None,question=None,action='submit')
        self.call(base,job)
        # The first underside triangle runs from (0,0) to (5.08,3.81) and (5.08,0).
        mark=dict(face=0,weights=[.5,.25,.25],point=[2.54,.9525,-.15],
                  camera=dict(eye=[2,-5,0],target=[2,-.15,-1]))
        ask=dict(job,seq=1,action='question',part='L1-S1',mark=mark)
        for change in [dict(face=20000),dict(weights=[0,0,0]),dict(weights=[-1,1,1]),
                       dict(point=[2.54,.9525,0]),dict(camera={}),dict(face=False)]:
            self.call(base,dict(ask,mark={**mark,**change}),422)
        self.call(base,dict(ask,part='L2-S1'),422)
        self.call(base,dict(ask,part=None),422)
        result=self.call(base,ask)
        saved=result['history'][1]['mark']
        self.assertEqual(mark['camera'],saved['camera'])
        for a,b in zip(saved['point'],mark['point']):
            self.assertAlmostEqual(a,b,places=6)
        self.assertEqual(self.call(base),result)
        pdf=PdfReader(BytesIO(self.call(base+'/2/report.pdf')))
        self.assertIn('2.5400, 0.9525, -0.1500',pdf.pages[0].extract_text())
        self.assertEqual(json.loads(self.call(base+'/2/report.json')),result)

    def test_camera_paths_match_model_and_revision(self):
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        state=self.call(base+'/1/state')
        path=base+'/1/cameras'
        self.assertEqual(self.call(path)['paths'],[])
        first=dict(eye=[4,2,3],target=[0,0,0])
        last=dict(eye=[-2,1,6],target=[1,0,2])
        job=dict(model=state['model_hash'],name='Roof',views=[first,last],seconds=2.5)
        for bad in [dict(views=[first]*33),dict(views=[]),dict(model='other'),dict(seconds=False),
                    dict(views=[dict(first,eye=[0,0,0])]),dict(views=[dict(first,eye=[0,3,0])]),
                    dict(views=[dict(first,target=['x',0,1])]),dict(views=[dict(first,eye=[0,1])])]:
            self.call(path,{**job,**bad},422)
        result=self.call(path,job)
        self.assertEqual(result['paths'],[dict(job,rev=1)])
        self.call(path,dict(job,name='roof'),422)
        self.assertEqual(self.call(path),result)
        floors=state['floors']
        floors[0]['name']='Ground floor'
        edit=dict(floors=floors,rev=1)
        self.call(base+'/save',dict(edit,checksum=self.call(base+'/preview',edit)['checksum']))
        self.assertEqual(self.call(base+'/2/cameras')['paths'],[])
        self.call(base+'/2/cameras',job,422)
        self.call(path,dict(job,name='Another'),409)
        self.assertEqual(self.call(path),result)
        self.cookie=''
        self.call('projects')
        self.call(path,status=422)

    def test_review_carries_questions_across_unreviewed_and_changed_floors(self):
        pack=self.call('packs/office',{})
        base='packs/'+pack['id']+'/building'
        def act(rev,seq,action,**fields):
            job=dict(seq=seq,author='Author',source='Opening dimensions',part=None,question=None,action=action)
            return self.call(f'{base}/{rev}/review',{**job,**fields})
        act(1,0,'submit')
        act(1,1,'question',part='L2-S1')
        act(1,2,'return',source='Revise upper floor')
        floors=self.call(base+'/1/state')['floors'][:1]
        for rev in (1,2,3):
            floors[0]['name']=f'Level {rev}'
            job=dict(floors=floors,rev=rev)
            self.call(base+'/save',dict(job,checksum=self.call(base+'/preview',job)['checksum']))
            if rev==2:
                draft=self.call(base+'/3/review')
                self.assertEqual(len(draft['inherited']),2)
                record=act(3,0,'submit')
                self.assertEqual(record['pending'],['R1.2','R1.3'])
                self.assertNotIn('accept',record['actions'])
                act(3,1,'resolve',question='R1.3')
        record=act(4,0,'submit')
        self.assertEqual(record['pending'],['R1.2'])
        self.assertEqual(record['inherited'][0]['part'],'L2-S1')
        self.assertNotIn('accept',record['actions'])
        self.assertEqual(act(4,1,'resolve',question='R1.2')['pending'],[])
        act(4,2,'accept',author='Reviewer')
        self.assertEqual(self.call(base+'/1/review')['pending'],[2])
        self.assertEqual(json.loads(self.call(base+'/4/review/1/report.json')),record)

    def test_internal_design_review_and_draft_reports(self):
        from docx import Document
        pack=self.call('packs/office',{})
        base='packs/'+pack['id']+'/building'
        path=base+'/1/review'
        self.assertEqual(self.call(path)['status'],'Draft')
        def act(seq,action,author='Checker',part=None,question=None,status=200,source='Check measurements'):
            return self.call(path,dict(seq=seq,action=action,author=author,part=part,question=question,
                                       source=source),status)
        act(0,'accept',status=422)
        act(0,'submit',author='Design team')
        act(0,'question',status=409)
        act(1,'accept',author='design  TEAM',status=422)
        act(1,'question',part='Unknown',status=422)
        record=act(1,'question',part='L1-S1',source='Confirm stair void')
        self.assertNotIn('accept',record['actions'])
        self.assertEqual(record['pending'],[2])
        self.assertEqual(len(record['history'][1]['sources']),2)
        act(2,'accept',status=422)
        act(2,'resolve',question=1,status=422)
        act(2,'return')
        act(3,'resolve',question=2,source='Opening shown on sheet one')
        act(4,'submit',author='Design team',source='Check of dimensions')
        act(5,'accept',author='Design team',status=422)
        accepted=act(5,'accept',source='Internal comparison only')
        self.assertEqual(accepted['status'],'Accepted for study')
        self.assertEqual(list(accepted['actions']),['reopen'])
        act(6,'question',status=422)
        pdf=self.call(path+'/6/report.pdf')
        pages=PdfReader(BytesIO(pdf)).pages
        text=' '.join(p.extract_text() for p in pages)
        for phrase in ['L1-S1','Confirm stair void','Opening shown on sheet one','Accepted for study',
                       'Independent engineering review required','DRAFT','Source mark']:
            self.assertIn(phrase,text)
        self.assertEqual(json.loads(self.call(path+'/6/report.json')),accepted)
        act(6,'reopen',source='Review required for façade and 水')
        doc=Document(BytesIO(self.call(path+'/7/report.docx')))
        self.assertIn('水',' '.join(p.text for p in doc.paragraphs))
        self.assertIn('Unissued',doc.sections[0].footer.paragraphs[0].text)
        self.assertEqual(self.call(path+'/6/report.pdf'),pdf)
        self.call(path+'/8/report.json',status=422)
        self.call(path+'/6/report.pdf',{},422)
        floors=self.call(base+'/1/state')['floors']
        floors[0]['name']='Ground'
        job=dict(floors=floors,rev=1)
        self.call(base+'/save',dict(job,checksum=self.call(base+'/preview',job)['checksum']))
        self.assertEqual(self.call(base+'/2/review')['history'],[])
        self.assertEqual(self.call(path)['status'],'Changes requested')
        act(7,'submit',status=409)
        self.assertEqual(self.call(path+'/6/report.pdf'),pdf)
        self.cookie=''
        self.call('projects')
        self.call(path+'/6/report.pdf',status=422)

    def test_chat_scope_tracks_the_browser_workspace(self):
        scope=self.chat_scope
        self.assertRegex(scope,r'^[a-f0-9]{64}$')
        self.assertNotIn(self.cookie.split('=')[1],scope)
        self.call('projects')
        self.assertEqual(scope,self.chat_scope)
        self.cookie=''
        self.call('projects')
        self.assertNotEqual(scope,self.chat_scope)

    def test_chat_quantity_price_and_drawing_pages(self):
        root='packs/'+self.call('packs/worked-office',{})['id']+'/building/1'
        def ask(q,status=200):
            return self.call(root+'/ask',dict(question=q,part=None),status)
        quantity=ask('How much concrete is in the slabs on Entry?')
        self.assertEqual(quantity['quantity'],'concrete in slabs on entry')
        price=ask('Cost of '+quantity['quantity']+' in E1')
        self.assertEqual(price['parts'],quantity['parts'])
        self.assertEqual(price['rows'],[dict(label='L1-S1',value='NZD 5,806.44')])
        self.assertEqual(len(ask('Cost of concrete in slabs in E1')['rows']),2)
        ask('Cost of gross slab area in E1',422)
        ask('Cost of doors on upper in E1',422)
        pages=self.call(root+'/plans')['pages']
        self.assertGreater(pages,1)
        self.assertTrue(self.call(root+'/plans/'+str(pages)).startswith(b'\x89PNG'))
        self.call(root+'/plans/'+str(pages+1),status=422)
        self.cookie=''
        self.call('projects')
        self.call(root+'/plans/1',status=422)

    def test_chat_design_pairs_and_combinations(self):
        root='packs/'+self.call('packs/worked-office',{})['id']+'/building'
        def choices(connector,values='110 and 120 cm',status=200):
            q='Compare slab thickness on Entry at 155 and 175 mm '+connector+' door width of L1-O1-fill at '+values
            return self.call(root+'/1/ask',dict(question=q,part=None),status).get('alternatives')
        paired=choices('paired with')
        self.assertEqual([c['size'] for c in paired],['155 mm / 110 cm','175 mm / 120 cm'])
        grid=choices('with')
        self.assertEqual([grid[0],grid[-1]],paired)
        self.assertEqual(len(grid),4)
        for item in grid:
            self.assertEqual(len(item['adjustments']),2)
            self.assertIn('L1-S1',item['parts'])
            self.assertIn('L1-O1-fill',item['parts'])
            self.assertIsNone(item['delta'])
            self.assertIn('L.1.3',item['excluded'])
            preview=self.call(root+'/preview',dict(rev=1,change=item['change']))
            self.assertEqual(item['model'],preview['model_hash'])
        choices('paired with','110, 120 and 130 cm',422)
        choices('with','110,120,130,140,150 cm',422)
        invalid=choices('paired with','110 and 0 cm')
        self.assertIn('model',invalid[0])
        self.assertIn('error',invalid[1])
        self.assertEqual(len(self.call(root)['history']),1)

    def test_typed_alternatives_share_the_same_revision_and_can_be_previewed(self):
        root='packs/'+self.call('packs/worked-office',{})['id']+'/building'
        def ask(question,part=None,status=200):
            return self.call(root+'/1/ask',dict(question=question,part=part),status)
        result=ask('Compare slab thickness on Entry at 155, 175 and 200 mm')
        self.assertEqual(result['parts'],['L1-S1'])
        self.assertTrue(result['sources'])
        self.assertEqual(result['baseline']['subtotal'],79012.12)
        self.assertEqual(result['baseline']['programme'],1)
        self.assertEqual(result['baseline']['finish'],'2027-03-11')
        for row,t in zip(result['alternatives'],[155,175,200],strict=True):
            self.assertAlmostEqual(row['delta'],round(129.032*(t-150)/1000*300,2))
            self.assertEqual(row['adjustment']['before'],150)
            self.assertEqual(row['days'],0 if t==155 else 1)
            self.assertEqual(row['excluded'],[])
        choice=result['alternatives'][-1]
        preview=self.call(root+'/preview',dict(rev=1,change=choice['change']))
        self.assertEqual(preview['model_hash'],choice['model'])
        result=ask('Compare the selected door width at 110 or 120 cm','L1-O1-fill')
        for row in result['alternatives']:
            self.assertIn('L1-O1-fill',row['parts'])
            self.assertEqual(row['excluded'],['L.1.3'])
            self.assertIsNone(row['delta'])
        options=ask('Compare slab thickness on Upper at 150, 200, 250 mm')['alternatives']
        self.assertIn('model',options[0])
        self.assertIn('unchanged',options[1]['error'])
        self.assertIn('Overlapping',options[2]['error'])
        for invalid in ['160, 160.0 mm','160 mm, 200 cm','1,2,3,4,5,6 mm','1e2, 200 mm',
                        '160, 200 mm; Set wall height on Entry to 10 m']:
            ask('Compare slab thickness on Entry at '+invalid,status=422)
        self.assertEqual(len(self.call(root)['history']),1)
        self.assertEqual(len(self.call(root+'/1/options')['options']),3)
        original='packs/'+self.call('packs/office',{})['id']+'/building'
        result=self.call(original+'/1/ask',dict(question='Compare slab thickness on L1 at 160 and 180 mm',part=None))
        self.assertIsNone(result['baseline']['estimate'])
        self.assertNotIn('finish',result['alternatives'][0])
        self.assertNotIn('delta',result['alternatives'][0])

    def test_coordinated_review_package_and_saved_sequence(self):
        from docx import Document
        from xml.etree.ElementTree import fromstring
        root='packs/'+self.call('packs/worked-office',{})['id']+'/building/1'
        plan=self.call(root+'/programme/1')
        reply=self.call(root+'/ask',dict(part=None,question='Show the construction sequence in P1'))
        order=sorted(plan['tasks'],key=lambda t:(t['start'],t['end'],t['id']))
        self.assertEqual([r['label'].split(' · ')[0] for r in reply['rows']],[t['id'] for t in order])
        self.assertEqual(set(reply['parts']),{part for t in order for part in t['parts']})
        self.assertTrue(reply['sources'])
        self.call(root+'/ask',dict(part=None,question='Show the construction sequence in P2'),422)
        info=self.call(root+'/ask',dict(part=None,question='Export deliverables'))['handoff']
        self.assertEqual(info,self.call(root+'/handoff'))
        self.assertEqual([info[k] for k in ('estimate','programme','gravity','review','progress')],[1,1,1,2,2])
        path=root+'/handoff/'+info['checksum']+'.zip'
        self.call(path,{},422)
        with ZipFile(BytesIO(self.call(path))) as archive:
            manifest=json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['outstanding'],[2])
            self.assertEqual(manifest['subtotal'],79012.12)
            self.assertEqual(set(archive.namelist()),{'manifest.json',*manifest['files']})
            for name,key in manifest['files'].items():
                self.assertEqual(sha256(archive.read(name)).hexdigest(),key)
            self.assertEqual(archive.read('model/model.ifc'),self.call(root+'/model.ifc'))
            self.assertEqual(archive.read('model/quantities.xlsx'),self.call(root+'/quantities.xlsx'))
            self.assertEqual(json.loads(archive.read('programme/programme.json')),plan)
            self.assertEqual(len(fromstring(archive.read('programme/project.xml')).findall('.//{*}Task')),len(order))
            self.assertIn(b'%T\tTASK',archive.read('programme/activities.xer'))
            values=json.loads(archive.read('progress/values.json'))
            self.assertEqual(values['totals']['priced'],79012.12)
            self.assertEqual(values['through'],2)
            self.assertEqual(values['day'],plan['end'])
            self.assertIn('Combined',PdfReader(BytesIO(archive.read('gravity/study.pdf'))).pages[0].extract_text())
            pdf=PdfReader(BytesIO(archive.read('report.pdf')))
            self.assertIn('VOUCH',pdf.pages[0].extract_text())
            self.assertIn('Open review items: 1',pdf.pages[0].extract_text())
            self.assertIn('#2 / L2-stair-M4-1 / Check landing clearances',pdf.pages[0].extract_text())
            doc=Document(BytesIO(archive.read('report.docx')))
            self.assertIn('Construction sequence',[p.text for p in doc.paragraphs])
            book=load_workbook(BytesIO(archive.read('estimate/priced.xlsx')))
            self.assertAlmostEqual(sum(r[5].value for r in list(book.active.rows)[2:]),79012.12)
        self.call(root+'/review',dict(seq=2,action='resolve',question=2,part=None,author='Reviewer',source='Test'))
        self.assertIn('changed',self.call(path,status=422)['error'])
        self.assertEqual(self.call(root+'/handoff')['review'],3)
        self.cookie=''
        self.call('projects')
        self.call(path,status=422)

    def test_review_package_without_assumed_prices_or_dates(self):
        root='packs/'+self.call('packs/office',{})['id']+'/building/1'
        info=self.call(root+'/handoff')
        self.assertEqual([info[k] for k in ('estimate','programme','gravity','review','progress')],[0]*5)
        self.call(root+'/ask',dict(part=None,question='Show the construction sequence'),422)
        with ZipFile(BytesIO(self.call(root+'/handoff/'+info['checksum']+'.zip'))) as archive:
            self.assertIn('model/quantities.xlsx',archive.namelist())
            self.assertNotIn('estimate/priced.xlsx',archive.namelist())
            self.assertNotIn('programme/activities.xer',archive.namelist())
            self.assertNotIn('progress/products.csv',archive.namelist())
            pdf=PdfReader(BytesIO(archive.read('report.pdf')))
            self.assertIn('No estimate saved',pdf.pages[0].extract_text())

    def test_building_impact_binds_estimate_programme_and_model(self):
        path='packs/'+self.call('packs/worked-office',{})['id']+'/building'
        job=dict(rev=1,change=dict(instruction='Set slab thickness on Entry to 200 mm',part=None))
        job['checksum']=self.call(path+'/preview',job)['checksum']
        report=self.call(path+'/impact',job)
        self.assertEqual(report['days'],1)
        self.assertEqual(report['prices']['change'],1935.48)
        self.assertEqual(len(self.call(path)['history']),1)
        self.call(path+'/save',dict(job,impact='invalid'),422)
        saved=self.call(path+'/save',dict(job,impact=report['checksum']))
        self.assertEqual(saved['impact'],report)
        info=self.call(path+'/2/handoff')
        with ZipFile(BytesIO(self.call(path+'/2/handoff/'+info['checksum']+'.zip'))) as archive:
            manifest=json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['outstanding'],['R1.2'])
            self.assertEqual(manifest['subtotal'],80947.60)
            self.assertEqual(manifest['progress'],0)
            cover=PdfReader(BytesIO(archive.read('report.pdf'))).pages[0].extract_text()
            self.assertIn('NZD +1,935.48',cover)
            self.assertIn('#R1.2 / L2-stair-M4-1',cover)
        self.assertEqual(self.call(path+'/2/state'),saved)
        estimate=self.call(path+'/2/estimate/1')
        self.assertEqual(estimate['from_rev'],1)
        self.assertEqual(estimate['from_estimate'],1)
        self.assertEqual(estimate['estimate']['subtotal'],80947.60)
        self.assertEqual(estimate['estimate']['missing'],[])
        self.assertEqual(self.call(path+'/2/programme/1')['end'],report['finish'])
        self.assertEqual(self.call(path+'/2/programme/1/progress/2027-03-09')['history'],[])
        self.assertEqual(len(self.call(path+'/1/programme/1/progress/2027-03-09')['history']),2)
        with ZipFile(BytesIO(self.call(path+'/2/review.zip'))) as archive:
            self.assertEqual(json.loads(archive.read('revision.json')),saved)
        self.assertEqual(self.call(path+'/1/estimate/1')['estimate']['subtotal'],79012.12)
        job=dict(rev=2,change=dict(instruction='Set door width of L1-O1-fill to 1.2 m',part=None))
        job['checksum']=self.call(path+'/preview',job)['checksum']
        report=self.call(path+'/impact',job)
        self.assertIsNone(report['prices']['change'])
        self.assertEqual(report['prices']['excluded'],['L.1.3'])
        self.call(path+'/save',dict(job,impact=report['checksum']))
        self.assertEqual(self.call(path+'/3/estimate/1')['estimate']['missing'],['L.1.3'])
        self.assertEqual(self.call(path+'/3/programme/1')['comparison']['rev'],2)

    def test_worked_office_isolated_reopen_and_complete_workflow(self):
        pack=self.call('packs/worked-office',{})
        path='packs/'+pack['id']+'/building'
        state=self.call(path)
        self.assertEqual(len(state['history']),1)
        self.assertAlmostEqual(state['current']['totals']['stair'],4.445*3/2)
        self.assertAlmostEqual(state['current']['totals']['void'],4.445*1.27)
        self.assertEqual(self.call(path+'/1/estimate/1')['estimate']['missing'],[])
        self.assertEqual(state['current']['totals']['windows'],10)
        # 6 extra 2.8 x 1.2 m windows replace their area of brickwork.
        self.assertAlmostEqual(self.call(path+'/1/estimate/1')['estimate']['subtotal'],
                               78798.52+6*(590-2.8*1.2*165))
        self.assertEqual(len(self.call(path+'/1/gravity')['studies']),1)
        self.assertEqual(len(self.call(path+'/1/cameras')['paths'][0]['views']),5)
        review=self.call(path+'/1/review')
        self.assertEqual(review['history'][review['pending'][0]-1]['part'],'L2-stair-M4-1')
        self.assertEqual(self.call(path+'/1/programme/1/progress/2027-03-09/2/E1.json')['totals']['unpriced'],0)
        options=self.call(path+'/1/options')['options']
        self.assertEqual(len(options),3)
        report=self.call(path+'/1/options/'+options[1]['model_hash']+'/E1/P1')
        self.assertEqual(report['prices']['change'],1935.48)
        self.assertEqual(report['days'],1)
        self.assertEqual(self.call('packs/worked-office',{}),pack)
        original=self.call('packs/office',{})
        self.assertNotEqual(original['id'],pack['id'])
        self.assertEqual(len(self.call('packs')),2)
        job=dict(rev=1,change=dict(instruction='Set slab thickness on Entry to 180 mm',part=None))
        second=self.call(path+'/save',dict(job,checksum=self.call(path+'/preview',job)['checksum']))
        self.call('packs/worked-office',{})
        self.assertEqual(self.call(path)['current'],second)
        self.assertEqual(len(self.call(path+'/1/estimate')['versions']),1)
        self.cookie=''
        self.call('projects')
        self.call(path,status=422)
        self.call('packs/worked-office',{})
        self.assertEqual(len(self.call(path)['history']),1)

    def test_option_price_and_calendar_basis_and_exchange(self):
        import csv
        from xml.etree.ElementTree import fromstring
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        path=base+'/1/estimate'
        initial=self.call(path)
        rates={r['code']:100 for r in initial['lines']}
        estimate=dict(seq=0,author='Estimator',source='Training only',model=initial['model'],rates=rates,checksum=None)
        self.call(path,dict(estimate,checksum=self.call(path,estimate)['preview']['checksum']))
        plan=base+'/1/programme'
        cal=self.call(plan)['calendar']
        cal['holidays']=['2027-02-16']
        job=dict(rev=1,version=0,calendar=cal,extra=[],checksum=None)
        self.call(base+'/programme',dict(job,checksum=self.call(base+'/programme',job)['checksum']))
        floors=self.call(base+'/1/state')['floors']
        floors[0]['thickness']=200
        def option(name):
            job=dict(rev=1,floors=floors)
            preview=self.call(base+'/preview',job)
            self.call(base+'/option',dict(job,name=name,checksum=preview['checksum']))
            return base+'/1/options/'+preview['model_hash']+'/E1/P1'
        first=option('Slab')
        result=self.call(first)
        self.assertEqual(result['prices']['matched_change'],629.03)
        self.assertEqual(result['prices']['change'],629.03)
        self.assertEqual(result['days'],1)
        self.assertEqual(result['baseline']['end'],self.call(plan)['end'])
        self.assertIn('L1-slab',result['option']['critical'])
        self.call(first[:-1]+'2',status=422)
        self.call(first.replace('E1','E2'),status=422)
        self.call(first,{},422)
        with ZipFile(BytesIO(self.call(first+'.zip'))) as package:
            self.assertEqual(json.loads(package.read('comparison.json')),result)
            sheet=list(csv.DictReader(package.read('quantities.csv').decode('utf-8-sig').splitlines()))
            self.assertEqual(sheet[0]['Matched change NZD'],'629.03')
            for kind in ('baseline','option'):
                self.assertIn(b'TASKPRED',package.read(kind+'/activities.xer'))
                tasks=fromstring(package.read(kind+'/project.xml')).findall('.//{*}Task')
                self.assertEqual(len(tasks),result[kind]['activities'])
            new=json.loads(package.read('option/programme.json'))
            self.assertEqual(new['calendar'],cal)
            self.assertEqual(new['tasks'][0]['shifts'],['2027-02-15','2027-02-17'])
        floors[1]['roof']['material']='Timber'
        floors[0]['walls']['openings']=floors[0]['walls']['openings'][1:]
        other=option('New roof and no entry door')
        comparison=self.call(other)
        self.assertEqual(comparison['prices']['excluded'],['L.2.5'])
        self.assertIsNone(comparison['prices']['change'])
        by_code={r['code']:r for r in comparison['prices']['rows']}
        self.assertEqual(by_code['L.1.3']['status'],'Removed')
        self.assertEqual(by_code['L.2.5']['status'],'Reprice')
        self.assertIsNone(by_code['L.2.5']['new_amount'])
        job.update(version=1,extra=[dict(before='L1-door',after='L2-window')])
        self.call(base+'/programme',dict(job,checksum=self.call(base+'/programme',job)['checksum']))
        self.call(other[:-1]+'2',status=422)
        save=dict(rev=1,floors=floors)
        self.call(base+'/save',dict(save,checksum=self.call(base+'/preview',save)['checksum']))
        self.assertEqual(self.call(first),result)
        self.assertEqual(self.call(other),comparison)

    def test_progress_values_pinned_to_estimate_programme_and_record(self):
        import csv
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        path=base+'/1/estimate'
        initial=self.call(path)
        rates={r['code']:None for r in initial['lines']}
        rates.update({'L.1.1':100,'L.1.2':10.25,'L.1.3':0})
        job=dict(seq=0,author='Reviewer',source='=Example',model=initial['model'],rates=rates,checksum=None)
        self.call(path,dict(job,checksum=self.call(path,job)['preview']['checksum']))
        plan=base+'/1/programme'
        zone=dict(task='L1-walls',parts=['L1-W2','L1-W4'],crew='Second',per_day=20,order='A-B')
        jobplan=dict(rev=1,version=0,calendar=self.call(plan)['calendar'],extra=[],zones=[zone],checksum=None)
        self.call(base+'/programme',dict(jobplan,checksum=self.call(base+'/programme',jobplan)['checksum']))
        day=plan+'/1/progress/2027-02-15'
        self.call(day+'/E1.json',status=422)
        self.call(day+'/1/E1.json',status=422)
        self.call(day+'/0/E2.csv',status=422)
        self.call(day+'/0/E1.json',{},422)
        empty=self.call(day+'/0/E1.json')
        self.assertEqual(empty['totals']['reported'],0)
        self.assertEqual(empty['totals']['planned'],1887.09)
        self.assertEqual(empty['totals']['overdue'],1887.09)
        record=dict(seq=0,author='Lead',source='Training',completed='2027-02-15',
                    parts=['L1-W2','L1-S1','L2-S1'])
        self.call(day,record)
        snapshot=self.call(day+'/1/E1.json')
        totals=snapshot['totals']
        self.assertEqual(totals,dict(priced=3088.35,planned=1887.09,reported=2222.06,
                                     unreported=866.29,overdue=0,unpriced=14))
        omitted=next(r for r in snapshot['rows'] if r['id']=='L2-slab')
        self.assertEqual(omitted['count'],omitted['unpriced'])
        zero=next(r for r in snapshot['rows'] if r['id']=='L1-door')
        self.assertEqual([zero['priced'],zero['unpriced']],[0,0])
        self.assertEqual(next(r for r in snapshot['rows'] if r['id']=='L1-walls.B')['reported'],334.97)
        original=self.call(day+'/1/E1.csv')
        items={r['Product']:r for r in csv.DictReader(original.decode('utf-8-sig').splitlines())}
        self.assertEqual(items['L2-S1']['Reported NZD'],'')
        self.assertEqual(items['L1-O1-fill']['Allocated NZD'],'0.0')
        self.assertEqual(items['L1-W2']['Source of rates'],"'=Example")
        self.call(day,dict(record,seq=1,completed=None))
        self.assertEqual(self.call(day+'/2/E1.json')['totals'],empty['totals'])
        later=dict(job,seq=1,rates={k:1 for k in rates})
        self.call(path,dict(later,checksum=self.call(path,later)['preview']['checksum']))
        self.assertEqual(self.call(day+'/1/E2.json')['totals']['unpriced'],0)
        self.assertEqual(self.call(day+'/1/E1.csv'),original)
        self.assertEqual(self.call(day+'/1/E1.json'),snapshot)

    def test_traced_measured_costs_and_workbook_repricing(self):
        from decimal import Decimal
        import csv
        from vouch.schedule_review import read_rows
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        path=base+'/1/estimate'
        initial=self.call(path)
        self.assertEqual(len(initial['lines']),10)
        self.assertEqual(sum(len(r['parts']) for r in initial['lines']),20)
        rates={r['code']:None for r in initial['lines']}
        job=dict(seq=0,author='Reviewer',source='=Example',model=initial['model'],rates=rates,checksum=None)
        self.call(path,job,422)
        rates.update({'L.1.1':100,'L.1.2':10.25,'L.1.3':0,'L.1.4':1.005})
        for bad in [dict(model='wrong'),dict(source=''),dict(rates={}),dict(rates=dict(rates,other=1))]:
            self.call(path,dict(job,**bad),422)
        for v in [-1,True,'12',.1234567,1e20]:
            self.call(path,dict(job,rates={**rates,'L.1.1':v}),422)
        trial=self.call(path,job)['preview']
        self.assertEqual(len(trial['missing']),6)
        self.assertEqual(trial['subtotal'],1887.09+1201.26+2.01)
        self.assertEqual(self.call(path)['versions'],[])
        save=dict(job,checksum=trial['checksum'])
        self.call(path,dict(save,rates={**rates,'L.1.1':101}),422)
        self.assertEqual(self.call(path,save)['latest'],trial)
        self.call(path,save,409)
        def ask(text,part=None,status=200):
            return self.call(base+'/1/ask',dict(question=text,part=part),status)
        self.assertIn('6 unpriced lines',ask('Priced subtotal in E1')['summary'])
        self.assertEqual(len(ask('Unpriced items in E1')['rows']),6)
        self.assertIn('Unpriced',ask('Cost of L2-S1 in E1')['summary'])
        self.assertIn('NZD 1,887.09 · 1 unpriced',ask('Cost of concrete in slabs in E1')['summary'])
        self.assertIn('NZD 0.00 · 0 unpriced',ask('Cost of doors on entry in E1')['summary'])
        self.assertIn('No priced products',ask('Cost of concrete in slabs on upper in E1')['summary'])
        self.assertIn('NZD 0.00',ask('Cost of this part in E1','L1-O1-fill')['summary'])
        answer=ask('What is the cost of L1-W1 in E1?')
        self.assertIn('221.69',answer['summary'])
        self.assertEqual(answer['sources'][0]['subject'],'Office footprint')
        ask('Cost of this in E1',status=422)
        ask('Cost of L1-room-M2 in E1',status=422)
        ask('Priced subtotal in E2',status=422)
        raw=self.call(path+'/1.xlsx')
        book=read_rows(raw)
        self.assertEqual(book['L.1.1'][4:6],[100,1887.09])
        self.assertEqual(book['L.1.3'][4:6],[0,0])
        self.assertEqual(book['L.2.1'][4:6],[None,None])
        rows=list(csv.DictReader(self.call(path+'/1.csv').decode('utf-8-sig').splitlines()))
        self.assertEqual(len({r['Product'] for r in rows}),20)
        self.assertTrue(all(r['Rate source']=="'=Example" and r['Measurement references'] for r in rows))
        self.assertEqual(sorted(r['Allocated NZD'] for r in rows if r['Code']=='L.1.4'),['1.0','1.01'])
        self.assertEqual(sum(Decimal(r['Allocated NZD'] or '0') for r in rows),Decimal(str(trial['subtotal'])))
        pdf=PdfReader(BytesIO(self.call(path+'/1.pdf')))
        self.assertIn('Unpriced lines',pdf.pages[0].extract_text())
        self.assertIn('L1-W4',''.join(p.extract_text() for p in pdf.pages))
        second=dict(job,seq=1,rates={k:15 for k in rates})
        self.call(path,dict(second,checksum=self.call(path,second)['preview']['checksum']))
        self.assertEqual(self.call(path+'/1')['estimate'],trial)
        self.assertEqual(self.call(path+'/2')['estimate']['missing'],[])
        floors=self.call(base+'/1/state')['floors']
        floors[0]['thickness']=200
        floors[0]['walls']['material']='Timber'
        edit=dict(rev=1,floors=floors)
        self.call(base+'/save',dict(edit,checksum=self.call(base+'/preview',edit)['checksum']))
        self.call(path,dict(save,seq=2),409)
        self.assertEqual(read_rows(self.call(path+'/1.xlsx')),book)
        updated=self.call(base+'/schedule',dict(rev=2,workbook=base64.b64encode(raw).decode()))
        revised=read_rows(base64.b64decode(updated['workbook']))
        self.assertEqual(revised['L.1.1'][4:6],[100,2516.12])
        self.assertEqual(revised['L.1.2'][4:6],[None,None])
        self.cookie=''
        self.call('projects')
        self.call(path+'/1.xlsx',status=422)

    def test_saved_gravity_inventory_and_input_validation(self):
        import csv
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        path=base+'/1/gravity'
        initial=self.call(path)
        self.assertEqual(initial['surfaces'],['L1-slab','L2-slab','L2-roof'])
        self.assertEqual(initial['materials'],['Brick','Concrete','Plasterboard'])
        densities=dict(Brick=1900,Concrete=2400,Plasterboard=800)
        pressures={s:dict(extra=.2,imposed=3 if s.endswith('slab') else .5) for s in initial['surfaces']}
        job=dict(seq=0,model=initial['model'],source='=synthetic study',author='Study',gravity=9.81,
                 densities=densities,pressures=pressures,exclusive=True,checksum=None,
                 factors=dict(dead=1.2,imposed=1.5))
        for bad in [dict(exclusive=False),dict(model='wrong'),dict(gravity=True),dict(source=''),
                    dict(factors=dict(dead=0,imposed=0)),dict(densities=dict(densities,Brick=-1)),
                    dict(pressures={}),dict(densities={}),dict(pressures={**pressures,'L1-slab':dict(extra=-1,imposed=0)})]:
            self.call(path,dict(job,**bad),422)
        result=self.call(path,job)['preview']
        self.assertEqual(self.call(path)['studies'],[])
        mass=(44.03217+129.032*.15)*2400+(117.196+119.296)*.2*1900+48.387*.013*800
        dead=mass*9.81/1000+(2*125.8062+129.032)*.2
        imposed=2*125.8062*3+129.032*.5
        combined=1.2*dead+1.5*imposed
        for field,value in [('mass',mass),('dead',dead),('imposed',imposed),('combined',combined)]:
            self.assertAlmostEqual(result['totals'][field],value)
        save=dict(job,checksum=result['checksum'])
        self.call(path,dict(save,gravity=9.8),422)
        self.call(path,dict(save,source='changed'),422)
        self.assertEqual(self.call(path,save)['latest'],result)
        self.call(path,save,409)
        pdf=self.call(path+'/1.pdf')
        pages=PdfReader(BytesIO(pdf)).pages
        self.assertIn(f"Combined {combined:,.6f} kN",pages[0].extract_text())
        self.assertTrue(all('Independent engineering review required' in p.extract_text() for p in pages))
        data=self.call(path+'/1.csv')
        rows=list(csv.DictReader(data.decode('utf-8-sig').splitlines()))
        self.assertEqual(len(rows),15)
        self.assertTrue(all(r['Assumptions']=="'=synthetic study" for r in rows))
        self.assertAlmostEqual(sum(float(r['Combined kN']) for r in rows),combined)
        second=dict(job,seq=1,factors=dict(dead=1,imposed=0))
        trial=self.call(path,second)['preview']
        self.assertAlmostEqual(trial['totals']['combined'],dead)
        self.call(path,dict(second,checksum=trial['checksum']))
        with ZipFile(BytesIO(self.call(path+'/2.docx'))) as doc:
            self.assertIn(f"Combined {dead:,.6f} kN".encode(),doc.read('word/document.xml'))
        def ask(text,part=None,status=200):
            return self.call(base+'/1/ask',dict(question=text,part=part),status)
        self.assertIn(f"{combined:,.6f} kN",ask('Combined load in G1')['summary'])
        self.assertIn(f"{dead:,.6f} kN",ask('What is the combined load in G2?')['summary'])
        slab=ask('Mass of this part in G1','L2-S1')
        self.assertEqual(slab['gravity'],1)
        self.assertEqual(slab['parts'],['L2-S1'])
        self.assertIn('60,386.976000 kg',slab['summary'])
        self.assertEqual({r['subject'] for r in slab['sources']},{'Office footprint','Stair void'})
        self.assertIn('441.934600 kN',ask('Imposed load on Upper in G1')['summary'])
        ask('Mass of this in G1','L1-O1-fill',422)
        ask('Combined load in G3',status=422)
        ask('Dead load on Unknown in G1',status=422)
        self.assertEqual(self.call(path+'/1')['report'],result)
        self.assertEqual(json.loads(self.call(path+'/2.json'))['report'],trial)
        self.call(path+'/3.csv',status=422)
        self.call(path+'/1',job,422)
        floors=self.call(base+'/1/state')['floors']
        floors[0]['holes']=[]
        floors[1]['flights']=[dict(kind='ramp',area=floors[1]['holes'][0],lower=1,material='Concrete',
                                   width=1,direction='+X')]
        edit=dict(rev=1,floors=floors)
        self.call(base+'/save',dict(edit,checksum=self.call(base+'/preview',edit)['checksum']))
        self.call(path,dict(save,seq=2),409)
        self.assertEqual(self.call(path+'/1.csv'),data)
        self.assertEqual(self.call(path+'/1.pdf'),pdf)
        next_path=base+'/2/gravity'
        current=self.call(next_path)
        self.assertEqual(current['studies'],[])
        updated=self.call(next_path,dict(job,model=current['model']))['preview']
        self.assertAlmostEqual(updated['totals']['mass']-mass,(3.81+3.2258*.15)*2400)
        self.cookie=''
        self.call('projects')
        self.call(path+'/1.csv',status=422)

    def test_flight_quantities_schedules_reports_and_changes(self):
        from vouch.schedule_review import read_rows
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        floors=self.call(base+'/1/state')['floors']
        floors[0]['holes']=[]
        flight=dict(area=floors[1]['holes'][0],lower=1,kind='stair',width=1,direction='+X',
                    material='Concrete',risers=16)
        floors[1]['flights']=[flight]
        def save(rev):
            data=dict(rev=rev,floors=floors)
            return self.call(base+'/save',dict(data,checksum=self.call(base+'/preview',data)['checksum']))
        second=save(1)
        self.assertAlmostEqual(second['totals']['stair'],3.81)
        pdf=PdfReader(BytesIO(self.call(base+'/2/plans.pdf')))
        self.assertIn('16 risers',pdf.pages[-1].extract_text())
        self.assertIn('Steep flight',pdf.pages[-1].extract_text())
        self.assertEqual(self.call(base+'/2/ask',dict(question='Stair volume on upper',part=None))['parts'],
                         second['rows'][1]['flights'][0]['parts'])
        book=self.call(base+'/2/quantities.xlsx')
        self.assertEqual(read_rows(book)['L.2.10.M4'][2],3.81)
        plan=base+'/2/programme'
        calendar=self.call(plan)['calendar']
        for key in ('stair','ramp'):
            del calendar['resources'][key]
        calendar['resources']['slab']['per_day']=12
        data=dict(rev=2,version=0,calendar=calendar,extra=[],checksum=None)
        result=self.call(base+'/programme',dict(data,checksum=self.call(base+'/programme',data)['checksum']))
        tasks={t['id']:t for t in result['tasks']}
        self.assertEqual(tasks['L1-slab']['per_day'],12)
        self.assertEqual(tasks['L2-stair']['after'],['L2-slab'])
        self.assertEqual(tasks['L2-walls']['after'],['L2-stair'])
        self.assertAlmostEqual(tasks['L2-stair']['quantity'],3.81)
        path=plan+'/1/progress/2027-03-01'
        self.call(path,dict(seq=0,author='Lead',source='Study',completed='2027-02-28',
                            parts=tasks['L2-stair']['parts'][:5]))
        a,b=[read_rows(self.call(path+'/1/'+k+'.xlsx'))['L.2.10.M4'][2] for k in ('reported','unreported')]
        self.assertAlmostEqual(a,3.81*15/120)
        self.assertAlmostEqual(a+b,3.81)
        def review(rev):
            data=self.call(base+'/schedule',dict(rev=rev,workbook=base64.b64encode(book).decode()))
            return {r['code']:r['status'] for r in data['changes']}
        self.assertEqual(review(2)['L.2.10.M4'],'unchanged')
        flight['risers']=18
        save(2)
        self.assertEqual(review(3)['L.2.10.M4'],'reprice')
        del flight['risers']
        flight['kind']='ramp'
        save(3)
        self.assertEqual(review(4)['L.2.10.M4'],'removed')
        self.assertEqual(review(4)['L.2.11.M4'],'added')
        self.assertEqual(read_rows(self.call(base+'/4/quantities.xlsx'))['L.2.11.M4'][2],3.81)
        self.assertEqual(len(self.call(base+'/4/elevations')['views']),4)

    def test_typed_building_edits_replay_and_restore(self):
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        prior=self.call(base+'/1/review.zip')
        first=self.call(base+'/1/state')
        change=dict(part='L1-O1-fill',instruction='Increase slab thickness on Entry by 5 cm; '
                    'Set the selected door width to 1.2 m; Set window height of L2-O2-fill to 1500mm')
        job=dict(rev=1,change=change)
        preview=self.call(base+'/preview',job)
        edits=preview['change']['adjustments']
        self.assertEqual([(e['target'],e['before'],e['after']) for e in edits],
                         [('L1',150,200),('L1-O1-fill',1,1.2),('L2-O2-fill',1.2,1.5)])
        self.assertAlmostEqual(preview['totals']['volume'],50.32248)
        self.assertAlmostEqual(preview['totals']['wall_area'],first['totals']['wall_area']-1.14)
        save=dict(job,checksum=preview['checksum'])
        similar=dict(change,instruction=change['instruction'].replace('5 cm','50 mm'))
        self.call(base+'/save',dict(save,change=similar),422)
        self.call(base+'/save',dict(save,floors=preview['floors']),422)
        self.call(base+'/option',dict(save,name='Wider',change=similar),422)
        self.call(base+'/option',dict(save,name='Wider'))
        self.assertEqual(self.call(base+'/reopen',dict(rev=1,name='Wider')),preview)
        self.assertEqual(self.call(base)['current'],first)
        second=self.call(base+'/save',save)
        self.call(base+'/save',save,409)
        self.assertEqual(second['change']['request'],change)
        with ZipFile(BytesIO(self.call(base+'/2/review.zip'))) as archive:
            self.assertEqual(json.loads(archive.read('revision.json')),second)
        restore=dict(rev=2,floors=first['floors'])
        restored=self.call(base+'/save',dict(restore,checksum=self.call(base+'/preview',restore)['checksum']))
        self.assertNotIn('change',restored)
        self.assertEqual(first['model_hash'],restored['model_hash'])
        self.assertEqual(self.call(base+'/1/review.zip'),prior)
        self.assertEqual(self.call(base+'/2/state'),second)

    def test_typed_building_scope_units_clashes_and_partition(self):
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        def attempt(instruction,part=None,status=422,rev=1):
            return self.call(base+'/preview',dict(rev=rev,change=dict(instruction=instruction,part=part)),status)
        for text in ['Set slab thickness on Entry to 200','Set slab thickness on L2 to 250 mm',
                     'Set slab thickness on Entry to 150 mm','Increase slab thickness on L1 to 200 mm',
                     'Decrease slab thickness on L1 by -1 m','Set roof thickness on Entry to 100 mm',
                     'Set slab thickness on L1 to 2 cm; Set slab thickness on Entry to 200 mm',
                     'Set wall height on Upper to 4 m and save','Set the selected door width to 90 cm',
                     'Set door width of L1-O1-fill to 10 m','Set window width of L1-O1-fill to 90 cm',
                     'Set slab thickness on L99 to 150 mm','Set door sill of L1-O1-fill to 1 mm',
                     'Set roof thickness on L2 to 10 cm; delete this floor','Set floor elevation on L2 to 2 m']:
            attempt(text)
        attempt('Set selected door width to 90 cm','L2-W1')
        attempt('Set selected door width to 90 cm',[])
        ok=attempt('Reduce roof thickness on level 2 by 50mm; set wall thickness on L1 to 0.15m; '
                   'Set ceiling thickness on Upper to 16 mm; Increase floor elevation on L2 by 30 cm',status=200)
        self.assertEqual([a['after'] for a in ok['change']['adjustments']],[100,150,16,3.3])
        self.assertEqual(len(self.call(base)['history']),1)
        floors=self.call(base+'/1/state')['floors']
        floors[1]['name']='L1'
        floors[0]['rooms'][0]['partition']=dict(material='Stud',width=100,sides=[1],
            openings=[dict(id=1,wall=1,offset=1,width=1,height=2.1,sill=0,kind='door')])
        job=dict(rev=1,floors=floors)
        self.call(base+'/save',dict(job,checksum=self.call(base+'/preview',job)['checksum']))
        attempt('Set slab thickness on L1 to 110 mm',rev=2)
        result=attempt('Set selected door width to 950 mm','L1-M2-O1-fill',200,2)
        self.assertEqual(result['parts']['L1-M2-O1-fill']['size'][0],.95)
        self.assertEqual(result['parts']['L1-O1-fill']['size'][0],1)

    def test_measured_questions_trace_back_to_archived_results(self):
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        def ask(text,part=None,status=200,rev=1):
            return self.call(f'{base}/{rev}/ask',dict(question=text,part=part),status)
        concrete=ask('How much concrete is in the slabs?')
        self.assertIn('44.03217 m³',concrete['summary'])
        self.assertCountEqual(concrete['parts'],['L1-S1','L2-S1'])
        self.assertEqual({r['subject'] for r in concrete['sources']},{'Office footprint','Stair void'})
        self.assertIn('125.8062 m²',ask('What is the net slab area on Upper?')['summary'])
        self.assertIn('117.196 m²',ask('Wall area for level 1')['summary'])
        self.assertIn('4 each',ask('How many windows are there?')['summary'])
        self.assertEqual(ask('How many doors are there on entry?')['parts'],['L1-O1-fill'])
        self.assertIn('0 each',ask('doors on L2')['summary'])
        self.assertIn('Brick',ask('What is this made of?','L2-W2')['summary'])
        self.assertEqual(ask('Where did L1-room-M2 come from?')['sources'][0]['subject'],'Meeting room')
        for text in ['Where did this come from?','Show windows on unknown','How much will it cost?',
                     'When will the project finish?','Describe L1-unknown','What changed since R1?',
                     'Delete the lower floor','What is the floor area? Also delete R1.']:
            ask(text,status=422)
        job=dict(rev=1,version=0,extra=[],checksum=None,calendar=self.call(base+'/1/programme')['calendar'])
        self.call(base+'/programme',dict(job,checksum=self.call(base+'/programme',job)['checksum']))
        self.assertIn('2027-02-15',ask('When is this part due in P1?','L1-S1')['summary'])
        self.assertEqual(ask('When is L2-W3 scheduled?')['rows'][0]['label'],'L2-walls · Envelope')
        ask('When is L1-room-M2 due?',status=422)
        ask('When is this due in P2?','L1-S1',422)
        edit=dict(floors=self.call(base+'/1/state')['floors'],rev=1)
        edit['floors'][0]['thickness']=200
        self.call(base+'/save',dict(edit,checksum=self.call(base+'/preview',edit)['checksum']))
        report=ask('What changed since R1?',rev=2)
        self.assertEqual(report['parts'],['L1-S1'])
        self.assertIn('+6.290310',report['rows'][0]['value'])
        self.assertEqual(ask('How much concrete is in the slabs?'),concrete)
        self.cookie=''
        self.call('projects')
        ask('show doors',status=422)

    def test_split_crews_and_calendar_revisions(self):
        from xml.etree.ElementTree import fromstring
        from vouch.schedule_review import read_rows
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        plan=base+'/1/programme'
        cal=self.call(plan)['calendar']
        cal['crew_holidays']={'West':['2027-02-16']}
        cal['resources']['ceiling']['per_day']=17
        zone=dict(task='L1-walls',parts=['L1-W1','L1-W2'],crew='West',per_day=40,order='parallel')
        job=dict(rev=1,version=0,calendar=cal,extra=[],checksum=None,zones=[zone])
        preview=self.call(base+'/programme',job)
        self.call(base+'/programme',dict(job,checksum=preview['checksum'],zones=[dict(zone,order='B-A')]),422)
        result=self.call(base+'/programme',dict(job,checksum=preview.pop('checksum')))
        self.assertEqual(preview,result)
        self.assertEqual(self.call(plan+'/1'),result)
        tasks={t['id']:t for t in result['tasks']}
        self.assertAlmostEqual(tasks['L1-walls']['quantity'],62.888)
        self.assertAlmostEqual(tasks['L1-walls.B']['quantity'],54.308)
        self.assertEqual(tasks['L1-walls.B']['shifts'],['2027-02-17','2027-02-18'])
        self.assertEqual(tasks['L2-slab']['start'],'2027-02-19')
        xml=fromstring(self.call(plan+'/1/project.xml'))
        rows=xml.findall('.//{*}Task')
        ids={t.findtext('{*}Name').split(' / ')[0]:t.findtext('{*}UID') for t in rows}
        slab=next(t for t in rows if t.findtext('{*}UID')==ids['L2-slab'])
        self.assertTrue({ids['L1-walls'],ids['L1-walls.B']}<={e.text for e in slab.findall('.//{*}PredecessorUID')})
        self.assertIn(b'L1-walls.B',self.call(plan+'/1/activities.xer'))
        path=plan+'/1/progress/2027-02-17'
        record=dict(seq=0,author='Example',source='West',completed='2027-02-17',parts=zone['parts'])
        report=self.call(path,record)
        b=next(r for r in report['rows'] if r['id']=='L1-walls.B')
        self.assertEqual(b['delay'],-1)
        self.assertEqual(read_rows(self.call(path+'/1/reported.xlsx'))['L.1.2'][2],54.308)
        edit=dict(floors=self.call(base+'/1/state')['floors'],rev=1)
        edit['floors'][0]['name']='Lobby'
        self.call(base+'/save',dict(edit,checksum=self.call(base+'/preview',edit)['checksum']))
        next_plan=self.call(base+'/2/programme')
        self.assertTrue(next_plan['inherited'])
        self.assertEqual(next_plan['zones'],[])
        self.assertEqual(next_plan['calendar']['crew_holidays'],{})
        self.assertEqual(next_plan['calendar']['resources']['ceiling']['per_day'],17)
        self.assertEqual(self.call(plan+'/1')['zones'],[zone])

    def test_reported_workbooks_balance_and_preserve_history(self):
        from decimal import Decimal
        from vouch.schedule_review import read_rows
        base='packs/'+self.call('packs/office',{})['id']+'/building'
        floors=self.call(base+'/1/state')['floors']
        floors[0]['rooms'][0]['partition']=dict(material='Stud wall',width=100,sides=[1,2,3,4],
                    openings=[dict(id=1,wall=1,offset=1,width=1,height=2.1,sill=0,kind='door')])
        edit=dict(floors=floors,rev=1)
        self.call(base+'/save',dict(edit,checksum=self.call(base+'/preview',edit)['checksum']))
        plan=base+'/2/programme'
        job=dict(rev=2,version=0,calendar=self.call(plan)['calendar'],extra=[],checksum=None)
        self.call(base+'/programme',dict(job,checksum=self.call(base+'/programme',job)['checksum']))
        path=plan+'/1/progress/2027-03-01'
        self.call(path+'/0/reported.xlsx',status=422)
        self.call(path+'/2/unreported.xlsx',status=422)
        self.call(path+'/0/unreported.xlsx',{},422)
        record=dict(seq=0,author='Site lead',source='Walkthrough',completed='2027-03-01',
                    parts=['L1-W1','L1-M2-W1','L1-M2-O1-fill','L1-ceiling-M2-1','L2-S1'])
        self.call(path,record)
        first=read_rows(self.call(path+'/1/reported.xlsx'))
        other=read_rows(self.call(path+'/1/unreported.xlsx'))
        original=read_rows(self.call(base+'/2/quantities.xlsx'))
        self.assertEqual(first['L.1.2'][2],21.628)
        self.assertEqual(other['L.1.2'][2],95.568)
        self.assertEqual(first['L.1.7.M2'][2],8.187)
        self.assertEqual(first['L.1.8.M2'][2],1)
        self.assertNotIn('L.1.8.M2',other)
        self.assertEqual(other['L.1.3'][2],1)
        self.assertEqual(set(first)|set(other),set(original))
        for k,row in original.items():
            if row[2] is None:
                continue
            self.assertEqual(sum(Decimal(str(items[k][2])) for items in [first,other] if k in items),
                             Decimal(str(row[2])))
            for items in [first,other]:
                if k in items:
                    self.assertEqual(items[k][3:6],[row[3],None,None])
                    self.assertIn('Log 1',items[k][6])
        self.call(base+'/schedule',dict(rev=2,workbook=self.upload(self.call(path+'/1/reported.xlsx'))[0]),422)
        self.call(path,dict(record,seq=1,completed=None))
        self.call(path+'/2/reported.xlsx',status=422)
        self.assertEqual(read_rows(self.call(path+'/1/reported.xlsx')),first)
        self.assertEqual(read_rows(self.call(path+'/1/unreported.xlsx')),other)
        self.assertEqual(self.call(path+'/0/progress.csv').count(b'Walkthrough'),0)
        self.assertEqual(self.call(path+'/1/progress.csv').count(b'Walkthrough'),5)
        self.cookie=''
        self.call('projects')
        self.call(path+'/1/reported.xlsx',status=422)

    def test_reported_progress_across_baselines(self):
        import csv
        pack=self.call('packs/office',{})
        base='packs/'+pack['id']+'/building'
        plan=base+'/1/programme'
        cal=self.call(plan)['calendar']
        def save(version):
            job=dict(version=version,rev=1,calendar=cal,extra=[],checksum=None)
            preview=self.call(base+'/programme',job)
            return self.call(base+'/programme',dict(job,checksum=preview['checksum']))
        save(0)
        path=plan+'/1/progress/2027-02-18'
        original=self.call(plan+'/1/activities.csv')
        first=self.call(path)
        self.assertEqual(first['history'],[])
        def find(snapshot,name):
            return next(t for t in snapshot['rows'] if t['id']==name)
        self.assertAlmostEqual(find(first,'L1-walls')['planned'],117.196)
        self.assertEqual(find(first,'L1-walls')['reported'],0)
        job=dict(seq=0,author='Site team',source='=check',parts=['L1-W1'],completed='2027-02-17')
        for invalid in [dict(parts=['L1-room-M2']),dict(completed='2027-02-29'),dict(author=''),
                        dict(parts=['L1-S1','L1-S1']),dict(parts=['unknown']),dict(completed=None)]:
            self.call(path,{**job,**invalid},422)
        self.call(path+'/progress.csv',job,422)
        partial=self.call(path,job)
        self.call(path,job,409)
        self.call(path,dict(job,seq=1),422)
        wall=find(partial,'L1-walls')
        self.assertAlmostEqual(wall['reported'],(10.16-.4)*2.8-2.1-3*1.2)
        self.assertFalse(wall['finished'])
        rest=['L1-W2','L1-W3','L1-W4']
        late=self.call(path,dict(job,seq=1,parts=rest,completed='2027-02-19'))
        self.assertEqual(find(late,'L1-walls')['reported'],wall['reported'])
        later=self.call(plan+'/1/progress/2027-02-19')
        self.assertEqual(find(later,'L1-walls')['delay'],1)
        self.assertAlmostEqual(find(later,'L1-walls')['reported'],117.196)
        report=list(csv.DictReader(self.call(path+'/progress.csv').decode('utf-8-sig').splitlines()))
        self.assertEqual(next(p['Source'] for p in report if p['Part']=='L1-W1'),"'=check")
        cal['holidays']=['2027-02-15']
        save(1)
        self.call(path,dict(job,seq=2,completed=None),409)
        other=plan+'/2/progress/2027-02-18'
        self.assertEqual(find(self.call(other),'L1-walls')['planned'],0)
        corrected=self.call(other,dict(job,seq=2,completed=None,source='Wrong wall'))
        self.assertEqual(find(corrected,'L1-walls')['reported'],0)
        self.assertEqual(self.call(path)['history'],corrected['history'])
        self.assertEqual(len(corrected['history']),3)
        self.assertEqual(corrected['history'][0]['completed'],'2027-02-17')
        self.assertEqual(self.call(plan+'/1/activities.csv'),original)
        self.cookie=''
        self.call('projects')
        self.call(path,status=422)

    def test_building_programme_history_and_downloads(self):
        from xml.etree.ElementTree import fromstring
        import csv
        pack=self.call('packs/office',{})
        base='packs/'+pack['id']+'/building'
        path=base+'/1/programme'
        draft=self.call(path)
        self.assertEqual(draft['version'],0)
        tasks={t['id']:t for t in draft['tasks']}
        for name,qty in [('L1-slab',18.87093),('L2-slab',25.16124),('L1-walls',117.196),
                         ('L2-walls',119.296),('L2-roof',129.032),('L1-ceiling',24.1935),
                         ('L1-door',1),('L2-window',2)]:
            self.assertAlmostEqual(tasks[name]['quantity'],qty)
        cal=draft['calendar']
        cal.update(source='=review',holidays=['2027-02-15'],crew_holidays={'Concrete':['2027-02-16']})
        job=dict(rev=1,version=0,calendar=cal,extra=[dict(before='L2-window',after='L1-ceiling')],checksum=None)
        preview=self.call(base+'/programme',job)
        self.assertEqual(preview['start'],'2027-02-17')
        self.call(path+'/1',status=422)
        self.call(base+'/programme',dict(job,checksum=preview['checksum'],extra=[]),422)
        saved=self.call(base+'/programme',dict(job,checksum=preview.pop('checksum')))
        self.assertEqual(saved,preview)
        self.assertEqual(saved,self.call(path))
        self.call(base+'/programme',job,409)
        job.update(version=1,extra=[])
        second=self.call(base+'/programme',job)
        record=self.call(base+'/programme',dict(job,checksum=second['checksum']))
        self.assertLess(record['end'],saved['end'])
        self.assertEqual(record['comparison']['version'],1)
        self.assertEqual(self.call(path+'/1'),saved)
        self.assertEqual(self.call(path),record)
        prefix=path+'/1/'
        self.assertEqual(json.loads(self.call(prefix+'programme.json')),saved)
        xml=fromstring(self.call(prefix+'project.xml'))
        rows=xml.findall('.//{*}Task')
        self.assertEqual(len(rows),len(tasks))
        self.assertEqual(rows[0].findtext('{*}Start'),'2027-02-17T08:00:00')
        self.assertIn('2027-02-16T00:00:00',[e.text for e in xml.findall('.//{*}FromDate')])
        xer=self.call(prefix+'activities.xer')
        self.assertEqual(xer.count(b'PR_FS'),sum(len(t['links']) for t in saved['tasks']))
        data=list(csv.DictReader(self.call(prefix+'activities.csv').decode('utf-8-sig').splitlines()))
        self.assertEqual(data[0]['Basis'],"'=review")
        self.assertEqual(data[0]['Parts'],'L1-S1')
        floors=self.call(base+'/1/state')['floors']
        floors[0]['thickness']=300
        edit=dict(floors=floors,rev=1)
        self.call(base+'/save',dict(edit,checksum=self.call(base+'/preview',edit)['checksum']))
        self.call(base+'/programme',dict(job,version=2),409)
        new=self.call(base+'/2/programme')
        self.assertEqual(new['calendar'],cal)
        self.assertTrue(new['inherited'])
        self.assertEqual(new['extra'],[])
        self.assertEqual(new['tasks'][0]['duration'],2)
        self.assertEqual(new['comparison']['rev'],1)
        preview=self.call(base+'/programme',dict(job,rev=2,version=0))
        self.assertEqual(preview['comparison'],new['comparison'])
        self.assertEqual(self.call(prefix+'activities.xer'),xer)
        self.cookie=''
        self.call('projects')
        self.call(prefix+'activities.xer',status=422)

    def test_building_practice_drawing(self):
        pack=self.call('packs/office',{})
        base='packs/'+pack['id']+'/building'
        current=self.call(base)['current']
        self.assertEqual(len(current['floors']),2)
        self.assertAlmostEqual(current['totals']['volume'],(12.7*10.16-2.54*1.27)*.35)
        self.assertAlmostEqual(current['totals']['ceiling'],2*3.81*(3.81+2.54))
        self.assertAlmostEqual(current['totals']['roof'],12.7*10.16)
        self.assertEqual(current['totals']['windows'],4)
        self.assertEqual(current['totals']['doors'],1)
        view=self.call(base+'/section',dict(rev=1,axis='Z',at=-.05))
        self.assertAlmostEqual(view['parts']['L1-S1'],125.8062)
        self.assertEqual(len(PdfReader(BytesIO(base64.b64decode(view['pdf']))).pages),1)
        for values in [dict(at='nan'),dict(at=300),dict(rev=2),dict(axis='xy')]:
            self.call(base+'/section',{**dict(rev=1,axis='X',at=None),**values},422)
        lines=list(load_workbook(BytesIO(self.call(base+'/1/quantities.xlsx'))).active.values)
        self.assertEqual(len(lines),12)
        self.assertEqual(lines[-1][0],'L.2.6')
        self.assertEqual(lines[-2][2],129.032)
        self.assertEqual(self.call('packs/office',{}),pack)
        self.assertEqual(len(self.call(base)['history']),1)

    def test_building_from_measured_areas(self):
        from tests.test_building import drawing, story
        from vouch.exchange import import_ifc
        plan=drawing()
        pack=self.call('packs',dict(title='Office',files=[dict(name='Office.pdf',body=self.upload(plan)[0])]))
        path='packs/'+pack['id']+'/'
        api=path+'building'
        self.assertEqual(self.call(api),dict(current=None,history=[],areas=[]))
        key=pack['documents'][0]['sha256']
        root=path+key+'/1/takeoff'
        m=.0254*100/72
        controls=[dict(edge='S000001',length_m=500*m),dict(edge='S000002',length_m=400*m)]
        marks=[dict(kind='area',subject=name,edges=[f'S{j:06d}' for j in range(i,i+4)])
               for name,i in [('Office',1),('Stair void',5),('Kitchen',9)]]
        receipt=self.call(root,dict(controls=controls,source='Plan dimensions',scale=100,marks=marks))
        areas=self.call(api)['areas']
        a,b,c=[x['ref'] for x in areas]
        floor=dict(story(),outline=a,holes=[b],rooms=[dict(area=c,height=2.5)])
        upper=dict(floor,id=2,name='Upper',top=3,thickness=200)
        data=dict(rev=0,floors=[floor,upper])
        self.call(api+'/preview',dict(data,floors=[dict(floor,outline='../')]),422)
        self.call(api+'/preview',dict(data,floors=[dict(floor,volume=1)]),422)
        preview=self.call(api+'/preview',data)
        self.assertIsNone(self.call(api)['current'])
        net=(500*400-100*50)*m*m
        self.assertAlmostEqual(preview['totals']['volume'],net*.35)
        save=dict(data,checksum=preview['checksum'])
        self.call(api+'/save',dict(save,floors=[floor]),422)
        saved=self.call(api+'/save',save)
        self.call(api+'/save',save,409)
        self.assertEqual(self.call(api)['current'],saved)
        self.assertEqual(self.call(api+'/1/state'),saved)
        self.call(api+'/2/state',status=422)
        archive=self.call(api+'/1/review.zip')
        with ZipFile(BytesIO(archive)) as z:
            manifest=json.loads(z.read('manifest.json'))
            for name,h in manifest['files'].items():
                self.assertEqual(sha256(z.read(name)).hexdigest(),h)
            self.assertIn('measurements/'+receipt['id']+'.json',z.namelist())
            self.assertEqual(z.read('model.glb'),base64.b64decode(preview['mesh']))
            self.assertEqual(len(import_ifc(z.read('model.ifc'))['elements']),16)
            pages=PdfReader(BytesIO(z.read('plans.pdf'))).pages
            self.assertEqual(len(pages),4)
            self.assertIn('Kitchen',pages[1].extract_text())
            rows=list(load_workbook(BytesIO(z.read('quantities.xlsx'))).active.values)
            self.assertEqual(len(rows),10)
            self.assertEqual(rows[2][0],'L.1.1')
            self.assertEqual(rows[2][2:6],(round(net*.15,6),'m3',None,None))
            self.assertIn(receipt['id'],rows[2][6])
            for name in ['model.glb','model.ifc','plans.pdf','quantities.xlsx']:
                self.assertEqual(z.read(name),self.call(api+'/1/'+name))
        updated=dict(rev=1,floors=[dict(floor,holes=[]),upper])
        changed=self.call(api+'/preview',updated)
        self.assertAlmostEqual(changed['totals']['volume']-preview['totals']['volume'],100*50*m*m*.15)
        self.call(api+'/save',dict(updated,checksum=changed['checksum']))
        self.assertEqual(self.call(api+'/1/review.zip'),archive)
        restored=dict(data,rev=2)
        result=self.call(api+'/preview',restored)
        self.assertEqual(result['model_hash'],saved['model_hash'])
        self.call(api+'/save',dict(restored,checksum=result['checksum']))
        self.assertEqual([r['rev'] for r in self.call(api)['history']],[3,2,1])
        self.cookie=''
        self.call('projects')
        self.call(api+'/1/review.zip',status=422)

    def test_standalone_pdf_takeoff_and_calibration(self):
        from tests.test_exchange_measurement import sheet
        source=sheet(pages=2)
        files=[dict(name='Details.pdf',body=base64.b64encode(source).decode())]
        result=self.call('packs',dict(title='Independent drawing',files=files))
        base='packs/'+result['id']+'/'+result['documents'][0]['sha256']
        root=base+'/2/takeoff'
        page=self.call(root)
        self.assertEqual(page['scale'],200)
        self.assertEqual(len(page['edges']),6)
        controls=[dict(edge='S000001',length_m=25.4),dict(edge='S000002',length_m=20.32)]
        area=dict(kind='area',edges=['S000001','S000002','S000003','S000004'],subject='Floor')
        length=dict(kind='distance',edges=['S000003'],subject='Length')
        job=dict(controls=controls,source='Independent check',scale=200,marks=[area,length])
        for patch in [dict(scale=100),dict(controls=controls[:1]),dict(controls=[controls[0]]*2),
                      dict(controls=[controls[0],dict(controls[1],length_m=20)]),
                      dict(marks=[dict(area,edges=area['edges'][:3])]),dict(marks=[area,area]),
                      dict(marks=[dict(area,value=600)]),dict(marks=[dict(length,edges=['fake'])])]:
            self.call(root,dict(job,**patch),422)
        self.assertFalse(self.call(root)['saved'])
        saved=self.call(root,job)
        self.assertEqual(self.call(root)['saved'],[saved])
        self.assertEqual(self.call('projects'),['demo'])
        prefix=root+'/'+saved['id']+'/'
        self.call(base+'/1/takeoff/'+saved['id']+'/review.zip',status=422)
        self.assertAlmostEqual(saved['marks'][0]['value'],25.4*20.32)
        self.assertAlmostEqual(saved['marks'][1]['value'],25.4)
        with ZipFile(BytesIO(self.call(prefix+'review.zip'))) as review:
            self.assertEqual(self.call(prefix+'measured.pdf'),review.read('measured.pdf'))
            self.assertEqual(self.call(prefix+'quantities.xlsx'),review.read('quantities.xlsx'))
            pages=PdfReader(BytesIO(review.read('measured.pdf'))).pages
            self.assertNotIn('/Annots',pages[0])
            self.assertEqual(len(pages[1]['/Annots']),2)
            rows=list(load_workbook(BytesIO(review.read('quantities.xlsx'))).active.values)
            self.assertEqual(rows[2][2:6],(516.128,'m2',None,None))
            self.assertEqual(rows[3][2:6],(25.4,'m',None,None))
            self.assertIn('Page 2',rows[2][6])
        from pypdf import PdfWriter
        from pypdf.generic import FloatObject
        pdf=self.call(prefix+'measured.pdf')
        def returned(body,status=200):
            return self.call(prefix+'audit',dict(pdf=base64.b64encode(body).decode()),status)
        self.assertEqual(returned(pdf)['unchanged'],2)
        writer=PdfWriter(clone_from=PdfReader(BytesIO(pdf)))
        page=writer.pages[1]
        line=page['/Annots'][1].get_object()
        line['/L'][2]=FloatObject(line['/L'][2]+72)
        del page['/Annots'][0]
        out=BytesIO()
        writer.write(out)
        audit=returned(out.getvalue())
        self.assertEqual(audit['missing'],['M1'])
        self.assertAlmostEqual(audit['changed'][0]['after']['value'],20.32,places=6)
        returned(source,422)
        self.assertEqual(self.call(prefix+'measured.pdf'),pdf)
