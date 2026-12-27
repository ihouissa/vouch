"""Private browser studies over the existing local journal and export pipeline."""
import argparse
import base64
import gzip
import json
import re
import secrets
import subprocess
import traceback
from functools import lru_cache
from hashlib import sha256
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

from .drawings import drawing_files
from .estimate import estimate, unit_inputs
from .basis import basis
from .changes import EDITABLE
from .rates import rate_csv
from .intake import Review, run, chosen_mark
from .quantities import schedule, study_schedule
from .package import compare, export
from .programme import sequence
from .schedule_files import project_xml, xer
from .schedule_review import reconcile_schedule
from . import study_runs, bim_review, tender
from .project import Project, digest, encode
from tests.drawing_set import pack

ROOT = Path(__file__).resolve().parents[1]
STUDY = json.loads((ROOT / 'examples/study.json').read_text())
STATIC = ROOT / '.work/ui'
ASSETS = {'/': ('index.html', 'text/html; charset=utf-8'),
          '/app.js': ('app.js', 'text/javascript'),
          '/app.css': ('app.css', 'text/css'),
          **{f'/fonts/inter-{part}-wght-normal.woff2':
             (f'fonts/inter-{part}-wght-normal.woff2', 'font/woff2')
             for part in ('latin','latin-ext','greek','greek-ext','cyrillic','cyrillic-ext','vietnamese')},
          **{f'/fonts/ibm-plex-sans-arabic-arabic-{weight}-normal.{ext}':
             (f'fonts/ibm-plex-sans-arabic-arabic-{weight}-normal.{ext}', f'font/{ext}')
             for weight in (400,500,600) for ext in ('woff','woff2')},
          '/logos/vouch/apple-touch-icon.png': ('logos/vouch/apple-touch-icon.png', 'image/png'),
          **{f'/logos/vouch/{asset}.svg': (f'logos/vouch/{asset}.svg', 'image/svg+xml')
             for asset in ('symbol','symbol-dark','wordmark','wordmark-dark','favicon','app-icon','app-icon-dark')}}
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def present(state, previous):
    model = state['model']
    intake = state['intake']
    docs = [{k: v for k, v in d.items() if k not in ('marks', 'paths')} for d in intake['documents']]
    selected = {k: chosen_mark(intake,k) for k in intake['decisions']}
    common = dict(tender=state.get('tender_pack'),citations=state.get('citations',{}),
                  citable=sorted(EDITABLE.intersection(model['params'])) if model else [],
                  id=state['project_id'], rev=state['rev'], undo=state['parent'] is not None,
                  redo=bool(state['redo']), model=model, edits=state['edits'], documents=docs,
                  facts=intake['facts'], duplicates=len(intake['duplicates']), checksum=digest(state),
                  conflicts=intake['conflicts'], decisions=intake['decisions'], selected=selected,
                  action=state['action'], issues=intake['issues'], sheets={})
    if not model:
        # A choice between cited values can be made in the browser. Other intake
        # errors cannot be waived by a decision about a dimension.
        resolvable = {'Conflicting '+key for key in intake['conflicts']}
        if not intake['issues'] or set(intake['issues']) - resolvable:
            raise Review(' / '.join(intake['issues'][:12]) or 'No model')
        return common
    if len(model['elements']) > 4000:
        raise Review('Use a smaller study with up to 4,000 elements in the browser.')
    sheets = {name[:-4]: base64.b64encode(data).decode()
              for name, data in drawing_files(model, state['rev']).items() if name.endswith('.svg')}
    config=basis(state,STUDY)
    bill=estimate(model,config)
    inputs={row['metric']:{k:float(v) for k,v in unit_inputs(row['build_up']).items()}
            for row in bill['rows'] if 'build_up' in row}
    return {**common, 'sheets':sheets, 'bill':bill, 'priceInputs':inputs, 'customRates':bool(state.get('price_book')),
            'library':config['rates'], 'customProgramme':bool(state.get('programme')),
            'programme':sequence(model, config['programme']),
            'diff':compare(previous and previous['model'],model,config,basis(previous,STUDY))[0]}


def snapshot(project):
    state = project.read()
    prev = project.read(state['rev'] - 1) if state['rev'] else None
    return {**present(state, prev), 'history': project.history()}


