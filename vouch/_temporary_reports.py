"""Unissued diagrams and stock reports. Unallocated positions remain explicit in IFC."""
from collections import Counter
import json
from math import isclose

from ._bcf import coordination_files,read_bcf
from ._coordination import compare_models
from ._ifc_civil import _json
from ._ifc_import import import_ifc
from ._laydown_reports import _files
from ._stock_common import _csv,_hash,_text
from ._supports import prepare

_SCOPE = ("Synthetic positions. The IFC and GLB show all requested parts, including stock shortfalls. "
          "Connections indicate geometric contact only. No load, design, restraint, ground, equipment, "
          "access, safety, procurement, assembly or site approval.")


def _verify(model,shape,parts):
    diff = compare_models(model,shape)
    if any(diff.get(k) for k in ("added","removed","changed","assemblies","connections","storeys","map_conversion")):
        raise ValueError("The reviewed IFC changed temporary geometry, properties or relationships")
    lookup = {row["id"]:row for row in shape["elements"]}
    for row in parts:
        item = lookup[row["id"]]
        row.update(ifc_guid=item["ifc_guid"],host_guid=lookup[row["host"]]["ifc_guid"])
        values = item["ifc_properties"]
        props = values["Study_TemporaryComponent"]
        length = values["Study_TemporaryDimensions"]["CentrelineLength"]
        if (not isclose(length*1000,row["length_mm"],rel_tol=1.e-11) or
                props.get("Lot")!=row["lot"] or props.get("Unit")!=row["serial"]):
            raise ValueError(f"{row['id']}: lost a component length or assignment in the IFC file")


def _schedules(report):
    positions = _csv(("id","ifc_guid","system","host","role","material","width_mm","depth_mm","length_mm",
                      "start_x_m","start_y_m","start_z_m","end_x_m","end_y_m","end_z_m","lot","serial","allocated","source"),
                     ((v["id"],v["ifc_guid"],v["system"],v["host"],v["role"],v["material"],*v["section_mm"],
                       v["length_mm"],*v["start_m"],*v["end_m"],v["lot"],v["serial"],v["allocated"],v["source"])
                      for v in report["parts"]))
    stock = _csv(("lot","material","width_mm","depth_mm","shortest_mm","longest_mm","count","allocated","remaining","source"),
                 ((v["id"],v["material"],*v["section_mm"],*v["length_range_mm"],v["count"],v["allocated"],
                   v["remaining"],v["source"]) for v in report["inventory"]))
    eligibility = _csv(("id","lot","trial_eligible","excluded_by"),
                       ((p["id"],lot,lot in p["eligible_lots"],", ".join(p["ineligible_lots"].get(lot,[])))
                        for p in report["parts"] for lot in p["allowed_lots"]))
    return {"positions.csv":positions,"inventory.csv":stock,"eligibility.csv":eligibility}


def bundle(model,report,specification,*,extra=None):
    from .exchange import exchange_files
    parts = report["parts"]
    report.update(source=_text(specification["source"]),revision=_text(specification["revision"]),
                  scope=_SCOPE,review_required=True,issue_allowed=False,specification_sha256=_hash(specification))
    files = coordination_files(model,author=specification["author"],created_at=specification["created_at"],
                               focus=[p["id"] for p in parts])
    shape = import_ifc(files["model.ifc"])
    _verify(model,shape,parts)
    files.update(exchange_files(model,"glb"))
    files.update(_schedules(report))
    if extra:
        files.update(extra)
    issues = json.loads(files["coordination.json"])["issues"]
    if issues:
        topics = read_bcf(files["issues.bcf"],shape)["topics"]
        if {t["topic"] for t in topics}!={v["bcf_topic"] for v in issues}:
            raise ValueError("An issue topic does not identify the selected temporary model")
    report["summary"] = dict(positions=len(parts),roles=dict(Counter(p["role"] for p in parts)),
                            allocated=sum(p["allocated"] for p in parts),unallocated=len(report["unallocated"]),
                            contact_links=sum(len(p["contacts"]) for p in parts),focused_issues=len(issues))
    files["placement-input.json"] = _json(specification)
    return _files(files,report,report["kind"]+".json")


def support_files(source,forms,specification):
    """Regenerate the exact form model before assigning temporary components."""
    model,report = prepare(source,forms,specification)
    return bundle(model,report,specification)
