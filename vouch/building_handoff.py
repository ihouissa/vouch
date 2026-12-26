"""Assemble one internal review copy from a saved model and its numbered studies."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from . import building_costs, building_files, building_loads, building_log, building_programme, building_review
from .civil_geometry import require
from .project import digest, encode
from .reports import report_files


def snapshot(folder,pack,rev):
    """Pin the record numbers together before reading any linked files."""
    with closing(building_log._log_db(folder,pack)) as db:
        db.execute('BEGIN')
        row = db.execute('SELECT summary,checksum FROM revisions WHERE rev=?',(rev,)).fetchone()
        require(row,'Unknown building revision')
        state = building_files._read(row)
        require(state['rev']==rev,'Check the model revision')
        versions = dict(db.execute('SELECT stream,max(seq) FROM building_log WHERE rev=? GROUP BY stream',(rev,)))
        plan = building_programme._load(db,pack,rev)
    data = dict(pack=pack['id'],rev=rev,model=state['model_hash'],estimate=versions.get('estimate',0),
                gravity=versions.get('gravity',0),review=versions.get('review',0),progress=versions.get('progress',0),
                programme=plan['version'] if plan else 0,finish=plan['end'] if plan else None)
    return dict(data,checksum=digest(data))


def package(folder,pack,rev,checksum):
    args = folder,pack,rev
    info = snapshot(*args)
    require(info['checksum']==checksum,'Saved records changed. Refresh the package before downloading.')
    files = {}
    with ZipFile(BytesIO(building_files.download(*args,'review.zip'))) as archive:
        for name in archive.namelist():
            files['model/'+name] = archive.read(name)
    state = building_files.download(*args,'state')
    require(encode(state).encode()==files['model/revision.json'],
            'The archive and the selected revision differ')
    review = building_review.review(*args,through=info['review'] or None)
    require(len(review['history'])==info['review'],'Review changed. Refresh the package.')
    outstanding = review['pending'] if review['history'] else [q['ref'] for q in review['inherited']]
    info.update(status=review['status'],outstanding=outstanding)
    files['review/record.json'] = encode(review).encode()
    if review['history']:
        files['review/record.pdf'] = building_review.files(review)['report.pdf']
    sections = [(f"Building R{rev} / {review['status']}",[
        pack['title'],review['warning'],f"Open review items: {len(outstanding)}. See review/record.json for details.",
        'Model files include plans, IFC, GLB, measurements and the original unpriced quantities.',
        'Use only one full workbook. Product allocations and progress are breakdowns of that same work.'])]
    if outstanding:
        items = {e['seq']:e for e in review['history']}
        items.update({e['ref']:e for e in review['inherited']})
        sections.append(('Questions to resolve',[
            f"#{key} / {items[key]['part'] or 'Whole model'} / {items[key]['source']}" for key in outstanding]))
    if 'impact' in state:
        impact = state['impact']
        lines = []
        if impact['estimate']:
            change = impact['prices']['change']
            description = f"NZD {change:+,.2f} excluding GST" if change is not None else 'Incomplete prices'
            lines.append(f"From E{impact['estimate']} / {description}")
        if impact['programme']:
            lines.append(f"From P{impact['programme']} / Finish {impact['before']} to {impact['finish']}")
        lines.append('At the time the revision was saved. Later rate and programme updates appear separately.')
        sections.append((f"Design change from R{rev-1}",lines))
    estimate = None
    if info['estimate']:
        estimate = building_costs.records(*args,version=info['estimate'])
        costs = estimate['estimate']
        info.update(subtotal=costs['subtotal'],unpriced=costs['missing'])
        sections.append((f"Estimate E{info['estimate']}",[
            estimate['source'],costs['warning'],f"Priced subtotal NZD {costs['subtotal']:,.2f} excluding GST",
            'Unpriced lines: '+(', '.join(costs['missing']) or 'None')]))
        files['estimate/priced.xlsx'] = building_costs.workbook(files['model/quantities.xlsx'],estimate)
        files['estimate/products.csv'] = building_costs.trace(estimate)
        files['estimate/survey.pdf'] = building_costs.survey(estimate)
        files['estimate/estimate.json'] = encode(estimate).encode()
    else:
        sections.append(('Quantities',['No estimate saved. Use model/quantities.xlsx for unpriced quantities.']))
    if info['gravity']:
        gravity = building_loads.records(*args,version=info['gravity'])
        sections.append((f"Gravity study G{info['gravity']}",[gravity['source'],gravity['report']['warning']]))
        files['gravity/products.csv'] = building_loads.spreadsheet(gravity)
        files['gravity/study.pdf'] = building_loads.documents(gravity)['report.pdf']
    if info['programme']:
        plan = building_programme.current(*args,info['programme'])
        for name in ('activities.csv','programme.json','project.xml','activities.xer'):
            files['programme/'+name] = building_programme.export(plan,name)[0]
        sections.append((f"Programme P{info['programme']} / {plan['start']} to {plan['end']}",[
            plan['calendar']['source'],plan['warning'],
            'Check dates and links after import. XER omits calendar exceptions and crew calendars.']))
        if info['progress']:
            progress = building_log.progress(*args,info['programme'],plan['end'],through=info['progress'])
            sections.append(('Site records',[
                f"Through record {info['progress']}. Status at the planned finish {plan['end']}.",progress['warning']]))
            files['progress/products.csv'] = building_log.progress_csv(progress)
            if estimate:
                values = building_costs.progress_value(estimate,progress)
                files['progress/values.csv'] = building_costs.progress_csv(values)
                files['progress/values.json'] = encode(values).encode()
        tasks = sorted(plan['tasks'],key=lambda t:(t['start'],t['end'],t['id']))
        sections.append(('Construction sequence',[
            f"{t['start']} to {t['end']} / {t['id']} / {t['level']} / {t['title']} / {t['crew']} / "
            f"{t['duration']} shift"+('s' if t['duration']!=1 else '')+(' / critical' if t['critical'] else '')
            for t in tasks]))
    else:
        sections.append(('Construction sequence',['No programme saved for this revision.']))
    sections.append(('File references',['Pack '+info['pack'],'Model '+info['model'],
                     'See manifest.json for the saved record numbers and file checksums.']))
    for name,body in report_files(sections,title='Building review - DRAFT').items():
        files[name] = body
    info['files'] = {name:sha256(body).hexdigest() for name,body in files.items()}
    out = BytesIO()
    with ZipFile(out,'w',ZIP_DEFLATED) as archive:
        archive.writestr('manifest.json',encode(info))
        for name,body in files.items():
            archive.writestr(name,body)
    return out.getvalue()
