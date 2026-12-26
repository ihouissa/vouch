"""Editable pin-jointed roof systems and simple multi-storey braced elevations."""
from __future__ import annotations

from itertools import combinations
import math

from .analysis import AnalysisError, InstabilityError, _assemble, _ids, _number, _vector, solve_frame
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical


def _members(nodes, edge_list, sections):
    """Apply each declared section to its role. Retain a material take-off per axis."""
    _keys(sections, {entry[1] for entry in edge_list})
    for role, props in sections.items():
        _keys(props, ("material", "section", "source", "elastic_modulus", "section_area", "mass_kg_m"))
        for field in ("material", "section", "source"):
            _label(props[field], role + " " + field)
        for field in ("elastic_modulus", "section_area", "mass_kg_m"):
            _number(props[field], role + " " + field, positive=True)
    members, schedule = {}, {}
    for uid, role, a, b in edge_list:
        props = sections[role]
        members[uid] = dict(start=a, end=b, kind="truss", elastic_modulus=props["elastic_modulus"],
                            section_area=props["section_area"])
        length = math.dist(nodes[a], nodes[b])
        schedule[uid] = dict(role=role, material=props["material"], section=props["section"],
                             length_m=length, mass_kg=length*props["mass_kg_m"], source=props["source"])
    if len(members) != len(edge_list):
        raise AnalysisError("Member identifiers must be unique")
    return members, schedule


def _loads(nodes, members, schedule, case, roof):
    required = ("source", "nodal", "gravity_m_s2")
    _keys(case, required if roof is None else required+("roof_global_N_m",))
    _label(case["source"], "load source")
    _ids(case["nodal"], "nodal forces")
    if case["nodal"].keys()-nodes.keys():
        raise AnalysisError("Unknown truss load node")
    loads = {name: list(_vector(v, 2, "joint force"))+[0.] for name, v in case["nodal"].items()}
    gravity = _number(case["gravity_m_s2"], "gravity_m_s2")
    if gravity < 0:
        raise AnalysisError("Use non-negative gravity. Enter zero to omit member weight")
    if roof is not None:
        fx, fy = _vector(case["roof_global_N_m"], 2, "roof action per projected metre")
        for name, width in roof.items():
            row = loads.setdefault(name, [0., 0., 0.])
            row[0] += fx*width
            row[1] += fy*width
    if gravity:
        for uid, member in members.items():
            for end in ("start", "end"):
                row = loads.setdefault(member[end], [0., 0., 0.])
                row[1] -= gravity*schedule[uid]["mass_kg"]/2
    if not loads:
        raise AnalysisError("An empty load case requires an explicit action")
    return loads


def _trial_forces(nodes, members, ids, movement):
    forces = {}
    for uid in ids:
        item = members[uid]
        a, b = item["start"], item["end"]
        vector = [u-v for u, v in zip(nodes[b], nodes[a])]
        L = math.hypot(*vector)
        extension = math.fsum((movement[b][i]-movement[a][i])*vector[i] for i in (0, 1))/L
        forces[uid] = (extension, item["elastic_modulus"]*item["section_area"]*extension/L)
    return forces


def _unilateral(nodes, members, supports, loads, tension):
    """Solve the piecewise-linear axial forces of zero-slack unilateral members.

    First try a simultaneous sign update. A bounded search over the remaining
    active sets covers singular intermediate states and update cycles.
    """
    if not tension:
        return solve_frame(nodes, members, supports, loads, stations=2), {}, 1
    _assemble(nodes, members, supports, loads)
    tolerance = 1e-10*max(1., *(abs(f) for row in loads.values() for f in row))
    tried = set()
    ids = sorted(tension)

    def test(active):
        while active not in tried:
            tried.add(active)
            selected = {k: v for k, v in members.items() if k not in tension or k in active}
            try:
                results = solve_frame(nodes, selected, supports, loads, stations=2)
            except InstabilityError:
                break
            trial = _trial_forces(nodes, members, ids, results["displacements"])
            positive = frozenset(k for k, (extension, force) in trial.items() if force > tolerance)
            if positive == active:
                states = {
                    k: dict(state="tension" if k in active else ("slack" if force < -tolerance else "neutral"),
                            extension_m=extension, tensile_force_N=force if k in active else 0.)
                    for k, (extension, force) in trial.items()
                }
                return results, states, len(tried)
            active = positive
        return None

    for count in range(len(ids), -1, -1):
        for active in combinations(ids, count):
            solution = test(frozenset(active))
            if solution:
                return solution
    raise AnalysisError("No stable active set without compressed or neutral tension-only braces")


