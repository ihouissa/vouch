"""Review-only TIN exchange, volume checks and immutable local study packages."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import dist, floor, fsum
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from ._dxf import dxf
from .civil_alignment_exchange import station_files
from .civil_apartment_files import apartment_files
from .civil_breaklines import breakline_dxf
from .civil_csd import vector_csv
from .civil_epanet import network_files
from .civil_geoid import geoid_csv
from .civil_groundwater import head_files
from .civil_geometry import assert_area, bounds, on_segment, pairs, require
from .civil_gis import geopackage
from .civil_grading import quantities, surface
from .civil_levels import level_files
from .civil_ortho import ortho_files
from .civil_option_files import scheme_files
from .civil_penetrations import review as penetration_review
from .civil_rainwater import rainwater_files
from .civil_sections import section_files
from .civil_sketch import wall_dxf
from .civil_stability import slice_files
from .civil_storm import hydrograph_csv
from .civil_support import support_csv
from .civil_sweep import sweep_files
from .civil_traffic import traffic_files
from .civil_survey import LAND_NS, VERTICAL, read_survey
from .civil_terrain import Frame, Index, Terrain
from .civil_transport import bridge_dxf
from .civil_watershed import watershed_files

_TIE = 1e-7  # Numerical join tolerance for repeated clipped vertices in metres.


def design_mesh(design, frame):
    """Make adjacent clipped polygons share edge vertices and elevations."""
    require(not design.details.get("level_conflicts"),
            "Resolve design level differences before surface exchange")
    points,faces,zones = [],[],[]
    bins = defaultdict(list)

    def add_vertex(p,z):
        x,y = (floor(c/_TIE) for c in p)
        for i in range(x-1,x+2):
            for j in range(y-1,y+2):
                for key in bins[i,j]:
                    prior = points[key]
                    if dist(prior[:2],p)<=_TIE:
                        require(abs(z-prior[2])<=_TIE,"Inconsistent levels at a shared design vertex")
                        return key
        key = len(points)
        bins[x,y].append(key)
        points.append((*p,z))
        return key

    rings = []
    for patch in design.patches:
        ids = [add_vertex(p,patch.design(p)) for p in patch.polygon]
        require(len(set(ids))==len(ids),"A design detail is below mesh join resolution")
        rings.append(ids)
    index = Index([(*p[:2],*p[:2]) for p in points])
    for patch,ids in zip(design.patches,rings):
        boundary = []
        for a,b in pairs(ids):
            s,t = points[a][:2],points[b][:2]
            extra = []
            for k in index.candidates(bounds([s,t])):
                p = points[k][:2]
                if k not in (a,b) and on_segment(s,t,p):
                    require(abs(points[k][2]-patch.design(p))<=_TIE,
                            "Inconsistent levels along a shared design edge")
                    extra.append((dist(s,p),k))
            boundary.append(a)
            boundary.extend(k for _,k in sorted(extra))
        if len(boundary)==3:
            faces.append(boundary)
            zones.append(patch.zone)
        else:
            # A centroid fan preserves every boundary subdivision, including
            # collinear vertices inserted at a neighbouring patch junction.
            origin = points[boundary[0]]
            centre = tuple(origin[j]+fsum(points[i][j]-origin[j] for i in boundary)/len(boundary)
                           for j in (0,1))
            k = len(points)
            points.append((*centre,patch.design(centre)))
            for a,b in pairs(boundary):
                faces.append((a,b,k))
                zones.append(patch.zone)
    mesh = Terrain(dict(points=points,faces=faces),frame)
    assert_area(quantities(design.patches)["plan_m2"],mesh.report()["plan_m2"],"Design export")
    return mesh,zones


def _root(frame: Frame, generated: datetime):
    root = ET.Element("LandXML",xmlns=LAND_NS,version="1.2",language="English",readOnly="true",
                      date=generated.date().isoformat(),time=generated.time().isoformat(timespec="seconds"))
    ET.SubElement(ET.SubElement(root,"Units"),"Metric",linearUnit="meter",areaUnit="squareMeter",
                  volumeUnit="cubicMeter",pressureUnit="milliBars",temperatureUnit="celsius",
                  diameterUnit="millimeter",angularUnit="decimal degrees",directionUnit="decimal degrees")
    reference = dict(name=frame.crs,verticalDatum=frame.vertical_datum)
    if frame.crs!="LOCAL":
        reference.update(epsgCode=frame.crs.split(":")[1],verticalDatum=f"EPSG:{VERTICAL[frame.vertical_datum]}")
    ET.SubElement(root,"CoordinateSystem",**reference)
    ET.SubElement(root,"Project",name="Vouch civil study",desc="Review only. No machine authorisation.")
    ET.SubElement(root,"Application",name="Vouch",version="1",manufacturer="Vouch")
    return root


def landxml(mesh: Terrain, name: str, generated: datetime) -> bytes:
    """One explicit metric surface, one-based point IDs and N E H order."""
    root = _root(mesh.frame,generated)
    node = ET.SubElement(ET.SubElement(root,"Surfaces"),"Surface",name=name,
                         desc="Review only. Reconcile control before independent checks.")
    definition = ET.SubElement(node,"Definition",surfType="TIN")
    vertices = ET.SubElement(definition,"Pnts")
    for i,(east,north,z) in enumerate(mesh.points,start=1):
        ET.SubElement(vertices,"P",id=str(i)).text = f"{north!r} {east!r} {z!r}"
    faces = ET.SubElement(definition,"Faces")
    for f in mesh.faces:
        ET.SubElement(faces,"F").text = " ".join(str(i+1) for i in f)
    return ET.tostring(root,encoding="utf-8",xml_declaration=True)


def mesh_dxf(mesh,zones):
    unique = sorted(set(zones))
    mapping = {k:f"SURFACE_{i:03d}" for i,k in enumerate(unique,1)}
    records = (("3DFACE",mapping[zone],[mesh.points[v] for v in f]) for f,zone in zip(mesh.faces,zones))
    return dxf(mapping.values(),len(mesh.faces),records),mapping


def _contour_dxf(contours):
    records = []
    for entry in contours:
        z = entry["level_m"]
        for line in entry["lines"]:
            for a,b in zip(line,line[1:]):
                records.append(("LINE","CONTOURS",[(*a,z),(*b,z)]))
    return dxf(["CONTOURS"],len(records),records)


def _roundtrip(xml,drawing,mesh,terrain,design):
    """Compare coordinates and topology. Re-overlay design triangles on ground."""
    restored,_ = read_survey(xml,"landxml",mesh.frame)
    require(restored==mesh.mesh(),"LandXML triangle round trip failed")
    decoded,_ = read_survey(drawing,"dxf",mesh.frame)
    require(len(decoded["faces"])==len(mesh.faces),"DXF triangle count changed")
    max_delta = max(dist(mesh.points[i],decoded["points"][j])
                    for a,b in zip(mesh.faces,decoded["faces"]) for i,j in zip(a,b))
    require(max_delta<=_TIE,"DXF coordinate precision loss")
    result = dict(landxml_equal=True,dxf_max_delta_m=max_delta,triangles=len(mesh.faces),
                  vertices=len(mesh.points))
    if design is not None:
        again = surface(terrain,dict(id="recheck",survey=restored))
        expected = quantities(design.patches)
        actual = quantities(again.patches)
        errors = {key:abs(actual[key]-expected[key]) for key in ("cut_m3","fill_m3","plan_m2")}
        require(all(v<=max(1e-7,expected[k]*1e-7) for k,v in errors.items()),
                "Reimported TIN quantities differ")
        result["landxml_absolute_differences"] = errors
    return result


def _bytes(value):
    return json.dumps(value,allow_nan=False,sort_keys=True,indent=2).encode()+b"\n"


def _files(request,report,terrain,designs,when,drawings=False):
    timestamp = when.isoformat(timespec="milliseconds").replace("+00:00","Z")
    files = {"request.json":_bytes(request)}
    record = dict(generated_utc=timestamp,surfaces={},review_required=True,issue_allowed=False)
    if "bridge" in report:
        files["bridge.dxf"] = bridge_dxf(report["bridge"])
        record["bridge"] = "Concept deck, supports and stay chords. Review only."
    if "watershed" in report:
        bundle,record["watershed"]=watershed_files(report["watershed"],terrain)
        files.update(bundle)
    if "penetrations" in report:
        proof,bundle=penetration_review(request["penetrations"],Frame.read(request),with_files=True)
        require(proof==report["penetrations"],"Changed penetration review before export")
        files.update(bundle)
        record["penetrations"]=dict(files=proof["files"],assignments=proof["assigned_topics"],
                                    unresolved=proof["unresolved_checks"],external_import=False)
    if "series" in report.get("hydraulics",{}):
        transfers,record["hydraulics"]=network_files(request["hydraulics"],report["hydraulics"])
        files.update(transfers)
    if report.get("traffic_network",{}).get("plans"):
        traffic=report["traffic_network"]
        files.update(traffic_files(traffic))
        record["traffic"]=dict(step_s=traffic["step_s"],plans=list(traffic["plans"]),
                               duration_s=traffic["duration_s"],links=len(traffic["links"]))
    if "rainwater" in report:
        summary=report["rainwater"]
        files.update(rainwater_files(summary))
        record["rainwater"]=dict(days=summary["days"],modes=list(summary["modes"]),units="L")
    if "schemes" in report:
        try:
            bundle,record["schemes"],errors=scheme_files(report["schemes"])
            files.update(bundle)
            if errors:
                report["status"]="incomplete"
                report["issues"].extend(dict(task="scheme export",**e) for e in errors)
        except (ValueError,ImportError) as exc:
            report["status"]="incomplete"
            report["issues"].append(dict(task="scheme export",reason=str(exc)))
    if report.get("stability",{}).get("lowest_trial_slices"):
        trial=report["stability"]
        files["slip.dxf"],files["slip.csv"]=slice_files(trial)
        record["stability"]=dict(id=trial["lowest_computed_id"],x="chainage_m",y="level_m",
                                 geometry="Slice chords in a vertical section. No grid placement.")
    for i,(key,basin) in enumerate(report.get("stormwater",{}).get("basins",{}).items(),1):
        code=f"storm-{i:03d}"
        files[code+".csv"]=hydrograph_csv(basin)
        record.setdefault("stormwater",{})[code]=dict(id=key,rows=len(basin["timeline"]))
    for i,(key,profile) in enumerate(report.get("sections",{}).items(),1):
        code=f"section-{i:03d}"
        files[code+".dxf"],files[code+".csv"] = section_files(profile)
        record.setdefault("sections",{})[code] = dict(id=key,x="chainage_m",y="level_m")
    for i,(key,section) in enumerate(report.get("wall_sections",{}).items(),1):
        code=f"wall-{i:03d}"
        files[code+".dxf"]=wall_dxf(section)
        record.setdefault("walls",{})[code]=dict(id=key,x="offset_from_pile_centre_m",y="level_m")
    meshes = {}
    if terrain is not None:
        def add(code,name,mesh,zones,design=None):
            xml = landxml(mesh,code,when)
            drawing,layers = mesh_dxf(mesh,zones)
            checks = _roundtrip(xml,drawing,mesh,terrain,design)
            files[code+".xml"] = xml
            files[code+".dxf"] = drawing
            record["surfaces"][code] = dict(id=name,layers=layers,checks=checks)
            meshes[code] = (mesh,zones)

        add("existing","existing",terrain,["existing"]*len(terrain.faces))
        if terrain.breaklines is not None:
            files["breaklines.dxf"],layers=breakline_dxf(terrain.breaklines["lines"])
            record["breaklines"]=dict(layers=layers,segments=terrain.breaklines["segments"])
        photo=report.get("orthophoto")
        if photo and photo["controls"]["all_within_tolerance"]:
            try:
                images,record["orthophoto"]=ortho_files(request["orthophoto"],terrain,photo)
                files.update(images)
            except ValueError as exc:
                report["status"]="incomplete"
                report["issues"].append(dict(task="texture export",reason=str(exc)))
        contours = report.get("contours",[])
        if any(c["lines"] for c in contours):
            files["contours.dxf"] = _contour_dxf(contours)
        for i,(key,design) in enumerate(designs.items(),1):
            access=design.details.get("access",design.details)
            if "centre_profile" in access:
                code=f"alignment-{i:03d}"
                try:
                    attachments,details=station_files(_root(terrain.frame,when),code,access)
                    files.update(attachments)
                    record.setdefault("alignments",{})[code]=dict(id=key,**details)
                except ValueError as exc:
                    report["status"]="incomplete"
                    report["issues"].append(dict(task="alignment export",id=key,reason=str(exc)))
            try:
                mesh,zones = design_mesh(design,terrain.frame)
                add(f"design-{i:03d}",key,mesh,zones,design)
            except ValueError as exc:
                report["status"] = "incomplete"
                report["issues"].append(dict(task="surface export",id=key,reason=str(exc)))
    if report.get("planning",{}).get("apartments",{}).get("plates"):
        try:
            transfers,record["apartments"]=apartment_files(report)
            files.update(transfers)
        except (ImportError,ValueError) as exc:
            report["status"]="incomplete"
            report["issues"].append(dict(task="apartment exchange",reason=str(exc)))
    support=report.get("survey_support")
    if support:
        files["survey-support.csv"]=support_csv(support)
        record["survey_support"]=dict(mode=support["mode"],eligible=support["eligible_faces"],
                                       active_surface=terrain is not None)
    heads=report.get("groundwater")
    if heads and heads["wells"]:
        files.update(head_files(heads))
        record["groundwater"]=dict(wells=len(heads["wells"]),triangles=len(heads["triangles"]))
    tracks=report.get("swept_path")
    if tracks and tracks["vehicles"]:
        vehicle_files,record["swept_path"]=sweep_files(tracks)
        files.update(vehicle_files)
    cadastre=report.get("cadastre")
    if cadastre:
        files["csd-vectors.csv"]=vector_csv(cadastre)
        record["cadastre"]=dict(parcel=cadastre["id"],vectors=len(cadastre["vectors"]),
                                planning_available=cadastre["planning_available"])
    levels=report.get("level_change")
    if levels:
        files.update(level_files(levels))
        record["level_change"]={k:levels[k] for k in ("from_datum","to_datum","count","min_shift_m","max_shift_m")}
    heights=report.get("geoid")
    if heights and heights["points"]:
        files["heights.csv"]=geoid_csv(heights)
        record["geoid"]=dict(model=heights["model"],references=heights["references"],
                             terrain_observations=len(heights.get("terrain_observation_ids",[])))
    if meshes or "planning" in report or support or cadastre or (heights and heights["points"]) or (heads and any(
            row.get("matches",True) for row in heads["wells"].values())):
        files["civil.gpkg"] = geopackage(Frame.read(request),meshes,report.get("contours",[]),
                                          timestamp,report.get("planning"),report.get("watershed"),
                                          support,heads,tracks,cadastre,heights)
        record["gis"] = "Projected or local metric layers. Verify axes, any levels, datum and control."
    report["exchange"] = record
    if drawings:
        try:
            from .civil_drawings import sheets
            files["civil.pdf"] = sheets(report,terrain,designs,meshes,
                                           files.get("orthophoto.png"),files.get("terrain.png"))
        except (ImportError,ValueError) as exc:
            reason = ("Install the Python requirements for the project PDF renderer"
                      if isinstance(exc,ImportError) else str(exc))
            report["status"] = "incomplete"
            report["issues"].append(dict(task="civil sheets",reason=reason))
    files["report.json"] = _bytes(report)
    files["manifest.json"] = _bytes(dict(
        request_sha256=report["input_sha256"],generated_utc=timestamp,status=report["status"],
        review_required=True,issue_allowed=False,
        files={name:sha256(body).hexdigest() for name,body in files.items()}))
    return files


def verify(directory):
    directory = Path(directory)
    receipt = directory/"manifest.json"
    require(receipt.is_file() and not receipt.is_symlink(),"Missing civil package manifest")
    manifest = json.loads(receipt.read_bytes())
    require(isinstance(manifest,dict) and isinstance(manifest.get("files"),dict),
            "Invalid civil package manifest")
    actual = {p.name for p in directory.iterdir()} - {"manifest.json"}
    require(actual==set(manifest["files"]) and {"report.json","request.json"}<=actual,
            "Missing or unexpected civil files")
    for name in actual:
        item = directory/name
        require(item.is_file() and not item.is_symlink()
                and sha256(item.read_bytes()).hexdigest()==manifest["files"][name],
                f"Invalid civil file hash for {name}")
    request = json.loads((directory/"request.json").read_bytes())
    canonical = json.dumps(request,allow_nan=False,sort_keys=True,separators=(",",":")).encode()
    result = json.loads((directory/"report.json").read_bytes())
    require(manifest.get("request_sha256")==sha256(canonical).hexdigest()==result.get("input_sha256"),
            "Civil request identity mismatch")
    require(manifest.get("issue_allowed") is False and result.get("issue_allowed") is False,
            "Civil package must remain unissued")
    return manifest


def export(directory,request,report,terrain,designs,*,drawings=False):
    """Validate and publish a new local directory only after complete writes."""
    dest = Path(directory)
    require(not dest.exists() and not dest.is_symlink(),"Use a new output folder for each civil study")
    dest.parent.mkdir(parents=True,exist_ok=True)
    payloads = _files(request,report,terrain,designs,datetime.now(timezone.utc),drawings)
    with TemporaryDirectory(prefix=".civil-",dir=dest.parent) as tmp:
        staging = Path(tmp)/"payload"
        staging.mkdir()
        for name,data in payloads.items():
            (staging/name).write_bytes(data)
        manifest = verify(staging)
        staging.rename(dest)
    return manifest
