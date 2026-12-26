"""Explicit load stations, eccentric point forces and signed spatial combinations."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import math

from .analysis import AnalysisError, _ids, _number, _vector
from ._analysis_loads import _case_loads, _envelope, _keys, _label, _mix, fingerprint, partition
from ._analysis_modes import numerical
from ._analysis_spatial import space_frame
from ._analysis_warehouse3d import _RESULTANTS, _balance, _resultant, _sum
from ._analysis_weight import _mass, _PREFIX
from ._exchange_geometry import cross, transform

_CATEGORIES = ("dead", "imposed", "snow", "wind", "seismic_static", "other")


def _basis(study):
    from .analysis_studies import run_study

    _keys(study, ("operation","input","revision","source"))
    if study["operation"] not in ("space_frame","profile_frame"):
        raise AnalysisError("Use an identified space_frame or profile_frame request")
    data = run_study(study)["result"]
    input_data = study["input"]
    profile = data["basis"] if study["operation"]=="profile_frame" else None
    model = profile if profile else input_data
    nodes, members = model["nodes"], deepcopy(model["members"])
    if any(k.startswith("@") for k in list(nodes)+list(members)):
        raise AnalysisError("The @ prefix is reserved for generated analysis points")
    original = dict(profile and input_data["uniform"] or {})
    for uid, member in members.items():
        if "uniform" in member:
            original[uid] = member.pop("uniform")
    axes = {uid: m["local_axes_global"] for uid,m in data["members"].items() if m["kind"]=="frame"}
    has_actions = any(any(f) for f in list(original.values())+list(input_data["loads"].values()))
    info = dict(basis_sha256=fingerprint(dict(schema="spatial-cases-v1", study=study)),
                operation=study["operation"], study_sha256=fingerprint(study), revision=study["revision"],
                nodes=nodes, members=members, axes=axes, origin_m=nodes[min(nodes)], supports=input_data["supports"],
                original_uniform_N_m=original, original_nodal_N_Nm=input_data["loads"],
                boundary=input_data.get("boundary"), source_actions_present=has_actions,
                warnings=list(data.get("warnings",[])), review_required=True, issue_allowed=False)
    return info, profile, data


@numerical
def spatial_case_basis(study):
    """Retain all original end joints and identify an explicit source action case."""
    return _basis(study)[0]


def _global(vector, axes, key):
    v = _vector(vector,3,key)
    return list(transform((0.,0.,0.),axes,v) if axes else v)


def _resolve(row, basis):
    if not isinstance(row,dict):
        raise AnalysisError("Expected a spatial member load")
    uid = _label(row.get("member"), "loaded member")
    if uid not in basis["axes"]:
        raise AnalysisError("Apply interior actions only to known frame members. Use nodes for trusses")
    if row.get("axes") not in ("global","local"):
        raise AnalysisError("Use either global or local member axes")
    axes = basis["axes"][uid] if row["axes"]=="local" else None
    base = ("kind","axes","member")
    if row.get("kind") == "point":
        _keys(row,(*base,"fraction","force_N","moment_Nm","offset_m"))
        t = _number(row["fraction"],"point action position")
        if not 0. < t < 1.:
            raise AnalysisError("Use a strictly interior fraction or apply a nodal action")
        force = _global(row["force_N"], axes, "point force")
        moment = _global(row["moment_Nm"], axes, "point couple")
        offset = _global(row["offset_m"], axes, "point eccentricity")
        couple = [x+y for x,y in zip(moment, cross(offset,force))]
        return uid,t,t,force+couple
    if row.get("kind") == "uniform":
        _keys(row,(*base,"range","uniform_N_m"))
        values = _global(row["uniform_N_m"],axes,"uniform force per actual length")
    elif row.get("kind") == "pressure":
        _keys(row,(*base,"range","pressure_Pa","tributary_width_m","direction"))
        q = _number(row["pressure_Pa"],"net pressure")
        width = _number(row["tributary_width_m"],"tributary width",positive=True)
        direction = _global(row["direction"],axes,"pressure direction")
        if abs(math.hypot(*direction)-1.) > 1e-9:
            raise AnalysisError("Choose a unit pressure direction")
        values = [q*width*x for x in direction]
    else:
        raise AnalysisError("Use point, uniform or pressure for each member load")
    a,b = _vector(row["range"],2,"normalised load range")
    if not 0. <= a < b <= 1.:
        raise AnalysisError("Supply an increasing member range inside [0,1]")
    return uid,a,b,values


def _original_total(basis, nodal, records):
    origin = basis["origin_m"]
    nodes = basis["nodes"]
    rows = [_resultant(nodes[key],origin,list(v)) for key,v in sorted(nodal.items())]
    for uid,a,b,f in records:
        m = basis["members"][uid]
        u,v = nodes[m["start"]],nodes[m["end"]]
        pos = [x+(y-x)*(a+b)/2 for x,y in zip(u,v)]
        L = math.dist(u,v)*(b-a)
        action = f if a==b else [q*L for q in f]+[0.]*3
        rows.append(_resultant(pos,origin,action))
    return rows


def _actions(study, basis, profile, result, cases):
    _ids(cases,"spatial cases")
    if not 1 <= len(cases) <= 24:
        raise AnalysisError("Specify one to 24 spatial cases")
    nodes, members = basis["nodes"], basis["members"]
    seen_source = seen_weight = False
    all_records, original, inputs, actions = {}, {}, {}, {}
    cuts = defaultdict(set)
    number = 0
    for key, case in sorted(cases.items()):
        if not isinstance(case,dict):
            raise AnalysisError("Supply named spatial case inputs")
        kind = _label(case.get("category"),"load category")
        if kind=="source":
            _keys(case,("category","source"))
            if seen_source or not basis["source_actions_present"]:
                raise AnalysisError("Use one source case only when the source contains loads")
            seen_source = True
            lines = basis["original_uniform_N_m"]
            nodal = basis["original_nodal_N_Nm"]
            records = [(uid,0.,1.,list(q)) for uid,q in sorted(lines.items())]
            note = dict(source=_label(case["source"],"source load reference"))
        elif kind=="member_weight":
            _keys(case,("category","definition"))
            if seen_weight or study["source"].startswith(_PREFIX):
                raise AnalysisError("The original study or another case already includes member weight")
            seen_weight = True
            mass = _mass(nodes,members,case["definition"],basis["origin_m"],profile)
            nodal = mass["joint_actions_N_Nm"]
            records = [(uid,0.,1.,q) for uid,q in mass["uniform_N_m"].items()]
            note = dict(source=mass["source"],member_weight=mass)
        elif kind in _CATEGORIES:
            _keys(case,("category","source","nodal","members"))
            _ids(case["members"],"member action identifiers")
            _ids(case["nodal"],"nodal action identifiers")
            nodal = case["nodal"]
            records, pressure = [], defaultdict(list)
            converted = {}
            for tag,item in sorted(case["members"].items()):
                uid,a,b,vector = _resolve(item,basis)
                if item["kind"]=="pressure":
                    if any(a<d and c<b for c,d in pressure[uid]):
                        raise AnalysisError("Separate overlapping net pressure regions into distinct cases")
                    pressure[uid].append((a,b))
                cuts[uid].update((a,b))
                records.append((uid,a,b,vector))
                converted[tag] = dict(member=uid,range=[a,b],kind=item["kind"],
                                      **({"point_N_Nm":vector} if a==b else {"uniform_N_m":vector}))
            note = dict(source=_label(case["source"],"action source"), resolved=converted)
        else:
            raise AnalysisError("Unknown spatial load category")
        if not records and not nodal:
            raise AnalysisError("An empty case cannot establish an action")
        number += len(records)+len(nodal)
        if number>4096:
            raise AnalysisError("The number of spatial case actions exceeds 4096")
        for uid,v in nodal.items():
            action = _vector(v,6,"nodal action")
            if uid not in nodes:
                raise AnalysisError("Unknown loaded node "+uid)
            if any(action[3:]) and result["displacements"][uid][3] is None:
                raise AnalysisError("A node without rotational stiffness cannot take a couple")
        inputs[key] = dict(nodal=nodal)
        all_records[key] = records
        original[key] = _original_total(basis,nodal,records)
        actions[key] = dict(note,category=kind,applied=dict(zip(_RESULTANTS,_sum(original[key]),strict=True)))
    if basis["source_actions_present"] and not seen_source:
        raise AnalysisError("Bind the supplied original loads to exactly one source case")
    extra = sum(len(v-{0.,1.}) for v in cuts.values())
    if len(nodes)+extra>160 or len(members)+extra>384:
        raise AnalysisError("Load subdivision exceeds the spatial element or node limit")
    coordinates,parts,segments,locations = partition(nodes,members,cuts)
    prepared = _case_loads(inputs,all_records,segments,locations,dimensions=6)
    split_basis = dict(basis,nodes=coordinates,members=parts)
    for key,row in prepared.items():
        lines = [(uid,0.,1.,q) for uid,q in row["uniform"].items()]
        transferred = _original_total(split_basis,row["nodal"],lines)
        actions[key]["transfer_residual"] = _balance(
            original[key]+[[-x for x in v] for v in transferred],"spatial case "+key,1e-9)
    return coordinates,parts,segments,locations,prepared,actions


def _prepare(study, basis_sha256, cases, combinations, stations):
    basis, profile, original = _basis(study)
    if basis_sha256 != basis["basis_sha256"]:
        raise AnalysisError("Stale spatial case basis. Review the source actions, geometry and restraints")
    _ids(combinations,"spatial load combinations")
    if not 1 <= len(combinations) <= 24:
        raise AnalysisError("Supply one to 24 spatial load combinations")
    if type(stations) is not int or not 2 <= stations <= 101:
        raise AnalysisError("Supply two to 101 response stations")
    nodes,parts,segments,locations,loads,actions = _actions(study,basis,profile,original,cases)
    if stations*len(parts)*len(combinations)>50000:
        raise AnalysisError("Reduce the number of spatial case samples")
    if stations*len(combinations)*sum(len(m.get("fibres",{})) for m in parts.values())>300000:
        raise AnalysisError("Reduce the number of spatial fibre samples")
    mixed = {}
    for key, combo in sorted(combinations.items()):
        _keys(combo,("source","factors"))
        _label(combo["source"],"load combination source")
        mixed[key] = _mix(loads, combo["factors"])
    return basis,nodes,parts,segments,locations,loads,actions,mixed


def _standalone(basis,nodes,parts,current,combo,name,stations,weighted):
    members = deepcopy(parts)
    for key,vector in current["uniform"].items():
        members[key]["uniform"] = vector
    data = dict(nodes=nodes,members=members,supports=basis["supports"],loads=current["nodal"],stations=stations)
    if basis["boundary"] is not None:
        data["boundary"] = basis["boundary"]
    identity = fingerprint(dict(basis=basis["basis_sha256"],case=name,combo=combo,input=data))
    return dict(operation="space_frame", source=(_PREFIX if weighted else "Spatial load case SHA-256 ")+identity,
                revision=basis["revision"], input=data)


@numerical
def spatial_case_request(study,basis_sha256,cases,combinations,selection,stations=9):
    """Turn one named spatial combination into a standalone linear study."""
    basis,nodes,parts,_,_,_,actions,mixed = _prepare(study,basis_sha256,cases,combinations,stations)
    if not isinstance(selection,str) or selection not in mixed:
        raise AnalysisError("Choose one named spatial combination")
    weighted = any("member_weight" in a for a in actions.values()) or study["source"].startswith(_PREFIX)
    return _standalone(basis,nodes,parts,mixed[selection],combinations[selection],selection,stations,weighted)


def _cut(member, end):
    point = member["stations"][end]
    return (_global(point["force_local_N"], member["local_axes_global"], "cut force")+
            _global(point["moment_local_Nm"], member["local_axes_global"], "cut moment"))


def _interfaces(segments, locations, solved, current):
    checks = {}
    for key, parts in sorted(segments.items()):
        ordered = sorted(parts, key=lambda k: parts[k][0])
        for i, name in enumerate(ordered[1:]):
            t = parts[name][0]
            joint = locations[key,t]
            left = _cut(solved["members"][ordered[i]], -1)
            right = _cut(solved["members"][name], 0)
            load = current["nodal"].get(joint,[0.]*6)
            residual = _balance([right,[-x for x in left],load],"cut "+key+" at "+joint)
            checks[joint] = dict(member=key,fraction=t,applied_N_Nm=load,left_N_Nm=left,
                                 right_N_Nm=right,residual=residual)
    return checks


@numerical
def spatial_cases(study,basis_sha256,cases,combinations,stations=9):
    """Solve every requested linear combination. All support motions remain absolute."""
    basis,nodes,parts,segments,locations,loads,actions,mixed = _prepare(
        study,basis_sha256,cases,combinations,stations)
    solutions = {}
    weighted = any("member_weight" in a for a in actions.values()) or study["source"].startswith(_PREFIX)
    for name,current in mixed.items():
        combo = combinations[name]
        request = _standalone(basis,nodes,parts,current,combo,name,stations,weighted)
        result = space_frame(**request["input"])
        checks = _interfaces(segments,locations,result,current)
        forces = [[combo["factors"][k]*row["applied"][v] for v in _RESULTANTS]
                  for k,row in actions.items()]
        reactions = [_resultant(nodes[uid],basis["origin_m"],u) for uid,u in result["reactions"].items()]
        solutions[name] = dict(source=combo["source"],factors=combo["factors"],loads=current,
                               standalone_sha256=fingerprint(request),interfaces=checks,results=result,
                               balance=_balance(forces+reactions,name))
    warnings = list(basis["warnings"])
    if basis["boundary"]:
        warnings.append("Every combination retains the same prescribed movements and spring ground positions.")
    return dict(basis=basis,nodes=nodes,segments=segments,case_loads=loads,actions=actions,
                combinations=solutions,envelope=_envelope(solutions,basis["nodes"],dimensions=6),
                warnings=warnings,review_required=True,issue_allowed=False,
                scope="Static spatial cases in supplied local or global axes. Each offset adds a force couple. "
                      "Lines and net pressures act per actual member length. Positive cuts face local +x. "
                      "Envelope entries can have different governing combinations. No pressure generation, "
                      "automatic code factors, nonlinear interaction, resistance or approval.")