def _summary(result, loads, members, schedule):
    energy = []
    forces = []
    for name, row in result["members"].items():
        m = members[name]
        force = row["stations"][0]["axial_N"]
        forces.append((force, name))
        energy.append(force*force*schedule[name]["length_m"]/(2*m["section_area"]*m["elastic_modulus"]))
    strain = math.fsum(energy)
    motion = result["displacements"]
    work = math.fsum(v[i]*motion[k][i]/2 for k, v in loads.items() for i in (0, 1))
    if abs(strain-work) > 1e-7*max(1., abs(strain), abs(work)):
        raise AnalysisError("Internal strain energy and external work disagree")
    summary = dict(strain_energy_J=strain, external_work_J=work)
    for key, (value, label) in (("axial_min_N", min(forces)), ("axial_max_N", max(forces))):
        summary[key] = dict(member=label, value=value)
    for i, key in enumerate(("horizontal_m", "vertical_m")):
        _, node, value = max((abs(row[i]), k, row[i]) for k, row in motion.items())
        summary[key] = dict(node=node, value=value)
    return summary


def _study(nodes, members, schedule, supports, cases, *, roof=None, tension=frozenset()):
    _ids(cases, "cases")
    if not 1 <= len(cases) <= 16:
        raise AnalysisError("Provide 1 to 16 explicit load cases")
    if len(tension) > 8 or (tension and len(nodes) > 32):
        raise AnalysisError("Unilateral bracing is limited to eight tension-only bars and 32 nodes")
    if len(cases)*2**len(tension) > 1024:
        raise AnalysisError("Reduce tension-only bars or the number of load cases")
    records = {}
    for label, case in sorted(cases.items()):
        loads = _loads(nodes, members, schedule, case, roof)
        result, states, attempts = _unilateral(nodes, members, supports, loads, tension)
        records[label] = dict(source=case["source"], loads=loads, results=result,
                              brace_states=states, active_sets_tested=attempts,
                              summary=_summary(result, loads, members, schedule))
    model = dict(nodes=nodes, members=members, supports=supports, tension_only=sorted(tension))
    return {
        "review_required": True, "model_sha256": fingerprint(model), "model": model,
        "schedule": schedule, "cases": records,
        "total_mass_kg": math.fsum(v["mass_kg"] for v in schedule.values()),
        "total_length_m": math.fsum(v["length_m"] for v in schedule.values()),
    }


@numerical
def roof_truss(layout, span_m, depth_m, rise_m, panels, sections, supports, cases):
    """Pratt, Howe or parallel Warren geometry with pin joints and horizontal projected load."""
    span = _number(span_m, "span_m", positive=True)
    depth = _number(depth_m, "depth_m", positive=True)
    rise = _number(rise_m, "rise_m")
    if type(panels) is not int or not 2 <= panels <= 64 or panels % 2:
        raise AnalysisError("Specify an even panel count from 2 to 64")
    if layout not in ("pratt", "howe", "warren") or rise < 0:
        raise AnalysisError("Select pratt, howe or warren with non-negative rise")
    if layout == "warren" and rise != 0:
        raise AnalysisError("Only parallel Warren chords are supported. Specify zero rise")
    _keys(supports, ("left", "right"))
    pitch = span/panels
    bottom = [f"B{i:03}" for i in range(panels+1)]
    top = [f"T{i:03}" for i in range(panels + int(layout != "warren"))]
    nodes = {uid: [i*pitch, 0.] for i, uid in enumerate(bottom)}
    contact, links = {}, []
    for i, uid in enumerate(top):
        if layout == "warren":
            nodes[uid] = [(i+.5)*pitch, depth]
            contact[uid] = pitch
        else:
            nodes[uid] = [i*pitch, depth+2*rise*min(i, panels-i)/panels]
            contact[uid] = pitch/2 if i in (0, panels) else pitch
            links.append((f"V{i:03}", "vertical", bottom[i], uid))
    for series, role in ((bottom, "bottom"), (top, "top")):
        for i, (a, b) in enumerate(zip(series, series[1:])):
            links.append((f"{role}-{i:03}", role, a, b))
    for i in range(panels):
        if layout == "warren":
            links.extend(((f"D{i:03}a", "diagonal", bottom[i], top[i]),
                          (f"D{i:03}b", "diagonal", top[i], bottom[i+1])))
        elif (i < panels/2) == (layout == "pratt"):
            links.append((f"D{i:03}", "diagonal", top[i], bottom[i+1]))
        else:
            links.append((f"D{i:03}", "diagonal", bottom[i], top[i+1]))
    members, schedule = _members(nodes, links, sections)
    fixed = {bottom[0]: supports["left"], bottom[-1]: supports["right"]}
    out = _study(nodes, members, schedule, fixed, cases, roof=contact)
    out.update(projected_widths_m=contact, layout=layout,
               scope="Pin-jointed plane truss. Signed roof load per horizontal projected metre. "
                     "Member weight is shared between its ends if gravity is nonzero. "
                     "No bending, buckling, local load introduction, connection or capacity check.")
    return out


