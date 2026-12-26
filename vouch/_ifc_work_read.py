"""Read and recheck the local IFC4 schedule graph using native assignments."""
from collections import Counter
from hashlib import sha256

from ._exchange_geometry import number
from ._ifc_import import _Reader
from ._step_reader import Entity,Ref
from ._work_cost_data import label,prepare

_OBJECTS = {"IFCWORKSCHEDULE","IFCCOSTSCHEDULE","IFCTASK","IFCCOSTITEM","IFCCREWRESOURCE","IFCWORKCALENDAR"}
_LINKS = {"IFCRELASSIGNSTOPROCESS","IFCRELASSIGNSTOPRODUCT","IFCRELASSIGNSTOCONTROL","IFCRELNESTS",
          "IFCRELSEQUENCE","IFCRELDECLARES"}
_INNER = {"IFCTASKTIME","IFCRECURRENCEPATTERN","IFCWORKTIME","IFCTIMEPERIOD","IFCCOSTVALUE",
          "IFCMEASUREWITHUNIT","IFCPROPERTYSINGLEVALUE"}
_COMPONENTS = {"material","waste","labour_h","labour_rate","plant_h","plant_rate"}


def _one(rows,description):
    rows = tuple(rows)
    if len(rows)!=1:
        raise ValueError("Expected exactly one "+description)
    return rows[0]


def _references(rows):
    if not isinstance(rows,tuple) or not rows or not all(isinstance(ref,Ref) for ref in rows):
        raise ValueError("Incomplete management assignment")
    if len(set(rows))!=len(rows):
        raise ValueError("Repeated management assignment")
    return rows


def _calendar(reader,summaries=()):
    step = reader.step
    _,work = _one(step.entities("IFCWORKSCHEDULE"),"work schedule")
    start = label(work[11]).partition("T")[0]
    days,common,off = None,None,{}
    calendars = {}
    for key,entry in step.entities("IFCWORKCALENDAR"):
        regular = _one(_references(entry[6]),"regular work period")
        shifts = reader.record(regular,"IFCWORKTIME")
        pattern = reader.record(shifts[3],"IFCRECURRENCEPATTERN")
        if pattern[0]!=".WEEKLY." or not isinstance(pattern[2],tuple) or not all(type(d) is int for d in pattern[2]):
            raise ValueError("Expected weekly native work calendars")
        weekdays = tuple(sorted(d-1 for d in pattern[2]))
        dates,local = [],[]
        for slot in _references(entry[7]) if entry[7] is not None else ():
            exc = reader.record(slot,"IFCWORKTIME")
            if exc[0] not in ("Project","Crew","Project and crew") or exc[4]!=exc[5]:
                raise ValueError("Unknown or multi-day calendar exception")
            if exc[0]!="Crew":
                dates.append(label(exc[4]))
            if exc[0]!="Project":
                local.append(label(exc[4]))
        dates.sort()
        if days is not None and (days!=weekdays or common!=dates):
            raise ValueError("Project days differ between crew calendars")
        days,common = weekdays,dates
        name = label(entry[2])
        if name in calendars.values():
            raise ValueError("Duplicate crew calendar")
        calendars[key] = name
        if local:
            off[name] = sorted(local)
    if not calendars:
        raise ValueError("No crew calendars")
    assigned,used = {},{}
    for _,rel in step.entities("IFCRELASSIGNSTOCONTROL"):
        if rel[6] not in calendars:
            continue
        for ref in _references(rel[4]):
            if ref in assigned:
                raise ValueError("Conflicting activity calendars")
            assigned[ref] = calendars[rel[6]]
    for _,rel in step.entities("IFCRELASSIGNSTOPROCESS"):
        team = _one(_references(rel[4]),"crew assignment")
        crew = label(reader.record(team,"IFCCREWRESOURCE")[2])
        if rel[6] in used or assigned.get(rel[6])!=crew:
            raise ValueError("Missing or conflicting activity crew")
        used[rel[6]] = crew
    resources = {}
    for ref,task in step.entities("IFCTASK"):
        if ref in summaries:
            if ref in used or ref in assigned:
                raise ValueError("An installation summary cannot consume a crew or calendar")
            continue
        if ref not in used:
            raise ValueError("Expected a crew resource per activity")
        fields = reader.properties[ref].get("Vouch_Activity",{})
        stage = label(fields.get("stage"))
        resource = dict(crew=used[ref],per_day=number(fields.get("per_day")))
        if resources.setdefault(stage,resource)!=resource:
            raise ValueError("Productivity or crew differs across a stage")
    return dict(start=start,workdays=list(days),holidays=common,crew_holidays=off,resources=resources)


def _study(reader):
    step = reader.step
    _,schedule = _one(step.entities("IFCCOSTSCHEDULE"),"cost schedule")
    currency = [item[0] for _,item in step.entities("IFCMONETARYUNIT")]
    rates = {}
    for ref,item in step.entities("IFCCOSTITEM"):
        fields = reader.properties[ref].get("Vouch_Cost",{})
        if item[7] is None:
            continue
        metric = label(item[5])
        if metric in rates:
            raise ValueError("Duplicate measured cost item")
        values = {k:number(v) for k,v in fields.items() if k in _COMPONENTS}
        rates[metric] = dict(unit=label(fields.get("unit")),**values)
    return dict(programme=_calendar(reader),basis=schedule[3],rates=rates,
                currency=_one(currency,"monetary unit") if currency else None)


