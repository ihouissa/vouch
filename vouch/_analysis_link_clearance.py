"""Discrete end spaces on axial link boxes, followed by a solid overlap check."""
from __future__ import annotations

from copy import deepcopy
import csv
from dataclasses import dataclass
from decimal import Decimal
from io import StringIO
import math

from .analysis import AnalysisError,_number,np
from ._analysis_loads import _keys,_label,fingerprint
from ._analysis_modes import numerical
from ._exchange_geometry import solid


@dataclass(frozen=True)
class _Box:
    uid:str
    centre:object
    axes:object
    half:object
    aligned:object
    first:int


@dataclass(frozen=True)
class _Pair:
    left:str
    right:str
    directions:object
    initial:object
    variables:object
    rates:object

    def gap(self,amounts):
        return self.initial+(self.rates*amounts[self.variables]).sum(axis=0)

    def witness(self,amounts):
        current=self.gap(amounts)
        i=int(current.argmax())
        return dict(elements=[self.left,self.right],direction=self.directions[i].tolist(),
                    original_m=float(self.initial[i]),projected_m=float(current[i]))


def _box(product,index):
    """Enclose every solid, including its voids, in the oriented size box."""
    body=solid(product)
    if math.dist(body.extrusion_axis,[0.,0.,1.])>1.e-12:
        raise AnalysisError("A skew extrusion has no supported clearance envelope")
    half=np.array(body.size)*.5
    axes=np.array(body.axes)
    centre=np.array(body.origin)+half@axes
    return _Box(body.id,centre,axes,half,half@abs(axes),index)


def _relationship(a,b):
    # Six face normals, nine edge products and the three world axes. Both
    # projection directions matter when two envelopes meet at a common end.
    cross=np.cross(a.axes[:,None,:],b.axes[None,:,:]).reshape(-1,3)
    axes=np.vstack((np.eye(3),a.axes,b.axes,cross))
    axes=axes[np.linalg.norm(axes,axis=1)>1.e-10]
    # Duplicate parallel directions add no information. Retain the original
    # full-precision unit vectors when removing repeated axes.
    unique={}
    for row in axes:
        row=row/np.linalg.norm(row)
        if row[int(abs(row).argmax())]<0.:
            row=-row
        unique.setdefault(tuple(np.round(row,13)),row)
    axes=np.array(list(unique.values()))
    axes=np.vstack((axes,-axes))
    left,right=axes@a.axes.T,axes@b.axes.T
    initial=axes@(b.centre-a.centre)-abs(left)@a.half-abs(right)@b.half
    variables=[np.where(left[:,2]>0.,a.first+1,a.first)]
    rates=[abs(left[:,2])]
    if b.first>=0:
        variables.append(np.where(right[:,2]>0.,b.first,b.first+1))
        rates.append(abs(right[:,2]))
    return _Pair(a.uid,b.uid,axes,initial,np.array(variables,dtype=int),np.array(rates))


def _definition(definition):
    _keys(definition,("source","clearance_m","increment_m","maximum_end_m","minimum_retained_fraction",
                      "link_connections","order"))
    _label(definition["source"],"link clearance source")
    if definition["link_connections"]!="unresolved":
        raise AnalysisError("A clearance study must keep link connections unresolved")
    if definition["order"]!="member_id_start_end":
        raise AnalysisError("Use the explicit member ID, start, end tie order")
    for key in ("clearance_m","maximum_end_m","increment_m","minimum_retained_fraction"):
        _number(definition[key],key,positive=True)
    if definition["minimum_retained_fraction"]>1.:
        raise AnalysisError("The retained fraction cannot exceed one")
    if not 1.e-7<=definition["increment_m"]<=definition["maximum_end_m"]<=1.e6*definition["increment_m"]:
        raise AnalysisError("Choose a cut increment of at least 1e-7 m and one to one million steps")


