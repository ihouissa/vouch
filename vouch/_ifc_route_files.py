"""One editable IFC4.3 route, its station table and an explicit omission record."""
import csv
from hashlib import sha256
from io import StringIO
from math import ceil,dist

from ._alignment import Alignment,_angle,alignments
from ._bim import storeys
from ._coordination import compare_models
from ._exchange_geometry import number,solids
from ._ifc import ifc4x3_bytes
from ._ifc_civil import _json
from ._ifc_facilities import facilities
from ._ifc_grid import _Grid
from ._ifc_import import import_ifc

_LIMIT = 50000


def _positions(line,interval):
    if not 1e-6<=interval<=1e8 or line.length/interval>_LIMIT:
        raise ValueError("Choose a positive station interval with up to 50,000 rows")
    # Include all design joins even when they fall between tabulated stations.
    # A kink has two valid approach directions at the same point.
    joins = set(line.starts)
    if line.vertical:
        joins.update(line.vertical_starts[1:-1])
    points = sorted([(s,True) for s in joins]+[(i*interval,False) for i in range(ceil(line.length/interval))])
    stations = []
    for s,join in points:
        if stations and s-stations[-1][0]<1e-9:
            if join:
                stations[-1] = s,True
        else:
            stations.append((s,join))
    for s,join in stations:
        ahead = line.at(s)
        if join and s not in (0.,line.length):
            back = line.at(s,side="back")
            if (abs(_angle(back["direction_rad"]-ahead["direction_rad"]))>1e-10
                    or abs(back.get("grade",0.)-ahead.get("grade",0.))>1e-10):
                yield "back",back
        yield "ahead",ahead


def _table(before,after,axis_id,interval):
    original = Alignment(before,axis_id)
    line = Alignment(after,axis_id)
    grid = _Grid.read(after["map_conversion"]) if "map_conversion" in after else None
    table = StringIO()
    output = csv.writer(table)
    output.writerow(["Station m","Side","X m","Y m","Z m","Direction rad","Grade",
                     "Easting m","Northing m","Grid height m"])
    worst = count = 0
    for side,row in _positions(line,interval):
        count += 1
        if count>_LIMIT:
            raise ValueError("Station table exceeds 50,000 rows with design joins")
        expected = original.at(min(original.length,row["station_m"]),side=side)
        point = row["point_m"]
        worst = max(worst,dist(point,expected["point_m"]))
        if (worst>1e-7 or abs(_angle(row["direction_rad"]-expected["direction_rad"]))>1e-9
                or abs(row.get("grade",0)-expected.get("grade",0))>1e-9):
            raise ValueError("The reopened route disagrees with the selected segment")
        projected = [None]*3
        if grid:
            projected[:len(point)] = grid.to_grid((*point,0.)[:3])[:len(point)]
        output.writerow([row["station_m"],side,*point,*([None] if not line.vertical else []),
                         row["direction_rad"],row.get("grade"),*projected])
    return table.getvalue().encode(),dict(length_m=line.length,interval_m=interval,
              rows=count,max_error_m=worst,horizontal_segments=len(line.horizontal)-1,
              vertical_segments=len(line.vertical)-1 if line.vertical else 0)


def alignment_files(model,alignment_id,*,interval_m):
    """Export a selected route with its optional top-level road or bridge."""
    interval = number(interval_m)
    bodies = solids(model,allow_reference=True)
    storeys(model,bodies)
    routes = alignments(model)
    if not isinstance(alignment_id,str) or alignment_id not in routes:
        raise ValueError("Select one route by its alignment ID")
    parts = facilities(model)
    axis = dict(routes[alignment_id],geometry=True)
    target = axis.get("facility")
    selected = {k:model[k] for k in ("ifc_project_guid","map_conversion","site") if k in model}
    selected.update(project_id=model.get("project_id","Local model"),elements=[],alignments=[axis])
    if target:
        selected["facilities"] = [parts[target]]
    data = ifc4x3_bytes(selected)
    after = import_ifc(data)
    delta = compare_models(selected,after)
    if after["elements"] or delta["alignments"] or delta["facilities"] or delta["map_conversion"]:
        raise ValueError("The route, facility or grid changed on IFC transfer")
    table,check = _table(selected,after,alignment_id,interval)
    files = {"model.ifc":data,"stations.csv":table}
    report = dict(schema=after["ifc_source_schema"],project_id=after["project_id"],route=alignment_id,
                  guid=after["alignments"][0]["ifc_guid"],source=axis.get("source"),
                  source_sha256=model.get("source_sha256"),map_conversion=after.get("map_conversion"),
                  facility=target,stations=check,review_required=True,issue_allowed=False,
                  files={name:sha256(raw).hexdigest() for name,raw in files.items()},
                  omitted=dict(physical_products=len(bodies),stay_axes=len(model.get("axis_members",[])),
                               **({"terrains":[t["id"] for t in model["terrains"]]} if model.get("terrains") else {}),
                               alignments=sorted(routes.keys()-{alignment_id}),
                               other_facilities=sorted(parts.keys()-{target})),
                  source_warnings=model.get("warnings",[]),
                  notes=["Stations use horizontal project distance in metres from zero.",
                         "At grade breaks or direction changes, back precedes ahead.",
                         "Blank height and grade fields mean that the profile is absent.",
                         "Only route data and its named facility transfer. No physical products or construction approval."])
    return {**files,"alignment-check.json":_json(report)}
