"""Explicit NZVD2009 to NZVD2016 transfer on a retained NZTM2000 ground survey."""
from __future__ import annotations

from csv import writer
from io import StringIO
from math import floor,fsum

from .civil_geoid import MODELS, _grid, _indices, _value, load_grid
from .civil_geometry import label,mapping,named,number,require,sequence,xyz
from .civil_projection import nztm_to_geodetic
from .civil_terrain import Frame, MAX_GRID, _grid as grid_samples

GRIDS=("NZGeoid2009","NZGeoid2016")


def source_frame(change,frame):
    """Declare the source before binary metadata checks. Do not accept a datum guess."""
    mapping(change,"level change","from_datum to_datum source files grids notice")
    require((frame.crs,frame.vertical_datum)==("EPSG:2193","NZVD2016")
            and change.get("from_datum")=="NZVD2009" and change.get("to_datum")=="NZVD2016",
            "The only supported level change uses NZTM2000 and NZVD2009 to NZVD2016")
    source=label(change.get("source"),"level datum evidence")
    require(("grids" in change)!=("files" in change),"Provide both offset grids or both source files")
    return Frame(frame.crs,"NZVD2009",source)


def _points(survey):
    mapping(survey,"original survey","points grid faces breaklines vertical_uncertainty_m")
    require(("grid" in survey)!=("points" in survey),"Supply one points or grid survey before height transfer")
    if "grid" in survey:
        return grid_samples(survey["grid"])[0]
    return [xyz(p,"source height point") for p in sequence(survey["points"],"source points",3,MAX_GRID)]


def expand(change,survey,directory):
    """Read each pinned height model once and retain only cells near the selected sample positions."""
    if "files" not in change:
        return change,None
    files=mapping(change["files"],"level change files"," ".join(GRIDS))
    require(set(files)==set(GRIDS),"Both level change model files are required")
    samples={}
    for x,y,z in _points(survey):
        lon,lat=nztm_to_geodetic((x,y))
        col,row=_indices(MODELS[GRIDS[0]],lon,lat)
        key=floor(col),floor(row)
        if key not in samples:
            samples[key]=dict(id=str(len(samples)),lon_lat_h=[lon,lat,z])
        require(len(samples)<=2048,"Crop the height model area to 2048 cells")
    grids={}
    receipts={}
    for model in GRIDS:
        spec=dict(model=model,file=files[model],points=list(samples.values()))
        result,receipts[model]=load_grid(dict(geoid=spec),directory)
        grids[model]=result["geoid"]["grid"]
    result=dict(change)
    result.pop("files")
    return result|dict(grids=grids),receipts


def _lines(lines,revised):
    converted=[]
    for _,line in named(lines,"source height breaklines",1000):
        if "xyz_m" in line:
            keys=[xyz(v,"source breakline mark") for v in sequence(line["xyz_m"],"source breakline",2,25000)]
            require(all(point in revised for point in keys),"Height-transfer breaklines must match survey points")
            line=line|dict(xyz_m=[revised[p] for p in keys])
        converted.append(line)
    return converted


def adjust(spec,frame):
    """Preserve east, north and all source heights. Return a distinct survey in the target datum."""
    if not isinstance(spec,dict) or "level_change" not in spec:
        return spec,None
    survey=dict(spec)
    change=survey.pop("level_change")
    original=source_frame(change,frame)
    raw=mapping(change.get("grids"),"level change grids"," ".join(GRIDS))
    require(set(raw)==set(GRIDS),"Both source and target offset grids are required")
    nodes={k:_grid(MODELS[k],raw[k]) for k in GRIDS}
    source=_points(survey)
    frame.check(source)
    values=[]
    converted=[]
    low=high=None
    for x,y,z in source:
        lon,lat=nztm_to_geodetic((x,y))
        n09,n16=(_value(MODELS[k],nodes[k],*_indices(MODELS[k],lon,lat))[0] for k in GRIDS)
        shift=n09-n16
        new=number(z+shift,"converted level",-12000,12000)
        low=min(shift,low) if low is not None else shift
        high=max(shift,high) if high is not None else shift
        values.append([x,y,z,lon,lat,n09,n16,shift,new])
        converted.append([x,y,new])
    if "points" in survey:
        survey["points"]=converted
    else:
        grid=survey["grid"]
        cols=len(grid["heights"][0])
        survey["grid"]=grid|dict(heights=[[p[2] for p in converted[i:i+cols]]
                                          for i in range(0,len(converted),cols)])
    if "breaklines" in survey:
        survey["breaklines"]=_lines(survey["breaklines"],dict(zip(source,converted)))
    notice=label(change["notice"],"source notice",4096) if "notice" in change else None
    result=dict(from_datum=original.vertical_datum,to_datum=frame.vertical_datum,
                source=original.source,crs=frame.crs,notice=notice,count=len(values),
                geometry="regular grid" if "grid" in survey else "points",
                min_shift_m=low,max_shift_m=high,mean_shift_m=fsum(p[7] for p in values)/len(values),
                columns="east_m north_m NZVD2009_m longitude_deg latitude_deg N09_m N16_m shift_m NZVD2016_m".split(),
                rows=values,grids={k:dict(declared_sha256=MODELS[k].digest,available_nodes=len(nodes[k])) for k in GRIDS},
                method="NZVD2016 = NZVD2009 + NZGeoid2009 - NZGeoid2016. Bilinear separation at each mark.",
                review_required=True,
                limitations=["The study relies on the declared original vertical datum and source epoch.",
                             "No local site calibration, current survey or field accuracy follows from this change.",
                             "The quantity sensitivity uses only the explicitly declared input displacement."])
    return survey,result


def level_files(record):
    out=StringIO(newline="")
    rows=writer(out,lineterminator="\n")
    rows.writerow(record["columns"])
    rows.writerows(record["rows"])
    files={"level-transfer.csv":out.getvalue().encode()}
    if record["notice"]:
        files["source-attribution.txt"]=(record["notice"]+"\n").encode()
    return files
