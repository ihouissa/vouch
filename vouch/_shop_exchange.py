"""Source-bound DXF single-part shop review sheets. No machining authority."""
from hashlib import sha256
import json
from math import fsum,isclose
import re

from ._dxf_plan import read_plan_dxf
from ._engineering_check import _differences
from ._ifc_civil import _json
from ._plate_exchange import plate_files
from ._shop_projection import check_view,plate_view,world_point
from ._shop_sheet import end_detail,render
from ._stock_common import _csv,_hash


def _job(model,specification,revision):
    if not isinstance(revision,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,9}",revision):
        raise ValueError("Supply a revision of up to 10 letters, numbers, dots, underscores or hyphens")
    layout = plate_files(model,specification)["layout.json"]
    data = json.loads(layout)
    if not data["complete_selection"]:
        raise ValueError("A complete plate stock allocation is required for traced shop sheets")
    job = {key:data[key] for key in ("project_id","source","source_sha256","model_sha256","specification_sha256",
                                     "unselected_plates","review_required","issue_allowed")}
    job.update(revision=revision,layout_sha256=sha256(layout).hexdigest(),
               scope="A2 review sheets. Full-size geometry in model mm. Dimensions rounded to 0.001 mm. "
                     "No grade verification, tolerance, fit, weld, machining or issue approval.",
               parts={},marks={})
    return data,job


def _common(view):
    """Geometry comparison independent of part IDs, source axes and assembly transforms."""
    values = {k:v for k,v in view.items() if k not in ("origin_m","axes","holes","local_uvw")}
    return dict(values,holes=[{k:h[k] for k in ("number","centre_mm","diameter_mm")} for h in view["holes"]])


def _row(piece,view,mark):
    data = {k:piece.get(k) for k in ("id","ifc_guid","assembly","assembly_guid","source_parent","sources",
        "material","material_from","placement","dxf_handle","net_volume_m3")}
    data.update(mark=mark["mark"],file=mark["file"],component=mark["component"],axes=view["axes"],
                local_uvw=view["local_uvw"],origin_m=view["origin_m"],holes=[])
    for hole,handle in zip(view["holes"],mark["sheet"]["bore_handles"],strict=True):
        xyz = world_point(view,*hole["centre_mm"])
        data["holes"].append(dict(hole,handle=handle,entry_world_m=xyz))
    return data


def _mark_row(job,piece):
    key = piece["mark"]
    mark = job["marks"][key]
    allocation = piece["placement"]
    return [key,piece["file"],job["revision"],piece["id"],piece["ifc_guid"],piece["assembly"],piece["assembly_guid"],
            piece["material"],mark["u_mm"],mark["v_mm"],mark["w_mm"],piece["net_volume_m3"],
            len(piece["holes"]),*(k.replace("-","negative ") for k in piece["local_uvw"]),
            allocation["stock_id"],allocation["serial"],
            allocation["sheet"],piece["dxf_handle"],piece["component"],"Review only"]


def _hole_rows(job):
    for piece in job["parts"].values():
        for row in piece["holes"]:
            yield [piece["mark"],piece["file"],job["revision"],piece["id"],piece["assembly"],row["number"],
                   row["handle"],row["id"],row["ifc_guid"],row["filling"],*row["centre_mm"],row["diameter_mm"],
                   *row["entry_world_m"],"Review only"]


