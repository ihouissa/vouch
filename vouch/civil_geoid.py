"""Same-datum height estimates from selected New Zealand and Australian geoid nodes.

This module never obtains grids over a network. The CLI can extract small
windows from pinned PROJ geodetic TIFF releases. Direct study requests take
a declared extract, unverified until checked against the original full file.
"""
from __future__ import annotations

from csv import writer
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO, StringIO
from math import ceil, dist, floor, fsum
from pathlib import Path

from .civil_geometry import (CivilError, count, label, mapping, named, number, positive,
                             require, sequence, xyz)
from .civil_projection import geodetic_to_grid


@dataclass(frozen=True)
class Model:
    input_crs: str
    vertical_crs: str
    height_datum: str
    west: int
    north: int
    width: int
    height: int
    file: str
    digest: str


MODELS={
    "NZGeoid2009":Model("EPSG:4959","EPSG:4440","NZVD2009",160,-25,1201,2101,
                        "nz_linz_nzgeoid2009.tif",
                        "d3b60ad5ad1066a72bab43a29c8d50f55d750665bd8dc516511aef1f1cbc58d6"),
    "NZGeoid2016":Model("EPSG:4959","EPSG:7839","NZVD2016",160,-25,1201,2101,
                        "nz_linz_nzgeoid2016.tif",
                        "b986261d778e30b52b7d9ae24280c704c280c13bb02e51f3dca65fa862d1f027"),
    "AUSGeoid2020":Model("EPSG:7843","EPSG:5711","AHD",93,-8,4860,3180,
                         "au_ga_AUSGeoid2020_20180201.tif",
                         "1eb8bc33f6bf27e6f16d277ad4f38d92ffaec33a7e6e355b6f840a7ab79998af")}
_GRID_SIZE=6
_MAX_BYTES=16*1024*1024


def _model(spec):
    name=label(spec.get("model"),"geoid model",80)
    require(name in MODELS,"Unknown geoid model")
    return MODELS[name]


def _indices(model,lon,lat):
    # The pin identifies a one arc-minute point lattice with these exact
    # poles. Avoid propagating decimal GeoTIFF step roundoff at a node.
    def index(t,n):
        require(-1e-10<=t<=n-1+1e-10,"Outside height model")
        return float(round(t)) if abs(round(t)-t)<1e-10 else t
    return index((lon-model.west)*60,model.width),index((model.north-lat)*60,model.height)


def extract(data,spec):
    """Sample only the supported pinned sources. Caller supplies trusted bytes."""
    model=_model(spec)
    require(isinstance(data,bytes) and 0<len(data)<=_MAX_BYTES and sha256(data).hexdigest()==model.digest,
            "Full geoid file SHA-256 differs from the pinned PROJ model")
    try:
        import tifffile
    except ImportError as exc:
        raise CivilError("Full geoid files require local tifffile and imagecodecs. Supply a verified extract") from exc
    origins=set()
    for _,p in named(spec.get("points"),"geoid points",5000):
        lon,lat,_=xyz(p.get("lon_lat_h"),"longitude, latitude, ellipsoid height")
        col,row=_indices(model,lon,lat)
        origins.add((min(model.width-_GRID_SIZE,max(0,floor(col)-2)),
                     min(model.height-_GRID_SIZE,max(0,floor(row)-2))))
    require(1<=len(origins)<=2048,"Use 1 to 2048 height model patches")
    try:
        with tifffile.TiffFile(BytesIO(data)) as tif:
            page=tif.pages[0]
            meta=tif.geotiff_metadata
            require(len(tif.pages)==1 and page.shape==(model.height,model.width)
                    and meta["GTRasterTypeGeoKey"]==2
                    and meta["VerticalCSTypeGeoKey"]==int(model.input_crs.split(":")[1])
                    and meta["ModelTiepoint"]==[0.,0.,0.,model.west,model.north,0.]
                    and all(abs(s-1/60)<1e-12 for s in meta["ModelPixelScale"][:2])
                    and "VERTICAL_OFFSET_GEOGRAPHIC_TO_VERTICAL" in page.tags[42112].value,
                    "Unexpected geodetic grid metadata")
            raster=page.asarray()
    except (ImportError,ValueError,KeyError,OSError,RuntimeError) as exc:
        raise CivilError("Cannot decode the pinned TIFF. Check local tifffile and imagecodecs") from exc
    patches=[]
    for i,j in sorted(origins):
        offsets=[]
        for r in range(j,j+_GRID_SIZE):
            values=[float(x) for x in raster[r,i:i+_GRID_SIZE]]
            offsets.append([None if x==-32768 else x for x in values])
        patches.append(dict(start_col=i,start_row=j,offsets_m=offsets))
    return dict(source_sha256=model.digest,patches=patches)


