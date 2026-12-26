"""Apply dated local project limits to freshly computed, identified measurements."""
from __future__ import annotations

import math

from .analysis import AnalysisError
from ._analysis_loads import _keys, _label, fingerprint
from .standards import RuleBook, RuleError, assess_basis

# Reviewed measurement definitions only. No expression evaluation or caller
# supplied result paths. A change in how a measurement is computed requires
# a different schema revision and new plans.
_SCHEMA = "project-measurements-v1"
_OPERATIONS = frozenset((
    "warehouse", "portal_pressures", "pad_contact", "portal_contact", "retaining_wall",
    "seismic_spectrum", "seismic_history", "laminated_panel", "folded_shell", "shell_frame", "straight_reinforcement", "portal_knees", "bolt_group",
    "weld_group", "braced_bays", "space_frame", "warehouse_space", "warehouse_footings", "profile_frame", "frame",
    "nonlinear_frame", "nonlinear_truss", "member_capacity", "end_plate", "portal_knee_actions",
    "spatial_weld_group", "portal_knee_welds", "member_deflection", "warehouse_joint_assembly",
    "bent_reinforcement", "reinforcement_cage", "member_weight", "spatial_cases", "member_actions", "spatial_modal",
    "spatial_buckling", "spatial_spectrum", "spatial_history", "warehouse_link_clearance", "warehouse_roof", "spatial_thermal",
    "spatial_corotational", "spatial_bracing", "flexible_plate",
    "quadratic_solid", "warehouse_pad_solid", "foundation_contact", "warehouse_pad_contact", "warehouse_soil_frame", "warehouse_soil_cases",
    "warehouse_footing_sections", "cracked_section", "warehouse_cracked_sections", "warehouse_base_plates",
    "warehouse_base_flexure",
))
_METRICS = {
    "absolute ridge deflection": ("m", "<="),
    "absolute eave transverse displacement": ("m", "<="),
    "absolute base transverse force": ("N", "<="),
    "absolute base vertical force": ("N", "<="),
    "absolute base moment": ("Nm", "<="),
    "peak pad pressure": ("Pa", "<="),
    "minimum contact fraction": ("1", ">="),
    "peak vertical footing movement": ("m", "<="),
    "peak pad restraint shear": ("N", "<="),
    "peak pad restraint torsion": ("Nm", "<="),
    "friction to thrust ratio": ("1", ">="),
    "resistance to overturning ratio": ("1", ">="),
    "modal mass fraction": ("1", ">="),
    "first natural frequency": ("Hz", ">="),
    "minimum selected spatial buckling factor": ("1", ">="),
    "inertial model mass": ("kg", "<="),
    "modal X mass fraction": ("1", ">="),
    "modal Y mass fraction": ("1", ">="),
    "modal Z mass fraction": ("1", ">="),
    "peak relative probe displacement": ("m", "<="),
    "peak absolute probe acceleration": ("m/s^2", "<="),
    "peak dynamic base action": ("N", "<="),
    "peak dynamic base moment": ("Nm", "<="),
    "peak dynamic section force": ("N", "<="),
    "peak dynamic section moment": ("Nm", "<="),
    "peak dynamic difference ratio": ("1", "<="),
    "peak spectral base action": ("N", "<="),
    "peak spectral probe displacement": ("m", "<="),
    "peak spectral difference ratio": ("1", "<="),
    "peak spectral probe force": ("N", "<="),
    "peak spectral probe moment": ("Nm", "<="),
    "peak spectral support force component": ("N", "<="),
    "peak spectral support moment component": ("Nm", "<="),
    "minimum outer bar cover": ("m", ">="),
    "minimum bar clearance": ("m", ">="),
    "minimum inside bend radius": ("m", ">="),
    "minimum opening cover": ("m", ">="),
    "maximum bar length": ("m", "<="),
    "minimum net knee edge": ("m", ">="),
    "peak bolt shear": ("N", "<="),
    "peak nominal bolt bearing": ("Pa", "<="),
    "peak weld throat stress": ("Pa", "<="),
    "peak weld interaction ratio": ("1", "<="),
    "minimum rafter plate edge": ("m", ">="),
    "minimum knee hardware gap": ("m", ">="),
    "minimum bolt clearance inside column": ("m", ">="),
    "minimum stiffener clearance to web": ("m", ">="),
    "absolute storey drift ratio": ("1", "<="),
    "absolute eave longitudinal displacement": ("m", "<="),
    "absolute base longitudinal force": ("N", "<="),
    "absolute link axial force": ("N", "<="),
    "peak nodal translation": ("m", "<="),
    "peak support force resultant": ("N", "<="),
    "peak support moment resultant": ("Nm", "<="),
    "peak shell tie force": ("N", "<="),
    "peak shell tie moment": ("Nm", "<="),
    "peak elastic tie slip": ("m", "<="),
    "trial roof mass": ("kg", "<="),
    "peak frame roof force": ("N", "<="),
    "peak transverse panel displacement": ("m", "<="),
    "peak layer direction 1 stress": ("Pa", "<="),
    "peak layer direction 2 stress": ("Pa", "<="),
    "peak layer in-plane shear": ("Pa", "<="),
    "peak absolute profile normal stress": ("Pa", "<="),
    "peak circular torsion shear": ("Pa", "<="),
    "peak selected beam movement": ("m", "<="),
    "peak transverse shear strain": ("1", "<="),
    "peak selected axial force": ("N", "<="),
    "peak selected torsional moment": ("Nm", "<="),
    "peak selected shear force": ("N", "<="),
    "peak selected bending moment": ("Nm", "<="),
    "selected member mass": ("kg", "<="),
    "trimmed frame mass": ("kg", "<="),
    "assembly conflict pairs": ("count", "<="),
    "minimum clear ridge gap": ("m", ">="),
    "minimum link envelope clearance": ("m", ">="),
    "maximum link end cut": ("m", "<="),
    "unresolved link ends": ("count", "<="),
    "selected member weight": ("N", "<="),
    "peak nodal vertical change under member weight": ("m", "<="),
    "peak thermal displacement change": ("m", "<="),
    "peak thermal support force change": ("N", "<="),
    "peak thermal support moment change": ("Nm", "<="),
    "peak nonlinear translation change": ("m", "<="),
    "peak element chord strain": ("1", "<="),
    "peak brace force change": ("N", "<="),
    "peak brace free travel": ("m", "<="),
    "peak brace displacement change": ("m", "<="),
    "slack link count": ("count", "<="),
    "peak beam movement to span ratio": ("1", "<="),
    "peak supplied deflection ratio": ("1", "<="),
    "peak supplied interaction ratio": ("1", "<="),
    "peak bolt tension": ("N", "<="),
    "peak plate contact pressure": ("Pa", "<="),
    "peak gross plate bending stress": ("Pa", "<="),
    "peak flexible plate movement": ("m", "<="),
    "peak bolt tension change": ("N", "<="),
    "peak mean bolt head pressure": ("Pa", "<="),
    "plate contact pressure bound": ("Pa", "<="),
    "peak bolt interaction ratio": ("1", "<="),
    "solid tension bound": ("Pa", "<="),
    "solid compression bound": ("Pa", "<="),
    "solid equivalent stress bound": ("Pa", "<="),
    "solid elastic strain bound": ("1", "<="),
    "solid displacement bound": ("m", "<="),
    "peak column patch tension": ("Pa", "<="),
    "elastic pad pressure bound": ("Pa", "<="),
    "elastic pad opening bound": ("m", "<="),
    "minimum elastic contact fraction": ("1", ">="),
    "elastic pad pressure change bound": ("Pa", "<="),
    "contact integration force discrepancy": ("N", "<="),
    "peak column force change": ("N", "<="),
    "peak column moment change": ("Nm", "<="),
    "peak vertical patch movement": ("m", "<="),
    "physical support conflict count": ("count", "<="),
    "footing steel mass": ("kg", "<="),
    "minimum bar length beyond cut": ("m", ">="),
    "footing section vertical shear": ("N", "<="),
    "footing section flexure": ("Nm", "<="),
    "footing section torsion": ("Nm", "<="),
    "footing bar tension": ("Pa", "<="),
    "footing bar compression": ("Pa", "<="),
    "footing concrete tension": ("Pa", "<="),
    "footing concrete compression": ("Pa", "<="),
    "no-tension model bar tension": ("Pa", "<="),
    "no-tension model bar compression": ("Pa", "<="),
    "no-tension model concrete compression": ("Pa", "<="),
    "no-tension model absolute strain": ("1", "<="),
    "no-tension model curvature": ("1/m", "<="),
    "no-tension model curvature change": ("1/m", "<="),
    "minimum base hardware margin": ("m", ">="),
    "base hardware mass": ("kg", "<="),
    "peak base rod tension": ("N", "<="),
    "peak base rod shear": ("N", "<="),
    "peak base hole bearing": ("Pa", "<="),
    "peak base contact pressure": ("Pa", "<="),
    "peak base rod interaction": ("1", "<="),
    "base grid review count": ("count", "<="),
}


