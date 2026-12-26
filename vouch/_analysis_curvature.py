"""Plane-section stress integration with supplied monotone uniaxial laws.

For curvature k along (ky,kz), the strain is e + k*p. Relative to the
reference centre, p = ky*z-kz*y. We integrate each linear stress segment
over the exact strip of each rectangle or disk that it intersects.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from .analysis import AnalysisError, _ids, _number, _vector
from ._analysis_loads import _keys, _label
from ._analysis_modes import numerical
from ._analysis_sections import _properties


def _laws(materials, laws):
    _ids(laws, "stress-strain laws")
    if laws.keys() != materials.keys():
        raise AnalysisError("Give one stress-strain law per material")
    output = {}
    for uid, row in sorted(laws.items()):
        _keys(row, ("source", "strain_stress_Pa"))
        _label(row["source"], uid+" law source")
        data = row["strain_stress_Pa"]
        if not isinstance(data, list) or not 3 <= len(data) <= 33:
            raise AnalysisError(f"{uid} needs 3 to 33 strain and stress pairs")
        points = [_vector(r, 2, uid+" strain and stress") for r in data]
        if (not points[0][0] < 0. < points[-1][0] or (0., 0.) not in points or
                any(a >= b or f > g for (a, f), (b, g) in zip(points, points[1:]))):
            raise AnalysisError(f"{uid} needs increasing strain, nondecreasing stress and an explicit origin")
        slopes = [(g-f)/(b-a) for (a, f), (b, g) in zip(points, points[1:])]
        i = points.index((0., 0.))
        tangent = slopes[i-1:i+1]
        E = materials[uid]["elastic_modulus"]
        if max(tangent) == 0. or any(d and not math.isclose(E, d, rel_tol=1e-8) for d in tangent):
            raise AnalysisError(f"{uid} must have its stated modulus or zero on either side of the origin")
        output[uid] = [(a, b, f, d) for (a, f), (b, _), d in zip(points, points[1:], slopes)]
    return output


def _clip(points, position, forward):
    """Clip the convex section by a line of constant strain."""
    clipped = []
    for (x0, y0), (x1, y1) in zip(points[-1:]+points[:-1], points):
        old = x0 >= position if forward else x0 <= position
        new = x1 >= position if forward else x1 <= position
        if old != new:
            clipped.append((position, y0+(position-x0)/(x1-x0)*(y1-y0)))
        if new:
            clipped.append((x1, y1))
    return clipped


def _polygon(vertices, a, b):
    """Area, first p and h moments, second p moment and product moment."""
    points = _clip(_clip(vertices, a, True), b, False)
    terms = []
    for (x, y), (u, v) in zip(points, points[1:]+points[:1]):
        jac = x*v-y*u
        terms.append((jac/2, jac*(x+u)/6, jac*(y+v)/6, jac*(x*x+x*u+u*u)/12,
                      jac*(2*(x*y+u*v)+x*v+y*u)/24))
    if not terms:
        return (0.,)*5
    return tuple(math.fsum(t) for t in zip(*terms))


def _difference(a):
    """a-sin(a) for small positive arc intervals."""
    if a >= .01:
        return a-math.sin(a)
    return a**3*(1/6-a*a*(1/120-a*a/5040))


def _disk(radius, a, b):
    lower, upper = math.asin(a/radius), math.asin(b/radius)
    mid, delta = (lower+upper)/2, upper-lower
    c, d = math.cos(lower), math.cos(upper)
    area = radius**2*(_difference(delta)+2*math.cos(mid)**2*math.sin(delta))
    first = (4/3)*radius**3*math.sin(mid)*math.sin(delta/2)*(c*c+c*d+d*d)
    second = radius**4*(_difference(2*delta)/2+math.sin(2*mid)**2*math.sin(2*delta))/4
    return area, first, 0., second, 0.


@dataclass
class _Patch:
    uid: str
    material: str
    sign: int
    y: float
    z: float
    position: float
    half: float
    polygon: list
    full: tuple
    law: list

    def integrate(self, strain, k):
        """Integrate normal stress and the tangent of [N,M] against [e,k]."""
        centre = strain+k*self.position
        force, first, other, c00, c01, c11, areas = [[] for _ in range(7)]
        uniform_knot = False
        for a, b, stress, slope in self.law:
            if k == 0.:
                if not a <= centre <= b:
                    continue
                area, p, h, pp, ph = self.full
                if centre in (a, b):
                    sides = [m for lo, hi, _, m in self.law if centre in (lo, hi)]
                    uniform_knot = len(sides) != 2 or not math.isclose(sides[0], sides[-1])
            else:
                lo = max(-self.half, (a-centre)/k)
                hi = min(self.half, (b-centre)/k)
                if lo >= hi:
                    continue
                if lo == -self.half and hi == self.half:
                    area, p, h, pp, ph = self.full
                elif self.polygon:
                    area, p, h, pp, ph = _polygon(self.polygon, lo, hi)
                else:
                    area, p, h, pp, ph = _disk(self.half, lo, hi)
            value = stress+slope*(centre-a)
            gradient = slope*k
            areas.append(area)
            force.append(value*area+gradient*p)
            first.append(value*p+gradient*pp)
            other.append(value*h+gradient*ph)
            c00.append(slope*area)
            c01.append(slope*(p+self.position*area))
            c11.append(slope*(pp+2*self.position*p+self.position**2*area))
            if k == 0.:
                break
        if not math.isclose(math.fsum(areas), self.full[0], rel_tol=1e-8):
            raise AnalysisError("Material stress strips did not recover the supplied part area")
        return (*[self.sign*math.fsum(row) for row in (force, first, other, c00, c01, c11)], uniform_knot)


def _patches(shapes, laws, origin, direction):
    ky, kz = direction
    # Rotate local (y,z) into (p,h) with a positive determinant.
    uy, uz, vy, vz = -kz, ky, -ky, -kz
    regions = []
    for name, item in shapes.items():
        y, z = item["y"]-origin[0], item["z"]-origin[1]
        a, b = item["hy"], item["hz"]
        vertices = []
        half = a
        if not item["circle"]:
            vertices = [(uy*i+uz*j, vy*i+vz*j) for i, j in ((-a,-b), (a,-b), (a,b), (-a,b))]
            half = abs(uy)*a+abs(uz)*b
        full = (item["area"], 0., 0., uy**2*item["Izz"]+uz**2*item["Iyy"],
                uy*vy*item["Izz"]+uz*vz*item["Iyy"])
        pieces = []
        if item["material"] is not None:
            pieces.append((1, item["material"]))
        if item["host"] is not None:
            pieces.append((-1, shapes[item["host"]]["material"]))
        for sign, mat in pieces:
            regions.append(_Patch(name, mat, sign, y, z, uy*y+uz*z, half, vertices, full, laws[mat]))
    return regions


def _stress(law, strain):
    for a, b, f, slope in law:
        if strain <= b:
            return f+slope*(strain-a)
    a, _, f, slope = law[-1]
    return f+slope*(strain-a)


def _sum(section, direction, e, k, details=False):
    ky, kz = direction
    terms, materials, parts = [], {}, {}
    nonsmooth = False
    for patch in section:
        N, P, H, c00, c01, c11, corner = patch.integrate(e, k)
        nonsmooth |= corner
        My = N*patch.z+ky*P-kz*H
        Mz = -N*patch.y+kz*P+ky*H
        terms.append((N, My, Mz, c00, c01, c11))
        if details:
            materials.setdefault(patch.material, []).append((N, My, Mz))
            if patch.sign > 0:
                low = e+k*(patch.position-patch.half)
                high = e+k*(patch.position+patch.half)
                parts[patch.uid] = dict(material=patch.material, min_strain=low, max_strain=high,
                                        min_Pa=_stress(patch.law, low), max_Pa=_stress(patch.law, high))
    N, My, Mz, c00, c01, c11 = (math.fsum(col) for col in zip(*terms))
    values = dict(axial_N=N, moment_y_Nm=My, moment_z_Nm=Mz,
                  moment_parallel_Nm=ky*My+kz*Mz, moment_perpendicular_Nm=-kz*My+ky*Mz)
    if details:
        totals = {key: dict(zip(("axial_N", "moment_y_Nm", "moment_z_Nm"),
                                (math.fsum(col) for col in zip(*rows)), strict=True))
                  for key, rows in materials.items()}
        tangent = c11-c01*c01/c00 if c00 > 0 and not nonsmooth else None
        if tangent is not None and tangent < -1e-10*abs(c11):
            raise AnalysisError("Section tangent lost monotonicity")
        values.update(parts=parts, material_resultants=totals, tangent_EI_Nm2=tangent,
                      zero_strain_coordinate_m=-e/k if k else None)
    return values, c00


def _strain_range(bounds, k):
    low = max((a+b*k, uid) for uid, a, b in bounds[0])
    high = min((a+b*k, uid) for uid, a, b in bounds[1])
    if low[0] > high[0]:
        if low[0]-high[0] > bounds[3]:
            raise AnalysisError("Strain limits have no common interval")
        common = (low[0]+high[0])/2
        low, high = (common, low[1]), (common, high[1])
    return low, high


def _domain(section):
    # Part limits imply a pair of linear constraints on the centre strain.
    # First intersection of a lower and an upper bound gives the largest k.
    lo = [(p.uid, p.law[0][0], p.half-p.position) for p in section if p.sign > 0]
    hi = [(p.uid, p.law[-1][1], -p.half-p.position) for p in section if p.sign > 0]
    maximum = min((u-l)/(a-b) for _, l, a in lo for _, u, b in hi if a > b)
    tolerance = 1e-12*max(abs(v) for _, v, _ in lo+hi)
    return lo, hi, maximum, tolerance


def _boundary(section, direction, domain, steps):
    # These curves are strain-domain boundary samples, not a capacity check.
    rows = []
    for i in range(steps+1):
        k = domain[2]*i/steps
        low, high = _strain_range(domain, k)
        row = dict(curvature_per_m=k)
        for label, (e, uid) in (("lower", low), ("upper", high)):
            state, _ = _sum(section, direction, e, k)
            row[label] = dict(state, strain_at_elastic_centre=e, limiting_part=uid)
        rows.append(row)
    return rows


def _solve(section, direction, domain, target, k):
    row = dict(curvature_per_m=k, status="blocked")
    if k > domain[2]:
        return dict(row, reason="The curvature lies beyond the supplied strain ranges")
    (left, _), (right, _) = _strain_range(domain, k)

    def evaluate(e):
        state, derivative = _sum(section, direction, e, k)
        return state["axial_N"]-target, derivative

    low = evaluate(left)[0]+target
    high = evaluate(right)[0]+target
    tolerance = max(1e-7, 1e-10*abs(target))
    row.update(strain_interval=[left, right], axial_interval_N=[low, high], force_tolerance_N=tolerance)
    if low > high+tolerance:
        raise AnalysisError("Section axial response lost monotonicity")
    if target < low-tolerance or target > high+tolerance:
        return dict(row, reason="No axial equilibrium in the supplied strain interval")
    a, b = left, right
    e = min(max(0., a), b)
    for count in range(1, 81):
        residual, derivative = evaluate(e)
        if abs(residual) <= tolerance:
            # A flat stress plateau can admit many separate values of strain.
            # Reject ill-resolved answers if a distinct trial at the chosen
            # resolution also satisfies axial equilibrium.
            delta = max(1e-13, (right-left)*1e-7)
            for trial in (e-delta, e+delta):
                if left <= trial <= right and abs(evaluate(trial)[0]) <= tolerance:
                    return dict(row, reason="Axial strain is not unique at the numerical resolution",
                                strain_resolution=delta)
            state, _ = _sum(section, direction, e, k, True)
            row.update(state, status="calculated", strain_at_elastic_centre=e,
                       force_residual_N=residual, iterations=count, strain_resolution=delta)
            return row
        if residual > 0:
            b = e
        else:
            a = e
        trial = e-residual/derivative if derivative > 0. else a
        e = trial if a < trial < b and count % 4 else (a+b)/2
    return dict(row, reason="Axial equilibrium did not converge within 80 iterations")


@numerical
def moment_curvature(materials, parts, laws, direction_yz, axial_N, curvatures_per_m, boundary_steps):
    """Independent monotone stress states for one imposed curvature direction.

    Axial tension is positive. The centroid used for moments is the elastic
    centroid from the declared initial moduli. Both moment components remain
    visible even for unsymmetric geometry and material response.
    """
    shapes, props = _properties(materials, parts)
    data = _laws(materials, laws)
    axial = _number(axial_N, "axial_N")
    vector = _vector(direction_yz, 2, "curvature direction")
    size = math.hypot(*vector)
    if not size:
        raise AnalysisError("Choose a nonzero curvature direction")
    direction = [v/size for v in vector]
    if not isinstance(curvatures_per_m, list) or not 2 <= len(curvatures_per_m) <= 129:
        raise AnalysisError("Give a list of 2 to 129 curvatures")
    samples = [_number(k, "curvature magnitude per metre") for k in curvatures_per_m]
    if samples[0] != 0. or any(b <= a for a, b in zip(samples, samples[1:])):
        raise AnalysisError("Begin at zero and increase curvature strictly. Change direction to reverse it")
    if type(boundary_steps) is not int or not 2 <= boundary_steps <= 96:
        raise AnalysisError("Choose 2 to 96 intervals for the strain-domain boundary")
    section = _patches(shapes, data, props["elastic_centroid_yz_m"], direction)
    if (len(samples)*len(shapes) > 16000 or
            (len(samples)+boundary_steps)*sum(len(p.law) for p in section) > 130000):
        raise AnalysisError("Reduce the part, material branch or sample count")
    domain = _domain(section)
    states = [_solve(section, direction, domain, axial, k) for k in samples]
    initial = states[0].get("moment_parallel_Nm")
    blocked = []
    for i, row in enumerate(states, 1):
        if row["status"] == "blocked":
            blocked.append(i)
        else:
            k = row["curvature_per_m"]
            row["secant_EI_Nm2"] = ((row["moment_parallel_Nm"]-initial)/k
                                    if initial is not None and k else None)
    warnings = []
    if any("limits" in record for record in materials.values()):
        warnings.append("Separate elastic limits are not evaluated in this study.")
    if blocked:
        warnings.append("Unresolved samples have no section response. Inspect each reason.")
    return dict(
        properties=props, direction_yz=direction, axial_N=axial, samples=states, blocked_samples=blocked,
        status="blocked" if len(blocked) == len(states) else "partial" if blocked else "calculated",
        max_kinematic_curvature_per_m=domain[2], strain_boundary=_boundary(section, direction, domain, boundary_steps),
        review_required=True, issue_allowed=False, warnings=warnings,
        scope="Independent strain-compatible sections on supplied monotone stress-strain curves. "
              "Perfect bond. Curvature direction is prescribed. Perpendicular moment can be nonzero. "
              "The sampled strain boundary gives no design resistance. No unloading history, "
              "softening, shear, slip, instability, time effects, safety factors or code check.",
    )
