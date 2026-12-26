"""Exercise first-use publication of the training model without a running browser."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from examples.worked_office import open_worked
from vouch import building_files, building_log, tender


class WorkedOffice(TestCase):
    def test_two_tabs_share_one_seed(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            with ThreadPoolExecutor(2) as pool:
                first,second = pool.map(open_worked,[folder,folder])
            self.assertEqual(first,second)
            self.assertEqual(len(tender.listing(folder)),1)
            self.assertEqual(len(building_files.state(folder,first)['history']),1)
            self.assertEqual(len(building_log.progress(folder,first,1,1)['history']),2)

    def test_interrupted_install_rolls_back_then_retries(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            rename = Path.rename
            def publish(source,target):
                if target.parent==folder/'packs':
                    raise OSError('Interrupted before exposing pack')
                return rename(source,target)
            with patch.object(Path,'rename',publish):
                with self.assertRaisesRegex(OSError,'Interrupted'):
                    open_worked(folder)
            self.assertEqual(tender.listing(folder),[])
            self.assertEqual(list(folder.glob('building-*.db')),[])
            self.assertEqual(list((folder/'measurements').iterdir()),[])
            recovered = open_worked(folder)
            self.assertEqual(len(building_files.state(folder,recovered)['areas']),4)


class RevisionImpact(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.pack = open_worked(self.folder)
        self.args = self.folder,self.pack
        self.job = dict(rev=1,change=dict(instruction='Set slab thickness on Entry to 200 mm',part=None))
        self.job['checksum'] = building_files.edit(*self.args,self.job,False)['checksum']
        self.report = building_files.edit(*self.args,self.job,False,impact=True)
        self.job['impact'] = self.report['checksum']

    def test_transaction_rollback_on_last_insert(self):
        from vouch import building_programme
        with patch.object(building_programme,'_insert',side_effect=RuntimeError('interrupted')):
            with self.assertRaisesRegex(RuntimeError,'interrupted'):
                building_files.edit(*self.args,self.job,True)
        self.assertEqual(len(building_files.state(*self.args)['history']),1)
        with building_log._log_db(*self.args) as db:
            for table in ('building_log','programmes','revisions'):
                self.assertFalse(db.execute(f'SELECT 1 FROM {table} WHERE rev=2').fetchall())
        self.assertEqual(building_files.edit(*self.args,self.job,True)['impact'],self.report)

    def test_new_estimate_while_preparing_archive(self):
        from vouch import building_costs
        package = building_files._package
        def concurrent(*args):
            body = package(*args)
            cost = building_costs.records(*self.args,1,version=1)
            job = dict(model=cost['model'],seq=1,author='Reviewer',source='Updated rates',
                       rates={r['code']:0 for r in cost['estimate']['rows']},checksum=None)
            job['checksum'] = building_costs.records(*self.args,1,job)['preview']['checksum']
            building_costs.records(*self.args,1,job)
            return body
        with patch.object(building_files,'_package',concurrent):
            with self.assertRaisesRegex(ValueError,'Rates or dates changed'):
                building_files.edit(*self.args,self.job,True)
        with self.assertRaisesRegex(ValueError,'Rates or dates changed'):
            building_files.edit(*self.args,self.job,True)
        del self.job['impact']
        report = building_files.edit(*self.args,self.job,False,impact=True)
        self.assertEqual(report['prices']['change'],0)
        self.assertEqual(report['estimate'],2)
        building_files.edit(*self.args,dict(self.job,impact=report['checksum']),True)
        saved = building_costs.records(*self.args,2,version=1)
        self.assertEqual(saved['estimate']['missing'],[])
        self.assertEqual(saved['estimate']['subtotal'],0)

    def test_changed_schedule_rejects_stale_impact(self):
        from vouch import building_programme
        plan = building_programme.current(*self.args,1)
        job = dict(rev=1,calendar=plan['calendar'],extra=[],cycle=14,version=1,checksum=None)
        job['checksum'] = building_programme.change(*self.args,job)['checksum']
        building_programme.change(*self.args,job)
        with self.assertRaisesRegex(ValueError,'Rates or dates changed'):
            building_files.edit(*self.args,self.job,True)
        self.assertEqual(len(building_files.state(*self.args)['history']),1)