def _plan(study, basis, criteria):
    _keys(study, ("operation", "source", "revision", "input"))
    for key in ("operation", "source", "revision"):
        _label(study[key], key)
    if study["operation"] not in _OPERATIONS:
        raise AnalysisError("No project measurements for this calculation")
    data = study["input"]
    if not isinstance(data, dict):
        raise AnalysisError("Expected a study input map")
    metadata = assess_basis({"design_basis": basis})
    if metadata["status"] != "documented":
        raise AnalysisError("Complete the design basis before a measurement review")
    source = study
    if (source["operation"] in ("flexible_plate","warehouse_base_flexure") and isinstance(data.get("study"),dict)
            and data["study"].get("operation")=="warehouse_base_plates"):
        source=data["study"]
        _keys(source,("operation","source","input","revision"))
        data=source["input"]
        if not isinstance(data,dict) or source["revision"]!=study["revision"]:
            raise AnalysisError("Confirm the base flexure source and revision")
    if source["operation"]=="warehouse_base_plates":
        from ._analysis_base_plates import _origin
        frame=_origin(data.get("frame"),("warehouse_link_clearance","warehouse_joint_assembly","portal_knee_welds"))
        source=_origin(data.get("foundation"),("warehouse_footing_sections","warehouse_soil_cases","warehouse_footings"))
        if fingerprint(frame)!=fingerprint(source) or study["revision"]!=source["revision"]:
            raise AnalysisError("Confirm a single revision and frame for the base plate review")
        data=source["input"]
        if not isinstance(data,dict):
            raise AnalysisError("Expected an underlying warehouse input map")
    for _ in range(4):
        if source["operation"] not in ("member_capacity", "member_actions", "member_deflection", "portal_knee_actions",
                                       "portal_knee_welds", "warehouse_joint_assembly", "warehouse_link_clearance",
                                       "warehouse_footings", "warehouse_roof", "member_weight", "spatial_cases",
                                       "spatial_modal", "spatial_buckling", "spatial_thermal", "spatial_corotational", "spatial_bracing", "flexible_plate",
                                       "warehouse_pad_solid", "warehouse_pad_contact", "warehouse_soil_frame", "warehouse_soil_cases",
                                       "warehouse_footing_sections", "warehouse_cracked_sections", "cracked_section"):
            break
        source = data.get("study")
        _keys(source, ("operation", "source", "revision", "input"))
        data = source["input"]
        if not isinstance(data, dict):
            raise AnalysisError("The underlying calculation requires a study input map")
    params = data.get("params")
    if isinstance(params, dict) and "design_basis" in params and params["design_basis"] != basis:
        raise AnalysisError("The study and criterion design bases differ")
    if source["operation"] in ("portal_pressures", "seismic_spectrum", "seismic_history", "warehouse_space",
                               "spatial_spectrum", "spatial_history"):
        context = data.get("context")
        if not isinstance(context, dict) or context.get("site") != basis["site"]:
            raise AnalysisError("The action site and review site differ")
        if context.get("revision") != source["revision"]:
            raise AnalysisError("The action revision and study revision differ")
    if not isinstance(criteria, dict) or not 1 <= len(criteria) <= 64:
        raise AnalysisError("Select one to 64 local criteria for a study")
    try:
        book = RuleBook.restore(criteria)
    except RuleError as error:
        raise AnalysisError(str(error)) from error
    records = [entry["rule"] for entry in criteria.values()]
    if len({v["id"] for v in records}) != len(records):
        raise AnalysisError("Select only one version of each criterion")
    identification = {
        "measurement_schema": _SCHEMA, "study_sha256": fingerprint(study),
        "basis_sha256": metadata["basis_sha256"], "rule_sha256": sorted(criteria),
    }
    plan = dict(identification, plan_sha256=fingerprint(identification),
                operation=study["operation"], study_revision=study["revision"],
                study_source=study["source"], review_required=True, issue_allowed=False)
    return plan, book


