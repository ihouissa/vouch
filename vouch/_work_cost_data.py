"""Checked local project inputs shared by IFC management writers and readers."""
from collections import defaultdict
from datetime import date
from math import fsum,isclose

from ._exchange_geometry import number,solids


def label(value):
    if not isinstance(value,str) or not value.isprintable() or not value.strip() or len(value)>255:
        raise ValueError("Supply a printable schedule label up to 255 characters")
    return value


def _day(s):
    if not isinstance(s,str) or date.fromisoformat(s).isoformat()!=s:
        raise ValueError("Use YYYY-MM-DD for work schedule dates")
    return s


def _list(values):
    if (not isinstance(values,list) or len(values)>512 or not all(isinstance(v,str) for v in values)
            or len(set(values))!=len(values)):
        raise ValueError("Supply up to 512 distinct holiday dates")
    return sorted(map(_day,values))


def _calendar(settings):
    if not isinstance(settings,dict) or set(settings)-{"start","workdays","holidays","crew_holidays","resources"}:
        raise ValueError("Supply a dated programme with working days, crews and any holidays")
    days = settings.get("workdays")
    if (not isinstance(days,list) or not days or not all(type(v) is int and 0<=v<=6 for v in days)
            or len(set(days))!=len(days)):
        raise ValueError("Working days must be distinct integers from 0 to 6")
    values = settings.get("resources")
    if not isinstance(values,dict) or not 1<=len(values)<=32:
        raise ValueError("Provide a resource entry for each stage")
    teams = set()
    for stage,row in values.items():
        label(stage)
        if not isinstance(row,dict) or set(row)!={"crew","per_day"} or not 0<number(row["per_day"])<=1e9:
            raise ValueError("Each stage needs one crew and a positive productivity rate")
        teams.add(label(row["crew"]))
    off = settings.get("crew_holidays",{})
    if not isinstance(off,dict) or set(off)-teams:
        raise ValueError("Unknown holiday calendar crew")
    return dict(start=_day(settings.get("start")),workdays=sorted(days),holidays=_list(settings.get("holidays",[])),
                crew_holidays={k:dates for k,v in sorted(off.items()) if (dates:=_list(v))},
                resources={k:dict(v) for k,v in sorted(values.items())})


def _measure(model):
    if (not isinstance(model,dict) or model.get("ifc_source_schema") or model.get("facilities")
            or model.get("terrains") or model.get("alignments")):
        raise ValueError("The warehouse work and cost schedule requires IFC4 physical products")
    label(model.get("project_id"))
    bodies = solids(model)
    if len(bodies)>5000:
        raise ValueError("Review up to 5000 measured products per schedule")
    grouped = defaultdict(list)
    for body in bodies:
        item = body.element
        if item.get("remeasure_required") or not isinstance(item.get("sources"),list) or not item["sources"]:
            raise ValueError(f"{body.id}: provide source references and resolve remeasurement")
        fields = item.get("quantities")
        if not isinstance(fields,dict) or not fields:
            raise ValueError(f"{body.id}: missing commercial quantities")
        if "frame_kg" in fields:
            label(item.get("parent"))
        for metric,value in fields.items():
            label(metric)
            v = number(value)
            if v<0 or v>1e9 or (metric.endswith("_each") and not v.is_integer()):
                raise ValueError(f"Invalid measured amount {metric}")
            grouped[metric].append(v)
    totals = {metric:round(fsum(values),9) for metric,values in grouped.items()}
    declared = model.get("totals",totals)
    if (not isinstance(declared,dict) or declared.keys()!=totals.keys()
            or not all(isclose(v,number(declared[key]),rel_tol=0,abs_tol=1e-9) for key,v in totals.items())):
        raise ValueError("The declared totals differ from product quantities")
    return dict(model,totals=totals),bodies


def prepare(model,config):
    """Apply the same measured bill, ordering and crew rules as the package."""
    from .estimate import estimate
    from .programme import sequence
    if not isinstance(config,dict) or set(config)-{"basis","currency","rates","programme"}:
        raise ValueError("Supply only a programme, rate basis, currency and measured rates")
    calendar = _calendar(config.get("programme"))
    rates = config.get("rates",{})
    if not isinstance(rates,dict) or not all(isinstance(v,dict) for v in rates.values()):
        raise ValueError("Expected rate components by measured metric")
    currency,basis = config.get("currency"),config.get("basis")
    if currency is not None and currency not in ("NZD","AUD"):
        raise ValueError("Use NZD or AUD for a priced study")
    if basis is not None:
        label(basis)
    source,bodies = _measure(model)
    if set(rates)-source["totals"].keys():
        raise ValueError("Rate without a measured quantity")
    config = dict(programme=calendar,rates=rates,currency=currency,basis=basis)
    try:
        bill = estimate(source,config)
        programme = sequence(source,calendar)
    except (KeyError,TypeError,ZeroDivisionError,OverflowError,ArithmeticError) as error:
        raise ValueError("Inconsistent rates, quantities or programme horizon") from error
    if not bill["rows"] or set(calendar["resources"])!={task["stage"] for task in programme["tasks"]}:
        raise ValueError("Every priced or planned stage must have measured products")
    linked = [uid for task in programme["tasks"] for uid in task["parts"]]
    if len(linked)!=len(bodies) or set(linked)!={b.id for b in bodies}:
        raise ValueError("Each selected product must be installed by one activity")
    for task in programme["tasks"]:
        label(task["id"])
        label(task["zone"])
    return dict(model=source,bodies=bodies,study=config,bill=bill,programme=programme)
