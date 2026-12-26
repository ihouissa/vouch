"""Explicit local survey file readers and optional offline projection checks."""
from __future__ import annotations

import csv
from hashlib import sha256
from io import BytesIO
from math import dist, isfinite
from pathlib import Path
from xml.etree import ElementTree as ET

from ._dxf import read_dxf
from .civil_crop import MAX_SOURCE, MAX_STREAM, Window, checked_hash, read_blocks, rectangle, text_rows
from .civil_geometry import (EPS, CivilError, bounds, count, label, mapping, named, positive,
                             require, sequence, xy, xyz)
from .civil_levels import expand as expand_levels, source_frame
from .civil_terrain import Frame, MAX_CLOUD, MAX_GRID

MAX_FILE = 64*1024*1024
LAND_NS = "http://www.landxml.org/schema/LandXML-1.2"
VERTICAL = {"NZVD2016":7839,"NZVD2009":4440,"AHD":5711}


def _point(fields):
    vals = sequence(fields,"east, north, level",3,3)
    return list(xyz(tuple(float(x) for x in vals)))


def _points(lines,kind,crop):
    if kind=="csv":
        rows = csv.reader(lines,strict=True)
        require(next(rows,None)==["east_m","north_m","level_m"],
                "Expected CSV header east_m,north_m,level_m")
    else:
        rows = (s.split() for s in lines if s.strip() and not s.lstrip().startswith("#"))
    points = []
    excluded=0
    for i,row in enumerate(rows):
        require(i<MAX_SOURCE,"Crop point file before import")
        p=_point(row)
        if crop and not (crop[0]-EPS<=p[0]<=crop[2]+EPS and crop[1]-EPS<=p[1]<=crop[3]+EPS):
            excluded+=1
            continue
        require(len(points)<MAX_CLOUD,"Crop point file before triangulation")
        points.append(p)
    require(not crop or len(points)>=3,"Crop must include at least three survey points")
    return dict(points=points),dict(records=len(points)+excluded,excluded_points=excluded,
                                   accepted_points=len(points))


def _ascii_grid(text,crop):
    lines = iter(line.split() for line in text if line.strip())
    header = {}
    for _ in range(6):
        row = next(lines,[])
        require(len(row)==2,"Expected six ASCII grid header rows including NoData")
        header[row[0].lower()] = row[1]
    centre = "xllcenter" in header
    x,y = ("xllcenter","yllcenter") if centre else ("xllcorner","yllcorner")
    require(set(header)=={"ncols","nrows","cellsize","nodata_value",x,y},"Invalid ASCII grid header")
    width,height = (count(int(header[k]),k,2,MAX_GRID) for k in ("ncols","nrows"))
    spacing = positive(float(header["cellsize"]),"cellsize")
    shift = 0 if centre else spacing/2
    origin = [float(header[k])+shift for k in (x,y)]
    window=Window.select(origin,[spacing,spacing],width,height,crop)
    nodata = float(header["nodata_value"])
    rows = []
    seen=0
    for row in lines:
        require(seen<height and len(row)==width,"Wrong ASCII grid dimensions")
        seen+=1
        if not window.bottom<=height-seen<window.top:
            continue
        values = [float(s) for s in row[window.left:window.right]]
        require(all(v!=nodata and isfinite(v) for v in values),"ASCII grid contains NoData")
        rows.append(values)
    require(seen==height,"Truncated ASCII grid")
    return (window.raster(rows[::-1]),
            dict(**window.report(),location="centres" if centre else "shifted corner to centres"))


def _dxf(data):
    document = read_dxf(data,require_z=True)
    points,faces,lookup,layers = [],[],{},set()
    for item in document["entities"]:
        require(item["type"]=="3DFACE" and len(item["points"])==3,
                "Supply triangular 3DFACE terrain only. Resolve quadrilateral diagonals first")
        layers.add(item["layer"])
        face = []
        for p in item["points"]:
            key = tuple(p)
            if key not in lookup:
                lookup[key] = len(points)
                points.append(p)
            face.append(lookup[key])
        faces.append(face)
    return dict(points=points,faces=faces),dict(layers=sorted(layers),scale_to_m=document["source_length_to_m"])