def criterion_plan(study, basis, criteria):
    """Identify proposed inputs. This step checks no result and grants no approval."""
    return _plan(study, basis, criteria)[0]


def _measurements(operation, result):
    """For each metric give one governing magnitude, object and case."""
    values, issues = {}, {}

    def add(metric, value, obj, case="static"):
        if value is None or value < 0:
            issues[metric] = "A required magnitude is unavailable"
            return
        limit = _METRICS[metric][1]
        old = values.get(metric)
        if old is None or (value > old[0] if limit == "<=" else value < old[0]):
            values[metric] = (value, obj, case)

    def shear(frame, case):
        metric = "peak transverse shear strain"
        for uid, row in sorted(frame["members"].items()):
            if row["kind"] == "truss":
                continue
            if "shear" not in row:
                issues[metric] = "Explicit effective areas are required for every frame member"
                return
            # The force vector is affine in x. Its norm is convex.
            for end in (row["stations"][0], row["stations"][-1]):
                add(metric, math.hypot(*end["shear_strain_local_yz"]), uid, case)

    def pad(row, uid):
        if row.get("status") == "blocked":
            for key in ("peak pad pressure", "minimum contact fraction"):
                issues[key] = uid + " • " + row["reason"]
            return
        add("peak pad pressure", row["max_pressure_Pa"], uid)
        add("minimum contact fraction", row["contact_fraction"], uid)

    if operation == "warehouse":
        if result["status"] != "calculated":
            raise AnalysisError("The portal calculation is blocked. " +
                                ", ".join(result["missing"] + result["issues"]))
        frame = result["results"]
        add("absolute ridge deflection", abs(result["summary"]["ridge_vertical_m"]), "ridge", "gravity")
        for uid in ("left_eave", "right_eave"):
            add("absolute eave transverse displacement", abs(frame["displacements"][uid][0]), uid, "gravity")
        for uid, (x, y, moment) in sorted(frame["reactions"].items()):
            add("absolute base transverse force", abs(x), uid, "gravity")
            add("absolute base vertical force", abs(y), uid, "gravity")
            add("absolute base moment", abs(moment), uid, "gravity")
    elif operation == "portal_pressures":
        mapping = {
            "ridge_vertical_m": "absolute ridge deflection",
            "eave_transverse_m": "absolute eave transverse displacement",
            "base_transverse_N": "absolute base transverse force",
            "base_vertical_N": "absolute base vertical force",
            "base_moment_Nm": "absolute base moment",
        }
        for key, metric in mapping.items():
            for side in ("min", "max"):
                row = result["extremes"][key][side]
                add(metric, abs(row["value"]), row["frame"]+"/"+row["node"], row["combination"])
    elif operation == "spatial_buckling":
        metric="minimum selected spatial buckling factor"
        for name,row in result["results"].items():
            refinements=row.get("refinement",{})
            if row["status"]!="calculated":
                issues[metric]=name+" | "+row["reason"]
            elif (not refinements.get("two_successive_changes_within_tolerance") or
                    not any(1 in q["ranks"] for q in refinements["series"][-1]["comparison"]["groups"].values())):
                issues[metric]=name+" requires two satisfactory comparisons for the first mode"
            else:
                add(metric,row["critical_factor"],name,row["path"]["reference"])
    elif operation == "spatial_modal":
        add("first natural frequency", result["modes"][0]["frequency_Hz"], "structure", "mode 1")
        add("inertial model mass", result["basis"]["total_mass_kg"], "structure", "mass model")
        for key, value in zip("XYZ", result["accessible_fraction"]):
            metric = "modal "+key+" mass fraction"
            if value is None:
                issues[metric] = "The selected direction has no resolved accessible mass"
            else:
                add(metric,value,key,"first "+str(len(result["modes"]))+" modes")
    elif operation == "member_actions":
        for uid, member in sorted(result["members"].items()):
            for key, metric in (("axial_N","peak selected axial force"),
                                ("torsion_Nm","peak selected torsional moment")):
                if key in member["diagrams"]:
                    peak = member["diagrams"][key]["absolute_peak"]
                    add(metric,abs(peak["value"]),uid,peak["case"])
            for key,metric in (("shear_N","peak selected shear force"),
                               ("bending_Nm","peak selected bending moment")):
                if key in member["resultants"]:
                    peak = member["resultants"][key]
                    add(metric,peak["value"],uid,peak["case"])
    elif operation == "member_weight":
        basis = result["basis"]
        add("selected member mass", basis["total_mass_kg"], result["case_id"], "unfactored")
        add("selected member weight", basis["total_weight_N"], result["case_id"], "unfactored")
        for key, change in result["changes"].items():
            row = change["maximum_nodal_vertical_change"]
            add("peak nodal vertical change under member weight", abs(row["signed_m"]), row["node"], key)
    elif operation == "spatial_cases":
        for case, record in sorted(result["combinations"].items()):
            step = record["results"]
            shear(step, case)
            for uid, u in sorted(step["displacements"].items()):
                add("peak nodal translation", math.hypot(*u[:3]), uid, case)
            for uid, r in sorted(step["reactions"].items()):
                add("peak support force resultant", math.hypot(*r[:3]), uid, case)
                add("peak support moment resultant", math.hypot(*r[3:]), uid, case)
    elif operation in ("cracked_section","warehouse_cracked_sections"):
        if (operation=="cracked_section" and not result["within_strain_bound"] or
                operation=="warehouse_cracked_sections" and result["status"]!="calculated"):
            return {},{name:"Resolve section equilibrium and strain range before the comparison." for name in _METRICS}
        if operation=="cracked_section":
            host=result["compression"]["host_id"]
            add("no-tension model bar tension",max(0.,result["maximum_bar_Pa"]),result["maximum_bar"])
            add("no-tension model bar compression",max(0.,-result["minimum_bar_Pa"]),result["minimum_bar"])
            add("no-tension model concrete compression",max(0.,-result["compression"]["minimum_Pa"]),host)
            add("no-tension model absolute strain",result["greatest_absolute_strain"],host)
            add("no-tension model curvature",math.hypot(*result["strain_curvature"][1:]),host)
            add("no-tension model curvature change",result["comparison"]["curvature_change_per_m"],host)
        else:
            for name,title in (("bar_tension_Pa","bar tension"),("bar_compression_Pa","bar compression"),
                               ("concrete_compression_Pa","concrete compression"),("absolute_strain","absolute strain"),
                               ("curvature_per_m","curvature"),("curvature_change_per_m","curvature change")):
                row=result["peaks"][name]
                add("no-tension model "+title,row["value"],row.get("bar_id",row["footing_id"]),row["case"]+" / "+row["cut"])
    elif operation=="warehouse_footing_sections":
        if result["status"]!="calculated":
            return {},{name:"Resolve incomplete support and section checks." for name in _METRICS}
        b=result["basis"]
        add("footing steel mass",b["steel_mass_kg"],"all footings","bar layout")
        for key,info in b["supports"].items():
            uid=info["id"]
            for name,layer in info["schedule"].items():
                add("minimum outer bar cover",layer["minimum_cover_m"],uid,name)
                add("maximum bar length",layer["cut_length_m"],uid,name)
            gap=info["minimum_bar_gap"]
            if gap is not None:
                add("minimum bar clearance",gap["measured_m"],uid,gap["first"]+" / "+gap["second"])
            for cut,row in info["sections"].items():
                add("minimum bar length beyond cut",row["minimum_outboard_m"],uid,cut)
        for name,metric in (("vertical_shear_N","footing section vertical shear"),
                            ("flexure_Nm","footing section flexure"),("torsion_Nm","footing section torsion"),
                            ("bar_tension_Pa","footing bar tension"),("bar_compression_Pa","footing bar compression"),
                            ("host_tension_Pa","footing concrete tension"),("host_compression_Pa","footing concrete compression")):
            row=result["peaks"][name]
            add(metric,row["value"],row.get("bar_id",row["footing_id"]),row["case"]+" / "+row["cut"])
    elif operation=="warehouse_soil_cases":
        if result["blocked"]:
            reason="Resolve all blocked combinations. "+", ".join(result["blocked"])
            return {},{metric:reason for metric in _METRICS}
        observations,missing=_measurements("warehouse_space",result)
        issues.update(missing)
        for metric,(value,obj,case) in observations.items():
            add(metric,value,obj,case)
        if "support_contacts" in result:
            add("physical support conflict count",len(result["support_contacts"]),
                result["detail_model"]["project_id"],"gross geometry")
        for case,row in sorted(result["combinations"].items()):
            sample=dict(basis=dict(combination=case),frame=row["results"],footings=row["footings"])
            observations,missing=_measurements("warehouse_soil_frame",sample)
            issues.update(missing)
            for metric,(value,obj,name) in observations.items():
                add(metric,value,obj,name)
    elif operation=="warehouse_soil_frame":
        case=result["basis"]["combination"]
        observations,missing=_measurements("space_frame",result["frame"])
        issues.update(missing)
        for metric,(value,uid,_) in observations.items():
            add(metric,value,uid,case)
        for uid,u in sorted(result["frame"]["displacements"].items()):
            if uid.endswith("/ridge"):
                add("absolute ridge deflection",abs(u[2]),uid,case)
            if uid.endswith("_eave"):
                add("absolute eave longitudinal displacement",abs(u[0]),uid,case)
                add("absolute eave transverse displacement",abs(u[1]),uid,case)
        for key,row in sorted(result["footings"].items()):
            uid=row["id"]
            basis=dict(physical=dict(id=uid),selection=dict(combination=case),
                       peak_top_tension_Pa=row["peak_top_tension_Pa"])
            projected=dict(basis=basis,peaks=row["peaks"],contact=row["contact"],comparison=row)
            observations,missing=_measurements("warehouse_pad_contact",projected)
            issues.update(missing)
            for metric,(value,obj,_) in observations.items():
                add(metric,value,obj,case)
            add("peak column force change",math.hypot(*row["column_change_N_Nm"][:3]),uid,case)
            add("peak column moment change",math.hypot(*row["column_change_N_Nm"][3:]),uid,case)
            add("peak vertical patch movement",abs(row["patch_movement_m_rad"][2]),uid,case)
            for axis,value in zip(("longitudinal","transverse","vertical"),row["column_reaction_N_Nm"][:3]):
                add("absolute base "+axis+" force",abs(value),key,case)
    elif operation in ("warehouse_space", "warehouse_footings"):
        mapping = {
            "ridge_vertical_m": "absolute ridge deflection",
            "eave_transverse_m": "absolute eave transverse displacement",
            "eave_longitudinal_m": "absolute eave longitudinal displacement",
            "base_fx_N": "absolute base longitudinal force",
            "base_fy_N": "absolute base transverse force",
            "base_fz_N": "absolute base vertical force",
            "link_axial_N": "absolute link axial force",
        }
        if operation == "warehouse_footings":
            if result["blocked"]:
                reason = "Resolve all blocked combinations. " + ", ".join(result["blocked"])
                return {}, {metric: reason for metric in _METRICS}
            for case,row in sorted(result["combinations"].items()):
                for pad in row["footings"].values():
                    uid = pad["id"]
                    add("peak pad pressure", pad["max_pressure_Pa"], uid, case)
                    add("minimum contact fraction", pad["contact_fraction"], uid, case)
                    add("peak vertical footing movement", abs(pad["centre_settlement_m"]), uid, case)
                    add("peak pad restraint shear", math.hypot(*pad["ground_resultant"][:2]), uid, case)
                    add("peak pad restraint torsion", abs(pad["ground_resultant"][5]), uid, case)
        elif "physical" in result["basis"]:
            physical=result["basis"]["physical"]
            add("selected member mass",physical["total_mass_kg"],"warehouse frame","gross geometry")
            for member,record in sorted(result["normal_extrema"].items()):
                peak=record["absolute_peak"]
                add("peak absolute profile normal stress",abs(peak["normal_Pa"]),member,
                    f"{peak['case']} / {peak['fibre']} at {peak['x_m']:.8g} m")
        for case, row in sorted(result["combinations"].items()):
            shear(row["results"], case)
        for key, metric in mapping.items():
            for row in result["extremes"].get(key, {}).values():
                add(metric, abs(row["value"]), row["object_id"], row["combination"])
    elif operation=="spatial_corotational":
        for step in result["steps"]:
            case=result["basis"]["combination"]+" / increment "+str(step["increment"])
            for uid,v in step["displacements"].items():
                add("peak nodal translation",math.hypot(*v),uid,case)
            for uid,v in step["reactions"].items():
                add("peak support force resultant",math.hypot(*v[:3]),uid,case)
                add("peak support moment resultant",math.hypot(*v[3:]),uid,case)
            for uid,row in step["members"].items():
                add("peak element chord strain",abs(row["axial_strain"]),uid,case)
        change=result["comparison_to_linear"]
        add("peak nonlinear translation change",change["largest_change_m"],change["largest_change_node"],case)
    elif operation=="spatial_bracing":
        case=result["basis"]["combination"]
        observations,missing=_measurements("space_frame",result)
        issues.update(missing)
        for metric,(value,obj,_) in observations.items():
            add(metric,value,obj,case)
        for uid,link in result["links"].items():
            add("peak brace force change",abs(link["change_N"]),uid,case)
            if "unused_travel_m" in link:
                add("peak brace free travel",link["unused_travel_m"],uid,case)
        for uid,vector in result["change_from_mechanical"]["displacements"].items():
            add("peak brace displacement change",math.hypot(*vector[:3]),uid,case)
        add("slack link count",result["checks"]["state_counts"]["slack"],"one-way links",case)
    elif operation=="spatial_thermal":
        case=result["basis"]["combination"]
        observations,missing=_measurements("space_frame",result)
        issues.update(missing)
        for metric,(value,obj,_) in observations.items():
            add(metric,value,obj,case)
        change=result["change_from_mechanical"]
        for uid,u in change["displacements"].items():
            add("peak thermal displacement change",math.hypot(*u[:3]),uid,case)
        for uid,r in change["reactions"].items():
            add("peak thermal support force change",math.hypot(*r[:3]),uid,case)
            add("peak thermal support moment change",math.hypot(*r[3:]),uid,case)
    elif operation in ("frame", "space_frame", "profile_frame", "nonlinear_frame", "nonlinear_truss"):
        dimension = 3 if operation in ("space_frame", "profile_frame") else 2
        if dimension == 3:
            shear(result, "static")
        if operation == "profile_frame":
            for member, record in sorted(result["normal_extrema"].items()):
                if "outer_torsion_shear_Pa" in record:
                    add("peak circular torsion shear",abs(record["outer_torsion_shear_Pa"]),member,"outer circle")
                peak = record["absolute_peak"]
                add("peak absolute profile normal stress", abs(peak["normal_Pa"]), member,
                    f"{peak['fibre']} at {peak['x_m']:.8g} m")
        for index, step in enumerate(result.get("steps", [result]), 1):
            case = f"increment {index}" if "steps" in result else "static"
            for uid, u in sorted(step["displacements"].items()):
                add("peak nodal translation", math.hypot(*u[:dimension]), uid, case)
            for uid, r in sorted(step["reactions"].items()):
                add("peak support force resultant", math.hypot(*r[:dimension]), uid, case)
                if operation != "nonlinear_truss":
                    add("peak support moment resultant", math.hypot(*r[dimension:]), uid, case)
    elif operation=="warehouse_roof":
        case=result["combination"]
        observations,missing=_measurements("shell_frame",result)
        issues.update(missing)
        for metric,(value,obj,detail) in observations.items():
            add(metric,value,obj,case+" / "+detail)
        add("trial roof mass",result["roof_basis"]["total_mass_kg"],"trial layers",case)
        for uid,forces in result["transfer"]["frame_resultants_N_Nm"].items():
            add("peak frame roof force",math.hypot(*forces[:3]),uid,case)
        for uid,row in result["frame_translations"].items():
            if uid.endswith("/ridge"):
                add("absolute ridge deflection",abs(row["coupled_m"][2]),uid,case)
            if uid.endswith("_eave"):
                add("absolute eave transverse displacement",abs(row["coupled_m"][1]),uid,case)
                add("absolute eave longitudinal displacement",abs(row["coupled_m"][0]),uid,case)
        for uid,r in result["frame"]["reactions"].items():
            for direction,value in zip(("longitudinal","transverse","vertical"),r):
                add("absolute base "+direction+" force",abs(value),uid,case)
        for uid,row in result["frame"]["members"].items():
            if row["kind"]=="truss":
                add("absolute link axial force",abs(row["stations"][0]["axial_N"]),uid,case)
        for uid,record in result.get("normal_extrema",{}).items():
            peak=record["absolute_peak"]
            add("peak absolute profile normal stress",abs(peak["normal_Pa"]),uid,
                f"{case} / {peak['fibre']} at {peak['x_m']:.8g} m")
    elif operation=="shell_frame":
        if "peak_slip" in result:
            peak=result["peak_slip"]
            add("peak elastic tie slip",peak["magnitude_m"],peak["shell_node"]+" to "+peak["frame_node"])
        for component,method in (("frame","space_frame"),("shell","folded_shell")):
            observations,missing=_measurements(method,result[component])
            issues.update(missing)
            for metric,(value,obj,case) in observations.items():
                if component=="shell":
                    metric={"peak support force resultant":"peak shell tie force",
                            "peak support moment resultant":"peak shell tie moment"}.get(metric,metric)
                add(metric,value,component+"/"+obj,case)
    elif operation in ("laminated_panel","folded_shell"):
        if operation=="folded_shell":
            item=result["peak_translation"]
            add("peak nodal translation",item["magnitude_m"],item["node"])
            for uid,r in result["reactions"].items():
                add("peak support force resultant",math.hypot(*r[:3]),uid)
                add("peak support moment resultant",math.hypot(*r[3:]),uid)
        peak = result["peak_transverse"]
        add("peak transverse panel displacement", abs(peak["signed_m"]), peak["node"])
        for k,metric in (("normal_1_Pa","peak layer direction 1 stress"),
                         ("normal_2_Pa","peak layer direction 2 stress"),("shear_12_Pa","peak layer in-plane shear")):
            row = result["peaks"][k]
            add(metric, abs(row["signed_Pa"]), row["element"]+"/"+row["layer"], row["node"]+"/"+row["face"])
    elif operation == "member_capacity":
        metric = "peak supplied interaction ratio"
        if result["complete_coverage"]:
            row = result["governing"]
            add(metric, row["ratio"], row["member"], row["case"])
        else:
            issues[metric] = "Some source members have no supplied domain"
    elif operation == "pad_contact":
        pad(result, "pad")
    elif operation == "portal_contact":
        for uid, row in sorted(result["bases"].items()):
            pad(row["bearing"], uid)
    elif operation == "retaining_wall":
        pad(result["bearing"], "wall base")
        for key in ("resistance_to_overturning_ratio", "friction_to_thrust_ratio"):
            add(key.replace("_", " "), result[key], "wall strip")
    elif operation == "seismic_history":
        probe = result["probe"]["node"] + "/" + result["probe"]["axis"]
        fields = (
            ("peak relative probe displacement", "relative_displacement_m", probe),
            ("peak absolute probe acceleration", "absolute_acceleration_m_s2", probe),
            ("peak dynamic base action", "base_reaction_N", result["basis"]["direction"]),
        )
        for metric, key, uid in fields:
            if not result["two_successive_changes_within_tolerance"]:
                issues[metric] = "Two successive time refinements within tolerance remain unverified"
            else:
                peak = result["peaks"][key]
                add(metric, peak["magnitude"], uid, str(peak["time_s"]) + " s")
    elif operation == "spatial_history":
        mapping={"movement_m":"peak relative probe displacement",
                 "acceleration_m_s2":"peak absolute probe acceleration",
                 "force_N":"peak dynamic section force","moment_Nm":"peak dynamic section moment"}
        for key,row in result["channels"].items():
            peak=row["peak"]
            case=str(peak["time_s"])+" s"
            if key in ("base/force","base/moment"):
                metric="peak dynamic base action" if key=="base/force" else "peak dynamic base moment"
                add(metric,peak["magnitude"],key,case)
            elif row["probe"] is not None:
                uid=row["probe"]
                spec=result["probes"][uid]
                add(mapping[row["quantity"]],peak["magnitude"],uid,case)
                if spec["kind"]=="difference":
                    add("peak dynamic difference ratio",peak["magnitude"]/spec["reference_length_m"],uid,case)
        if not result["two_successive_changes_within_tolerance"]:
            for metric in values:
                issues[metric]="Two successive time refinements within tolerance remain unverified"
    elif operation == "spatial_spectrum":
        peaks=[]
        for name,row in result["directions"].items():
            add("modal mass fraction",row["mass_fraction"],name,result["combination"])
            peak=row["absolute_peaks"]
            add("peak spectral base action",peak["base_along_input_N"],name,result["combination"])
            peaks.append((name,peak))
        if result["combined_peaks"]:
            peaks.append(("directional SRSS",result["combined_peaks"]))
        for case,peak in peaks:
            for name,record in peak["probes"].items():
                dimension={"m":"displacement","N":"force","Nm":"moment"}[record["unit"]]
                add("peak spectral probe "+dimension,record["value"],name,case)
                if "ratio" in record:
                    add("peak spectral difference ratio",record["ratio"],name,case)
            for uid,v in peak["reactions"].items():
                for key,val in zip(("Fx","Fy","Fz","Mx","My","Mz"),v):
                    if val is not None:
                        kind="force" if key.startswith("F") else "moment"
                        add("peak spectral support "+kind+" component",val,uid+"/"+key,case)
        if not result["mass_targets_reached"]:
            for metric in values:
                if metric!="modal mass fraction":
                    issues[metric]="Review missing mass before using the spectral response"
    elif operation == "seismic_spectrum":
        axis, case = result["basis"]["direction"], result["combination"]
        add("modal mass fraction", result["mass_fraction"], axis, case)
        add("peak spectral base action", result["absolute_peaks"]["base_reaction_N"], axis, case)
    elif operation == "braced_bays":
        for case, rec in sorted(result["cases"].items()):
            for uid, row in sorted(rec["storey_drift"].items()):
                add("absolute storey drift ratio", abs(row["signed_ratio"]), uid, case)
    elif operation in ("straight_reinforcement", "bent_reinforcement", "reinforcement_cage"):
        if result["status"] == "geometry_conflict":
            raise AnalysisError("Resolve bar geometry conflicts before criterion review")
        for uid, row in sorted(result["schedule"].items()):
            add("minimum outer bar cover", row["minimum_cover_m"], uid, "layout")
            add("maximum bar length", row["cut_length_m"], uid, "layout")
            if row.get("minimum_inside_radius_m") is not None:
                add("minimum inside bend radius", row["minimum_inside_radius_m"], uid, "layout")
        for key, metric in (("minimum_bar_gap", "minimum bar clearance"),
                            ("minimum_opening_cover", "minimum opening cover")):
            gap = result.get(key)
            if gap is not None:
                add(metric, gap["measured_m"], gap["first"]+"/"+gap["second"], "layout")
    elif operation == "portal_knees":
        for uid, row in sorted(result["joints"].items()):
            add("minimum net knee edge", row["net_edge_min_m"], uid, "layout")
    elif operation == "bolt_group":
        for uid, row in sorted(result["bolts"].items()):
            add("peak bolt shear", row["resultant_N"], uid)
            add("peak nominal bolt bearing", row["nominal_bearing_Pa"], uid)
    elif operation in ("quadratic_solid","warehouse_pad_solid","foundation_contact","warehouse_pad_contact"):
        key,case="solid","static"
        if operation in ("warehouse_pad_solid","warehouse_pad_contact"):
            basis=result["basis"]
            key=basis["physical"]["id"]
            case=basis["selection"]["combination"]
            add("peak column patch tension",basis["peak_top_tension_Pa"],key,case)
        if operation in ("foundation_contact","warehouse_pad_contact"):
            contact=result["contact"]
            add("elastic pad pressure bound",contact["pressure_upper_Pa"],key,case)
            add("elastic pad opening bound",contact["opening_upper_m"],key,case)
            add("minimum elastic contact fraction",contact["contact_fraction"],key,case)
            for row in contact["integration"]["checks"]:
                add("contact integration force discrepancy",row["changes"]["normal_force_N"],
                    key+"/outer-"+row["outer_axis"],case)
            if operation=="warehouse_pad_contact":
                diff=result["comparison"]
                change=max(abs(diff["pressure_change_lower_Pa"]),abs(diff["pressure_change_upper_Pa"]))
                add("elastic pad pressure change bound",change,key,case)
        for name,metric in (("tension_Pa","solid tension bound"),
                            ("compression_Pa","solid compression bound"),
                            ("von_mises_Pa","solid equivalent stress bound"),
                            ("absolute_principal_strain","solid elastic strain bound"),
                            ("movement_m","solid displacement bound")):
            row=result["peaks"][name]
            add(metric,row["upper"],key+"/brick-"+str(row["upper_cell"]),case)
    elif operation=="flexible_plate":
        app=result["basis"]["application"]
        joint=app.get("joint",result["basis"].get("plate_id","plate"))
        case=app.get("combination","static")+" x "+str(app["action_factor"])
        for uid,row in result["bolts"].items():
            add("peak bolt tension",row["tension_N"],uid,case)
            add("peak bolt tension change",abs(row["change_N"]),uid,case)
            add("peak bolt shear",math.hypot(*row["rigid_shear_xy_N"]),uid,case)
            add("peak mean bolt head pressure",row["mean_head_pressure_Pa"],uid,case)
        add("peak gross plate bending stress",result["plate"]["peak_bending_Pa"],joint,case)
        add("peak flexible plate movement",result["response"]["peak_abs_w_m"],joint,case)
        add("plate contact pressure bound",result["contact"]["pressure_upper_Pa"],joint,case)
        if result["contact"]["pressure_gap_Pa"]==0.:
            add("peak plate contact pressure",result["contact"]["pressure_upper_Pa"],joint,case)
        else:
            issues["peak plate contact pressure"]="Unresolved pressure near a bore. Review the pressure interval."
    elif operation in ("end_plate","portal_knee_actions"):
        names = dict(tension_N="peak bolt tension", shear_N="peak bolt shear",
                     nominal_hole_bearing_Pa="peak nominal bolt bearing",
                     interaction_ratio="peak bolt interaction ratio")
        cases = result.get("responses", {"plate":{"static":dict(result,status="calculated")}})
        for node, records in sorted(cases.items()):
            for case, row in sorted(records.items()):
                if row["status"] == "blocked":
                    for key in (*names.values(), "peak plate contact pressure"):
                        issues[key] = "Unresolved contact or missing spring data at " + node + " / " + case
                    continue
                add("peak plate contact pressure", row["normal"]["max_pressure_Pa"], node, case)
                for key, metric in names.items():
                    peak = row["peaks"].get(key)
                    if peak is None:
                        issues[metric] = "No external limits for " + node + " / " + case
                    else:
                        add(metric, peak["value"], peak["bolt"], case)
    elif operation == "member_deflection":
        for label,check in sorted(result["checks"].items()):
            for name,row in sorted(check["responses"].items()):
                case = label+"/"+name
                uid = row["absolute_peak"]["member"]
                add("peak selected beam movement",row["peak_m"],uid,case)
                add("peak beam movement to span ratio",row["span_fraction"],uid,case)
                if row["status"] in ("unassessed","search_tolerance_overlap"):
                    issues["peak supplied deflection ratio"] = "Missing or unresolved movement limit at "+case
                else:
                    add("peak supplied deflection ratio",row["criterion_ratio"],uid,case)
    elif operation == "weld_group":
        for uid, row in sorted(result["welds"].items()):
            add("peak weld throat stress", row["peak_Pa"], uid)
    elif operation=="warehouse_base_flexure":
        if result["status"]!="calculated":
            return {},{metric:"Resolve all blocked base flexure studies" for metric in _METRICS}
        source=result["basis"]
        add("base grid review count",len(result["grid_review"]),source["model_sha256"],"all plate trials")
        for case,rows in result["combinations"].items():
            for key,row in rows.items():
                case_label=case+" x "+str(source["action_factor"])
                for uid,bolt in row["bolts"].items():
                    add("peak bolt tension",bolt["tension_N"],uid,case_label)
                    add("peak bolt tension change",abs(bolt["change_N"]),uid,case_label)
                    add("peak mean bolt head pressure",bolt["mean_head_pressure_Pa"],uid,case_label)
                    add("peak bolt shear",bolt["shear_N"],uid,case_label)
                    add("peak nominal bolt bearing",bolt["nominal_hole_bearing_Pa"],uid,case_label)
                    if "interaction_ratio" in bolt:
                        add("peak bolt interaction ratio",bolt["interaction_ratio"],uid,case_label)
                    else:
                        issues["peak bolt interaction ratio"]="Provide the original rod force limits"
                plate=row["plate_id"]
                add("peak gross plate bending stress",row["peak_bending_Pa"],plate,case_label)
                add("peak flexible plate movement",row["peak_abs_w_m"],plate,case_label)
                add("plate contact pressure bound",row["pressure_upper_Pa"],plate,case_label)
    elif operation=="warehouse_base_plates":
        if result["status"]!="calculated":
            return {},{metric:"Resolve the anchor layout and all contact checks first" for metric in _METRICS}
        identifier=result["detail_model"]["project_id"]
        add("unresolved link ends",result["totals"]["unresolved_brace_ends"],identifier,"base trial")
        add("base hardware mass",result["totals"]["steel_added_kg"],identifier,"base trial")
        for row in result["basis"]["layouts"].values():
            add("minimum base hardware margin",row["margin_m"],row["plate_id"],"anchor layout")
        for name,metric in (("shear_N","peak base rod shear"),("tension_N","peak base rod tension"),
                            ("nominal_hole_bearing_Pa","peak base hole bearing"),("max_pressure_Pa","peak base contact pressure"),
                            ("interaction_ratio","peak base rod interaction")):
            entry=result["peaks"].get(name)
            if entry is None:
                issues[metric]="Give explicit tension, shear and interaction limits first"
            else:
                add(metric,entry["value"],entry["bolt"] or result["basis"]["layouts"][entry["support"]]["plate_id"],
                    entry["combination"])
    elif operation=="warehouse_link_clearance":
        if result["status"]=="calculated":
            uid=result["basis"]["project_id"]
            add("unresolved link ends",result["totals"]["connection_ends"],uid,"cut geometry")
            add("minimum link envelope clearance",result["clearance_bound_m"],uid,"projected bound")
            add("maximum link end cut",result["proof"]["maximum_cut_m"],uid,"cut geometry")
        else:
            for kind in ("minimum link envelope clearance","maximum link end cut","unresolved link ends"):
                issues[kind]="Resolve the blocked link geometry first"
    elif operation=="warehouse_joint_assembly":
        uid=result["basis"]["project_id"]
        add("trimmed frame mass",result["totals"]["trimmed_frame_kg"],uid,"cut geometry")
        add("assembly conflict pairs",result["contact"]["after"]["source_pairs"],uid,"cut geometry")
        add("minimum clear ridge gap",result["fit"]["ridge_gap_m"],uid,"cut geometry")
    elif operation in ("spatial_weld_group", "portal_knee_welds"):
        for field,metric in (("resultant_Pa","peak weld throat stress"),
                             ("interaction_ratio","peak weld interaction ratio")):
            peak = result["peaks"].get(field)
            if peak is None:
                issues[metric] = "No component stress limits for the weld group"
                continue
            uid = peak["weld"]
            if "joint" in peak:
                uid = result["basis"]["joints"][peak["joint"]]["beads"][uid]["id"]
            add(metric,peak["value"],uid,peak.get("case","static"))
        if operation=="portal_knee_welds":
            for uid,joint in sorted(result["basis"]["joints"].items()):
                add("minimum rafter plate edge",joint["min_plate_edge_m"],uid,"layout")
                add("minimum knee hardware gap",joint["min_hardware_gap_m"],uid+"-bolt-"+joint["bolt"],"layout")
    if operation in ("portal_knee_actions","portal_knee_welds"):
        for uid,joint in sorted(result["basis"]["joints"].items()):
            fit=joint.get("column_fit")
            if not fit:
                continue
            for tag,margin in sorted(fit["bolt_margins_m"].items()):
                add("minimum bolt clearance inside column",margin,uid+"-bolt-"+tag,"profile")
            for name,item in sorted(fit["stiffeners"].items()):
                if item["web_side_m"] is not None:
                    add("minimum stiffener clearance to web",item["web_side_m"],uid+"/"+name,"profile")
    return values, issues


