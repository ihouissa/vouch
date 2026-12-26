"""Physical sharp and annular profiles with explicit analytical topology."""
from __future__ import annotations

import math

from .analysis import AnalysisError, _ids, _number, np
from ._analysis_capacity import _segment
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical
from ._analysis_round import circle_parts, circular_envelope
from ._analysis_sections import _limit, _properties
from ._analysis_spatial import space_frame, _shear_areas
from ._exchange_geometry import solid


def _principal(properties):
    """Rotate locally about x by at most 45 degrees to diagonalise bending."""
    I = properties["I_m4"]
    yy, zz, yz = I["yy"], I["zz"], I["yz"]
    theta = math.atan2(-2*yz, yy-zz)/2
    if theta > math.pi/4:
        theta -= math.pi/2
    if theta < -math.pi/4:
        theta += math.pi/2
    c, s = math.cos(theta), math.sin(theta)
    iy = c*c*yy+s*s*zz-2*s*c*yz
    iz = s*s*yy+c*c*zz+2*s*c*yz
    cross = c*s*(zz-yy) - (c*c-s*s)*yz
    if min(iy,iz) <= 0 or abs(cross) > 1e-10*math.sqrt(iy*iz):
        raise AnalysisError("The section principal axes could not be resolved")
    return theta, iy, iz


def section_data(element,material):
    """Shared solid, material and transformed section properties for framed and axial members."""
    from .exchange import section_parts

    uid = element["id"]
    _keys(material, ("class", "source", "elastic_modulus", "density_kg_m3", "shear_modulus"), ("limits",))
    G = _number(material["shear_modulus"], "shear modulus", positive=True)
    section_material = {k: v for k,v in material.items() if k != "shear_modulus"}
    if "axes" not in element:
        raise AnalysisError(f"Supply explicit section axes for {uid}")
    annulus = None
    try:
        geometry = solid(element)
        if geometry.annular:
            annulus,parts = circle_parts(element)
        else:
            parts = section_parts(element, element["material"])
    except ValueError as error:
        raise AnalysisError(f"Section {uid}: {error}") from error
    _, props = _properties({element["material"]:section_material}, parts)
    return geometry,parts,props,annulus,G


def _profile(element, material, layout):
    uid = element["id"]
    _keys(layout, ("start", "end", "source", "joints", "torsion_constant"), ("shear_areas_m2",))
    _label(layout["source"], "section analysis basis")
    for k in ("start", "end"):
        _label(layout[k], k+" analytical node")
    if layout["start"] == layout["end"]:
        raise AnalysisError(f"Coincident member labels on {uid}")
    joints = layout["joints"]
    if (not isinstance(joints, list) or len(joints) != 2 or "rigid" not in joints
            or any(x not in ("ball", "rigid") for x in joints)):
        raise AnalysisError("Specify two end joints, rigid or ball, with at least one rigid end")
    geometry,parts,props,annulus,G = section_data(element,material)
    cy, cz = props["centroid_yz_m"]
    angle, iy, iz = _principal(props)
    requested = layout["torsion_constant"]
    if geometry.annular and requested=="polar":
        J = annulus["J_m4"]
    else:
        J = _number(requested, "supplied torsion constant", positive=True)
    if geometry.annular:
        terms = (props["area_m2"],iy,iz,J)
        expected = [annulus[k] for k in ("area_m2","Iy_m4","Iz_m4","J_m4")]
        if any(not math.isclose(x,y,rel_tol=1e-9) for x,y in zip(terms,expected)):
            raise AnalysisError("The annular area, bending moments or polar torsion constant disagree")
        J = annulus["J_m4"]
    c, s = math.cos(angle), math.sin(angle)
    width, depth, length = geometry.size
    a, y, x = np.array(geometry.axes)
    z = -a
    start = np.array(geometry.origin) + (width/2-cz)*a + (depth/2+cy)*y
    end = start + length*x
    # Skip the internal void. A linear stress over a rectangle is extremal
    # at a corner, including the re-entrant boundaries of open profiles.
    fibres = {}
    for part, item in sorted(parts.items()):
        if item["material"] is None:
            continue
        if item["shape"]=="circle":
            # The four primary directions are station probes only. The
            # reported envelope searches the complete circumference.
            r = item["diameter_m"]/2
            fibres = {"y+":[r,0.],"y-":[-r,0.],"z+":[0.,r],"z-":[0.,-r]}
            continue
        y0, z0 = item["centre_yz_m"]
        for index, (dy,dz) in enumerate(((-1,-1),(-1,1),(1,1),(1,-1)), 1):
            u = y0 + dy*item["depth_m"]/2 - cy
            v = z0 + dz*item["width_m"]/2 - cz
            fibres[part+"-"+str(index)] = [c*u+s*v, -s*u+c*v]
    axes = np.array([x, c*y+s*z, -s*y+c*z])
    member = dict(kind="frame", start=layout["start"], end=layout["end"], joints=joints,
                  reference_z=axes[2].tolist(), section_area=props["area_m2"], inertia_y=iy, inertia_z=iz,
                  torsion_constant=J, elastic_modulus=material["elastic_modulus"], shear_modulus=G,
                  fibres=fibres)
    if "shear_areas_m2" in layout:
        member["shear_areas_m2"] = _shear_areas(layout["shear_areas_m2"])
    info = dict(section_profile=element["section_profile"], material=element["material"],
                element_sha256=fingerprint(element), properties=props, length_m=length,
                parts=parts, principal_rotation_deg=math.degrees(angle),
                principal_axes_global=axes.tolist(), mass_kg=props["mass_kg_m"]*length,
                start_centroid_m=start.tolist(), end_centroid_m=end.tolist())
    if geometry.annular:
        info["annulus"] = annulus
    return member, info


