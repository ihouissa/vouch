"""Local drawing register. All physical units are SI except angles in degrees."""
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
from math import isclose, isfinite
from pathlib import Path
import os
import re
import subprocess

from pypdf import PdfReader
from pypdf.errors import PyPdfError


class Review(ValueError):
    """A safe, user-visible reason that a model or output is unavailable."""


# Quantity name, allowed input units and conversion to model units.
LENGTH = {'mm':.001, 'm':1, 'cm':.01}
METRICS = {
    'slab length':'length','overall length':'length','slab width':'width',
    'overall width':'width','frame span':'width','slab thickness':'thickness',
    'bay spacing':'bay','eaves height':'height','eave height':'height',
    'east opening width':'opening_width','east opening height':'opening_height',
    'opening offset':'opening_offset','pad length':'pad_length','pad width':'pad_width',
    'pad depth':'pad_depth','base plate length':'plate_length',
    'base plate width':'plate_width','plate thickness':'plate_thickness',
    'bolt diameter':'bolt_diameter','bolt length':'bolt_length',
    'bolt edge distance':'bolt_edge','frame section width':'frame_width',
    'frame section depth':'frame_depth','roof thickness':'roof_thickness',
    'wall thickness':'wall_thickness','eaves projection':'overhang',
}
FIELDS = {k:(v,LENGTH) for k,v in METRICS.items()}
FIELDS.update({
    'roof pitch':('pitch',{'deg':1,'degrees':1,'°':1}),
    'steel density':('density',{'kg/m3':1,'kg/m³':1}),
    'steel unit mass':('mass_per_m',{'kg/m':1}),
    'downward rafter load':('line_load',{'n/m':1,'kn/m':1000}),
    'elastic modulus':('elastic_modulus',{'gpa':1e9,'mpa':1e6,'pa':1}),
    'section area':('section_area',{'mm2':1e-6,'mm²':1e-6,'m2':1,'m²':1}),
    'major inertia':('inertia',{'mm4':1e-12,'mm⁴':1e-12,'m4':1,'m⁴':1}),
    'bolts per plate':('bolt_count',{'':1}),
})
LABELS = {'concrete grade':'concrete','frame material':'frame_material',
          'cladding material':'cladding','base support':'support','all frame joints':'joint',
          'roof form':'roof_form','slab penetrations':'penetrations','wall openings':'openings'}
RELATIONS = {'one pad per column':('pads_per_column',1), 'one plate per column':('plates_per_column',1),
             'pad top at slab soffit':('pad_top','soffit'), 'ridge along length':('ridge','length')}
TITLES = ('floor plan','foundation plan','slab plan','roof plan','elevation','section',
          'framing','foundation detail','material specification','connection detail','schedule')
NUMBER = re.compile(r'([+-]?\d+(?:\.\d+)?)\s*([^\s]*)$')


def run(cmd, data, timeout=30):
    try:
        result = subprocess.run(cmd,input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                timeout=timeout,env={**os.environ,'OMP_THREAD_LIMIT':'1'})
    except (OSError,subprocess.TimeoutExpired) as e:
        raise Review(f'{cmd[0]} unavailable or timed out') from e
    if result.returncode:
        raise Review(f'{cmd[0]} could not read the drawing')
    return result.stdout


def read_lines(tsv):
    """Both Poppler and Tesseract return word boxes. Retain top-left normalised extents."""
    words = []
    w = h = 1
    for line in tsv.decode('utf8','replace').splitlines()[1:]:
        row = line.split('\t',11)
        if len(row)!=12:
            continue
        if row[0] in ('1','2','3','4') and words:
            yield {'text':' '.join(t for t,*_ in words),
                   'box':[round(v,6) for v in (min(a[1] for a in words),min(a[2] for a in words),
                                                max(a[3] for a in words),max(a[4] for a in words))],
                   'score':round(min(a[5] for a in words),2)}
            words = []
        if row[0]=='1':
            w,h = map(float,row[8:10])
        if row[0]=='5' and row[-1].strip():
            x,y,dx,dy,score = map(float,row[6:11])
            words.append((row[-1].strip(),x/w,y/h,(x+dx)/w,(y+dy)/h,score))
    if words:
        # Flush the last line with a non-word sentinel in the caller instead.
        raise Review('Incomplete word stream')


