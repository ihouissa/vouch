"""Create an isolated training pack with ordinary archive, study and review operations."""
import base64
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from examples.office import _create_model, drawing
from vouch.intake import Review
from vouch import (building_costs, building_files, building_loads, building_log, building_options,
                    building_programme, building_review, building_views, tender)

_LOCK = Lock()


def _populate(folder,pack):
    _create_model(folder,pack,True)
    model = building_files.download(folder,pack,1,'state')['model_hash']
    key = folder,pack,1
    def study(module,source,**fields):
        job = dict(seq=0,model=model,author='Training example',source=source,checksum=None,**fields)
        result = module.records(*key,job)['preview']
        module.records(*key,dict(job,checksum=result['checksum']))
    rates = {'1':300,'2':165,'3':820,'4':590,'5':120,'6':60,'10':750}
    lines = building_costs.records(*key)['lines']
    study(building_costs,'Illustrative NZD rates only. No supplier quotes.',
          rates={r['code']:rates[r['code'].split('.')[2]] for r in lines})
    study(building_loads,'Synthetic material densities and pressures for training. Check separately.',
          exclusive=True,gravity=9.80665,factors=dict(dead=1,imposed=1),
          densities=dict(Concrete=2400,Brick=1900,Plasterboard=800),
          pressures={k:dict(extra=.2,imposed=.5 if k.endswith('roof') else 3)
                     for k in building_loads.records(*key)['surfaces']})
    job = dict(rev=1,calendar=building_programme.example(),version=0,extra=[],checksum=None)
    preview = building_programme.change(folder,pack,job)
    plan = building_programme.change(folder,pack,dict(job,checksum=preview['checksum']))
    for i,task in enumerate(plan['tasks'][:2]):
        building_log.progress(*key,1,task['end'],dict(seq=i,author='Training example',source='Synthetic completion',
                               completed=task['end'],parts=task['parts'][:1]))
    for name,text in [('Thicker entry slab','Set slab thickness on Entry to 200 mm'),
                      ('Wider entry door','Set door width of L1-O1-fill to 1.2 m')]:
        request = dict(rev=1,change=dict(instruction=text,part=None))
        option = building_files.edit(folder,pack,request,False)
        building_options.save(folder,pack,dict(request,name=name,checksum=option['checksum']))
    building_review.review(*key,dict(seq=0,author='Training designer',action='submit',part=None,
                                     question=None,source='Office practice model for discussion'))
    building_review.review(*key,dict(seq=1,author='Training reviewer',action='question',question=None,
                                    part='L2-stair-M4-1',source='Check landing clearances and access before use.'))
    views = [dict(eye=eye,target=[6.35,2.8,-5.08]) for eye in
             ([20,15,12],[-9,13,10],[-10,15,-22],[21,13,-21],[20,15,12])]
    building_views.paths(*key,dict(name='Office exterior',model=model,seconds=2,views=views))


def open_worked(folder):
    """Keep incomplete setup outside the pack list. Never refresh a user's saved revisions."""
    with _LOCK, TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp)
        file = dict(name='Office-study.pdf',body=base64.b64encode(drawing(True)).decode())
        pack = tender.create(stage,dict(title='Worked office · Training',files=[file]))
        uid = pack['id']
        target = folder/'packs'/uid
        if target.exists():
            return tender.read(folder,uid)
        _populate(stage,pack)
        target.parent.mkdir(exist_ok=True,mode=0o700)
        marks = folder/'measurements'/uid
        marks.parent.mkdir(exist_ok=True,mode=0o700)
        database = 'building-'+uid+'.db'
        if marks.exists() or (folder/database).exists():
            raise Review('Incomplete worked example. Keep the existing records for recovery.')
        with ExitStack() as rollback:
            for source,destination in [(stage/'measurements'/uid,marks),(stage/database,folder/database),
                                       (stage/'packs'/uid,target)]:
                source.rename(destination)
                rollback.callback(destination.rename,source)
            opened = tender.read(folder,uid)
            rollback.pop_all()
            return opened
