"""JSON entry point for reproducible engineering studies on supplied models."""
from __future__ import annotations

import argparse
import json
import sys

from .analysis import AnalysisError, _finite, solve_frame, warehouse_analysis
from ._analysis_loads import _keys, _label, fingerprint, model_hash, solve_combinations
from ._analysis_modes import modal_analysis, buckling_analysis, convergence
from ._analysis_transient import transient_analysis, nonlinear_truss
from ._analysis_continuum import surface_analysis, solid_analysis, box_mesh, solid_box
from ._analysis_brick import quadratic_solid
from ._analysis_pad_solid import warehouse_pad_solid_basis,warehouse_pad_solid_study,warehouse_pad_solid
from ._analysis_soil_solid import (foundation_contact,warehouse_pad_contact_basis,
                                   warehouse_pad_contact_study,warehouse_pad_contact)
from ._analysis_soil_cases import warehouse_soil_cases_basis,warehouse_soil_case_study,warehouse_soil_cases
from ._analysis_footing_sections import (warehouse_footing_sections_basis,warehouse_footing_sections,
    warehouse_footing_bar_study,warehouse_footing_section_study)
from ._analysis_base_flexure import (warehouse_base_flexure_basis,warehouse_base_flexure_study,warehouse_base_flexure)
from ._analysis_base_plates import (warehouse_base_plate_basis,warehouse_base_plate_study,warehouse_base_plates)
from ._analysis_cracked import cracked_section
from ._analysis_footing_cracked import (warehouse_cracked_sections_basis,warehouse_cracked_section_study,
    warehouse_cracked_sections)
from ._analysis_soil_refine import warehouse_soil_refinement
from ._analysis_soil_frame import (warehouse_soil_frame_basis,warehouse_soil_frame_study,warehouse_soil_frame)
from ._analysis_sections import section_analysis, compare_sections
from ._analysis_foundations import pad_contact, portal_contact, retaining_wall
from ._analysis_footings import warehouse_footing_basis, warehouse_footings
from ._analysis_connections import bolt_group, weld_group
from ._analysis_welds import spatial_weld_group, knee_weld_basis, portal_knee_welds
from ._analysis_joint_fit import warehouse_joint_basis, warehouse_joint_assembly
from ._analysis_link_clearance import warehouse_link_basis, warehouse_link_clearance
from ._analysis_pressures import portal_pressure_basis, portal_pressures
from ._analysis_seismic import seismic_basis, seismic_spectrum
from ._analysis_motion import seismic_history
from ._analysis_spectra import record_spectrum
from ._analysis_trusses import roof_truss, braced_bays
from ._analysis_knees import portal_knees
from ._analysis_rebar import straight_reinforcement
from ._analysis_bars import bent_reinforcement, cage_basis, reinforcement_cage
from ._analysis_criteria import criterion_plan, criterion_review
from ._analysis_spatial import space_frame
from ._analysis_shell_frame import shell_frame_basis, shell_frame
from ._analysis_warehouse_roof import warehouse_roof_basis, warehouse_roof_study, warehouse_roof, warehouse_roof_refinement
from ._analysis_spatial_modes import spatial_modal_basis, spatial_modal
from ._analysis_spatial_spectrum import spatial_seismic_basis, spatial_spectrum
from ._analysis_spatial_history import spatial_history
from ._analysis_spatial_records import spatial_record_spectrum
from ._analysis_spatial_buckling import spatial_buckling
from ._analysis_mode_refinement import spatial_mode_refinement
from ._analysis_profiles import profile_frame_basis, profile_frame
from ._analysis_panels import panel_basis, laminated_panel, panel_refinement
from ._analysis_folded import folded_shell_basis, folded_shell, folded_refinement
from ._analysis_sizing import portal_sizing, sizing_basis, sizing_frame
from ._analysis_warehouse_sizing import warehouse_sizing, warehouse_sizing_basis, warehouse_sizing_study
from ._analysis_warehouse3d import warehouse_space_basis, warehouse_space
from ._analysis_weight import member_weight_basis, member_weight
from ._analysis_spatial_cases import spatial_case_basis, spatial_cases, spatial_case_request
from ._analysis_spatial_bracing import spatial_bracing_basis, spatial_bracing
from ._analysis_thermal import spatial_thermal_basis, spatial_thermal
from ._analysis_corotational import nonlinear_frame
from ._analysis_spatial_corot import spatial_corotational_basis, spatial_corotational
from ._analysis_curvature import moment_curvature
from ._analysis_capacity import capacity_basis, member_capacity
from ._analysis_actions import member_actions
from ._analysis_deflection import deflection_basis, member_deflection
from ._analysis_flexible_plate import flexible_plate_basis, flexible_plate
from ._analysis_end_plate import end_plate, knee_action_basis, portal_knee_actions