def load_grid(request,directory,*,partial=False):
    """Replace one sibling GeoTIFF by small replayable arrays before analysis."""
    spec=request.get("geoid")
    if not isinstance(spec,dict) or "file" not in spec:
        return request,None
    try:
        options=dict(spec)
        name=Path(label(options.pop("file"),"geoid filename"))
        require(len(name.parts)==1 and not name.is_absolute() and name.name not in (".",".."),
                "Keep geoid data beside the request")
        path=directory/name
        require(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=_MAX_BYTES,
                "Supply a regular geoid file up to 16 MiB")
        require("grid" not in options,"Supply one geoid grid or file")
        data=path.read_bytes()
        options["grid"]=extract(data,options)
        receipt=dict(file=name.name,bytes=len(data),sha256=options["grid"]["source_sha256"],
                     verified_pinned_source=True)
    except (CivilError,OSError) as exc:
        reason=str(exc) if isinstance(exc,CivilError) else "Cannot read the geoid file"
        if not partial:
            raise CivilError(reason) from exc
        options=receipt=dict(unavailable=" ".join(reason.split())[:512])
    return request|{"geoid":options},receipt


def _grid(model,raw):
    mapping(raw,"geoid grid","source_sha256 patches")
    require(raw.get("source_sha256")==model.digest,"Unknown source or grid version for geoid patches")
    nodes={}
    origins=set()
    for patch in sequence(raw.get("patches"),"geoid patches",1,2048):
        mapping(patch,"geoid patch","start_col start_row offsets_m")
        col=count(patch.get("start_col"),"geoid start column",0,model.width-_GRID_SIZE)
        row=count(patch.get("start_row"),"geoid start row",0,model.height-_GRID_SIZE)
        require((col,row) not in origins,"Duplicate geoid patch origin")
        origins.add((col,row))
        for j,line in enumerate(sequence(patch.get("offsets_m"),"offset rows",_GRID_SIZE,_GRID_SIZE),row):
            for i,z in enumerate(sequence(line,"offset columns",_GRID_SIZE,_GRID_SIZE),col):
                value=number(z,"height correction",-150,150) if z is not None else None
                require(nodes.setdefault((i,j),value)==value,"Overlapping height model nodes disagree")
    return nodes


def _value(model,nodes,x,y):
    """Bilinear interpolation. All four nodes must exist, even for boundary queries."""
    i=min(floor(x),model.width-2)
    j=min(floor(y),model.height-2)
    # On a patch boundary, prefer the right or lower cell if present.
    # At an exact knot either adjacent cell represents the same value.
    ii=[i,i-1] if x==i and i>0 else [i]
    jj=[j,j-1] if y==j and j>0 else [j]
    for c in ii:
        for r in jj:
            corners=[(c,r),(c+1,r),(c,r+1),(c+1,r+1)]
            if any(nodes.get(p) is None for p in corners):
                continue
            u,v=x-c,y-r
            weights=[(1-u)*(1-v),u*(1-v),(1-u)*v,u*v]
            values=[nodes[p] for p in corners]
            height=fsum(w*z for w,z in zip(weights,values))
            return height,dict(northwest_col_row=[c,r],node_offsets_m=values,weights=weights)
    raise CivilError("Outside the supplied geoid patches or missing one of four nodes")


