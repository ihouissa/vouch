"""Native task status and dated target evidence on an immutable local installation IFC."""
from hashlib import sha256

from ._ifc import _File
from ._ifc_import import _Reader
from ._ifc_work_cost import _attributes
from ._installation_ifc import read_installation_ifc
from ._progress import prepare_progress
from ._step_reader import parse_step
from ._step_write import _list,_real,_text

_REPORT = "Study_ProgressReport"
_ITEM = "Study_TargetObservation"
_COUNTS = "Study_TargetCounts"
_META = ("installation_sha256","revision","source","status_time")


def _optional(s):
    return _text(s) if s is not None else "$"


def _revise(f,index,row,args):
    f.records[index-1] = f"#{index}={row.name}{_list(args)};"


def _status(f,step,ref,task,summary,moment):
    timing = step.entity(task[11],"IFCTASKTIME")
    if timing[0]!=task[5] or len(timing.args)!=20 or len(task.args)!=13:
        raise ValueError("Expected the dated installation task and its timing record")
    ratio = summary["completion"]
    # IFC4 IfcPositiveRatioMeasure excludes zero. The custom counts and task
    # status preserve the distinction between measured zero and unknown.
    tail = (_text(moment),"$",_optional(summary["actual_start"]),_optional(summary["actual_finish"]),
            "$",_real(ratio) if ratio else "$")
    original = [_optional(v) if i!=13 else v or "$" for i,v in enumerate(timing.args[4:14],4)]
    _revise(f,task[11].id,timing,[_text(timing[0]),".USERDEFINED.","'Planned with supplied observations'",
                              timing[3],*original,*tail])
    _revise(f,ref.id,task,[_text(task[0]),"$",_text(task[2]),"$","$",_text(task[5]),"$",
                          _text(summary["status"]),"$",".F.","$",f"#{task[11].id}",".CONSTRUCTION."])
    _attributes(f,f"#{ref.id}",_COUNTS,task[5],{k:summary[k] for k in (
        "targets","reported","started","finished","unknown","products","finished_products",
        "minimum_completion","maximum_completion")})


def _source(data,model):
    """Accept the local ordered one-line record form only. Preserve all unrelated bytes."""
    step = parse_step(data)
    f = _File(model["project_id"])
    header,_,body = data.partition(b"\nDATA;\n")
    section,_,tail = body.rpartition(b"\nENDSEC;\n")
    f.records = section.decode("ascii").splitlines()
    if (not header or tail!=b"END-ISO-10303-21;\n" or len(f.records)!=len(step.records)
            or any(not line.startswith(f"#{i}=") or i not in step.records for i,line in enumerate(f.records,1))
            or f.finish()!=data):
        raise ValueError("Select the local unmodified installation IFC as the baseline")
    f.used.update(e[0] for e in step.records.values() if e.args and isinstance(e[0],str) and len(e[0])==22)
    if any(e[2] in (_REPORT,_ITEM,_COUNTS) for _,e in step.entities("IFCPROPERTYSET")):
        raise ValueError("The baseline uses reserved progress property sets")
    return f,step


def _encode(data,study,report):
    model = study["model"]
    f,step = _source(data,model)
    ref, = [r for r,_ in step.entities("IFCWORKSCHEDULE")]
    fields = {k:report["specification"][k] for k in _META}
    fields.update(specification_sha256=report["specification_sha256"],scope=report["scope"])
    _attributes(f,f"#{ref.id}",_REPORT,"evidence",fields)
    for ref,task in step.entities("IFCTASK"):
        _status(f,step,ref,task,report["tasks"][task[5]],report["status_time"])
    ids = {e["id"]:e["ifc_source"]["record"] for e in model["elements"]}
    ids.update({v[7]:r.id for r,v in step.entities("IFCELEMENTASSEMBLY")})
    for uid,row in report["targets"].items():
        _attributes(f,f"#{ids[uid]}",_ITEM,uid,
                    {k:row[k] for k in ("target","activity","reported","state","source","start","finish",
                                        "planned_start","planned_finish","product_count")})
    return f.finish(),len(step.records)-2*len(report["tasks"])


def _observed(reader):
    ref, = [r for r,_ in reader.step.entities("IFCWORKSCHEDULE")]
    fields = reader.properties[ref][_REPORT]
    records = []
    for groups in reader.properties.values():
        if _ITEM not in groups:
            continue
        row = groups[_ITEM]
        if row["reported"]==".T.":
            records.append({k:row.get(k) for k in ("target","source","start","finish")})
    return dict({k:fields[k] for k in _META},observations=records)


def _check(baseline,study,returned):
    try:
        reader = _Reader(returned)
        spec = _observed(reader)
        report = prepare_progress(study,spec)
        expected,preserved = _encode(baseline,study,report)
        target = parse_step(expected)
        if reader.step.schema!="IFC4" or reader.step.records!=target.records:
            raise ValueError("IFC records differ from the baseline and reported target dates")
        if len(reader.read(True)["elements"])!=len(study["model"]["elements"]):
            raise ValueError("The progress IFC changed the product set")
    except (KeyError,IndexError,TypeError,AttributeError,ArithmeticError,RecursionError) as err:
        raise ValueError("Incomplete progress IFC. Select a local progress study and its installation baseline") from err
    return dict(report,ifc_sha256=reader.digest,preserved_records=preserved,
                status_records=2*len(report["tasks"]),checked_records=len(target.records))


def read_progress_ifc(installation,received,*,expected_sha256=None):
    """Recover observations, then recalculate the expected IFC4 records against the original plan."""
    if not isinstance(received,bytes) or (expected_sha256 is not None and sha256(received).hexdigest()!=expected_sha256):
        raise ValueError("The returned progress file differs from the requested digest")
    study = read_installation_ifc(installation)
    return _check(installation,study,received)


def checked_progress(installation,specification):
    study = read_installation_ifc(installation)
    report = prepare_progress(study,specification)
    output,_ = _encode(installation,study,report)
    result = _check(installation,study,output)
    if any(result.get(k)!=v for k,v in report.items()):
        raise ValueError("The IFC4 record differs from the supplied observations")
    return output,result,study["model"]


def compare_progress(installation,previous,current):
    """Replay both source records against the same installation study."""
    from ._progress import difference
    study = read_installation_ifc(installation)
    return difference(_check(installation,study,previous),_check(installation,study,current))
