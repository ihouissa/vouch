"""Resolve explicit measured-building instructions against one saved revision."""
from copy import deepcopy
from decimal import Decimal
import re

from ._stock_common import _keys
from .civil_geometry import label, require

# Attribute names and native units in the measured floor specifications.
LEVELS = {'slab thickness':(None,'thickness','mm'), 'wall thickness':('walls','width','mm'),
          'wall height':('walls','height','m'), 'roof thickness':('roof','thickness','mm'),
          'ceiling thickness':('ceiling','thickness','mm'), 'floor elevation':(None,'top','m')}
CLAUSE = re.compile(r'(set|increase|decrease|reduce) (?:the )?(.+?) (to|by) '
                    r'(-?[0-9]{1,6}(?:\.[0-9]{1,6})?) ?(mm|cm|m)\.?')
FILL = r'(door|window) (width|height|offset|sill)'
SCALE = {'m':1000,'cm':10,'mm':1}


def _resolve(floors,rows,parts,target,selected):
    level = re.fullmatch(r'(.+?) on (.+)',target)
    if level and level[1] in LEVELS:
        choices = [(floor,row) for floor,row in zip(floors,rows)
                   if level[2] in (row['id'].casefold(), 'level '+str(floor['id']),
                                   ' '.join(row['name'].casefold().split()))]
        require(len(choices)==1,'Specify one unique level name or ID')
        floor,row = choices[0]
        layer,key,unit = LEVELS[level[1]]
        item = floor.get(layer) if layer else floor
        require(item is not None,'This level has no '+str(layer))
        return row['id'],row['id'],level[1],item,key,unit

    fill = re.fullmatch(r'selected '+FILL,target)
    if fill:
        require(selected,'Select a door or window in the saved model first')
        part = selected
    else:
        fill = re.fullmatch(FILL+r' of (l[0-9]+-[a-z0-9-]+)',target)
        require(fill,'Specify a level dimension or a door or window dimension and part ID')
        matches = [p for p in parts if p.casefold()==fill[3]]
        require(len(matches)==1,'Choose an existing door or window ID ending in -fill')
        part = matches[0]
    kind,key = fill[1],fill[2]
    require(parts[part]['type']==kind,'The model part is not a '+kind)
    require(key!='sill' or kind=='window','A door must start at the floor')
    for floor,row in zip(floors,rows):
        if part not in row['ids']:
            continue
        hosts = [(row['id'],floor['walls'])]
        for room,space in zip(floor['rooms'],row['rooms']):
            if room.get('partition'):
                hosts.append((space['id'].replace('-room-','-',1),room['partition']))
        for prefix,host in hosts:
            for cut in host['openings'] if host else []:
                if part==f"{prefix}-O{cut['id']}-fill":
                    return row['id'],part,kind+' '+key,cut,key,'m'
    raise ValueError('No matching opening in the saved model')


def apply(base,request):
    _keys(request,'instruction','part')
    message = label(request['instruction'],'Design change',600)
    part = request['part']
    require(part is None or isinstance(part,str) and part in base['parts'],'Select a part from this revision')
    floors = deepcopy(base['floors'])
    clauses = message.split(';')
    require(len(clauses)<=8,'Preview up to eight dimensions together')
    adjustments = []
    seen = set()
    for clause in clauses:
        match = CLAUSE.fullmatch(' '.join(clause.casefold().split()))
        require(match,'Use Set … to or Increase / Decrease … by with mm, cm or m')
        verb,target,mode,amount,unit = match.groups()
        require((verb=='set')==(mode=='to'),'Use Set with to, or Increase / Decrease with by')
        level,subject,dimension,item,key,native = _resolve(floors,base['rows'],base['parts'],target,part)
        require((subject,dimension) not in seen,'Only change a dimension once per preview')
        seen.add((subject,dimension))
        before = Decimal(str(item[key]))
        value = Decimal(amount)*SCALE[unit]/SCALE[native]
        if mode=='by':
            require(value>0,'Use a positive change amount')
            value = before+(value if verb=='increase' else -value)
        require(float(value)!=item[key],'This dimension is unchanged')
        adjustments.append(dict(level=level,target=subject,dimension=dimension,unit=native,
                                before=item[key],after=float(value)))
        item[key] = float(value)
    return floors,dict(request=request,base=base['rev'],adjustments=adjustments)