def _landxml(text, frame):
    require("<!" not in text and "\x00" not in text,"LandXML declarations and entities are unsupported")
    root = ET.fromstring(text)
    ns = "{"+LAND_NS+"}"
    require(root.tag==ns+"LandXML" and root.get("version")=="1.2","Expected LandXML 1.2")
    units = root.findall(ns+"Units")
    require(len(units)==1 and len(units[0])==1 and units[0][0].tag==ns+"Metric"
            and units[0][0].get("linearUnit")=="meter","Expected metric LandXML in metres")
    systems = root.findall(ns+"CoordinateSystem")
    require(len(systems)<=1,"Multiple LandXML coordinate systems")
    if systems:
        crs = systems[0]
        name = crs.get("name","")
        codes = set()
        if name=="LOCAL" or name.startswith("EPSG:"):
            codes.add(name)
        if "epsgCode" in crs.attrib:
            codes.add("EPSG:"+crs.get("epsgCode"))
        require(codes=={frame.crs},"Check LandXML EPSG code and horizontal reference")
        datums = {frame.vertical_datum}
        if frame.vertical_datum in VERTICAL:
            datums.add("EPSG:"+str(VERTICAL[frame.vertical_datum]))
        require(crs.get("verticalDatum") in datums,"Check LandXML vertical datum")
        require(not len(crs),"LandXML coordinate transforms are unsupported")
    surfaces = root.findall(f"{ns}Surfaces/{ns}Surface")
    require(len(surfaces)==1,"Choose one LandXML surface before import")
    definitions = surfaces[0].findall(ns+"Definition")
    require(len(definitions)==1 and definitions[0].get("surfType")=="TIN","Expected one TIN definition")
    definition = definitions[0]
    require(len(definition)==2 and {el.tag for el in definition}=={ns+"Pnts",ns+"Faces"},
            "Supply explicit TIN points and final faces only")
    lookup,points,faces = {},[],[]
    for el in definition.find(ns+"Pnts"):
        require(el.tag==ns+"P" and not len(el),"Unsupported point element")
        key = label(el.get("id"),"LandXML point id",100)
        require(key not in lookup,"Repeated LandXML point id")
        north,east,z = sequence((el.text or "").split(),"north east level",3,3)
        lookup[key] = len(points)
        points.append(_point((east,north,z)))
    hidden = 0
    for el in definition.find(ns+"Faces"):
        require(el.tag==ns+"F" and not len(el),"Unsupported face element")
        ids = sequence((el.text or "").split(),"LandXML face",3,3)
        require(all(k in lookup for k in ids),"Unknown LandXML point reference")
        require(el.get("i","false") in {"false","true","0","1"},"Invalid invisible face flag")
        if el.get("i") in ("true","1"):
            hidden += 1
            continue
        faces.append([lookup[k] for k in ids])
    if hidden:
        used = sorted({p for f in faces for p in f})
        remap = {old:new for new,old in enumerate(used)}
        points = [points[k] for k in used]
        faces = [[remap[k] for k in f] for f in faces]
    return (dict(points=points,faces=faces),
            dict(surface=surfaces[0].get("name"),hidden_faces=hidden,crs_in_file=bool(systems)))


def _projection():
    try:
        import pyproj
    except ImportError as exc:
        raise CivilError("Projection checks need the optional local pyproj package") from exc
    require(not pyproj.network.is_network_enabled(),"Disable PROJ networking before offline projection")
    return pyproj


