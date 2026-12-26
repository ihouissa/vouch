"""Surveyed asset comparison and finite pipe clearance through a named opening.

The host frame has its own u, v and thickness axes. Distances are physical
metres, independent of the cartographic grid scale. No design approval.
"""
from __future__ import annotations

from hashlib import sha256
import json
from math import atan2, cos, degrees, dist, hypot, pi, sin
from pathlib import Path

from ._exchange_geometry import dot, solids, transform
from ._ifc_grid import federate_grid, georeference, map_point
from .civil_geometry import CivilError, label, mapping, named, number, require, sequence
from .civil_project import _digest
from .civil_terrain import Frame


def _local(body,point):
    v=[p-q for p,q in zip(point,body.origin)]
    return [dot(v,d) for d in body.axes]


def _round_support(hole,centre,k,radius,face):
    """Minimise the available support over all tangent planes of a circular hole.

    The reflection symmetry of the stretch permits a first-quadrant search
    in the slope basis. For x = cos(theta) and y = sin(theta), dividing the
    normal-margin stationarity expression by x*y leaves a term proportional to
    1/y minus a constant and a nonnegative multiple of 1/x. It is monotone
    in x. The in-plane expression also increases after division by x*y. Thus
    bisection covers the unique interior extremum and either endpoint.
    """
    R=hole.size[0]/2
    offset=[v-c for v,c in zip(centre,hole.centre)]
    length=hypot(*k)
    base=[v/length for v in k] if length else [1.,0.]
    normal=[-base[1],base[0]]
    along,across=dot(offset,base),dot(offset,normal)
    a,b=abs(along),abs(across)
    u=base if along>=0 else [-v for v in base]
    v=normal if across>=0 else [-w for w in normal]

    def solve(perpendicular):
        low,high=0.,pi/2
        for _ in range(64):
            mid=(low+high)/2
            x,y=cos(mid),sin(mid)
            q=length**2*x
            if perpendicular:
                residual=b*(1+length**2)*x-y*(a+R*q)
            else:
                residual=b*x-y*(a+radius*q/hypot(1,length*x))
            if residual>0:
                low=mid
            else:
                high=mid
        x,y=cos(low),sin(low)
        direction=[x*i+y*j for i,j in zip(u,v)]
        distance=R-a*x-b*y
        stretch=hypot(1,length*x)
        margin=distance/stretch-radius if perpendicular else distance-radius*stretch
        return margin,direction

    margin,out=solve(True)
    apparent,plan=solve(False)
    return dict(side="radial",face=face,normal_m=margin,in_plane_m=apparent,
                normal_direction_uv=out,in_plane_direction_uv=plan)


