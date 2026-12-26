"""Finite portal section search across manually defined design groups and pressure cases."""
from __future__ import annotations

from copy import deepcopy
from itertools import product
import math

from .analysis import AnalysisError, _ids, _number
from ._analysis_capacity import _faces, _maximum, _segment
from ._analysis_loads import _keys, _label, fingerprint, model_hash, solve_combinations
from ._analysis_modes import numerical
from ._analysis_pressures import _AXES, _check, _loads, _reaction_rows
from ._analysis_sections import _normal_envelope, _properties


_WEIGHT = "@primary_weight"
_OBJECTIVES = ("mass_kg", "cost", "carbon_kgCO2e")


def _criteria(design, combinations):
    _keys(design, ("source", "currency", "carbon_scope", "primary_weight",
                   "gravity_m_s2", "checks"))
    for key in ("source", "currency", "carbon_scope"):
        _label(design[key], key)
    if design["primary_weight"] != "excluded_from_pressures":
        raise AnalysisError("Confirm that supplied pressures exclude primary member self-weight")
    _number(design["gravity_m_s2"], "gravity_m_s2", positive=True)
    _keys(design["checks"], combinations.keys())
    for case, limits in design["checks"].items():
        _keys(limits, ("weight_factor", "stress", "interaction", "max_ridge_m", "max_eave_m", "source"))
        _label(limits["source"], "limits source")
        _number(limits["weight_factor"], "member weight factor")
        if any(type(limits[k]) is not bool for k in ("stress", "interaction")):
            raise AnalysisError("Choose true or false for the stress and interaction checks")
        for k in ("max_ridge_m","max_eave_m"):
            if limits[k] is not None:
                _number(limits[k], k, positive=True)
        if not any(limits[k] for k in ("stress", "interaction", "max_ridge_m", "max_eave_m")):
            raise AnalysisError(f"No comparison requested for {case}")


def _catalogue(options, checks):
    _ids(options,"sizing catalogue")
    if not 1 <= len(options) <= 64:
        raise AnalysisError("Supply 1 to 64 section alternatives")
    prepared = {}
    stress = any(row["stress"] for row in checks.values())
    interactions = any(row["interaction"] for row in checks.values())
    for name, item in sorted(options.items()):
        _keys(item, ("source", "materials", "parts", "cost_per_m", "carbon_kgCO2e_per_m"), ("domain",))
        _label(item["source"], "catalogue source")
        for k in ("cost_per_m", "carbon_kgCO2e_per_m"):
            if _number(item[k], k) < 0:
                raise AnalysisError("Enter nonnegative comparable cost and carbon rates")
        shapes, props = _properties(item["materials"], item["parts"])
        stiff = props["EI_Nm2"]
        if abs(stiff["yz"]) > 1e-10*math.sqrt(stiff["yy"]*stiff["zz"]):
            raise AnalysisError("Use principal section axes in a transverse plane")
        if stress and not all("limits" in mat for mat in item["materials"].values()):
            raise AnalysisError("Supply normal stress criteria for all catalogue materials")
        faces = []
        if "domain" in item or interactions:
            kind, faces = _faces(name, item.get("domain"))
            if kind != "plane":
                raise AnalysisError("Supply plane interaction domains for portal sizing")
        E = item["materials"][sorted(item["materials"])[0]]["elastic_modulus"]
        stiffness = dict(elastic_modulus=E, section_area=props["EA_N"]/E, inertia=stiff["zz"]/E)
        prepared[name] = (shapes, props, stiffness, faces)
    return prepared


def _choices(groups, members, catalogue):
    _ids(groups, "design groups")
    assigned, options = {}, {}
    for group, spec in sorted(groups.items()):
        _keys(spec, ("members", "options"))
        for key, allowed in (("members", members), ("options", catalogue)):
            rows = spec[key]
            if (not isinstance(rows,list) or not rows
                    or any(not isinstance(name,str) or name not in allowed for name in rows)
                    or len(set(rows)) != len(rows)):
                raise AnalysisError(f"Choose distinct known {key} for {group}")
        for name in spec["members"]:
            if name in assigned:
                raise AnalysisError("A portal member cannot belong to more than one design group")
            assigned[name] = group
        options[group] = sorted(spec["options"])
    if assigned.keys() != members.keys():
        raise AnalysisError("Assign every transverse member to exactly one design group")
    return assigned, options