def lines(data):
    return list(read_lines(data.rstrip()+b'\n4\t0\t0\t0\t0\t0\t0\t0\t0\t0\t0\tend\n'))


def raster(data,page):
    return run(['pdftoppm','-gray','-scale-to','3200','-singlefile','-f',str(page),
                '-l',str(page),'-'],data)


def vector_paths(page):
    """Resolve nested PDF graphics matrices and capture stroked plan lines and rectangles."""
    stack, paths, waiting = [], [], []
    matrix = (1,0,0,1,0,0)
    start = last = None
    def xy(x,y):
        a,b,c,d,e,f = matrix
        return [round(a*x+c*y+e,6),round(b*x+d*y+f,6)]
    contents = page.get_contents()
    if contents is None:
        return []
    for args,op in contents.operations:
        if op==b'q':
            stack.append(matrix)
        elif op==b'Q' and stack:
            matrix=stack.pop()
        elif op==b'cm':
            a,b,c,d,e,f=map(float,args)
            u,v,w,k,r,s=matrix
            matrix=(a*u+b*w,a*v+b*k,c*u+d*w,c*v+d*k,e*u+f*w+r,e*v+f*k+s)
        elif op==b're':
            x,y,w,h = map(float,args)
            waiting.append({'kind':'rect','points':[xy(x,y),xy(x+w,y),xy(x+w,y+h),xy(x,y+h)]})
        elif op==b'm':
            start=last=xy(*map(float,args))
        elif op in (b'l',b'h') and last:
            end = xy(*map(float,args)) if op==b'l' else start
            waiting.append({'kind':'segment','points':[last,end]})
            last=end
        elif op in (b'c',b'v',b'y'):
            last=xy(*map(float,args[-2:]))
        elif op in (b'S',b's',b'B',b'B*',b'b',b'b*',b'n',b'f',b'F',b'f*'):
            if op not in (b'n',b'f',b'f*',b'F'):
                paths.extend(waiting)
            waiting=[]
            start=last=None
        if len(paths)+len(waiting)>100000:
            raise Review('Page exceeds 100000 vector primitives')
    return paths


def identify(marks, method):
    raw='\n'.join(m['text'] for m in marks)
    text=raw.upper()
    title=next((t for m in marks[:10] for t in TITLES if t in m['text'].lower()
                and len(m['text'])<50),'unclassified')
    sid=re.search(r'\b(?:SHEET|DWG|DRAWING)\s*(?:NO\.?\s*)?[:#-]?\s*([A-Z$][A-Z\d.-]*\d)\b',text)
    revision=re.search(r'\bREV(?:ISION)?[. :]+(\d+|[A-Z])\b',text)
    scale=re.search(r'\bSCALE\s*:?\s*1\s*[:/]\s*(\d+(?:\.\d+)?)\b',text)
    number=sid[1] if sid else None
    if method=='ocr' and number and number.startswith('$'):
        number='S'+number[1:]
    return dict(sheet=number,revision=revision[1] if revision else None,
                scale=float(scale[1]) if scale else None,kind=title,
                references=sorted(set(re.findall(r'\bSEE\s+([A-Z]+[-.0-9]+)',text))))


def inspect_pdf(data):
    if not data.startswith(b'%PDF-') or len(data)>50_000_000:
        raise Review('Expected a PDF up to 50 MB')
    try:
        pdf=PdfReader(BytesIO(data))
        if pdf.is_encrypted or not 1<=len(pdf.pages)<=100:
            raise Review('Encrypted, empty or more than 100 pages')
        for i,page in enumerate(pdf.pages,1):
            marks=lines(run(['pdftotext','-f',str(i),'-l',str(i),'-tsv','-','-'],data))
            method='vector'
            paths=vector_paths(page)
            if not marks or (not paths and len(marks)<4):
                marks=lines(run(['tesseract','stdin','stdout','--psm','11','tsv'],raster(data,i)))
                method='ocr'
            yield dict(hash=sha256(data).hexdigest(),page=i,method=method,marks=marks,
                       paths=paths,user_unit=float(page.user_unit),
                       media_box=list(map(float,page.mediabox)),rotation=page.rotation,
                       **identify(marks,method))
    except (PyPdfError,IndexError,TypeError,OverflowError,ZeroDivisionError) as e:
        raise Review('Invalid or unsupported PDF structure') from e


