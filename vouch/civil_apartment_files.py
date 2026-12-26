"""Per-building space and storey schedules for reviewed apartment fits."""
from __future__ import annotations

from csv import writer
from hashlib import sha256
from io import StringIO
from json import dumps
from math import dist,fsum

from .civil_geometry import require
from .civil_apartments import grid_xy


def _id(level,zone):
    return f"L{level+1:03d}-{zone['id']}"


def _model(report,plate):
    from .exchange import georeference
    frame=report["frame"]
    local=frame["crs"]=="LOCAL"
    buildings=report["planning"]["apartments"]
    key=dumps([report["id"],buildings["option"],plate["id"]])
    project="Unit zones "+sha256(key.encode()).hexdigest()[:24]
    levels=[]
    elements=[]
    x,y=plate["x_axis"]
    axes=[[x,y,0],[-y,x,0],[0,0,1]]
    for i in range(plate["storeys"]):
        height=i*plate["storey_height_m"]+(plate["base_m"] if local else 0)
        level=f"L{i+1:03d}"
        levels.append(dict(id=level,name=f"Study level {i+1}",elevation_m=height))
        for zone in plate["spaces"]:
            start=grid_xy(plate,zone["origin_m"]) if local else zone["origin_m"]
            element=dict(id=_id(i,zone),type="space",origin=[*start,height],
                         size=[*zone["size_m"],plate["clear_height_m"]],storey=level)
            if local:
                element["axes"]=axes
            elements.append(element)
    model=dict(project_id=project,site=dict(name=report["id"]),building=dict(name=plate["id"]),
               storeys=levels,elements=elements)
    if local:
        return model
    mapping=dict(crs=frame["crs"],vertical_datum=frame["vertical_datum"],units="m",source=frame["source"],
                 origin_m=[*plate["origin_xy"],plate["base_m"]],x_axis=plate["x_axis"],scale=1.)
    return georeference(model,dict(map_conversion=mapping))


def _replay(model,blob):
    from .exchange import import_ifc
    restored=import_ifc(blob)
    levels={row["id"]:row["elevation_m"] for row in restored["storeys"]}
    require(len(levels)==len(model["storeys"]) and all(row["id"] in levels and
            abs(levels[row["id"]]-row["elevation_m"])<1e-7 for row in model["storeys"]),
            "Apartment IFC lost a storey")
    lookup={row["id"]:row for row in restored["elements"]}
    require(len(lookup)==len(model["elements"]),"Apartment IFC lost a space")
    volumes=[]
    for element in model["elements"]:
        expected=element.get("axes",[[1,0,0],[0,1,0],[0,0,1]])
        space=lookup.get(element["id"])
        require(space and space["type"]=="space" and space.get("storey")==element["storey"]
                and dist(space["origin"],element["origin"])<1e-6 and dist(space["size"],element["size"])<1e-7
                and all(dist(a,b)<1e-8 for a,b in zip(space["axes"],expected)),
                "Apartment IFC lost a room, transform or storey assignment")
        a,b,c=element["size"]
        require(abs(a*b*c-space["body_volume_m3"])<max(1e-6,a*b*c*1e-8),"Apartment volume changed")
        volumes.append(space["body_volume_m3"])
    if "map_conversion" in model:
        old,new=model["map_conversion"],restored.get("map_conversion")
        require(new and all(old[k]==new[k] for k in ("crs","vertical_datum","units","scale"))
                and dist(old["origin_m"],new["origin_m"])<1e-6 and dist(old["x_axis"],new["x_axis"])<1e-8,
                "Apartment grid conversion changed")
    return dict(space_count=len(lookup),storeys=len(levels),space_volume_m3=fsum(volumes),
                map_conversion=restored.get("map_conversion"),local_reimport=True,external_import=False)


def _safe(text):
    return "'"+text if isinstance(text,str) and text.startswith(("=","+","-","@")) else text


def apartment_files(report):
    """Check each independent IFC and link generated IDs to the space schedule."""
    from .exchange import ifc_bytes
    result=report["planning"]["apartments"]
    count=sum(len(p["spaces"])*p["storeys"] for p in result["plates"])
    require(count<=10000,"Limit the selected option to 10,000 repeated space records for IFC and CSV")
    files={}
    metadata={}
    buffer=StringIO(newline="")
    schedule=writer(buffer,lineterminator="\n")
    schedule.writerow(["file","building","space_id","level","kind","unit_type","bedrooms","base_m",
                       "clear_height_m","width_m","depth_m","area_m2","core","core_route_m"])
    for index,plate in enumerate(result["plates"],1):
        name=f"apartments-{index:03d}.ifc"
        model=_model(report,plate)
        blob=ifc_bytes(model)
        metadata[name]=_replay(model,blob)|dict(building=plate["id"])
        files[name]=blob
        for i in range(plate["storeys"]):
            base=plate["base_m"]+plate["storey_height_m"]*i
            for zone in plate["spaces"]:
                schedule.writerow(map(_safe,[name,plate["id"],_id(i,zone),i+1,zone["kind"],zone.get("unit_type"),
                                      zone.get("bedrooms"),base,plate["clear_height_m"],*zone["size_m"],
                                      zone["area_m2"],zone.get("core"),zone.get("core_route_m")]))
    files["apartments.csv"]=buffer.getvalue().encode()
    return files,dict(option=result["option"],space_count=count,buildings=metadata,
                      limitations=["Space allowances only. No walls, openings or physical building elements.",
                                   "Use the IFC map conversion for projected studies. Verify survey control."])