@numerical
def braced_bays(spans_m, heights_m, panels, sections, supports, cases):
    """Pin-connected rectangular elevations. Crossed braces do not join at their crossing."""
    axes = []
    for values, field in ((spans_m, "spans_m"), (heights_m, "heights_m")):
        if not isinstance(values, list) or not 1 <= len(values) <= 8:
            raise AnalysisError("Specify one to eight bays or storeys")
        positions = [0.]
        for dim in values:
            positions.append(positions[-1]+_number(dim, field, positive=True))
        axes.append(positions)
    x, y = axes
    grid = [[f"N{j:02}.{i:02}" for i in range(len(x))] for j in range(len(y))]
    nodes = {grid[j][i]: [a, b] for i, a in enumerate(x) for j, b in enumerate(y)}
    required = [f"P{j:02}.{i:02}" for j in range(1, len(y)) for i in range(1, len(x))]
    _keys(panels, required)
    _ids(supports, "supports")
    if supports.keys()-set(grid[0]):
        raise AnalysisError("Name only base joints in the support map")
    links, tension, crossed = [], set(), []
    for j in range(1, len(y)):
        for i in range(len(x)):
            links.append((f"C{j:02}.{i:02}", "column", grid[j-1][i], grid[j][i]))
            if not i:
                continue
            label = f"P{j:02}.{i:02}"
            config = panels[label]
            _keys(config, ("layout",), ("behaviour",))
            layout, response = config["layout"], config.get("behaviour")
            if layout not in ("open", "rising", "falling", "cross"):
                raise AnalysisError("Use an open, rising, falling or cross panel")
            if layout == "open":
                if "behaviour" in config:
                    raise AnalysisError("Remove the unused brace behaviour")
            elif response not in ("axial", "tension_only"):
                raise AnalysisError("Choose axial or tension_only for each braced panel")
            links.append((f"T{j:02}.{i:02}", "tie", grid[j][i-1], grid[j][i]))
            if layout == "cross":
                crossed.append(label)
            for kind, start, end in (("rising", grid[j-1][i-1], grid[j][i]),
                                     ("falling", grid[j][i-1], grid[j-1][i])):
                if layout in (kind, "cross"):
                    uid = label+"-"+kind
                    links.append((uid, "brace", start, end))
                    if response == "tension_only":
                        tension.add(uid)
    members, schedule = _members(nodes, links, sections)
    out = _study(nodes, members, schedule, supports, cases, tension=tension)
    for case in out["cases"].values():
        movement = case["results"]["displacements"]
        drift = {}
        for j in range(1, len(y)):
            for i in range(len(x)):
                top, bottom = grid[j][i], grid[j-1][i]
                dx = movement[top][0]-movement[bottom][0]
                drift[top] = dict(lower_node=bottom, horizontal_change_m=dx,
                                  signed_ratio=dx/(y[j]-y[j-1]))
        case["storey_drift"] = drift
    out.update(crossed_without_joint=crossed,
               scope="Pin-connected elevation. Crossed bars have no joint at their intersection. "
                     "Zero initial slack and small-displacement response. Inactive braces carry no force. "
                     "No cable sag, compression buckling, frame action, diaphragm or connection check.")
    return out
