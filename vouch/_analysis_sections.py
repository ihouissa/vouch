"""Elastic transformed sections and bounded catalogue comparison for plane portals."""
from __future__ import annotations

import math
from itertools import combinations

from .analysis import AnalysisError, _ids, _number, _solve, _vector, np, solve_frame, warehouse_analysis
from ._analysis_loads import _keys, _label, fingerprint
from ._analysis_modes import numerical


def _materials(materials):
    _ids(materials, "section materials")
    if not 1 <= len(materials) <= 128:
        raise AnalysisError("Specify 1 to 128 section materials")
    out = {}
    for key in sorted(materials):
        row = materials[key]
        _keys(row, ("class", "source", "elastic_modulus", "density_kg_m3"), ("limits",))
        _label(row["source"], "material source")
        _label(row["class"], "material class")
        E = _number(row["elastic_modulus"], "elastic_modulus", positive=True)
        rho = _number(row["density_kg_m3"], "density_kg_m3", positive=True)
        if "limits" in row:
            limits = row["limits"]
            _keys(limits, ("tension_Pa", "compression_Pa", "source"))
            _label(limits["source"], "normal stress criterion source")
            for field in ("tension_Pa", "compression_Pa"):
                _number(limits[field], field, positive=True)
        out[key] = (E, rho)
    return out


def _parts(parts, materials):
    _ids(parts, "section parts")
    if not 1 <= len(parts) <= 256:
        raise AnalysisError("Specify 1 to 256 section parts")
    shapes = {}
    for key in sorted(parts):
        part = parts[key]
        if not isinstance(part, dict):
            raise AnalysisError("Each section part must be a map")
        core = ("shape", "centre_yz_m", "material")
        if part.get("shape") == "rectangle":
            _keys(part, core + ("depth_m", "width_m"), ("host",))
            d = _number(part["depth_m"], "depth_m", positive=True)
            b = _number(part["width_m"], "width_m", positive=True)
            area = b*d
            Iyy, Izz = d*b**3/12, b*d**3/12
        elif part.get("shape") == "circle":
            _keys(part, core + ("diameter_m",), ("host",))
            d = b = _number(part["diameter_m"], "diameter_m", positive=True)
            area, Iyy, Izz = math.pi*d*d/4, math.pi*d**4/64, math.pi*d**4/64
        else:
            raise AnalysisError("Use a circle or axis-aligned rectangle")
        if min(d, b) < 1e-9:
            raise AnalysisError("Section dimensions must be at least one nanometre")
        y, z = _vector(part["centre_yz_m"], 2, "centre_yz_m")
        material = part["material"]
        if material is None:
            if "host" not in part:
                raise AnalysisError("A void requires a host part")
        elif not isinstance(material, str) or material not in materials:
            raise AnalysisError(f"Missing material for {key}")
        if "host" in part:
            _label(part["host"], "host part")
        shapes[key] = dict(material=material, y=y, z=z, hy=d/2, hz=b/2, area=area,
                           Iyy=Iyy, Izz=Izz, circle=part["shape"] == "circle",
                           host=part.get("host"))
    for key, p in shapes.items():
        if p["host"] is None:
            continue
        outer = shapes.get(p["host"])
        if not outer or outer["host"] is not None:
            raise AnalysisError("Choose an existing solid host. Nested voids are unsupported")
        dy, dz = abs(p["y"]-outer["y"]), abs(p["z"]-outer["z"])
        if outer["circle"]:
            reach = (math.hypot(dy, dz)+p["hy"] if p["circle"]
                     else math.hypot(dy+p["hy"], dz+p["hz"]))
            inside = reach < outer["hy"]
        else:
            inside = dy+p["hy"] < outer["hy"] and dz+p["hz"] < outer["hz"]
        if not inside:
            raise AnalysisError(f"Embedded part {key} must be strictly inside its host")
    for (a, p), (b, q) in combinations(shapes.items(), 2):
        if p["host"] != q["host"]:
            continue
        dy, dz = abs(p["y"]-q["y"]), abs(p["z"]-q["z"])
        if p["circle"] and q["circle"]:
            gap = math.hypot(dy, dz)-p["hy"]-q["hy"]
        elif not p["circle"] and not q["circle"]:
            gap = max(dy-p["hy"]-q["hy"], dz-p["hz"]-q["hz"])
        else:
            rect, disc = (q, p) if p["circle"] else (p, q)
            gap = math.hypot(max(0., dy-rect["hy"]), max(0., dz-rect["hz"]))-disc["hy"]
        if gap < -1e-12*min(p["hy"], p["hz"], q["hy"], q["hz"]):
            raise AnalysisError(f"Section parts {a} and {b} overlap")
    return shapes