def check_controls(frame, spec):
    """Project in the same geodetic datum. No epoch or level transformation."""
    mapping(spec,"controls","geodetic_crs tolerance_m points")
    require(frame.crs!="LOCAL","Use a projected CRS for geodetic control checks")
    src = "EPSG:4167" if frame.crs=="EPSG:2193" else "EPSG:7844"
    require(spec.get("geodetic_crs")==src,f"Expected {src} longitude and latitude")
    tolerance = positive(spec.get("tolerance_m"),"tolerance_m",10)
    pyproj = _projection()
    transform = pyproj.Transformer.from_crs(src,frame.crs,always_xy=True,allow_ballpark=False,
                                            only_best=True)
    results = []
    for key,item in named(spec.get("points"),"control points"):
        mapping(item,"control point","id lon_lat_deg expected_xy_m")
        lon,lat = xy(item.get("lon_lat_deg"),"longitude,latitude")
        expected = xy(item.get("expected_xy_m"),"expected projected position")
        frame.check([expected])
        west,south,east,north = transform.target_crs.area_of_use.bounds
        require(west<=lon<=east and south<=lat<=north,"Point outside projection area. Check zone and order")
        e,n = transform.transform(lon,lat,errcheck=True)
        offset = dist((e,n),expected)
        results.append(dict(id=key,projected_xy_m=[e,n],error_m=offset,within_tolerance=offset<=tolerance))
    require(results,"Supply at least one control point")
    return dict(geodetic_crs=src,projected_crs=frame.crs,tolerance_m=tolerance,
                engine="pyproj "+pyproj.__version__,points=results,
                all_within_tolerance=all(p["within_tolerance"] for p in results),
                vertical_check=False)


def _las(stream,kind,frame,crop):
    try:
        import laspy
        import numpy as np
    except ImportError as exc:
        raise CivilError("LAS and LAZ import needs the optional local laspy and lazrs packages") from exc
    _projection()
    points = []
    other = withheld = flagged = total = excluded = 0
    with laspy.open(stream,closefd=False) as file:
        header = file.header
        require(header.are_points_compressed==(kind=="laz"),"Check LAS or LAZ compression declaration")
        require(header.point_count<=(MAX_SOURCE if crop else 2000000),
                "Crop large LAS inputs. Maximum 2,000,000 source records or 100,000,000 with a crop")
        require(all(isfinite(s) for s in header.offsets),"Invalid LAS origin")
        require(all(isfinite(s) and s>0 for s in header.scales),"Invalid LAS scale")
        embedded = header.parse_crs()
        if embedded is not None:
            crs = embedded.sub_crs_list if embedded.is_compound else [embedded]
            require(crs[0].is_projected and f"EPSG:{crs[0].to_epsg()}"==frame.crs,
                    "Check LAS horizontal CRS")
            if len(crs)>1:
                require(len(crs)==2 and crs[1].to_epsg()==VERTICAL.get(frame.vertical_datum),
                        "Check LAS vertical datum")
        for block in file.chunk_iterator(25000):
            total += len(block)
            mask = block.classification==2
            other += int((~mask).sum())
            withheld += int((mask & (block.withheld!=0)).sum())
            mask &= block.withheld==0
            synthetic = block.synthetic!=0
            if header.point_format.id>=6:
                synthetic |= block.overlap!=0
            flagged += int((mask & synthetic).sum())
            mask &= ~synthetic
            if crop:
                xs,ys=np.asarray(block.x),np.asarray(block.y)
                inside=(xs>=crop[0]-EPS)&(ys>=crop[1]-EPS)&(xs<=crop[2]+EPS)&(ys<=crop[3]+EPS)
                excluded+=int((mask & ~inside).sum())
                mask&=inside
            require(len(points)+int(mask.sum())<=MAX_CLOUD,"Crop ground observations before triangulation")
            points.extend([float(x),float(y),float(z)] for x,y,z in zip(block.x[mask],block.y[mask],block.z[mask]))
        require(total==header.point_count,"Truncated point cloud")
        require(total==other+withheld+flagged+excluded+len(points),"LAS classification counts disagree")
        info = dict(ground_outside_crop=excluded,point_format=header.point_format.id,records=total,other_class=other,
                    ground_withheld=withheld,ground_synthetic_or_overlap=flagged,ground_accepted=len(points),
                    crs_in_file=embedded is not None,engine="laspy "+laspy.__version__)
    require(len(points)>=3,"Insufficient classified ground observations")
    return dict(points=points),info


