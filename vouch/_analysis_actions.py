"""Signed physical-member diagrams, concurrent actions and envelope transitions."""
from __future__ import annotations

import csv
from decimal import Decimal, localcontext
from io import StringIO
from itertools import combinations
import math

from .analysis import AnalysisError, _ids, _number
from ._analysis_capacity import _basis, _COMPONENTS
from ._analysis_loads import fingerprint
from ._analysis_extrema import bernstein, hull_maximum
from ._analysis_modes import numerical


def _roots(poly):
    """Solve a quadratic in segment fraction. Retain only roots in [0,1]."""
    c,b,a = poly
    if not a:
        candidates = (-c/b,) if b else ()
    else:
        disc = b*b-4*a*c
        if disc<0:
            return []
        if disc:
            r = disc.sqrt()
            q = -(b+(r if b>=0 else -r))/2
            candidates = q/a,c/q
        else:
            candidates = (-b/(2*a),)
    return sorted({float(t) for t in candidates if 0<=t<=1})


def _polynomial(p,t):
    return math.fsum((p[0],t*p[1],t*t*p[2]))


def _station(span,t):
    if t==0.:
        return span["start_m"]
    if t==1.:
        return span["end_m"]
    return span["start_m"]+(span["end_m"]-span["start_m"])*t


def _section(span,t):
    return dict(x_m=_station(span,t),side="right" if t==0. else "left" if t==1. else "interior",
                segment=span["segment"],fraction=t)


def _state(span,t,case):
    return {key:_polynomial(p,t) for key,p in span["coefficients"][case].items()}


def _record(span,t,case,field):
    state = _state(span,t,case)
    return dict(_section(span,t), case=case, value=state[field], concurrent=state,
                slack=case in span["slack_cases"])


def _branches(span,poly):
    """No two quadratic histories can switch order between their intersections."""
    events = {0.,1.}
    names = sorted(poly)
    for first,second in combinations(names,2):
        difference = tuple(x-y for x,y in zip(poly[first],poly[second]))
        events.update(_roots(difference))
    bounds = sorted(events)
    out = []
    for t0,t1 in zip(bounds,bounds[1:]):
        mid = (Decimal.from_float(t0)+Decimal.from_float(t1))/2
        values = {case:a+mid*(b+mid*c) for case,(a,b,c) in poly.items()}
        low = min(names, key=values.get)
        high = max(names, key=values.get)
        if out and (out[-1]["minimum_case"],out[-1]["maximum_case"]) == (low,high):
            out[-1].update(end_m=_station(span,t1),t1=t1)
        else:
            out.append(dict(segment=span["segment"], start_m=_station(span,t0),
                            end_m=_station(span,t1),t0=t0,t1=t1,minimum_case=low,maximum_case=high))
    return out


def _component(spans,cases,field):
    history = {name:dict(zero_points=[],zero_intervals_m=[]) for name in cases}
    envelope = []
    for span in spans:
        poly = {key:tuple(Decimal.from_float(float(x)) for x in row[field])
                for key,row in span["coefficients"].items()}
        envelope.extend(_branches(span,poly))
        for key,(c,b,a) in poly.items():
            curve = history[key]
            if c or b or a:
                curve["zero_points"].extend(_section(span,t) for t in _roots((c,b,a)))
            else:
                curve["zero_intervals_m"].append([span["start_m"],span["end_m"]])
            candidates = [0.,1.]
            if a:
                t = -b/(2*a)
                if 0<t<1:
                    candidates.insert(1,float(t))
            for t in candidates:
                row = _record(span,t,key,field)
                if "minimum" not in curve or row["value"]<curve["minimum"]["value"]:
                    curve["minimum"] = row
                if "maximum" not in curve or row["value"]>curve["maximum"]["value"]:
                    curve["maximum"] = row
    low = min((v["minimum"] for v in history.values()),key=lambda r:r["value"])
    high = max((v["maximum"] for v in history.values()),key=lambda r:r["value"])
    return dict(unit="Nm" if field.endswith("_Nm") else "N",minimum=low,maximum=high,
                absolute_peak=max((low,high),key=lambda r:abs(r["value"])),cases=history,
                envelope=envelope)


def _resultants(spans, cases, components):
    """Bound concurrent transverse norms. Their peaks need not occur at either scalar peak."""
    result = {}
    for name, keys in (("shear_N", ("force_y_N","force_z_N")),
                       ("bending_Nm", ("moment_y_Nm","moment_z_Nm"))):
        selected = [key for key in keys if key in components]
        if not selected:
            continue
        maximum, bound, visits = None, 0., 0
        for span in spans:
            for case in cases:
                fields = span["coefficients"][case]
                control = bernstein(list(zip(*(fields[k] for k in selected))))
                scale = max(math.hypot(*v) for v in control)
                t,_,upper,count = hull_maximum(control, lambda v: math.hypot(*v),
                                              max(1e-10, scale*1e-13))
                values = _state(span,t,case)
                value = math.hypot(*(values[k] for k in selected))
                bound = max(bound, value, upper)
                visits += count
                if maximum is None or value>maximum["value"]:
                    maximum = dict(_section(span,t),case=case,value=value,concurrent=values,
                                   slack=case in span["slack_cases"])
        result[name] = dict(maximum, upper=bound, search_gap=bound-maximum["value"], intervals=visits)
    return result


