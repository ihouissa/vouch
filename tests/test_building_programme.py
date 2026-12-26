from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from examples.office import open_office
from vouch import building_programme as plans
from vouch.programme import visible
from tests import test_building


class Programme(TestCase):
    def setUp(self):
        example = test_building.Building()
        example.setUp()
        first = example.first
        first['rooms'][0]['partition'] = dict(material='Stud',width=100,sides=[1,2,3,4],
            openings=[dict(id=1,wall=1,kind='door',height=2.1,width=.9,sill=0,offset=.35)])
        self.study = dict(example.model(example.second,first),rev=1,pack='sample')
        self.cal = plans.example()

    def test_measured_stages_and_links(self):
        self.cal['resources']['slab']['per_day'] = 3.9
        self.cal['holidays'] = ['2027-02-16']
        self.cal['crew_holidays'] = {'Concrete':['2027-02-17']}
        result = plans.calculate(self.study,self.cal,[dict(before='L2-window',after='L1-door')])
        tasks = {t['id']:t for t in result['tasks']}
        self.assertEqual(tasks['L1-slab']['shifts'],['2027-02-15','2027-02-18','2027-02-19'])
        self.assertEqual(tasks['L2-slab']['after'],['L1-walls'])
        self.assertAlmostEqual(tasks['L1-partition']['quantity'],10.4*2.7-.9*2.1)
        self.assertEqual(tasks['L1-door']['quantity'],2)
        self.assertEqual(tasks['L1-partition']['after'],['L2-walls'])
        self.assertLess(tasks['L2-window']['end'],tasks['L1-door']['start'])
        self.assertEqual(visible(result,'2027-02-18'),[])
        self.assertEqual(visible(result,'2027-02-19'),['L1-S1'])
        self.assertCountEqual(visible(result,result['end']),
                              [p['id'] for p in self.study['model']['elements'] if p['type']!='space'])
        self.assertTrue(tasks['L1-slab']['critical'])
        shifts = [(t['crew'],d) for t in tasks.values() for d in t['shifts']]
        self.assertEqual(len(set(shifts)),len(shifts))

    def test_reject_unsafe_inputs(self):
        for links in [[dict(before=a,after=b)] for a,b in [
                ('L1-walls','L1-slab'),('L1-slab','L1-walls'),('fake','L1-walls'),([],None)]] + [[{}],None]:
            with self.assertRaises(ValueError):
                plans.calculate(self.study,self.cal,links)
        for rate in [0,True,'1',.000001]:
            self.cal['resources']['slab']['per_day'] = rate
            with self.assertRaises(ValueError):
                plans.calculate(self.study,self.cal,[])
        for key,value in [('workdays',[]),('start','2026-02-29'),('crew_holidays',{'Missing':[]})]:
            with self.assertRaises(ValueError):
                plans.calculate(self.study,{**plans.example(),key:value},[])
        for key,value in [('id','unknown'),('storey','missing'),('type','unknown')]:
            bad = deepcopy(self.study)
            wall = next(p for p in bad['model']['elements'] if p['type']=='wall')
            wall[key] = value
            with self.assertRaises(ValueError):
                plans.calculate(bad,plans.example(),[])

    def test_simultaneous_commits_and_integrity(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pack = open_office(folder)
            job = dict(rev=1,version=0,calendar=self.cal,extra=[],checksum=None)
            job['checksum'] = plans.change(folder,pack,job)['checksum']
            def save(_):
                try:
                    return plans.change(folder,pack,job)['version']
                except ValueError as e:
                    self.assertIn('Stale',str(e))
                    return 0
            with ThreadPoolExecutor(2) as pool:
                self.assertCountEqual(pool.map(save,range(2)),[0,1])
            with closing(plans._db(folder,pack)) as db, db:
                db.execute("UPDATE programmes SET body='{}'")
            with self.assertRaisesRegex(ValueError,'integrity'):
                plans.current(folder,pack,1,1)

    def test_progress_record_integrity_and_concurrent_edits(self):
        from vouch.building_log import progress
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pack = open_office(folder)
            job = dict(rev=1,version=0,calendar=self.cal,extra=[],checksum=None)
            job['checksum'] = plans.change(folder,pack,job)['checksum']
            plans.change(folder,pack,job)
            def record(id):
                try:
                    progress(folder,pack,1,1,data=dict(seq=0,author='Crew',source='Log',parts=[id],
                                                     completed='2027-03-01'))
                    return True
                except ValueError as e:
                    self.assertIn('Stale',str(e))
                    return False
            with ThreadPoolExecutor(2) as pool:
                self.assertCountEqual(pool.map(record,['L1-S1','L2-S1']),[True,False])
            with closing(plans._db(folder,pack)) as db, db:
                db.execute("UPDATE building_log SET body='{}'")
            with self.assertRaisesRegex(ValueError,'integrity'):
                progress(folder,pack,1,1)

    def test_zone_order_capacity_and_downstream_links(self):
        selection=dict(task='L1-walls',parts=['L1-W1','L1-W2'],crew='West',per_day=30,order='parallel')
        self.cal['crew_holidays']={'West':['2027-02-16']}
        def results(zone):
            plan=plans.calculate(self.study,self.cal,[dict(before='L1-walls',after='L2-door')],[zone])
            return {t['id']:t for t in plan['tasks']}
        tasks=results(selection)
        a,b=tasks['L1-walls'],tasks['L1-walls.B']
        self.assertEqual(a['start'],'2027-02-16')
        self.assertEqual(b['start'],'2027-02-17')
        self.assertFalse(set(a['parts']) & set(b['parts']))
        self.assertAlmostEqual(a['quantity']+b['quantity'],35.2*2.8-3.9)
        self.assertEqual(tasks['L2-slab']['after'],['L1-walls','L1-walls.B'])
        self.assertIn('L1-walls.B',tasks['L2-door']['after'])
        self.assertGreater(tasks['L2-slab']['start'],max(a['end'],b['end']))
        for order,prior,next_id in [('A-B','L1-walls','L1-walls.B'),('B-A','L1-walls.B','L1-walls')]:
            dated=results(dict(selection,order=order))
            self.assertLess(dated[prior]['end'],dated[next_id]['start'])
        self.cal['crew_holidays']={}
        same=results(dict(selection,crew='Envelope'))
        self.assertLess(same['L1-walls']['end'],same['L1-walls.B']['start'])
        for change in [dict(parts=[]),dict(parts=['L2-W1']),dict(parts=['L1-W1','L1-W1']),
                       dict(parts=a['parts']+b['parts']),dict(order='unknown'),dict(task='missing'),
                       dict(crew='envelope'),dict(per_day=0)]:
            with self.assertRaises(ValueError):
                results(dict(selection,**change))
        with self.assertRaises(ValueError):
            plans.calculate(self.study,self.cal,[],[selection,selection])

    def test_minimum_floor_cycle_preserves_work_and_exports_lag(self):
        from xml.etree.ElementTree import fromstring
        self.cal.update(holidays=['2027-02-17'],crew_holidays={'Concrete':['2027-02-23']})
        result=plans.calculate(self.study,self.cal,[],cycle=5)
        tasks={t['id']:t for t in result['tasks']}
        # Monday 15 + Tue 16, Thu 18, Fri 19, Mon 22, Tue 23. Concrete returns Wednesday.
        self.assertEqual(tasks['L1-slab']['start'],'2027-02-15')
        self.assertEqual(tasks['L2-slab']['start'],'2027-02-24')
        self.assertEqual(tasks['L1-slab']['float_days'],1)
        self.assertEqual(tasks['L2-slab']['start_links'],{'L1-slab':5})
        content,_=plans.export(result,'project.xml')
        xml=fromstring(content)
        milestones=[t for t in xml.findall('.//{*}Task') if t.findtext('{*}Milestone')=='1']
        self.assertEqual(len(milestones),1)
        self.assertEqual(milestones[0].findtext('{*}Start'),milestones[0].findtext('{*}Finish'))
        self.assertEqual(len(xml.findall('.//{*}Assignment')),len(tasks))
        links=xml.findall('.//{*}PredecessorLink')
        self.assertEqual([e.findtext('{*}LinkLag') for e in links if e.findtext('{*}Type')=='3'],['0','24000'])
        with self.assertRaises(ValueError):
            plans.check_project_xml(content.replace(b'>24000<',b'>4800<'),result)
        content,_=plans.export(result,'activities.xer')
        self.assertIn(b'PR_SS\t40\r\n',content)
        self.assertIn(b'TT_Mile',content)
        for a,b in [(b'PR_SS\t40',b'PR_SS\t0'),(b'TT_Mile',b'TT_Task')]:
            with self.assertRaises(ValueError):
                plans.check_xer(content.replace(a,b),result,'NZD')
        for v in [-1,366,False,2.3]:
            with self.assertRaises(ValueError):
                plans.calculate(self.study,self.cal,[],cycle=v)
