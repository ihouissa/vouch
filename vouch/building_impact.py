"""Recalculate the latest saved estimate and programme before accepting a building edit."""
from . import building_costs, building_log, building_programme
from .building_comparison import _prices
from .civil_geometry import require
from .quantities import building_schedule
from .project import digest


def calculate(db,folder,pack,study,summary):
    rev = summary['rev']-1
    require(rev>0,'Save the first revision before comparing changes')
    base,_,events = building_log._events(folder,pack,rev,'estimate',None,None)
    previous = building_programme._load(db,pack,rev)
    require(events or previous,'No saved estimate or programme on this revision. Save the model on its own.')
    return _calculate(pack,study,summary,base,events,previous)


def _calculate(pack,study,summary,base,events,previous):
    rev = summary['rev']-1
    result = dict(rev=rev,model=summary['model_hash'],estimate=None,programme=None)
    estimate = plan = None
    if events:
        prior = events[-1]
        workbook = building_schedule(study,rev+1)
        prices = _prices(base,study,prior['estimate'],rev+1,workbook)
        rates = {r['code']:r['rate'] if r['status']=='Matched' else None
                 for r in prices['rows'] if r['new_qty'] is not None}
        if any(value is not None for value in rates.values()):
            job = dict(model=summary['model_hash'],seq=0,checksum=None,author='Vouch recalculation',
                       source=prior['source'],rates=rates)
            estimate = building_costs._price(summary,building_costs.product_rows(study,workbook),job)
            require(estimate['subtotal']==prices['alternative'] and set(estimate['missing'])==set(prices['excluded']),
                    'The estimate does not match the comparison')
        result.update(estimate=prior['seq'],source=prior['source'],prices=prices)
    if previous:
        plan = building_programme.calculate(dict(study,pack=pack['id'],rev=rev+1),previous['calendar'],
                                             previous['extra'],previous.get('zones',[]),previous.get('cycle',0))
        plan.update(version=1,comparison=building_programme._compare(plan,previous))
        result.update(programme=previous['version'],start=plan['start'],finish=plan['end'],
                      before=previous['end'],days=plan['comparison']['calendar_days'],
                      calendar=plan['calendar']['source'],activities=len(plan['tasks']))
    result.update(save_estimate=estimate is not None,save_programme=plan is not None)
    result['checksum'] = digest([result,estimate,plan])
    return result,estimate,plan


def insert(db,pack,summary,impact,estimate,plan):
    rev = summary['rev']
    if estimate:
        data = dict(author='Vouch recalculation',source=impact['source'])
        building_log._append(db,summary,pack,rev,'estimate',0,None,data,
                             dict(estimate=estimate,from_rev=rev-1,from_estimate=impact['estimate']))
    if plan:
        building_programme._insert(db,plan)


def check_versions(db,rev,impact):
    """Check again under the same write lock as the revision and both inserts."""
    estimate = db.execute("SELECT max(seq) FROM building_log WHERE rev=? AND stream='estimate'",(rev,)).fetchone()[0]
    programme = db.execute('SELECT max(version) FROM programmes WHERE rev=?',(rev,)).fetchone()[0]
    require((estimate,programme)==(impact['estimate'],impact['programme']),
            'Rates or dates changed. Check the impact again.')


def _dimensions(clause):
    from decimal import Decimal
    import re
    match = re.fullmatch(r'(.+?) at (.+?) ?(mm|cm|m)',clause)
    require(match,'Try Compare slab thickness on Entry at 160, 175 and 200 mm')
    values = re.split(r', ?(?:and )?| and | or ',match[2])
    require(2<=len(values)<=5 and all(re.fullmatch(r'-?[0-9]{1,6}(?:\.[0-9]{1,6})?',v) for v in values),
            'Give two to five dimensions with one unit at the end')
    require(len(set(map(Decimal,values)))==len(values),'Choose distinct dimensions')
    return match[1],[v+' '+match[3] for v in values]


def _candidates(text):
    from itertools import product
    import re
    require(text.startswith('compare ') and ';' not in text,'Specify dimensions to compare')
    clauses = re.split(' (paired with|with) ',text[8:])
    require(len(clauses)<=3,'Compare at most two design dimensions together')
    first,values = _dimensions(clauses[0])
    if len(clauses)==1:
        return [(size,f'Set {first} to {size}') for size in values]
    second,other = _dimensions(clauses[2])
    require(first!=second,'Choose two different design dimensions')
    if clauses[1]=='paired with':
        require(len(values)==len(other),'Supply the same number of values for paired options')
        pairs = zip(values,other)
    else:
        require(len(values)*len(other)<=9,'Compare up to nine combinations, or use paired with')
        pairs = product(values,other)
    return [(f'{a} / {b}',f'Set {first} to {a}; Set {second} to {b}') for a,b in pairs]


def alternatives(folder,pack,rev,original,text,part):
    """Compare independent designs against one model and the same saved inputs."""
    from contextlib import closing
    from .building import build
    from .building_changes import apply

    candidates = _candidates(text)
    base,_,events = building_log._events(folder,pack,rev,'estimate',None,None)
    with closing(building_log._log_db(folder,pack)) as db:
        previous = building_programme._load(db,pack,rev)
        basis = dict(estimate=events[-1]['seq'] if events else None,
                     programme=previous['version'] if previous else None)
        check_versions(db,rev,basis)
    # Normalise archived JSON arrays and in-memory tuples before comparing geometry.
    index = {e['id']:digest(e) for e in original['model']['elements']}
    keys = set()
    choices = []
    for size,instruction in candidates:
        change = dict(instruction=instruction,part=part)
        try:
            floors,record = apply(base,change)
            study = build(pack,floors,original['measurements'])
            summary = dict(rev=rev+1,model_hash=digest(study))
            report,_,_ = _calculate(pack,study,summary,base,events,previous)
        except ValueError as exc:
            choices.append(dict(size=size,error=str(exc)))
            continue
        changed = [e['id'] for e in study['model']['elements']
                   if e['id'] in index and digest(e)!=index[e['id']]]
        keys.update(changed)
        choice = dict(size=size,change=change,model=summary['model_hash'],parts=changed,
                      totals=study['totals'],adjustment=record['adjustments'][0],adjustments=record['adjustments'])
        if events:
            prices = report['prices']
            choice.update(subtotal=prices['alternative'],delta=prices['change'],excluded=prices['excluded'])
        if previous:
            choice.update(finish=report['finish'],days=report['days'])
        choices.append(choice)
    if events:
        basis.update(subtotal=events[-1]['estimate']['subtotal'],missing=events[-1]['estimate']['missing'],
                     source=events[-1]['source'])
    if previous:
        basis.update(finish=previous['end'],calendar=previous['calendar']['source'])
    return dict(baseline=basis,choices=choices,parts=sorted(keys))
