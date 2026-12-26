"""Continuous displacement checks along straight elastic members and member sets."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .analysis import AnalysisError, _ids, _number, _vector, np
from ._analysis_capacity import _segment
from ._analysis_extrema import bernstein, hull_maximum
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical


_OPERATIONS = ("warehouse","frame","space_frame","profile_frame","combinations",
               "portal_pressures","warehouse_space","warehouse_footings","warehouse_soil_cases","warehouse_soil_frame","spatial_cases","spatial_thermal","spatial_bracing")
_REFERENCES = ("global","chord","start","end","start_tangent","end_tangent")


@dataclass
class _Piece:
    uid: str
    segment: str
    length: float
    power: object
    error: float


def _sets(study,data):
    """Yield geometry and actual responses indexed by the physical member."""
    operation = study["operation"]
    inputs = study["input"]
    if operation in ("spatial_thermal","spatial_bracing"):
        for key,segments in data["segments"].items():
            ordered=sorted(segments,key=lambda tag:segments[tag][0])
            cases={data["basis"]["combination"]:[(tag,data["members"][tag]) for tag in ordered]}
            yield key,None,data["nodes"],data["basis"]["members"][key],cases
        return
    if operation=="warehouse":
        if data["status"]!="calculated":
            raise AnalysisError("Resolve the blocked portal before checking deflection")
        model = data["geometry"]
        for key,record in data["results"]["members"].items():
            yield key,None,model["nodes"],model["members"][key],{"gravity":[(key,record)]}
        return
    if operation in ("frame","space_frame","profile_frame"):
        if operation=="profile_frame":
            nodes,model = data["nodes"],data["basis"]["members"]
        else:
            nodes,model = inputs["nodes"],inputs["members"]
        for key,record in data["members"].items():
            yield key,None,nodes,model[key],{"static":[(key,record)]}
        return
    if operation=="portal_pressures":
        model = data["basis"]["frame_model"]["members"]
        parts = {v["member"]:v["element_suffix"] for v in data["basis"]["faces"].values()}
        sources = data["frames"]
    else:
        if operation in ("warehouse_footings","warehouse_soil_cases","warehouse_soil_frame"):
            if data["blocked"]:
                raise AnalysisError("Resolve blocked foundation combinations before checking deflection")
            model = data["frame_model"]["members"]
        elif operation=="warehouse_space":
            model = data["basis"]["model"]["members"]
        elif operation=="spatial_cases":
            model = data["basis"]["members"]
        else:
            model = inputs["members"]
        sources = {None:data}
    for frame,source in sorted(sources.items()):
        for key,segments in sorted(source["segments"].items()):
            uid = key if frame is None else frame+parts[key]
            ordered = sorted(segments,key=lambda tag:segments[tag][0])
            cases = {case:[(tag,row["results"]["members"][tag]) for tag in ordered]
                     for case,row in sorted(source["combinations"].items())}
            yield uid,frame,source["nodes"],model[key],cases


def _value(power,t):
    return sum(coefficient*t**k for k,coefficient in enumerate(power))


def _motion(piece,point):
    return (point["translation_m"] if piece.kind=="spatial" else [point["ux_m"],point["uy_m"]])


def _recover(uid,key,row,points,props):
    """Integrate signed curvature and strain with the known end translations."""
    segment = _segment(key,row,points)
    terms = segment.coefficients
    axes = np.array(segment.axes)
    L,E = segment.length,props["elastic_modulus"]
    EA = E*props["section_area"]
    readings = row["stations"]
    start = axes @ _motion(segment,readings[0])
    end = axes @ _motion(segment,readings[-1])
    power = np.zeros((5,len(axes)))
    power[0] = start
    power[1] = end-start
    n0,n1,_ = terms["axial_N"]
    power[2,0] = L*n1/(2*EA)
    extension=L*(n0+n1/2)/EA
    if "thermal" in row:
        e0,e1=row["thermal"]["axial_strain"]
        power[2,0]+=L*(e1-e0)/2
        extension+=L*(e0+e1)/2
    power[1,0] -= power[2,0]
    error = abs((end[0]-start[0])-extension)
    directions = [(1,"moment_z_Nm",props.get("inertia_z",props.get("inertia")),1.)]
    if segment.kind=="spatial":
        directions.append((2,"moment_y_Nm",props["inertia_y"],-1.))
    for axis,key_m,inertia,sign in directions:
        if "thermal" in row:
            # Positive local y deflection follows rotation about z. Local z
            # deflection follows minus the rotation about y.
            first,last=(v[2-axis] for v in row["thermal"]["curvature_yz_per_m"])
            for i,c in enumerate((first,last-first)):
                coefficient=sign*L*L*c/((i+1)*(i+2))
                power[i+2,axis]+=coefficient
                power[1,axis]-=coefficient
        if "shear" in row:
            # The derivative of the shear strain is -q/(G A_eff).
            # The integration constant follows from the two end movements.
            rigidity = row["shear"]["GAy_N" if axis == 1 else "GAz_N"]
            correction = row["local_line_load_N_m"][axis]*L*L/(2*rigidity)
            power[2,axis] -= correction
            power[1,axis] += correction
        for i,m in enumerate(terms[key_m]):
            coefficient = sign*L*L*m/((i+1)*(i+2)*E*inertia)
            power[i+2,axis] += coefficient
            power[1,axis] -= coefficient
    world = power @ axes
    scale = max(1e-8,float(np.max(abs(world))))
    for station in readings:
        actual = _motion(segment,station)
        trial = _value(world,station["x_m"]/L)
        error = max(error,math.dist(trial,actual))
    if error>1e-12+1e-7*scale:
        raise AnalysisError("Motion recovery disagrees with an end strain or displacement at "+key)
    return _Piece(uid,key,L,world,float(error))


def _basis(study):
    from .analysis_studies import run_study

    _keys(study,("operation","source","revision","input"))
    if study["operation"] not in _OPERATIONS:
        raise AnalysisError("Select an elastic beam source from "+", ".join(_OPERATIONS))
    report = run_study(study)
    data = report["result"]
    if study["operation"]=="warehouse_soil_frame":
        from ._analysis_soil_cases import single_members
        data=single_members(study,data)
    meta,paths,other = {},{},[]
    names = None
    count = 0
    for uid,frame,points,props,cases in _sets(study,data):
        initial = next(iter(cases.values()))
        if initial[0][1]["kind"]!="frame":
            other.append(uid)
            continue
        count += sum(len(items) for items in cases.values())
        if count>12000:
            raise AnalysisError("Reduce the load cases or number of displacement spans")
        if uid in meta or (names is not None and names!=sorted(cases)):
            raise AnalysisError("The beam source has inconsistent identifiers or combinations")
        names = sorted(cases)
        a = initial[0][1]["start"]
        b = initial[-1][1]["end"]
        length = math.dist(points[a],points[b])
        if not math.isclose(length,math.fsum(row["length_m"] for _,row in initial),rel_tol=1e-9):
            raise AnalysisError("The beam subdivisions are not collinear")
        meta[uid] = dict(start=a,end=b,start_m=points[a],end_m=points[b],frame=frame,
                         length_m=length,segments=[name for name,_ in initial])
        paths[uid] = {name:[_recover(uid,key,row,points,props) for key,row in records]
                      for name,records in cases.items()}
    if not meta:
        raise AnalysisError("No elastic bending member in the selected source")
    maximum = max(p.error for cases in paths.values() for pieces in cases.values() for p in pieces)
    basis = dict(
        basis_sha256=fingerprint(dict(schema="beam-deflection-v1",study=study)),
        operation=study["operation"],source=study["source"],revision=study["revision"],
        source_sha256=report["input_sha256"],result_sha256=fingerprint(report),members=meta,cases=names,
        skipped_axial_members=sorted(other),maximum_recovery_error_m=maximum,
        warnings=list(data.get("warnings",[])),review_required=True,issue_allowed=False,
    )
    return basis,paths


@numerical
def deflection_basis(study):
    """Identify full-span members and verify polynomial recovery at all source stations."""
    return _basis(study)[0]


def _path(spec,meta):
    if not isinstance(spec,list) or not 1<=len(spec)<=128:
        raise AnalysisError("Give 1 to 128 ordered physical members per deflection check")
    used,previous,frame = set(),None,None
    path = []
    for item in spec:
        _keys(item,("member","reverse"))
        uid = _label(item["member"],"beam identifier")
        reverse = item["reverse"]
        if uid not in meta or uid in used or type(reverse) is not bool:
            raise AnalysisError("Select each beam once with an explicit reverse flag")
        used.add(uid)
        row = meta[uid]
        first,last = ("end","start") if reverse else ("start","end")
        if previous is not None and (row[first]!=previous or frame!=row["frame"]):
            raise AnalysisError("The selected members do not form one continuous beam")
        here,there = np.array(row[first+"_m"]),np.array(row[last+"_m"])
        axis = (there-here)/row["length_m"]
        if not path:
            start,direction = here,axis
        elif math.dist(axis,direction)>1e-8:
            raise AnalysisError("The path must follow one straight, consistently directed beam")
        frame,previous = row["frame"],row[last]
        path.append((uid,reverse))
    length = math.fsum(meta[key]["length_m"] for key,_ in path)
    return path,start,direction,length


def _controls(spec,dimension,axis,length):
    reference = spec["reference"]
    if reference not in _REFERENCES:
        raise AnalysisError("Choose the beam reference from "+", ".join(_REFERENCES))
    direction = spec["direction"]
    if direction=="transverse":
        projector = np.eye(dimension)-np.outer(axis,axis)
    elif direction=="resultant":
        projector = np.eye(dimension)
    else:
        vec = np.array(_vector(direction,dimension,"deflection direction"))
        if abs(math.hypot(*vec)-1.)>1e-9:
            raise AnalysisError("Use a unit global direction, transverse or resultant")
        projector = vec[:,None]/math.hypot(*vec)
    span = spec["reference_length_m"]
    if span=="span":
        span = length
    else:
        span = _number(span,"explicit reference length",positive=True)
    limit = None
    if "limits" in spec:
        limits = spec["limits"]
        _keys(limits,("source",),("movement_m","span_divisor"))
        _label(limits["source"],"deflection limits")
        options = []
        if "movement_m" in limits:
            options.append(_number(limits["movement_m"],"movement limit",positive=True))
        if "span_divisor" in limits:
            options.append(span/_number(limits["span_divisor"],"span divisor",positive=True))
        if not options:
            raise AnalysisError("Supply at least one explicit beam deflection limit")
        limit = min(options)
    return projector,span,limit


def _reverse(coefficients):
    # p(1-t) in the reversed coordinate. Displacements stay in world axes.
    return np.array([(-1)**i*sum(row*math.comb(j,i) for j,row in enumerate(coefficients) if j>=i)
                     for i in range(len(coefficients))])


def _difference(path,curves,case,minus):
    spans = []
    for uid,reverse in path:
        cases = curves[uid]
        if case not in cases or (minus is not None and minus not in cases):
            raise AnalysisError("Unknown beam response or subtraction case")
        order = list(enumerate(cases[case]))
        for i,piece in reversed(order) if reverse else order:
            a = piece.power
            b = cases[minus][i].power if minus is not None else np.zeros_like(a)
            if reverse:
                a,b = _reverse(a),_reverse(b)
            if spans:
                previous = spans[-1]
                if math.dist(previous[4].sum(axis=0),(a-b)[0])>1e-9:
                    raise AnalysisError("The beam displacements are discontinuous at a member end")
            spans.append((piece,reverse,a,b,a-b))
    return spans


def _line(spans,reference,axis,length):
    first,last = spans[0],spans[-1]
    a,b = first[4][0],last[4].sum(axis=0)
    zero = np.zeros_like(a)
    if reference=="global":
        return zero,zero
    if reference=="chord":
        return a,(b-a)/length
    if reference=="start":
        return a,zero
    if reference=="end":
        return b,zero
    at_start = reference=="start_tangent"
    piece,_,_,_,powers = first if at_start else last
    slope = (powers[1] if at_start else sum(i*p for i,p in enumerate(powers)))/piece.length
    slope = slope-(slope @ axis)*axis
    return (a if at_start else b-length*slope),slope


def _extreme(power,sign):
    scalar = power.shape[1]==1
    def score(vector):
        return sign*vector[0] if scalar else math.hypot(*vector)
    controls = bernstein(power)
    scale = max(math.hypot(*p) for p in controls)
    t,best,upper,count = hull_maximum(controls,score,max(1e-15,1e-12*scale))
    # Use a local stationary point only after the global hull search.
    for _ in range(6):
        value = _value(power,t)
        dv = _value([i*power[i] for i in range(1,5)],t)
        ddv = _value([i*(i-1)*power[i] for i in range(2,5)],t)
        if scalar:
            first,second = sign*dv[0],sign*ddv[0]
        else:
            first,second = value @ dv,dv @ dv + value @ ddv
        if second>=0:
            break
        trial = t-first/second
        if trial<0. or trial>1. or abs(trial-t)<1e-14:
            break
        candidate = score(_value(power,trial))
        if candidate<best-1e-14*scale:
            break
        best,t = candidate,float(trial)
    return t,float(sign*best),float(max(0.,upper-best)),count


def _response(path,axis,length,curves,case,minus,reference,projector,span,limit):
    spans = _difference(path,curves,case,minus)
    offset,slope = _line(spans,reference,axis,length)
    pieces,peaks = [],{}
    scalar = projector.shape[1]==1
    signs = [("minimum",-1),("maximum",1)] if scalar else [("maximum",1)]
    start = 0.
    bound,iterations = 0.,0
    for p,reverse,a,b,change in spans:
        relative = change.copy()
        relative[0] -= offset + start*slope
        relative[1] -= p.length*slope
        measured = relative @ projector
        pieces.append(dict(
            member=p.uid,segment=p.segment,reversed=reverse,start_m=start,length_m=p.length,
            movement_coefficients_m=change.tolist(),baseline_coefficients_m=b.tolist(),
            relative_coefficients_m=relative.tolist(),selected_coefficients_m=measured.tolist(),
        ))
        for key,sign in signs:
            t,value,gap,count = _extreme(measured,sign)
            iterations += count
            bound = max(bound,abs(value)+gap)
            if key in peaks and sign*value<=sign*peaks[key]["value_m"]:
                continue
            x = start+p.length*t
            peaks[key] = dict(
                value_m=value,x_m=x,member=p.uid,segment=p.segment,segment_fraction=1.-t if reverse else t,
                case_m=_value(a,t).tolist(),baseline_m=_value(b,t).tolist(),
                reference_m=(offset+x*slope).tolist(),relative_m=_value(relative,t).tolist(),
                search_gap_m=gap,
            )
        start += p.length
    peak = max(peaks.values(),key=lambda r:abs(r["value_m"]))
    demand = abs(peak["value_m"])
    status = "unassessed"
    if limit is not None:
        status = "above_trial_limit" if demand>limit else (
                 "within_trial_limit" if bound<=limit else "search_tolerance_overlap")
    return dict(
        case=case,minus=minus,reference_start_m=offset.tolist(),reference_slope=slope.tolist(),
        intervals_tested=iterations,pieces=pieces,extremes=peaks,absolute_peak=peak,
        peak_m=demand,upper_m=bound,span_fraction=demand/span,limit_m=limit,
        criterion_ratio=demand/limit if limit else None,status=status,
    )


@numerical
def member_deflection(study,basis_sha256,checks):
    """Evaluate signed or vector motion against a stated moving reference line."""
    basis,curves = _basis(study)
    if basis["basis_sha256"] != basis_sha256:
        raise AnalysisError("The deflection source changed. Review the beam labels and combinations")
    _ids(checks,"deflection checks")
    if not 1<=len(checks)<=64 or any("/" in tag for tag in checks):
        raise AnalysisError("Use 1 to 64 check names without a slash")
    budget = 0
    records,peaks = {},{}
    for name,spec in sorted(checks.items()):
        _keys(spec,("source","path","reference","direction","reference_length_m","responses"),("limits",))
        _label(spec["source"],"serviceability check")
        path,start,axis,length = _path(spec["path"],basis["members"])
        projector,span,limit = _controls(spec,len(start),axis,length)
        _ids(spec["responses"],"response selections")
        if not 1<=len(spec["responses"])<=32:
            raise AnalysisError("Select 1 to 32 named case differences")
        budget += len(spec["responses"])*sum(len(basis["members"][uid]["segments"]) for uid,_ in path)
        if budget>4096:
            raise AnalysisError("Reduce repeated checks to 4096 response segments")
        responses = {}
        for key,comparison in sorted(spec["responses"].items()):
            _keys(comparison,("case","minus"))
            case = _label(comparison["case"],"response case")
            minus = comparison["minus"]
            if minus is not None:
                _label(minus,"baseline case")
                if case==minus:
                    raise AnalysisError("Choose different response and baseline cases")
            row = _response(path,axis,length,curves,case,minus,spec["reference"],projector,span,limit)
            responses[key] = row
            for metric in ("peak_m","span_fraction","criterion_ratio"):
                value = row[metric]
                if value is not None and (metric not in peaks or value>peaks[metric]["value"]):
                    peaks[metric] = dict(check=name,response=key,value=value,**row["absolute_peak"])
        records[name] = dict(
            source=spec["source"],path=spec["path"],reference=spec["reference"],direction=spec["direction"],
            length_m=length,axis=axis.tolist(),start_m=start.tolist(),reference_length_m=span,
            responses=responses,limits=spec.get("limits"),
        )
    warnings = list(basis["warnings"])
    if any(r["limits"] is None for r in records.values()):
        warnings.append("At least one check has no supplied movement limit.")
    if basis["operation"] in ("warehouse_footings","warehouse_soil_cases","warehouse_soil_frame"):
        warnings.append("A difference between footing states includes any contact changes.")
    return dict(
        basis=basis,checks=records,peaks=peaks,review_required=True,issue_allowed=False,warnings=warnings,
        scope="Straight elastic frame spans. Evaluate the selected responses and reference lines only. "
              "The polynomial field includes uniform load effects on each split piece. No camber, creep, "
              "shrinkage, geometric nonlinearity or prescribed serviceability criteria.",
    )