def _geotiff(stream,frame,crop):
    try:
        import tifffile
    except ImportError as exc:
        raise CivilError("GeoTIFF needs the optional local tifffile and imagecodecs packages") from exc
    with tifffile.TiffFile(stream) as file:
        page = file.pages[0]
        tags = file.geotiff_metadata
        require(tags and len(page.shape)==2 and page.samplesperpixel==1 and page.dtype.kind in "fiu",
                "Supply a cropped, single-band GeoTIFF")
        require(tags.get("GTModelTypeGeoKey")==1 and "ModelTransformation" not in tags
                and page.tags.get(34264) is None,"Expected a north-up projected GeoTIFF")
        require(page.tags.valueof(274,1)==1 and page.tags.get(42112) is None,
                "Normalise TIFF orientation and band metadata before import")
        require(tags.get("ProjectedCSTypeGeoKey")==int(frame.crs.split(":")[-1])
                if frame.crs!="LOCAL" else False,"Check GeoTIFF projected EPSG code")
        require(tags.get("ProjLinearUnitsGeoKey",9001)==9001
                and tags.get("VerticalUnitsGeoKey",9001)==9001,"Expected metric GeoTIFF")
        if "VerticalCSTypeGeoKey" in tags:
            require(tags["VerticalCSTypeGeoKey"]==VERTICAL[frame.vertical_datum],
                    "Check GeoTIFF vertical datum")
        raster_type = tags.get("GTRasterTypeGeoKey")
        require(raster_type in (1,2),"Declare PixelIsArea or PixelIsPoint")
        dx,dy,dz = sequence(tags.get("ModelPixelScale"),"ModelPixelScale",3,3)
        i,j,k,x,y,z = sequence(tags.get("ModelTiepoint"),"ModelTiepoint",6,6)
        require(dx>0 and dy>0 and dz in (0,1) and (i,j,k,z)==(0,0,0,0),
                "Expected an upper-left tiepoint and unscaled levels")
        rows,cols = page.shape
        shift = .5 if raster_type==1 else 0.
        origin = [x+shift*dx,y-(rows-1+shift)*dy]
        window=Window.select(origin,(dx,dy),cols,rows,crop)
        heights,pieces=read_blocks(page,window)
        nodata = page.tags.valueof(42113)
        if nodata is not None:
            require(all(v!=float(nodata) for row in heights for v in row),"GeoTIFF contains NoData")
        require(all(isfinite(v) for row in heights for v in row),"GeoTIFF contains non-finite levels")
    return window.raster(heights),dict(
        **window.report(),selected_blocks=pieces,pixel="area" if shift else "point",crs_in_file=True,
        engine="tifffile "+tifffile.__version__)


def _read_stream(stream,kind,frame,crop,size,digest):
    label(kind,"survey format")
    require(not crop or kind in ("csv","xyz","asc","las","laz","geotiff"),
            "Use a measured point file or raster for crop_m. Supplied faces must remain intact")
    try:
        if kind in ("csv","xyz"):
            survey,info=_points(text_rows(stream),kind,crop)
        elif kind=="asc":
            survey,info=_ascii_grid(text_rows(stream),crop)
        elif kind=="dxf":
            survey,info=_dxf(stream.read())
        elif kind=="landxml":
            survey,info=_landxml(stream.read().decode("utf-8-sig"),frame)
        elif kind in ("las","laz"):
            survey,info=_las(stream,kind,frame,crop)
        elif kind=="geotiff":
            survey,info=_geotiff(stream,frame,crop)
        else:
            raise CivilError(f"Unsupported survey format {kind}")
    except CivilError:
        raise
    except Exception as exc:
        raise CivilError(f"Invalid {kind} survey. {exc}") from exc
    receipt=dict(format=kind,bytes=size,sha256=digest,crs_in_file=False)
    if crop:
        receipt["crop_m"]=list(crop)
        receipt["inclusive_tolerance_m"]=EPS
        if "grid" in survey:
            grid=survey["grid"]
            x,y=grid["origin"]
            dx,dy=grid["spacing"]
            extent=[x,y,x+dx*(info["columns"]-1),y+dy*(info["rows"]-1)]
        else:
            extent=list(bounds(survey["points"]))
        receipt["selected_sample_bounds_m"]=extent
    return survey,receipt|info


