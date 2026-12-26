"""Traceable cut and quantity trial for the paired sharp-I warehouse joints."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import csv
from io import StringIO
import math

from .analysis import AnalysisError,_number,np
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical
from ._exchange_geometry import solid


def _check(fit):
    fields=dict(column_bores="match_plate",knee_plane="outer_plate_face",
                ridge_plane="vertical_symmetric",member_parts="sharp_i",link_ends="gross")
    _keys(fit,("source","ridge_gap_m",*fields))
    _label(fit["source"],"connection fit source")
    for k,v in fields.items():
        if fit[k]!=v:
            raise AnalysisError("Confirm "+k+" as "+v+" in the joint fit study")
    if _number(fit["ridge_gap_m"],"clear horizontal ridge gap")<0.:
        raise AnalysisError("A ridge gap cannot be negative")


def _plate(original,role,origin,axes,size,fit,**extra):
    return dict(id=original["id"]+"-"+role,type="plate",parent=original["id"],
                material=original["material"],origin=origin.tolist(),axes=[a.tolist() for a in axes],
                size=list(size),sources=[*original["sources"],fit["source"]],**extra)


def _link(first,second,source):
    return dict(id=first+"-joins-"+second,source=source,**{"from":first,"to":second})


def _column(uid,joint,detail,original,fit):
    """Extrude each plate towards the interior of the portal in its knee axes."""
    w,d,H=original["size"]
    web=original["section_profile"]["web_thickness_m"]
    tf=original["section_profile"]["flange_thickness_m"]
    x,y,z=np.array(joint["axes"],dtype=float)
    base=np.array(joint["position_m"])-H*y
    hole=detail["bolt"]["hole_m"]
    offset=detail["vertical_offset_m"]
    openings,links=[],[]
    for tag,(u,v) in sorted(joint["hole_centres_xy_m"].items()):
        centre=[w/2+u,H+offset+v]
        openings.append(dict(id=uid+"-flange-hole-"+tag,cylinder=True,size=[hole,hole],
                             origin=[q-hole/2 for q in centre],sources=[fit["source"],detail["source"]]))
    layout={"outside":(-d/2,w,tf),"web":(-d/2+tf,web,d-2*tf),"inside":(d/2-tf,w,tf)}
    products={}
    for name,(q,width,depth) in layout.items():
        extra=dict(openings=openings) if name=="inside" else {}
        origin=base-width*x/2+q*z
        products[name]=_plate(original,name,origin,(x,y,z),(width,H,depth),fit,**extra)
    face=products["inside"]["id"]
    for tag in sorted(joint["hole_centres_xy_m"]):
        links.append(_link(uid+"-bolt-"+tag,face,fit["source"]))
    cut=len(openings)*math.pi*hole**2*tf/4
    return products,links,dict(kind="column",bore_count=len(openings),bore_diameter_m=hole,
                               flange_thickness_m=tf,removed_m3=cut,gross_axis_m=H,net_axis_m=H)


def _rafter(joint,detail,original,fit,angle):
    """Two parallel vertical cuts on a sloped symmetric I section."""
    w,d,L=original["size"]
    web=original["section_profile"]["web_thickness_m"]
    tf=original["section_profile"]["flange_thickness_m"]
    u,v,n=np.array(joint["axes"],dtype=float)
    P=np.array(joint["position_m"])
    c,s=math.cos(angle),math.sin(angle)
    x=c*n+s*v
    y=c*v-s*n
    z=-u
    first=joint["column_size_m"][1]/2+detail["plate"]["thickness_m"]
    last=L*c-fit["ridge_gap_m"]/2
    length=(last-first)/c
    if length<=1.e-8:
        raise AnalysisError("The two rafter cut planes must leave positive material")
    if math.dist(P+x*first/c,joint["section_world_m"])>1.e-8:
        raise AnalysisError("The physical end and rafter action section disagree")
    if first-s*d/2<=0.:
        raise AnalysisError("The inclined end reaches beyond the original knee")
    bands={"lower":(-d/2,tf,w),"web":(-d/2+tf,d-2*tf,web),"upper":(d/2-tf,tf,w)}
    products,links={},[]
    for name,(low,height,width) in bands.items():
        expected=[-width/2,first*s/c+low/c-detail["vertical_offset_m"],width,height/c]
        if math.dist(expected,joint["rafter_cut_xywh_m"][name])>1.e-8:
            raise AnalysisError("The projected rafter section differs from the weld layout at "+name)
        # The section depth shifts each long edge by y tan(pitch). Keep
        # the exact side polygon and extrude it once across the width.
        shift=height*s/c
        start=(first+s*low)/c
        polygon=[[0.,0.],[length,0.],[length+shift,height],[shift,height]]
        origin=P+start*x+low*y-width*z/2
        products[name]=_plate(original,name,origin,(x,y,z),(length+shift,height,width),fit,profile=polygon)
    for bead,record in sorted(joint["beads"].items()):
        face=products[bead.split("-")[0]]
        links.append(_link(record["id"],face["id"],fit["source"]))
    area=2*w*tf+(d-2*tf)*web
    return products,links,dict(kind="rafter",bore_count=0,gross_axis_m=L,net_axis_m=length,
                               knee_reduction_m=first/c,ridge_reduction_m=fit["ridge_gap_m"]/(2*c),
                               ridge_gap_m=fit["ridge_gap_m"],removed_m3=area*(L-length),
                               long_envelope_m=length+d*s/c,centre_at_plate_m=(P+x*first/c).tolist(),
                               centre_at_ridge_m=(P+x*last/c).tolist())


def _record(uid,old,plates,shape,profile,material):
    gross=solid(old).volume
    net=math.fsum(solid(p).volume for p in plates.values())
    if (not math.isclose(gross,profile["volume_m3"],rel_tol=1.e-10) or
            not math.isclose(gross-net,shape["removed_m3"],rel_tol=1.e-9,abs_tol=1.e-13)):
        raise AnalysisError("Independent volume reconciliation failed at "+uid)
    density=material["density_kg_m3"]
    lengths={name:solid(p).volume for name,p in sorted(plates.items())}
    return dict(**shape,gross_volume_m3=gross,net_volume_m3=net,density_kg_m3=density,
                mass_kg=net*density,removed_kg=(gross-net)*density,
                part_ids={k:p["id"] for k,p in sorted(plates.items())},part_net_m3=lengths,
                original_sha256=fingerprint(old),group=profile["group"])


def _source(study,fit):
    from .analysis_studies import run_study

    _check(fit)
    _keys(study,("operation","revision","source","input"))
    if study["operation"]!="portal_knee_welds" or not isinstance(study["input"],dict):
        raise AnalysisError("Supply a portal_knee_welds study with physical warehouse profiles")
    nested=study["input"].get("study")
    if not isinstance(nested,dict) or nested.get("operation")!="warehouse_space":
        raise AnalysisError("Use a direct warehouse_space source")
    if nested.get("revision")!=study["revision"]:
        raise AnalysisError("The joint and physical source revisions differ")
    welded=run_study(study)["result"]
    spatial=run_study(nested)
    if welded["basis"]["source_sha256"]!=spatial["input_sha256"]:
        raise AnalysisError("The physical and weld load sources differ")
    physical=spatial["result"]["basis"].get("physical")
    if not physical:
        raise AnalysisError("Use an explicit physical profile study")
    old=physical["detail_model"]
    detail=welded["detail_model"]
    if old["project_id"]!=detail["project_id"]:
        raise AnalysisError("The weld model belongs to another project")
    angle=math.radians(nested["input"]["model"]["params"]["pitch"])
    if not 0.<angle<math.pi/2:
        raise AnalysisError("Select a rising gable roof")
    for member in old["elements"]:
        if member["type"]!="brace" and member["section_profile"]["shape"]!="i":
            raise AnalysisError("The split member assembly requires sharp I profiles")
    basis=dict(study_sha256=fingerprint(study),spatial_sha256=spatial["input_sha256"],fit_sha256=fingerprint(fit),
               profile_sha256=physical["detail_sha256"],detail_sha256=fingerprint(detail),
               action_sha256=welded["basis"]["knee_action_sha256"],weld_sha256=welded["basis"]["basis_sha256"],
               project_id=old["project_id"],revision=study["revision"],joints=sorted(welded["basis"]["joints"]),
               review_required=True,issue_allowed=False)
    basis["basis_sha256"]=fingerprint(dict(schema="joint-fit-v1",basis=basis))
    return basis,welded,physical,angle,nested["input"]["profiles"]["materials"]


@numerical
def warehouse_joint_basis(study,fit):
    """Review the cuts against one complete physical profile and weld source."""
    return _source(study,fit)[0]


def _screen(model,role,parents):
    from .exchange import clashes

    screen=clashes(model)
    count=Counter()
    grouped={}
    for issue in screen["issues"]:
        a,b=issue["elements"]
        category=" / ".join(sorted([role[a],role[b]]))
        pair=tuple(sorted([parents.get(a,a),parents.get(b,b)]))
        issue.update(source_pair=list(pair),category=category)
        grouped[pair]=category
        count[category]+=1
    return dict(screen,category_counts=dict(sorted(count.items())),source_pairs=len(grouped),
                source_counts=dict(sorted(Counter(grouped.values()).items()))),set(grouped)


def _assemble(welded,physical,fit,angle,materials):
    from ._bim import connections
    from ._exchange_geometry import solids

    detail=welded["detail_model"]
    original=physical["detail_model"]
    gross=deepcopy(detail)
    gross["elements"].extend(original["elements"])
    model=deepcopy(detail)
    sources={row["id"]:row for row in original["elements"]}
    roles={row["id"]:"detail" for row in detail["elements"]}
    parents,members,ridges={},{},{}
    for item in original["elements"]:
        kind=item["type"]
        roles[item["id"]]="brace" if kind=="brace" else "primary"
        if kind=="brace":
            model["elements"].append(deepcopy(item))
    for uid,joint in sorted(welded["basis"]["joints"].items()):
        template=welded["basis"]["templates"][joint["detail_sha256"]]
        for role in ("column","rafter"):
            member=joint[role]
            old=sources[member]
            if member in members:
                raise AnalysisError("Duplicate primary assembly for "+member)
            if role=="column":
                plates,links,shape=_column(uid,joint,template,old,fit)
            else:
                plates,links,shape=_rafter(joint,template,old,fit,angle)
                ridges.setdefault(joint["frame"],[]).append(shape["centre_at_ridge_m"])
            entry=_record(member,old,plates,shape,physical["profiles"][member],materials[old["material"]])
            members[member]=dict(entry,joint=uid)
            for piece in plates.values():
                key=piece["id"]
                roles[key]="primary"
                parents[key]=member
                model["elements"].append(piece)
            model["connections"].extend(links)
    if any(row["type"]!="brace" and row["id"] not in members for row in original["elements"]):
        raise AnalysisError("Some primary members lack resolved assembly details")
    for frame,points in ridges.items():
        if len(points)!=2 or abs(math.dist(*points)-fit["ridge_gap_m"])>1.e-8:
            raise AnalysisError("Inconsistent ridge cut at "+frame)
    connections(model,solids(model))
    before,untrimmed=_screen(gross,roles,{})
    after,trimmed=_screen(model,roles,parents)
    changes=dict(cleared_source_pairs=[list(pair) for pair in sorted(untrimmed-trimmed)],
                 new_source_pairs=[list(pair) for pair in sorted(trimmed-untrimmed)],
                 retained_source_pairs=[list(pair) for pair in sorted(trimmed&untrimmed)])
    return model,members,dict(before=before,after=after,**changes)


@numerical
def warehouse_joint_assembly(study,fit,basis_sha256):
    """Split the primary I profiles, drill the near flanges and cut the rafters."""
    basis,welded,physical,angle,materials=_source(study,fit)
    if basis_sha256!=basis["basis_sha256"]:
        raise AnalysisError("Stale joint fit basis. Review the physical sections, welds, plates and cut planes")
    try:
        model,members,screen=_assemble(welded,physical,fit,angle,materials)
    except ValueError as error:
        raise AnalysisError(str(error)) from error
    after=screen["after"]
    removed=math.fsum(row["removed_kg"] for row in members.values())
    totals=dict(
        gross_frame_kg=physical["total_mass_kg"],link_mass_kg=physical["brace_mass_kg"],
        trimmed_primary_kg=math.fsum(row["mass_kg"] for row in members.values()),
        removed_kg=removed,trimmed_frame_kg=physical["total_mass_kg"]-removed,
        column_bores=sum(row["bore_count"] for row in members.values()),
        removed_column_m3=math.fsum(row["removed_m3"] for row in members.values() if row["kind"]=="column"),
        removed_rafter_m3=math.fsum(row["removed_m3"] for row in members.values() if row["kind"]=="rafter"),
        primary_parts=sum(len(row["part_ids"]) for row in members.values()),
        products=len(model["elements"]),links=len(model["connections"]),
        weld_mass_kg=welded["basis"]["totals"]["weld_mass_kg"],
        plate_and_bolt_sets_kg=math.fsum(j["amounts"]["total_kg"] for j in welded["basis"]["joints"].values()))
    if not math.isclose(totals["trimmed_frame_kg"],totals["trimmed_primary_kg"]+totals["link_mass_kg"],rel_tol=1.e-11):
        raise AnalysisError("The split primary and unchanged axial inventory does not balance")
    totals["combined_nominal_kg"]=totals["trimmed_frame_kg"]+totals["weld_mass_kg"]+totals["plate_and_bolt_sets_kg"]
    warnings=["Review the ridge, brace junctions, column flange bores and nominal weld preparations.",
              "All analytical member axes, gravity, stresses and connection limits remain those of the source."]
    if after["issues"]:
        warnings.append(str(after["source_pairs"])+" source pairs retain physical conflicts after the cuts.")
    if screen["new_source_pairs"]:
        warnings.append("The new geometry introduces additional source pairs. Check each issue.")
    return dict(basis=basis,fit=deepcopy(fit),members=members,contact=screen,totals=totals,detail_model=model,
                model_sha256=fingerprint(model),source_weld_peaks=welded["peaks"],warnings=warnings,
                review_required=True,issue_allowed=False,
                scope="Coordination model of exact sharp I parts, through holes and specified planes. "
                      "Gross axial links. Independent bolt set masses include named hardware. "
                      "No new member strength, contact resistance, brace connections, ridge detail, "
                      "construction tolerances, tool paths, stock optimisation or fabrication authority.")


def joint_fit_csv(request,report):
    """One quantity row per original primary member. Exclude links and joint hardware."""
    from ._ifc_civil import csv_label

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale joint assembly schedule")
    result=report["result"]
    out=StringIO(newline="")
    writer=csv.writer(out,lineterminator="\n")
    measures=("gross_axis_m","net_axis_m","knee_reduction_m","ridge_reduction_m","long_envelope_m",
              "bore_count","bore_diameter_m","flange_thickness_m","gross_volume_m3","net_volume_m3",
              "removed_m3","density_kg_m3","mass_kg","removed_kg")
    writer.writerow(["input_sha256","model_sha256","member","kind","joint","group",*measures,
                     "open_source_pairs","review_required","issue_allowed"])
    remaining={tuple(r["source_pair"]) for r in result["contact"]["after"]["issues"]}
    for uid,r in sorted(result["members"].items()):
        writer.writerow([report["input_sha256"],result["model_sha256"],csv_label(uid),r["kind"],csv_label(r["joint"]),
                         csv_label(r["group"]),*[r.get(k) for k in measures],
                         sum(uid in pair for pair in remaining),1,0])
    return out.getvalue().encode("utf-8")