@numerical
def profile_frame_basis(model, materials, layout):
    """Bind selected physical profiles to explicit end identifiers and stiffness data."""
    if not isinstance(model,dict):
        raise AnalysisError("Supply an exchange model with identified profile elements")
    _label(model.get("project_id"), "exchange project")
    warnings = model.get("warnings", [])
    if not isinstance(warnings, list) or not all(isinstance(item,str) for item in warnings):
        raise AnalysisError("Expected exchange warnings as a list of text records")
    warnings = list(warnings)
    if model.get("issues"):
        warnings.append("The source contains unresolved exchange issues. Review its omitted products.")
    source = model.get("elements")
    if not isinstance(source,list) or not 1 <= len(source) <= 4096:
        raise AnalysisError("Supply 1 to 4096 physical products")
    by_id = {}
    for element in source:
        if not isinstance(element,dict):
            raise AnalysisError("Expected an identified physical element")
        uid = _label(element.get("id"), "element identifier")
        if uid in by_id:
            raise AnalysisError("Duplicate physical identifier "+uid)
        by_id[uid] = element
    _ids(layout, "section layout")
    _ids(materials, "profile materials")
    if not 1 <= len(layout) <= 384 or layout.keys() - by_id.keys():
        raise AnalysisError("Select 1 to 384 known physical profiles")
    nodes, members, profiles = {}, {}, {}
    for uid in sorted(layout):
        item = by_id[uid]
        key = _label(item.get("material"), "element material")
        if key not in materials:
            raise AnalysisError("Missing profile material "+key)
        member, info = _profile(item, materials[key], layout[uid])
        for end in ("start", "end"):
            node, point = member[end], info[end+"_centroid_m"]
            if math.dist(nodes.setdefault(node,point),point) > 1e-8:
                raise AnalysisError(f"Centroid gap at {node}. Resolve member offsets before analysis")
        members[uid], profiles[uid] = member, info
    if len(nodes) > 160:
        raise AnalysisError("Select at most 160 spatial frame nodes")
    if {v["material"] for v in profiles.values()} != materials.keys():
        raise AnalysisError("Remove unused profile material records")
    from .exchange import clashes

    selected = dict(project_id=model["project_id"], elements=[by_id[k] for k in sorted(layout)])
    try:
        contacts = clashes(selected, max_candidates=2000)
    except ValueError as error:
        contacts = {"status":"unverified", "reason":str(error)}
        warnings.append("Physical contact checks remain unresolved. " + str(error))
    else:
        if contacts["issues"]:
            warnings.append(f"{len(contacts['issues'])} physical overlaps require joint review. "
                            "Analytical joints do not trim or approve the physical members.")
    omitted = sorted(by_id.keys()-layout.keys())
    if omitted:
        warnings.append(f"{len(omitted)} physical products omitted. Check all load paths.")
    if any(by_id[k].get("section_axis") != "centroid" and
           math.hypot(*v["properties"]["centroid_yz_m"]) > 1e-8 for k,v in profiles.items()):
        warnings.append("Section centroids differ from the box axes. Review offsets and load eccentricity.")
    return dict(
        basis_sha256=fingerprint(dict(schema="profile-frame-v1",model=model,materials=materials,layout=layout)),
        project_id=model["project_id"], review_required=True, nodes=nodes, members=members,
        profiles=profiles, total_mass_kg=math.fsum(row["mass_kg"] for row in profiles.values()),
        omitted_ids=omitted, warnings=warnings, physical_contacts=contacts,
    )