def _spans(paths, cases):
    reference = paths[cases[0]]
    spans = []
    lengths = []
    for i,p in enumerate(reference):
        start = math.fsum(lengths)
        lengths.append(p.length)
        row = dict(segment=p.uid, start_m=start, end_m=math.fsum(lengths), coefficients={},
                   slack_cases=[])
        if row["end_m"] <= start:
            raise AnalysisError("Segment spacing is below the available distance resolution")
        for name in cases:
            if len(paths[name])!=len(reference):
                raise AnalysisError("The combinations require a common member subdivision")
            q = paths[name][i]
            if (q.uid,q.start,q.end,q.length)!=(p.uid,p.start,p.end,p.length):
                raise AnalysisError("The selected combinations have different segment geometry")
            row["coefficients"][name] = {k:list(v) for k,v in q.coefficients.items()}
            if q.slack:
                row["slack_cases"].append(name)
        spans.append(row)
    return spans


def _sections(spans,requested,cases):
    length = spans[-1]["end_m"]
    epsilon = 32*math.ulp(length)
    boundaries = [span["start_m"] for span in spans]+[length]
    targets = set()
    for value in requested:
        x = _number(value,"section station in metres")
        if not -epsilon<=x<=length+epsilon:
            raise AnalysisError("A requested section lies outside the member")
        nearest = min(boundaries,key=lambda v:abs(x-v))
        station = nearest if abs(x-nearest)<=epsilon else x
        if station in targets:
            raise AnalysisError("Supply distinct section stations")
        targets.add(station)
    records = []
    for span in spans:
        a,b = span["start_m"],span["end_m"]
        for x in [a,*sorted(t for t in targets if a<t<b),b]:
            t = (x-a)/(b-a)
            records.append(dict(_section(span,t),requested=x in targets,
                                cases={case:_state(span,t,case) for case in cases},
                                slack_cases=span["slack_cases"]))
    return records


@numerical
def member_actions(study,basis_sha256,members,cases):
    """Envelope the supplied signed combinations at every point of each physical member."""
    basis, paths = _basis(study)
    if basis["basis_sha256"] != basis_sha256:
        raise AnalysisError("Stale member action basis. Review the source result")
    _ids(members,"member selection")
    if not 1 <= len(members) <= 24 or members.keys()-paths.keys():
        raise AnalysisError("Choose one to 24 known members")
    if (not isinstance(cases,list) or not 1<=len(cases)<=32
            or not all(isinstance(v,str) and v in basis["cases"] for v in cases)
            or len(set(cases))!=len(cases)):
        raise AnalysisError("Choose one to 32 distinct source combinations")
    cases = sorted(cases)
    size = cost = 0
    values = {}
    with localcontext(prec=80):
        for uid, stations in sorted(members.items()):
            if not isinstance(stations,list) or len(stations)>128:
                raise AnalysisError("Supply a list of up to 128 section stations per member")
            model = basis["members"][uid]
            count = model["segment_count"]
            size += (len(stations)+2*count)*len(cases)
            cost += len(model["components"])*count*len(cases)**2
            if size>18000 or cost>180000:
                raise AnalysisError("Reduce the selected members, stations or combinations")
            spans = _spans(paths[uid],cases)
            diagrams = {key:_component(spans,cases,key) for key in model["components"]}
            values[uid] = dict(model,spans=spans,diagrams=diagrams,sections=_sections(spans,stations,cases),
                               resultants=_resultants(spans,cases,model["components"]))
    return dict(basis_sha256=basis_sha256,study_sha256=basis["study_sha256"],result_sha256=basis["result_sha256"],
                source_operation=study["operation"],sign_convention=basis["sign_convention"],
                members=values,selected_cases=cases,omitted_cases=sorted(set(basis["cases"])-set(cases)),
                warnings=basis["warnings"],review_required=True,issue_allowed=False,
                scope="Signed member cuts over the selected combinations. Each component can govern at a "
                      "different station and under a different case. Use the concurrent vector for each "
                      "reported extreme. No additional design factors, structural capacity or approval.")


def action_csv(request, report):
    """One complete concurrent vector per section side or governing extreme."""
    from ._ifc_civil import csv_label

    if report["input_sha256"] != fingerprint(request):
        raise AnalysisError("Stale member action export")
    output = StringIO(newline="")
    writer = csv.writer(output,lineterminator="\n")
    fields = _COMPONENTS["spatial"]
    writer.writerow(["input_sha256","member","case","record","governing_component","x_m","side",
                     "segment","fraction","slack",*fields,"issue_allowed"])

    def emit(uid,key,kind,component,record,values,slack):
        writer.writerow([report["input_sha256"],csv_label(uid),csv_label(key),kind,component,
                         record["x_m"],record["side"],csv_label(record["segment"]),record["fraction"],
                         int(slack),*(values.get(k,"") for k in fields),0])

    for uid,member in sorted(report["result"]["members"].items()):
        for section in member["sections"]:
            for key,values in sorted(section["cases"].items()):
                emit(uid,key,"requested" if section["requested"] else "boundary","",section,values,
                     key in section["slack_cases"])
        for component,diagram in member["diagrams"].items():
            for kind in ("minimum","maximum"):
                record = diagram[kind]
                emit(uid,record["case"],kind,component,record,record["concurrent"],record["slack"])
        for component,record in member["resultants"].items():
            emit(uid,record["case"],"resultant",component,record,record["concurrent"],record["slack"])
    return output.getvalue().encode("utf-8")
