"""Browser-private tender files. Only explicitly selected PDFs enter a model."""
import base64
import csv
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from docx import Document
from openpyxl import load_workbook
from PIL import Image, ImageOps
from pypdf import PdfReader

from .intake import Review, identify, lines, parse_mark, raster, run
from .project import digest, encode
from ._stock_common import _csv


def _office(raw,kind):
    with ZipFile(BytesIO(raw)) as archive:
        parts=archive.infolist()
        if (len(parts)>1500 or sum(p.file_size for p in parts)>32_000_000 or
                any(p.flag_bits & 1 or p.filename.lower().endswith('vbaproject.bin') for p in parts)):
            raise Review('Use a smaller, unencrypted Office file without macros')
    if kind=='docx':
        doc=Document(BytesIO(raw))
        for i,p in enumerate(doc.paragraphs,1):
            yield f'Paragraph {i}',p.text
        for table_id,table in enumerate(doc.tables,1):
            for i,row in enumerate(table.rows,1):
                yield f'Table {table_id} row {i}',' | '.join(cell.text for cell in row.cells)
    else:
        book=load_workbook(BytesIO(raw),read_only=True,data_only=False,keep_links=False)
        try:
            for sheet in book.worksheets:
                if (sheet.max_row or 0)>30000 or (sheet.max_column or 0)>256:
                    raise Review('Limit worksheets to 30,000 rows and 256 columns')
                for i,row in enumerate(sheet.iter_rows(values_only=True),1):
                    if i>30000 or len(row)>256:
                        raise Review('Worksheet exceeds the supported bounds')
                    yield f'{sheet.title} row {i}',' | '.join('' if v is None else str(v) for v in row)
        finally:
            book.close()


def _text_rows(raw,kind):
    if kind in ('docx','xlsx'):
        yield from _office(raw,kind)
        return
    stream=StringIO(raw.decode('utf-8-sig'))
    if kind=='csv':
        for i,row in enumerate(csv.reader(stream,strict=True),1):
            yield f'Row {i}',' | '.join(row)
    else:
        for i,text in enumerate(stream,1):
            yield f'Line {i}',text


def _image(raw):
    with Image.open(BytesIO(raw)) as img:
        if img.format not in ('JPEG','PNG') or img.width*img.height>24_000_000 or img.n_frames!=1:
            raise Review('Use a single PNG or JPEG up to 24 megapixels')
        image=ImageOps.exif_transpose(img).convert('RGB')
        image.thumbnail((3200,3200))
        output=BytesIO()
        image.save(output,format='PNG')
        return output.getvalue()


def _pages(raw,kind,limit):
    if kind in ('txt','csv','xlsx','docx'):
        yield 'text',None,({'location':loc,'text':text} for loc,text in _text_rows(raw,kind))
        return
    if kind=='pdf':
        doc=PdfReader(BytesIO(raw))
        if doc.is_encrypted or not 1<=len(doc.pages)<=limit:
            raise Review('Use unencrypted PDFs and up to 100 pages or images combined')
        for page in range(1,len(doc.pages)+1):
            marks=lines(run(['pdftotext','-f',str(page),'-l',str(page),'-tsv','-','-'],raw))
            if marks:
                yield 'vector',page,marks
            else:
                yield 'ocr',page,lines(run(['tesseract','stdin','stdout','--psm','11','tsv'],raster(raw,page)))
    else:
        if not limit:
            raise Review('Use up to 100 pages or images combined')
        yield 'ocr',1,lines(run(['tesseract','stdin','stdout','--psm','11','tsv'],_image(raw)))


def _name(value):
    if (not isinstance(value,str) or not value.strip() or not value.isprintable() or
            len(value)>180 or '/' in value or '\\' in value):
        raise Review('Supply a plain pack title and filenames up to 180 characters')
    return value.strip()


def _index(name,kind,raw,remaining):
    doc=dict(name=name,kind=kind,sha256=sha256(raw).hexdigest(),size=len(raw),entries=[],pages=[])
    for method,page,marks in _pages(raw,kind,remaining['pages']):
        if page:
            remaining['pages']-=1
            meta=identify(marks,method)
            doc['pages'].append(dict(page=page,method=method,count=len(marks),**meta))
        for index,mark in enumerate(marks,1):
            text=mark['text'].strip()
            if not text.strip('| '):
                continue
            remaining['entries']-=1
            remaining['chars']-=len(text)
            if min(remaining.values())<0 or len(text)>32000:
                raise Review('Split the pack into smaller sets of up to 30,000 lines and 2 million characters')
            item=dict(text=text,location=mark.get('location',f'Page {page} · line {index}'),method=method)
            if page:
                item.update(page=page,box=mark['box'])
                if method=='ocr':
                    item['confidence']=mark['score']
            try:
                fact=parse_mark(text.replace(' | ',' ') if kind in ('xlsx','csv','docx') else text)
                if fact:
                    item.update(field=fact[0],value=fact[1])
            except Review as error:
                item['warning']=str(error)
            doc['entries'].append(item)
    return doc