def pdf_files(files):
    if not isinstance(files, list) or not 1 <= len(files) <= 20 or not all(isinstance(f, str) for f in files):
        raise Review('Select 1 to 20 PDF files')
    pdfs = [base64.b64decode(f, validate=True) for f in files]
    if sum(map(len,pdfs)) > 20_000_000:
        raise Review('Select up to 20 MB of PDFs')
    return pdfs


def change(project, data, save):
    rev, action, arg = data.get('rev'), data.get('action'), data.get('arg')
    if type(rev) is not int or action not in ('edit', 'undo', 'redo', 'restore', 'resolve', 'sheets', 'rates', 'programme', 'cite'):
        raise Review('Invalid operation')
    if action=='programme' and 'arg' not in data:
        raise Review('Choose programme settings or explicitly reset them')
    if action=='rates' and 'arg' not in data:
        raise Review('Choose a rate CSV or explicitly reset the current rates')
    if action=='sheets':
        if not isinstance(arg,dict):
            raise Review('Supply revised PDFs')
        arg = dict(files=pdf_files(arg.get('files')), edits=arg.get('edits'))
    if action=='resolve' and (not isinstance(arg,dict) or not all(
            isinstance(c,dict) and 'index' in c for c in arg.values())):
        raise Review('Choose an exact source for every decision')
    candidate = project.preview(rev, action, arg)
    preview = present(candidate, project.read(rev))
    if 'expected' in data and data['expected'] != preview['checksum']:
        raise Review('The option differs from the saved comparison. Recalculate the alternatives.')
    if not save:
        return preview
    if data.get('checksum') != preview['checksum']:
        raise Review('Preview this change again before saving.')
    project.apply(rev, data.get('token'), action, arg)
    return snapshot(project)


def download(project, rev, name):
    state = project.read(rev)
    if not state['model']:
        raise Review('Resolve conflicting drawings before export')
    if name in ('project.xml','activities.xer'):
        plan = sequence(state['model'],basis(state,STUDY)['programme'])
        if name == 'project.xml':
            return project_xml(plan), 'application/xml'
        return xer(plan), 'application/octet-stream'
    if name == 'rates.csv':
        return rate_csv(basis(state,STUDY)).encode(), 'text/csv; charset=utf-8'
    if name == 'soq.xlsx':
        return schedule(state), XLSX
    if name == 'drawings.pdf':
        return drawing_files(state['model'], rev)[name], 'application/pdf'
    if name == 'review.zip':
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'review'
            export(project, rev, path, STUDY)
            buffer = BytesIO()
            with ZipFile(buffer, 'w', ZIP_DEFLATED) as archive:
                for file in path.iterdir():
                    archive.write(file, file.name)
            return buffer.getvalue(), 'application/zip'
    raise Review('Unknown download')


def compressible(mime):
    return mime.startswith('text/') or mime in ('application/json', 'image/svg+xml')


@lru_cache(maxsize=64)
def asset(path, mime, modified, size):
    """Bytes, gzip bytes and tag of an interface file. A new build changes the key."""
    body = path.read_bytes()
    packed = gzip.compress(body, 6, mtime=0) if compressible(mime) else None
    # Weak, because the plain and the gzip bytes share it.
    return body, packed, f'W/"{sha256(body).hexdigest()[:32]}"'


