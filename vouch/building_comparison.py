"""Compare one named measured option using a fixed saved estimate and programme."""
from contextlib import closing
import csv
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZipFile

from . import building_costs, building_options, building_programme
from ._ifc_civil import csv_label
from .building import build
from .building_files import catalogue, download
from .civil_geometry import require
from .quantities import building_schedule
from .project import digest, encode
from .schedule_review import _building_rates, amount, read_rows


def _prices(base,study,estimate,rev,workbook=None):
    source = {row['code']:row for row in estimate['rows']}
    previous = _building_rates(base)
    current = _building_rates(study)
    target = {k:v for k,v in read_rows(workbook or building_schedule(study,rev)).items() if v[2] is not None}
    rows = []
    excluded = []
    matched = Decimal(0)
    alternative = Decimal(0)
    for code in dict.fromkeys([*source,*target]):
        old = source.get(code)
        new = target.get(code)
        rate = old['rate'] if old else None
        before = old['amount'] if old else None
        after = delta = None
        if not old:
            status = 'New item'
        elif not new:
            status = 'Removed'
        elif previous[code]!=current[code] or old['unit']!=new[3]:
            status = 'Reprice'
        elif rate is None:
            status = 'Unpriced'
        else:
            status = 'Matched'
            after = amount(new[2],rate)
            delta = Decimal(str(after))-Decimal(str(before))
            matched += delta
            alternative += Decimal(str(after))
        if new and after is None:
            excluded.append(code)
        rows.append(dict(code=code,status=status,old_name=old['name'] if old else None,
                         new_name=new[1] if new else None,unit=new[3] if new else old['unit'],
                         old_qty=old['quantity'] if old else None,new_qty=new[2] if new else None,
                         rate=rate,old_amount=before,new_amount=after,change=float(delta) if delta is not None else None))
    complete = not excluded and not estimate['missing']
    return dict(rows=rows,baseline=estimate['subtotal'],alternative=float(alternative),
                matched_change=float(matched),missing=estimate['missing'],excluded=excluded,
                change=float(alternative-Decimal(str(estimate['subtotal']))) if complete else None)


def compare(folder,pack,rev,model,estimate,programme,archive=False):
    with closing(building_options._database(folder,pack)) as db:
        option = next((e for e in building_options._saved(db,rev) if e['model_hash']==model),None)
    require(option,'Select a named alternative on this revision')
    base = download(folder,pack,rev,'state')
    costs = building_costs.records(folder,pack,rev,version=estimate)
    plan = building_programme.current(folder,pack,rev,programme)
    # Rebuild with exactly the saved area records. Reject drift before calculating any rate or duration.
    study = build(pack,option['floors'],catalogue(folder,pack))
    require(digest(study)==model,'Cannot reproduce saved option geometry')
    prices = _prices(base,study,costs['estimate'],rev)
    try:
        candidate = building_programme.calculate(dict(study,pack=pack['id'],rev=rev),plan['calendar'],
                                                  plan['extra'],plan.get('zones',[]),plan.get('cycle',0))
    except ValueError as exc:
        raise ValueError('Cannot apply this programme to the option. '+str(exc)) from exc
    def dates(record):
        return dict(start=record['start'],end=record['end'],activities=len(record['tasks']),
                    critical=[t['id'] for t in record['tasks'] if t['critical']])
    result = dict(pack=pack['id'],rev=rev,estimate=estimate,programme=programme,name=option['name'],
                  model=model,baseline_model=base['model_hash'],prices=prices,baseline=dates(plan),
                  option=dates(candidate),days=(date.fromisoformat(candidate['end'])-date.fromisoformat(plan['end'])).days,
                  price_source=costs['source'],calendar_source=plan['calendar']['source'],
                  warning='NZD excluding GST. Matched change includes only items with the same rate basis. '
                          'Missing or changed rates prevent a full cost comparison. Crew outputs, work zones, '
                          'calendar and added dependencies come from the saved programme. Review the method and scope.')
    if not archive:
        return result
    out = BytesIO()
    with ZipFile(out,'w',ZIP_DEFLATED) as package:
        package.writestr('comparison.json',encode(result))
        stream = StringIO()
        writer = csv.writer(stream)
        writer.writerow(['Code','Status','Baseline','Option','Unit','Baseline qty','Option qty','Baseline rate',
                         'Baseline NZD','Option NZD','Matched change NZD'])
        for row in prices['rows']:
            writer.writerow([csv_label(v) if isinstance(v,str) else v for v in row.values()])
        package.writestr('quantities.csv',stream.getvalue().encode('utf-8-sig'))
        for key,record in [('baseline',plan),('option',candidate)]:
            for filename in ('project.xml','activities.xer','programme.json'):
                body,_ = building_programme.export(record,filename)
                package.writestr(key+'/'+filename,body)
    return out.getvalue()