def criterion_review(study, basis, criteria, plan_sha256):
    """Replay one source calculation, then evaluate every selected project limit."""
    from .analysis_studies import run_study

    plan, book = _plan(study, basis, criteria)
    if plan_sha256 != plan["plan_sha256"]:
        raise AnalysisError("Stale review plan. Reassess the source, basis and selected criteria")
    report = run_study(study)
    data = report["result"]
    operation = plan["operation"]
    values, issues = _measurements(operation, data)
    warnings = list(data.get("warnings", []))
    if data.get("energy_balance") == "roundoff_limited":
        warnings.append("Roundoff limits the relative strain energy comparison. Check the absolute residual.")
    if operation == "nonlinear_frame":
        refinement = data["refinement"]
        if not refinement or not refinement["two_successive_changes_within_tolerance"]:
            warnings.append("The frame displacement probe is absent or did not meet its refinement criterion.")
        warnings.append("Check local deformation, mesh size and load steps independently.")
    if operation == "spatial_buckling":
        warnings.append("Check the preload, reference scale and excluded instability mechanisms for each path.")
    if operation == "spatial_modal":
        warnings.append("Check the model mass, excluded products, mode count and mesh refinement.")
    if operation == "member_actions":
        warnings.append("Only the selected physical members and load combinations enter the action checks.")
        if data["omitted_cases"]:
            warnings.append("The selection excludes "+", ".join(data["omitted_cases"])+".")
    if operation == "warehouse":
        warnings.append("Wind blocked. " + data["wind"]["reason"])
    if operation in ("straight_reinforcement", "bent_reinforcement", "reinforcement_cage"):
        if operation != "straight_reinforcement":
            warnings.append("Bar and opening clearances use conservative path bounds. Check every bend independently.")
        if not data["stock_checked"]:
            warnings.append("No stock length comparison is available.")
        if data["overlength_layers"]:
            warnings.append("Stock length exceeded on " + ", ".join(data["overlength_layers"]))
    if operation in ("portal_contact", "retaining_wall"):
        rows = data["bases"] if operation == "portal_contact" else {"wall": data}
        for uid, row in sorted(rows.items()):
            if row["bearing"].get("status") == "blocked":
                warnings.append("Contact blocked at " + uid + ". " + row["bearing"]["reason"])
    digest = fingerprint(report)
    checks = {}
    counts = {"within criterion": 0, "outside criterion": 0, "blocked": 0}
    for pin in plan["rule_sha256"]:
        rule = criteria[pin]["rule"]
        metric = rule["metric"]
        try:
            if metric in issues:
                raise RuleError(issues[metric])
            if metric not in values:
                raise RuleError("This study does not measure the specified metric")
            unit, operator = _METRICS[metric]
            if rule["operator"] != operator:
                raise RuleError("Required comparison for this measurement is " + operator)
            value, uid, case = values[metric]
            observation = {
                "metric": metric, "value": value, "unit": unit, "object_id": uid,
                "case": case, "source": "results SHA-256 " + digest, "revision": study["revision"],
            }
            record = book.evaluate(pin, basis, observation)
            if operation=="member_actions" and metric in (
                    "peak selected shear force","peak selected bending moment"):
                key = "shear_N" if metric=="peak selected shear force" else "bending_Nm"
                upper = max(v["resultants"][key]["upper"] for v in data["members"].values()
                            if key in v["resultants"])
                other = book.evaluate(pin,basis,dict(observation,value=upper))
                if record["status"]!=other["status"]:
                    raise RuleError("The resultant search bounds straddle the selected limit")
            if operation in ("bent_reinforcement", "reinforcement_cage") and metric in (
                    "minimum bar clearance", "minimum opening cover"):
                name = "minimum_bar_gap" if metric == "minimum bar clearance" else "minimum_opening_cover"
                upper = data[name]["upper_m"]
                other = book.evaluate(pin, basis, dict(observation, value=upper))
                if record["status"] != other["status"]:
                    raise RuleError(f"Clearance bounds {value:.12g} to {upper:.12g} m straddle the limit")
        except RuleError as error:
            record = dict(status="blocked", reason=str(error), rule_sha256=pin,
                          rule=rule, issue_allowed=False, review_required=True)
        checks[pin] = record
        counts[record["status"]] += 1
    return {
        "plan": plan, "result_sha256": digest, "checks": checks, "counts": counts,
        "review_required": True, "issue_allowed": False, "regulatory_compliance": "not assessed",
        "scope": "Selected project limits on the named calculation only. Confirm applicability, "
                 "coverage and all source assumptions. No review identity or rights validation.",
        "calculation_scope": data.get("scope"), "calculation_warnings": warnings,
    }