def _anchors(reader,model):
    """Identify native quantity records by their owning product and metric."""
    identifiers = {Ref(e["ifc_source"]["record"]):e for e in model["elements"]}
    known = {r:("product",item["ifc_guid"],item["id"]) for r,item in identifiers.items()}
    known[reader.project_ref] = ("project",reader.project[0])
    for _,rel in reader.step.entities("IFCRELDEFINESBYPROPERTIES"):
        data = reader.record(rel[5])
        if data.name!="IFCELEMENTQUANTITY" or data[2]!="Vouch_Measurements":
            continue
        host = _one(_references(rel[4]),"measurement owner")
        if host not in identifiers:
            continue
        item = identifiers[host]
        for q in _references(data[5]):
            field = reader.record(q,"IFCQUANTITYLENGTH","IFCQUANTITYAREA","IFCQUANTITYVOLUME",
                                  "IFCQUANTITYWEIGHT","IFCQUANTITYCOUNT")
            if q in known or field[0] not in item["quantities"] or field[2] is not None:
                raise ValueError("Unexpected or shared product measurement")
            if number(field[3])!=number(item["quantities"][field[0]]):
                raise ValueError("A native product quantity disagrees with its product trace")
            known[q] = ("measurement",item["ifc_guid"],field.name,*field.args)
    units = _references(reader.record(reader.project[8],"IFCUNITASSIGNMENT")[0])
    for ref in units:
        unit = reader.record(ref,"IFCSIUNIT","IFCMONETARYUNIT")
        known[ref] = ("unit",unit.name,*unit.args)
    return known,tuple(sorted((known[k] for k in units),key=repr))


def _graph(reader,model):
    """Compare semantic roots and direct references. Ignore STEP record ordering."""
    known,units = _anchors(reader,model)
    roots = dict(reader.step.entities(*_OBJECTS,*_LINKS))
    for ref,rel in reader.step.entities("IFCRELDEFINESBYPROPERTIES"):
        if any(r in roots for r in _references(rel[4])):
            group = reader.record(rel[5],"IFCPROPERTYSET")
            roots[ref],roots[rel[5]] = rel,group
    named = {ref:(item.name,label(item[0])) for ref,item in roots.items()}
    if len({key for name,key in named.values()})!=len(roots):
        raise ValueError("Duplicate global identity in schedule")
    known.update(named)
    unordered = {"IFCRELASSIGNSTOPROCESS":{4},"IFCRELASSIGNSTOPRODUCT":{4},"IFCRELASSIGNSTOCONTROL":{4},
                 "IFCRELDECLARES":{5},"IFCPROPERTYSET":{4},"IFCRELDEFINESBYPROPERTIES":{4},
                 "IFCWORKCALENDAR":{6,7},"IFCRECURRENCEPATTERN":{2},"IFCCOSTITEM":{8}}
    seen = set()
    def normalize(v,depth=0):
        if depth>12:
            raise ValueError("Nested or cyclic schedule value")
        if isinstance(v,Ref):
            if v not in known:
                child = reader.record(v,*_INNER)
                seen.add(v)
                known[v] = normalize(child,depth+1)
            return known[v]
        if isinstance(v,Entity):
            values = []
            for pos,field in enumerate(v.args):
                attr = normalize(field,depth+1)
                if field is not None and pos in unordered.get(v.name,()):
                    if not isinstance(field,tuple):
                        raise ValueError("Incorrect assignment or item list")
                    attr = tuple(sorted(attr,key=repr))
                values.append(attr)
            return (v.name,*values)
        if isinstance(v,tuple):
            return tuple(normalize(item,depth+1) for item in v)
        return v
    result = {named[r]:normalize(e) for r,e in roots.items()}
    for ref,item in reader.step.entities(*(_INNER-{"IFCPROPERTYSINGLEVALUE","IFCMEASUREWITHUNIT"})):
        if ref not in seen:
            raise ValueError("An unassigned management value remains in the file")
    result[("IFCUNITASSIGNMENT","study")] = units
    return result


def _verify(actual,expected):
    counts = Counter()
    for key in sorted(actual.keys()|expected.keys()):
        if actual.get(key)!=expected.get(key):
            raise ValueError(f"{key[0]} {key[1]} differs from the measured programme or estimate")
        counts[key[0]] += 1
    return dict(counts)


def read_work_cost_ifc(data,*,expected_sha256=None):
    """Recalculate the local IFC4 exchange. Never execute source expressions."""
    if not isinstance(data,bytes) or (expected_sha256 is not None and sha256(data).hexdigest()!=expected_sha256):
        raise ValueError("Received IFC does not match the selected study digest")
    reader = _Reader(data)
    if reader.step.schema!="IFC4":
        raise ValueError("Expected a warehouse IFC4 work and cost study")
    model = reader.read(True)
    from ._ifc_work_cost import _encode
    try:
        source = prepare(model,_study(reader))
        actual = _graph(reader,source["model"])
        expected = _Reader(_encode(source))
        counts = _verify(actual,_graph(expected,expected.read(True)))
    except (KeyError,IndexError,TypeError,ArithmeticError,AttributeError) as exc:
        raise ValueError("Incomplete IFC4 management records") from exc
    source.pop("bodies")
    source.update(source_sha256=reader.digest,checked_roots=counts,review_required=True,issue_allowed=False,
                  scope="Recomputed work and measured cost links. No quotation, calendar approval or release.")
    return source