def _limits(spec):
    raw=mapping(spec.get("limits"),"height comparison limits","source horizontal_m height_m")
    return dict(source=label(raw.get("source"),"comparison basis",800),
                horizontal_m=positive(raw.get("horizontal_m"),"horizontal limit",100),
                height_m=positive(raw.get("height_m"),"height limit",100))


def _test(raw):
    fields="longitude_arcsec latitude_arcsec ellipsoid_m separation_m ground_offset_m"
    mapping(raw,"height sensitivity","source "+fields)
    values={key:number(raw.get(key),key,0,60 if key.endswith("arcsec") else 100) for key in fields.split()}
    return dict(source=label(raw.get("source"),"height sensitivity basis",800),**values)


def _box(model,nodes,x,y,test,height,ground):
    """A bilinear function has its rectangle extrema at corners, cell by cell."""
    def samples(centre,radius,n):
        a,b=centre-radius,centre+radius
        require(0<=a<=b<=n-1,"The sensitivity box crosses the geoid extent")
        return sorted({a,b,*range(ceil(a),floor(b)+1)})
    cols=samples(x,test["longitude_arcsec"]/60,model.width)
    rows=samples(y,test["latitude_arcsec"]/60,model.height)
    values=[_value(model,nodes,c,r)[0] for r in rows for c in cols]
    # An exact grid line can be supported by either side. Check each
    # intervening open cell too, to detect internal no-data holes.
    def midpoints(v):
        return [(a+b)*.5 for a,b in zip(v,v[1:])] or v
    for col in midpoints(cols):
        for row in midpoints(rows):
            _value(model,nodes,col,row)
    delta=test["ellipsoid_m"]+test["separation_m"]+(test["ground_offset_m"] if ground else 0)
    nominal=_value(model,nodes,x,y)[0]
    lower=height+nominal-max(values)-delta
    upper=height+nominal-min(values)+delta
    return dict(offset_extrema_m=[min(values),max(values)],height_range_m=[lower,upper],
                max_change_m=max(height-lower,upper-height),evaluated_nodes=len(values))


def _point(key,p,model,nodes,frame,limits,test):
    mapping(p,"geoid point","id source lon_lat_h reference_xyz_m ground_offset_m")
    source=label(p.get("source"),"geoid point source",800)
    lon,lat,h=xyz(p.get("lon_lat_h"),"longitude, latitude, ellipsoid height")
    east,north=geodetic_to_grid((lon,lat),model.input_crs,frame.crs)
    frame.check([(east,north)])
    col,row=_indices(model,lon,lat)
    n,trace=_value(model,nodes,col,row)
    level=h-n
    ground="ground_offset_m" in p
    require(not (ground and "reference_xyz_m" in p),"Keep reference and ground observations separate")
    offset=number(p.get("ground_offset_m",0),"signed offset to ground",-100,100)
    height=number(level+offset,"derived height",-12000,12000)
    result=dict(id=key,source=source,lon_lat_h=[lon,lat,h],xy_m=[east,north],separation_m=n,
                height_m=level,interpolation=trace,role="ground" if ground else "observation")
    if ground:
        result.update(ground_offset_m=offset,ground_m=height)
    if "reference_xyz_m" in p:
        ref=xyz(p["reference_xyz_m"],"reference mark")
        frame.check([ref])
        horizontal=dist((east,north),ref[:2])
        error=height-ref[2]
        result.update(role="reference",reference_xyz_m=list(ref),horizontal_error_m=horizontal,
                      height_residual_m=error,within_limits=horizontal<=limits["horizontal_m"]
                      and abs(error)<=limits["height_m"])
    if test:
        result["sensitivity"]=_box(model,nodes,col,row,test,height,ground)
    return result


