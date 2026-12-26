"""Measured quantities and stable product codes for local estimates and revisions."""
from hashlib import sha256
from io import BytesIO
from math import isfinite

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .estimate import estimate
from .intake import Review, cited_sheets, chosen_mark

SHEET = 'Quantities'
COLUMNS = ['Item','Description','Quantity','Unit','Unit rate','Amount','Evidence']

# Keep codes stable when a partial model omits a trade or item.
CODES = {
    'pads_m3': '1.1', 'slab_edge_form_m2': '2.1', 'slab_m3': '3.1',
    'frame_kg': '4.1', 'plates_kg': '4.2', 'bolts_each': '4.3',
    'roof_m2': '5.1', 'wall_m2': '5.2',
}


def _new_book():
    book = Workbook()
    sheet = book.active
    sheet.title = SHEET
    sheet.append(COLUMNS)
    sheet.freeze_panes = 'C2'
    for i, width in enumerate([12, 32, 18, 10, 14, 16, 76], 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='17201D')
    return book


def _heading(sheet, code, title):
    sheet.append([code, title.upper()])
    for cell in sheet[sheet.max_row]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill('solid', fgColor='EDF1EF')


def _save(book):
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def schedule(state):
    if not state['model']:
        raise Review('Resolve source issues before exporting quantities')
    book = _new_book()
    sheet = book.active
    groups = set()
    for item in estimate(state['model'])['rows']:
        code = CODES[item['metric']]
        group = code.split('.')[0]
        if group not in groups:
            groups.add(group)
            _heading(sheet, group, item['trade'])
        fields = {k for part in item['parts'] for k in part['sources']}
        sheets = cited_sheets(state['intake'], fields)
        note = f"Vouch {state['project_id']} R{state['rev']} · Review only · {', '.join(sheets)}"
        if state.get('tender_pack'):
            origin=state['tender_pack']
            note+=f" · Original pack {origin['id'][:12]} · Check excluded files and differing values separately"
        edits = sorted(fields.intersection(state['edits']))
        for key in sorted(fields.intersection(state['intake']['decisions'])):
            mark = chosen_mark(state['intake'], key)
            note += f" · Selected {key} from {mark['sheet']} rev {mark['revision']}"
        for field in sorted(fields.intersection(state.get('citations',{}))):
            source=state['citations'][field]
            note+=f" · {field} from {source['name']} / {source['location']} · {source['reason']}"
        if edits:
            note += ' · Edited ' + ', '.join(edits)
        sheet.append([code, item['label'], item['quantity'],
                      'ea' if item['unit'] == 'each' else item['unit'], None, None, note])
        sheet.cell(sheet.max_row, 3).number_format = '#,##0.000'
    return _save(book)


