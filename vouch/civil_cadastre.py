"""Read cropped projected parcel polygons from a local GeoPackage feature layer."""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
from math import isfinite
from pathlib import Path
import re
import sqlite3
from struct import calcsize,unpack_from

from .civil_geometry import CivilError,bounds,count,label,mapping,require,xy
from .civil_terrain import Frame

MAX_PACKAGE=32*1024*1024


class _ParcelReader:
    """GeoPackageBinary and ISO 2D polygon WKB. Nested byte orders are independent."""
    def __init__(self,raw):
        require(isinstance(raw,bytes) and 12<=len(raw)<=2*1024*1024,"Invalid parcel geometry size")
        self.raw=raw
        self.offset=0
        self.point_count=0

    def read(self,pattern):
        size=calcsize(pattern)
        require(self.offset+size<=len(self.raw),"Truncated parcel geometry")
        item=unpack_from(pattern,self.raw,self.offset)
        self.offset+=size
        return item

    def _type(self):
        byte,=self.read("<B")
        require(byte in (0,1),"Invalid WKB byte order")
        endian="<" if byte else ">"
        code,=self.read(endian+"I")
        require(code in (3,6),"Use 2D Polygon or MultiPolygon features")
        return endian,code

    def _polygon(self,endian):
        rings,=self.read(endian+"I")
        points=[]
        for _ in range(count(rings,"polygon rings",1,41)):
            n,=self.read(endian+"I")
            self.point_count+=n-1
            require(self.point_count<=10000,"Crop the parcel input")
            loop=[list(xy(self.read(endian+"dd"),"parcel vertex")) for _ in range(count(n,"ring points",4,512))]
            require(loop[0]==loop[-1],"A GeoPackage parcel ring must close exactly")
            points.append(loop[:-1])
        result=dict(boundary=points[0])
        if len(points)>1:
            result["holes"]=points[1:]
        return result

    def geometry(self,srs,kind,frame):
        magic,version,flags=self.read("<2sBB")
        require(magic==b"GP" and version==0 and flags in (0,1,2,3),
                "Expected standard nonempty 2D GeoPackage geometry")
        endian="<" if flags&1 else ">"
        require(self.read(endian+"i")[0]==srs,"Parcel and layer coordinate references differ")
        box=self.read(endian+"dddd") if flags&2 else None
        endian,code=self._type()
        require(kind=="GEOMETRY" or kind=={3:"POLYGON",6:"MULTIPOLYGON"}[code],
                "Declared geometry type and parcel data differ")
        if code==3:
            parts=[self._polygon(endian)]
        else:
            n,=self.read(endian+"I")
            parts=[]
            for _ in range(count(n,"multipart parcel pieces",1,40)):
                suborder,nested=self._type()
                require(nested==3,"Expected a polygon member in the multipart geometry")
                parts.append(self._polygon(suborder))
        require(self.offset==len(self.raw),"Unexpected bytes after parcel geometry")
        points=[p for part in parts for r in [part["boundary"],*part.get("holes",[])] for p in r]
        frame.check(points)
        if box:
            x,y,u,v=bounds(points)
            require(all(map(isfinite,box)) and box[0]<=x+1e-7 and box[1]>=u-1e-7
                    and box[2]<=y+1e-7 and box[3]>=v-1e-7,"Invalid parcel envelope")
        return parts[0] if len(parts)==1 else dict(parts=parts)


def _quoted(value):
    """Only quote validated feature and column names, never values or expressions."""
    name=label(value,"layer or field",120)
    require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9 ._-]*",name),"Unsupported parcel layer or field name")
    return '"'+name+'"'


def _ordinary_table(db,name):
    record=db.execute("SELECT type,sql FROM sqlite_schema WHERE name=?",(name,)).fetchone()
    require(record is not None and record[0]=="table" and isinstance(record[1],str)
            and re.match(r"^CREATE\s+TABLE\s",record[1],re.I),
            "Expected an ordinary GeoPackage table")