def _crossing(host,service,hole,placement,required):
    """Exact support distances for the plane cuts of a round pipe.

    At host level z the pipe axis is c(z) with slope k. The axis-parallel
    support of the cut ellipse in planar unit direction e is
    r * sqrt(1 + (e.k)^2). The side-by-side minimum therefore occurs at
    one of the two host faces. Normal margins use a perpendicular to the
    axis and refer to the closest opening half-plane. Negative margins
    express encroachment, not a minimum separating translation.
    """
    require(host.shape=="rectangle" and host.element["type"] in ("slab","floor","roof","wall","plate"),
            "Select a rectangular physical host")
    require(service.shape=="circle" and service.element["type"] in ("pipe","service"),
            "Select a round pipe or service")
    require(not hole.faceted,"Provide the true opening profile")
    thickness=host.size[2]
    r=service.size[0]/2
    start=_local(host,transform(service.origin,service.axes,(r,r,0)))
    axis=[dot(service.axes[2],d) for d in host.axes]
    require(abs(axis[2])>1e-5,"Pipe is parallel or nearly parallel to the host")
    k=[v/axis[2] for v in axis[:2]]
    s=[(level-start[2])/axis[2] for level in (0.,thickness)]
    require(min(s)>=r*hypot(*k)-1e-9 and max(s)+r*hypot(*k)<=service.size[2]+1e-9,
            "Pipe ends truncate the section. Supply a full crossing.")
    centres=[[start[j]+p*axis[j] for j in range(2)] for p in s]
    projected=[map_point(placement,transform(host.origin,host.axes,(*xy,h)))
               for xy,h in zip(centres,(0.,thickness))]
    stretch=[hypot(1.,v) for v in k]
    for j in range(2):
        require(min(c[j] for c in centres)-r*stretch[j]>=-1e-9 and
                max(c[j] for c in centres)+r*stretch[j]<=host.size[j]+1e-9,
                "Crossing extends outside the host footprint")
    edges=[]
    if hole.centre is not None:
        edges=[_round_support(hole,c,k,r,i) for i,c in enumerate(centres)]
    else:
        for j in range(2):
            for index,sign in ((j,1),(j+2,-1)):
                position=hole.rect[index]
                separation=[sign*(c[j]-position) for c in centres]
                face=0 if separation[0]<=separation[1] else 1
                edges.append(dict(side=("u min","v min","u max","v max")[index],face=face,
                                  in_plane_m=separation[face]-r*stretch[j],
                                  normal_m=separation[face]/stretch[j]-r))
    # Treat sub-nanometre ties consistently after a model/grid round trip.
    closest=min(edges,key=lambda e:round(e["normal_m"],10))
    normal=closest["normal_m"]
    # Verify the lower bound is achieved by this finite pipe. When clear,
    # the orthogonal radial direction from axis to rim must land on the
    # finite segment, and its witness must be a point of the aperture wall.
    witness=None
    if normal>=0:
        face=closest["face"]
        if hole.centre is None:
            j=0 if closest["side"].startswith("u") else 1
            edge=hole.rect[j+(2 if closest["side"].endswith("max") else 0)]
            shift=(edge-centres[face][j])*axis[j]/(axis[j]**2+axis[2]**2)
        else:
            rim=[c+hole.size[0]*u/2 for c,u in zip(hole.centre,closest["normal_direction_uv"])]
            shift=dot([p-q for p,q in zip(rim,centres[face])],axis[:2])
            rim.append(face*thickness)
        chain=s[face]+shift
        require(0<=chain<=service.size[2],"Closest rim lies beyond the finite service axis")
        point=[start[i]+chain*axis[i] for i in range(3)]
        if hole.centre is None:
            rim=point[:]
            rim[j]=edge
            rim[2]=face*thickness
            require(hole.rect[1-j]-1e-8<=rim[1-j]<=hole.rect[3-j]+1e-8,
                    "Nearest witness falls outside the aperture side")
        require(abs(dist(point,rim)-r-normal)<=1e-7,"Rim clearance reconciliation failed")
        surface=[a+(b-a)*r/(r+normal) for a,b in zip(point,rim)]
        witness=dict(axis_m=point,pipe_surface_m=surface,rim_m=rim,chainage_m=chain)
    status="encroachment" if normal < -1e-9 else "clearance shortfall" if normal<required-1e-9 else "within target"
    return dict(host_id=host.id,service_id=service.id,opening_id=hole.id,
                shape="circle" if hole.centre is not None else "rectangle",bounds_m=list(hole.rect),
                host_thickness_m=thickness,host_size_m=list(host.size),host_volume_m3=host.volume,
                opening_area_m2=hole.area,
                diameter_m=2*r,axis_chainage_m=s,centres_uv_m=centres,centres_grid_m=projected,
                slope_uv=k,angle_from_normal_deg=degrees(atan2(hypot(*k),1)),
                ellipse_semiaxes_m=[r*hypot(1,*k),r],span_through_host_m=abs(s[1]-s[0]),
                edges=edges,controlling_side=closest["side"],controlling_face=closest["face"],
                radial_uv=closest.get("normal_direction_uv"),
                in_plane_margin_m=min(e["in_plane_m"] for e in edges),normal_margin_m=normal,
                required_clearance_m=required,shortfall_m=max(0.,required-normal),status=status,
                nearest_witness=witness)


