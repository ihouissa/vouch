"""Rigid-jointed space frames, spherical end releases and axial bars in SI units."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .analysis import AnalysisError, _ids, _number, _vector, np
from ._analysis_boundary import static_solution, energy_check
from ._analysis_loads import _keys, _label
from ._analysis_modes import numerical


@dataclass
class _Member:
    start: str
    end: str
    length: float
    dofs: list
    axes: object
    map_local: object
    offset: object
    stiffness: object
    equivalent: object
    area: float
    EA: float
    load: object
    GJ: float | None = None
    EI_y: float | None = None
    EI_z: float | None = None
    fibres: dict | None = None
    shear: dict | None = None

    @property
    def bar(self):
        return self.GJ is None


def _axes(x, reference, name):
    ref = np.array(_vector(reference, 3, name + " reference_z"))
    norm = math.hypot(*ref)
    if norm == 0:
        raise AnalysisError(f"{name} needs a nonzero reference_z")
    y = np.cross(ref/norm, x)
    sine = math.hypot(*y)
    if sine < 1e-8:
        raise AnalysisError(f"{name} reference_z is parallel or too close to the member axis")
    y /= sine
    return np.array([x, y, np.cross(x, y)])


def _shear_areas(record):
    """Already corrected effective areas, in local force directions."""
    _keys(record, ("y", "z", "source"))
    _label(record["source"], "effective shear area source")
    return {k: _number(record[k], "effective shear area "+k, positive=True)
            for k in ("y", "z")} | {"source": record["source"]}


def _flexure(k, indices, EI, length, slope_sign, phi=None):
    """Positive local y rotation is rz. Positive local z rotation is -ry."""
    if phi is not None:
        # Exact static relation for a constant section. The symmetric
        # rotation mode contains both flexure and transverse shear.
        reduced = EI/(length*(1+phi))
        a = 12*reduced/length**2
        b = slope_sign*6*reduced/length
        c, d = (2-phi)*reduced, (4+phi)*reduced
        k[np.ix_(indices, indices)] = (
            (a, b, -a, b), (b, d, -b, c),
            (-a, -b, a, -b), (b, c, -b, d),
        )
        return
    a = 12*EI/length**3
    b = slope_sign*6*EI/length**2
    d = 2*EI/length
    k[np.ix_(indices, indices)] = (
        (a, b, -a, b), (b, 2*d, -b, d),
        (-a, -b, a, -b), (b, d, -b, 2*d),
    )


def _prepare(name, item, points, indices, active):
    base = ("kind", "start", "end", "elastic_modulus", "section_area")
    frame = ("shear_modulus", "inertia_y", "inertia_z", "torsion_constant", "reference_z", "joints")
    optional = ("uniform", "fibres", "shear_areas_m2")
    _keys(item, base, frame+optional)
    bar = item["kind"] == "truss"
    if bar:
        _keys(item, base)
    elif item["kind"] == "frame":
        _keys(item, base+frame, optional)
    else:
        raise AnalysisError("Member kind must be frame or truss")
    start, end = item["start"], item["end"]
    if any(not isinstance(uid, str) or uid not in points for uid in (start, end)):
        raise AnalysisError(f"Unknown end node on {name}")
    line = points[end]-points[start]
    length = math.hypot(*line)
    if length < 1e-9:
        raise AnalysisError(f"{name} length is below one nanometre")
    x = line/length
    dofs = [indices[uid]+i for uid in (start, end) for i in range(6)]
    E = _number(item["elastic_modulus"], name+" elastic_modulus", positive=True)
    A = _number(item["section_area"], name+" section_area", positive=True)
    pair = np.array([[1., -1.], [-1., 1.]])
    if bar:
        # Axial bars do not need an invented section roll.
        transform = np.zeros((2, 12))
        transform[0, :3] = transform[1, 6:9] = x
        return _Member(start, end, length, dofs, x, transform, np.zeros(2), E*A/length*pair,
                       np.zeros(2), A, E*A, np.zeros(3))
    G, Iy, Iz, J = (_number(item[key], name+" "+key, positive=True) for key in frame[:4])
    joints = item["joints"]
    if (not isinstance(joints, (list, tuple)) or len(joints) != 2 or
            any(j not in ("rigid", "ball") for j in joints)):
        raise AnalysisError(f"{name} requires two end joints, each rigid or ball")
    if "rigid" not in joints:
        raise AnalysisError("Two spherical releases leave a free twist. Use an axial bar for joint loads")
    fibres = item.get("fibres", {})
    _ids(fibres, "fibres")
    if len(fibres) > 16:
        raise AnalysisError("Choose up to 16 local fibre coordinates")
    fibres = {uid: _vector(fibres[uid], 2, uid+" fibre yz") for uid in sorted(fibres)}
    axes = _axes(x, item["reference_z"], name)
    q = axes @ _vector(item.get("uniform", (0., 0., 0.)), 3, name+" uniform")
    transform = np.kron(np.eye(4), axes)
    k = np.zeros((12, 12))
    for indices_pair, stiffness in (([0, 6], E*A/length), ([3, 9], G*J/length)):
        k[np.ix_(indices_pair, indices_pair)] = stiffness*pair
    shear = None
    if "shear_areas_m2" in item:
        areas = _shear_areas(item["shear_areas_m2"])
        ky, kz = G*areas["y"], G*areas["z"]
        shear = dict(source=areas["source"], area_y_m2=areas["y"], area_z_m2=areas["z"],
                     GAy_N=ky, GAz_N=kz, phi_y=12*E*Iz/(ky*length**2),
                     phi_z=12*E*Iy/(kz*length**2))
    _flexure(k, [1, 5, 7, 11], E*Iz, length, 1, shear and shear["phi_y"])
    _flexure(k, [2, 4, 8, 10], E*Iy, length, -1, shear and shear["phi_z"])
    p = np.zeros(12)
    p[:3] = p[6:9] = q*length/2
    p[3:6] = np.array([0., -q[2], q[1]])*length**2/12
    p[9:] = -p[3:6]
    offset = np.zeros(12)
    for side, (uid, joint) in enumerate(zip((start, end), joints)):
        if joint == "rigid":
            i = indices[uid]
            active[i+3:i+6] = True
        else:
            # Internal rotations at a ball joint carry no nodal couples.
            # Solve k_hh d_h = p_h - k_ha d_a, including the load term.
            h = slice(side*6+3, side*6+6)
            transform[h] = 0.
            transform[h] = np.linalg.solve(k[h, h], -k[h] @ transform)
            offset[h] = np.linalg.solve(k[h, h], p[h])
    return _Member(start, end, length, dofs, axes, transform, offset, k, p,
                   A, E*A, q, G*J, E*Iy, E*Iz, fibres, shear)


def _curve(a, b, ra, rb, q, EI, length, t):
    x, rem = t*length, (1-t)*length
    value = ((1-t)**2*((1+2*t)*a+x*ra) + t*t*((3-2*t)*b-rem*rb)
             + q*x*x*rem*rem/(24*EI))
    slope = (6*t*(1-t)*(b-a)/length + (1-t)*(1-3*t)*ra + t*(3*t-2)*rb
             + q*x*rem*(rem-x)/(12*EI))
    return value, slope


def _shear_curve(a, b, ra, rb, q, EI, length, t, rigidity, phi):
    """Integrate the beam equations with independent section rotations.

    The end displacement mismatch splits into a constant shear mode and
    a cubic bending mode. The uniform-load field has both contributions.
    """
    x, rem = t*length, (1-t)*length
    mismatch = ((b-a)-length*(ra+rb)/2)/(1+phi)
    value = ((1-t)*a + t*b + t*(1-t)*(length*(ra-rb)/2+(2*t-1)*mismatch)
             + q*x*rem*(x*rem/(24*EI)+1/(2*rigidity)))
    rotation = ((1-t)*ra + t*rb + 6*t*(1-t)*mismatch/length
                + q*x*rem*(rem-x)/(12*EI))
    return value, rotation


def _field(e, d, f, t):
    """Signed resultants on the cut with outward normal along local +x."""
    x = t*e.length
    qx, qy, qz = e.load
    axial = -f[0]-qx*x
    u = (1-t)*d[0] + t*d[6] + qx*x*(e.length-x)/(2*e.EA)
    if e.shear:
        v, rz = _shear_curve(d[1], d[7], d[5], d[11], qy, e.EI_z, e.length, t,
                             e.shear["GAy_N"], e.shear["phi_y"])
        w, neg_ry = _shear_curve(d[2], d[8], -d[4], -d[10], qz, e.EI_y, e.length, t,
                                 e.shear["GAz_N"], e.shear["phi_z"])
    else:
        v, rz = _curve(d[1], d[7], d[5], d[11], qy, e.EI_z, e.length, t)
        w, neg_ry = _curve(d[2], d[8], -d[4], -d[10], qz, e.EI_y, e.length, t)
    rx = (1-t)*d[3] + t*d[9]
    my = -f[4]-f[2]*x-qz*x*x/2
    mz = -f[5]+f[1]*x+qy*x*x/2
    return ((u, v, w), (rx, -neg_ry, rz),
            (axial, -f[1]-qy*x, -f[2]-qz*x), (-f[3], my, mz))


def _recover(e, global_d, count):
    d = e.map_local @ global_d + e.offset
    f = e.stiffness @ d - e.equivalent
    points = []
    data = dict(kind="truss" if e.bar else "frame", start=e.start, end=e.end,
                length_m=e.length, stations=points)
    if e.bar:
        axial = float(-f[0])
        data.update(axis_x_global=e.axes.tolist(), local_end_axial_N=f.tolist())
        for i in range(count):
            t = i/(count-1)
            u = (1-t)*global_d[:3]+t*global_d[6:9]
            points.append(dict(x_m=t*e.length, translation_m=u.tolist(), axial_N=axial,
                               axial_Pa=axial/e.area, axial_strain=axial/e.EA))
        return data, axial**2*e.length/(2*e.EA), 0.

    data.update(local_axes_global=e.axes.tolist(), local_line_load_N_m=e.load.tolist(),
                local_end_actions_N_Nm=f.reshape((2, 6)).tolist())
    for i in range(count):
        t = i/(count-1)
        u, rotation, force, moment = _field(e, d, f, t)
        N, (_, my, mz) = force[0], moment
        row = dict(
            x_m=t*e.length, translation_m=(e.axes.T @ u).tolist(),
            rotation_local_rad=list(map(float, rotation)), axial_N=float(N),
            axial_Pa=float(N/e.area), axial_strain=float(N/e.EA),
            force_local_N=list(map(float, force)), moment_local_Nm=list(map(float, moment)),
        )
        if e.shear:
            gy = float(force[1]/e.shear["GAy_N"])
            gz = float(force[2]/e.shear["GAz_N"])
            row.update(shear_strain_local_yz=[gy, gz],
                       slope_local_yz=[float(rotation[2]+gy), float(-rotation[1]+gz)])
        if e.fibres:
            E = e.EA/e.area
            row["normal_stress_Pa"] = {
                uid: float(N/e.area + E*(my*z/e.EI_y - mz*y/e.EI_z))
                for uid, (y, z) in e.fibres.items()
            }
        points.append(row)
    # For uniform loads all integrands below are at most quartic. Three-point
    # Gauss integration includes the fixed-end deformation between the nodes.
    energy, work, shear_energy = 0., 0., 0.
    a = math.sqrt(.6)
    for s, weight in ((-a, 5/9), (0., 8/9), (a, 5/9)):
        u, _, (N, Vy, Vz), (T, My, Mz) = _field(e, d, f, (s+1)/2)
        factor = e.length*weight/4
        energy += factor*(N*N/e.EA + T*T/e.GJ + My*My/e.EI_y + Mz*Mz/e.EI_z)
        if e.shear:
            shear_energy += factor*(Vy*Vy/e.shear["GAy_N"]+Vz*Vz/e.shear["GAz_N"])
        work += factor*(e.load @ u)
    if e.shear:
        energy += shear_energy
        data["shear"] = dict(e.shear, method="Timoshenko", strain_energy_J=float(shear_energy))
    return data, float(energy), float(work)


def _equilibrium(points, indices, members, nodal, reactions, residual, free, load):
    """Use original line resultants, independently of equivalent nodal loads."""
    origin = next(iter(points.values()))
    forces, moments = [], []

    def record(position, applied, couple):
        forces.append(applied)
        moments.extend((couple, np.cross(position-origin, applied)))

    for name, p in points.items():
        i = indices[name]
        record(p, nodal[i:i+3], nodal[i+3:i+6])
        if name in reactions:
            r = reactions[name]
            record(p, r[:3], r[3:])
    for e in members.values():
        if not e.bar:
            record((points[e.start]+points[e.end])/2, (e.axes.T @ e.load)*e.length, (0., 0., 0.))

    def check(terms, offset):
        components = [math.fsum(values) for values in zip(*terms)]
        scale = max(1., math.fsum(math.hypot(*val) for val in terms))
        selection = free[(free % 6)//3 == offset]
        peak = float(np.max(np.abs(residual[selection]), initial=0.))
        ref = max(1., float(np.max(np.abs(load.reshape(-1, 6)[:, 3*offset:3*offset+3]))))
        if max(map(abs, components)) > 1e-7*scale or peak > 1e-7*ref:
            raise AnalysisError("The spatial solution failed equilibrium")
        return components, peak

    f, r_f = check(forces, 0)
    m, r_m = check(moments, 1)
    return dict(origin_m=origin.tolist(), sum_force_N=f, sum_moment_Nm=m,
                free_force_residual_N=r_f, free_moment_residual_Nm=r_m)


def _assembly(nodes, members, supports, loads, stations, boundary):
    """Assemble before support elimination. Also used for footing condensation."""
    for key, rows in (("nodes", nodes), ("members", members), ("loads", loads), ("supports", supports)):
        _ids(rows, key)
    if not 2 <= len(nodes) <= 160 or not 1 <= len(members) <= 384:
        raise AnalysisError("Supply 2 to 160 nodes and 1 to 384 members")
    if not supports or (supports.keys() | loads.keys()) - nodes.keys():
        raise AnalysisError("Specify supports and apply all actions to known nodes")
    if type(stations) is not int or not 2 <= stations <= 101:
        raise AnalysisError("Choose 2 to 101 stations per spatial member")
    points = {uid: np.array(_vector(nodes[uid], 3, uid+" coordinates")) for uid in sorted(nodes)}
    indices = {uid: i*6 for i, uid in enumerate(points)}
    active = np.array([True, True, True, False, False, False]*len(points))
    beams = {uid: _prepare(uid, members[uid], points, indices, active) for uid in sorted(members)}
    if set(points) != {node for e in beams.values() for node in (e.start, e.end)}:
        raise AnalysisError("The spatial model has an unconnected node")
    if stations*sum(len(e.fibres or {}) for e in beams.values()) > 100000:
        raise AnalysisError("Reduce the spatial model to 100000 fibre samples or fewer")
    n = len(active)
    fixed = np.zeros(n, dtype=bool)
    nodal = np.zeros(n)
    for uid, i in indices.items():
        if uid in supports:
            fixed[i:i+6] = _vector(supports[uid], 6, uid+" restraint", flags=True)
        if uid in loads:
            nodal[i:i+6] = _vector(loads[uid], 6, uid+" nodal load")
        if not active[i+3] and (any(nodal[i+3:i+6]) or any(fixed[i+3:i+6])):
            raise AnalysisError(f"{uid} has no rotational connection for restraint or moment")
    if not np.any(fixed) and boundary is None:
        raise AnalysisError("Specify restrained spatial degrees of freedom")

    stiffness = np.zeros((n, n))
    load = nodal.copy()
    for e in beams.values():
        t = e.map_local
        stiffness[np.ix_(e.dofs, e.dofs)] += t.T @ e.stiffness @ t
        load[e.dofs] += t.T @ (e.equivalent - e.stiffness @ e.offset)

    free = np.flatnonzero(active & ~fixed)
    return points, indices, beams, nodal, stiffness, load, active, fixed, free


@numerical
def space_frame(nodes, members, supports, loads, stations=9, *, boundary=None):
    """Small-displacement static elastic spatial analysis in global XYZ.

    Each load gives [Fx,Fy,Fz,Mx,My,Mz] in N and Nm. Supports are six flags
    in matching order. Uniform loads are global force per metre of length.
    A frame requires explicit rigid or ball joints and an xz reference plane.
    A truss has axial stiffness only and accepts nodal loads only.
    """
    points, indices, beams, nodal, stiffness, load, active, fixed, free = _assembly(
        nodes, members, supports, loads, stations, boundary)
    response = static_solution(stiffness, load, active, fixed, indices, supports, 6, boundary)
    u = response.u
    equilibrium = _equilibrium(points, indices, beams, nodal, response.reactions, response.residual, free, load)
    energy, work = [], [float(nodal @ u)/2]
    results = {}
    for uid, e in beams.items():
        record, strain, external = _recover(e, u[e.dofs], stations)
        energy.append(strain)
        work.append(external)
        results[uid] = record
    balance = energy_check(response, energy, work)
    flexible = [m["shear"]["strain_energy_J"] for m in results.values() if "shear" in m]
    scope = ("Small-displacement spatial frames with principal-axis bending, axial extension and "
             "Saint-Venant torsion. Axial bars have no moment stiffness. ")
    if flexible:
        scope += ("Timoshenko shear deformation applies to members with explicit effective areas. "
                  "Other frame members use Euler-Bernoulli bending. No local shear stress recovery, "
                  "warping, offset, second-order or strength assessment.")
    else:
        scope += "No shear flexibility, warping, offset, second-order or strength assessment."
    return dict(
        solver="NumPy "+np.__version__+" / LAPACK", review_required=True, issue_allowed=False,
        scaled_condition_number=response.condition, equilibrium=equilibrium, **balance,
        displacements=response.displacements, reactions=response.reactions, members=results,
        scope=scope, **({"shear_strain_energy_J": math.fsum(flexible)} if flexible else {}),
    )
