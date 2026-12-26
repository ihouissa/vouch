"""Reference dimensions stay outside the importer and model."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from .drawing_set import drawing,pack
from vouch.intake import ingest,Review
from vouch.model import build


class Warehouse(TestCase):
    def check_cycle(self,files,l=30,w=20,t=150,b=6):
        record=ingest(files)
        self.assertFalse(record['issues'])
        baseline=build(record,'lab')
        for delta,pitch in [(0,10),(b,10),(b,15),(b,10),(0,10)]:
            with self.subTest(length=l+delta,pitch=pitch):
                model=build(record,'lab',{'length':l+delta,'pitch':pitch})
                q=model['totals']
                # Sum independent identical rectangular strips in mm.
                n=round((l+delta)/b)
                area=sum(round(b*1000)*round(w*1000) for _ in range(n))
                self.assertAlmostEqual(q['slab_m2'],area/1e6)
                self.assertAlmostEqual(q['slab_m3'],area*t/1e9)
                self.assertEqual(len(model['frames']),n+1)
                self.assertEqual(q['bolts_each'],8*(n+1))
                self.assertAlmostEqual(q['roof_m2'],(l+delta)*math.hypot(w,w*math.tan(math.radians(pitch))))
                self.assertTrue(all(e['sources'] for e in model['elements']))
                self.assertTrue(all(k in record['facts'] for e in model['elements'] for k in e['sources']))
        self.assertEqual(baseline,model)
        return baseline

    def test_metric_reference_and_repeat(self):
        docs=pack()
        with TemporaryDirectory() as d:
            paths=[Path(d)/f'{i}.bin' for i in range(8)]
            for p,data in zip(paths,docs):
                p.write_bytes(data)
            m=self.check_cycle(paths)
        self.assertEqual((600,90),(m['totals']['slab_m2'],m['totals']['slab_m3']))
        self.assertEqual(m,self.check_cycle([*reversed(docs),docs[0]]))
        self.assertEqual(1,len(ingest([docs[0]]*2)['duplicates']))

    def test_unseen(self):
        self.check_cycle(pack(length=24.5,width=15.73,depth=195,bay=4.9),24.5,15.73,195,4.9)

    def test_scan(self):
        m=self.check_cycle(pack(scan=True))
        self.assertEqual(8,sum('scan' in w for w in m['warnings']))

    def test_missing_and_conflict(self):
        for files,msg in [([drawing('A101',scale=False)],'Missing scale'),
                          ([drawing('A101'),drawing('A301',width=21)],'Conflicting width'),
                          ([drawing('A101',drawing_width=21)],'Conflicting width'),
                          ([drawing('A101'),drawing('A101',depth=125)],'same active'),
                          ([drawing('A101',omit=('Slab thickness',))],'Missing thickness')]:
            with self.assertRaisesRegex(Review,msg):
                build(ingest(files),'lab')

    def test_revisions(self):
        current=drawing('A101',rev=10)
        old=drawing('A101',rev=9,width=25)
        for pair in ((current,old),(old,current)):
            result=ingest(pair)
            self.assertEqual(1,sum(d['state']=='superseded' for d in result['documents']))
            self.assertEqual(90,build(result,'lab')['totals']['slab_m3'])

    def test_invalid(self):
        for files in ([],[b'nothing'],[b'%PDF-broken']):
            with self.assertRaises(Review):
                ingest(files)
