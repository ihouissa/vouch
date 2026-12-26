"""Review tables, trace geometry and discrete IFC poses for crane envelope trials."""
from itertools import pairwise
import json
from math import dist,hypot

from ._assembly_exchange import _index,move_assembly
from ._bcf import coordination_files,read_bcf
from ._coordination import compare_models
from ._crane import assess,study
from ._crane_geometry import Box,lerp,minus
from ._dxf import dxf
from ._exchange_geometry import number,transform
from ._ifc_civil import _json,_property
from ._ifc_import import import_ifc
from ._laydown import _offset
from ._laydown_reports import _files
from ._stock_common import _csv,_hash


def _drawing(trial,stations,moves):
    entities = []
    for key,code in stations.items():
        station = trial.stations[key]
        for name,radius in zip(("MIN","MAX","DISC"),[*station.radius,station.disc]):
            entities.append(("CIRCLE",code+"_"+name,(station.pivot,radius)))
        for role,box in station.parts.items():
            x,y,z = box.center
            u,v,w = box.half
            outline = [(x+a*u,y+b*v,z-w) for a,b in ((-1,-1),(1,-1),(1,1),(-1,1))]
            entities.append(("LWPOLYLINE",code+"_"+role.upper(),outline))
    for key,code in moves.items():
        motion = trial.moves[key]
        route = motion.info()["route_m"]
        for name,points in (("REFERENCE",route),("HOOK",[(x,y,z+motion.head) for x,y,z in route])):
            for a,b in pairwise(points):
                entities.append(("LINE",code+"_"+name,[a,b]))
        if motion.sphere:
            entities.append(("CIRCLE",code+"_TURN",(motion.upper1,motion.sphere)))
    return dxf(sorted({layer for _,layer,_ in entities}),len(entities),entities)


def _rows(keys,items):
    return _csv(keys,([row[k] for k in keys] for row in items))


def crane_files(installation,layout,specification):
    """Compare supplied stations using the same assembly, dates and movement assumptions."""
    trial = study(installation,layout,specification)
    report = assess(trial)
    stations = {k:f"S{i:03d}" for i,k in enumerate(trial.stations,1)}
    moves = {k:f"M{i:03d}" for i,k in enumerate(trial.moves,1)}
    facts = ("station","assembly","day","pick_radius_m","set_radius_m","min_radius_m","max_radius_m",
             "min_at_fraction","min_hook_elevation_m","max_hook_elevation_m","site_bounds",
             "load_contacts","station_or_line_contacts")
    limits = list(report["checks"][0]["margins_m"])
    fields = [*facts,*(k+"_margin_m" for k in limits),"outside","on_limit"]
    checks = ([*(row[k] for k in facts),*(row["margins_m"][k] for k in limits),
               " ".join(row["outside"])," ".join(row["on_limit"])] for row in report["checks"])
    totals = ["outside_limits","on_limits","static_contacts","station_or_line_contacts","common_load_contacts"]
    names = ["assembly","activity","day","head_m","turn_sphere_m"]
    positions = [pos+"_"+axis+"_m" for pos in ("pick","set") for axis in "xyz"]
    files = {
        "crane-input.json":_json(specification),
        "traces.dxf":_drawing(trial,stations,moves),
        "stations.csv":_csv(["station","layer_prefix","pivot_x_m","pivot_y_m","arm_z_m","disc_radius_m",*totals],
            ([k,stations[k],*s.pivot,s.disc,*(report["summary"][k][v] for v in totals)]
             for k,s in trial.stations.items())),
        "moves.csv":_csv(["layer_prefix",*names,"products",*positions,"transit_level_m"],
            ([moves[m["assembly"]],*(m[n] for n in names),len(m["products"]),
              *m["route_m"][0],*m["route_m"][-1],m["route_m"][1][2]] for m in report["moves"])),
        "reach.csv":_csv(fields,checks),
        "station-bounds.csv":_rows(("station","component","obstacle","role","begin","until"),report["static_contacts"]),
        "motion-bounds.csv":_rows(("station","assembly","day","product","phase","obstacle","role","present",
                                  "enter","leave"),report["motion_contacts"]),
    }
    report.update(trial.settings,specification_sha256=_hash(specification),station_layers=stations,move_layers=moves)
    return _files(files,report,"crane-study.json")


