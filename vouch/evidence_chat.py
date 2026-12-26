"""Read-only questions about one saved warehouse and its original documents."""
import re
from math import isclose

from . import tender
from .changes import EDITABLE
from .intake import FIELDS, LABELS, Review, parse_mark

LABEL = {name: key for name, (key, _) in FIELDS.items()} | LABELS
LABEL.update({'roof slope':'pitch', 'slab depth':'thickness', 'slab thk':'thickness',
              'floor thickness':'thickness', 'concrete strength':'concrete'})
IGNORE = set('''a about all an and any are at can check do does drawing drawings document documents
    file files find for from give have i in is it list me mention model my of on our pack please
    project say says search show spec specs specification specifications tell the these this to
    us we what where which with you'''.split())


def topic(question):
    if not isinstance(question,str) or not 1 <= len(question.strip()) <= 1000:
        raise Review('Enter a short question about the project files.')
    words = re.findall(r'\w+',question.casefold())
    phrase = ' ' + ' '.join(words) + ' '
    fields = {key for label,key in LABEL.items() if ' '+label+' ' in phrase}
    if re.search(r'\bhow thick (?:is |are )?(?:the )?(?:floor )?slabs?\b',phrase):
        fields.add('thickness')
    if len(fields)>1:
        raise Review('Check one measurement at a time so each comparison is clear.')
    field = next(iter(fields),None)
    terms = set(words)-IGNORE
    if not field and not terms:
        raise Review('Name a measurement or a phrase to look for in the documents.')
    return field, terms


def sources(project,state):
    """Read the original pack once and include any drawings added in later revisions."""
    folder = project.path.parent
    origin = state.get('tender_pack')
    pages = {(d['hash'],d['page']):d for d in state['intake']['documents']}
    indexed = set()
    if origin:
        pack = tender.read(folder,origin['id'])
        for doc in pack['documents']:
            key = doc['sha256']
            tender.original(folder,pack,key)
            indexed.add(key)
            for i,entry in enumerate(doc['entries']):
                page = pages.get((key,entry.get('page')))
                role = page['state'] if page else 'original' if key in origin['selected'] else 'reference'
                yield entry, key, doc['name'], i, page, role
    checked = set()
    for (key,number),page in pages.items():
        if key in indexed:
            continue
        if key not in checked:
            project.file(key)
            checked.add(key)
        for i,mark in enumerate(page['marks'],1):
            item = dict(text=mark['text'],page=number,box=mark['box'],method=page['method'],
                        location=f'Page {number} · line {i}')
            if page['method']=='ocr':
                item['confidence']=mark['score']
            try:
                fact=parse_mark(mark['text'])
                if fact:
                    item.update(field=fact[0],value=fact[1])
            except Review as error:
                item['warning']=str(error)
            yield item,key,page['sheet'] or key[:12],None,page,page['state']


def equal(a,b):
    if type(a) in (float,int) and type(b) in (float,int):
        return isclose(a,b,rel_tol=1e-10)
    return a==b


def answer(project,question,rev):
    field,terms=topic(question)
    state=project.read()
    if type(rev) is not int or state['rev']!=rev:
        raise Review('The project changed. Reload the saved study and ask again.')
    params=(state['model'] or {}).get('params',{})
    model=params.get(field)
    name=next((label for label,key in LABEL.items() if key==field),None)
    hits=[]
    values=[]
    for entry,key,filename,index,page,role in sources(project,state):
        parsed=entry.get('field')
        text=entry['text']
        if field:
            if parsed!=field and not (parsed is None and name in text.casefold()):
                continue
        elif not terms.issubset(re.findall(r'\w+',text.casefold())):
            continue
        hit=dict(entry,hash=key,name=filename,index=index,role=role)
        if len(text)>420:
            point=min((text.casefold().find(t) for t in terms if t in text.casefold()),default=0)
            start=max(0,point-80)
            hit['text']=('…' if start else '')+text[start:start+420]+('…' if start+420<len(text) else '')
        if page:
            hit.update(sheet=page['sheet'],revision=page['revision'])
        if field and parsed==field and role in ('active','reference'):
            value=entry['value']
            if len(values)<2 and not any(equal(value,v) for v in values):
                values.append(value)
            if model is not None:
                hit['agrees']=equal(value,model)
                hit['canPreview']=(not hit['agrees'] and index is not None and
                                   field in EDITABLE and type(value) in (int,float))
        hits.append(hit)
    # Surface differences first and show different values before repeated citations.
    hits.sort(key=lambda h:(h.get('agrees') is not False,h['role'] not in ('active','reference')))
    seen=set()
    first,rest=[],[]
    for hit in hits:
        key=(hit.get('value'),hit['role'])
        (rest if key in seen else first).append(hit)
        seen.add(key)
    if not hits:
        summary='No matching text found in the indexed files.'
    elif len(values)>1:
        summary='The documents give different values for '+name+'.'
    elif not values or model is None:
        summary='Found matching text. There is no direct model comparison.'
    elif equal(values[0],model):
        summary='The labelled '+name+' matches the saved model.'
    else:
        summary='The labelled '+name+' differs from the saved model.'
    citation=state.get('citations',{}).get(field)
    basis=None
    if citation:
        basis=citation['name']+' · '+citation['location']+' · '+citation['reason']
    elif field in state['edits']:
        basis='Manual model edit'
    return dict(summary=summary,rev=rev,question=question,field=field,label=name,modelValue=model,
                basis=basis,count=len(hits),matches=(first+rest)[:10])
