"""Recover the installation study from IFC4 task relationships and explicit target IDs."""
from collections import defaultdict
from hashlib import sha256

from ._coordination import compare_models
from ._exchange_geometry import solids
from ._ifc import _build_ifc
from ._ifc_import import _Reader
from ._ifc_work_cost import _attributes,_work
from ._ifc_work_read import _calendar,_graph,_one,_references,_verify
from ._installation import prepare_installation
from ._step_write import _list
from ._work_cost_data import label

_GROUP = "Vouch_Installation"


def write_installation(f,project,by_id,data):
    roots = _work(f,data["programme"],by_id)
    _attributes(f,roots[0],_GROUP,"basis",{k:data["specification"][k] for k in ("revision","source")})
    f.add("IFCRELDECLARES",f.guid("study","declarations"),"$","$","$",project,_list(roots))


def _recorded(reader):
    schedule, = [ref for ref,_ in reader.step.entities("IFCWORKSCHEDULE")]
    fields = reader.properties[schedule].get(_GROUP)
    if not fields or set(fields)!={"revision","source"}:
        raise ValueError("Expected an IFC4 assembly installation study")
    after = defaultdict(list)
    for _,link in reader.step.entities("IFCRELSEQUENCE"):
        if link[2]=="Predecessor":
            prior = reader.record(link[4],"IFCTASK")
            after[link[5]].append(label(prior[5]))
        elif link[2]!="Shared crew":
            raise ValueError("Expected an explicit predecessor or shared crew order")
    summaries = {}
    for _,relation in reader.step.entities("IFCRELNESTS"):
        parent = relation[4]
        task = reader.record(parent,"IFCTASK")
        if parent in summaries:
            raise ValueError("Expected one ordered list of children per work package")
        children = [label(reader.record(child,"IFCTASK")[5]) for child in _references(relation[5])]
        summaries[parent] = dict(id=label(task[5]),title=label(task[2]),children=children)
    if summaries:
        fields = dict(fields,breakdown=list(summaries.values()))
    tasks = []
    for ref,task in reader.step.entities("IFCTASK"):
        if ref in summaries:
            continue
        values = reader.properties[ref]["Vouch_Activity"]
        if values.get("metric")!="targets_each":
            raise ValueError("Expected an installation target count")
        targets = sorted(label(v) for k,v in values.items() if k.startswith("Target"))
        tasks.append(dict(id=label(task[5]),title=label(task[2]),zone=label(values["zone"]),
                          stage=label(values["stage"]),after=after[ref],targets=targets))
    return dict(fields,calendar=_calendar(reader,summaries),activities=tasks)


def _encode(model,study):
    return _build_ifc(model,solids(model),installation=study)


def read_installation_ifc(data,*,expected_sha256=None):
    """Recalculate all links, resource dates and component outputs. Never apply a returned revision."""
    if not isinstance(data,bytes) or (expected_sha256 is not None and sha256(data).hexdigest()!=expected_sha256):
        raise ValueError("Received IFC does not match the selected installation digest")
    reader = _Reader(data)
    if reader.step.schema!="IFC4" or any(reader.step.entities("IFCCOSTSCHEDULE")):
        raise ValueError("Expected a separate IFC4 assembly installation study")
    _one(reader.step.entities("IFCWORKSCHEDULE"),"installation schedule")
    model = reader.read(True)
    try:
        study = prepare_installation(model,_recorded(reader))
        expected = _Reader(_encode(model,study))
        result = _verify(_graph(reader,model),_graph(expected,expected.read(True)))
    except (KeyError,IndexError,TypeError,ArithmeticError,AttributeError) as err:
        raise ValueError("Incomplete IFC4 installation records") from err
    return dict(study,model=model,source_sha256=reader.digest,checked_roots=result)


def checked_installation(model,specification):
    study = prepare_installation(model,specification)
    raw = _encode(model,study)
    reopened = read_installation_ifc(raw)
    delta = compare_models(model,reopened["model"])
    if any(delta.get(k) for k in ("added","removed","changed","assemblies","connections")):
        raise ValueError("The IFC assembly schedule changed geometry or relationships")
    if (study["specification"]!=reopened["specification"] or study["programme"]!=reopened["programme"] or
            study["timeline"]["milestones"]!=reopened["timeline"]["milestones"]):
        raise ValueError("The reopened assembly programme differs from the installation study")
    return raw,reopened
