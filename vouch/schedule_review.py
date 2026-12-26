"""Rebase estimator-owned numeric rates onto a reviewed revision of a Vouch SoQ."""
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from math import isclose, isfinite
import re
from zipfile import ZipFile

from openpyxl import load_workbook

from .intake import Review
from .quantities import schedule, CODES, COLUMNS, SHEET


def read_rows(data):
    """Accept plain value sheets only. Never copy a foreign workbook container."""
    if len(data)>2_000_000:
        raise Review('Use an Excel file up to 2 MB')
    try:
        with ZipFile(BytesIO(data)) as archive:
            items=archive.infolist()
            if len(items)>128 or sum(f.file_size for f in items)>12_000_000:
                raise Review('The workbook is too large')
            for item in items:
                if not item.filename.endswith(('.xml','.rels')):
                    raise Review('Use a plain XLSX schedule without embedded files')
                raw=archive.read(item).replace(b'\0',b'').upper()
                if b'<!ENTITY' in raw or b'<!DOCTYPE' in raw or b'TARGETMODE="EXTERNAL"' in raw:
                    raise Review('Remove external links and embedded content')
        book=load_workbook(BytesIO(data),read_only=True,keep_links=False)
        # Read previous archived workbooks as values. All new output is native.
        legacy = book.sheetnames==['Perfect SoQ']
        if not legacy and book.sheetnames!=[SHEET]:
            raise Review('Use the original single quantity sheet')
        sheet=book.active
        sheet.reset_dimensions()
        rows={}
        for idx,row in enumerate(sheet.iter_rows(),1):
            if idx>2000 or len(row)>7:
                raise Review('Expected seven columns and up to 2,000 rows')
            if any(c.data_type in ('f','e') for c in row):
                raise Review(f'Row {idx} contains a formula or Excel error. Paste values first.')
            values=[c.value for c in row]+[None]*(7-len(row))
            if idx==1:
                expected = ['Code','Description','Qty','Unit','Rate','Amount','Notes'] if legacy else COLUMNS
                if values!=expected:
                    raise Review('Keep the original seven column headings')
                continue
            if all(v is None for v in values):
                continue
            code,label,qty,unit,rate,total,note=values
            if not isinstance(code,str) or not re.fullmatch(r'[A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*',code):
                raise Review(f'Row {idx} needs a text code. Retain the dotted numbering.')
            if code in rows or not isinstance(label,str) or not label.strip():
                raise Review(f'Duplicate code or missing description on row {idx}')
            if note is not None and not isinstance(note,str):
                raise Review(f'Use plain text notes on row {idx}')
            # Solid takeoffs use fixed decimal text below one microunit.
            fixed = (isinstance(qty,str) and re.fullmatch(r'0\.000000\d{0,2}[1-9]',qty)
                     and code.startswith(('B.','R.','F.','E.')))
            for v in (None if fixed else qty,rate,total):
                if v is not None and (type(v) not in (float,int) or not isfinite(v) or not 0<=v<=1e14):
                    raise Review(f'Invalid numeric value on row {idx}')
            if qty is None:
                if any(v is not None for v in (unit,rate,total)):
                    raise Review(f'Incomplete heading or item on row {idx}')
            elif not isinstance(unit,str) or not unit.strip():
                raise Review(f'Provide a unit on row {idx}')
            rows[code]=values
        book.close()
        return rows
    except Review:
        raise
    except Exception as exc:
        raise Review('Unable to read the XLSX schedule') from exc


def amount(qty,rate):
    if rate is None:
        return None
    return float((Decimal(str(qty))*Decimal(str(rate))).quantize(Decimal('.01'),rounding=ROUND_HALF_UP))