def read_survey(data: bytes,kind:str,frame:Frame,*,crop_m=None):
    """Decode in-memory survey bytes. Use a local file for larger sources."""
    require(isinstance(data,bytes) and 0<len(data)<=MAX_FILE,"Expected file bytes up to 64 MiB")
    crop=rectangle(crop_m,frame) if crop_m is not None else None
    return _read_stream(BytesIO(data),kind,frame,crop,len(data),sha256(data).hexdigest())


def _path(directory,spec,*,large=False):
    relative = Path(label(spec.get("file"),"survey file"))
    require(len(relative.parts)==1 and not relative.is_absolute() and relative.name not in (".",".."),
            "Keep the survey file beside the request")
    path = directory/relative
    limit=MAX_STREAM if large else MAX_FILE
    require(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=limit,
            f"Supply a regular survey file up to {limit//1024**2} MiB")
    return path


def _local(directory, spec, frame):
    if "file" in spec:
        mapping(spec,"survey file","file format breaklines vertical_uncertainty_m crop_m")
        crop=rectangle(spec["crop_m"],frame) if "crop_m" in spec else None
        path=_path(directory,spec,large=crop is not None)
        before=path.stat()
        with path.open("rb") as stream:
            length,digest=checked_hash(stream)
            require(length==before.st_size,"Survey file size changed during import")
            survey,info=_read_stream(stream,spec.get("format"),frame,crop,length,digest)
        after=path.stat()
        require((before.st_dev,before.st_ino,before.st_mtime_ns,before.st_size)==
                (after.st_dev,after.st_ino,after.st_mtime_ns,after.st_size),
                "Survey file changed during import")
        info["file"]=path.name
    else:
        survey,info=dict(spec),{}
    for key in ("vertical_uncertainty_m","breaklines"):
        if key in spec:
            survey[key] = spec[key]
    if "crop_m" in spec and isinstance(spec.get("breaklines"),list):
        require(all(isinstance(item,dict) and "xyz_m" in item for item in spec["breaklines"]),
                "Use measured xyz_m or a DXF companion for breaklines on a cropped source")
    if isinstance(spec.get("breaklines"),dict):
        from .civil_breaklines import match_dxf
        descriptor=spec["breaklines"]
        path=_path(directory,descriptor)
        survey["breaklines"],receipt=match_dxf(path.read_bytes(),survey,descriptor)
        info["breaklines"]=dict(file=path.name,**receipt)
    return survey,info


def load_surveys(request: dict, directory: Path, *, partial=False):
    """CLI-only expansion. Never expose a path reader through the study API."""
    frame = Frame.read(mapping(request,"study"))
    receipts = {}
    def expand(spec,ident):
        if isinstance(spec,dict) and ("file" in spec or isinstance(spec.get("breaklines"),dict)
                                     or "level_change" in spec):
            try:
                if "level_change" in spec:
                    require(ident=="ground","Only original survey levels may use a level change")
                    options=dict(spec)
                    change=options.pop("level_change")
                    original=source_frame(change,frame)
                    survey,info=_local(directory,options,original)
                    survey["level_change"],grids=expand_levels(change,survey,directory)
                    if grids:
                        info["level_grids"]=grids
                else:
                    survey,info = _local(directory,spec,frame)
            except (CivilError,OSError) as exc:
                if not partial:
                    raise
                # Keep recovered packages reproducible and inert, with no active file paths.
                message = str(exc) if isinstance(exc,CivilError) else "Cannot read the local file"
                reason = " ".join(message.split())[:512]
                receipts[ident] = dict(unavailable=reason)
                return {"unavailable":reason}
            receipts[ident] = info
            return survey
        return spec
    result = dict(request)
    if "survey" in request:
        result["survey"] = expand(request["survey"],"ground")
    if "surfaces" in request:
        result["surfaces"] = [dict(s,survey=expand(s.get("survey"),"surface/"+key))
                              for key,s in named(request["surfaces"],"surfaces")]
    return result,receipts