OPERATIONS = {
    "warehouse": warehouse_analysis,
    "frame": solve_frame,
    "space_frame": space_frame,
    "spatial_modal_basis": spatial_modal_basis,
    "spatial_modal": spatial_modal,
    "spatial_seismic_basis": spatial_seismic_basis,
    "spatial_spectrum": spatial_spectrum,
    "spatial_history": spatial_history,
    "spatial_record_spectrum": spatial_record_spectrum,
    "spatial_buckling": spatial_buckling,
    "spatial_mode_refinement": spatial_mode_refinement,
    "profile_frame_basis": profile_frame_basis,
    "profile_frame": profile_frame,
    "warehouse_space_basis": warehouse_space_basis,
    "warehouse_space": warehouse_space,
    "warehouse_sizing_basis": warehouse_sizing_basis,
    "warehouse_sizing_study": warehouse_sizing_study,
    "warehouse_sizing": warehouse_sizing,
    "member_weight_basis": member_weight_basis,
    "member_weight": member_weight,
    "spatial_case_basis": spatial_case_basis,
    "spatial_cases": spatial_cases,
    "spatial_case_request": spatial_case_request,
    "spatial_thermal_basis": spatial_thermal_basis,
    "spatial_thermal": spatial_thermal,
    "spatial_bracing_basis": spatial_bracing_basis,
    "spatial_bracing": spatial_bracing,
    "spatial_corotational_basis": spatial_corotational_basis,
    "spatial_corotational": spatial_corotational,
    "warehouse_footing_basis": warehouse_footing_basis,
    "warehouse_footings": warehouse_footings,
    "model_hash": model_hash,
    "combinations": solve_combinations,
    "modal": modal_analysis,
    "buckling": buckling_analysis,
    "convergence": convergence,
    "transient": transient_analysis,
    "nonlinear_truss": nonlinear_truss,
    "nonlinear_frame": nonlinear_frame,
    "surface": surface_analysis,
    "panel_basis": panel_basis,
    "laminated_panel": laminated_panel,
    "folded_shell_basis": folded_shell_basis,
    "folded_shell": folded_shell,
    "shell_frame_basis": shell_frame_basis,
    "shell_frame": shell_frame,
    "warehouse_roof_basis": warehouse_roof_basis,
    "warehouse_roof_study": warehouse_roof_study,
    "warehouse_roof": warehouse_roof,
    "warehouse_roof_refinement": warehouse_roof_refinement,
    "folded_refinement": folded_refinement,
    "panel_refinement": panel_refinement,
    "box_mesh": box_mesh,
    "solid": solid_analysis,
    "quadratic_solid": quadratic_solid,
    "warehouse_pad_solid_basis": warehouse_pad_solid_basis,
    "warehouse_pad_solid_study": warehouse_pad_solid_study,
    "warehouse_pad_solid": warehouse_pad_solid,
    "foundation_contact": foundation_contact,
    "warehouse_pad_contact_basis": warehouse_pad_contact_basis,
    "warehouse_pad_contact_study": warehouse_pad_contact_study,
    "warehouse_pad_contact": warehouse_pad_contact,
    "warehouse_soil_frame_basis": warehouse_soil_frame_basis,
    "warehouse_soil_frame_study": warehouse_soil_frame_study,
    "warehouse_soil_frame": warehouse_soil_frame,
    "warehouse_soil_refinement": warehouse_soil_refinement,
    "warehouse_soil_cases_basis": warehouse_soil_cases_basis,
    "warehouse_soil_case_study": warehouse_soil_case_study,
    "warehouse_soil_cases": warehouse_soil_cases,
    "warehouse_footing_sections_basis": warehouse_footing_sections_basis,
    "warehouse_footing_sections": warehouse_footing_sections,
    "warehouse_footing_bar_study": warehouse_footing_bar_study,
    "warehouse_footing_section_study": warehouse_footing_section_study,
    "warehouse_base_plate_basis": warehouse_base_plate_basis,
    "warehouse_base_plate_study": warehouse_base_plate_study,
    "warehouse_base_plates": warehouse_base_plates,
    "warehouse_base_flexure_basis": warehouse_base_flexure_basis,
    "warehouse_base_flexure_study": warehouse_base_flexure_study,
    "warehouse_base_flexure": warehouse_base_flexure,
    "cracked_section": cracked_section,
    "warehouse_cracked_sections_basis": warehouse_cracked_sections_basis,
    "warehouse_cracked_sections": warehouse_cracked_sections,
    "warehouse_cracked_section_study": warehouse_cracked_section_study,
    "solid_box": solid_box,
    "section": section_analysis,
    "moment_curvature": moment_curvature,
    "capacity_basis": capacity_basis,
    "member_capacity": member_capacity,
    "member_actions": member_actions,
    "deflection_basis": deflection_basis,
    "member_deflection": member_deflection,
    "compare_sections": compare_sections,
    "sizing_basis": sizing_basis,
    "sizing_frame": sizing_frame,
    "portal_sizing": portal_sizing,
    "pad_contact": pad_contact,
    "portal_contact": portal_contact,
    "retaining_wall": retaining_wall,
    "bolt_group": bolt_group,
    "end_plate": end_plate,
    "flexible_plate_basis": flexible_plate_basis,
    "flexible_plate": flexible_plate,
    "knee_action_basis": knee_action_basis,
    "portal_knee_actions": portal_knee_actions,
    "weld_group": weld_group,
    "spatial_weld_group": spatial_weld_group,
    "knee_weld_basis": knee_weld_basis,
    "portal_knee_welds": portal_knee_welds,
    "warehouse_joint_basis": warehouse_joint_basis,
    "warehouse_joint_assembly": warehouse_joint_assembly,
    "warehouse_link_basis": warehouse_link_basis,
    "warehouse_link_clearance": warehouse_link_clearance,
    "portal_pressure_basis": portal_pressure_basis,
    "portal_pressures": portal_pressures,
    "seismic_basis": seismic_basis,
    "seismic_spectrum": seismic_spectrum,
    "seismic_history": seismic_history,
    "record_spectrum": record_spectrum,
    "roof_truss": roof_truss,
    "braced_bays": braced_bays,
    "portal_knees": portal_knees,
    "straight_reinforcement": straight_reinforcement,
    "bent_reinforcement": bent_reinforcement,
    "cage_basis": cage_basis,
    "reinforcement_cage": reinforcement_cage,
    "criterion_plan": criterion_plan,
    "criterion_review": criterion_review,
}


