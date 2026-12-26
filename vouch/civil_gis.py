"""Projected metric layers in a small, offline GeoPackage feature subset.

Keep EN coordinates and level datums. No implicit conversion to WGS84.
"""
from contextlib import closing
import sqlite3
from struct import pack

from .civil_geometry import bounds, require
from .civil_terrain import Frame

_WGS84 = ('GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
          'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433],AUTHORITY["EPSG","4326"]]')
_SCHEMA = """
PRAGMA application_id = 0x47504b47;
PRAGMA user_version = 10300;
PRAGMA foreign_keys = ON;
CREATE TABLE gpkg_spatial_ref_sys (
    srs_name TEXT NOT NULL,
    srs_id INTEGER NOT NULL PRIMARY KEY,
    organization TEXT NOT NULL,
    organization_coordsys_id INTEGER NOT NULL,
    definition TEXT NOT NULL,
    description TEXT
);
CREATE TABLE gpkg_contents (
    table_name TEXT NOT NULL PRIMARY KEY,
    data_type TEXT NOT NULL,
    identifier TEXT UNIQUE,
    description TEXT DEFAULT '',
    last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE,
    srs_id INTEGER REFERENCES gpkg_spatial_ref_sys(srs_id)
);
CREATE TABLE gpkg_geometry_columns (
    table_name TEXT NOT NULL REFERENCES gpkg_contents(table_name),
    column_name TEXT NOT NULL,
    geometry_type_name TEXT NOT NULL,
    srs_id INTEGER NOT NULL REFERENCES gpkg_spatial_ref_sys(srs_id),
    z TINYINT NOT NULL, m TINYINT NOT NULL,
    PRIMARY KEY (table_name,column_name), UNIQUE (table_name)
);
"""


def projection(frame: Frame):
    if frame.crs=="LOCAL":
        return -1,"undefined"
    code = int(frame.crs.split(":")[1])
    if code==2193:
        ref,datum,geo = "NZGD2000","New_Zealand_Geodetic_Datum_2000",4167
        name,meridian,false_east = "New Zealand Transverse Mercator 2000",173,1600000
        axes = 'AXIS["Northing",NORTH],AXIS["Easting",EAST]'
    else:
        zone = code-7800
        ref,datum,geo = "GDA2020","Geocentric_Datum_of_Australia_2020",7844
        name,meridian,false_east = f"MGA zone {zone}",6*zone-183,500000
        axes = 'AXIS["Easting",EAST],AXIS["Northing",NORTH]'
    definition = (f'PROJCS["{ref} / {name}",GEOGCS["{ref}",DATUM["{datum}",'
                  'SPHEROID["GRS 1980",6378137,298.257222101]],PRIMEM["Greenwich",0],'
                  f'UNIT["degree",0.0174532925199433],AUTHORITY["EPSG","{geo}"]],'
                  'PROJECTION["Transverse_Mercator"],PARAMETER["latitude_of_origin",0],'
                  f'PARAMETER["central_meridian",{meridian}],PARAMETER["scale_factor",0.9996],'
                  f'PARAMETER["false_easting",{false_east}],PARAMETER["false_northing",10000000],'
                  f'UNIT["metre",1],{axes},AUTHORITY["EPSG","{code}"]]')
    return code,definition


def _geom(srs,kind,points):
    # GeoPackageBinary, little endian, no optional envelope. ISO WKB types.
    head = pack("<2sBBiB",b"GP",0,1,srs,1)
    planar = len(points[0])==2
    if kind=="POINT":
        require(not planar and len(points)==1,"Well mapping requires one XYZ point")
        head += pack("<I",1001)
    elif kind=="POLYGON":
        points = [*points,points[0]]
        head += pack("<III",3 if planar else 1003,1,len(points))
    else:
        head += pack("<II",2 if planar else 1002,len(points))
    return head + b"".join(pack("<dd" if planar else "<ddd",*p) for p in points)


def _parcel_wkb(srs,parts):
    def polygon(part):
        rings=[part["boundary"],*part.get("holes",[])]
        data=bytearray(pack("<BII",1,3,len(rings)))
        for i,loop in enumerate(rings):
            # The site engine normalises all rings to CCW for clipping.
            if i:
                loop=loop[:1]+loop[:0:-1]
            data.extend(pack("<I",len(loop)+1))
            for x,y in [*loop,loop[0]]:
                data.extend(pack("<dd",x,y))
        return bytes(data)
    header=pack("<2sBBi",b"GP",0,1,srs)
    if len(parts)>1:
        header+=pack("<BII",1,6,len(parts))
    return header+b"".join(map(polygon,parts))


