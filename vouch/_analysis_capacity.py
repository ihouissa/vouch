"""Coincident local action checks against supplied convex member domains."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
import math

from .analysis import AnalysisError, _ids, _number
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical


_COMPONENTS = {
    "axial": ("axial_N",),
    "plane": ("axial_N", "force_y_N", "moment_z_Nm"),
    "spatial": ("axial_N", "force_y_N", "force_z_N", "torsion_Nm", "moment_y_Nm", "moment_z_Nm"),
}
_SOURCES = frozenset(("frame", "warehouse", "space_frame", "profile_frame", "combinations", "portal_pressures",
                      "warehouse_space", "warehouse_footings", "warehouse_soil_cases", "warehouse_soil_frame", "spatial_cases", "spatial_thermal", "spatial_bracing", "braced_bays", "roof_truss"))
_SIGN = ("Use the outward normal along positive local x. Axial force is positive in tension. "
         "Positive local forces and moments follow the local axes. The plane member's force_y_N "
         "is the negative of its reported shear_N.")


@dataclass
class _Segment:
    uid: str
    start: str
    end: str
    length: float
    kind: str
    coefficients: dict
    axes: list
    slack: bool


def _line(start, end):
    return (start, end-start, 0.)


def _moment(v, m0, m1, L):
    # Signed shear v is the derivative of the chosen moment. Its linear
    # variation integrates to a quadratic in the segment fraction.
    a, b = L*v[0], L*v[1]/2
    if abs(math.fsum([m0, a, b, -m1])) > 1e-7*max(1., abs(a), abs(b), abs(m0), abs(m1)):
        raise AnalysisError("Member forces do not reproduce the final moment")
    return m0, a, b


def _segment(uid, row, nodes):
    start, end = row["start"], row["end"]
    L = row["length_m"]
    axis = [(b-a)/L for a,b in zip(nodes[start], nodes[end], strict=True)]
    if row["kind"] == "truss":
        if "local_end_axial_N" in row:
            N = -row["local_end_axial_N"][0]
        else:
            N = -row["local_end_actions_N_N_Nm"][0]
        axes = [axis]
        kind = "axial"
        terms = [(N, 0., 0.)]
    elif "local_end_actions_N_Nm" in row:
        axes = row["local_axes_global"]
        a, b = row["local_end_actions_N_Nm"]
        N, vy, vz = [_line(-a[i], b[i]) for i in range(3)]
        kt = _line(-a[3], b[3])
        my = _moment(vz, -a[4], b[4], L)
        mz = _moment(tuple(-v for v in vy), -a[5], b[5], L)
        kind = "spatial"
        terms = [N, vy, vz, kt, my, mz]
    else:
        axes = [axis, [-axis[1], axis[0]]]
        f = row["local_end_actions_N_N_Nm"]
        N, vy = [_line(-f[i], f[i+3]) for i in range(2)]
        mz = _moment(tuple(-v for v in vy), -f[2], f[5], L)
        kind = "plane"
        terms = [N, vy, mz]
    return _Segment(uid, start, end, L, kind, dict(zip(_COMPONENTS[kind], terms, strict=True)),
                    axes, row.get("slack", False))


def _responses(study, data):
    """Each row follows one ordered, unbroken path in one actual load case."""
    operation = study["operation"]
    if operation == "warehouse":
        if data["status"] != "calculated":
            raise AnalysisError("The warehouse analysis is blocked. Resolve the structural inputs")
        for uid, row in sorted(data["results"]["members"].items()):
            yield uid, "gravity", [_segment(uid, row, data["geometry"]["nodes"])]
    elif operation in ("frame", "space_frame", "profile_frame"):
        nodes = data["nodes"] if operation == "profile_frame" else study["input"]["nodes"]
        for uid, row in sorted(data["members"].items()):
            yield uid, "static", [_segment(uid, row, nodes)]
    elif operation in ("spatial_thermal","spatial_bracing"):
        for uid,parts in sorted(data["segments"].items()):
            order=sorted(parts,key=lambda key:parts[key][0])
            yield uid,data["basis"]["combination"],[_segment(k,data["members"][k],data["nodes"]) for k in order]
    elif operation in ("braced_bays", "roof_truss"):
        nodes = data["model"]["nodes"]
        for uid, spec in sorted(data["model"]["members"].items()):
            for case, solution in sorted(data["cases"].items()):
                row = solution["results"]["members"].get(uid)
                if row is None:
                    brace = solution["brace_states"].get(uid, {})
                    if brace.get("state") != "slack" or brace.get("tensile_force_N") != 0.:
                        raise AnalysisError(f"Missing member response for {uid}")
                    a, b = spec["start"], spec["end"]
                    row = dict(kind="truss", start=a, end=b, length_m=math.dist(nodes[a], nodes[b]),
                               local_end_axial_N=[0., 0.], slack=True)
                yield uid, case, [_segment(uid, row, nodes)]
    else:
        if operation == "portal_pressures":
            sets = sorted(data["frames"].items())
            suffix = {face["member"]: face["element_suffix"] for face in data["basis"]["faces"].values()}
        else:
            sets = [(None, data)]
        for frame, record in sets:
            for uid, parts in sorted(record["segments"].items()):
                member = uid if frame is None else frame+suffix[uid]
                if isinstance(parts, dict):
                    order = sorted(parts, key=lambda k: parts[k][0])
                else:
                    order = parts
                for case, solution in sorted(record["combinations"].items()):
                    rows = solution["results"]["members"]
                    yield member, case, [_segment(k, rows[k], record["nodes"]) for k in order]


def _basis(study):
    from .analysis_studies import run_study

    if not isinstance(study, dict) or _label(study.get("operation"), "source operation") not in _SOURCES:
        raise AnalysisError(f"Choose a source calculation from {sorted(_SOURCES)}")
    report = run_study(study)
    data = report["result"]
    if study["operation"]=="warehouse_soil_frame":
        from ._analysis_soil_cases import single_members
        data=single_members(study,data)
    if study["operation"] in ("warehouse_footings","warehouse_soil_cases") and data["blocked"]:
        raise AnalysisError("Resolve blocked foundation combinations before a member capacity review")
    members, paths, cases = {}, {}, set()
    count = 0
    for uid, case, segments in _responses(study, data):
        first, last = segments[0], segments[-1]
        if (any(a.end != b.start for a,b in zip(segments, segments[1:])) or
                any(v.kind != first.kind for v in segments)):
            raise AnalysisError("The analysis segments do not form a continuous member")
        for part in segments[1:]:
            if any(math.dist(a,b) > 1e-8 for a,b in zip(first.axes, part.axes, strict=True)):
                raise AnalysisError("Reorient the member before a common local capacity check")
        info = dict(kind=first.kind, start=first.start, end=last.end,
                    length_m=math.fsum(p.length for p in segments), local_axes_global=first.axes,
                    components=list(_COMPONENTS[first.kind]), segment_count=len(segments))
        if members.setdefault(uid, info) != info or case in paths.setdefault(uid, {}):
            raise AnalysisError("Inconsistent member identity between source cases")
        cases.add(case)
        paths[uid][case] = segments
        count += len(segments)
    if len(members)*len(cases) > 12000 or count > 30000:
        raise AnalysisError("Reduce the number of member, case or segment checks")
    if any(set(items) != cases for items in paths.values()):
        raise AnalysisError("Incomplete case coverage on a source member")
    warnings = list(data.get("warnings", []))
    if study["operation"] == "warehouse":
        warnings.append("The warehouse case covers the representative gravity portal only.")
        warnings.append("Wind blocked. " + data["wind"]["reason"])
    if data.get("energy_balance") == "roundoff_limited":
        warnings.append("Review the absolute energy residual in the source calculation.")
    basis = dict(schema="member-capacity-v1", study_sha256=report["input_sha256"],
                 result_sha256=fingerprint(report), operation=study["operation"],
                 revision=study["revision"], source=study["source"], cases=sorted(cases),
                 source_scope=data.get("scope") or data.get("method"), members=members,
                 sign_convention=_SIGN, warnings=warnings)
    return dict(basis, basis_sha256=fingerprint(basis), issue_allowed=False, review_required=True), paths


@numerical
def capacity_basis(study):
    """Identify every member and its local components before assigning limits."""
    return _basis(study)[0]


def _faces(uid, domain):
    _keys(domain, ("kind", "source", "revision", "scope", "limits", "interactions"), ("faces",))
    for name in ("source", "revision", "scope"):
        _label(domain[name], uid+" "+name)
    kind = _label(domain["kind"], "member domain kind")
    if kind not in _COMPONENTS:
        raise AnalysisError("Use an axial, plane or spatial capacity domain")
    labels = _COMPONENTS[kind]
    _keys(domain["limits"], labels)
    signed = {}
    faces = []
    for name in labels:
        pair = domain["limits"][name]
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise AnalysisError(f"Give a signed negative and positive limit for {name}")
        values = tuple(_number(x, name+" limit") for x in pair)
        if not values[0] < 0. < values[1]:
            raise AnalysisError(f"Limits for {name} must enclose zero strictly")
        signed[name] = values
        for value in values:
            faces.append(("component", name, {name: value}))
    interactions = domain["interactions"]
    _ids(interactions, "interaction groups")
    for label, fields in sorted(interactions.items()):
        if (not isinstance(fields, list) or not 2 <= len(fields) <= len(labels)
                or any(not isinstance(name, str) or name not in labels for name in fields)
                or len(set(fields)) != len(fields)):
            raise AnalysisError("Use distinct local component names in every interaction group")
        names = sorted(fields)
        for values in product(*(signed[k] for k in names)):
            faces.append(("interaction", label, dict(zip(names, values))))
        if len(faces) > 160:
            raise AnalysisError("Use at most 160 signed planes in each domain")
    extra = domain.get("faces", {})
    _ids(extra, "additional faces")
    if len(extra)+len(faces) > 160:
        raise AnalysisError("Use at most 160 signed planes in each domain")
    for label, supplied in sorted(extra.items()):
        _ids(supplied, "signed intercepts")
        if len(supplied) < 2 or set(supplied)-set(labels):
            raise AnalysisError("Give at least two signed local intercepts per additional face")
        terms = {name: _number(value, name+" intercept") for name, value in sorted(supplied.items())}
        if not all(terms.values()):
            raise AnalysisError("A signed action intercept cannot be zero")
        faces.append(("face", label, terms))
    return kind, faces


def _maximum(case, segments, faces):
    """Maximise each signed linear interaction on each quadratic force field."""
    start = 0.
    best = None
    for segment in segments:
        coeff = segment.coefficients
        for category, name, limits in faces:
            a, b, c = (math.fsum(coeff[key][i]/value for key, value in limits.items())
                       for i in range(3))
            fractions = [0., 1.]
            if c < 0. and 0. < b < -2*c:
                fractions.append(-b/(2*c))
            for x in fractions:
                value = a+x*(b+x*c)
                if best is not None and value <= best["ratio"]:
                    continue
                actions = {key: p+x*(q+x*r) for key, (p,q,r) in coeff.items()}
                contributions = {key: actions[key]/limit for key, limit in limits.items()}
                if not math.isclose(value, math.fsum(contributions.values()), rel_tol=1e-9, abs_tol=1e-10):
                    raise AnalysisError("The face ratio failed the local force recovery check")
                best = dict(case=case, segment=segment.uid, x_m=start+x*segment.length,
                            segment_fraction=x, slack=segment.slack, category=category,
                            criterion=name, signed_intercepts=limits, actions=actions,
                            contributions=contributions, ratio=value)
        start += segment.length
    return best


def _status(ratio):
    if math.isclose(ratio, 1., rel_tol=1e-10):
        return "at_limit"
    return "above_limit" if ratio > 1. else "below_limit"


@numerical
def member_capacity(study, basis_sha256, domains, assignments):
    """Check only explicit external domains on freshly calculated action paths."""
    basis, paths = _basis(study)
    if basis["basis_sha256"] != basis_sha256:
        raise AnalysisError("The member study changed. Review a new capacity basis and assignments")
    _ids(domains, "member capacity domains")
    _ids(assignments, "member assignments")
    if len(domains) > 128:
        raise AnalysisError("Use at most 128 capacity domains")
    if set(assignments)-set(paths):
        raise AnalysisError("An assignment names an unknown source member")
    if any(_label(name, "domain identifier") not in domains for name in assignments.values()):
        raise AnalysisError("An assignment names an unknown capacity domain")
    if set(domains)-set(assignments.values()):
        raise AnalysisError("Remove unused domains or assign them to specified members")
    limits = {name: _faces(name, domain) for name, domain in sorted(domains.items())}
    work = sum(len(limits[domain][1])*sum(len(segments) for segments in paths[key].values())
               for key, domain in assignments.items())
    if work > 500000:
        raise AnalysisError("Reduce the number of cases, member segments or domain planes")
    results, peak = {}, None
    counts = dict(below_limit=0, at_limit=0, above_limit=0, blocked=0)
    for key, cases in sorted(paths.items()):
        if key not in assignments:
            results[key] = dict(status="blocked", reason="No supplied member limits")
            counts["blocked"] += 1
            continue
        name = assignments[key]
        kind, checks = limits[name]
        if basis["members"][key]["kind"] != kind:
            raise AnalysisError(f"The supplied domain does not match the local actions on {key}")
        per_case = {case: _maximum(case, segments, checks) for case, segments in sorted(cases.items())}
        governing = max(per_case.values(), key=lambda entry: entry["ratio"])
        status = _status(governing["ratio"])
        counts[status] += 1
        if peak is None or governing["ratio"] > peak["ratio"]:
            peak = dict(governing, member=key, domain=name)
        results[key] = dict(domain=name, status=status, governing=governing, cases=per_case)
    warnings = list(basis["warnings"])
    if counts["blocked"]:
        warnings.append("Missing member limits leave incomplete coverage. Review all blocked members.")
    if counts["at_limit"]:
        warnings.append("Some ratios are within 1e-10 of unity. Check numerical sensitivity and source precision.")
    if any(kind != "axial" and not domains[uid]["interactions"] and not domains[uid].get("faces")
           for uid, (kind, _) in limits.items()):
        warnings.append("At least one frame domain supplies component limits without interaction terms.")
    summary = {name: dict(kind=kind, signed_planes=len(faces), source=domains[name]["source"],
                          scope=domains[name]["scope"], revision=domains[name]["revision"],
                          definition_sha256=fingerprint(domains[name]))
               for name, (kind, faces) in limits.items()}
    return dict(
        basis=basis, counts=counts, assignment_sha256=fingerprint(assignments), domains=summary,
        members=results, governing=peak, complete_coverage=counts["blocked"] == 0,
        warnings=warnings, review_required=True, issue_allowed=False,
        scope="Extrema of coincident linear action ratios over prismatic member segments. "
              "The project supplies each signed action limit and interaction. Confirm section identity, "
              "orientation, units and applicability. No inferred strength, stability, fatigue, "
              "design factor, load completeness or regulatory approval.",
    )