def _properties(materials, parts):
    material_values = _materials(materials)
    shapes = _parts(parts, materials)
    regions = []
    for p in shapes.values():
        if p["host"] is not None:
            regions.append((p, -1, shapes[p["host"]]["material"]))
        if p["material"] is not None:
            regions.append((p, 1, p["material"]))
    areas = {}
    for name in sorted(material_values):
        area = math.fsum(sign*p["area"] for p, sign, m in regions if m == name)
        if area <= 0:
            raise AnalysisError("Each material needs a positive net area")
        areas[name] = area
    total = math.fsum(areas.values())
    mass = math.fsum(area*material_values[k][1] for k, area in areas.items())
    EA = math.fsum(area*material_values[k][0] for k, area in areas.items())
    centroid = []
    elastic = []
    for axis in ("y", "z"):
        centroid.append(math.fsum(sign*p["area"]*p[axis] for p, sign, m in regions)/total)
        elastic.append(math.fsum(sign*p["area"]*p[axis]*material_values[m][0]
                                 for p, sign, m in regions)/EA)
    properties = {}
    for prefix, (y, z) in (("I", centroid), ("EI", elastic)):
        moments = {}
        for p, sign, m in regions:
            dy, dz = p["y"]-y, p["z"]-z
            factor = sign * (material_values[m][0] if prefix == "EI" else 1.)
            for key, term in (("yy", p["Iyy"]+p["area"]*dz**2),
                              ("zz", p["Izz"]+p["area"]*dy**2), ("yz", p["area"]*dy*dz)):
                moments.setdefault(key, []).append(factor*term)
        properties[prefix] = {key: math.fsum(terms) for key, terms in moments.items()}
    return shapes, {
        "area_m2": total, "material_areas_m2": areas, "mass_kg_m": mass,
        "centroid_yz_m": centroid, "elastic_centroid_yz_m": elastic, "EA_N": EA,
        "I_m4": properties["I"], "EI_Nm2": properties["EI"],
    }


def _limit(stress, material):
    if "limits" not in material:
        return None
    limit = "tension_Pa" if stress >= 0 else "compression_Pa"
    return abs(stress)/material["limits"][limit]


@numerical
def section_analysis(materials, parts, axial_N, moment_y_Nm, moment_z_Nm):
    """Perfectly bonded prismatic section under N, My and Mz at the elastic centre."""
    shapes, props = _properties(materials, parts)
    y0, z0 = props["elastic_centroid_yz_m"]
    strain = _number(axial_N, "axial_N")/props["EA_N"]
    moments = [_number(moment_y_Nm, "moment_y_Nm"), _number(moment_z_Nm, "moment_z_Nm")]
    EI = props["EI_Nm2"]
    stiffness = np.array([[EI["yy"], -EI["yz"]], [-EI["yz"], EI["zz"]]])
    curvature, _ = _solve(stiffness, np.array(moments))
    ky, kz = map(float, curvature)
    results = {}
    ratios = []
    for key, p in shapes.items():
        if p["material"] is None:
            continue
        mat = materials[p["material"]]
        central = strain + ky*(p["z"]-z0) - kz*(p["y"]-y0)
        spread = (math.hypot(ky, kz)*p["hy"] if p["circle"]
                  else abs(ky)*p["hz"] + abs(kz)*p["hy"])
        low, high = (mat["elastic_modulus"]*e for e in (central-spread, central+spread))
        ratio = None if "limits" not in mat else max(_limit(low, mat), _limit(high, mat))
        ratios.append(ratio)
        results[key] = {"material": p["material"], "min_Pa": low, "max_Pa": high,
                        "max_normal_stress_ratio": ratio}
    return {
        "review_required": True, "properties": props, "strain_at_elastic_centre": strain,
        "curvature_yz_per_m": [ky, kz], "stress": results,
        "within_declared_limits": None if None in ratios else max(ratios) <= 1,
        "scope": "Elastic axial and biaxial normal stress. Perfect bond and uncracked materials. "
                 "No shear, stability, fracture, long-term, fire or code resistance check.",
    }