def _layer(db,when,srs,datum,name,kind,records):
    # Table names and geometry types below are constants, never user input.
    require((name,kind) in {("surfaces","POLYGON"),("contours","LINESTRING"),
                           ("breaklines","LINESTRING"),
                           ("typical_spaces","POLYGON"),("core_routes","LINESTRING"),
                           ("support_faces","POLYGON"),("support_interiors","POLYGON"),
                           ("well_heads","POINT"),("head_planes","POLYGON"),("head_lines","LINESTRING"),
                           ("vehicle_sweep","POLYGON"),("vehicle_limits","POLYGON"),
                           ("csd_review","POLYGON"),("csd_vectors","LINESTRING"),
                           ("survey_levels","POINT"),
                           ("catchments","POLYGON"),
                           ("parcels","POLYGON"),("parcels","MULTIPOLYGON"),
                           ("envelopes","POLYGON"),("options","POLYGON"),("height_excess","POLYGON")},"Invalid layer")
    db.execute(f"""CREATE TABLE {name} (
        fid INTEGER PRIMARY KEY AUTOINCREMENT, geom {kind} NOT NULL, object_id TEXT NOT NULL,
        part INTEGER NOT NULL, zone TEXT NOT NULL, vertical_datum TEXT NOT NULL
    )""")
    extent = [float("inf"),float("inf"),float("-inf"),float("-inf")]
    for key,index,zone,points in records:
        if name=="parcels":
            x,y,u,v=bounds([p for part in points for p in part["boundary"]])
            encoded=_parcel_wkb(srs,points)
        else:
            x,y,u,v=bounds(points)
            encoded=_geom(srs,kind,points)
        extent = [min(x,extent[0]),min(y,extent[1]),max(u,extent[2]),max(v,extent[3])]
        db.execute(f"INSERT INTO {name}(geom,object_id,part,zone,vertical_datum) VALUES(?,?,?,?,?)",
                   (encoded,key,index,zone,datum))
    z = 0 if name in ("parcels","catchments","vehicle_sweep","vehicle_limits","csd_review","csd_vectors") else 1
    description = "Review only. Z in metres. Verify "+datum if z else "Review only. Horizontal boundary."
    db.execute("INSERT INTO gpkg_contents VALUES(?,?,?,?,?,?,?,?,?,?)",
               (name,"features",name,description,when,*extent,srs))
    db.execute("INSERT INTO gpkg_geometry_columns VALUES(?,?,?,?,?,?)",(name,"geom",kind,srs,z,0))