def _read_layer(db,spec,frame):
    layer=label(spec.get("layer"),"parcel layer",120)
    source=label(spec.get("source"),"parcel source")
    field=label(spec.get("id_field"),"parcel ID field",120)
    require(("zone_field" in spec)!=("zone" in spec),"Supply a zone field or an explicit zone")
    zone_key=label(spec["zone_field"],"zone field",120) if "zone_field" in spec else None
    zone=None if zone_key else label(spec["zone"],"zone")
    require(db.execute("PRAGMA application_id").fetchone()==(0x47504b47,),"Expected a GeoPackage")
    version=db.execute("PRAGMA user_version").fetchone()[0]
    require(10200<=version<20000,"Use GeoPackage 1.2 or a later 1.x version")
    for table in ("gpkg_contents","gpkg_geometry_columns","gpkg_spatial_ref_sys",layer):
        _ordinary_table(db,table)
    selected=db.execute("SELECT column_name,geometry_type_name,srs_id,z,m FROM gpkg_geometry_columns "
                        "WHERE table_name=? LIMIT 2",(layer,)).fetchall()
    require(len(selected)==1,"Expected one parcel geometry column")
    column,kind,srs,z,m=selected[0]
    require(kind in ("POLYGON","MULTIPOLYGON","GEOMETRY") and z==m==0,
            "Use a planar polygon feature layer")
    meta=db.execute("SELECT data_type,srs_id FROM gpkg_contents WHERE table_name=? LIMIT 2",
                    (layer,)).fetchall()
    require(meta==[("features",srs)],"Check GeoPackage feature metadata")
    crs=db.execute("SELECT organization,organization_coordsys_id FROM gpkg_spatial_ref_sys "
                   "WHERE srs_id=? LIMIT 2",(srs,)).fetchall()
    require(len(crs)==1 and crs[0][0]=="EPSG" and frame.crs==f"EPSG:{crs[0][1]}",
            "Parcel projection and study grid differ. Project the data separately")
    expected=[field,column]+([zone_key] if zone_key else [])
    listed={t[1] for t in db.execute(f"PRAGMA table_xinfo({_quoted(layer)})") if not t[6]}
    require(len(set(expected))==len(expected) and set(expected)<=listed,
            "Invalid or repeated parcel attribute fields")
    columns=",".join(map(_quoted,expected))
    records=db.execute(f"SELECT {columns} FROM {_quoted(layer)} LIMIT 501")
    parcels={}
    vertices=0
    for row in records:
        require(len(parcels)<500,"Crop the parcel input to at most 500 records")
        require(type(row[0]) in (int,str),"Parcel ID must be an integer or text")
        key=label(str(row[0]),"parcel ID",100)
        require(key not in parcels,"Duplicate parcel ID")
        zoning=label(row[2],"parcel zone") if zone_key else zone
        reader=_ParcelReader(row[1])
        geometry=reader.geometry(srs,kind,frame)
        vertices+=reader.point_count
        require(vertices<=10000,"Crop the parcel input to 10,000 points")
        parcels[key]=dict(id=key,source=source,zone=zoning,**geometry)
    require(parcels,"Parcel layer is empty")
    info=dict(layer=layer,geometry=kind,id_field=field,zone_field=zone_key,declared_zone=zone,
              crs=frame.crs,version=version,features=len(parcels),vertices=vertices,source=source)
    return [parcels[key] for key in sorted(parcels)],info


def read_parcels(data,spec,frame):
    """Read bytes into a bounded, memory-only database with no extension loading."""
    mapping(spec,"parcel layer","source layer id_field zone_field zone")
    require(isinstance(data,bytes) and 0<len(data)<=MAX_PACKAGE and data.startswith(b"SQLite format 3\0"),
            "Supply a complete GeoPackage up to 32 MiB")
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            require(hasattr(db,"deserialize"),"This Python SQLite build cannot read in-memory packages")
            db.deserialize(data)
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED,0)
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,4*1024*1024)
            db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH,65536)
            ticks=iter(range(2000))
            db.set_progress_handler(lambda:next(ticks,None) is None,10000)
            parcels,info=_read_layer(db,spec,frame)
    except (sqlite3.Error,OverflowError) as exc:
        raise CivilError("Invalid or unsupported parcel database. Export a standalone GeoPackage") from exc
    return parcels,info|dict(sha256=sha256(data).hexdigest(),bytes=len(data))


def load_parcels(request,directory,*,partial=False):
    site=request.get("planning")
    spec=site.get("parcels") if isinstance(site,dict) else None
    if not isinstance(spec,dict) or "file" not in spec:
        return request,None
    try:
        options=dict(spec)
        name=Path(label(options.pop("file"),"parcel file"))
        require(len(name.parts)==1 and not name.is_absolute() and name.name not in (".",".."),
                "Keep parcel data beside the request")
        path=directory/name
        require(path.is_file() and not path.is_symlink() and path.stat().st_size<=MAX_PACKAGE,
                "Supply a regular parcel GeoPackage up to 32 MiB")
        parcels,receipt=read_parcels(path.read_bytes(),options,Frame.read(request))
        receipt["file"]=name.name
    except (OSError,CivilError) as exc:
        if not partial:
            raise
        message=str(exc) if isinstance(exc,CivilError) else "Cannot read the parcel package"
        parcels=receipt=dict(unavailable=" ".join(message.split())[:512])
    return request|{"planning":site|{"parcels":parcels}},receipt