def _normal_envelope(shapes, materials, props, results):
    """Exact fibre extrema for constant line loads and one bending plane."""
    offset = props["elastic_centroid_yz_m"][0]
    EA, EI = props["EA_N"], props["EI_Nm2"]["zz"]
    best = {}
    for member_id, member in results["members"].items():
        f = member["local_end_actions_N_N_Nm"]
        L = member["length_m"]
        qx, qy = -(f[0]+f[3])/L, -(f[1]+f[4])/L
        for pkey, p in shapes.items():
            if p["material"] is None:
                continue
            mat = materials[p["material"]]
            for y in (p["y"]-p["hy"], p["y"]+p["hy"]):
                fibre = y-offset
                linear = -qx/EA - f[1]*fibre/EI
                quadratic = -qy*fibre/(2*EI)
                xs = [0., L]
                if quadratic:
                    x = -linear/(2*quadratic)
                    if 0 < x < L:
                        xs.append(x)
                for x in xs:
                    stress = mat["elastic_modulus"]*((-f[0]-qx*x)/EA -
                              (-f[2]+f[1]*x+qy*x*x/2)*fibre/EI)
                    ratio = _limit(stress, mat)
                    if ratio is None:
                        raise AnalysisError(f"Missing normal stress criteria for {p['material']}")
                    if not best or ratio > best["ratio"]:
                        best = dict(ratio=ratio, stress_Pa=stress, member=member_id,
                                    part=pkey, y_m=y, distance_m=x, material=p["material"])
    return best


@numerical
def compare_sections(portal, options, criteria):
    """Choose the lowest mass over a finite set for one explicit elastic case."""
    _keys(portal, ("width", "height", "pitch", "bay", "length", "line_load", "support", "joint"))
    _keys(criteria, ("max_ridge_m", "self_weight", "source"), ("gravity_m_s2",))
    _label(criteria["source"], "serviceability source")
    limit = _number(criteria["max_ridge_m"], "max_ridge_m", positive=True)
    if type(criteria["self_weight"]) is not bool:
        raise AnalysisError("Specify whether to add self-weight")
    if criteria["self_weight"]:
        gravity = _number(criteria.get("gravity_m_s2"), "gravity_m_s2", positive=True)
    elif "gravity_m_s2" in criteria:
        raise AnalysisError("Remove the unused gravity value")
    else:
        gravity = 0.
    _ids(options, "section options")
    if not 1 <= len(options) <= 64:
        raise AnalysisError("Provide 1 to 64 section options")
    records = {}
    qualified = []
    for name, option in sorted(options.items()):
        _keys(option, ("materials", "parts"))
        mat = option["materials"]
        shapes, props = _properties(mat, option["parts"])
        stiff = props["EI_Nm2"]
        if abs(stiff["yz"]) > 1e-10*math.sqrt(stiff["yy"]*stiff["zz"]):
            raise AnalysisError("Choose principal section axes for plane analysis")
        # The reference E cancels from EA and EI. All regions retain their own E for recovery.
        reference = mat[sorted(mat)[0]]["elastic_modulus"]
        study = warehouse_analysis(dict(portal, elastic_modulus=reference,
                                        section_area=props["EA_N"]/reference,
                                        inertia=stiff["zz"]/reference))
        if study["status"] != "calculated":
            raise AnalysisError(f"Portal analysis unavailable for {name}: {study['issues']}")
        geometry = study["geometry"]
        results = study["results"]
        if gravity:
            for element in geometry["members"].values():
                load = element.setdefault("uniform", [0., 0.])
                load[1] -= gravity*props["mass_kg_m"]
            results = solve_frame(geometry["nodes"], geometry["members"], geometry["supports"], {})
        envelope = _normal_envelope(shapes, mat, props, results)
        displacement = results["displacements"]["ridge"][1]
        mass = (geometry["frame_count"]*props["mass_kg_m"]*
                math.fsum(e["length_m"] for e in results["members"].values()))
        accepted = envelope["ratio"] <= 1 and abs(displacement) <= limit
        records[name] = dict(section_sha256=fingerprint(option), properties=props,
                             governing_stress=envelope, frame_total_kg=mass,
                             ridge_m=displacement, displacement_ratio=abs(displacement)/limit,
                             within_declared_limits=accepted, equilibrium=results["equilibrium"])
        if accepted:
            qualified.append((mass, name))
    return {
        "review_required": True, "options": records,
        "lowest_mass_within_declared_limits": min(qualified)[1] if qualified else None,
        "scope": "One symmetric rigid portal load case with uniform section and constant applied "
                 "rafter action. Tests normal stress and vertical ridge motion only. "
                 "No complete capacity, instability, connections or regulatory check.",
    }