def _read_ifc(record,root):
    from ._ifc_import import import_ifc
    mapping(record,"asset source","file format")
    path=Path(label(record["file"],"IFC file"))
    require(record.get("format")=="ifc" and len(path.parts)==1 and path.name not in ("..",".")
            and not path.is_absolute(),"Keep the IFC file beside the study")
    file=root/path
    require(file.is_file() and not file.is_symlink() and 0<file.stat().st_size<=8*1024**2,
            "Supply a local IFC with up to 8 MiB of selected elements")
    data=file.read_bytes()
    model=import_ifc(data)
    require(not model.get("issues"),"Resolve all IFC import issues before the penetration review")
    receipt=dict(file=path.name,bytes=len(data),sha256=sha256(data).hexdigest(),elements=len(model["elements"]))
    require(receipt["sha256"]==model["source_sha256"],"IFC source identity mismatch")
    return model,receipt


def load_assets(request,directory,*,partial=False):
    """Expand file references before the in-memory review, preserving failures."""
    if not isinstance(request,dict):
        return request,{}
    spec=request.get("penetrations")
    if not isinstance(spec,dict) or not isinstance(spec.get("models"),list):
        return request,{}
    models=[]
    receipts={}
    for i,entry in enumerate(spec["models"]):
        if i>=8:
            return request,{}
        if not isinstance(entry,dict):
            models.append(entry)
            continue
        row=entry.copy()
        for state in ("before","after"):
            data=row.get(state)
            if not isinstance(data,dict) or "file" not in data:
                continue
            key=f"source-{i+1:02d}-{state}"
            try:
                row[state],receipts[key]=_read_ifc(data,directory)
            except (OSError,ValueError,UnicodeError,TypeError,KeyError,RecursionError,OverflowError) as exc:
                reason=str(exc) if isinstance(exc,CivilError) else f"Unreadable local IFC in {key}"
                if not partial:
                    raise CivilError(reason) from exc
                row[state]=receipts[key]=dict(unavailable=reason)
        models.append(row)
    return request|dict(penetrations=spec|dict(models=models)),receipts


def _source(model,survey):
    mapping(model,"discipline model")
    if "unavailable" in model:
        raise CivilError(label(model["unavailable"],"IFC error"))
    label(model.get("project_id"),"source project ID",255)
    sequence(model.get("elements"),"source elements",1,500)
    require("file" not in model,"Expand IFC files through the command line")
    if model.get("map_conversion") is not None:
        require(model["map_conversion"]==survey["map_conversion"],
                "Reconcile the IFC map conversion with the stated survey")
    return georeference(model,survey)


def _models(spec,frame):
    reference=label(spec.get("reference"),"reference model")
    name=label(spec.get("id"),"asset project",100)
    sources={}
    grids={}
    before,after={},{}
    edited=False
    for key,item in named(spec.get("models"),"discipline",8):
        mapping(item,"discipline","id source survey before after")
        evidence=label(item.get("source"),"discipline source")
        survey=mapping(item.get("survey"),"survey","map_conversion controls tolerance_m")
        grid=Frame.read(mapping(survey.get("map_conversion"),"discipline grid"))
        require(grid.crs==frame.crs and grid.vertical_datum==frame.vertical_datum,
                "All models must use the declared coordinate reference and vertical datum")
        number(survey.get("tolerance_m"),"survey tolerance",0,1)
        sequence(survey.get("controls"),"independent controls",2,100)
        before[key]=_source(item.get("before"),survey)
        if "after" in item:
            edited=True
            after[key]=_source(item["after"],survey)
        else:
            after[key]=before[key]
        a,b=before[key],after[key]
        require(a["project_id"]==b["project_id"] and a.get("ifc_project_guid")==b.get("ifc_project_guid"),
                "A discipline revision must keep its project identity")
        for code,control in a["grid_controls"]["controls"].items():
            coords=control["grid_m"]
            require(code not in grids or dist(grids[code],coords)<1e-7,
                    f"Resolve inconsistent coordinates for control {code}")
            grids[code]=coords
        sources[key]=dict(source=evidence,project_id=a["project_id"],map_conversion=a["map_conversion"],
                          controls=a["grid_controls"],before_sha256=_digest(item["before"]),
                          after_sha256=_digest(item.get("after",item["before"])),
                          original_ifc_sha256=a.get("source_sha256"),revised_ifc_sha256=b.get("source_sha256"))
    require(edited,"Supply a revised model for at least one discipline")
    models=[federate_grid(m,reference,project_id=name) for m in (before,after)]
    return models,sources


