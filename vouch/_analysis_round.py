"""Continuous elastic bending stress search for circular hollow members."""
from __future__ import annotations

import math

from .analysis import AnalysisError
from ._analysis_capacity import _segment
from ._analysis_extrema import hull_maximum
from ._analysis_sections import _limit


def circle_parts(element):
    from .exchange import section_circle_data

    section = section_circle_data(element)
    if element["section_profile"].get("unconfirmed"):
        raise AnalysisError("Confirm the circular profile dimensions before analysis")
    outer = dict(shape="circle",centre_yz_m=[0.,0.],material=element["material"],
                 diameter_m=section["outer_diameter_m"])
    core = dict(outer,material=None,host="outer",diameter_m=section["inner_diameter_m"])
    return section,dict(outer=outer,core=core)


def _surface(value,sign):
    """The limiting point on the circumference at a given cut."""
    axial,y,z = value
    radius = math.hypot(y,z)
    point = (sign*y/radius,sign*z/radius) if radius else (1.,0.)
    return axial+sign*radius,point


def _search(coefficients,sign):
    """Bound the maximum of sign*N/A + hypot(y,z) over the entire span.

    A quadratic vector curve lies in the convex hull of its three Bernstein
    control points. The objective is convex in those vector coordinates, so
    the largest control value is an upper bound even for turning moment axes.
    """
    def objective(vector):
        return sign*vector[0]+math.hypot(*vector[1:])
    def at(t):
        return tuple(a+t*(b+t*c) for a,b,c in coefficients)
    a,c = at(0.),at(1.)
    b = tuple(start+slope/2 for start,slope,_ in coefficients)
    scale = max(math.hypot(*point) for point in (a,b,c))
    tolerance = max(1e-9,1e-12*scale)
    where,best,upper,count = hull_maximum((a,b,c),objective,tolerance)
    # Refine the span coordinate by holding the current critical fibre
    # fixed. Its stress is quadratic, so its stationary point is explicit.
    for _ in range(10):
        _,direction = _surface(at(where),sign)
        _,slope,quadratic = [math.fsum(v*f for v,f in zip(values,(1.,*direction)))
                             for values in zip(*coefficients)]
        if sign*quadratic>=0:
            break
        target = -slope/(2*quadratic)
        if not 0.<target<1. or abs(target-where)<1e-14:
            break
        trial = objective(at(target))
        if trial<best-1e-14*scale:
            break
        where,best = target,trial
    return where,max(0.,upper-best),count


def _coefficients(segment,section,radius):
    terms = segment.coefficients
    return (tuple(v/section["section_area"] for v in terms["axial_N"]),
            tuple(-v*radius/section["inertia_z"] for v in terms["moment_z_Nm"]),
            tuple(v*radius/section["inertia_y"] for v in terms["moment_y_Nm"]))


def circular_midpoints(uid,row,basis):
    """Display the signed larger magnitude at each plotted interval centre."""
    segment = _segment(uid,row,basis["nodes"])
    profile = basis["profiles"][uid]["annulus"]
    coeff = _coefficients(segment,basis["members"][uid],profile["outer_diameter_m"]/2)
    points = []
    for p,q in zip(row["stations"],row["stations"][1:]):
        t = (p["x_m"]+q["x_m"])/(2*segment.length)
        vector = tuple(a+t*(b+t*c) for a,b,c in coeff)
        points.append(max((_surface(vector,s)[0] for s in (-1,1)),key=abs))
    return points


def circular_envelope(uid,row,basis,material):
    """Recover both signs over all azimuths and every longitudinal position."""
    segment = _segment(uid,row,basis["nodes"])
    section = basis["members"][uid]
    radius = basis["profiles"][uid]["annulus"]["outer_diameter_m"]/2
    coeff = _coefficients(segment,section,radius)
    extremes = []
    for sign in (-1,1):
        t,gap,count = _search(coeff,sign)
        vector = tuple(a+t*(b+t*c) for a,b,c in coeff)
        stress,(u,v) = _surface(vector,sign)
        extremes.append(dict(fibre="outer-circle",principal_yz_m=[radius*u,radius*v],
                             angle_from_local_y_deg=math.degrees(math.atan2(v,u)),
                             x_m=t*segment.length,normal_Pa=stress,declared_ratio=_limit(stress,material),
                             search_gap_Pa=gap,intervals=count))
    peak = max(extremes,key=lambda x:abs(x["normal_Pa"]))
    ratio = max(extremes,key=lambda x:x["declared_ratio"]) if "limits" in material else None
    J = section["torsion_constant"]
    torque = segment.coefficients["torsion_Nm"][0]
    twist = torque*segment.length/(material["shear_modulus"]*J)
    stations = row["stations"]
    if not math.isclose(twist,stations[-1]["rotation_local_rad"][0]-stations[0]["rotation_local_rad"][0],
                        rel_tol=1e-7,abs_tol=1e-11):
        raise AnalysisError("The annular member twist does not reproduce the applied torque")
    for point in stations:
        t = point["x_m"]/segment.length
        vector = tuple(a+t*(b+t*c) for a,b,c in coeff)
        point["circle_min_normal_Pa"] = _surface(vector,-1)[0]
        point["circle_max_normal_Pa"] = _surface(vector,1)[0]
        point["outer_torsion_shear_Pa"] = point["moment_local_Nm"][0]*radius/J
    return dict(minimum=extremes[0],maximum=extremes[1],absolute_peak=peak,governing_declared_limit=ratio,
                twist_rad=twist,outer_torsion_shear_Pa=torque*radius/J)
