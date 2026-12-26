"""Geometry and material study for temporary contact panels and through-openings."""
import json
from math import fsum,isclose

from ._bcf import coordination_files,read_bcf
from ._coordination import compare_models
from ._formwork import arrange
from ._ifc_civil import _json
from ._ifc_import import import_ifc
from ._laydown_reports import _files
from ._plate_exchange import plate_files
from ._stock_common import _csv,_hash

_SCOPE = ("Synthetic geometry and stock trial. Contact areas refer only to the selected faces. The drawing "
          "outlines are nominal. No pressure, strength, support, assembly, stripping, machinery, site or safety approval.")


def _rows(items,fields):
    return _csv(fields,([v[k] for k in fields] for v in items))


def _verify(model,returned,report):
    changes = compare_models(model,returned)
    if any(changes.get(k) for k in ("added","removed","changed","assemblies","connections","storeys","map_conversion")):
        raise ValueError("IFC changed the temporary form geometry, property sets or links")
    members = {row["id"]:row for row in returned["elements"]}
    for row in [*report["panels"],*report["formers"]]:
        item = members[row["id"]]
        row["ifc_guid"] = item["ifc_guid"]
        row["host_guid"] = members[row["host"]]["ifc_guid"]
        qty = item["quantity_sets"]["Study_FormAreas"]
        if (row["contact_m2"]!=qty["ContactArea"]["value"] or
                "board_m2" in row and row["board_m2"]!=qty["BoardArea"]["value"]):
            raise ValueError("The IFC changed a measured temporary area")


def formwork_files(source,specification):
    """Keep the physical model separate from a derived form and stock study."""
    from .exchange import exchange_files
    model = import_ifc(source)
    if model["warnings"] or any(k in model for k in ("alignments","axis_members","terrains","facilities")):
        raise ValueError("Supply an ordinary physical IFC4 building study without external schedule or analysis links")
    report = arrange(model,specification)
    focus = [row["id"] for row in report["panels"]+report["formers"]]
    files = coordination_files(model,author=specification["author"],created_at=specification["created_at"],focus=focus)
    shape = import_ifc(files["model.ifc"])
    _verify(model,shape,report)
    files.update(exchange_files(model,"glb"))
    if report["formers"]:
        selected = {row["id"] for row in report["formers"]}
        subset = dict(elements=[e for e in shape["elements"] if e["id"] in selected])
        files["formers.stl"] = exchange_files(subset,"stl")["model.stl"]
    # Refer to the actual exported IFC identities in the stock register.
    files.update(plate_files(shape,report["layout"]))
    stock = json.loads(files["layout.json"])
    net = fsum(row["net_area_m2"] for row in stock["parts"])
    if not isclose(net,report["summary"]["board_m2"],rel_tol=1.e-11,abs_tol=1.e-12):
        raise ValueError("The stock quantities disagree with the temporary panel model")
    issues = json.loads(files["coordination.json"])["issues"]
    if issues:
        topics = read_bcf(files["issues.bcf"],shape)["topics"]
        if {t["topic"] for t in topics}!={v["bcf_topic"] for v in issues}:
            raise ValueError("The BCF topics do not identify the formwork issues")
    report["summary"].update(sheets=len(stock["sheets"]),unplaced=len(stock["unplaced"]),issues=len(issues),
                            complete_placement=stock["complete_selection"])
    report.update(review_required=True,issue_allowed=False,scope=_SCOPE,source_sha256=model["source_sha256"],
                  specification_sha256=_hash(specification),source=specification["source"],revision=specification["revision"])
    files["form-input.json"] = _json(specification)
    files["faces.csv"] = _rows(report["faces"],("id","host","face","columns","rows","panels","holes",
                                               "width_mm","height_mm","contact_m2","board_m2"))
    files["panels.csv"] = _rows(report["panels"],("id","ifc_guid","host","host_guid","face","row","column","holes",
                                                "contact_m2","board_m2"))
    files["formers.csv"] = _rows(report["formers"],("id","ifc_guid","host","host_guid","opening","shape","width_m",
                                                  "height_m","depth_m","contact_m2","volume_m3"))
    return _files(files,report,"formwork.json")
