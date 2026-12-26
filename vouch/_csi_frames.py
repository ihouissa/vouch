"""CSI general steel sections and member axis conventions for E2K and S2K."""
from math import atan2,cos,degrees,hypot,isclose,radians,sin
from ._exchange_geometry import cross,dot,number

_BOUNDS = {"width_m","depth_m","density_kg_m3","thermal_expansion_per_C"}


def _require(condition,label,why):
    if not condition:
        raise ValueError(f"Unsupported {label} {why}")


def _values(data,label):
    if data.keys()!=_BOUNDS|{"material"} or data["material"]!="Steel":
        raise ValueError(f"{label} requires Steel, section width and depth, density and thermal expansion")
    values = {key:number(data[key]) for key in sorted(_BOUNDS)}
    if min(values[k] for k in ("width_m","depth_m","density_kg_m3"))<=0:
        raise ValueError(f"Non-positive {label} envelope or density")
    return dict(values,material="Steel")


def check_section(section,values,label):
    width,depth = values["width_m"],values["depth_m"]
    a = section["section_area"]
    if not 1e-6<=min(width,depth)<=max(width,depth)<=1e3:
        raise ValueError(f"Spatial {label} section dimensions must lie within 1e-6 to 1000 metres")
    if (a>width*depth*(1+1e-12) or section["inertia_y"]>a*(width/2)**2*(1+1e-12)
            or section["inertia_z"]>a*(depth/2)**2*(1+1e-12)):
        raise ValueError(f"{label} area or inertia exceeds the supplied section envelope")


def csi_assignments(groups,model,index,label):
    """Require documented section extents, steel and physical density for every source member."""
    if not isinstance(groups,list) or not 1<=len(groups)<=384:
        raise ValueError(f"Supply {label} property groups for all parent members")
    parents = {v["parent"] for v in index["members"].values()}
    mapped = {}
    for group in groups:
        if (not isinstance(group,dict) or not isinstance(group.get("members"),list)
                or not 1<=len(group["members"])<=384):
            raise ValueError(f"Expected a list of {label} parent members")
        props = _values({k:v for k,v in group.items() if k!="members"},label)
        for key in group["members"]:
            if not isinstance(key,str) or key not in parents or key in mapped:
                raise ValueError(f"Unknown or repeated {label} parent member")
            density = index.get("physical_density_kg_m3",{}).get(key)
            if density is not None and not isclose(props["density_kg_m3"],density,rel_tol=1e-12):
                raise ValueError(f"{label} steel density disagrees with the source profile")
            mapped[key] = props
    if parents!=mapped.keys():
        raise ValueError(f"Unassigned {label} parent member")
    assigned = {k:mapped[v["parent"]] for k,v in index["members"].items()}
    for k,m in model["members"].items():
        _require(m["kind"]=="frame" and list(m["joints"])==["rigid","rigid"],label,"truss or end release")
        check_section(m,assigned[k],label)
    return assigned


def _unit(vector,label):
    n = hypot(*vector)
    _require(n>=1e-9,label,"local reference direction")
    return [q/n for q in vector]


def csi_axes(p,q,label):
    """CSI local 1 along the object. Local 2 is up, or global X for a vertical column."""
    x = _unit([b-a for a,b in zip(p,q)],label)
    if p[:2]==q[:2]:
        return "COLUMN",(x,[1.,0.,0.],[0.,x[2],0.])
    _require(hypot(*x[:2])>=1e-3,label,"near-vertical member with ambiguous secondary axes")
    z = _unit(cross(x,[0.,0.,1.]),label)
    return ("BEAM" if p[2]==q[2] else "BRACE"),(x,cross(z,x),z)


def csi_angle(x,z,ref,label):
    """Signed angle about the member direction in degrees, from default to supplied local 3."""
    _require(abs(hypot(*ref)-1)<1e-10 and abs(dot(x,ref))<1e-10,label,"nonorthogonal principal axes")
    return degrees(atan2(dot(x,cross(z,ref)),dot(z,ref)))


def csi_reference(y,z,theta,label):
    _require(abs(theta)<=180.,label,"axis angle")
    t = radians(theta)
    return [cos(t)*v-sin(t)*u for u,v in zip(y,z)]
