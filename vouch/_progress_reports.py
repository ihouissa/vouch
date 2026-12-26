"""One model in fixed coordinates with the observation status of each product."""
from collections import Counter

from ._exchange_geometry import solids
from ._ifc_civil import _json
from ._laydown_reports import _files
from ._progress_ifc import checked_progress
from ._stock_common import _csv


def _linear(value):
    x = value/255.
    return x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4


def _view(model,data):
    from .exchange import MAX_MESH_TRIANGLES,_gltf
    from .playback import ACCENT,INK,MATERIALS
    colors = {"met":ACCENT,"late":MATERIALS["bolt"],"overdue":MATERIALS["plate"],
              "active":MATERIALS["rafter"],"pending":MATERIALS["slab"],"unreported":INK}
    physical = [b for b in solids(model) if b.id in data["products"]]
    if sum(b.face_count for b in physical)>MAX_MESH_TRIANGLES:
        raise ValueError("Select a progress model with at most 250,000 triangles")
    styles = {}
    for body in physical:
        item = data["products"][body.id]
        state = item["state"]
        extras = dict(progress=state,activity=item["activity"],target=item["target"],ifcGuid=item["ifc_guid"],
                      statusTime=data["status_time"],physicalMaterial=body.element.get("material"))
        styles[body.id] = dict(name=state,color=[*map(_linear,colors[state]),1.],extras=extras)
    if styles.keys()!=data["products"].keys():
        raise ValueError("The progress view does not match the target product assignment")
    return _gltf(physical,appearance=styles)[0],colors


def _table(rows,fields):
    return _csv(fields,([row[k] for k in fields] for row in rows))


def progress_files(installation,specification):
    """Unissued progress snapshot. The plan remains unchanged in the original IFC."""
    raw,data,model = checked_progress(installation,specification)
    mesh,colors = _view(model,data)
    data["palette_srgb"] = colors
    products = Counter(row["state"] for row in data["products"].values())
    targets = Counter(row["state"] for row in data["targets"].values())
    task_fields = ("id","kind","planned_start","planned_finish","actual_start","actual_finish","start_variance_s",
                   "finish_variance_s",*tuple(k for k in data["totals"] if k not in ("actual_start","actual_finish")))
    files = {
        "progress.ifc":raw,
        "progress.glb":mesh,
        "observations.json":_json(data["specification"]),
        "progress-legend.csv":_csv(("state","red","green","blue","targets","products"),
                                    ([k,*v,targets[k],products[k]] for k,v in colors.items())),
        "task-status.csv":_table((dict(id=k,**r) for k,r in data["tasks"].items()),task_fields),
        "target-status.csv":_table(data["targets"].values(),("target","activity","state","reported","source","due",
            "planned_start","planned_finish","start","finish","start_variance_s","finish_variance_s","product_count","volume_m3")),
        "product-status.csv":_table((dict(id=k,**r) for k,r in sorted(data["products"].items())),
                                    ("id","ifc_guid","target","activity","state","volume_m3")),
        "exceptions.csv":_table(data["exceptions"],("activity","target","event","kind","prior","relation")),
    }
    return _files(files,data,"progress.json")
