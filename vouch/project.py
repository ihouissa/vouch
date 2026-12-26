"""Local project journal. The mutable head is separate from immutable snapshots."""
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
import json
import sqlite3
import uuid

from .changes import difference,request,validated
from .intake import ingest,reconcile,Review,inspect_pdf
from .model import build


def encode(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


SCHEMA = """
CREATE TABLE project(id TEXT NOT NULL);
CREATE TABLE files(hash TEXT PRIMARY KEY, contents BLOB NOT NULL);
CREATE TABLE journal(
 rev INTEGER PRIMARY KEY, token TEXT UNIQUE NOT NULL, payload TEXT NOT NULL,
 body TEXT NOT NULL, checksum TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class Project:
    def __init__(self,path):
        self.path=Path(path)

    @contextmanager
    def _db(self,write=False):
        with closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=rw',uri=True,timeout=15)) as db:
            with db:
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield db

    @classmethod
    def create(cls,path,files,project_id=None,decisions=None,*,tender_pack=None):
        data=[f if isinstance(f,bytes) else Path(f).read_bytes() for f in files]
        intake=ingest(data,decisions)
        uid=project_id or uuid.uuid4().hex
        model=build(intake,uid) if not intake['issues'] else None
        state=dict(project_id=uid,rev=0,parent=None,redo=[],intake=intake,edits={},model=model,
                   action='import',difference=difference(None,model))
        if tender_pack is not None:
            if tender_pack['selected']!=[sha256(raw).hexdigest() for raw in data]:
                raise Review('Source PDFs differ from the tender selection')
            state['tender_pack']=tender_pack
        project=cls(path)
        project.path.touch(exist_ok=False,mode=0o600)
        try:
            with project._db(write=True) as db:
                for sql in SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(sql)
                db.execute('INSERT INTO project VALUES (?)',(uid,))
                db.executemany('INSERT OR IGNORE INTO files VALUES (?,?)',
                               [(sha256(data).hexdigest(),data) for data in data])
                project._append(db,state,'import',{})
        except BaseException:
            project.path.unlink(missing_ok=True)
            raise
        return project

    @staticmethod
    def _append(db,state,token,payload):
        db.execute('INSERT INTO journal(rev,token,payload,body,checksum) VALUES(?,?,?,?,?)',
                   (state['rev'],token,encode(payload),encode(state),digest(state)))

    @staticmethod
    def _get(db,rev=None):
        row=(db.execute('SELECT body,checksum FROM journal ORDER BY rev DESC LIMIT 1') if rev is None
             else db.execute('SELECT body,checksum FROM journal WHERE rev=?',(rev,))).fetchone()
        if not row:
            raise Review('Revision not found')
        state=json.loads(row[0])
        if digest(state)!=row[1]:
            raise Review('Revision checksum mismatch')
        return state

    def read(self,rev=None):
        with self._db() as db:
            return self._get(db,rev)

    def file(self,key):
        with self._db() as db:
            blob=db.execute('SELECT contents FROM files WHERE hash=?',(key,)).fetchone()
            if not blob or sha256(blob[0]).hexdigest()!=key:
                raise Review('Source unavailable or checksum mismatch')
            return blob[0]

    def history(self):
        with self._db() as db:
            return [dict(rev=r,action=a,created=t,checksum=h)
                    for r,a,t,h in db.execute("SELECT rev,json_extract(body,'$.action'),created,checksum "
                                              "FROM journal ORDER BY rev")]

    @staticmethod
    def _revise(old, arg):
        if (not isinstance(arg,dict) or not isinstance(arg.get('files'),list) or not arg['files']
                or not all(isinstance(f,bytes) for f in arg['files'])):
            raise Review('Supply the revised PDF files')
        if old['edits'] and arg.get('edits') not in ('keep','reset'):
            raise Review('Choose whether to keep design edits or use the new drawings')
        intake = old['intake']
        docs = [dict(d) for d in intake['documents']]
        known = {d['hash'] for d in docs}
        duplicates = list(intake['duplicates'])
        count = len(docs)
        for pdf in arg['files']:
            key = sha256(pdf).hexdigest()
            if key in known:
                duplicates.append(key)
                continue
            known.add(key)
            docs.extend(inspect_pdf(pdf))
        if len(docs)==count:
            raise Review('These PDFs are already in this study')
        new = reconcile(docs)
        # A changed set of references invalidates the earlier choice even if its value survives.
        choices = {k:v for k,v in intake['decisions'].items()
                   if intake['conflicts'][k]==new['conflicts'].get(k)}
        if choices:
            new = reconcile(docs,choices)
        if not any(d['state']=='active' for d in docs[count:]):
            raise Review('No new active drawing. Check the sheet revisions.')
        edits = old['edits'] if arg.get('edits')=='keep' else {}
        if edits.keys()-new['facts'].keys():
            raise Review('An edited dimension is missing from the revised drawings. Reset edits to proceed.')
        return {**new,'duplicates':duplicates},edits

    def _next(self,db,old,action,arg):
        state={**old,'parent':old['rev'],'redo':[]}
        if action in ('undo','redo','restore'):
            if action=='undo':
                if old['parent'] is None:
                    raise Review('Already at first revision')
                target=self._get(db,old['parent'])
                state={**target,'redo':old['redo']+[old['rev']]}
            elif action=='redo':
                if not old['redo']:
                    raise Review('Nothing to redo')
                target=self._get(db,old['redo'][-1])
                state={**target,'redo':old['redo'][:-1]}
            else:
                if type(arg) is not int:
                    raise Review('Expected a revision number')
                state={**self._get(db,arg),'parent':old['rev'],'redo':[]}
        else:
            intake=old['intake']
            if action=='sheets':
                state['intake'],state['edits']=self._revise(old,arg)
                if arg.get('edits')!='keep':
                    state.pop('citations',None)
            elif action=='cite':
                from .tender import citation
                mark=citation(self.path.parent,old,arg)
                key=mark['field']
                state['edits']={**old['edits'],key:mark['value']}
                state['citations']={**old.get('citations',{}),key:mark}
                if old.get('citations')==state['citations']:
                    raise Review('This citation is already active')
            elif action=='programme':
                from .programme import project_calendar
                if not old['model']:
                    raise Review('Resolve the drawing set before scheduling')
                if arg is None:
                    if not state.pop('programme',None):
                        raise Review('The sample programme is already active')
                else:
                    state['programme']=project_calendar(arg)
                    if state['programme']==old.get('programme'):
                        raise Review('The same programme is already active')
            elif action=='rates':
                from .rates import read_rates
                if not old['model']:
                    raise Review('Resolve the drawing set before changing rates')
                if arg is None:
                    if not state.pop('price_book',None):
                        raise Review('The default rate basis is already active')
                else:
                    state['price_book']=read_rates(arg)
                    if state['price_book']==old.get('price_book'):
                        raise Review('The same rates and source are already active')
            elif action=='resolve':
                if not isinstance(arg,dict) or not arg or not set(arg)<=set(intake['conflicts']):
                    raise Review('Expected resolutions for conflicting values')
                decisions={**intake['decisions'],**arg}
                state['intake']={**reconcile(intake['documents'],decisions),'duplicates':intake['duplicates']}
            elif action in ('edit','set'):
                if not old['model']:
                    raise Review('Resolve the source issues before edits')
                params=old['model']['params']
                ops=request(arg,params) if action=='edit' else validated(arg,params)
                state['edits']={**old['edits'],**ops}
                if old.get('citations'):
                    state['citations']={k:v for k,v in old['citations'].items() if k not in ops}
            else:
                raise Review('Unknown operation')
            if action=='sheets' and state['intake']['issues']:
                state['model']=None
            else:
                state['model']=build(state['intake'],old['project_id'],state['edits'])
                if state.get('programme'):
                    from .programme import sequence
                    sequence(state['model'],state['programme'])
        state.update(rev=old['rev']+1,action=action,
                     difference=difference(old['model'],state['model']))
        return state

    def preview(self,expected,action,arg=None):
        with self._db() as db:
            state=self._get(db)
            if expected!=state['rev']:
                raise Review('Stale revision')
            return self._next(db,state,action,arg)

    def apply(self,expected,token,action,arg=None):
        if not isinstance(token,str) or not token.strip() or len(token)>128:
            raise Review('A unique request ID is required')
        payload=[expected,action,arg]
        if action=='sheets':
            if not isinstance(arg,dict) or not isinstance(arg.get('files'),list) or not all(
                    isinstance(pdf,bytes) for pdf in arg['files']):
                raise Review('Expected revised PDF files')
            payload[2]={**arg,'files':[sha256(pdf).hexdigest() for pdf in arg['files']]}
        with self._db(write=True) as db:
            prior=db.execute('SELECT rev,payload FROM journal WHERE token=?',(token,)).fetchone()
            if prior:
                if prior[1]!=encode(payload):
                    raise Review('Request ID already used for another change')
                return self._get(db,prior[0])
            old=self._get(db)
            if expected!=old['rev']:
                raise Review('Stale revision. Review the latest change first.')
            state=self._next(db,old,action,arg)
            if action=='sheets':
                db.executemany('INSERT OR IGNORE INTO files VALUES (?,?)',zip(payload[2]['files'],arg['files']))
            self._append(db,state,token,payload)
            return state