def _envelope(uid, row, basis, material):
    """Exact extrema over each corner line for axial force and two bending moments."""
    segment = _segment(uid,row,basis["nodes"])
    coeff = segment.coefficients
    section = basis["members"][uid]
    limits = []
    for key, (y,z) in sorted(section["fibres"].items()):
        a, b, c = [n/section["section_area"] + my*z/section["inertia_y"] - mz*y/section["inertia_z"]
                   for n,my,mz in zip(coeff["axial_N"],coeff["moment_y_Nm"],coeff["moment_z_Nm"])]
        positions = [0.,1.]
        if c and 0. < -b/(2*c) < 1.:
            positions.append(-b/(2*c))
        for t in positions:
            stress = a + t*(b+c*t)
            limits.append(dict(fibre=key, principal_yz_m=[y,z], x_m=t*segment.length, normal_Pa=stress,
                               declared_ratio=_limit(stress,material)))
    low, high = (op(limits,key=lambda x:x["normal_Pa"]) for op in (min,max))
    peak = max((low,high),key=lambda x:abs(x["normal_Pa"]))
    governing = max((low,high),key=lambda x:x["declared_ratio"]) if "limits" in material else None
    return dict(minimum=low,maximum=high,absolute_peak=peak,governing_declared_limit=governing)


@numerical
def profile_frame(model, materials, layout, basis_sha256, supports, loads, uniform, stations=9, *, boundary=None):
    """Solve the centroidal frame and report signed principal-fibre stress extrema."""
    basis = profile_frame_basis(model,materials,layout)
    if basis["basis_sha256"] != basis_sha256:
        raise AnalysisError("Stale profile basis. Review geometry, member axes and material assignments")
    _ids(uniform, "global distributed forces")
    if uniform.keys() - layout.keys():
        raise AnalysisError("A distributed load references an unselected physical product")
    members = {k:dict(v,uniform=uniform[k]) if k in uniform else v for k,v in basis["members"].items()}
    result = space_frame(basis["nodes"],members,supports,loads,stations,boundary=boundary)
    extremes = {}
    for uid, row in result["members"].items():
        info = basis["profiles"][uid]
        if not np.allclose(row["local_axes_global"], info["principal_axes_global"], rtol=0., atol=1e-7):
            raise AnalysisError("Member centroid positions do not reproduce their principal axes")
        find = circular_envelope if "annulus" in info else _envelope
        extremes[uid] = find(uid,row,basis,materials[info["material"]])
    result.update(basis=basis, nodes=basis["nodes"], normal_extrema=extremes, warnings=basis["warnings"],
                  scope=result["scope"] + " Sharp profiles or circular annuli with confirmed geometry. "
                        "Axes follow section centroids. Supply torsion constants or select the annular polar value. "
                        "No automatic self-weight, shear-centre offset, transverse shear stress or fillets.")
    return result