def run_study(request):
    """Require source and revision on every numerical request."""
    _keys(request, ("operation", "source", "revision", "input"))
    operation = _label(request["operation"], "operation")
    if operation not in OPERATIONS:
        raise AnalysisError(f"Choose one of {sorted(OPERATIONS)}")
    for key in ("source", "revision"):
        _label(request[key], key)
    if not isinstance(request["input"], dict):
        raise AnalysisError("Expected named study inputs")
    digest = fingerprint(request)
    try:
        result = OPERATIONS[operation](**request["input"])
    except TypeError as error:
        raise AnalysisError(f"Invalid arguments for {operation}: {error}") from error
    return _finite({
        "operation": operation, "source": request["source"], "revision": request["revision"],
        "input_sha256": digest, "review_required": True, "issue_allowed": False,
        "result": result,
    })


def _distinct(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise AnalysisError("Duplicate input keys")
    return out


def render_study(request, output, selection=None):
    """Always derive the chosen view from a fresh analysis of the same input."""
    if isinstance(request,dict) and request.get("operation")=="warehouse_sizing":
        if isinstance(selection,str) and selection.startswith("W") and output in ("svg","vtu","csv","ifc"):
            uid,divider,view=selection.partition("/")
            _keys(request.get("input"),("study","catalogue","design","basis_sha256"))
            replay=dict(request,operation="warehouse_sizing_study",input=dict(request["input"],candidate=uid))
            trial=run_study(replay)["result"]
            return render_study(trial,output,view if divider else None)
        if output=="csv" and selection is None:
            from ._analysis_warehouse_sizing import warehouse_sizing_csv
            return warehouse_sizing_csv(request,run_study(request))
    if output == "csv":
        from ._analysis_actions import action_csv
        if selection is None and isinstance(request,dict) and request.get("operation")=="flexible_plate":
            from ._analysis_flexible_plate import plate_csv
            return plate_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="spatial_bracing":
            from ._analysis_spatial_bracing import brace_csv
            return brace_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="warehouse_soil_cases":
            from ._analysis_soil_cases import cases_csv
            return cases_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="warehouse_footing_sections":
            from ._analysis_footing_sections import section_csv
            return section_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="warehouse_base_flexure":
            from ._analysis_base_flexure import flexure_csv
            return flexure_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="warehouse_base_plates":
            from ._analysis_base_plates import base_csv
            return base_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="warehouse_cracked_sections":
            from ._analysis_footing_cracked import cracked_csv
            return cracked_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="warehouse_soil_frame":
            from ._analysis_soil_frame import support_csv
            return support_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="warehouse_roof":
            from ._analysis_warehouse_roof import roof_csv
            return roof_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="warehouse_joint_assembly":
            from ._analysis_joint_fit import joint_fit_csv
            return joint_fit_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="warehouse_link_clearance":
            from ._analysis_link_clearance import link_csv
            return link_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="warehouse_space":
            from ._analysis_profile_views import profile_csv
            return profile_csv(request,run_study(request))
        if selection is None and isinstance(request,dict) and request.get("operation")=="spatial_history":
            from ._analysis_spatial_history import history_csv
            return history_csv(request,run_study(request))
        if selection is not None or not isinstance(request,dict) or request.get("operation")!="member_actions":
            raise AnalysisError("CSV covers all member actions, spatial response channels or warehouse profiles")
        return action_csv(request, run_study(request))
    if output == "ifc":
        from .exchange import ifc_bytes

        result = run_study(request)["result"]
        if request["operation"]=="warehouse_link_clearance" and result.get("status")!="calculated":
            raise AnalysisError("Resolve blocked link envelopes before IFC exchange")
        if isinstance(result, dict) and result.get("status") == "geometry_conflict":
            raise AnalysisError("Resolve bar clearance conflicts before IFC exchange")
        if selection is None and request["operation"]=="warehouse_space" and "physical" in result["basis"]:
            return ifc_bytes(result["basis"]["physical"]["detail_model"])
        if selection is None and request["operation"]=="profile_frame":
            if result["basis"]["omitted_ids"]:
                raise AnalysisError("Include every physical product before profile study exchange")
            return ifc_bytes(request["input"]["model"])
        if selection is not None or not isinstance(result, dict) or "detail_model" not in result:
            raise AnalysisError("Choose a complete physical detail study for IFC")
        return ifc_bytes(result["detail_model"])
    if output in ("pdf", "docx"):
        from ._analysis_report import study_report

        if selection is not None:
            raise AnalysisError("Calculation reports cover all results. Select only with SVG or VTU.")
        return study_report(request, run_study(request), output)

    from ._analysis_views import (as_svg, as_vtu, capacity_sheet, circular_sheet, curvature_sheet, end_pressure_map,
                                  end_plate_sheet, footing_sheet, knee_sheet, motion_sheet, panel_refinement_sheet,
                                  pressure_map, rebar_sheet,
                                  sizing_sheet, spectrum_sheet, study_mesh, weld_sheet)

    if output not in ("vtu", "svg"):
        raise AnalysisError("Choose vtu or svg for a study view")
    report = run_study(request)
    if (output=="svg" and report["operation"]=="warehouse_space" and isinstance(selection,str)
            and selection.startswith("profiles/") and "physical" in report["result"]["basis"]):
        from ._analysis_profile_views import profile_sheet
        return profile_sheet(request,report,selection[9:])
    if (output=="svg" and report["operation"]=="spatial_history" and
            (selection is None or isinstance(selection,str) and selection in report["result"]["channels"])):
        return motion_sheet(request,report,channel=selection)
    if output == "svg" and report["operation"] == "member_actions":
        from ._analysis_action_views import action_sheet
        return action_sheet(request,report,selection)
    if output == "svg" and report["operation"] == "member_weight":
        from ._analysis_weight_views import weight_sheet
        return weight_sheet(request, report, selection)
    if output == "svg" and report["operation"] == "member_deflection":
        from ._analysis_beam_views import deflection_sheet
        return deflection_sheet(request, report, selection)
    if (output == "svg" and report["operation"] == "profile_frame" and
            isinstance(selection,str) and selection.startswith("circle/")):
        return circular_sheet(request, report, selection[7:])
    if (output == "svg" and report["operation"] == "warehouse_footings" and
            isinstance(selection,str) and selection.startswith("case/")):
        return footing_sheet(request, report, selection[5:])
    if output=="svg" and report["operation"]=="warehouse_soil_refinement":
        if selection is not None:
            raise AnalysisError("The coupled grid comparison covers all selected supports")
        from ._analysis_soil_view import refinement_sheet
        return refinement_sheet(report)
    if output=="svg" and report["operation"]=="warehouse_roof" and selection in (None,"comparison"):
        from ._analysis_warehouse_roof import roof_sheet
        return roof_sheet(request,report)
    if output == "svg" and report["operation"] in ("panel_refinement","folded_refinement","warehouse_roof_refinement") and selection is None:
        return panel_refinement_sheet(request, report)
    if output == "svg" and report["operation"] == "spatial_mode_refinement":
        from ._analysis_views import mode_refinement_sheet
        return mode_refinement_sheet(request,report,selection)
    if (output=="svg" and report["operation"]=="spatial_spectrum" and
            (selection is None or isinstance(selection,str) and selection in report["result"]["directions"])):
        from ._analysis_views import spatial_spectrum_sheet
        return spatial_spectrum_sheet(request,report,selection)
    if output == "svg" and report["operation"] == "spatial_record_spectrum":
        return spectrum_sheet(request,report,axis=selection)
    if output == "svg" and report["operation"] == "record_spectrum":
        if selection is not None:
            raise AnalysisError("The response spectrum covers all periods")
        return spectrum_sheet(request, report)
    if output == "svg" and report["operation"] == "seismic_history" and selection is None:
        return motion_sheet(request, report)
    if output == "svg" and report["operation"] in ("portal_sizing","warehouse_sizing") and "/" not in str(selection):
        return sizing_sheet(request, report, selection)
    if output == "svg" and report["operation"] == "member_capacity":
        return capacity_sheet(request, report, selection)
    if output == "svg" and report["operation"] in ("end_plate", "portal_knee_actions"):
        return end_plate_sheet(request, report, selection)
    if output == "svg" and report["operation"] == "portal_knee_welds":
        return weld_sheet(request, report, selection)
    if output=="svg" and report["operation"]=="warehouse_joint_assembly":
        from ._analysis_joint_view import joint_sheet
        return joint_sheet(request,report,selection)
    if output=="svg" and report["operation"]=="warehouse_base_flexure":
        from ._analysis_base_view import flexure_sheet
        return flexure_sheet(request,report,selection)
    if output=="svg" and report["operation"]=="warehouse_base_plates":
        from ._analysis_base_view import base_sheet
        return base_sheet(request,report,selection)
    if output=="svg" and report["operation"]=="warehouse_footing_sections":
        from ._analysis_footing_view import pad_section_sheet
        return pad_section_sheet(request,report,selection)
    if output=="svg" and report["operation"] in ("cracked_section","warehouse_cracked_sections"):
        from ._analysis_cracked_view import section_comparison
        return section_comparison(request,report,selection)
    if output=="svg" and report["operation"]=="warehouse_link_clearance":
        from ._analysis_joint_view import link_sheet
        return link_sheet(request,report,selection)
    if output == "svg" and report["operation"] == "moment_curvature":
        if selection is not None:
            raise AnalysisError("The moment-curvature sheet covers all samples")
        return curvature_sheet(request, report)
    if output == "svg" and report["operation"] == "portal_knees":
        return knee_sheet(request, report, selection)
    if output == "svg" and report["operation"] in ("bent_reinforcement", "reinforcement_cage"):
        from ._analysis_bar_views import bar_sheet
        return bar_sheet(request, report, selection)
    if output == "svg" and report["operation"] == "straight_reinforcement":
        return rebar_sheet(request, report, selection)
    if (output == "svg" and report["operation"] in ("portal_pressures", "warehouse_space") and
            isinstance(selection, str) and selection.startswith("case/")):
        return pressure_map(request, report, selection[5:])
    if (output == "svg" and report["operation"] == "warehouse_space" and
            isinstance(selection, str) and selection.startswith("end/")):
        return end_pressure_map(request, report, selection[4:])
    mesh = study_mesh(request, report, selection)
    return (as_vtu if output == "vtu" else as_svg)(mesh, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--format", choices=("json", "svg", "vtu", "pdf", "docx", "ifc", "csv"), default="json")
    parser.add_argument("--select", help="Combination, one-based mode or sample, case/W, end/W or F000/wind")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(2_000_001)
        if len(raw) > 2_000_000:
            raise AnalysisError("Study input exceeds two million bytes")
        request = json.loads(raw, object_pairs_hook=_distinct)
        if args.format == "json":
            if args.select is not None:
                raise AnalysisError("JSON returns all results. Select only with SVG or VTU.")
            print(json.dumps(run_study(request), allow_nan=False, sort_keys=True))
        else:
            sys.stdout.buffer.write(render_study(request, args.format, args.select))
    except (ValueError, ArithmeticError, RecursionError) as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