def reconcile_schedule(project, rev, data):
    """Read one source revision, protect human work, return a new values-only workbook."""
    current=project.read(rev)
    rows=read_rows(data)
    generated=set(CODES.values())
    markers={code:re.match(r'^(?:Vouch|Proven) (\S+) R(\d+) · Review only · ', row[6] or '')
             for code,row in rows.items() if code in generated}
    if not markers or not all(markers.values()):
        raise Review('Keep Vouch reference notes on all measured lines')
    origins={m.groups() for m in markers.values()}
    if len(origins)!=1:
        raise Review('This workbook mixes projects or revisions')
    uid,source=origins.pop()
    if uid!=current['project_id'] or len(source)>9 or int(source)>rev:
        raise Review('The source workbook must belong to this study and cannot be newer')
    prior=project.read(int(source))
    old=read_rows(schedule(prior))
    # Prior exports carry the previous application name. Only normalise the
    # generated prefix. Every source reference and quantity must still match.
    for code in markers:
        if rows[code][6].startswith('Proven '):
            rows[code][6]='Vouch '+rows[code][6][7:]
    target=schedule(current)
    return _rebase(rows,old,target,source,rev,generated)


def _rebase(rows,old,target,source,rev,generated,*,building=False,reset=None):
    fresh=read_rows(target)
    reset=reset or set()
    if old.keys()-rows.keys():
        raise Review('Source schedule is missing codes '+', '.join(sorted(old.keys()-rows.keys())))
    if (fresh.keys()-old.keys())&rows.keys():
        raise Review('A new model code overlaps an estimator row. Renumber that row first.')
    for code,row in rows.items():
        if code not in old and (code in generated or (row[6] or '').startswith(('Vouch ','Proven '))):
            raise Review(f'Unexpected measured line {code}')
        if '.' in code:
            parent=rows.get('L' if building and code in generated else code.rsplit('.',1)[0])
            if parent is None or parent[2] is not None:
                raise Review(f'Missing heading for {code}')
    changes=[]
    manual=[]
    for code,row in rows.items():
        if code not in old:
            manual.append(code)
            continue
        expected=old[code]
        if row[1]!=expected[1] or row[3]!=expected[3]:
            raise Review(f'{code} has a different description or unit')
        if expected[2] is None:
            if row[2] is not None:
                raise Review(f'Keep {code} as a heading')
            continue
        if row[2] is None or not isclose(row[2],expected[2],rel_tol=1e-12,abs_tol=1e-9):
            raise Review(f'{code} quantity was edited outside Vouch. Review the difference first.')
        if not row[6].startswith(expected[6]):
            raise Review(f'{code} source note does not match its revision')
        prior_amount=amount(row[2],row[4])
        if row[5] is not None and (prior_amount is None or abs(prior_amount-row[5])>.005):
            raise Review(f'{code} has an amount that does not match its quantity and rate')
        new=fresh.get(code)
        if new:
            new[4]=None if code in reset else row[4]
            new[5]=amount(new[2],new[4])
            new[6]+=row[6][len(expected[6]):]
            if len(new[6])>32767:
                raise Review(f'Notes are too long for {code}')
        status='removed' if not new else 'unchanged' if new[2]==expected[2] else 'changed'
        if new and code in reset:
            status='reprice'
        changes.append(dict(code=code,label=row[1],unit=row[3],before=row[2],after=new[2] if new else None,
                            rate=row[4],oldAmount=prior_amount,newAmount=new[5] if new else None,status=status))
    for code,row in fresh.items():
        if code not in old and row[2] is not None:
            changes.append(dict(code=code,label=row[1],unit=row[3],before=None,after=row[2],
                                rate=None,oldAmount=None,newAmount=None,status='added'))
    if building:
        for change in changes:
            if change['code'] in fresh:
                change['newLabel']=fresh[change['code']][1]
    # Keep human entries under the correct heading even if the last model item was removed.
    output={}
    for code,row in rows.items():
        if code in manual or row[2] is None:
            output[code]=row
        elif code in fresh:
            output[code]=fresh[code]
    for code,row in fresh.items():
        if code in output:
            continue
        if '.' not in code:
            output[code]=row
            continue
        parent=code.split('.')[0]
        order=list(output)
        index=max(i for i,k in enumerate(order) if k==parent or k.startswith(parent+'.'))
        order.insert(index+1,code)
        output={k:(row if k==code else output[k]) for k in order}
    book=load_workbook(BytesIO(target))
    sheet=book.active
    sheet.title=SHEET
    for cell,title in zip(sheet[1],COLUMNS):
        cell.value=title
    sheet.delete_rows(2,sheet.max_row-1)
    for row in output.values():
        sheet.append(row)
        for c in sheet[sheet.max_row]:
            if isinstance(c.value,str):
                c.data_type='s'
        if row[2] is not None:
            sheet.cell(sheet.max_row,3).number_format='#,##0.000'
            sheet.cell(sheet.max_row,6).number_format='#,##0.00'
    stream=BytesIO()
    book.save(stream)
    return dict(source=int(source),revision=rev,changes=changes,manual=manual),stream.getvalue()