def parse_mark(text):
    s=re.sub(r'\s+', ' ',text.strip().lower())
    s=re.sub(r'^(slab|wall|roof) thk\.?(?=\s|:|=)',r'\1 thickness',s)
    s=re.sub(r'\s*[:=]\s*',' ',s,count=1)
    if s in RELATIONS:
        return RELATIONS[s]
    for label,key in LABELS.items():
        if s.startswith(label+' '):
            return key,s[len(label):].strip()
    for label,(key,units) in FIELDS.items():
        if re.match(re.escape(label)+r'(?:\s|:|=)',s):
            text_value=s[len(label):].strip()
            # A comma must delimit full thousands groups. Do not infer a decimal locale.
            grouped=re.fullmatch(r'([+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?)(\s*[^\d,\s][^\s]*)?',text_value)
            if grouped:
                text_value=grouped[1].replace(',','')+(grouped[2] or '')
            match=NUMBER.fullmatch(text_value)
            if not match or match[2] not in units:
                raise Review('Invalid value or unit for '+key)
            value=float(match[1])*units[match[2]]
            if not isfinite(value):
                raise Review('Non-finite '+key)
            return key,round(value,12)


def inspect_geometry(doc,add,issues):
    if doc['kind'] not in ('floor plan','slab plan','foundation plan','roof plan','framing'):
        return
    if not doc['scale'] or doc['scale']<=0:
        issues.append('Missing scale on '+str(doc['sheet']))
        return
    factor=doc['scale']*.0254*doc['user_unit']/72
    candidates=[]
    for path in doc['paths']:
        if path['kind']!='rect':
            continue
        (x,y),(u,v),(r,s),_=path['points']
        if abs(v-y)<.01 and abs(r-u)<.01 and min(abs(u-x),abs(s-y))*factor>1:
            candidates.append((abs(u-x)*factor,abs(s-y)*factor,path))
    if not candidates:
        return
    if len(candidates)>1:
        issues.append('Ambiguous plan outlines on '+str(doc['sheet']))
        return
    length,width,path=candidates[0]
    (x,y),_,(r,s),_=path['points']
    for key,value in [('length',length),('width',width)]:
        evidence={'points':path['points'],'text':f'Outline at 1:{doc["scale"]:g}',
                  'method':'geometry','unit':'PDF points, bottom left'}
        if doc.get('media_box') and not doc.get('rotation'):
            x0,y0,x1,y1=doc['media_box']
            if x1>x0 and y1>y0:
                evidence['box']=[(min(x,r)-x0)/(x1-x0),(y1-max(y,s))/(y1-y0),
                                 (max(x,r)-x0)/(x1-x0),(y1-min(y,s))/(y1-y0)]
        add(key,round(value,5),evidence)
    grid=sorted({a for entry in doc['paths'] if entry['kind']=='segment'
                 for (a,b),(c,d) in [entry['points']] if abs(a-c)<.01 and
                 min(x,r)-.01<=a<=max(x,r)+.01 and min(b,d)<=min(y,s) and max(b,d)>=max(y,s)})
    if len(grid)>=3:
        spacings=[(b-a)*factor for a,b in zip(grid,grid[1:])]
        if max(spacings)-min(spacings)>.002:
            issues.append('Unequal grid intervals on '+str(doc['sheet']))
        else:
            add('bay',round(sum(spacings)/len(spacings),5),
                {'text':'Grid intervals','x':grid,'method':'geometry','unit':'PDF points'})


def chosen_mark(intake, key):
    """Use the exact cited occurrence. Never identify an override with a rejected sheet."""
    marks = intake['facts'][key]
    choice = intake['decisions'].get(key)
    if choice is None:
        return marks[0]
    if 'index' in choice:
        return marks[choice['index']]
    return next(m for m in marks if m['value'] == choice['value'])


