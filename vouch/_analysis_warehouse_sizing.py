"""Enumerate explicit warehouse section assignments on a common spatial source."""
from __future__ import annotations

from copy import deepcopy
import csv
from io import StringIO
from itertools import product
import math

from .analysis import AnalysisError,_ids,_number
from ._analysis_deflection import _sets,_recover,_extreme,_value
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical
from ._analysis_sizing import _OBJECTIVES,_frontier
from ._analysis_warehouse3d import _pressure_pin
from ._analysis_warehouse_profiles import warehouse_profile_source


_WEIGHT="@profile_weight"
_FIELDS=("source","gravity_m_s2","other_loads_exclude_member_weight","truss_transfer")
_RATES=("cost_per_kg","carbon_kgCO2e_per_kg")


def _criteria(spec,design):
    _keys(design,_FIELDS+("currency","carbon_scope","checks","normal_limits"))
    for key in ("source","currency","carbon_scope"):
        _label(design[key],key)
    _number(design["gravity_m_s2"],"weight acceleration",positive=True)
    if design["other_loads_exclude_member_weight"] is not True:
        raise AnalysisError("Confirm that all supplied pressure loads exclude member weight")
    axial=any(row["kind"]=="truss" for row in spec["profiles"]["groups"].values())
    if design["truss_transfer"]!=("half_to_each_end" if axial else None):
        raise AnalysisError("Use half_to_each_end for axial links and null for frames alone")
    _keys(design["checks"],spec["combinations"])
    for row in design["checks"].values():
        _keys(row,("source","weight_factor","max_vertical_m","max_horizontal_m"))
        _label(row["source"],"movement limits source")
        _number(row["weight_factor"],"weight factor")
        for key in ("max_vertical_m","max_horizontal_m"):
            _number(row[key],key,positive=True)
    materials=spec["profiles"]["materials"]
    _keys(design["normal_limits"],materials)
    for uid,item in materials.items():
        limits=design["normal_limits"][uid]
        _keys(limits,("source","tension_Pa","compression_Pa"))
        _label(limits["source"],"trial criterion source")
        for key in ("tension_Pa","compression_Pa"):
            _number(limits[key],key,positive=True)
        if "limits" in item and item["limits"]!=limits:
            raise AnalysisError("Do not replace an existing material stress limit for "+uid)


def _catalogue(profiles,catalogue):
    _keys(catalogue,profiles["groups"])
    for name,group in sorted(profiles["groups"].items()):
        options=catalogue[name]
        _ids(options,"section alternatives")
        if not 1<=len(options)<=64:
            raise AnalysisError("Supply 1 to 64 options for "+name)
        fields=("torsion_constant","shear_areas_m2") if group["kind"]=="frame" else ("size_m",)
        for uid,row in sorted(options.items()):
            _keys(row,("source","section_profile")+fields+_RATES)
            _label(row["source"],"profile and rate source")
            for key in _RATES:
                if _number(row[key],key)<0:
                    raise AnalysisError("Use nonnegative comparable rates for "+uid)
            if not isinstance(row["section_profile"],dict):
                raise AnalysisError("Supply explicit profile geometry for "+uid)


def _request(study,catalogue,design,selection,source):
    request=deepcopy(study)
    spec=request["input"]
    profiles=spec["profiles"]
    for name,uid in selection.items():
        record=catalogue[name][uid]
        group=profiles["groups"][name]
        for key,value in record.items():
            if key not in _RATES:
                group[key]=deepcopy(value)
    for name,limits in design["normal_limits"].items():
        profiles["materials"][name]["limits"]=deepcopy(limits)
    pin=_pressure_pin(source,spec["context"],spec["primary"],spec["braces"],profiles)
    # Pressure geometry stays fixed. Only material limits and selected physical
    # sections can differ from the already solved, validated source study.
    for case in spec["cases"].values():
        case["basis_sha256"]=pin
    definition={k:design[k] for k in _FIELDS}
    definition["groups"]="profile_materials"
    spec["cases"][_WEIGHT]=dict(category="member_weight",definition=definition,basis_sha256=pin)
    for name,row in spec["combinations"].items():
        row["factors"][_WEIGHT]=design["checks"][name]["weight_factor"]
    request["source"]="Warehouse section trial SHA-256 "+fingerprint(dict(
        source=fingerprint(study),selection=selection,catalogue=catalogue,design=design))
    return request,pin


