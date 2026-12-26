"""Common SI coordinate and topology checks for spatial member file adapters."""
from math import dist,hypot,isfinite
from ._exchange_geometry import cross,dot


def y_up(p):
    """A proper rotation. Moment and force signs follow the same rule."""
    x,y,z = p
    return [x,z,-y]


def z_up(p):
    x,y,z = p
    return [x,-z,y]


def reorder(flags):
    return [flags[k] for k in (0,2,1,3,5,4)]


def direction(nodes,member,y_point):
    """Recover local Z from the reference point on the positive Y side."""
    a,b = nodes[member["start"]],nodes[member["end"]]
    along = [q-p for p,q in zip(a,b)]
    ref = [q-p for p,q in zip(a,y_point)]
    length,span = hypot(*along),hypot(*ref)
    if not 1e-9<=length<1e9 or not 1e-9<=span<1e9:
        raise ValueError("Degenerate spatial axis or direction point")
    x,y = [v/length for v in along],[v/span for v in ref]
    z = cross(x,y)
    norm = hypot(*z)
    if norm<1e-8 or not isfinite(norm):
        raise ValueError("Spatial orientation point lies on the member axis")
    return [v/norm for v in z]


def y_point(model,member):
    a,b = (model["nodes"][member[k]] for k in ("start","end"))
    x = [(q-p)/dist(a,b) for p,q in zip(a,b)]
    y = cross(member["reference_z"],x)
    if abs(dot(y,y)-1)>1e-9:
        raise ValueError("Expected unit principal axes on a frame member")
    return [p+d for p,d in zip(a,y)]


def shear_values(member,absent=0.):
    """Areas refer to shear force directions. The local axes remain distinct."""
    row = member.get("shear_areas_m2")
    return (row["y"],row["z"]) if row else (absent,absent)


def read_shear(member,y,z,source):
    """Zero in both CSI fields means no transverse shear deformation."""
    if y==z==0:
        return
    if y<=0 or z<=0 or not isfinite(y) or not isfinite(z):
        raise ValueError("Supply both positive effective shear areas or neither")
    member["shear_areas_m2"] = dict(y=y,z=z,source=source)


def shear_mode(members):
    """STAAD sets shear treatment for the entire input. Never infer one frame's missing areas."""
    kind = {"shear_areas_m2" in m for m in members.values() if m["kind"]=="frame"}
    if len(kind)>1:
        raise ValueError("The transfer requires both effective shear areas on every frame member")
    return True in kind


def check_spatial(nodes,members,supports,loads):
    """Validate input for a later, explicit solve. Do not solve an incoming file."""
    if not 2<=len(nodes)<=160 or not 1<=len(members)<=384:
        raise ValueError("Expected 2 to 160 nodes and 1 to 384 members")
    if not supports or (supports.keys()|loads.keys())-nodes.keys():
        raise ValueError("Unresolved spatial supports or loads")
    if any(not any(row) for row in supports.values()):
        raise ValueError("Expected each spatial restraint to constrain at least one axis")
    shear_mode(members)
    active,connected = set(),set()
    for item in members.values():
        a,b = item["start"],item["end"]
        if a not in nodes or b not in nodes or not 1e-9<=dist(nodes[a],nodes[b])<1e9:
            raise ValueError("Invalid spatial member endpoints")
        connected.update((a,b))
        if item["kind"]=="frame":
            if "rigid" not in item["joints"]:
                raise ValueError("A frame member needs at least one torsion connection")
            active.update(uid for uid,joint in zip((a,b),item["joints"]) if joint=="rigid")
            ratio = item["elastic_modulus"]/(2*item["shear_modulus"])-1
            if not .01-1e-12<=ratio<=.499+1e-12:
                raise ValueError("E and G imply an unsupported isotropic Poisson ratio")
        elif "shear_areas_m2" in item:
            raise ValueError("An axial bar has no transverse shear properties")
    if connected!=nodes.keys():
        raise ValueError("Unconnected spatial joint")
    for rows in (supports,loads):
        if any(key not in active and any(row[3:]) for key,row in rows.items()):
            raise ValueError("Restraint or moment at a node without rotational stiffness")
    return dict(nodes=nodes,members=members,supports=supports,loads=loads)
