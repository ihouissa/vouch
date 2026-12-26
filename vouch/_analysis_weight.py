"""Explicit spatial member mass, first moments and one separately factored weight action."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError, _ids, _number
from ._analysis_loads import _add, _keys, _label, fingerprint
from ._analysis_modes import numerical
from ._analysis_warehouse3d import _RESULTANTS, _balance, _resultant, _sum


_PREFIX = "Member weight study SHA-256 "
_SCHEMA = "spatial-weight-v1"


def _groups(spec, members, profile):
    if profile is not None:
        if spec != "profile_materials":
            raise AnalysisError("Use profile_materials to retain the selected physical material densities")
        return {k: (p["material"], p["properties"]["mass_kg_m"],
                    "Physical profile "+p["element_sha256"]) for k,p in profile["profiles"].items()}
    _ids(spec, "weight groups")
    if not 1 <= len(spec) <= 128:
        raise AnalysisError("Supply one to 128 member mass groups")
    assignments = {}
    for name, row in sorted(spec.items()):
        _keys(row, ("source", "members"), ("mass_kg_m", "density_kg_m3"))
        _label(row["source"], "mass assignment source")
        if ("mass_kg_m" in row) == ("density_kg_m3" in row):
            raise AnalysisError("Specify either line mass or density per group")
        entries = row["members"]
        if not isinstance(entries, list) or not 1 <= len(entries) <= len(members):
            raise AnalysisError("Supply at least one selected member per group")
        field = "mass_kg_m" if "mass_kg_m" in row else "density_kg_m3"
        value = _number(row[field], field, positive=True)
        for uid in entries:
            if not isinstance(uid,str) or uid not in members:
                raise AnalysisError("Unknown member in mass group "+name)
            if uid in assignments:
                raise AnalysisError("A member can receive its mass only once. Duplicate "+uid)
            linear = value if field == "mass_kg_m" else value*members[uid]["section_area"]
            assignments[uid] = name, linear, row["source"]
    if assignments.keys() != members.keys():
        raise AnalysisError("Assign a mass group to every selected physical member")
    return assignments


def _mass(nodes, members, definition, origin, profile=None):
    _keys(definition, ("source", "gravity_m_s2", "groups", "truss_transfer",
                       "other_loads_exclude_member_weight"))
    _label(definition["source"], "member weight source")
    if definition["other_loads_exclude_member_weight"] is not True:
        raise AnalysisError("Confirm that other loads exclude member weight")
    gravity = _number(definition["gravity_m_s2"], "gravity", positive=True)
    truss = any(row["kind"] == "truss" for row in members.values())
    if definition["truss_transfer"] != ("half_to_each_end" if truss else None):
        raise AnalysisError("Use half_to_each_end for axial links and null for frames alone")
    assigned = _groups(definition["groups"], members, profile)
    results, uniform, nodal, cases, transferred = {}, {}, {}, [], []
    for key, member in sorted(members.items()):
        name, rate, source = assigned[key]
        i, j = member["start"], member["end"]
        a, b = nodes[i], nodes[j]
        length = math.dist(a, b)
        centroid = [(x+y)/2 for x,y in zip(a,b)]
        mass = length*rate
        weight = mass*gravity
        if not 0. < weight < 1e95:
            raise AnalysisError("Weight outside the finite solver range for "+key)
        body = [0.,0.,-weight,0.,0.,0.]
        applied = _resultant(centroid, origin, body)
        cases.append(applied)
        if member["kind"] == "frame":
            uniform[key] = [0.,0.,-rate*gravity]
            transferred.append(_resultant(centroid, origin, [v*length for v in uniform[key]]+[0.]*3))
        else:
            for uid in (i, j):
                _add(nodal, uid, [f/2 for f in body])
        results[key] = dict(group=name, source=source, kind=member["kind"], length_m=length,
                            section_area_m2=member["section_area"], mass_kg_m=rate, mass_kg=mass,
                            centroid_m=centroid, weight_N=weight, start=i, end=j)
    total = math.fsum(row["mass_kg"] for row in results.values())
    centre = [math.fsum(row["centroid_m"][i]*row["mass_kg"] for row in results.values())/total
              for i in range(3)]
    transferred += [_resultant(nodes[k], origin, u) for k,u in nodal.items()]
    applied = _sum(cases)
    residual = _balance(cases+[[-x for x in v] for v in transferred], "member weight", 1e-10)
    return dict(source=definition["source"], gravity_m_s2=gravity, members=results,
                nodes_m={k:list(nodes[k]) for k in sorted(nodes)}, origin_m=origin,
                truss_transfer=definition["truss_transfer"], total_mass_kg=total, centroid_m=centre,
                total_weight_N=math.fsum(r["weight_N"] for r in results.values()),
                spatial_applied=dict(zip(_RESULTANTS,applied,strict=True)), transfer_residual=residual,
                uniform_N_m=uniform, joint_actions_N_Nm=nodal,
                scope="Gravity acts in global negative Z. Axial links contribute equal end loads. "
                      "The model excludes local link bending and any unselected products. Check all "
                      "density and line mass records. No skin, joint, foundation or secondary mass is inferred.")


def _basis(study, definition):
    from .analysis_studies import run_study

    _keys(study, ("operation", "input", "revision", "source"))
    op = study["operation"]
    if op not in ("space_frame", "profile_frame", "warehouse_space"):
        raise AnalysisError("Choose a space_frame, profile_frame or warehouse_space request")
    if _label(study["source"], "study source").startswith(_PREFIX):
        raise AnalysisError("Start from the original study before member weight")
    baseline = run_study(study)
    result = baseline["result"]
    profile = None
    if op == "warehouse_space":
        if any(case["category"]=="member_weight" for case in study["input"]["cases"].values()):
            raise AnalysisError("This study already has member weight")
        structure = result["basis"]["model"]
        profile = result["basis"].get("physical")
        origin = result["basis"]["origin_m"]
    else:
        if op == "profile_frame":
            profile = result["basis"]
        structure = profile if profile is not None else study["input"]
        origin = structure["nodes"][min(structure["nodes"])]
    props = _mass(structure["nodes"], structure["members"], definition, origin, profile)
    props.update(operation=op, revision=study["revision"], study_sha256=baseline["input_sha256"],
                 basis_sha256=fingerprint(dict(schema=_SCHEMA, study=study, definition=definition)),
                 omitted_ids=profile["omitted_ids"] if profile else [],
                 review_required=True, issue_allowed=False)
    return props, result


@numerical
def member_weight_basis(study, definition):
    """Define one complete mass inventory and its unfactored gravity resultant."""
    return _basis(study, definition)[0]


def _apply(study, definition, basis, baseline, case_id, factors):
    loaded = deepcopy(study)
    loaded["source"] = _PREFIX+basis["basis_sha256"]
    data, op = loaded["input"], loaded["operation"]
    _label(case_id, "case identifier")
    if len(case_id)>256:
        raise AnalysisError("Case identifier exceeds 256 characters")
    expected = data["combinations"].keys() if op == "warehouse_space" else ("static",)
    _keys(factors, expected)
    for value in factors.values():
        _number(value, "member weight factor")
    if op == "warehouse_space":
        if case_id in data["cases"]:
            raise AnalysisError("Use a distinct case for member weight")
        data["cases"][case_id] = dict(category="member_weight", definition=deepcopy(definition),
                                     basis_sha256=baseline["basis"]["basis_sha256"])
        for case, factor in factors.items():
            data["combinations"][case]["factors"][case_id] = factor
    else:
        factor = factors["static"]
        for key, vector in basis["joint_actions_N_Nm"].items():
            _add(data["loads"], key, [v*factor for v in vector])
        for key, vector in basis["uniform_N_m"].items():
            field, target = ((data["uniform"], key) if op=="profile_frame"
                             else (data["members"][key], "uniform"))
            _add(field, target, [v*factor for v in vector])
    return loaded


def _differences(baseline, response, nodes, origin, actions, factor):
    reactions, movements = {}, {}
    for key in sorted(baseline["displacements"]):
        # Pure axial joints have no rotational degree of freedom. Preserve
        # the inactive marker without inventing a zero rotation.
        movements[key] = [None if a is None and b is None else b-a
                          for a,b in zip(baseline["displacements"][key],
                                         response["displacements"][key],strict=True)]
    for key in sorted(baseline["reactions"]):
        reactions[key] = [b-a for a,b in zip(baseline["reactions"][key],
                                               response["reactions"][key],strict=True)]
    applied = [actions[key]*factor for key in _RESULTANTS]
    balance = _balance([applied]+[_resultant(nodes[k],origin,r) for k,r in reactions.items()],
                       "change in member weight")
    worst = max(movements, key=lambda uid: abs(movements[uid][2]))
    return dict(factor=factor, displacements=movements, reactions=reactions, balance=balance,
                maximum_nodal_vertical_change=dict(node=worst, signed_m=movements[worst][2]),
                vertical_reaction_change_N=math.fsum(row[2] for row in reactions.values()))


@numerical
def member_weight(study, definition, basis_sha256, case_id, factors):
    """Return a fully replayable loaded study and signed changes from the same original."""
    from .analysis_studies import run_study

    basis, baseline = _basis(study, definition)
    if basis_sha256 != basis["basis_sha256"]:
        raise AnalysisError("Stale member weight basis. Review geometry, mass and load exclusions")
    loaded = _apply(study, definition, basis, baseline, case_id, factors)
    reported = run_study(loaded)
    response = reported["result"]
    changes = {}
    for name, factor in sorted(factors.items()):
        if loaded["operation"] == "warehouse_space":
            base = baseline["combinations"][name]["results"]
            results = response["combinations"][name]["results"]
        else:
            base, results = baseline, response
        nodes = loaded["input"]["nodes"] if loaded["operation"]=="space_frame" else response["nodes"]
        changes[name] = _differences(base, results, nodes, basis["origin_m"], basis["spatial_applied"], factor)
    warnings = list(response.get("warnings",[]))
    if basis["omitted_ids"]:
        warnings.append("Unselected physical products are outside the mass inventory.")
    return dict(basis=basis, case_id=case_id, loaded_study=loaded, changes=changes, warnings=warnings,
                loaded_result_sha256=fingerprint(reported), loaded_input_sha256=reported["input_sha256"],
                review_required=True, issue_allowed=False,
                scope=basis["scope"]+" Compare the supplied original with the returned loaded study. "
                      "Review any duplicate mass, use of other dead loads and transfer assumptions independently.")