def _plan(study,catalogue,design):
    from .analysis_studies import run_study

    _keys(study,("operation","source","revision","input"))
    if (study["operation"]!="warehouse_space" or not isinstance(study["input"],dict)
            or not isinstance(study["input"].get("profiles"),dict)):
        raise AnalysisError("Select one complete warehouse_space source with explicit profiles")
    spec=study["input"]
    original=run_study(study)["result"]
    if study["revision"]!=spec["context"]["revision"]:
        raise AnalysisError("Source study and pressure revision differ")
    if any(row["category"]=="member_weight" for row in spec["cases"].values()):
        raise AnalysisError("Start from pressure loads without a member weight case")
    if _WEIGHT in spec["cases"] or len(spec["cases"])>=16:
        raise AnalysisError("Reserve one free case named "+_WEIGHT)
    _criteria(spec,design)
    _catalogue(spec["profiles"],catalogue)
    names=sorted(catalogue)
    count=math.prod(len(rows) for rows in catalogue.values())
    jobs=count*len(spec["combinations"])
    work=jobs*sum(map(len,original["segments"].values()))
    if count>128 or jobs>768 or work>48000:
        raise AnalysisError("Reduce the search to 128 assignments, 768 spatial combinations and 48000 segment cases")
    source=warehouse_profile_source(spec["model"])
    candidates={}
    for i,options in enumerate(product(*(sorted(catalogue[k]) for k in names)),1):
        selected=dict(zip(names,options,strict=True))
        request,pin=_request(study,catalogue,design,selected,source)
        candidates[f"W{i:04}"]=dict(groups=selected,pressure_sha256=pin,loaded_study_sha256=fingerprint(request))
    basis=dict(source_sha256=fingerprint(study),source_basis_sha256=original["basis"]["basis_sha256"],
               project_revision=study["revision"],original_mass_kg=original["basis"]["physical"]["total_mass_kg"],
               catalogue_sha256=fingerprint(catalogue),design_sha256=fingerprint(design),candidate_models=candidates,
               frame_combinations=jobs,segment_cases=work,review_required=True,issue_allowed=False)
    basis["basis_sha256"]=fingerprint(dict(schema="warehouse-sizing-v1",basis=basis))
    return basis,source


@numerical
def warehouse_sizing_basis(study,catalogue,design):
    """List every proposed group assignment and the exact loaded request it creates."""
    return _plan(study,catalogue,design)[0]


def _verified(study,catalogue,design,digest):
    basis,source=_plan(study,catalogue,design)
    if digest!=basis["basis_sha256"]:
        raise AnalysisError("Stale warehouse sizing basis. Review all inputs and assignments")
    return basis,source


@numerical
def warehouse_sizing_study(study,catalogue,design,basis_sha256,candidate):
    """Recover one identified loaded trial, suitable for a separate warehouse_space run."""
    basis,source=_verified(study,catalogue,design,basis_sha256)
    if not isinstance(candidate,str) or candidate not in basis["candidate_models"]:
        raise AnalysisError("Select a known warehouse assignment")
    return _request(study,catalogue,design,basis["candidate_models"][candidate]["groups"],source)[0]


def _movement(request,data,criteria):
    # Truss displacements are linear and share their endpoints with the frames.
    # Check each node too, so the screen retains any isolated axial joint.
    checks={k:{} for k in sorted(criteria)}

    def retain(case,metric,value,gap,motion,**position):
        limit=criteria[case]["max_"+metric+"_m"]
        upper=abs(value)+gap
        old=checks[case].get(metric)
        if old is None or upper>old["upper_m"]:
            checks[case][metric]=dict(case=case,metric=metric,value_m=value,upper_m=upper,limit_m=limit,
                                      ratio=upper/limit,displacement_m=list(motion),search_gap_m=gap,**position)

    for case in checks:
        displacements=data["combinations"][case]["results"]["displacements"]
        for uid,row in sorted(displacements.items()):
            retain(case,"horizontal",math.hypot(*row[:2]),0.,row[:3],node=uid)
            retain(case,"vertical",row[2],0.,row[:3],node=uid)
    for uid,_,points,props,cases in _sets(request,data):
        if props["kind"]!="frame":
            continue
        for case,segments in cases.items():
            origin=0.
            for tag,row in segments:
                piece=_recover(uid,tag,row,points,props)
                for metric,axis,sign in (("horizontal",slice(0,2),1),("vertical",slice(2,3),1),
                                         ("vertical",slice(2,3),-1)):
                    t,value,gap,_=_extreme(piece.power[:,axis],sign)
                    retain(case,metric,value,gap,_value(piece.power,t).tolist(),
                           member=uid,segment=tag,x_m=origin+t*piece.length)
                origin+=piece.length
    return checks


def _stress(data,criteria):
    selected={}
    records=data["basis"]["physical"]["profiles"]
    for uid,extremes in sorted(data["normal_extrema"].items()):
        peak=extremes["governing_declared_limit"]
        material=records[uid]["material"]
        group=extremes["group"]
        limit="tension_Pa" if peak["normal_Pa"]>=0 else "compression_Pa"
        r=peak["declared_ratio"]
        if group not in selected or r>selected[group]["ratio"]:
            selected[group]=dict(**peak,metric="normal",group=group,member=uid,material=material,
                                 limit_Pa=criteria[material][limit],ratio=r)
    return selected