def _plan(study, catalogue, groups, design):
    from .analysis_studies import run_study

    if not isinstance(study,dict) or study.get("operation") != "portal_pressures":
        raise AnalysisError("Supply the complete, identified portal pressure study")
    baseline = run_study(study)["result"]
    src = study["input"]
    if src["context"]["revision"] != study["revision"]:
        raise AnalysisError("The action and pressure study revisions differ")
    if _WEIGHT in src["cases"]:
        raise AnalysisError("The @primary_weight case is reserved for generated member weight")
    _criteria(design, src["combinations"])
    properties = _catalogue(catalogue, design["checks"])
    base = baseline["basis"]
    original = base["frame_model"]
    assigned, ranges = _choices(groups, original["members"], catalogue)
    count = math.prod(map(len,ranges.values()))
    jobs = count * len(baseline["frames"]) * len(src["combinations"])
    if count > 512 or jobs > 2400:
        raise AnalysisError("Reduce the catalogue to 512 assignments and 2400 frame combinations")
    # Pin all authorised alternatives. Their member axes and pressure area
    # stay invariant. Only EA, EI and generated member weight can vary.
    models, candidates = {}, {}
    for i, choice in enumerate(product(*ranges.values()),1):
        uid = f"S{i:04}"
        allocation = dict(zip(ranges,choice,strict=True))
        selected = {name:allocation[g] for name,g in sorted(assigned.items())}
        model = deepcopy(original)
        for key, option in selected.items():
            model["members"][key].update(properties[option][2])
        digest = model_hash(**model)
        models[uid] = model
        candidates[uid] = dict(groups=allocation, sections=selected, model_sha256=digest)
    sizes = {spec["member"]:spec["length_m"] for spec in base["faces"].values()}
    basis = dict(
        review_required=True, project_revision=study["revision"], source_sha256=fingerprint(study),
        source_basis_sha256=base["basis_sha256"], candidate_models=candidates,
        catalogue_sha256=fingerprint(catalogue), design_sha256=fingerprint(design), groups_sha256=fingerprint(groups),
        member_lengths_m=sizes, frames=base["distance_from_east_m"], frame_combinations=jobs,
    )
    basis["basis_sha256"] = fingerprint(dict(schema="portal-sizing-v1", basis=basis))
    actions = {frame:{} for frame in basis["frames"]}
    for name, item in sorted(src["cases"].items()):
        loads, _, _ = _loads(item,baseline["actions"][name]["zones"],base)
        for frame, case in loads.items():
            actions[frame][name] = case
    return basis, properties, models, actions, baseline


@numerical
def sizing_basis(study, catalogue, groups, design):
    """List every prospective analytical model and the common load transfer basis."""
    return _plan(study, catalogue, groups, design)[0]


def _study(study, design, plan, candidate, frame):
    basis, prepared, models, actions, _ = plan
    if not isinstance(candidate,str) or candidate not in models or not isinstance(frame,str) or frame not in actions:
        raise AnalysisError("Select a known design assignment and physical frame")
    info = basis["candidate_models"][candidate]
    cases = deepcopy(actions[frame])
    for case in cases.values():
        case["model_sha256"] = info["model_sha256"]
    cases[_WEIGHT] = dict(category="dead", source=design["source"], nodal={}, members=[
        dict(kind="weight", member=member, mass_kg_m=prepared[section][1]["mass_kg_m"],
             gravity_m_s2=design["gravity_m_s2"]) for member,section in info["sections"].items()
    ])
    combinations = deepcopy(study["input"]["combinations"])
    for name, combo in combinations.items():
        combo["factors"][_WEIGHT] = design["checks"][name]["weight_factor"]
    params = dict(**deepcopy(models[candidate]), cases=cases, combinations=combinations,
                  stations=study["input"].get("stations",7))
    return dict(operation="combinations", revision=study["revision"],
                source=f"{candidate} / {frame} / sizing basis SHA-256 " + basis["basis_sha256"], input=params)


def _verified(study, catalogue, groups, design, digest):
    plan = _plan(study, catalogue, groups, design)
    if plan[0]["basis_sha256"] != digest:
        raise AnalysisError("Stale sizing basis. Review pressure source, assignments, material data and criteria")
    return plan


@numerical
def sizing_frame(study, catalogue, groups, design, basis_sha256, candidate, frame):
    """Recover a complete standard combinations request for one selected design frame."""
    plan = _verified(study,catalogue,groups,design,basis_sha256)
    return _study(study, design, plan, candidate, frame)


def _choose(checks, metric, row):
    if metric not in checks or row["ratio"] > checks[metric]["ratio"]:
        checks[metric] = row


def _checks(checks, frame, case, limits, analysis, sections, prepared, catalogue, tags):
    result = analysis["combinations"][case]["results"]
    for key, nodes, axis in (("max_eave_m", ("left_eave","right_eave"), 0),
                             ("max_ridge_m", ("ridge",), 1)):
        limit = limits[key]
        if limit is not None:
            for node in nodes:
                value = result["displacements"][node][axis]
                _choose(checks, key, dict(frame=frame, node=node, signed_m=value, limit_m=limit,
                                          ratio=abs(value)/limit))
    for member, option in sections.items():
        names = sorted(analysis["segments"][member],key=lambda k:analysis["segments"][member][k][0])
        shapes, props, _, faces = prepared[option]
        rows = {key:result["members"][key] for key in names}
        identifier = frame + tags[member]
        if limits["stress"]:
            check = _normal_envelope(shapes,catalogue[option]["materials"],props,dict(members=rows))
            selected = check.pop("member")
            offset = math.fsum(rows[k]["length_m"] for k in names[:names.index(selected)])
            check.update(frame=frame,member=member,physical_id=identifier,option=option,segment=selected,
                         x_m=offset+check.pop("distance_m"))
            _choose(checks, "stress", check)
        if limits["interaction"]:
            pieces = [_segment(k, row, analysis["nodes"]) for k,row in rows.items()]
            check = _maximum(case,pieces,faces)
            check.update(frame=frame,member=member,physical_id=identifier,option=option)
            _choose(checks, "interaction", check)