class Handler(BaseHTTPRequestHandler):
    # Chrome ignores the ETag of an HTTP/1.0 reply. Each reply still closes its connection.
    protocol_version = 'HTTP/1.1'

    def accepts_gzip(self):
        for item in self.headers.get('Accept-Encoding', '').lower().split(','):
            name, _, weight = item.partition(';')
            if name.strip() == 'gzip':
                return not re.fullmatch(r'\s*q\s*=\s*0(?:\.0*)?\s*', weight)
        return False

    def reply_asset(self, name, mime):
        path = STATIC / name
        info = path.stat()
        body, packed, tag = asset(path, mime, info.st_mtime_ns, info.st_size)
        known = [t.strip() for t in self.headers.get('If-None-Match', '').split(',')]
        if tag in known:
            return self.reply(b'', mime, status=304, tag=tag)
        self.reply(body, mime, tag=tag, packed=packed)

    def reply(self, body, mime='application/json', status=200, filename=None, tag=None, packed=None):
        if mime == 'application/json':
            body = encode(body).encode()
            if len(body) > 1024 and self.accepts_gzip():
                packed = gzip.compress(body, 4)
        if packed is not None and self.accepts_gzip():
            body = packed
        else:
            packed = None
        self.send_response(status)
        self.send_header('Connection', 'close')
        if status != 304:
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
        if packed is not None:
            self.send_header('Content-Encoding', 'gzip')
        if compressible(mime):
            self.send_header('Vary', 'Accept-Encoding')
        # Project data is never kept. The browser keeps interface files, and asks if they changed.
        self.send_header('Cache-Control', 'no-cache' if tag else 'no-store')
        if tag:
            self.send_header('ETag', tag)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; "
                         "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'")
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        if getattr(self, 'chat_scope', None):
            self.send_header('X-Vouch-Workspace',self.chat_scope)
        if getattr(self, 'cookie', None):
            self.send_header('Set-Cookie', f'proven_{self.server.server_port}={self.cookie}; '
                             'Path=/; HttpOnly; SameSite=Strict; Max-Age=2592000')
        self.end_headers()
        self.wfile.write(body)

    def workspace(self):
        cookies = SimpleCookie(self.headers.get('Cookie', ''))
        session = cookies.get(f'proven_{self.server.server_port}')
        if session and re.fullmatch('[a-f0-9]{48}', session.value):
            folder = self.server.root / session.value
            if folder.is_dir():
                return folder
        if self.path != '/api/projects' or self.command != 'GET':
            raise Review('Reopen the workspace to start a session.')
        self.cookie = secrets.token_hex(24)
        folder = self.server.root / self.cookie
        folder.mkdir(mode=0o700)
        Project.create(folder / 'demo.sqlite', self.server.demo, 'demo')
        return folder

    def dispatch(self):
        if self.headers.get('Host') != '%s:%s' % self.server.server_address:
            return self.reply({'error': 'Unknown host'}, status=403)
        if self.command == 'GET' and self.path in ASSETS:
            name, mime = ASSETS[self.path]
            return self.reply_asset(name, mime)
        if self.command == 'POST':
            if (self.headers.get('Origin') != 'http://' + self.headers['Host'] or
                    self.headers.get_content_type() != 'application/json'):
                return self.reply({'error': 'Use the local workspace'}, status=403)
            size = int(self.headers.get('Content-Length', '0'))
            limit = 8192
            if self.path.endswith(('/projects','/packs','/takeoff','/audit','/save','/preview','/impact','/schedule',
                                   '/studies','/quantities','/option','/mass','/programme')):
                limit = 28_000_000
            elif self.path.endswith(('/cameras','/gravity','/estimate')):
                limit = 64_000
            if not 0 < size <= limit:
                raise Review('Request too large or empty')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise Review('Invalid input')
        folder = self.workspace()
        if self.path=='/api/packs/source-review' and self.command=='POST':
            from tests.drawing_set import SHEETS
            samples=[(sheet+'.pdf',pdf) for sheet,pdf in zip(SHEETS,self.server.demo,strict=True)]
            samples.append(('Pricing.csv',b'Item,Value,Unit\nSlab thickness,125,mm'))
            files=[dict(name=name,body=base64.b64encode(raw).decode()) for name,raw in samples]
            return self.reply(tender.create(folder,dict(title='Warehouse document review · Training',files=files)))
        if self.path=='/api/packs/worked-office' and self.command=='POST':
            from examples.worked_office import open_worked
            return self.reply(open_worked(folder))
        if self.path=='/api/packs/office' and self.command=='POST':
            from examples.office import open_office
            return self.reply(open_office(folder))
        if self.path=='/api/packs':
            return self.reply(tender.listing(folder) if self.command=='GET' else tender.create(folder,data))
        bundle=re.fullmatch(r'/api/packs/([a-f0-9]{64})/building/([1-9][0-9]{0,6})/handoff'
                            r'(?:/([a-f0-9]{64})\.zip)?',self.path)
        if bundle:
            from . import building_handoff
            if self.command!='GET':
                raise Review('Download a saved building revision')
            key,rev,checksum=bundle.groups()
            args=folder,tender.read(folder,key),int(rev)
            try:
                if not checksum:
                    return self.reply(building_handoff.snapshot(*args))
                return self.reply(building_handoff.package(*args,checksum),'application/zip',
                                  filename=f'Vouch-R{rev}-{checksum[:8]}-DRAFT.zip')
            except ValueError as error:
                raise Review(str(error)) from error
        scenario=re.fullmatch(r'/api/packs/([a-f0-9]{64})/building/([1-9][0-9]{0,6})/options/'
                              r'([a-f0-9]{64})/E([1-9][0-9]?)/P([1-9][0-9]{0,6})(\.zip)?',self.path)
        if scenario:
            from . import building_comparison
            if self.command!='GET':
                raise Review('Option comparisons are read-only')
            key,rev,model,estimate,programme,archive=scenario.groups()
            try:
                result=building_comparison.compare(folder,tender.read(folder,key),int(rev),model,
                                                   int(estimate),int(programme),bool(archive))
                if archive:
                    return self.reply(result,'application/zip',
                                      filename=f'Vouch-R{rev}-{model[:8]}-E{estimate}-P{programme}.zip')
                return self.reply(result)
            except ValueError as error:
                raise Review(str(error)) from error
        prices=re.fullmatch(r'/api/packs/([a-f0-9]{64})/building/([1-9][0-9]{0,6})/estimate'
                            r'(?:/([1-9][0-9]?)(?:\.(csv|xlsx|pdf))?)?',self.path)
        if prices:
            from . import building_costs, building_files
            key,rev,version,ext=prices.groups()
            if version and self.command!='GET':
                raise Review('Saved estimates are read-only')
            try:
                pack=tender.read(folder,key)
                record=building_costs.records(folder,pack,int(rev),data if self.command=='POST' else None,
                                              int(version) if version else None)
                if not ext:
                    return self.reply(record)
                if ext=='xlsx':
                    original=building_files.download(folder,pack,int(rev),'quantities.xlsx')
                    body,mime=building_costs.workbook(original,record),XLSX
                elif ext=='csv':
                    body,mime=building_costs.trace(record),'text/csv; charset=utf-8'
                else:
                    body,mime=building_costs.survey(record),'application/pdf'
                return self.reply(body,mime,filename=f'Vouch-R{rev}-E{version}-survey.{ext}')
            except ValueError as error:
                raise Review(str(error)) from error
        gravity=re.fullmatch(r'/api/packs/([a-f0-9]{64})/building/([1-9][0-9]{0,6})/gravity'
                             r'(?:/([1-9][0-9]?)(?:\.(csv|json|pdf|docx))?)?',self.path)
        if gravity:
            from . import building_loads
            key,rev,version,ext=gravity.groups()
            if version and self.command!='GET':
                raise Review('Saved gravity studies are read-only')
            try:
                record=building_loads.records(folder,tender.read(folder,key),int(rev),
                                              data if self.command=='POST' else None,int(version) if version else None)
                if not ext:
                    return self.reply(record)
                if ext in ('pdf','docx'):
                    body=building_loads.documents(record)['report.'+ext]
                    mime={'pdf':'application/pdf',
                          'docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}[ext]
                elif ext=='csv':
                    body,mime=building_loads.spreadsheet(record),'text/csv; charset=utf-8'
                else:
                    body,mime=encode(record).encode(),'application/octet-stream'
                return self.reply(body,mime,filename=f'Vouch-R{rev}-gravity-{version}.{ext}')
            except ValueError as error:
                raise Review(str(error)) from error
        question=re.fullmatch(r'/api/packs/([a-f0-9]{64})/building/([1-9][0-9]{0,6})/ask',self.path)
        if question and self.command=='POST':
            from .building_questions import ask
            try:
                return self.reply(ask(folder,tender.read(folder,question[1]),int(question[2]),data))
            except ValueError as error:
                raise Review(str(error)) from error
        cameras=re.fullmatch(r'/api/packs/([a-f0-9]{64})/building/([1-9][0-9]{0,6})/cameras',self.path)
        if cameras:
            from .building_views import paths
            try:
                return self.reply(paths(folder,tender.read(folder,cameras[1]),int(cameras[2]),
                                        data if self.command=='POST' else None))
            except ValueError as error:
                raise Review(str(error)) from error
        review_path=re.fullmatch(r'/api/packs/([a-f0-9]{64})/building/([1-9][0-9]{0,6})/review'
                                 r'(?:/([1-9][0-9]{0,4})/report\.(pdf|docx|json))?',self.path)
        if review_path:
            from . import building_review
            pack_id,rev,through,ext=review_path.groups()
            if ext and self.command!='GET':
                raise Review('Download a saved review')
            try:
                record=building_review.review(folder,tender.read(folder,pack_id),int(rev),
                                              data if self.command=='POST' else None,int(through) if ext else None)
                if not ext:
                    return self.reply(record)
                mime={'pdf':'application/pdf','json':'application/octet-stream',
                      'docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}[ext]
                body=encode(record).encode() if ext=='json' else building_review.files(record)['report.'+ext]
                return self.reply(body,mime,filename=f'Vouch-R{rev}-review-{through}-DRAFT.{ext}')
            except ValueError as error:
                raise Review(str(error)) from error
        progress=re.fullmatch(r'/api/packs/([a-f0-9]{64})/building/([1-9][0-9]{0,6})/programme/'
                              r'([1-9][0-9]{0,6})/progress(?:/([0-9]{4}-[0-9]{2}-[0-9]{2})'
                              r'(?:/(?:(0|[1-9][0-9]{0,4})/)?(progress\.csv|reported\.xlsx|unreported\.xlsx|E[1-9][0-9]?\.(?:csv|json)))?)?',self.path)
        if progress:
            from . import building_log
            pack_id,rev,version,day,through,file=progress.groups()
            if file and self.command!='GET':
                raise Review('Download a saved report')
            try:
                pack=tender.read(folder,pack_id)
                report=building_log.progress(folder,pack,int(rev),int(version),day,
                                             data if self.command=='POST' else None,
                                             int(through) if through else None)
                if file:
                    name=f"Vouch-R{rev}-P{version}-{day}-log{len(report['history'])}-{file}"
                    if file.startswith('E'):
                        from . import building_costs
                        estimate_no=file[1:].split('.')[0]
                        if through is None:
                            raise Review('Specify the progress record number')
                        estimate=building_costs.records(folder,pack,int(rev),version=int(estimate_no))
                        costs=building_costs.progress_value(estimate,report)
                        if file.endswith('.json'):
                            return self.reply(costs)
                        return self.reply(building_costs.progress_csv(costs),'text/csv; charset=utf-8',filename=name)
                    if file.endswith('.xlsx'):
                        book=building_log.progress_workbook(folder,pack,report,file.split('.')[0])
                        return self.reply(book,XLSX,filename=name)
                    return self.reply(building_log.progress_csv(report),'text/csv; charset=utf-8',filename=name)
                return self.reply(report)
            except ValueError as error:
                raise Review(str(error)) from error
        plan=re.fullmatch(r'/api/packs/([a-f0-9]{64})/building(?:/([1-9][0-9]{0,6}))?/programme'
                          r'(?:/([1-9][0-9]{0,6})(?:/(project\.xml|activities\.xer|programme\.json|activities\.csv))?)?',self.path)
        if plan:
            from . import building_programme
            pack_id,rev,version,name=plan.groups()
            args=folder,tender.read(folder,pack_id)
            try:
                if self.command=='POST' and not rev and not version:
                    return self.reply(building_programme.change(*args,data))
                if self.command!='GET' or not rev:
                    raise Review('Select a saved building revision')
                record=building_programme.current(*args,int(rev),int(version) if version else None)
                if not name:
                    return self.reply(record)
                body,mime=building_programme.export(record,name)
                return self.reply(body,mime,filename=f'Vouch-R{rev}-P{version}-{name}')
            except ValueError as error:
                raise Review(str(error)) from error
        building=re.fullmatch(r'/api/packs/([a-f0-9]{64})/building(?:/(preview|save|impact|schedule|section|option|reopen|mass)|/([1-9][0-9]{0,6})/'
                              r'(model\.glb|model\.ifc|plans\.pdf|plans|plans/[1-9][0-9]{0,3}|quantities\.xlsx|review\.zip|state|options|elevations))?',self.path)
        if building:
            from . import building_files
            pack_id,action,rev,name=building.groups()
            args=folder,tender.read(folder,pack_id)
            try:
                if action in ('option','reopen','mass') and self.command=='POST':
                    from . import building_options
                    handle={'option':building_options.save,'reopen':building_options.reopen,'mass':building_options.compare}
                    return self.reply(handle[action](*args,data))
                if action=='section' and self.command=='POST':
                    return self.reply(building_files.section_view(*args,data))
                if action=='schedule' and self.command=='POST':
                    return self.reply(building_files.schedule_review(*args,data))
                if action and self.command=='POST':
                    return self.reply(building_files.edit(*args,data,action=='save',impact=action=='impact'))
                if action or self.command!='GET':
                    raise Review('Use preview or save to edit a building')
                if not rev:
                    return self.reply(building_files.state(*args))
                if name=='plans' or name.startswith('plans/'):
                    from io import BytesIO
                    from pypdf import PdfReader
                    pdf=building_files.download(*args,int(rev),'plans.pdf')
                    pages=len(PdfReader(BytesIO(pdf)).pages)
                    if name=='plans':
                        return self.reply(dict(pages=pages))
                    page=name.split('/')[1]
                    if int(page)>pages:
                        raise Review('Sheet unavailable')
                    image=run(['pdftoppm','-png','-scale-to','2200','-singlefile','-f',page,'-l',page,'-'],pdf)
                    return self.reply(image,'image/png')
                if name=='elevations':
                    return self.reply(building_files.elevations(*args,int(rev)))
                if name=='options':
                    from . import building_options
                    return self.reply(building_options.listing(*args,int(rev)))
                body=building_files.download(*args,int(rev),name)
                if name=='state':
                    return self.reply(body)
                mime={'model.glb':'model/gltf-binary','model.ifc':'application/octet-stream',
                      'plans.pdf':'application/pdf','quantities.xlsx':XLSX,'review.zip':'application/zip'}
                return self.reply(body,mime[name],filename=f'Vouch-R{rev}-{name}')
            except ValueError as error:
                raise Review(str(error)) from error
        takeoff=re.fullmatch(r'/api/packs/([a-f0-9]{64})/([a-f0-9]{64})/([0-9]{1,3})/takeoff'
                            r'(?:/([a-f0-9]{64})/(review\.zip|measured\.pdf|quantities\.xlsx|audit))?',self.path)
        if takeoff:
            from . import paper_takeoff
            pack_id,key,page,receipt,name=takeoff.groups()
            args=folder,tender.read(folder,pack_id),key,int(page)
            try:
                if name=='audit':
                    if self.command!='POST':
                        raise Review('Supply a returned PDF for comparison')
                    return self.reply(paper_takeoff.audit(*args,receipt,data))
                if receipt and self.command=='GET':
                    body=paper_takeoff.download(*args,receipt,name)
                    mime={'review.zip':'application/zip','measured.pdf':'application/pdf','quantities.xlsx':XLSX}
                    return self.reply(body,mime[name],filename='Vouch-'+receipt[:8]+'-'+name)
                if receipt:
                    raise Review('Saved measurements are read only')
                if self.command=='POST':
                    return self.reply(paper_takeoff.measure(*args,data))
                return self.reply(paper_takeoff.inspect(*args))
            except ValueError as error:
                raise Review(str(error)) from error
        library=re.fullmatch(r'/api/packs/([a-f0-9]{64})(?:/(register\.csv|([a-f0-9]{64})/([0-9]{1,3})))?',self.path)
        if library and self.command=='GET':
            pack=tender.read(folder,library[1])
            if library[2]=='register.csv':
                return self.reply(tender.register(pack),'text/csv; charset=utf-8',filename='Tender-register.csv')
            if library[3]:
                return self.reply(tender.preview(folder,pack,library[3],int(library[4])),'image/png')
            return self.reply(pack)
        if self.path == '/api/projects':
            if self.command == 'GET':
                self.chat_scope = digest(['tab-history',folder.name])
                return self.reply(sorted(p.stem for p in folder.glob('*.sqlite')))
            pdfs,origin = tender.selected(folder,data) if 'pack' in data else (pdf_files(data.get('files')),None)
            uid = secrets.token_hex(6)
            with TemporaryDirectory(dir=folder) as tmp:
                project = Project.create(Path(tmp) / 'study', pdfs, uid,tender_pack=origin)
                result = snapshot(project)
                project.path.rename(folder / (uid + '.sqlite'))
            return self.reply(result)
        match = re.fullmatch(r'/api/(demo|[a-f0-9]{12})/([a-z0-9./-]+)', self.path)
        if not match:
            return self.reply({'error': 'Unknown path'}, status=404)
        uid, op = match.groups()
        project = Project(folder / (uid + '.sqlite'))
        if not project.path.exists():
            raise Review('Project unavailable in this browser')
        if self.command=='POST' and op=='evidence':
            from .evidence_chat import answer
            if set(data)!={'question','rev'}:
                raise Review('Supply a question and the saved revision.')
            return self.reply(answer(project,data['question'],data['rev']))
        if self.command=='POST' and op=='studies':
            return self.reply(study_runs.submit(project,data,STUDY))
        quantities = re.fullmatch(r'studies/([0-9a-f]{64})/quantities', op)
        if quantities and self.command=='POST':
            record, _ = study_runs.retrieve(project, quantities[1], 'summary')
            if set(data) != {'selected'}:
                raise Review('Provide only the selected product IDs')
            workbook = study_schedule(record, data['selected'])
            return self.reply(dict(workbook=base64.b64encode(workbook).decode()))
        topics = re.fullmatch(r'studies/([0-9a-f]{64})/topics', op)
        if topics:
            return self.reply(bim_review.topics(project, topics[1], data if self.command=='POST' else None))
        if self.command=='GET':
            reviewed = re.fullmatch(r'studies/([0-9a-f]{64})/reviewed\.bcf', op)
            if reviewed:
                return self.reply(bim_review.topics(project, reviewed[1], download=True),
                                  'application/octet-stream', filename='issues.bcf')
            if op=='studies':
                return self.reply(study_runs.records(project))
            runs=re.fullmatch(r'studies/([0-9]{1,9})',op)
            if runs:
                return self.reply(study_runs.records(project,int(runs[1])))
            study=re.fullmatch(r'studies/([0-9a-f]{64})/(summary|review\.zip|[a-z0-9-]+\.(?:svg|png|pdf|glb|ifc))',op)
            if study:
                body,mime=study_runs.retrieve(project,study[1],study[2])
                filename=f'Vouch-{uid}-{study[1][:8]}-{study[2]}' if mime in ('application/pdf','application/zip','application/octet-stream') else None
                return self.reply(body,mime,filename='model.ifc' if study[2]=='model.ifc' else filename)
        if self.command == 'POST' and op == 'schedule':
            rev,raw=data.get('rev'),data.get('workbook')
            if type(rev) is not int or not isinstance(raw,str) or len(raw)>2_700_000:
                raise Review('Provide a study revision and a workbook up to 2 MB')
            if project.read()['rev']!=rev:
                raise Review('Stale revision. Reload the study before comparing quantities.')
            review,book=reconcile_schedule(project,rev,base64.b64decode(raw,validate=True))
            return self.reply({**review,'workbook':base64.b64encode(book).decode()})
        if self.command == 'POST' and op in ('preview', 'save'):
            return self.reply(change(project, data, op == 'save'))
        if self.command == 'GET':
            if op == 'state':
                return self.reply(snapshot(project))
            source = re.fullmatch(r'source/(\d+)(?:/(\d{1,9}))?', op)
            if source:
                docs = project.read(int(source[2]) if source[2] else None)['intake']['documents']
                index = int(source[1])
                if index >= len(docs):
                    raise Review('Sheet unavailable')
                doc = docs[index]
                image = run(['pdftoppm', '-png', '-scale-to', '2000', '-singlefile',
                             '-f', str(doc['page']), '-l', str(doc['page']), '-'], project.file(doc['hash']))
                return self.reply(image, 'image/png')
            item = re.fullmatch(r'(\d{1,9})/(soq\.xlsx|drawings\.pdf|review\.zip|rates\.csv|project\.xml|activities\.xer)', op)
            if item:
                rev, name = item.groups()
                body, mime = download(project, int(rev), name)
                return self.reply(body, mime, filename=f'Vouch-{uid}-R{rev}-{name}')
        self.reply({'error': 'Unknown path'}, status=404)

    def do_GET(self):
        try:
            self.dispatch()
        except Review as exc:
            self.reply({'error': str(exc)}, status=409 if 'Stale revision' in str(exc) else 422)
        except (ValueError, OverflowError, RecursionError):
            self.reply({'error': 'Check the input values and PDF format.'}, status=422)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            self.reply({'error': 'Could not complete this operation. Reload the saved study.'}, status=500)

    do_POST = do_GET


def server(address, root):
    http = ThreadingHTTPServer(address, Handler)
    http.root = root
    root.mkdir(exist_ok=True, parents=True, mode=0o700)
    http.demo = pack()
    return http


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--tailnet', action='store_true')
    parser.add_argument('--port', type=int, default=7842)
    args = parser.parse_args()
    host = subprocess.check_output(['tailscale', 'ip', '-4'], text=True).strip() if args.tailnet else '127.0.0.1'
    with server((host, args.port), ROOT / '.work/sessions') as http:
        print('Vouch listening on', http.server_address, flush=True)
        http.serve_forever()