def _pose(trial,station,move,phase,fraction,occupancy):
    if phase not in ("lift","transfer","lower") or occupancy not in ("previous","release"):
        raise ValueError("Supply a linear phase and one of the two adjacent site states")
    u = number(fraction)
    if not 0.<=u<=1.:
        raise ValueError("The phase fraction must be in [0,1]")
    a,b = dict(zip(move.phases,pairwise(move.info()["route_m"])))[phase]
    reference = lerp(a,b,u)
    day = _offset(move.day,-1) if occupancy=="previous" else move.day
    model,_ = trial.site.at(day)
    _,groups,owners = _index(model)
    key = move.id
    if key not in groups:
        raise ValueError("Missing assembly from the requested site state")
    source = trial.site.stages[key]["assemblies"][key] if phase=="lift" else trial.site.groups[key].element
    axes = source["axes"]
    point = transform(reference,axes,tuple(-v for v in move.local))
    placed = groups[key].element
    if dist(placed["origin"],point)>1.e-12 or any(dist(x,y)>1.e-12 for x,y in zip(placed["axes"],axes)):
        model = move_assembly(model,key,dict(origin=point,axes=axes),trial.settings["source"])
    # Preserve the moving subtree and complete stationary branches without
    # claiming a parent assembly or joint is complete in this intermediate pose.
    omitted,owner = [],key
    while owner in owners:
        owner = owners[owner]
        omitted.append(owner)
    model["assemblies"] = [row for row in model["assemblies"] if row["id"] not in omitted]
    selection = set(groups[key].leaves)
    external = [row["id"] for row in model["connections"] if (row["from"] in selection)!=(row["to"] in selection)]
    model["connections"] = [row for row in model["connections"] if row["id"] not in external]
    for item in model["elements"]:
        if item["id"] in selection:
            item["source_model"] = "motion/"+key
    hook = (*reference[:2],reference[2]+move.head)
    dx,dy = minus(reference[:2],station.pivot[:2])
    radius = hypot(dx,dy)
    if radius<=1.e-8:
        raise ValueError("The reference coincides with the pivot. There is no unique arm direction.")
    x,y = dx/radius,dy/radius
    frame = ((x,y,0.),(-y,x,0.),(0.,0.,1.))
    center = transform(station.pivot,frame,((station.tip-station.tail)/2,0.,0.))
    arm = Box(center,((station.tip+station.tail)/2,station.width/2,station.depth/2),frame)
    for part,box in {**station.parts,"arm":arm}.items():
        uid = "Study-crane-"+part
        origin = transform(box.center,box.axes,tuple(-h for h in box.half))
        fields = {k:_property(v) for k,v in {"Station":station.id,"Component":part,"Assembly":move.id,
                  "Phase":phase,"SiteDate":day,"Scope":"Synthetic envelope only"}.items()}
        model["elements"].append(dict(id=uid,type="crane_"+part,material="Trial envelope",origin=origin,
            axes=box.axes,size=[2*h for h in box.half],storey=groups[key].level,source_model="station",
            property_sets={"Study_Crane":fields},sources=[trial.settings["source"]]))
    info = dict(station=station.id,assembly=key,activity=move.activity,release_day=move.day,
                site_day=day,occupancy=occupancy,phase=phase,fraction=u,reference_m=reference,hook_m=hook,
                arm_direction=frame[0],radius_m=radius,omitted_ancestors=omitted,omitted_external_links=sorted(external),
                moved_products=sorted(selection),route_limits=station.reach(move))
    return model,info


def crane_at(installation,layout,specification,station,assembly,phase,fraction,*,occupancy):
    """One local pose. The companion report covers the full path with conservative bounds."""
    from .exchange import exchange_files
    trial = study(installation,layout,specification)
    if (not isinstance(station,str) or station not in trial.stations
            or not isinstance(assembly,str) or assembly not in trial.moves):
        raise ValueError("Select one named station and one moving group")
    model,info = _pose(trial,trial.stations[station],trial.moves[assembly],phase,fraction,occupancy)
    files = coordination_files(model,author=trial.site.settings["author"],created_at=trial.site.settings["created_at"],
                               focus=[assembly],cross_source_only=True,clearance_m=trial.buffer)
    actual = import_ifc(files["model.ifc"])
    delta = compare_models(model,actual)
    if any(delta.get(k) for k in ("added","removed","changed","assemblies","connections")):
        raise ValueError("The crane trial pose changed after IFC export")
    issues = json.loads(files["coordination.json"])["issues"]
    if issues:
        topics = read_bcf(files["issues.bcf"],actual)["topics"]
        if {r["bcf_topic"] for r in issues}!={r["topic"] for r in topics}:
            raise ValueError("The pose BCF topics differ from the model")
    files.update(exchange_files(model,"glb"))
    info.update(trial.settings,specification_sha256=_hash(specification),issues=len(issues),
                source_models={item["id"]:item["source_model"] for item in model["elements"]},
                pose_scope="One pose on a straight portion. The hook is a coordinate only. "
                           "The IFC and GLB show the base, mast and arm envelopes. "
                           "The BCF screen covers only pairs with a moving component.")
    return _files(files,info,"crane-pose.json")