def create(folder,data):
    title=_name(data.get('title'))
    files=data.get('files')
    if not isinstance(files,list) or not 1<=len(files)<=20:
        raise Review('Select 1 to 20 files')
    docs=[]
    seen={}
    duplicates=[]
    total=0
    remaining=dict(pages=100,entries=30000,chars=2000000)
    root=folder/'packs'
    root.mkdir(exist_ok=True,mode=0o700)
    with TemporaryDirectory(dir=root) as tmp:
        path=Path(tmp)
        for file in files:
            if not isinstance(file,dict) or not isinstance(file.get('body'),str):
                raise Review('Select a file with a name and contents')
            name=_name(file.get('name'))
            kind=Path(name).suffix.lower()[1:]
            if kind not in ('pdf','png','jpg','jpeg','txt','csv','docx','xlsx'):
                raise Review('Unsupported file type for '+name)
            raw=base64.b64decode(file['body'],validate=True)
            total+=len(raw)
            if not raw or total>20_000_000:
                raise Review('Use non-empty files totalling up to 20 MB')
            key=sha256(raw).hexdigest()
            if key in seen:
                duplicates.append(dict(name=name,original=seen[key],sha256=key))
                continue
            seen[key]=name
            try:
                doc=_index(name,kind,raw,remaining)
            except Review as exc:
                raise Review(f'{name} · {exc}') from exc
            except Exception as exc:
                raise Review(f'Cannot read {name}. Check its format and contents.') from exc
            docs.append(doc)
            (path/key).write_bytes(raw)
        values={}
        for doc in docs:
            for item in doc['entries']:
                if 'field' in item:
                    values.setdefault(item['field'],set()).add(item['value'])
        conflicts=sorted(k for k,v in values.items() if len(v)>1)
        pack=dict(title=title,documents=docs,duplicates=duplicates,conflicts=conflicts)
        uid=digest(pack)
        (path/'index.json').write_text(encode(pack))
        (path/'title').write_text(title)
        if not (root/uid).exists():
            try:
                path.rename(root/uid)
            except OSError:
                if not (root/uid).is_dir():
                    raise
    return read(folder,uid)


def listing(folder):
    return [dict(id=p.name,title=(p/'title').read_text()) for p in sorted((folder/'packs').glob('*'),
            key=lambda p:p.stat().st_mtime,reverse=True) if re.fullmatch('[a-f0-9]{64}',p.name)]


def read(folder,uid):
    if not isinstance(uid,str) or not re.fullmatch('[a-f0-9]{64}',uid):
        raise Review('Choose a saved tender pack')
    path=folder/'packs'/uid/'index.json'
    if not path.is_file():
        raise Review('Pack unavailable in this browser')
    data=path.read_bytes()
    if sha256(data).hexdigest()!=uid:
        raise Review('Pack index integrity check failed')
    return dict(json.loads(data),id=uid)


def original(folder,pack,key):
    if not any(d['sha256']==key for d in pack['documents']):
        raise Review('File unavailable in this pack')
    path=folder/'packs'/pack['id']/key
    if not path.is_file() or sha256(raw:=path.read_bytes()).hexdigest()!=key:
        raise Review('Source file integrity check failed')
    return raw


def selected(folder,data):
    pack=read(folder,data['pack'])
    keys=data.get('selected')
    pdfs={d['sha256'] for d in pack['documents'] if d['kind']=='pdf'}
    if (not isinstance(keys,list) or not keys or not all(isinstance(k,str) and k in pdfs for k in keys)
            or len(set(keys))!=len(keys)):
        raise Review('Choose distinct PDF drawings from the pack')
    origin=dict(id=pack['id'],title=pack['title'],conflicts=pack['conflicts'],
                selected=keys,excluded=len(pack['documents'])-len(keys))
    return [original(folder,pack,k) for k in keys],origin


def preview(folder,pack,key,page):
    doc=next((d for d in pack['documents'] if d['sha256']==key),None)
    if not doc or not 1<=page<=len(doc['pages']):
        raise Review('Choose a PDF page or image from this pack')
    raw=original(folder,pack,key)
    if doc['kind']=='pdf':
        return run(['pdftoppm','-png','-scale-to','2000','-singlefile','-f',str(page),'-l',str(page),'-'],raw)
    return _image(raw)


def register(pack):
    fields=['File','SHA256','Kind','Location','Method','Text','Parameter','Value (SI or degrees)',
            'Review','OCR confidence']
    def rows():
        for doc in pack['documents']:
            prefix=[doc['name'],doc['sha256'],doc['kind']]
            for page in doc['pages']:
                if not page['count']:
                    yield prefix+[f"Page {page['page']}",page['method'],'','','','No readable text',None]
            if not doc['pages'] and not doc['entries']:
                yield prefix+['','text','','','','No readable text',None]
            for item in doc['entries']:
                flag='Different values' if item.get('field') in pack['conflicts'] else item.get('warning')
                yield prefix+[item['location'],item['method'],item['text'],item.get('field'),
                              item.get('value'),flag,item.get('confidence')]
        for dup in pack['duplicates']:
            yield [dup['name'],dup['sha256'],'','','','','','','Duplicate of '+dup['original'],None]
    return _csv(fields,rows())


def citation(folder,state,arg):
    """Resolve an exact source location. The caller cannot supply a replacement value."""
    from .changes import EDITABLE
    if not state.get('tender_pack') or not state.get('model'):
        raise Review('Open a resolved study created from a pack')
    if not isinstance(arg,dict) or set(arg)!={'file','index','reason'}:
        raise Review('Supply the source file, line index and reason')
    reason=arg['reason']
    if not isinstance(reason,str) or not reason.strip() or len(reason)>300 or not reason.isprintable():
        raise Review('Explain the source choice in up to 300 characters')
    pack=read(folder,state['tender_pack']['id'])
    doc=next((d for d in pack['documents'] if d['sha256']==arg['file']),None)
    i=arg['index']
    if not doc or type(i) is not int or not 0<=i<len(doc['entries']):
        raise Review('Choose a source line in this tender pack')
    original(folder,pack,doc['sha256'])
    item=doc['entries'][i]
    field=item.get('field')
    if (field not in EDITABLE or field not in state['model']['params'] or
            type(item.get('value')) not in (int,float)):
        raise Review('Choose an existing numeric model parameter')
    return dict(item,file=doc['sha256'],name=doc['name'],index=i,reason=reason.strip())
