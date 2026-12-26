"""Rigid plate equilibrium with unilateral face contact and discrete tension springs.

Normal action is positive away from the support. Bolt lines elongate only on
opening. Contact is restricted to the stated rectangular footprint less holes.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from .analysis import AnalysisError, _ids, _number, _solve, _vector, np
from ._analysis_connections import bolt_group
from ._analysis_curvature import _disk
from ._analysis_foundations import _contact, _SQUARE
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical


@dataclass
class _State:
    contact: object
    jac: object
    polygon: list
    displacement: object
    gaps: object
    tension: object
    recovery: object
    potential: float


def _aperture(centre, radius, hx, hy, d):
    """Integrate b b^T over a hole intersected by the compression half-plane.

    Here b = [1, (x-x0)/hx, (y-y0)/hy]. For each circular strip the other
    second moment follows from (radius^2 area - first-axis inertia)/3.
    """
    gx, gy = d[1]/hx, d[2]/hy
    norm = math.hypot(gx, gy)
    offset = float(centre @ d)
    if offset > 0 and offset >= norm*radius:
        return None
    if norm == 0. or offset <= -norm*radius:
        area = math.pi*radius**2
        polar = area*radius**2/4
        return area*np.outer(centre, centre)+np.diag([0., polar/hx**2, polar/hy**2])
    x, y = gx/norm, gy/norm
    p = np.array([0., x/hx, y/hy])
    h = np.array([0., -y/hx, x/hy])
    end = min(radius, max(-radius, -offset/norm))
    area, first, _, pp, _ = _disk(radius, -radius, end)
    hh = (radius**2*area-pp)/3
    return (area*np.outer(centre, centre)+first*(np.outer(centre, p)+np.outer(p, centre))
            +pp*np.outer(p, p)+hh*np.outer(h, h))


class _Plate:
    def __init__(self, plate, bolts, contact):
        _keys(contact, ("source", "bounds_xy_m", "stiffness_Pa_m", "assumption"))
        _label(contact["source"], "contact source")
        if contact["assumption"] != "rigid_unpreloaded_no_friction":
            raise AnalysisError("Confirm the rigid, unpreloaded, frictionless plate assumption")
        x1, y1, x2, y2 = _vector(contact["bounds_xy_m"], 4, "contact footprint")
        width, height = plate["size_m"]
        if not (-width/2 <= x1 < x2 <= width/2 and -height/2 <= y1 < y2 <= height/2):
            raise AnalysisError("Give the contact footprint inside the plate")
        self.x, self.y = (x1+x2)/2, (y1+y2)/2
        self.hx, self.hy = (x2-x1)/2, (y2-y1)/2
        if min(self.hx, self.hy) < 1e-8:
            raise AnalysisError("Contact footprint dimensions are too small")
        self.stiffness = _number(contact["stiffness_Pa_m"], "contact stiffness", positive=True)
        self.names = sorted(bolts)
        points, radii, weights = [], [], []
        for uid in self.names:
            item = bolts[uid]
            x, y = item["xy_m"]
            radius = item["hole_diameter_m"]/2
            if min(x-x1, x2-x, y-y1, y2-y) <= radius:
                raise AnalysisError("Keep each bolt hole inside the stated contact footprint")
            points.append((1., (x-self.x)/self.hx, (y-self.y)/self.hy))
            radii.append(radius)
            weights.append(_number(item["tension_stiffness_N_m"], uid+" axial stiffness", positive=True))
        self.net = 4*self.hx*self.hy-math.fsum(math.pi*r**2 for r in radii)
        self.B, self.radii, self.k = np.array(points), radii, np.array(weights)

    def position(self, x, y):
        return [self.x+x*self.hx, self.y+y*self.hy]

    def evaluate(self, d, target):
        polygon, area = _contact(-d)
        area *= self.hx*self.hy
        if polygon:
            for row, radius in zip(self.B, self.radii):
                cut = _aperture(row, radius, self.hx, self.hy, d)
                if cut is not None:
                    area -= cut
        contact = area*self.stiffness
        gaps = self.B @ d
        # At zero gap take a one-sided bolt tangent. A non-zero equilibrium
        # also has to pass the strict active-set test after the iterations.
        active = np.where(gaps >= 0., self.k, 0.)
        tension = np.where(gaps > 0., self.k*gaps, 0.)
        jac = contact + (self.B.T*active) @ self.B
        recovered = contact @ d + self.B.T @ tension
        energy = float((.5*recovered-target) @ d)
        return _State(area, jac, polygon, d, gaps, tension, recovered, energy)

    def solve(self, normal, mx, my):
        target = np.array([normal, (-my-self.x*normal)/self.hx, (mx-self.y*normal)/self.hy])
        magnitude = max(1., math.hypot(*target))
        state = self.evaluate(np.zeros(3), target)
        reference = state.jac
        for count in range(81):
            residual = target-state.recovery
            error = math.hypot(*residual)/magnitude
            if error <= 1e-10:
                matrix = (state.contact*self.stiffness
                          + (self.B.T*np.where(state.gaps > 0.,self.k,0.)) @ self.B)
                _, condition = _solve(matrix, residual)
                return self.summary(state, target, count, error, condition)
            if count == 80:
                raise AnalysisError("No converged end plate equilibrium in 80 steps")
            # A trial with only one or two open bolt rows may temporarily
            # have a singular tangent. The full matrix is a descent metric
            # only. It contributes no physical reaction or final stiffness.
            try:
                delta, _ = _solve(state.jac, residual)
            except (AnalysisError, np.linalg.LinAlgError):
                delta, _ = _solve(reference, residual)
            descent = float(delta @ residual)
            noise = 2e-14*max(1., abs(state.potential))
            for cut in range(24):
                scale = .5**cut
                trial = self.evaluate(state.displacement+scale*delta, target)
                if trial.potential <= state.potential-1e-4*scale*descent+noise:
                    state = trial
                    break
            else:
                raise AnalysisError("No decreasing step for end plate contact")

    def summary(self, state, target, count, error, condition):
        d = state.displacement
        elastic = state.contact*self.stiffness
        pressure = -elastic @ d
        contact = float(pressure[0])
        centre = self.position(float(pressure[1]/contact), float(pressure[2]/contact)) if contact > 0 else None
        corners = [dict(xy_m=self.position(x,y),
                        pressure_Pa=max(0., -float(d[0]+x*d[1]+y*d[2])*self.stiffness))
                   for x,y in _SQUARE]
        peak = max(c["pressure_Pa"] for c in corners)
        area = float(state.contact[0,0]) if peak > 0 else 0.
        if not -1e-10*self.net <= area <= (1.+1e-10)*self.net:
            raise AnalysisError("Invalid contact area after hole subtraction")
        area = min(self.net,max(0.,area))
        residual = state.recovery-target
        # Recover [Fz, Mx, My] about the physical plate centre.
        balance = [residual[0], self.y*residual[0]+self.hy*residual[2],
                   -self.x*residual[0]-self.hx*residual[1]]
        face_energy = float(d @ elastic @ d)/2
        bolt_energy = float(state.gaps @ state.tension)/2
        work = float(d @ target)/2
        if (min(face_energy, bolt_energy, contact) < -1e-8
                or abs(face_energy+bolt_energy-work) > 1e-7*max(1., abs(work))):
            raise AnalysisError("End plate contact failed the normal energy check")
        if not peak:
            mode = "open" if np.any(d) else "unloaded"
        elif self.net-area <= 1e-10*self.net:
            mode = "full"
        else:
            mode = "partial"
        slope_x, slope_y = d[1]/self.hx, d[2]/self.hy
        return dict(
            mode=mode, nominal_area_m2=self.net, contact_area_m2=area, contact_fraction=area/self.net,
            gross_contact_polygon_xy_m=[self.position(*p) for p in state.polygon] if peak else [],
            pressure_centre_xy_m=centre, corners=corners, compression_N=contact, max_pressure_Pa=peak,
            normal_motion_m=float(d[0]-self.x*slope_x-self.y*slope_y),
            rotation_xy_rad=[float(slope_y),float(-slope_x)],
            total_tension_N=float(sum(state.tension)),
            bolts={key:dict(separation_m=float(v),tension_N=float(t))
                   for key,v,t in zip(self.names,state.gaps,state.tension)},
            face_energy_J=face_energy, bolt_energy_J=bolt_energy, normal_work_J=work,
            residual_N_Nm_Nm=list(map(float,balance)), normalized_residual=error,
            tangent_condition_number=condition, iterations=count,
        )


def _criteria(limits):
    if limits is None:
        return
    keys = ("source", "shear_N", "tension_N", "exponent", "contact_pressure_Pa", "hole_bearing_Pa")
    _keys(limits, keys)
    _label(limits["source"], "supplied limits source")
    for key in keys[1:]:
        _number(limits[key], key, positive=True)
    if limits["exponent"] not in (1., 2.):
        raise AnalysisError("Use a declared linear or quadratic tension and shear comparison")


@numerical
def end_plate(plate, bolts, contact, action, limits=None):
    """Rigid-plate tension and contact with an independent elastic shear group."""
    _keys(action, ("force_N", "moment_Nm", "source"))
    _label(action["source"], "plate action source")
    fx, fy, fz = _vector(action["force_N"], 3, "force_N")
    mx, my, mz = _vector(action["moment_Nm"], 3, "moment_Nm")
    _criteria(limits)
    _ids(bolts, "bolts")
    shear_bolts = {}
    fields = ("source", "xy_m", "diameter_m", "hole_diameter_m", "relative_stiffness")
    for key, bolt in bolts.items():
        _keys(bolt, fields+("tension_stiffness_N_m",))
        shear_bolts[key] = {field:bolt[field] for field in fields}
    shear = bolt_group(plate, shear_bolts, dict(
        force_N=[fx, fy], couple_Nm=mz, xy_m=[0., 0.], source=action["source"]))
    plate_model = _Plate(plate, bolts, contact)
    normal = plate_model.solve(fz, mx, my)
    results, terms = {}, []
    for uid, row in normal.pop("bolts").items():
        info = shear["bolts"][uid]
        x, y = info["xy_m"]
        vx, vy = info["demand_N"]
        t = row["tension_N"]
        terms.append((vx, vy, t, y*t, -x*t, x*vy-y*vx))
        shear_force = info["resultant_N"]
        result = dict(row, xy_m=info["xy_m"], shear_xy_N=info["demand_N"], shear_N=shear_force,
                      nominal_hole_bearing_Pa=info["nominal_bearing_Pa"],
                      hole_diameter_m=bolts[uid]["hole_diameter_m"])
        if limits:
            power = limits["exponent"]
            shear_ratio, axial_ratio = shear_force/limits["shear_N"], t/limits["tension_N"]
            result.update(shear_ratio=shear_ratio, tension_ratio=axial_ratio,
                          interaction_ratio=math.hypot(shear_ratio, axial_ratio) if power == 2
                          else shear_ratio+axial_ratio,
                          hole_bearing_ratio=result["nominal_hole_bearing_Pa"]/limits["hole_bearing_Pa"])
        results[uid] = result
    x, y = normal["pressure_centre_xy_m"] or [0., 0.]
    face = -normal["compression_N"]
    terms.append((0., 0., face, y*face, -x*face, 0.))
    residual = []
    for part, target in zip(zip(*terms), (fx, fy, fz, mx, my, mz)):
        diff = math.fsum((*part, -target))
        if abs(diff) > 1e-7*max(1., abs(target), math.fsum(map(abs, part))):
            raise AnalysisError("End plate failed the six-component equilibrium check")
        residual.append(diff)
    maxima = {}
    fields = ["tension_N", "shear_N", "nominal_hole_bearing_Pa"]
    if limits:
        fields.extend(("interaction_ratio", "hole_bearing_ratio"))
        normal["pressure_ratio"] = normal["max_pressure_Pa"]/limits["contact_pressure_Pa"]
    for field in fields:
        name = max(results, key=lambda key: results[key][field])
        maxima[field] = dict(value=results[name][field], bolt=name)
    return dict(
        review_required=True, issue_allowed=False, normal=normal, bolts=results, peaks=maxima,
        plate_size_m=plate["size_m"], footprint_xy_m=contact["bounds_xy_m"],
        bolt_centre_xy_m=shear["centre_xy_m"], limits_supplied=limits is not None,
        plate_net_volume_m3=shear["net_plate_volume_m3"], residual_N_Nm=residual,
        scope="Small rotation rigid plate. Positive normal force separates the faces. "
              "The active contact area excludes all holes. Bolt tension and contact compression "
              "use independent linear springs. In-plane forces act through a separate elastic shear group. "
              "No pretension, friction, slip, plate bending, prying, yielding, tear-out, fatigue or code resistance.",
    )


def _rafter_cut(uid, joint, detail, data):
    from ._analysis_capacity import _segment

    name = joint["rafter"]
    source = data["basis"]["model"]["members"][name]
    node = joint["frame"]+"/"+joint["node"]
    if source["start"] == node:
        sign = 1.
    elif source["end"] == node:
        sign = -1.
    else:
        raise AnalysisError("The rafter does not intersect the selected knee")
    axes = np.array(joint["axes"])
    centre = np.array(joint["plate_centre_at_column_m"])
    arm = (axes[1]*joint["rafter_intercept_from_centre_m"]
           +axes[2]*detail["plate"]["thickness_m"])
    point = centre+arm
    choices = data["segments"][name]
    a = np.array(data["nodes"][source["start"]])
    b = np.array(data["nodes"][source["end"]])
    direction = b-a
    cut = float((point-a) @ direction/(direction @ direction))
    if not 0. < cut < 1. or math.dist(a+cut*direction, point) > 1e-7:
        raise AnalysisError("The plate intercept is outside the loaded rafter axis")
    key = next(k for k, (start, end) in sorted(choices.items(), key=lambda item:item[1][0])
               if start <= cut <= end)
    ratio = (cut-choices[key][0])/(choices[key][1]-choices[key][0])
    cases = {}
    for case, solution in sorted(data["combinations"].items()):
        segment = _segment(key, solution["results"]["members"][key], data["nodes"])
        actions = [p+ratio*(q+ratio*r) for p,q,r in segment.coefficients.values()]
        rotation = np.array(segment.axes).T*sign
        force = rotation @ actions[:3]
        moment = rotation @ actions[3:]
        at_face = moment+np.cross(arm,force)
        local = dict(force_N=(axes @ force).tolist(), moment_Nm=(axes @ at_face).tolist(),
                     source="Rafter at outer plate face, "+uid+" / "+case)
        cases[case] = dict(world_cut_force_N=force.tolist(), world_cut_moment_Nm=moment.tolist(),
                           action=local)
    return dict(cut_fraction=cut, segment=key, segment_fraction=ratio, section_world_m=point.tolist(),
                force_sign=sign, cases=cases)


def _overlap(joint, detail):
    width, depth, height = joint["column_size_m"]
    plate = detail["plate"]
    x, y = min(width,plate["width_m"])/2, plate["height_m"]/2
    offset = detail["vertical_offset_m"]
    return [-x, max(-y, -height-offset), x, min(y, -offset)]


def _column_fit(joint,detail,profile):
    """Check the hardware and rib envelope behind the actual near flange."""
    width,depth,height=joint["column_size_m"]
    kind=profile["shape"]
    if kind=="i":
        face=profile["flange_thickness_m"]
        web=profile["web_thickness_m"]
        side=width/2.
    elif kind=="rhs":
        face=profile["wall_thickness_m"]
        web=0.
        side=width/2.-face
    else:
        raise AnalysisError("A flat end plate requires a flat I or RHS column face")
    if not math.isclose(detail["column_grip_m"],face,rel_tol=1.e-9):
        raise AnalysisError("Column grip must match the selected single flange or wall thickness")
    radius=detail["bolt"]["clear_diameter_m"]/2.
    gaps={}
    for tag,(x,y) in joint["hole_centres_xy_m"].items():
        z=detail["vertical_offset_m"]+y
        margin=min(side-abs(x),-z,height+z)-radius
        if web:
            margin=min(margin,abs(x)-web/2.-radius)
        if margin<=1.e-12:
            raise AnalysisError("Bolt clearance meets the column web or side at "+tag)
        gaps[tag]=margin
    ribs={}
    for uid,rib in detail["stiffeners"].items():
        gap=rib.get("web_gap_m",0.)
        back=depth-2.*face-rib["projection_m"]
        edge=side-rib["width_m"]/2.
        side_gap=(gap-web)/2. if web else None
        if side_gap is not None and side_gap< -1.e-12:
            raise AnalysisError("Split the stiffener around the column web at "+uid)
        if min(back,edge)<-1.e-12:
            raise AnalysisError("Stiffener reaches beyond the inside column faces at "+uid)
        ribs[uid]=dict(back_m=max(0.,back),outer_edge_m=max(0.,edge),
                       web_side_m=max(0.,side_gap) if web else None)
    return dict(shape=kind,grip_m=face,clear_depth_m=depth-2.*face,bolt_margins_m=gaps,
                min_bolt_margin_m=min(gaps.values()),stiffeners=ribs)


@numerical
def knee_action_basis(study, detail, locked):
    """Use one warehouse model for both connection geometry and action recovery."""
    from .analysis_studies import run_study
    from ._analysis_knees import portal_knees

    _keys(study, ("operation","source","revision","input"))
    if study["operation"] not in ("warehouse_space","warehouse_footings"):
        raise AnalysisError("The knee action transfer needs a coupled spatial warehouse study")
    report = run_study(study)
    data = report["result"]
    spatial = study
    if study["operation"] == "warehouse_footings":
        if data["blocked"]:
            raise AnalysisError("Resolve blocked foundation combinations before the knee action transfer")
        spatial = study["input"]["study"]
        data = dict(data,basis={"model":data["frame_model"]})
    model = spatial["input"]["model"]
    if spatial["input"]["context"]["revision"] != spatial["revision"]:
        raise AnalysisError("The pressure and source revisions do not match")
    knees = portal_knees(model,detail,locked)
    profiles=spatial["input"].get("profiles")
    if profiles is not None:
        sections={uid:group["section_profile"] for group in profiles["groups"].values()
                  for uid in group["members"]}
    joints = {}
    for uid, joint in sorted(knees["joints"].items()):
        current = knees["templates"][joint["detail_sha256"]]
        joints[uid] = dict(joint, footprint_xy_m=_overlap(joint, current),
                           **_rafter_cut(uid, joint, current, data))
        if profiles is not None:
            joints[uid]["column_fit"]=_column_fit(joint,current,sections[joint["column"]])
    row = dict(schema="knee-actions-v1", source=study["source"], revision=study["revision"],
               study_sha256=report["input_sha256"], result_sha256=fingerprint(report),
               project_id=model["project_id"], templates=knees["templates"],
               cases=sorted(data["combinations"]), joints=joints)
    return dict(row, basis_sha256=fingerprint(row), review_required=True, issue_allowed=False,
                scope="Resultant from the rafter cut at the outer plate surface, transferred to the column "
                      "face. Local x is horizontal, local y is up and local z points inward. The support "
                      "overlap is geometrical only. No independent action from braces or other attachments.")


def _properties(row):
    _keys(row, ("source","assumption","footprint","shear_model","tension_stiffness_N_m",
                "contact_stiffness_Pa_m"), ("limits",))
    _label(row["source"], "connection stiffness source")
    if (row["assumption"] != "rigid_unpreloaded_no_friction"
            or row["footprint"] != "column_envelope_less_holes"
            or row["shear_model"] != "equal_bolt_stiffness"):
        raise AnalysisError("Confirm an unpreloaded rigid plate, column footprint less holes and equal shear springs")
    for key in ("tension_stiffness_N_m", "contact_stiffness_Pa_m"):
        _number(row[key], key, positive=True)
    _criteria(row.get("limits"))


def _transfer(uid, joint, data, physical):
    plate, bolt = data["plate"], data["bolt"]
    section = dict(size_m=[plate["width_m"],plate["height_m"]], thickness_m=plate["thickness_m"])
    contact = dict(source=physical["source"], bounds_xy_m=joint["footprint_xy_m"],
                   stiffness_Pa_m=physical["contact_stiffness_Pa_m"], assumption=physical["assumption"])
    bolts = {uid+"-bolt-"+key: dict(
        xy_m=point, diameter_m=bolt["diameter_m"], hole_diameter_m=bolt["hole_m"],
        relative_stiffness=1., tension_stiffness_N_m=physical["tension_stiffness_N_m"],
        source=physical["source"]) for key,point in sorted(joint["hole_centres_xy_m"].items())}
    cases = {}
    for case, load in sorted(joint["cases"].items()):
        try:
            result = end_plate(section, bolts, contact, load["action"], physical.get("limits"))
        except AnalysisError as error:
            cases[case] = dict(status="blocked",reason=str(error))
            continue
        if not math.isclose(result["plate_net_volume_m3"],joint["amounts"]["plate_net_m3"],rel_tol=1e-10):
            raise AnalysisError("The joint net volume and analytical footprint disagree")
        cases[case] = dict(status="calculated", **result)
    return cases


@numerical
def portal_knee_actions(study, detail, locked, basis_sha256, properties):
    """Combine the verified physical knee layout with supplied contact assumptions."""
    basis = knee_action_basis(study, detail, locked)
    if basis_sha256 != basis["basis_sha256"]:
        raise AnalysisError("The spatial model, actions or knee layout changed. Review a fresh basis")
    _ids(properties, "knee assumptions by detail digest")
    if properties.keys()-basis["templates"].keys():
        raise AnalysisError("Supplied stiffness refers to an absent knee detail")
    for record in properties.values():
        _properties(record)
    counts = dict(calculated=0,blocked=0,without_limits=0)
    responses, highest = {}, {}

    def add(key, value, joint, case, bolt=None):
        if key not in highest or value > highest[key]["value"]:
            highest[key] = dict(value=value, joint=joint, case=case, bolt=bolt)

    for uid, joint in sorted(basis["joints"].items()):
        tag = joint["detail_sha256"]
        if tag in properties:
            cases = _transfer(uid, joint, basis["templates"][tag], properties[tag])
        else:
            cases = {k:dict(status="blocked", reason="Supply contact and fastener stiffnesses for this detail")
                     for k in basis["cases"]}
        responses[uid] = cases
        for case, result in cases.items():
            counts[result["status"]] += 1
            if result["status"] == "blocked":
                continue
            if not result["limits_supplied"]:
                counts["without_limits"] += 1
            for key,row in sorted(result["peaks"].items()):
                add(key, row["value"], uid, case, row["bolt"])
            for key in ("max_pressure_Pa", "pressure_ratio"):
                if key in result["normal"]:
                    add(key, result["normal"][key], uid, case)
    warnings = []
    if any("column_fit" in joint for joint in basis["joints"].values()):
        warnings.append("Profile fit checks omit column bores, bolt installation access and fabrication tolerances.")
    if counts["blocked"]:
        warnings.append("Unresolved cases remain. Peaks cover calculated cases only.")
    if counts["without_limits"]:
        warnings.append("Some calculated cases have no external limits.")
    return dict(
        basis=basis, property_sha256=fingerprint(properties), responses=responses, counts=counts,
        peaks=highest, warnings=warnings, review_required=True, issue_allowed=False,
        scope=basis["scope"]+" Bolt axial springs resist tension only. Distributed springs resist "
              "compression over the declared rectangular overlap excluding holes. The rigid plate "
              "does not feed joint flexibility back into the frame. Check pretension, slip, prying, "
              "section surfaces, haunches, stiffeners, welds, other load paths and real resistance separately.",
    )
