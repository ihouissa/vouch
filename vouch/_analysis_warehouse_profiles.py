"""Explicit warehouse sections, untrimmed physical members and segment stress envelopes."""
from __future__ import annotations

from copy import deepcopy
import math

from .analysis import AnalysisError,_ids,_number,_vector,np
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_profiles import _envelope,_profile,section_data
from ._analysis_round import circular_envelope
from ._analysis_sections import _limit
from ._analysis_spatial import _axes
from ._exchange_geometry import solid


def warehouse_profile_source(model):
    """Include the original quantity rate without inferring section dimensions from it."""
    from ._analysis_warehouse3d import warehouse_space_source
    source=warehouse_space_source(model)
    rate=_number(model["params"].get("mass_per_m"),"source mass_per_m",positive=True)
    source["params"]["mass_per_m"]=rate
    for row in model["elements"]:
        if row.get("type") not in ("column","rafter"):
            continue
        if row.get("section_profile") is not None or row.get("section_axis") is not None:
            raise AnalysisError("Start with warehouse member envelopes before assigning sections")
        if "quantities" in row:
            quantity=row["quantities"]
            if not isinstance(quantity,dict):
                raise AnalysisError("Supply the original frame quantities")
            body=solid(row)
            length=body.size[2 if row["type"]=="column" else 1]
            for key,expected in (("frame_m",length),("frame_kg",length*rate)):
                given=_number(quantity.get(key),key,positive=True)
                if not math.isclose(given,expected,rel_tol=1.e-8):
                    raise AnalysisError("The source envelope and frame quantity disagree at "+row["id"])
    return source


def _assignments(spec,structure):
    _keys(spec,("source","materials","groups"))
    _label(spec["source"],"warehouse profile source")
    groups,materials=spec["groups"],spec["materials"]
    _ids(groups,"profile groups")
    _ids(materials,"warehouse profile materials")
    if not 1<=len(groups)<=128 or not 1<=len(materials)<=128:
        raise AnalysisError("Select one to 128 section groups and materials")
    assigned={}
    used=set()
    for key,row in sorted(groups.items()):
        common=("source","members","material","section_profile","kind")
        kind=row.get("kind") if isinstance(row,dict) else None
        if kind not in ("frame","truss"):
            raise AnalysisError("Each profile group must select frame or truss")
        extras=("size_m","reference_z") if kind=="truss" else ("torsion_constant","shear_areas_m2")
        _keys(row,common+extras)
        _label(row["source"],"profile group source")
        material=_label(row["material"],"member material")
        if material not in materials:
            raise AnalysisError("Unknown section material "+material)
        used.add(material)
        profile=row["section_profile"]
        if not isinstance(profile,dict) or profile.get("shape") not in ("i","rhs","chs") or "unconfirmed" in profile:
            raise AnalysisError("Supply confirmed double-symmetric I, RHS or CHS geometry")
        members=row["members"]
        if not isinstance(members,list) or not 1<=len(members)<=len(structure["members"]):
            raise AnalysisError("Each profile group needs a list of member IDs")
        for uid in members:
            if not isinstance(uid,str) or uid not in structure["members"]:
                raise AnalysisError("Unknown warehouse member in "+key)
            if uid in assigned:
                raise AnalysisError("Duplicate warehouse section at "+uid)
            if structure["members"][uid]["kind"]!=kind:
                raise AnalysisError("Profile group conflicts with the member behaviour at "+uid)
            assigned[uid]=key
    if assigned.keys()!=structure["members"].keys():
        raise AnalysisError("Select exactly one physical section for every primary and axial member")
    if used!=materials.keys():
        raise AnalysisError("Remove unused warehouse profile materials")
    return assigned