def geopackage(frame,meshes,contours,when,site=None,watershed=None,support=None,heads=None,
               tracks=None,cadastre=None,geoid=None):
    """Write triangles and stitched contour strings into one SQLite container."""
    srs,wkt = projection(frame)
    systems = [("Undefined Cartesian",-1,"NONE",-1,"undefined","Local XY"),
               ("Undefined geographic",0,"NONE",0,"undefined","Undefined"),
               ("WGS 84",4326,"EPSG",4326,_WGS84,"WGS 84")]
    if srs>0:
        systems.append((frame.crs,srs,"EPSG",srs,wkt,"Projected grid. Heights use "+frame.vertical_datum))
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(_SCHEMA)
        db.executemany("INSERT INTO gpkg_spatial_ref_sys VALUES(?,?,?,?,?,?)",systems)
        def faces():
            for key,(mesh,zones) in meshes.items():
                for i,f in enumerate(mesh.faces):
                    yield key,i,zones[i],[mesh.points[v] for v in f]
        if meshes:
            _layer(db,when,srs,frame.vertical_datum,"surfaces","POLYGON",faces())
            if "existing" in meshes and meshes["existing"][0].breaklines is not None:
                paths=meshes["existing"][0].breaklines["lines"]
                _layer(db,when,srs,frame.vertical_datum,"breaklines","LINESTRING",
                       ((line["id"],i,line["source"],line["xyz_m"]) for i,line in enumerate(paths)))
        if geoid and geoid["points"]:
            _layer(db,when,srs,frame.vertical_datum,"survey_levels","POINT",
                   ((key,i,r["role"] if r.get("within_limits",True) else "review reference",
                     [[*r["xy_m"],r.get("ground_m",r["height_m"])]])
                    for i,(key,r) in enumerate(geoid["points"].items(),1)))
        if cadastre:
            points=cadastre["boundary"]
            review="check discrepancies" if cadastre["errors"] else "unadjusted"
            loop=points[:1]+points[:0:-1] if cadastre["clockwise"] else points
            _layer(db,when,srs,"2D only","csd_review","POLYGON",[(cadastre["id"],0,review,loop)])
            _layer(db,when,srs,"2D only","csd_vectors","LINESTRING",
                   ((r["id"],r["number"]," / ".join(r["flags"]) or "unadjusted",
                     [points[i],points[(i+1)%len(points)]]) for i,r in enumerate(cadastre["vectors"])))
        if tracks and tracks["vehicles"]:
            _layer(db,when,srs,"none","vehicle_sweep","POLYGON",
                   ((key,i,"outer cover",p["envelope_xy"]) for key,v in tracks["vehicles"].items()
                    for i,p in enumerate(v["patches"])))
            limits=[("pavement",0,"strip",tracks["route"]["pavement_xy"])]
            limits.extend((k,0,"obstacle",row["boundary"]) for k,row in tracks["obstacles"].items())
            _layer(db,when,srs,"none","vehicle_limits","POLYGON",limits)
        if heads:
            levels={k:[*well["xy"],well["head_m"]] for k,well in heads["wells"].items()
                    if well.get("matches",True)}
            if levels:
                _layer(db,when,srs,frame.vertical_datum,"well_heads","POINT",
                       ((k,i,heads["wells"][k]["observed_on"],[p]) for i,(k,p) in enumerate(levels.items())))
            if heads["triangles"]:
                def planes():
                    for k,r in heads["triangles"].items():
                        ring=[levels[v] for v in r["wells"]]
                        yield k,0,r["observed_on"],ring[::-1] if r["clockwise"] else ring
                _layer(db,when,srs,frame.vertical_datum,"head_planes","POLYGON",planes())
                lines=[(k,str(c["level_m"]),[(*p,c["level_m"]) for p in line])
                       for k,r in heads["triangles"].items() for c in r["contours"] for line in c["lines"]]
                if lines:
                    _layer(db,when,srs,frame.vertical_datum,"head_lines","LINESTRING",
                           ((k,i,z,path) for i,(k,z,path) in enumerate(lines)))
        if support:
            _layer(db,when,srs,frame.vertical_datum,"support_faces","POLYGON",
                   (("survey",row["id"],"eligible" if row["eligible"] else "excluded",
                     [support["points"][i] for i in row["vertices"]]) for row in support["faces"]))
            if support["eligible_faces"]:
                _layer(db,when,srs,frame.vertical_datum,"support_interiors","POLYGON",
                       (("survey",row["id"],"interior",row["interior"]) for row in support["faces"]
                        if row["eligible"]))
        if any(c["lines"] for c in contours):
            def lines():
                for c in contours:
                    z = c["level_m"]
                    for i,line in enumerate(c["lines"]):
                        yield str(z),i,"contour",[(*p,z) for p in line]
            _layer(db,when,srs,frame.vertical_datum,"contours","LINESTRING",lines())
        if watershed:
            from .civil_watershed import cell_polygons
            _layer(db,when,srs,"none","catchments","POLYGON",cell_polygons(watershed))
        if site:
            parcel = site["parcel"]
            parts=parcel.get("parts",[parcel])
            _layer(db,when,srs,"none","parcels","MULTIPOLYGON" if len(parts)>1 else "POLYGON",
                   [(parcel["id"],0,parcel["zone"],parts)])
            cap = site["envelope"].get("top_faces",[])
            if cap:
                _layer(db,when,srs,frame.vertical_datum,"envelopes","POLYGON",
                       ((parcel["id"],i,p["criterion"],p["roof_limit_m"]) for i,p in enumerate(cap)))
            cases = [site["baseline"],*site["options"]]
            if any(c["buildings"] for c in cases):
                _layer(db,when,srs,frame.vertical_datum,"options","POLYGON",
                       ((c["id"],i,b["id"],[(*p,b["roof_m"]) for p in b["footprint"]])
                        for c in cases for i,b in enumerate(c["buildings"])))
            plates=site.get("apartments",{}).get("plates",[])
            if plates:
                _layer(db,when,srs,frame.vertical_datum,"typical_spaces","POLYGON",
                       ((p["id"],i,z["id"],[(*point,p["base_m"]) for point in z["outline"]])
                        for p in plates for i,z in enumerate(p["spaces"])))
                _layer(db,when,srs,frame.vertical_datum,"core_routes","LINESTRING",
                       ((p["id"],i,z["id"],[(*point,p["base_m"]) for point in z["route"]])
                        for p in plates for i,z in enumerate(p["spaces"]) if z["kind"]=="unit"))
            if any(b.get("height_breach",{}).get("zones") for c in cases for b in c["buildings"]):
                _layer(db,when,srs,frame.vertical_datum,"height_excess","POLYGON",
                       ((c["id"],i,b["id"],part["limit_m"])
                        for c in cases for b in c["buildings"]
                        for i,part in enumerate(b.get("height_breach",{}).get("zones",[]))))
        db.commit()
        require(db.execute("PRAGMA integrity_check").fetchone()==("ok",),"GeoPackage integrity failed")
        require(not db.execute("PRAGMA foreign_key_check").fetchall(),"GeoPackage layer metadata is incomplete")
        return db.serialize()
