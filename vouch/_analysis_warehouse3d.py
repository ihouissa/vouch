"""Transfer explicit warehouse skin actions into a coupled spatial frame study."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import math

from .analysis import AnalysisError, _GEOMETRY, _ids, _number, _vector
from ._analysis_knees import _topology, knee_source
from ._analysis_loads import _add, _case_loads, _keys, _label, _mix, fingerprint, partition
from ._analysis_modes import numerical
from ._analysis_pressures import _loads, _zones, portal_pressure_basis
from ._analysis_spatial import space_frame, _shear_areas
from ._exchange_geometry import IDENTITY, cross, solid

_PORTAL = _GEOMETRY + ("roof_form", "ridge", "overhang", "elastic_modulus", "section_area",
                       "inertia", "support", "joint")
_EXTRAS = ("frame_material", "wall_thickness", "roof_thickness")
_OPENING = ("opening_offset", "opening_width", "opening_height")
_LOCATIONS = ("left_base", "left_eave", "ridge", "right_eave", "right_base")
_RESULTANTS = ("fx_N", "fy_N", "fz_N", "mx_Nm", "my_Nm", "mz_Nm")
_CONTEXT = ("site", "design_reference", "review_reference", "revision", "load_path")


def warehouse_space_source(model):
    """Retain the physical elements used for geometry and pressure transfer."""
    out = knee_source(model)
    params = model["params"]
    if len(out["frames"]) > 32:
        raise AnalysisError("At most 32 transverse frames fit this spatial model")
    fields = _PORTAL+_EXTRAS
    if params.get("openings") == "none":
        if set(_OPENING) & params.keys():
            raise AnalysisError("A closed east wall cannot also specify opening dimensions")
        fields += ("openings",)
    else:
        if "openings" in params:
            raise AnalysisError("Supply one east wall opening or explicitly specify none")
        fields += _OPENING
    missing = set(fields) - params.keys()
    if missing:
        raise AnalysisError(f"Missing warehouse properties {sorted(missing)}")
    out["params"] = {key: params[key] for key in fields}
    for item in model["elements"]:
        if item.get("type") in ("wall", "roof"):
            out["elements"].append({k: item[k] for k in (
                "id", "type", "parent", "material", "origin", "axes", "size", "profile",
                "cylinder", "openings", "sources",
            ) if k in item})
    out["elements"].sort(key=lambda r: r["id"])
    return deepcopy(out)


def _skin(source, geometric):
    """Check physical skin against the referenced portal and calculate influence weights."""
    p = source["params"]
    width, height, length = p["width"], p["height"], p["length"]
    rise = geometric["frame_model"]["nodes"]["ridge"][1]-height
    east, west = source["bounds"]["east"], source["bounds"]["west"]
    wall = _number(p["wall_thickness"], "wall_thickness", positive=True)
    roof = _number(p["roof_thickness"], "roof_thickness", positive=True)
    material = _label(p["frame_material"], "frame material")
    inventory = {}
    for item in source["elements"]:
        if item["type"] in ("roof", "wall"):
            try:
                inventory[item["id"]] = solid(item)
            except ValueError as error:
                raise AnalysisError(str(error)) from error
        elif item.get("material") != material:
            raise AnalysisError("A frame material differs from the project specification")

    def match(uid, origin, size, axes, profile=None):
        body = inventory.pop(uid, None)
        if body is None or body.element["type"] != ("roof" if uid.startswith("roof-") else "wall"):
            raise AnalysisError("Missing physical surface " + uid)
        if (body.voids or math.dist(size, body.size) > 1e-8 or math.dist(origin, body.origin) > 1e-8 or
                any(math.dist(a, b) > 1e-9 for a, b in zip(axes, body.axes))):
            raise AnalysisError("Inconsistent physical surface " + uid)
        if profile is None:
            if body.shape != "rectangle":
                raise AnalysisError("Expected a rectangular surface at " + uid)
        elif len(profile) != len(body.profile) or any(
            not any(math.dist(a, b) < 1e-8 for b in body.profile) for a in profile
        ):
            raise AnalysisError("Inconsistent gable profile " + uid)
        return body.area

    slope = math.hypot(width/2, rise)
    for side, y, z, sign, w in (("south", 0., 0., 1, -wall), ("north", width/2, rise, -1, width)):
        c, s = width/(2*slope), sign*rise/slope
        axes = ((1., 0., 0.), (0., c, s), (0., -s, c))
        match("wall-"+side, [west, w, 0.], [length, wall, height], IDENTITY)
        match("roof-"+side, [west, y, height+z], [length, slope, roof], axes)

    sections = [("full", 0., 0., width, height)]
    split = sections
    if p.get("openings") != "none":
        a, b, h = [_number(p[key], key) for key in _OPENING]
        if a < 0 or min(b, h) <= 0 or a+b > width or h > height:
            raise AnalysisError("The east opening must lie within the rectangular wall")
        split = [("left", 0., 0., a, height), ("head", a, h, b, height-h),
                 ("right", a+b, 0., width-a-b, height)]
    axes = [IDENTITY[1], IDENTITY[2], IDENTITY[0]]
    panels = {}
    last = f"F{len(source['frames'])-1:03}"
    for side, frame, x, direction in (("east", "F000", east, 1.), ("west", last, west-wall, -1.)):
        for tag, y, z, dy, dz in (split if side == "east" else sections):
            if not dy or not dz:
                continue
            key = "wall-"+side+"-"+tag
            area = match(key, [x, y, z], [dy, dz, wall], axes)
            yc, zc = y+dy/2, z+dz/2
            u, v = yc/width, zc/height
            # The integral of a bilinear shape function over an axis-aligned
            # rectangle is its area times the value at that rectangle's centre.
            weights = {"left_base": (1-u)*(1-v), "left_eave": (1-u)*v,
                       "right_eave": u*v, "right_base": u*(1-v)}
            panels[key] = dict(frame=frame, normal_x=direction, area_m2=area, centroid_yz_m=[yc, zc],
                               profile_yz_m=[[y, z], [y+dy, z], [y+dy, z+dz], [y, z+dz]], weights=weights)
        if rise:
            key = "gable-"+side
            profile = [[0., 0.], [width, 0.], [width/2, rise]]
            area = match(key, [x, 0., height], [width, rise, wall], axes, profile)
            panels[key] = dict(frame=frame, normal_x=direction, area_m2=area,
                               centroid_yz_m=[width/2, height+rise/3],
                               profile_yz_m=[[y, height+z] for y, z in profile],
                               weights={k: 1/3 for k in ("left_eave", "ridge", "right_eave")})
    if inventory:
        raise AnalysisError("Additional wall or roof surfaces need a separate load path")
    return panels


def _primary(primary, source, geometry):
    fields = ("source", "shear_modulus", "inertia_y", "torsion_constant", "reference_z",
              "joints", "base_restraints")
    _keys(primary, fields, ("shear_areas_m2",))
    shear = _shear_areas(primary["shear_areas_m2"]) if "shear_areas_m2" in primary else None
    _label(primary["source"], "supplemental member properties")
    if (primary["joints"] != "rigid_all_axes" or
            _vector(primary["reference_z"], 3, "primary reference_z") != (1., 0., 0.)):
        raise AnalysisError("Confirm rigid primary joints and member z along project positive X")
    G, Iy, J = (_number(primary[k], k, positive=True) for k in fields[1:4])
    p = source["params"]
    frame = geometry["frame_model"]
    fixity = primary["base_restraints"]
    _keys(fixity, ("left_base", "right_base"))
    for support, flags in fixity.items():
        fixed = _vector(flags, 6, support+" restraint", flags=True)
        if list(fixed[1:4]) != list(frame["supports"][support]):
            raise AnalysisError("Spatial base restraint contradicts the in-plane release or support")
    nodes, members, supports = {}, {}, {}
    for uid, distance in geometry["distance_from_east_m"].items():
        x = source["bounds"]["east"]-distance
        prefix = uid+"/"
        for key, point in frame["nodes"].items():
            nodes[prefix+key] = [x, *point]
        for support, flags in fixity.items():
            supports[prefix+support] = list(flags)
        for face in geometry["faces"].values():
            name = uid+face["element_suffix"]
            members[name] = dict(
                kind="frame", start=prefix+face["start"], end=prefix+face["end"],
                elastic_modulus=p["elastic_modulus"], section_area=p["section_area"], shear_modulus=G,
                inertia_y=Iy, inertia_z=p["inertia"], torsion_constant=J,
                reference_z=[1., 0., 0.], joints=["rigid", "rigid"],
            )
            if shear is not None:
                members[name]["shear_areas_m2"] = shear.copy()
    return dict(nodes=nodes, members=members, supports=supports)


def _braces(spec, model, geometry):
    _keys(spec, ("source", "behaviour", "sections", "bays"))
    _label(spec["source"], "bracing source")
    if spec["behaviour"] != "axial_both":
        raise AnalysisError("Confirm bilateral axial response. Tension-only members need another model")
    sections = spec["sections"]
    _ids(sections, "brace sections")
    if len(sections) > 32:
        raise AnalysisError("Use at most 32 brace section records")
    props = {}
    for section, row in sections.items():
        _keys(row, ("source", "elastic_modulus", "section_area"))
        _label(row["source"], "brace properties")
        props[section] = {key: _number(row[key], key, positive=True)
                          for key in ("elastic_modulus", "section_area")}
    frames = list(geometry["distance_from_east_m"])
    bays = spec["bays"]
    if not isinstance(bays, dict) or set(bays) != set(frames[:-1]):
        raise AnalysisError("Specify every bay by its east frame ID, including empty bays")
    details, used = {}, set()
    for east, west in zip(frames, frames[1:]):
        links = bays[east]
        _ids(links, "bay links")
        if len(links) > 11:
            raise AnalysisError("A bay can have up to 11 distinct ties or diagonals")
        seen = set()
        for key, link in sorted(links.items()):
            _keys(link, ("east_node", "west_node", "section"))
            a, b, section = link["east_node"], link["west_node"], link["section"]
            if (not isinstance(section, str) or section not in props or
                    a not in _LOCATIONS or b not in _LOCATIONS):
                raise AnalysisError("A brace refers to an unknown joint or section")
            if abs(_LOCATIONS.index(a)-_LOCATIONS.index(b)) > 1 or (a == b and a.endswith("_base")):
                raise AnalysisError("A brace must lie along a roof or side-wall panel")
            if (a, b) in seen:
                raise AnalysisError("Duplicate link at "+east)
            seen.add((a, b))
            used.add(section)
            uid = east+"--"+west+"/"+key
            if len(uid) > 256:
                raise AnalysisError("Use a shorter brace ID")
            start, end = east+"/"+a, west+"/"+b
            model["members"][uid] = dict(kind="truss", start=start, end=end, **props[section])
            details[uid] = dict(start=start, end=end, section=section,
                                length_m=math.dist(model["nodes"][start], model["nodes"][end]))
    if set(sections) != used:
        raise AnalysisError("Remove unassigned brace section records")
    if len(model["members"]) > 384:
        raise AnalysisError("Reduce the spatial model to 384 members or fewer")
    return details


def _pressure_pin(source,context,primary,braces,profiles):
    """Commit to one specified set of profiles before generating pressure cases."""
    data = dict(schema="warehouse-space-v1",source=source,context=context,primary=primary,braces=braces)
    if profiles is not None:
        data.update(schema="warehouse-profiles-v1",profiles=profiles)
    return fingerprint(data)


@numerical
def warehouse_space_basis(model, context, primary, braces, *, profiles=None):
    """Bind pressure geometry to the current physical and analytical revision."""
    if profiles is not None:
        from ._analysis_warehouse_profiles import warehouse_profile_source,physical_members
        try:
            source=warehouse_profile_source(model)
        except ValueError as error:
            raise AnalysisError(str(error)) from error
    else:
        source = warehouse_space_source(model)
    _keys(context, _CONTEXT + ("end_wall_path",))
    if context["end_wall_path"] != "bilinear_rectangle_linear_gable":
        raise AnalysisError("Confirm the explicit end-panel transfer assumption")
    portal = {key: source["params"][key] for key in _PORTAL}
    geometry = portal_pressure_basis(portal, {key: context[key] for key in _CONTEXT})
    try:
        _topology(knee_source(source))
    except ValueError as error:
        raise AnalysisError(str(error)) from error
    panels = _skin(source, geometry)
    structure = _primary(primary, source, geometry)
    members = _braces(braces, structure, geometry)
    if profiles is not None:
        physical=physical_members(source,structure,profiles)
    pin = _pressure_pin(source,context,primary,braces,profiles)
    result = {
        "basis_sha256": pin, "source_sha256": fingerprint(source),
        "model_sha256": fingerprint(structure), "project_id": source["project_id"],
        "origin_m": [source["bounds"]["east"], 0., 0.], "model": structure,
        "end_panels": panels, "brace_links": members, "review_required": True, "issue_allowed": False,
        **{key: geometry[key] for key in ("frame_model", "frame_model_sha256", "distance_from_east_m", "faces")},
        "scope": "Coupled elastic gable frames. Stated bilateral axial links cross without joints. "
                 "Only the primary members and skin have physical source geometry. "
                 "The side and roof pressure transfer uses simple secondary spans. "
                 "The end panels use declared bilinear or triangular force shares. "
                 "No panel stiffness, inferred self-weight, internal pressure or code factors.",
    }
    if profiles is not None:
        result["physical"]=physical
        result["scope"]=("Explicit primary and axial sections replace stiffness in the coupled model. "
                         "The original planar frame supplies only pressure geometry. All physical lengths "
                         "reach joint centres. Links act in axial tension and compression. Simple side and "
                         "roof spans, bilinear or triangular end panels. No inferred self-weight, panel "
                         "stiffness, joint trim, internal pressure or code factors.")
    return result


def _sum(rows):
    return [math.fsum(col) for col in zip(*rows, strict=True)]


def _balance(rows, label, tolerance=1e-7):
    residual = _sum(rows)
    for error, terms in zip(residual, zip(*rows, strict=True)):
        if abs(error) > tolerance*max(1., math.fsum(map(abs, terms))):
            raise AnalysisError("Spatial transfer failed equilibrium for "+label)
    return dict(zip(_RESULTANTS, residual, strict=True))


def _resultant(node, origin, components):
    arm = [x-y for x, y in zip(node, origin)]
    moment = cross(arm, components[:3])
    return components[:3] + [a+b for a, b in zip(moment, components[3:])]


def _ends(pressures, basis):
    _keys(pressures, basis["end_panels"])
    nodes = basis["model"]["nodes"]
    panels, nodal, original = {}, {}, []
    for uid, panel in sorted(basis["end_panels"].items()):
        pressure = _number(pressures[uid], "end pressure_Pa")
        force = pressure*panel["normal_x"]*panel["area_m2"]
        y, z = panel["centroid_yz_m"]
        original.append([force, 0., 0., 0., force*z, -force*y])
        shares = {}
        for key, weight in panel["weights"].items():
            node = panel["frame"]+"/"+key
            shares[node] = force*weight
            _add(nodal, node, [force*weight, 0., 0., 0., 0., 0.])
        panels[uid] = dict(pressure_Pa=pressure, applied_fx_N=force, forces_N=shares)
    reverse = [[-v for v in _resultant(nodes[k], basis["origin_m"], row)] for k, row in nodal.items()]
    _balance(original+reverse, "end walls", 1e-10)
    return panels, nodal, _sum(original)


def _prepare_cases(basis, cases, length):
    """Map existing simple-span line transfers into a common 3D partition."""
    frames = {key: dict(distance_from_east_m=value, transfers={})
              for key, value in basis["distance_from_east_m"].items()}
    actions, piecewise, end_loads, cuts = {}, {}, {}, defaultdict(set)
    count, weight_seen = 0, False
    for key, case in sorted(cases.items()):
        if isinstance(case, dict) and case.get("category")=="member_weight":
            from ._analysis_weight import _mass

            _keys(case, ("category", "definition", "basis_sha256"))
            if weight_seen:
                raise AnalysisError("Use only one member weight case")
            weight_seen = True
            if case["basis_sha256"] != basis["basis_sha256"]:
                raise AnalysisError("The member weight geometry basis is stale")
            structure = basis["model"]
            mass = _mass(structure["nodes"], structure["members"], case["definition"], basis["origin_m"],
                         basis.get("physical"))
            actions[key] = dict(member_weight=mass, spatial_applied=mass["spatial_applied"],
                                zones={}, end_actions={})
            end_loads[key] = mass["joint_actions_N_Nm"]
            piecewise[key] = [(uid,0.,1.,q) for uid,q in mass["uniform_N_m"].items()]
            for row in frames.values():
                row["transfers"][key] = {}
            continue
        _keys(case, ("category", "source", "basis_sha256", "direction", "zones"), ("end_pressures_Pa",))
        wind = case["category"] == "wind"
        if ("end_pressures_Pa" in case) != wind:
            raise AnalysisError("Supply an end pressure for every end panel in each wind case only")
        side = {k: v for k, v in case.items() if k != "end_pressures_Pa"}
        zones = _zones(side, basis, length)
        count += len(zones)*len(frames)
        if count > 12000:
            raise AnalysisError("Reduce pressure zones or spatial frame count")
        _, paths, summary = _loads(side, zones, basis)
        applied = summary["applied"]
        body = [0., applied["transverse_N"], applied["vertical_N"],
                applied["moment_about_south_base_Nm"], applied["vertical_first_moment_from_east_Nm"],
                -applied["transverse_first_moment_from_east_Nm"]]
        if wind:
            panels, end_loads[key], end = _ends(case["end_pressures_Pa"], basis)
        else:
            panels, end_loads[key], end = {}, {}, [0.]*6
        summary["end_actions"] = panels
        summary["spatial_applied"] = dict(zip(_RESULTANTS, _sum([body, end]), strict=True))
        actions[key] = summary
        piecewise[key] = []
        for uid, entries in paths.items():
            frames[uid]["transfers"][key] = entries
            for tag, item in entries.items():
                field = zones[tag]
                name = item["physical_member"]
                a, b = field["start"], field["end"]
                cuts[name].update((a, b))
                piecewise[key].append((name, a, b, [0., *item["global_N_m"]]))
    initial = basis["model"]
    extra = sum(len(row - {0., 1.}) for row in cuts.values())
    if len(initial["nodes"])+extra > 160 or len(initial["members"])+extra > 384:
        raise AnalysisError("Reduce the number of interior pressure cuts")
    coordinates, members, segments, locations = partition(initial["nodes"], initial["members"], cuts)
    loads = _case_loads({key: {"nodal": {}} for key in cases}, piecewise, segments, locations)
    for key, entry in loads.items():
        entry["nodal"] = end_loads[key]
    return actions, frames, coordinates, members, segments, loads


def _extremes(solutions, links):
    samples = defaultdict(list)
    for name, entry in solutions.items():
        response = entry["results"]
        for uid, u in response["displacements"].items():
            if uid.endswith("/ridge"):
                samples["ridge_vertical_m"].append((u[2], name, uid))
            if uid.endswith("_eave"):
                samples["eave_longitudinal_m"].append((u[0], name, uid))
                samples["eave_transverse_m"].append((u[1], name, uid))
        for uid, v in response["reactions"].items():
            for field, value in zip(_RESULTANTS, v):
                samples["base_"+field].append((value, name, uid))
        for uid in links:
            force = response["members"][uid]["stations"][0]["axial_N"]
            samples["link_axial_N"].append((force, name, uid))

    def identify(v):
        return dict(value=v[0], combination=v[1], object_id=v[2])

    return {field: dict(min=identify(min(values)), max=identify(max(values)))
            for field, values in sorted(samples.items())}


@numerical
def warehouse_space(model, context, primary, braces, cases, combinations, stations=7, *, profiles=None):
    """Solve coupled primary frames and explicit axial ties and brace links."""
    basis = warehouse_space_basis(model, context, primary, braces,profiles=profiles)
    _ids(cases, "cases")
    _ids(combinations, "combinations")
    if not 1 <= len(cases) <= 16 or not 1 <= len(combinations) <= 16:
        raise AnalysisError("Supply 1 to 16 cases and 1 to 16 combinations")
    if any(name.startswith(("case/", "end/")) for name in combinations):
        raise AnalysisError("Combination names must leave case/ and end/ for pressure selectors")
    if profiles is not None and any(name.startswith("profiles/") for name in combinations):
        raise AnalysisError("Combination names must leave profiles/ for the section schedule")
    if type(stations) is not int or not 2 <= stations <= 101:
        raise AnalysisError("Choose 2 to 101 stations per member")
    actions, frames, nodes, members, segments, loads = _prepare_cases(
        basis, cases, model["params"]["length"])
    if len(members)*len(combinations)*stations > 40000:
        raise AnalysisError("Reduce the number of combinations or response stations")
    results, balances = {}, {}
    for name, record in sorted(combinations.items()):
        _keys(record, ("source", "factors"))
        _label(record["source"], "combination source")
        current = _mix(loads, record["factors"])
        loaded = deepcopy(members)
        for uid, vector in current["uniform"].items():
            loaded[uid]["uniform"] = vector
        out = space_frame(nodes, loaded, basis["model"]["supports"], current["nodal"], stations)
        results[name] = dict(source=record["source"], factors=dict(record["factors"]), loads=current,
                             results=out)
        applied = [[record["factors"][case]*row["spatial_applied"][key] for key in _RESULTANTS]
                   for case, row in actions.items()]
        reaction = [_resultant(nodes[key], basis["origin_m"], row)
                    for key, row in out["reactions"].items()]
        balances[name] = dict(applied=dict(zip(_RESULTANTS, _sum(applied), strict=True)),
                              reaction=dict(zip(_RESULTANTS, _sum(reaction), strict=True)),
                              residual=_balance(applied+reaction, name))
    scope = (" Supplied net pressures and explicit primary and axial member weights."
             if any("member_weight" in row for row in actions.values()) else " Supplied net pressures only.")
    solved = dict(
        basis=basis, frames=frames, nodes=nodes, segments=segments, actions=actions,
        case_loads=loads, combinations=results, balance=balances,
        extremes=_extremes(results, basis["brace_links"]), review_required=True, issue_allowed=False,
        scope=basis["scope"]+scope+" Check support, load path and panel "
              "assumptions. Opening flow, buckling, flexibility of connections and strength remain unresolved.",
    )
    if profiles is not None:
        from ._analysis_warehouse_profiles import normal_extremes
        solved["normal_extrema"]=normal_extremes(basis,profiles,nodes,segments,results)
        solved["warnings"]=basis["physical"]["warnings"]
    return solved