def study_schedule(record, selected=None):
    # Receive IDs only. The caller retrieves the verified study and never accepts browser quantities.
    book = _new_book()
    sheet = book.active
    sheet.column_dimensions['A'].width = 21
    sheet.column_dimensions['B'].width = 48
    ref = f"Vouch {record['project']} R{record['rev']} · Review only · Study {record['id']}"
    if record['kind'] == 'earthworks' and selected is None:
        _heading(sheet, 'E', 'Formation earthworks')
        for code, label, key in [('E.1','Cut to formation','cut_m3'), ('E.2','Fill to formation','fill_m3')]:
            note = (f"{ref} · {record['source']} · Local formation {record['level']:.6g} m"
                    " · In place, excludes batters, swell, shrinkage and pad excavations")
            sheet.append([code,label,record['values'][key],'m3',None,None,note])
    elif record['kind'] in ('rebar','formwork') and selected is None:
        if not record['can_export']:
            raise Review('Resolve detailing or stock issues before taking off quantities')
        host=record['host_id']
        note=f"{ref} · Host {host} · {record['source']}"
        if record['kind']=='rebar':
            _heading(sheet,'R','Straight reinforcement')
            for index,(key,row) in enumerate(sorted(record['schedule'].items()),1):
                label=f"{host} · {key} · {row['material']} · {row['diameter_m']*1000:g} mm"
                sheet.append([f'R.{index}',label,row['mass_kg'],'kg',None,None,
                              note+f" · {row['bar_count']} straight bars, excludes laps and waste"])
        else:
            _heading(sheet,'F','Formwork contact area')
            if host=='slab':
                note+=' · Reconcile with slab edge forms in the main bill. Do not count twice.'
            for row in record['faces']:
                code=1+('x-','x+','y-','y+','z-','z+').index(row['face'])
                sheet.append([f'F.{code}',f"{host} · Face {row['face']}",row['contact_m2'],'m2',None,None,note])
    elif record['kind'] == 'ifc' and record['inputs']['mode'] in ('inspect','compare'):
        if (not isinstance(selected,list) or not 1 <= len(selected) <= 1998 or
                not all(isinstance(k,str) for k in selected) or len(set(selected)) != len(selected)):
            raise Review('Select 1 to 1,998 distinct IFC products')
        products = {e['id']: e for e in record['elements'] if e['type']!='space'}
        if set(selected)-products.keys():
            raise Review('Select physical products from the checked IFC version')
        _heading(sheet, 'B', 'IFC product volumes')
        codes = set()
        for key in sorted(selected):
            item = products[key]
            guid = item['ifc_guid']
            # Keep the same dotted code across file revisions, insertions and reordering.
            code = 'B.' + str(int.from_bytes(sha256(guid.encode()).digest()[:6], 'big'))
            if code in codes:
                raise Review('IFC quantity codes collide. Split the selection.')
            codes.add(code)
            volume = item.get('body_volume_m3')
            if type(volume) not in (float,int) or not isfinite(volume) or volume <= 0:
                raise Review('Missing solid volume for '+key)
            name = item.get('ifc_name') or key
            material = item.get('material') or 'Material unspecified'
            label = f"IFC {item['type']} · {name} · {material}"
            note = (f"{ref} · File {record['inputs']['source']['sha256']} · GlobalId {guid}"
                    " · Individual solid volume, overlaps not deducted")
            sheet.append([code, label, volume, 'm3', None, None, note])
    else:
        raise Review('Select a supported quantity study')
    for row in sheet.iter_rows(min_row=3):
        # Suppress floating-point noise without turning small physical products into zero.
        cell = row[2]
        value = round(cell.value, 9)
        if value == 0 and cell.value > 0:
            raise Review('Quantity below the workbook resolution of 0.000000001')
        cell.value = f'{value:.9f}'.rstrip('0') if 0 < value < 1e-6 else value
        cell.number_format = '#,##0.000000###'
    return _save(book)


def paper_schedule(study,name):
    """One unpriced line per calibrated PDF markup. Keep source measurements separate."""
    book=_new_book()
    sheet=book.active
    _heading(sheet,'M','PDF takeoff')
    for index,mark in enumerate(study['marks'],1):
        unit='m2' if mark['kind']=='area' else 'm'
        value=round(mark['value'],6)
        if value<=0:
            raise Review('Quantity too small for six decimal places')
        note=(f"Review only · {name} · {study['source_sha256']} · Page {mark['page']} · "
              f"1:{mark['scale']:g} · {mark['source']} · Separate takeoff. Check overlap with the model.")
        sheet.append([f'M.{index}',f"PDF · {mark['subject']}",value,unit,None,None,note])
    return _save(book)


def building_schedule(study, rev):
    """One net material quantity per floor and trade. Keep room areas out of slab quantities."""
    book = _new_book()
    sheet = book.active
    _heading(sheet,'L','Measured building')
    for spec,row in zip(study['floors'],study['rows']):
        src = study['measurements'][spec['outline']]
        prefix = f"L.{spec['id']}."
        note = (f"Review only · R{rev} · {row['id']} · {src['file_name']} · Page {src['page']} · "
                f"1:{src['scale']:g} · {spec['outline']} · Top {spec['top']:g} m · "
                "Check entered dimensions and any overlap with other takeoffs.")
        def append(code, description, qty, unit, extra):
            value = round(qty,6)
            if value<=0:
                raise Review('Building quantity too small for six decimal places')
            sheet.append([prefix+code, f"{row['id']} {row['name']} · {description}",value,unit,None,None,note+extra])
        append('1',spec['material']+' slab',row['volume'],'m3',
               f" Gross {row['gross']:.6f} m2 less {row['void']:.6f} m2 at {spec['thickness']:g} mm. "
               "Cut marks "+(', '.join(k.split(':')[-1] for k in spec['holes']) or 'none'))
        if walls:=spec['walls']:
            append('2',walls['material']+' walls',row['wall_area'],'m2',
                   f" Net single face. Height {walls['height']:g} m, thickness {walls['width']:g} mm.")
            for code,kind in [('3','doors'),('4','windows')]:
                external = row[kind]-sum(p[kind] for p in row.get('partitions',[]))
                if external:
                    append(code,kind,external,'ea',' Indicative fills. See opening schedule for sizes.')
        for code,kind in [('5','roof'),('6','ceiling')]:
            if layer:=spec.get(kind):
                basis = ('Full floor outline, no eaves or openings.' if kind=='roof' else
                         'Selected rooms only. Marks '+', '.join(r['area'].split(':')[-1] for r in spec['rooms']))
                append(code,layer['material']+' '+kind,row[kind],'m2',
                       f" {layer['thickness']:g} mm. {basis}")
        for flight in row.get('flights',[]):
            code = ('10.' if flight['kind']=='stair' else '11.')+flight['mark']
            append(code,flight['material']+' solid '+flight['kind']+' '+flight['mark'],flight['volume'],'m3',
                   f" From {flight['lower']}. Rise {flight['rise']:g} m, run {flight['run']:g} m, "
                   f"width {flight['width']:g} m. Solid to base. No rails or landings.")
        for p in row.get('partitions',[]):
            mark=p['mark']
            ref=f" Room mark {mark}. Height {p['height']:g} m, width {p['width']:g} mm."
            append('7.'+mark,p['name']+' · '+p['material']+' partitions',p['area'],'m2',ref+' Net single face.')
            for code,kind in [('8','doors'),('9','windows')]:
                if p[kind]:
                    append(code+'.'+mark,p['name']+' · interior '+kind,p[kind],'ea',ref+' Indicative fills.')
    return _save(book)