def _check_pair(definition,bodies,model,clearance):
    keys=[label(definition.get(k),k,255) for k in ("host","opening","service")]
    host,bore,pipe=keys
    require(host in bodies and pipe in bodies,"Both selected products must remain in both revisions")
    h,p=bodies[host],bodies[pipe]
    require(h.element["source_model"]!=p.element["source_model"],"Use different source models")
    void=next((v for v in h.voids if v.id==bore),None)
    require(void,"Select a named through-opening on the specified host")
    measure=_crossing(h,p,void,model["map_conversion"],clearance)
    measure["ifc_identity"]=[item.get("ifc_guid") for item in (h.element,void.item,p.element)]
    return measure


def _pairs(spec,models,clearance):
    bodies=[{b.id:b for b in solids(m)} for m in models]
    pairs={}
    for key,entry in named(spec.get("checks"),"penetration checks",50):
        mapping(entry,"penetration check","id host opening service assigned_to source comment")
        source=label(entry.get("source"),"source")
        assignee=label(entry.get("assigned_to"),"assignee",128)
        comment=label(entry.get("comment"),"comment",512)
        a,b=[_check_pair(entry,index,model,clearance) for index,model in zip(bodies,models)]
        require(a["ifc_identity"]==b["ifc_identity"],"Selected products and opening must retain IFC identity")
        tag=frozenset((entry["host"],entry["service"]))
        require(tag not in pairs,"Duplicate host and service pairing")
        pairs[tag]=dict(id=key,source=source,assigned_to=assignee,comment=comment,before=a,after=b,
                        normal_change_m=b["normal_margin_m"]-a["normal_margin_m"],
                        opening_area_change_m2=b["opening_area_m2"]-a["opening_area_m2"],
                        host_volume_change_m3=b["host_volume_m3"]-a["host_volume_m3"],
                        bcf_topic=None,assignment_recorded=False)
    require(pairs,"Supply at least one penetration check")
    return pairs