def _element(uid,row,original,structure,source):
    start,end=(np.array(structure["nodes"][original[k]]) for k in ("start","end"))
    length=math.dist(start,end)
    axis=(end-start)/length
    frame=original["kind"]=="frame"
    x,y,z=_axes(axis,original["reference_z"] if frame else row["reference_z"],uid)
    if frame:
        material=source["params"]["frame_material"]
        item=next(e for e in source["elements"] if e["id"]==uid)
        if material!=row["material"] or item["material"]!=material:
            raise AnalysisError("Physical and assigned primary member materials disagree at "+uid)
        body=solid(item)
        index=1 if item["type"]=="column" else 2
        width,depth=body.size[0],body.size[index]
        if abs(body.axes[0]@z)<1.-1.e-10 or abs(body.axes[index]@y)<1.-1.e-10:
            raise AnalysisError("Warehouse width and depth axes disagree at "+uid)
        role=item["type"]
    else:
        width,depth=_vector(row["size_m"],2,"axial section width and depth")
        role="brace"
    element=dict(id=uid,type=role,material=row["material"],section_axis="centroid",
                 section_profile=deepcopy(row["section_profile"]),
                 axes=[(-z).tolist(),y.tolist(),x.tolist()],size=[width,depth,length],
                 origin=(start+width*z/2.-depth*y/2.).tolist(),
                 sources=[row["source"]])
    if frame:
        element["parent"]=item["parent"]
    return element


def _assign(uid,row,element,original,material,structure):
    i,j=original["start"],original["end"]
    if original["kind"]=="frame":
        layout=dict(source=row["source"],start=i,end=j,joints=original["joints"],
                    torsion_constant=row["torsion_constant"])
        if row["shear_areas_m2"] is not None:
            layout["shear_areas_m2"]=row["shear_areas_m2"]
        member,info=_profile(element,material,layout)
        if abs(info["principal_rotation_deg"])>1.e-8:
            raise AnalysisError("A warehouse primary member requires aligned principal axes")
        for key in ("start","end"):
            if math.dist(structure["nodes"][member[key]],info[key+"_centroid_m"])>1.e-8:
                raise AnalysisError("Section centre differs from the physical joint at "+uid)
    else:
        body,parts,props,annulus,_=section_data(element,material)
        length=body.size[2]
        if math.hypot(*props["centroid_yz_m"])>1.e-9:
            raise AnalysisError("Use a centred axial section")
        member=dict(kind="truss",start=i,end=j,elastic_modulus=material["elastic_modulus"],
                    section_area=props["area_m2"])
        info=dict(section_profile=element["section_profile"],material=element["material"],
                  element_sha256=fingerprint(element),properties=props,length_m=length,parts=parts,
                  mass_kg=props["mass_kg_m"]*length,start_centroid_m=structure["nodes"][i],
                  end_centroid_m=structure["nodes"][j])
        if annulus is not None:
            info["annulus"]=annulus
    area=solid(element).area
    if not math.isclose(area,member["section_area"],rel_tol=1.e-10):
        raise AnalysisError("Physical area differs from area used in analysis at "+uid)
    fields=("elastic_modulus","section_area","inertia_y","inertia_z","torsion_constant","shear_modulus")
    info["comparison"]={key:dict(original=original[key],selected=member[key],ratio=member[key]/original[key])
                        for key in fields if key in original}
    info.update(kind=original["kind"],source=row["source"],size_m=element["size"][:2],
                volume_m3=area*info["length_m"],original_shear_areas_m2=original.get("shear_areas_m2"),
                selected_shear_areas_m2=member.get("shear_areas_m2"))
    return member,info


def _contacts(model,structure):
    from .exchange import clashes
    try:
        result=clashes(model)
    except ValueError as error:
        return dict(status="unverified",reason=str(error)),["Member contact checks remain unresolved. "+str(error)]
    nodes={name:{m["start"],m["end"]} for name,m in structure["members"].items()}
    for issue in result["issues"]:
        a,b=issue["elements"]
        issue["shared_nodes"]=sorted(nodes[a]&nodes[b])
    result["away_from_joints"]=[issue["id"] for issue in result["issues"] if not issue["shared_nodes"]]
    warnings=[]
    if result["issues"]:
        warnings.append(f"{len(result['issues'])} physical member contacts need a joint or clearance review.")
    if result["away_from_joints"]:
        warnings.append("Some physical contacts have no shared analysis node. Check brace crossings.")
    return result,warnings