def geoid(spec,frame):
    mapping(spec,"geoid")
    if "unavailable" in spec:
        raise CivilError(label(spec["unavailable"],"height model error",512))
    mapping(spec,"geoid","model input_crs axis_order source onshore grid points limits sensitivity")
    model=_model(spec)
    source=label(spec.get("source"),"geoid source",800)
    require(frame.vertical_datum==model.height_datum and spec.get("input_crs")==model.input_crs,
            "Geographic 3D source, model and study height datum must match")
    require(spec.get("axis_order")=="longitude_latitude_ellipsoid_height",
            "Use longitude, latitude in decimal degrees and ellipsoid height in metres")
    require(spec.get("onshore") is True,"Declare an onshore site for this height study")
    nodes=_grid(model,spec.get("grid"))
    limits=_limits(spec)
    test=_test(spec["sensitivity"]) if "sensitivity" in spec else None
    data={}
    issues=[]
    for key,p in named(spec.get("points"),"geoid points",5000):
        try:
            item=_point(key,p,model,nodes,frame,limits,test)
            data[key]=item
            if not item.get("within_limits",True):
                issues.append(dict(id=key,reason="Reference position or height exceeds the declared limit"))
        except CivilError as exc:
            issues.append(dict(id=key,reason=str(exc)))
    require(data or issues,"Supply at least one height observation")
    references=sum(r["role"]=="reference" for r in data.values())
    return dict(source=source,model=spec["model"],model_file=model.file,declared_sha256=model.digest,
                input_crs=model.input_crs,target_crs=frame.crs,vertical_crs=model.vertical_crs,
                axis_order=spec["axis_order"],node_order=["NW","NE","SW","SE"],onshore_declared=True,
                interpolation="bilinear, 1 arcminute",nodes=len(nodes),points=data,limits=limits,
                sensitivity=test,references=references,eligible_for_link=bool(references and not issues),
                errors=issues,review_required=True,
                limitations=["Only the CLI full-file receipt verifies the original grid bytes.",
                             "The derived height subtracts the model separation from the ellipsoid height.",
                             "No epoch shift, site calibration, land mask or vertical control verification.",
                             "A sensitivity box tests supplied assumptions. It excludes terrain interpolation error."])


def ground_survey(spec,record):
    """Select explicit corrected ground points only. Keep reference marks out of the TIN."""
    if not isinstance(spec,dict) or "geoid_points" not in spec:
        return spec
    mapping(spec,"corrected survey","geoid_points breaklines faces")
    require(record and record["eligible_for_link"],"Resolve the geoid reference and point checks first")
    ids=[label(v,"corrected point ID",100) for v in sequence(spec["geoid_points"],"corrected survey",3,5000)]
    require(len(set(ids))==len(ids),"Repeated corrected point")
    rows=record["points"]
    require(all(k in rows and rows[k]["role"]=="ground" for k in ids),
            "Select only explicit ground observations for terrain")
    survey=dict(points=[[*rows[k]["xy_m"],rows[k]["ground_m"]] for k in ids])
    for key in ("breaklines","faces"):
        if key in spec:
            survey[key]=spec[key]
    if record["sensitivity"]:
        survey["vertical_uncertainty_m"]=max(rows[k]["sensitivity"]["max_change_m"] for k in ids)
    return survey


def geoid_csv(record):
    out=StringIO(newline="")
    table=writer(out,lineterminator="\n")
    table.writerow("id role longitude_deg latitude_deg ellipsoid_m east_m north_m separation_m height_m "
                   "ground_offset_m ground_m horizontal_error_m height_residual_m within_limits "
                   "nw_col nw_row nw_m ne_m sw_m se_m weight_nw weight_ne weight_sw weight_se "
                   "tested_min_m tested_max_m source".split())
    for row in record["points"].values():
        trace=row["interpolation"]
        fields="ground_offset_m ground_m horizontal_error_m height_residual_m within_limits"
        values=[row["id"],row["role"],*row["lon_lat_h"],*row["xy_m"],row["separation_m"],row["height_m"],
                *(row.get(k) for k in fields.split()),*trace["northwest_col_row"],*trace["node_offsets_m"],
                *trace["weights"],*row.get("sensitivity",{}).get("height_range_m",[None,None]),row["source"]]
        table.writerow(["'"+v if isinstance(v,str) and v.startswith(("=","-","+","@")) else v for v in values])
    return out.getvalue().encode()