def _review(spec,frame):
    from datetime import datetime
    from ._bcf import coordination_files, read_bcf, review_bcf, _stamp
    from ._bcf_audit import audit_bcf
    from ._coordination import compare_models
    mapping(spec,"penetrations","id source reference author created_at modified_at tolerance_m clearance_m "
            "models checks")
    source=label(spec.get("source"),"review source")
    author=label(spec.get("author"),"review author",128)
    created,modified=[_stamp(spec.get(k)) for k in ("created_at","modified_at")]
    require(datetime.fromisoformat(modified)>datetime.fromisoformat(created),
            "Review must follow the baseline event")
    tolerance=number(spec.get("tolerance_m"),"overlap tolerance",0,1)
    clearance=number(spec.get("clearance_m"),"clearance",0,10)
    models,sources=_models(spec,frame)
    pairs=_pairs(spec,models,clearance)
    changes=compare_models(*models,tolerance_m=tolerance)
    outputs={}
    tests={}
    for phase,model,stamp in zip(("before","after"),models,(created,modified)):
        files=coordination_files(model,author=author,created_at=stamp,cross_source_only=True,
                                 ifc_filename=f"review-{phase}-model.ifc",
                                 clearance_m=clearance,tolerance_m=tolerance,max_candidates=50000)
        tests[phase]=json.loads(files["coordination.json"])
        outputs.update({"review-"+phase+"-"+k:v for k,v in files.items()})
        if "issues.bcf" in files:
            topics=read_bcf(files["issues.bcf"],model)["topics"]
            require(all(t["ifc_filename"]==f"review-{phase}-model.ifc" for t in topics),
                    "BCF source filename differs from the packaged IFC")
        if phase=="before":
            reference=files
    audit=None
    assigned={}
    for row in tests["before"]["issues"]:
        pair=pairs.get(frozenset(row["elements"]))
        if pair is not None:
            key=row["bcf_topic"]
            assigned[key]=dict(assigned_to=pair["assigned_to"],comment=pair["comment"],status="In progress")
            pair.update(bcf_topic=key,assignment_recorded=True)
    if "issues.bcf" in reference:
        bcf=reference["issues.bcf"]
        if assigned:
            bcf=review_bcf(bcf,assigned,author=author,modified_at=modified,model=models[0],
                           expected_sha256=tests["before"]["bcf_sha256"])
            outputs["review-assigned.bcf"]=bcf
        audit=audit_bcf(bcf,models[1],reference,max_candidates=50000)
        require(audit["current_ifc_sha256"]==tests["after"]["ifc_sha256"],
                "Revised model checksum changed during the issue review")
        for topic in audit["topics"]:
            row=assigned.get(topic["topic"])
            if row:
                require(topic["assigned_to"]==row["assigned_to"] and topic["comment_count"]==1,
                        "BCF assignment failed readback")
        outputs["review-audit.json"]=json.dumps(audit,sort_keys=True,indent=2).encode()+b"\n"
    unresolved=[]
    for phase in ("before","after"):
        issues={frozenset(item["elements"]):item for item in tests[phase]["issues"]}
        for tag,pair in pairs.items():
            item=issues.get(tag)
            pair[phase]["coordination_issue"]=item["id"] if item else None
            if phase=="after" and (item is not None or pair["after"]["status"]!="within target"):
                unresolved.append(pair["id"])
    receipt=dict(source=source,project_id=spec["id"],author=author,created_at=created,modified_at=modified,
                 reference=spec["reference"],sources=sources,alignment=models[0]["federation"],
                 model_changes=changes,checks={p["id"]:p for p in pairs.values()},
                 tolerance_m=tolerance,clearance_m=clearance,coordination=tests,
                 audit=audit,assigned_topics=len(assigned),unresolved_checks=unresolved,
                 remaining_cross_source_issues=len(tests["after"]["issues"]),
                 files={name:sha256(content).hexdigest() for name,content in outputs.items()},
                 review_required=True,issue_allowed=False,
                 assumptions=[
                     "Distances use local physical metres. Grid locations include the supplied map scale.",
                     "Only explicit through-openings and full straight circular sections are assessed.",
                     "A negative normal margin denotes encroachment on the named opening.",
                     "The cross-source clash check and the selected aperture calculation are separate.",
                     "No issue status provides structural, service, fire or construction approval.",
                     "Assignments remain in local files. No external notification was sent."])
    # Match persisted JSON for file-backed IFC models with tuple coordinates.
    return json.loads(json.dumps(receipt,allow_nan=False)),outputs


def review(spec,frame,*,with_files=False):
    try:
        data,files=_review(spec,frame)
    except ImportError as exc:
        raise CivilError("Install the Python requirements for local BCF views") from exc
    except CivilError:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,IndexError,ArithmeticError,RecursionError) as exc:
        raise CivilError(f"Penetration review failed. {exc}") from exc
    return (data,files) if with_files else data