def physical_members(source,structure,profiles):
    assignments=_assignments(profiles,structure)
    old=fingerprint(structure)
    records,selected,products={},{},[]
    groups={key:dict(source=row["source"],kind=row["kind"],material=row["material"],
                     section_profile=row["section_profile"],members=sorted(row["members"]))
            for key,row in sorted(profiles["groups"].items())}
    for uid,original in sorted(structure["members"].items()):
        group=assignments[uid]
        row=profiles["groups"][group]
        element=_element(uid,row,original,structure,source)
        material=profiles["materials"][row["material"]]
        member,info=_assign(uid,row,element,original,material,structure)
        info["group"]=group
        products.append(element)
        selected[uid]=member
        records[uid]=info
    for key,group in groups.items():
        rows=[records[k] for k in group["members"]]
        for field in ("length_m","volume_m3","mass_kg"):
            group[field]=math.fsum(item[field] for item in rows)
        if any(item["size_m"]!=rows[0]["size_m"] for item in rows):
            raise AnalysisError("Use a separate group for each physical width and depth")
        group.update(size_m=rows[0]["size_m"],mass_kg_m=rows[0]["properties"]["mass_kg_m"],
                     area_m2=rows[0]["properties"]["area_m2"])
    structure["members"]=selected
    model=dict(project_id=source["project_id"],elements=products)
    contacts,warnings=_contacts(model,structure)
    p=[r for r in records.values() if r["kind"]=="frame"]
    b=[r for r in records.values() if r["kind"]=="truss"]
    primary=math.fsum(r["mass_kg"] for r in p)
    braces=math.fsum(r["mass_kg"] for r in b)
    rate=source["params"]["mass_per_m"]
    reference=rate*math.fsum(r["length_m"] for r in p)
    warnings.append("The selected sections replace the source stiffness in this trial only. Compare all ratios.")
    warnings.append("Gross lengths run between analytical joints. No mitres, cutbacks, connection metal or waste.")
    return dict(source=profiles["source"],detail_model=model,detail_sha256=fingerprint(model),groups=groups,
                profiles=records,omitted_ids=[],original_model_sha256=old,physical_contacts=contacts,
                total_volume_m3=math.fsum(r["volume_m3"] for r in records.values()),
                original_line_mass_kg_m=rate,original_primary_mass_kg=reference,primary_mass_kg=primary,
                primary_mass_change_kg=primary-reference,brace_mass_kg=braces,total_mass_kg=primary+braces,
                warnings=warnings,review_required=True,issue_allowed=False)


def normal_extremes(basis,profiles,nodes,segments,combos):
    """Search the two ends and stationary points of every cut interval."""
    physical=basis["physical"]
    result={}
    for uid,split in sorted(segments.items()):
        item=physical["profiles"][uid]
        mat=profiles["materials"][item["material"]]
        record=basis["model"]["members"][uid]
        all_extremes=[]
        for case,load in sorted(combos.items()):
            for sid,(x0,x1) in sorted(split.items(),key=lambda pair:pair[1][0]):
                solved=load["results"]["members"][sid]
                if record["kind"]=="truss":
                    axial=-solved["local_end_axial_N"][0]/record["section_area"]
                    rows=[dict(normal_Pa=axial,x_m=0.,fibre="axial",declared_ratio=_limit(axial,mat))]
                else:
                    if not np.allclose(item["principal_axes_global"],solved["local_axes_global"],rtol=0.,atol=1e-8):
                        raise AnalysisError("Check physical axes before stress recovery at "+uid)
                    local=dict(nodes=nodes,profiles={sid:item},members={sid:record})
                    method=circular_envelope if "annulus" in item else _envelope
                    span=method(sid,solved,local,mat)
                    rows=[span["minimum"],span["maximum"]]
                for row in rows:
                    start=x0*item["length_m"]
                    all_extremes.append(dict(row,case=case,segment=sid,segment_x_m=row["x_m"],
                                             x_m=start+row["x_m"],fraction=x0+(x1-x0)*row["x_m"]/solved["length_m"]))
        low,high=(op(all_extremes,key=lambda r:r["normal_Pa"]) for op in (min,max))
        peak=max((low,high),key=lambda r:abs(r["normal_Pa"]))
        ratio=max((low,high),key=lambda r:r["declared_ratio"]) if "limits" in mat else None
        result[uid]=dict(group=item["group"],minimum=low,maximum=high,absolute_peak=peak,
                         governing_declared_limit=ratio)
    return result
