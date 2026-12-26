"""Static effective-stress screens. No compliance or structural capacity check."""
from math import cos, fsum, radians, sin, tan

from .civil_geometry import mapping, number, positive, require


def rankine(spec):
    """Active thrust per metre on a yielding, smooth vertical wall.

    Level cohesionless ground, groundwater on the back side only and a
    uniform surface surcharge. Integrate the effective pressure diagram
    and the hydrostatic pressure diagram separately.
    """
    mapping(spec,"retaining","id height_m friction_deg unit_weight_kN_m3 surcharge_kPa water_height_m "
            "saturated_unit_weight_kN_m3 water_unit_weight_kN_m3")
    h = positive(spec.get("height_m"),"height_m",500)
    angle = radians(number(spec.get("friction_deg"),"friction_deg",0,89))
    weight = positive(spec.get("unit_weight_kN_m3"),"unit_weight_kN_m3",100)
    surcharge = number(spec.get("surcharge_kPa"),"surcharge_kPa",0)
    water = number(spec.get("water_height_m"),"water_height_m",0,h)
    dry = h-water
    if water:
        gamma_w = positive(spec.get("water_unit_weight_kN_m3"),"water_unit_weight_kN_m3",100)
        sat = positive(spec.get("saturated_unit_weight_kN_m3"),"saturated_unit_weight_kN_m3",100)
        submerged = sat-gamma_w
        require(submerged>0, "Submerged unit weight must be positive")
    else:
        require(not {"saturated_unit_weight_kN_m3","water_unit_weight_kN_m3"} & spec.keys(),
                "Remove unused water and saturated unit weights for a dry model")
        gamma_w = submerged = 0.
    ka = (1-sin(angle))/(1+sin(angle))
    def load(name,force,lever):
        return dict(component=name,force_kN_m=force,above_base_m=lever,moment_kNm_m=force*lever)
    parts = [load("above water table",.5*ka*weight*dry**2,water+dry/3),
             load("uniform surcharge",ka*surcharge*h,h/2)]
    if water:
        parts += [load("effective overburden below water table",ka*weight*dry*water,water/2),
                  load("submerged soil",ka*submerged*water**2/2,water/3),
                  load("hydrostatic",gamma_w*water**2/2,water/3)]
    total = fsum(p["force_kN_m"] for p in parts)
    moment = fsum(p["moment_kNm_m"] for p in parts)
    return dict(active_coefficient=ka,components=parts,total_horizontal_kN_m=total,
                overturning_kNm_m=moment,resultant_above_base_m=moment/total,
                pressure_at_base_kPa=ka*(weight*dry+submerged*water+surcharge)+gamma_w*water,
                assumptions=["Yielding smooth vertical wall. Level cohesionless backfill.",
                             "Uniform surcharge, static water on retained side only.",
                             "No seismic, restraint, drainage failure or capacity assessment."],
                review_required=True,issue_allowed=False)


def infinite_slope(spec):
    """Infinite homogeneous slope with a slip plane parallel to the surface."""
    mapping(spec,"slope","id slope_deg friction_deg cohesion_kPa unit_weight_kN_m3 vertical_depth_m "
            "pore_pressure_kPa")
    beta = radians(number(spec.get("slope_deg"),"slope_deg",.001,89))
    phi = radians(number(spec.get("friction_deg"),"friction_deg",0,89))
    c = number(spec.get("cohesion_kPa"),"cohesion_kPa",0)
    g = positive(spec.get("unit_weight_kN_m3"),"unit_weight_kN_m3",100)
    z = positive(spec.get("vertical_depth_m"),"vertical_depth_m",1000)
    u = number(spec.get("pore_pressure_kPa"),"pore_pressure_kPa",0)
    normal = g*z*cos(beta)**2
    effective = normal-u
    require(effective>0,"Nonpositive effective normal stress. Review pore pressure and uplift")
    drive = g*z*cos(beta)*sin(beta)
    strength = c+effective*tan(phi)
    return dict(normal_kPa=normal,effective_normal_kPa=effective,driving_shear_kPa=drive,
                resistance_kPa=strength,factor_of_safety=strength/drive,
                assumptions=["Uniform, static infinite slope with a parallel slip plane.",
                             "Supplied pore pressure at slip depth. No transient seepage.",
                             "No search for a critical slip surface, finite failure or seismic loading."],
                review_required=True,issue_allowed=False)