def _candidate(study, catalogue, design, plan, candidate):
    basis, prepared, models, _, baseline = plan
    model = models[candidate]
    points = model["nodes"]
    options = basis["candidate_models"][candidate]["sections"]
    count = len(basis["frames"])
    quantities, actions = {}, []
    for member, name in options.items():
        item = catalogue[name]
        length = basis["member_lengths_m"][member]
        weight = prepared[name][1]["mass_kg_m"]*length
        quantities[member] = dict(mass_kg=weight*count, length_m=length*count,
                                   cost=item["cost_per_m"]*length*count,
                                   carbon_kgCO2e=item["carbon_kgCO2e_per_m"]*length*count)
        end_x = [points[model["members"][member][key]][0] for key in ("start","end")]
        fy = -weight*design["gravity_m_s2"]
        for station in basis["frames"].values():
            actions.append([0.,fy,fy*sum(end_x)/2,0.,station*fy])
    totals = {key:math.fsum(row[key] for row in quantities.values()) for key in _OBJECTIVES}
    checks = {case:{} for case in sorted(design["checks"])}
    reactions = {case:[] for case in checks}
    tags = {item["member"]:item["element_suffix"] for item in baseline["basis"]["faces"].values()}
    for frame, station in sorted(basis["frames"].items()):
        request = _study(study,design,plan,candidate,frame)
        solved = solve_combinations(**request["input"])
        for case, summary in checks.items():
            limits = design["checks"][case]
            _checks(summary, frame, case, limits, solved, options, prepared, catalogue, tags)
            results = solved["combinations"][case]["results"]
            reactions[case].extend(_reaction_rows(results,station,study["input"]["portal"]["width"]))
    balances = {}
    for case, rows in reactions.items():
        pressure = [baseline["balance"][case]["applied"][k] for k in _AXES]
        factor = design["checks"][case]["weight_factor"]
        weight = [[v*factor for v in action] for action in actions]
        balances[case] = _check([pressure]+weight+rows, candidate+" "+case, 1e-7)
    ratio, case, metric = max((m["ratio"], case, key)
                              for case,summary in checks.items() for key,m in summary.items())
    return dict(status="calculated", within_declared_limits=ratio<=1., **totals, quantities=quantities,
                governing=dict(case=case, metric=metric, ratio=ratio), checks=checks, balance_residual=balances)


def _frontier(candidates):
    eligible = [uid for uid,row in candidates.items() if row["within_declared_limits"]]
    winners = {}
    for first in _OBJECTIVES:
        order = (first, *(k for k in _OBJECTIVES if k != first))
        winners[first] = min(eligible,key=lambda uid:(*(candidates[uid][k] for k in order),uid),default=None)
    values = {uid:tuple(candidates[uid][k] for k in _OBJECTIVES) for uid in eligible}
    frontier = [uid for uid,row in values.items() if not any(
        other != row and all(b<=a for a,b in zip(row,other)) for other in values.values())]
    return sorted(frontier,key=lambda uid:(values[uid],uid)), winners, len(eligible)


@numerical
def portal_sizing(study, catalogue, groups, design, basis_sha256):
    """Exhaust a bounded section catalogue without interpolating engineering properties."""
    plan = _verified(study,catalogue,groups,design,basis_sha256)
    basis, prepared = plan[:2]
    candidates, unresolved = {}, []
    for uid in basis["candidate_models"]:
        try:
            candidates[uid] = _candidate(study,catalogue,design,plan,uid)
        except AnalysisError as error:
            unresolved.append(uid)
            candidates[uid] = dict(status="unresolved", reason=str(error), within_declared_limits=None)
    frontier, winners, count = _frontier(candidates)
    warnings = []
    if unresolved:
        warnings.append("Some assignments were unresolved. Rankings cover calculated assignments only.")
    if not count:
        warnings.append("No calculated assignment met all supplied criteria.")
    return dict(
        review_required=True, basis=basis, candidates=candidates, eligible_count=count,
        properties={k:v[1] for k,v in prepared.items()}, currency=design["currency"],
        carbon_scope=design["carbon_scope"], pareto_candidates=frontier, minimum_by_objective=winners,
        complete_enumeration=not unresolved, unresolved=unresolved, warnings=warnings,
        scope="Transverse portal members only. Fixed geometry and supplied pressure zones. "
              "Explicit primary member weights. Displacement checks at the ridge and eave nodes. "
              "Signed normal stresses and supplied interaction domains only where requested. "
              "No inferred prices, emissions, buckling, connections, tertiary members or code verification.",
    )