def product_lines(study):
    """Assign each physical product to exactly one measured building workbook line."""
    by_id = {e['id']:e for e in study['model']['elements'] if e['type']!='space'}
    levels = {'L'+str(f['id']):f for f in study['floors']}
    flights = {uid:('10.' if f['kind']=='stair' else '11.')+f['mark']
               for r in study['rows'] for f in r.get('flights',[]) for uid in f['parts']}
    lines = {}
    for uid,product in by_id.items():
        zone,kind = product['storey'],product['type']
        level = levels[zone]
        prefix = f"L.{level['id']}."
        if kind in ('stair','ramp'):
            code = flights[uid]
        elif kind in ('wall','door','window') and product['sources']!=[level['outline']]:
            mark = study['measurements'][product['sources'][0]]['mark']
            code = {'wall':'7','door':'8','window':'9'}[kind]+'.'+mark
        else:
            code = {'slab':'1','wall':'2','door':'3','window':'4','roof':'5','ceiling':'6'}[kind]
        metric = kind+('_m3' if kind in ('slab','stair','ramp') else '_m2')
        qty = 1 if kind in ('window','door') else product['quantities'][metric]
        lines[uid] = dict(code=prefix+code,quantity=qty,sources=product['sources'])
    return lines


def progress_schedule(study,report,original,scope):
    """Split an archived quantity line at its original precision. Never include pricing."""
    from decimal import Decimal
    from math import fsum
    from .schedule_review import read_rows
    if scope not in ('reported','unreported') or (study['rev'],study['pack'])!=(report['rev'],report['pack']):
        raise Review('Check the selected model and progress scope')
    by_id = product_lines(study)
    groups = {}
    for row in report['rows']:
        for part in row['parts']:
            product = by_id.pop(part['id'],None)
            if not product or product['quantity']!=part['quantity']:
                raise Review('Unknown, duplicate or changed product in the progress report')
            groups.setdefault(product['code'],[]).append(part)
    baseline = read_rows(original)
    if by_id or set(groups)!={k for k,v in baseline.items() if v[2] is not None}:
        raise Review('Check the measured products against the original workbook')
    book = _new_book()
    sheet = book.active
    reported = scope=='reported'
    title = 'Reported complete' if reported else 'Without completion record'
    _heading(sheet,'L',title+' · '+report['as_of'])
    for code,(_,name,qty,unit,*_,note) in baseline.items():
        if qty is None:
            continue
        parts = groups[code]
        if abs(fsum(p['quantity'] for p in parts)-qty)>.00000051:
            raise Review('Progress total differs from original item '+code)
        included = [p for p in parts if p['reported']==reported]
        if not included:
            continue
        total = Decimal(str(qty))
        done = Decimal(str(round(fsum(p['quantity'] for p in parts if p['reported']),6)))
        if all(p['reported'] for p in parts):
            done = total
        value = done if reported else total-done
        if value<=0 or value>total:
            raise Review('Progress quantity outside workbook precision for '+code)
        detail = (f"Progress only · R{report['rev']} P{report['version']} · {report['as_of']} · "
                  f"Log {len(report['history'])} · {title} · {len(included)} of {len(parts)} parts · "
                  f"Full line {qty} {unit} · Do not add to full takeoff. No payment approval. "
                  f"See progress CSV for IDs. {note}")
        sheet.append([code,name,float(value),unit,None,None,detail])
    if sheet.max_row==2:
        raise Review('No products in this progress scope')
    return _save(book)