def _candidate(study,catalogue,design,record,source):
    from .analysis_studies import run_study

    request,_=_request(study,catalogue,design,record["groups"],source)
    result=run_study(request)
    if result["input_sha256"]!=record["loaded_study_sha256"]:
        raise AnalysisError("Assigned warehouse trial differs from the planned input")
    data=result["result"]
    body=data["basis"]["physical"]
    groups={}
    for name,option in record["groups"].items():
        part=body["groups"][name]
        trial=catalogue[name][option]
        mass=part["mass_kg"]
        groups[name]=dict(option=option,mass_kg=mass,length_m=part["length_m"],volume_m3=part["volume_m3"],
                          cost=mass*trial["cost_per_kg"],carbon_kgCO2e=mass*trial["carbon_kgCO2e_per_kg"])
    totals={key:math.fsum(item[key] for item in groups.values()) for key in _OBJECTIVES}
    inventory=data["actions"][_WEIGHT]["member_weight"]
    if not math.isclose(totals["mass_kg"],inventory["total_mass_kg"],rel_tol=1e-11):
        raise AnalysisError("Loaded mass differs from assigned profile mass")
    checks=_movement(request,data,design["checks"])
    normal=_stress(data,design["normal_limits"])
    controlling=max([*normal.values(),*(p for row in checks.values() for p in row.values())],key=lambda r:r["ratio"])
    contacts=body["physical_contacts"]
    return dict(status="calculated",within_declared_limits=controlling["ratio"]<=1.,**totals,
                quantities=groups,weight_N=inventory["total_weight_N"],checks=checks,normal=normal,
                governing=controlling,balance_residual={k:r["residual"] for k,r in data["balance"].items()},
                physical_contacts=len(contacts["issues"]) if "issues" in contacts else None,
                away_from_joints=contacts.get("away_from_joints"),detail_sha256=body["detail_sha256"],
                model_sha256=data["basis"]["model_sha256"],warnings=data.get("warnings",[]))


@numerical
def warehouse_sizing(study,catalogue,design,basis_sha256):
    """Enumerate finite section assignments and rank those within the supplied limits."""
    basis,source=_verified(study,catalogue,design,basis_sha256)
    candidates,unresolved={},[]
    for uid,record in basis["candidate_models"].items():
        try:
            row=_candidate(study,catalogue,design,record,source)
            row["mass_change_kg"]=row["mass_kg"]-basis["original_mass_kg"]
            candidates[uid]=row
        except AnalysisError as error:
            unresolved.append(uid)
            candidates[uid]=dict(status="unresolved",reason=str(error),within_declared_limits=None)
    frontier,winners,count=_frontier(candidates)
    warnings=["Recheck joint dimensions, physical contacts and connections for every changed assignment."]
    if unresolved:
        warnings.append("Unresolved assignments are absent from all rankings. The search is incomplete.")
    if not count:
        warnings.append("No calculated option met every supplied limit.")
    return dict(basis=basis,candidates=candidates,eligible_count=count,currency=design["currency"],
                carbon_scope=design["carbon_scope"],pareto_candidates=frontier,minimum_by_objective=winners,
                complete_enumeration=not unresolved,unresolved=unresolved,warnings=warnings,
                review_required=True,issue_allowed=False,
                scope="Fixed warehouse axes, supports, pressure zones and outer primary dimensions. "
                      "All physical primary and axial members carry gravity at the supplied factors. "
                      "Gross mass, supplied unit rates, signed normal stress and global movements only. "
                      "Physical contacts do not affect these rankings. Review clearances separately. "
                      "No buckling, connection, foundation, waste, fabrication or code assessment.")


def warehouse_sizing_csv(request,report):
    from ._ifc_civil import csv_label

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale warehouse sizing results")
    data=report["result"]
    out=StringIO(newline="")
    writer=csv.writer(out,lineterminator="\n")
    groups=sorted(request["input"]["catalogue"])
    writer.writerow(["input_sha256","loaded_study_sha256","candidate",*["option_"+k for k in groups],
                     "status","within_limits","frontier","mass_kg","change_kg","cost","currency",
                     "carbon_kgCO2e","carbon_scope","critical_case","metric","location","x_m","ratio",
                     "physical_contacts","reason","review_required","issue_allowed"])
    for uid,row in sorted(data["candidates"].items()):
        record=data["basis"]["candidate_models"][uid]
        gov=row.get("governing",{})
        selected=[csv_label(record["groups"][name]) for name in groups]
        writer.writerow([report["input_sha256"],record["loaded_study_sha256"],uid,*selected,row["status"],
                         row["within_declared_limits"],int(uid in data["pareto_candidates"]),
                         row.get("mass_kg"),row.get("mass_change_kg"),row.get("cost"),csv_label(data["currency"]),
                         row.get("carbon_kgCO2e"),csv_label(data["carbon_scope"]),csv_label(gov.get("case","")),
                         gov.get("metric"),csv_label(gov.get("member",gov.get("node",""))),
                         gov.get("x_m"),gov.get("ratio"),row.get("physical_contacts"),
                         csv_label(row.get("reason","")),1,0])
    return out.getvalue().encode("utf-8")
