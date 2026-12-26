"""Calibrated takeoffs from the original bytes of a tender drawing."""
import base64
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

from ._stock_common import _keys, _text
from .exchange import measurement_files, pdf_vectors, audit_measurements
from .intake import Review
from .quantities import paper_schedule
from .project import digest, encode
from .tender import original


def _source(folder,pack,key,page):
    doc=next((d for d in pack['documents'] if d['sha256']==key and d['kind']=='pdf'),None)
    if not doc or not 1<=page<=len(doc['pages']):
        raise Review('Select an original PDF page from the current pack')
    raw=original(folder,pack,key)
    root=folder/'measurements'/pack['id']/key/str(page)
    return doc,raw,root


def _record(path):
    data=(path/'receipt.json').read_bytes()
    if sha256(data).hexdigest()!=path.name:
        raise Review('Measurement record failed its integrity check')
    return dict(json.loads(data),id=path.name)


def _saved_sets(root):
    return [path for path in root.glob('*') if re.fullmatch('[0-9a-f]{64}',path.name)]


def outlines(edges, scale):
    """Follow the next clockwise edge at each endpoint, once per directed edge.

    Keep both exterior and interior cycles. Ignore dangling lines, duplicate
    segments, self-crossings and ambiguous walks. Never invent a closing edge.
    """
    from math import atan2
    from .civil_geometry import CivilError, area, ring
    graph = {}
    for key,item in edges.items():
        a,b = map(tuple,item['points_pt'])
        graph.setdefault(a,{}).setdefault(b,key)
        graph.setdefault(b,{}).setdefault(a,key)
    leaves = [p for p,neighbours in graph.items() if len(neighbours)==1]
    while leaves:
        p = leaves.pop()
        if graph[p]:
            q = next(iter(graph[p]))
            del graph[p][q],graph[q][p]
            if len(graph[q])==1:
                leaves.append(q)
    turn = {}
    for p,neighbours in graph.items():
        order = sorted(neighbours,key=lambda q:atan2(q[1]-p[1],q[0]-p[0]))
        for i,q in enumerate(order):
            turn[q,p] = (p,order[i-1])
    candidates = {}
    while turn:
        start = step = next(iter(turn))
        keys,points = [],[]
        while step in turn:
            a,b = step
            points.append(a)
            keys.append(graph[a][b])
            step = turn.pop(step)
        signature = tuple(sorted(keys))
        if step!=start or not 3<=len(keys)<=256 or signature in candidates:
            continue
        try:
            boundary = ring(points)
        except CivilError:
            continue
        candidates[signature] = dict(edges=keys,estimated_m2=area(boundary)*(scale*.0254/72)**2)
    return sorted(candidates.values(),key=lambda c:-c['estimated_m2'])


def inspect(folder,pack,key,page):
    doc,raw,root=_source(folder,pack,key,page)
    sheet=pdf_vectors(raw)['pages'][page-1]
    scales=sheet['printed_scales']
    if len(scales)!=1 or not 1<=scales[0]<=100000:
        raise Review('Use one printed 1:N scale on this sheet')
    if len(sheet['edges'])>4000:
        raise Review('Choose a simpler sheet with up to 4,000 straight edges')
    saved=sorted((_record(p) for p in _saved_sets(root)),key=lambda r:r['created'],reverse=True)
    return dict(page=page,sheet=doc['pages'][page-1].get('sheet') or f'Page {page}',scale=scales[0],
                media=sheet['media_pt'],edges=sheet['edges'],saved=saved,
                outlines=outlines(sheet['edges'],scales[0]))


def measure(folder,pack,key,page,data):
    _keys(data,'scale','source','controls','marks')
    doc,raw,root=_source(folder,pack,key,page)
    source=_text(data['source'])
    if len(source)>180 or not isinstance(data['controls'],list) or len(data['controls'])!=2:
        raise Review('Give two perpendicular control lengths and a source up to 180 characters')
    controls=[]
    for row in data['controls']:
        _keys(row,'edge','length_m')
        controls.append(dict(row,source=source))
    if not isinstance(data['marks'],list) or not 1<=len(data['marks'])<=50:
        raise Review('Select one to 50 measurements')
    marks=[]
    seen=set()
    for i,mark in enumerate(data['marks'],1):
        _keys(mark,'kind','subject','edges')
        if not isinstance(mark['edges'],list) or not all(isinstance(e,str) for e in mark['edges']):
            raise Review('Choose recorded edges')
        keys=tuple(sorted(mark['edges']))
        if keys in seen:
            raise Review('The same measurement is listed twice')
        seen.add(keys)
        marks.append(dict(mark,id=f'M{i}',source=source))
    sheet=doc['pages'][page-1]
    now=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    spec=dict(source_sha256=key,revision=sheet.get('revision') or 'Unverified',source=source,
              author='Vouch review',created_at=now,pages=[dict(sheet=sheet.get('sheet') or f'Page {page}',
              page=page,scale=data['scale'],tolerance_mm=.1,controls=controls,marks=marks)])
    files=measurement_files(raw,spec)
    study=json.loads(files['measurements.json'])
    files['quantities.xlsx']=paper_schedule(study,doc['name'])
    out=BytesIO()
    with ZipFile(out,'w',ZIP_DEFLATED) as archive:
        for name,body in files.items():
            archive.writestr(name,body)
    body=out.getvalue()
    receipt=dict(page=page,pack=pack['id'],file=key,source=source,created=now,marks=study['marks'],
                 calibration=study['calibrations'][0],archive=sha256(body).hexdigest())
    uid=digest(receipt)
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    with TemporaryDirectory(dir=root) as tmp:
        path=Path(tmp)
        (path/'review.zip').write_bytes(body)
        (path/'receipt.json').write_text(encode(receipt))
        if not (root/uid).exists():
            try:
                path.rename(root/uid)
            except OSError:
                if not (root/uid).is_dir():
                    raise
    return _record(root/uid)


def download(folder,pack,key,page,uid,name):
    _,_,root=_source(folder,pack,key,page)
    path=root/uid
    if not re.fullmatch('[0-9a-f]{64}',uid) or not path.is_dir():
        raise Review('Unknown measurement record')
    record=_record(path)
    body=(path/'review.zip').read_bytes()
    if (sha256(body).hexdigest()!=record['archive'] or record['page']!=page or
            record['file']!=key or record['pack']!=pack['id']):
        raise Review('Measurement files failed their integrity check')
    if name=='review.zip':
        return body
    with ZipFile(BytesIO(body)) as archive:
        return archive.read(name)


def audit(folder,pack,key,page,uid,data):
    _keys(data,'pdf')
    if not isinstance(data['pdf'],str) or not 0<len(data['pdf'])<=26_666_668:
        raise Review('Use a returned PDF up to 20 MB')
    raw=base64.b64decode(data['pdf'],validate=True)
    if len(raw)>20_000_000:
        raise Review('Use a returned PDF up to 20 MB')
    spec=json.loads(download(folder,pack,key,page,uid,'measurement-input.json'))
    return audit_measurements(original(folder,pack,key),spec,raw)
