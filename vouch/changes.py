"""A constrained request language. No evaluation of document instructions."""
import re
from math import isfinite
from .intake import Review, LENGTH, FIELDS

NUM = r'(\d+(?:\.\d+)?)'
ANGLE = r'\s*(?:deg(?:ree)?s?|°)'
DIST = r'\s*(mm|cm|m(?:et(?:er|re)s?)?)'
WORDS = 'zero one two three four five six seven eight nine ten eleven twelve'.split()
EDITABLE={key for key,_ in FIELDS.values()}


def request(message, params):
    if not isinstance(message,str) or not message.strip() or len(message)>1000:
        raise Review('Expected a short edit instruction')
    text=message.lower().strip(' .\n').replace('-metre',' metre').replace('-meter',' meter')
    text=re.sub(r'\s+',' ',text)
    text=re.sub(r'\b('+'|'.join(WORDS)+r')\b',lambda m:str(WORDS.index(m[0])),text)
    ops={}
    for clause in re.split(r'\s*(?:,\s*(?:and )?|\band\b|;)\s*',text):
        if re.fullmatch(r'(?:keep|retain) (?:the )?(?:existing )?cladding(?: specification)?',clause):
            if 'cladding' not in params:
                raise Review('Cladding is unknown')
            continue
        if re.fullmatch(r'update (?:all )?(?:affected )?outputs',clause):
            continue
        angle=re.fullmatch(r'(increase|raise|decrease|reduce|lower|set|change) (?:the )?'
                           r'(?:warehouse )?(?:roof )?pitch (by|to) '+NUM+ANGLE,clause)
        bay=re.fullmatch(r'add (?:another |an? |one more |1 )?'+NUM+DIST+
                         r' bay(?: (?:at|to) (?:the )?west(?:ern)?(?: end)?)?',clause)
        uniform=re.fullmatch(r'add (?:another |a |1 |1 more )?bay(?: (?:at|to) (?:the )?west(?:ern)?(?: end)?)?',clause)
        setting=re.fullmatch(r'(set|change|increase|raise|reduce|decrease|lower) (?:the )?'
                             r'(?:warehouse )?([a-z ]+?) (to|by) '+NUM+DIST,clause)
        if angle:
            verb,mode,value=angle.groups()
            if mode=='by' and verb in ('set','change'):
                raise Review('Use increase or decrease with a relative angle')
            if 'pitch' not in params:
                raise Review('No existing pitch')
            direction=-1 if verb in ('decrease','reduce','lower') else 1
            key='pitch'
            new=float(value) if mode=='to' else params[key]+direction*float(value)
            if mode=='to' and verb not in ('set','change') and (new-params[key])*direction<0:
                raise Review('Conflicting pitch direction')
        elif bay or uniform:
            distance=float(bay[1])*LENGTH.get(bay[2],1) if bay else params.get('bay')
            if not distance or abs(distance-params.get('bay',0))>1e-8:
                raise Review('The new bay must match the documented spacing')
            key='length'
            new=params[key]+distance
        elif setting:
            verb,label,mode,value,unit=setting.groups()
            label={'length':'slab length','width':'slab width'}.get(label,label)
            if label not in FIELDS or FIELDS[label][1]!=LENGTH:
                raise Review('Unknown dimension '+label)
            key=FIELDS[label][0]
            if key not in params:
                raise Review('No documented '+label)
            new=float(value)*LENGTH.get(unit,1)
            if mode=='by':
                if verb in ('set','change'):
                    raise Review('Use increase or decrease with a relative length')
                new=params[key]+(-new if verb in ('reduce','decrease','lower') else new)
            elif verb not in ('set','change'):
                raise Review('Use set for an absolute length or by for a relative length')
        else:
            raise Review('Unrecognised edit. No changes applied. Clause: '+clause)
        if key in ops:
            raise Review('More than one change to '+key)
        ops[key]=round(new,12)
    return validated(ops,params)


def validated(changes,params):
    if not isinstance(changes,dict) or not changes:
        raise Review('No parameter changes')
    for k,v in changes.items():
        if k not in EDITABLE or k not in params or type(v) not in (float,int) or not isfinite(v):
            raise Review('Invalid or unavailable parameter '+str(k))
    if all(params[k]==v for k,v in changes.items()):
        raise Review('No parameter changes')
    return changes


def difference(old,new):
    if not old or not new:
        return {'availability':'available' if new else 'requires review'}
    def index(model):
        return {e['id']:e for e in model['elements']}
    a,b=index(old),index(new)
    def numeric(ka,kb):
        return {k:round(kb.get(k,0)-ka.get(k,0),10)
                for k in sorted(ka.keys()|kb.keys()) if ka.get(k)!=kb.get(k)}
    return {'parameters':{k:[old['params'].get(k),v] for k,v in new['params'].items()
                          if v!=old['params'].get(k)},
            'added':sorted(b.keys()-a.keys()),'removed':sorted(a.keys()-b.keys()),
            'changed':sorted(k for k in a.keys()&b.keys() if a[k]!=b[k]),
            'quantities':numeric(old['totals'],new['totals']),
            'frames':len(new['frames'])-len(old['frames']),
            'analysis':numeric(old['analysis'].get('summary',{}),new['analysis'].get('summary',{})),
            'wind':'Blocked pending site and code inputs. Recheck geometry before issue.'}
