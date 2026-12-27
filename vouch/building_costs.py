"""Measured quantities, explicit NZD rates and traceable allocations to archived products."""
import csv
from decimal import Decimal
from io import BytesIO, StringIO
from math import fsum

from openpyxl import load_workbook

from ._ifc_civil import csv_label
from ._stock_common import _keys
from .building_files import download
from .building_log import _events
from .building_programme import _study
from .civil_geometry import count, label, number, require
from .quantities import product_lines, SHEET, COLUMNS
from .price_check import totals
from .project import digest
from .reports import report_files
from .schedule_review import read_rows

WARNING = ('NZD excluding GST. Review quantities, rates and omitted work. Blank rates are unpriced. '
           'Product amounts allocate each rounded line by quantity. Do not add them again.')


def _allocate(parts,total):
    """Largest remainders. Tie-break by stable product ID, independent of mesh traversal."""
    weights = [Decimal(str(p['quantity'])) for p in parts]
    cents = int(Decimal(str(total))*100)
    quantity = sum(weights)
    raw = [cents*w/quantity for w in weights]
    values = list(map(int,raw))
    rank = sorted(range(len(parts)),key=lambda i:(values[i]-raw[i],parts[i]['id']))
    for i in rank[:cents-sum(values)]:
        values[i] += 1
    require(sum(values)==cents,'Product cost allocation mismatch')
    for p,value in zip(parts,values):
        p['amount'] = value/100


def _lines(folder,pack,rev):
    return product_rows(_study(folder,pack,rev),download(folder,pack,rev,'quantities.xlsx'))


def product_rows(study,workbook):
    groups = {}
    for uid,p in product_lines(study).items():
        groups.setdefault(p['code'],[]).append(dict(id=uid,quantity=p['quantity'],sources=p['sources']))
    rows = []
    for code,(_,name,qty,unit,*_) in read_rows(workbook).items():
        if qty is None:
            continue
        parts = groups.pop(code,[])
        require(parts and abs(fsum(p['quantity'] for p in parts)-qty)<=.00000051,
                'Check the model quantities against '+code)
        rows.append(dict(code=code,name=name,quantity=qty,unit=unit,parts=parts))
    require(not groups,'Unassigned model quantities')
    return rows


def _price(state,lines,data):
    _keys(data,'seq','author','source','model','rates','checksum')
    require(state['model_hash']==data['model'],'Reload this building revision')
    label(data['author'],'Estimator',80)
    label(data['source'],'Rate source',500)
    rates = data['rates']
    _keys(rates,*(r['code'] for r in lines))
    items = []
    for row in lines:
        code = row['code']
        value = rates[code]
        if value is not None:
            number(value,code+' rate',0,1e9)
            require(round(value,6)==value,'Enter rates with at most six decimal places')
        row['rate'] = value
        items.append(dict(id=code,qty=row['quantity'],rate=value))
    result = totals(dict(sections=[dict(lines=items)]),{})
    require(not result['missing'],'Check missing model quantities before pricing')
    require(len(result['unpriced'])<len(lines),'Enter at least one rate')
    require(result['together']<=Decimal('999999999999.99'),'Reduce the estimate to 12 digits before cents')
    for row,price in zip(lines,result['rows'],strict=True):
        row['amount'] = None if price['lack'] else float(price['sell'])
        if row['amount'] is not None:
            _allocate(row['parts'],row['amount'])
    summary = dict(rows=lines,subtotal=float(result['together']),missing=result['unpriced'],warning=WARNING)
    inputs = {k:v for k,v in data.items() if k!='checksum'}
    return dict(summary,checksum=digest([inputs,summary]))


def records(folder,pack,rev,data=None,version=None):
    def validate(state,history,job):
        require(len(history)<30,'Keep up to 30 estimates per revision')
        result = _price(state,_lines(folder,pack,rev),job)
        require(result['checksum']==job.get('checksum'),'Preview this estimate again')
        return dict(estimate=result)
    preview = data is not None and data.get('checksum') is None
    state,_,history = _events(folder,pack,rev,'estimate',None if preview else data,validate)
    if version is not None:
        return history[count(version,'Estimate',1,len(history))-1]
    result = dict(model=state['model_hash'],warning=WARNING,versions=[
        dict(seq=e['seq'],author=e['author'],source=e['source'],created=e['created'],
             subtotal=e['estimate']['subtotal'],missing=len(e['estimate']['missing'])) for e in history])
    if preview:
        require(count(data.get('seq'),'Estimate number',0,30)==len(history),'Reload the saved estimates')
        result['preview'] = _price(state,_lines(folder,pack,rev),data)
    elif history:
        result['latest'] = history[-1]['estimate']
    else:
        result['lines'] = _lines(folder,pack,rev)
    return result