def cited_sheets(intake, keys):
    return sorted({mark['sheet'] for k in keys for mark in
                   ([chosen_mark(intake,k)] if k in intake['decisions'] else intake['facts'].get(k,[]))})


def validate_choice(key, choice, marks):
    if not isinstance(choice,dict) or set(choice)-{'value','reason','index'}:
        raise Review('Invalid decision for '+key)
    reason = choice.get('reason')
    if (not isinstance(reason,str) or not reason.strip() or len(reason)>500 or
            any(ord(c)<32 and c not in '\n\r\t' for c in reason)):
        raise Review('Give a reason of up to 500 characters for '+key)
    value = choice.get('value')
    indices = [i for i,m in enumerate(marks) if m['value']==value]
    if isinstance(value,bool) or not indices:
        raise Review('Select a cited value for '+key)
    if 'index' in choice and (type(choice['index']) is not int or choice['index'] not in indices):
        raise Review('The source must match the chosen value for '+key)
    return value


def reconcile(docs, decisions=None):
    """Resolve only unambiguous active revisions. Return unresolved values for review."""
    issues, warnings, facts = [],[],defaultdict(list)
    groups = defaultdict(list)
    for doc in docs:
        if not doc['sheet'] or not doc['revision']:
            issues.append(f'Unknown sheet or revision at {doc["hash"][:12]} page {doc["page"]}')
            doc['state']='unresolved'
            continue
        groups[doc['sheet']].append(doc)
    for sid,group in groups.items():
        numeric={d['revision'].isdigit() for d in group}
        if len(numeric)>1:
            issues.append('Mixed revision schemes on '+sid)
            for d in group:
                d['state']='unresolved'
            continue
        key=lambda d:int(d['revision']) if d['revision'].isdigit() else d['revision']
        latest=max(map(key,group))
        active=[]
        for d in group:
            d['state']='active' if key(d)==latest else 'superseded'
            if d['state']=='active':
                active.append(d)
        if len(active)>1:
            issues.append('Different pages for the same active sheet and revision '+sid)
        for d in active:
            if d['method']=='ocr':
                warnings.append('Confirm scan measurements on '+sid)
            for ref in d['references']:
                if ref not in groups:
                    warnings.append(f'{sid} refers to missing {ref}')
            def add(k,v,mark):
                facts[k].append({'value':v,'hash':d['hash'],'page':d['page'],'sheet':sid,
                                 'revision':d['revision'],'method':d['method'],**mark})
            for mark in d['marks']:
                try:
                    item=parse_mark(mark['text'])
                    if item:
                        add(*item,mark)
                except Review as exc:
                    issues.append(f'{sid} {exc} ({mark["text"]})')
            inspect_geometry(d,add,issues)
    params,conflicts={},{}
    for k,marks in facts.items():
        marks.sort(key=lambda m:(m['method']=='geometry',m['method']=='ocr',m['sheet'],m['page']))
        v=marks[0]['value']
        if any(m['value']!=v and not (m['method']=='geometry' and
               isclose(v,m['value'],abs_tol=.002)) for m in marks):
            conflicts[k]=marks
            if not decisions or k not in decisions:
                issues.append('Conflicting '+k)
                continue
            v=validate_choice(k,decisions[k],marks)
        params[k]=v
    if decisions and set(decisions)-conflicts.keys():
        raise Review('A decision no longer matches the active drawings')
    for key in ('length','width','thickness'):
        if key not in facts:
            issues.append('Missing '+key)
    return dict(params=params,facts=dict(facts),documents=docs,conflicts=conflicts,
                decisions=decisions or {},issues=issues,warnings=warnings)


def ingest(files, decisions=None):
    docs, seen, duplicates = [],set(),[]
    for item in files:
        data=item if isinstance(item,bytes) else Path(item).read_bytes()
        key=sha256(data).hexdigest()
        if key in seen:
            duplicates.append(key)
            continue
        seen.add(key)
        docs.extend(inspect_pdf(data))
    if not docs:
        raise Review('No input sheets')
    return {**reconcile(docs,decisions),'duplicates':duplicates}