def _problem(study,definition):
    from .analysis_studies import run_study

    _definition(definition)
    _keys(study,("operation","source","revision","input"))
    if study["operation"]!="warehouse_joint_assembly":
        raise AnalysisError("Select a complete fitted warehouse_joint_assembly request")
    fitted=run_study(study)["result"]
    if study["revision"]!=fitted["basis"]["revision"]:
        raise AnalysisError("The assembly and underlying revision differ")
    source=fitted["detail_model"]
    links=sorted(p["id"] for p in source["elements"] if p["type"]=="brace")
    if not links:
        raise AnalysisError("Select an assembly with axial links")
    indices={uid:2*i for i,uid in enumerate(links)}
    boxes={p["id"]:_box(p,indices.get(p["id"],-1)) for p in source["elements"]}
    inc=Decimal(str(definition["increment_m"]))
    fraction=(1-Decimal(str(definition["minimum_retained_fraction"])))/2
    maximum=Decimal(str(definition["maximum_end_m"]))
    caps={uid:int(min(maximum,fraction*Decimal(str(2*boxes[uid].half[2])))//inc) for uid in links}
    limit=max(max(abs(p.centre)+p.aligned) for p in boxes.values())
    guard=max(1.e-11,128*math.ulp(float(limit)))
    desired=definition["clearance_m"]+guard
    if guard>=float(inc)/4:
        raise AnalysisError("Use local coordinates or increase the step for the supplied numerical scale")
    possible=len(links)*(len(boxes)-len(links))+len(links)*(len(links)-1)//2
    records={uid:dict(length_m=float(2*boxes[uid].half[2]),maximum_steps_each_end=caps[uid]) for uid in links}
    basis=dict(study_sha256=fingerprint(study),source_model_sha256=fitted["model_sha256"],
               definition_sha256=fingerprint(definition),project_id=source["project_id"],revision=study["revision"],
               target_m=desired,numerical_allowance_m=guard,candidate_pairs=possible,links=records,
               review_required=True,issue_allowed=False)
    basis["basis_sha256"]=fingerprint(dict(schema="link-clearance-v1",basis=basis))
    return basis,fitted,boxes


@numerical
def warehouse_link_basis(study,definition):
    """Bind the link IDs, cut grid, envelope target and original model."""
    return _problem(study,definition)[0]


def _constraints(basis,boxes):
    active=[]
    zero=np.zeros(2*len(basis["links"]))
    retained=None
    compared=0
    for uid in basis["links"]:
        first=boxes[uid]
        for key,second in sorted(boxes.items()):
            if second.first>=0 and second.first<=first.first:
                continue
            compared+=1
            span=second.centre-first.centre
            distance=abs(span)-first.aligned-second.aligned
            j=int(distance.argmax())
            if distance[j]>=basis["target_m"]:
                if retained is None or distance[j]<retained["projected_m"]:
                    vector=[0.]*3
                    vector[j]=1. if span[j]>0. else -1.
                    retained=dict(elements=[uid,key],direction=vector,
                                  original_m=float(distance[j]),projected_m=float(distance[j]))
                continue
            pair=_relationship(first,second)
            cert=pair.witness(zero)
            if cert["projected_m"]>=basis["target_m"]:
                if retained is None or cert["projected_m"]<retained["projected_m"]:
                    retained=cert
            else:
                active.append(pair)
                if len(active)>20000:
                    raise AnalysisError("Reduce the clearance target or select a smaller frame")
    if compared!=basis["candidate_pairs"]:
        raise AnalysisError("Incomplete link pair inventory")
    return active,retained


def _search(basis,pairs,increment):
    """Minimise the maximum step count and then each end in the declared order."""
    target=basis["target_m"]
    caps=np.repeat([row["maximum_steps_each_end"] for row in basis["links"].values()],2)
    attached=[[] for _ in caps]
    for pair in pairs:
        for index in set(pair.variables.ravel()):
            attached[index].append(pair)

    def passes(rows,steps):
        amounts=steps*increment
        return all(row.gap(amounts).max()>=target for row in rows)

    def reduce(lo,hi,accepted):
        while lo<hi:
            mid=(lo+hi)//2
            if accepted(mid):
                hi=mid
            else:
                lo=mid+1
        return lo

    failures=[row.witness(caps*increment) for row in pairs if not passes([row],caps)]
    if failures:
        return None,dict(blockers=failures)
    maximum=reduce(0,int(caps.max()),lambda m:passes(pairs,np.minimum(m,caps)))
    count=np.minimum(caps,maximum)
    upper=count.copy()
    for index,rows in enumerate(attached):
        def accepted(step):
            current=count.copy()
            current[index]=step
            return passes(rows,current)
        count[index]=reduce(0,int(count[index]),accepted)
    if not passes(pairs,count):
        raise AnalysisError("The selected link clearances failed the final projection check")
    witnesses=[]
    first_failure=None
    if maximum:
        smaller=np.minimum(caps,maximum-1)*increment
        first_failure=next(row.witness(smaller) for row in pairs if row.gap(smaller).max()<target)
    for index,steps in enumerate(count):
        witness=None
        if steps:
            smaller=count.copy()
            smaller[index]-=1
            # Set later ends to their largest permitted values to show
            # that no still-unselected end can permit this reduction.
            smaller[index+1:]=upper[index+1:]
            witness=next((row.witness(smaller*increment) for row in attached[index]
                          if row.gap(smaller*increment).max()<target),None)
            if witness is None:
                raise AnalysisError("The claimed end minimum has no one-step witness")
        witnesses.append(witness)
    return count,dict(maximum_steps=maximum,maximum_cut_m=maximum*increment,
                      cap_one_step_less=first_failure,end_one_step_less=witnesses)


def _modified(fitted,study,definition,basis,steps,boxes):
    model=deepcopy(fitted["detail_model"])
    source=study["input"]["study"]["input"]["study"]["input"]["profiles"]
    groups={uid:row for row in source["groups"].values() for uid in row["members"]}
    records={}
    for product in model["elements"]:
        if product["type"]!="brace":
            continue
        uid=product["id"]
        box=boxes[uid]
        vector=box.axes[2]
        group=groups[uid]
        density=source["materials"][group["material"]]["density_kg_m3"]
        gross=solid(product)
        a,b=map(int,steps[box.first:box.first+2])
        u,v=(amount*definition["increment_m"] for amount in (a,b))
        length=product["size"][2]
        reserved=length-u-v
        if reserved<definition["minimum_retained_fraction"]*length-1.e-11:
            raise AnalysisError("A shortened brace violates the specified retained fraction")
        product["origin"]=(np.array(product["origin"])+u*vector).tolist()
        product["size"][2]=reserved
        product["sources"].append(definition["source"])
        trimmed=solid(product)
        expected=(length-u-v)*gross.area
        if not math.isclose(expected,trimmed.volume,rel_tol=1.e-10):
            raise AnalysisError("Inconsistent link setback volume at "+uid)
        original_start=box.centre-vector*length/2
        original_end=box.centre+vector*length/2
        records[uid]=dict(start_steps=a,end_steps=b,start_m=u,end_m=v,original_length_m=length,
                          retained_fraction=reserved/length,net_length_m=reserved,area_m2=gross.area,
                          start_joint_m=original_start.tolist(),end_joint_m=original_end.tolist(),
                          start_cut_m=(original_start+u*vector).tolist(),end_cut_m=(original_end-v*vector).tolist(),
                          density_kg_m3=density,mass_kg=density*trimmed.volume,removed_kg=density*(gross.volume-trimmed.volume),
                          review_required=True,connection_status="unresolved")
    return model,{k:records[k] for k in sorted(records)}


@numerical
def warehouse_link_clearance(study,definition,basis_sha256):
    """Conservative envelope separation, preserving the missing connections for review."""
    from .exchange import clashes

    basis,fitted,boxes=_problem(study,definition)
    if basis_sha256!=basis["basis_sha256"]:
        raise AnalysisError("Stale link clearance basis. Review the original joint model and end settings")
    active,retained=_constraints(basis,boxes)
    scale=definition["increment_m"]
    steps,proof=_search(basis,active,scale)
    previous=fitted["contact"]["after"]
    result=dict(basis=basis,proof=proof,active_pairs=len(active),previous_product_pairs=len(previous["issues"]),
                scope="Each product uses its full oriented size box. All link ends move on the given grid. "
                      "Minimise the largest end cut, then each end in the declared order. "
                      "A projected gap is a sufficient clearance certificate. It can overstate required cuts. "
                      "The gross structural model still assumes complete load paths.",
                review_required=True,issue_allowed=False,connection_status="unresolved")
    if steps is None:
        return dict(result,status="blocked",warnings=["Some link pairs cannot meet the stated envelope target. "
                                                      "Review the supplied bounds and connector geometry."])
    evidence=[row.witness(steps*scale) for row in active]
    bounds=evidence+([retained] if retained else [])
    lowest=min(bounds,key=lambda r:r["projected_m"])
    try:
        model,records=_modified(fitted,study,definition,basis,steps,boxes)
        contacts=clashes(model)
    except ValueError as error:
        raise AnalysisError(str(error)) from error
    if any(any(key in records for key in row["elements"]) for row in contacts["issues"]):
        raise AnalysisError("The solid check contradicts the envelope clearance")
    totals={k:math.fsum(item[k] for item in records.values())
            for k in ("original_length_m","net_length_m","mass_kg","removed_kg")}
    if not math.isclose(totals["mass_kg"]+totals["removed_kg"],fitted["totals"]["link_mass_kg"],rel_tol=1.e-10):
        raise AnalysisError("The selected link mass differs from the original calculation")
    totals.update(connection_ends=2*len(records),removed_length_m=totals["original_length_m"]-totals["net_length_m"],
                  adjusted_frame_kg=fitted["totals"]["trimmed_frame_kg"]-totals["removed_kg"])
    warnings=["All "+str(2*len(records))+" link ends lack a physical connection design. "
              "Do not use the gross frame forces for a disconnected model."]
    if contacts["issues"]:
        warnings.append("Additional physical conflicts remain between products other than links.")
    return dict(result,status="calculated",links=records,detail_model=model,model_sha256=fingerprint(model),
                totals=totals,warnings=warnings,projected_minimum=lowest,active_witnesses=evidence,
                clearance_bound_m=lowest["projected_m"],solid_check=contacts)


def link_csv(request,report):
    """One row per unconnected link end, including the neighbouring controlling pair."""
    from ._ifc_civil import csv_label

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale link end schedule")
    data=report["result"]
    if data["status"]!="calculated":
        raise AnalysisError("Resolve blocked link envelopes before requesting a schedule")
    out=StringIO(newline="")
    writer=csv.writer(out,lineterminator="\n")
    writer.writerow(["input_sha256","model_sha256","link","end","steps","setback_m","cut_x_m","cut_y_m","cut_z_m",
                     "node_x_m","node_y_m","node_z_m","one_step_neighbour","one_step_projection_m",
                     "minimum_target_m","connection_status","review_required","issue_allowed"])
    for i,(uid,row) in enumerate(sorted(data["links"].items())):
        for j,side in enumerate(("start","end")):
            proof=data["proof"]["end_one_step_less"][2*i+j]
            other=next(k for k in proof["elements"] if k!=uid) if proof else ""
            writer.writerow([report["input_sha256"],data["model_sha256"],csv_label(uid),side,
                             row[side+"_steps"],row[side+"_m"],*row[side+"_cut_m"],*row[side+"_joint_m"],
                             csv_label(other),proof["projected_m"] if proof else "",data["basis"]["target_m"],
                             row["connection_status"],1,0])
    return out.getvalue().encode("utf-8")