def _building_rates(state):
    """Stable codes identify quantity rows. Compare price-sensitive specifications separately."""
    basis={}
    for f,row in zip(state['floors'],state['rows']):
        prefix=f"L.{f['id']}."
        base=(f['outline'],f['name'])
        basis[prefix+'1']=(*base,f['material'])
        for flight in row.get('flights',[]):
            code = ('10.' if flight['kind']=='stair' else '11.')+flight['mark']
            basis[prefix+code]=(*base,flight)
        if w:=f['walls']:
            basis[prefix+'2']=(*base,w['material'],w['width'])
            for code,kind in [('3','door'),('4','window')]:
                sizes=[(o['width'],o['height']) for o in w['openings'] if o['kind']==kind]
                if sizes:
                    # A rate for mixed sizes can depend on the quantities of each size.
                    mix=sorted(sizes) if len(set(sizes))>1 else sizes[:1]
                    basis[prefix+code]=(*base,w['width'],mix)
        for room in f['rooms']:
            if p:=room.get('partition'):
                mark=room['area'].split(':')[-1]
                basis[prefix+'7.'+mark]=(*base,room['area'],p['material'],p['width'])
                for code,kind in [('8','door'),('9','window')]:
                    sizes=sorted((o['width'],o['height']) for o in p['openings'] if o['kind']==kind)
                    if sizes:
                        basis[prefix+code+'.'+mark]=(*base,room['area'],p['width'],sizes)
        for code,kind in [('5','roof'),('6','ceiling')]:
            if layer:=f.get(kind):
                basis[prefix+code]=(*base,layer['material'],layer['thickness'])
    return basis


def reconcile_building(data,rev,load):
    """Use archived generated sheets as the source of truth, including the receipt hash in each note."""
    rows=read_rows(data)
    reserved={k for k in rows if k.startswith('L.')}
    origins=set()
    for code in reserved:
        marker=re.match(r'^Review only · R([1-9][0-9]{0,6}) · ',rows[code][6] or '')
        if not marker or not re.fullmatch(r'L\.[1-9][0-9]{0,5}\.(?:[1-6]|(?:[7-9]|1[01])\.M[1-9][0-9]?)',code):
            raise Review('Keep building codes and original reference notes. Use another heading for manual rows.')
        origins.add(int(marker[1]))
    if len(origins)!=1 or not reserved or max(origins)>rev:
        raise Review('Use one building revision no newer than the current model')
    source=origins.pop()
    old=read_rows(load(source,'quantities.xlsx'))
    target=load(rev,'quantities.xlsx')
    previous=_building_rates(load(source,'state'))
    current=_building_rates(load(rev,'state'))
    reset={key for key in previous.keys() & current.keys() if previous[key]!=current[key]}
    return _rebase(rows,old,target,source,rev,reserved,building=True,reset=reset)