def shop_files(model:dict,specification:dict,*,revision:str)->dict[str,bytes]:
    """One full-size DXF per distinct plate type, linked to every placed occurrence."""
    allocation,job = _job(model,specification,revision)
    items = {p["id"]:p for p in allocation["parts"]}
    files = {}
    for component in allocation["components"]:
        key = "P"+component["component"][:8].upper()
        if key in job["marks"]:
            raise ValueError("Plate mark collision")
        ids = component["parts"]
        piece = items[ids[0]]
        view = plate_view(piece)
        mark = dict(mark=key,component=component["component"],file=key+".dxf",quantity=len(ids),
                    assembly_count=len({items[uid]["assembly"] for uid in ids if items[uid]["assembly"]}),
                    example=ids[0],parts=ids,material=piece["material"],net_volume_m3=piece["net_volume_m3"],
                    **_common(view))
        files[mark["file"]],mark["sheet"] = render(mark,job,view)
        if view["ends"]:
            name = key+"-ends.dxf"
            files[name],detail = end_detail(mark,job,view)
            mark["detail"] = dict(file=name,**detail)
        job["marks"][key] = mark
        pattern = _hash(_common(view))
        for uid in ids:
            item = items[uid]
            occurrence = plate_view(item)
            check_view(item,occurrence)
            if (_hash(_common(occurrence))!=pattern or
                    not isclose(mark["net_volume_m3"],item["net_volume_m3"],rel_tol=1e-10,abs_tol=1e-14)):
                raise ValueError("Shop group contains unequal projected components")
            job["parts"][uid] = _row(item,occurrence,mark)
    if job["parts"].keys()!=items.keys():
        raise ValueError("Incomplete shop mark assignment")
    job["counts"] = dict(marks=len(job["marks"]),parts=len(items),holes=sum(len(p["openings"]) for p in items.values()),
                         assemblies=len({p["assembly"] for p in items.values() if p["assembly"]}),
                         net_volume_m3=fsum(p["net_volume_m3"] for p in items.values()))
    files["marks.csv"] = _csv(["mark","file","revision","id","ifc_guid","assembly","assembly_guid","material",
        "u_mm","v_mm","thickness_mm","net_volume_m3","holes","local_u","local_v","local_w","stock_id","serial",
        "sheet","stock_handle","component","status"],(_mark_row(job,p) for p in job["parts"].values()))
    files["holes.csv"] = _csv(["mark","file","revision","id","assembly","number","handle","opening","ifc_guid",
        "filling","u_mm","v_mm","diameter_mm","entry_x_m","entry_y_m","entry_z_m","status"],_hole_rows(job))
    job["sha256"] = {name:sha256(raw).hexdigest() for name,raw in files.items()}
    files["shop-index.json"] = _json(job)
    return files


def shop_check(model:dict,specification:dict,data:bytes,*,revision:str,mark:str,detail=False)->dict:
    """Compare a returned plate sheet to the model. Never use its annotations as manufacturing input."""
    if not isinstance(mark,str) or not re.fullmatch("P[0-9A-F]{8}",mark):
        raise ValueError("Choose a plate mark in the current sheet register")
    files = shop_files(model,specification,revision=revision)
    ref = json.loads(files["shop-index.json"])
    if mark not in ref["marks"]:
        raise ValueError("The plate mark is not part of this revision")
    if type(detail) is not bool or detail and "detail" not in ref["marks"][mark]:
        raise ValueError("Choose a mark with an end detail")
    record = ref["marks"][mark]
    name = record["detail"]["file"] if detail else record["file"]
    expected = read_plan_dxf(files[name],require_z=True)
    returned = read_plan_dxf(data,require_z=True)
    if returned["source_length_to_m"]!=.001 or len(returned["entities"])>4096:
        raise ValueError("Expected a plate sheet in millimetres with up to 4096 entities")
    def records(doc):
        fields = ("handle","type","layer","points","arcs","closed","centre_m","radius_m","text",
                  "height_m","rotation_deg","justification","alignment_m")
        return [{k:v for k,v in row.items() if k in fields} for row in doc["entities"]]
    changes,total = [],0
    for row in _differences(records(expected),records(returned),1e-9):
        total += 1
        if total<=64:
            changes.append(row)
    status = "changed" if total else "changed_bytes" if data!=files[name] else "matched_records"
    return dict(mark=mark,revision=revision,file=name,status=status,difference_count=total,differences=changes,
                truncated=len(changes)<total,model_sha256=ref["model_sha256"],expected_sha256=ref["sha256"][name],
                returned_sha256=returned["source_sha256"],review_required=True,issue_allowed=False,
                scope="Ordered DXF review marks and annotations. Extra byte changes require manual review.")