def workbook(original,event):
    book = load_workbook(BytesIO(original))
    book.active.title = SHEET
    for cell,title in zip(book.active[1],COLUMNS):
        cell.value = title
    entries = {r['code']:r for r in event['estimate']['rows']}
    for cells in book.active.iter_rows(min_row=3):
        row = entries.pop(cells[0].value)
        cells[4].value,cells[5].value = row['rate'],row['amount']
        cells[5].number_format = '#,##0.00'
        cells[6].value += f" · Estimate E{event['seq']} NZD excl GST · {event['source']}"
    require(not entries,'Incomplete estimate export')
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def trace(event):
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(['Pack','Revision','Estimate','Model','Estimator','Rate source','Code','Description',
                     'Product','Model quantity','Unit','Rate NZD','Allocated NZD','Measurement references','Scope'])
    for row in event['estimate']['rows']:
        for p in row['parts']:
            writer.writerow([event['pack'],event['rev'],event['seq'],event['model'],csv_label(event['author']),
                             csv_label(event['source']),row['code'],csv_label(row['name']),p['id'],p['quantity'],
                             row['unit'],row['rate'],p.get('amount'),', '.join(p['sources']),event['estimate']['warning']])
    return out.getvalue().encode('utf-8-sig')


def survey(event):
    report = event['estimate']
    sections = [(f"Building R{event['rev']} / estimate E{event['seq']}",[
        report['warning'],event['created']+' / '+event['author'],event['source'],
        f"Priced subtotal NZD {report['subtotal']:,.2f}",
        'Unpriced lines '+(', '.join(report['missing']) or 'none'),'Model '+event['model']])]
    for row in report['rows']:
        price = (f"NZD {row['rate']} per {row['unit']} / NZD {row['amount']:,.2f}"
                 if row['rate'] is not None else 'Unpriced')
        lines = [row['name'],f"{row['quantity']} {row['unit']} / {price}"]
        for p in row['parts']:
            allocated = f"NZD {p['amount']:,.2f}" if 'amount' in p else 'Unpriced'
            lines.append(f"{p['id']} / {p['quantity']:.6f} {row['unit']} / {allocated} / "+
                         ', '.join(k.split(':')[-1] for k in p['sources']))
        sections.append((row['code']+' / '+str(len(row['parts']))+' products',lines))
    return report_files(sections,title='Quantity survey - DRAFT')['report.pdf']


def progress_value(event,report):
    """Join a fixed estimate to a dated progress snapshot by product, including split crews."""
    require((event['pack'],event['rev'])==(report['pack'],report['rev']),'Select matching model revisions')
    prices = {p['id']:(r,p) for r in event['estimate']['rows'] for p in r['parts']}
    results,products = [],[]
    def summary(items):
        def money(scope):
            return float(sum(Decimal(str(p['amount'])) for p in items if p['amount'] is not None and scope(p)))
        return dict(priced=money(lambda p:True),planned=money(lambda p:p['due']),
                    reported=money(lambda p:p['reported']),unreported=money(lambda p:not p['reported']),
                    overdue=money(lambda p:p['due'] and not p['reported']),
                    unpriced=sum(p['amount'] is None for p in items))
    for task in report['rows']:
        group = []
        for part in task['parts']:
            pair = prices.pop(part['id'],None)
            require(pair and pair[1]['quantity']==part['quantity'],'Check progress quantities against the estimate')
            line,cost = pair
            group.append(dict(id=part['id'],code=line['code'],amount=cost.get('amount'),task=task['id'],
                              due=task['due'],planned=task['end'],reported=part['reported'],
                              completed=part['completed'],record=part['record']))
        products.extend(group)
        results.append(dict(id=task['id'],title=task['title'],count=len(group),**summary(group)))
    totals = summary(products)
    require(not prices and totals['priced']==event['estimate']['subtotal'],'Estimate does not reconcile')
    return dict(pack=event['pack'],rev=event['rev'],programme=report['version'],day=report['as_of'],
                estimate=event['seq'],through=len(report['history']),source=event['source'],
                totals=totals,rows=results,products=products,
                warning='NZD excluding GST. Uses the saved estimate and whole products. Planned value counts '
                        'products at activity finish. Unpriced products are excluded from money totals. '
                        'No actual expenditure, claim or payment is implied.')


def progress_csv(costs):
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(['Pack','Revision','Programme','Estimate','As of','Through record','Source of rates',
                     'Activity','Code','Product','Planned finish','Reported finish','Record','Due','Reported',
                     'Allocated NZD','Planned NZD','Reported NZD','Unreported NZD','Scope'])
    for p in costs['products']:
        value = p['amount']
        def included(test):
            return value if test or value is None else 0
        writer.writerow([costs['pack'],costs['rev'],costs['programme'],costs['estimate'],costs['day'],
                         costs['through'],csv_label(costs['source']),p['task'],p['code'],p['id'],p['planned'],
                         p['completed'],p['record'],p['due'],p['reported'],value,included(p['due']),
                         included(p['reported']),included(not p['reported']),costs['warning']])
    return out.getvalue().encode('utf-8-sig')
