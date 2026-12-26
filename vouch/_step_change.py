"""Review one rigid assembly move from a returned STEP file and preserve IFC source records."""
from hashlib import sha256
import json
from math import dist,isclose
import re

from ._assembly_exchange import move_assembly
from ._coordination import clashes,compare_models
from ._exchange_geometry import solids,transform
from ._faceted import contours
from ._ifc_facilities import relative
from ._ifc_import import _Reader,_compose,import_ifc
from ._step_cad import import_step,step_bytes
from ._step_reader import parse_step
from ._step_write import _list,_real
from ._stock_common import _csv,_text

_LENGTH = 1.e-7
_DIRECTION = 1.e-9


def _sha(data):
    return sha256(data).hexdigest()


def _physical(data):
    try:
        reader = _Reader(data)
        model = reader.read(True)
    except (TypeError,AttributeError,RecursionError,OverflowError,IndexError,KeyError) as error:
        raise ValueError(f"Invalid physical IFC source: {error}") from error
    if reader.step.schema!="IFC4" or not model.get("assemblies") or any(
            key in model for key in ("alignments","terrains","facilities","axis_members")):
        raise ValueError("Expected physical IFC4 building assemblies")
    if model["warnings"] or any(e.name.startswith(("IFCSTRUCTURAL","IFCTASK","IFCWORK","IFCCOST",
                                                  "IFCAPPROVAL","IFCRELASSOCIATESAPPROVAL"))
                                for e in reader.step.records.values()):
        raise ValueError("Resolve IFC warnings or remove linked analyses, approvals and schedules separately")
    return reader,model


def _rewrite(data,reader,group,desired):
    """Only replace one placement. An old origin or axis may be shared by unrelated objects."""
    step = reader.step
    found = [row for _,row in step.entities("IFCELEMENTASSEMBLY") if row[0]==group["ifc_guid"]]
    if len(found)!=1:
        raise ValueError("Expected one IFC assembly GlobalId")
    ref = found[0][5]
    placement = step.entity(ref,"IFCLOCALPLACEMENT")
    contexts = [r for r in reader.project[7] if step.entity(r).name=="IFCGEOMETRICREPRESENTATIONCONTEXT"
                and step.entity(r)[2]==3]
    parent = reader.context(contexts[0])
    relative_to = "$"
    if placement[0] is not None:
        parent = _compose(parent,reader.placement(placement[0]))
        relative_to = f"#{placement[0].id}"
    point,frame = relative(dict(origin=parent[0],axes=parent[1]),desired["origin"],desired["axes"])
    last = max(step.records)
    if last>999999999995:
        raise ValueError("No space for four STEP records")
    first = last+1
    rows = [f"#{first}=IFCCARTESIANPOINT({_list(_real(t/reader.factor) for t in point)});",
            f"#{first+1}=IFCDIRECTION({_list(map(_real,frame[2]))});",
            f"#{first+2}=IFCDIRECTION({_list(map(_real,frame[0]))});",
            f"#{first+3}=IFCAXIS2PLACEMENT3D(#{first},#{first+1},#{first+2});"]
    # This adapter is deliberately limited to external, one-line placement
    # records. Parse again below to check that the edit reached the right record.
    line = f"#{ref.id}=IFCLOCALPLACEMENT({relative_to},#{placement[1].id});".encode()
    change = f"#{ref.id}=IFCLOCALPLACEMENT({relative_to},#{first+3});"
    target = re.compile(rb"^"+re.escape(line)+rb"(?=\r?$)",re.M)
    newline = "\r\n" if b"\r\n" in data else "\n"
    result,count = target.subn(newline.join([*rows,change]).encode(),data)
    if count!=1:
        raise ValueError("Expected one canonical IFC placement line")
    actual = parse_step(result)
    if (len(actual.records)!=len(step.records)+4 or actual.entity(ref)[1].id!=first+3
            or any(actual.records.get(i)!=e for i,e in step.records.items() if i!=ref.id)):
        raise ValueError("The IFC revision changed unrelated records")
    return result,dict(replaced_placement=ref.id,added_records=list(range(first,first+4)),
                       unchanged_records=len(step.records)-1)


def _groups(model):
    return {row["id"]:row for row in model.get("assemblies",[])}


def _check_return(expected,received):
    """Compare each assembly frame and both caps of every component in world coordinates."""
    a,b = _groups(expected),_groups(received)
    if expected["project_id"]!=received["project_id"] or a.keys()!=b.keys():
        raise ValueError("Project or assembly identities changed in the STEP return")
    for key,row in a.items():
        other = b[key]
        if (row["members"]!=other["members"] or row["name"]!=other["name"]
                or dist(row["origin"],other["origin"])>_LENGTH
                or any(dist(u,v)>_DIRECTION for u,v in zip(row["axes"],other["axes"]))):
            raise ValueError(f"{key}: unexpected STEP assembly membership or placement")
    before,after = ({body.id:body for body in solids(m)} for m in (expected,received))
    if before.keys()!=after.keys():
        raise ValueError("STEP component identities changed")
    largest,vertices = 0.,0
    for key,x in before.items():
        y = after[key]
        first,second = (body.element["sources"][0] for body in (x,y))
        if any(first[f]!=second[f] for f in ("product_id","product_name")):
            raise ValueError(f"{key}: different STEP product definition")
        rings,other = contours(x),contours(y)
        if ([len(r) for r in rings]!=[len(r) for r in other]
                or any(dist(p,q)>_DIRECTION for p,q in zip(x.axes,y.axes))
                or not isclose(x.volume,y.volume,rel_tol=1.e-7,abs_tol=1.e-15)):
            raise ValueError(f"{key}: STEP part geometry or orientation changed")
        def point(body,p,cap):
            return transform(body.origin,body.axes,(*p,body.size[2]*cap))
        for r,s in zip(rings,other,strict=True):
            for p,q in zip(r,s,strict=True):
                for cap in (0,1):
                    d = dist(point(x,p,cap),point(y,q,cap))
                    if d>_LENGTH:
                        raise ValueError(f"{key}: unexpected STEP component position or profile")
                    largest = max(d,largest)
                    vertices += 1
    return dict(groups=len(a),products=len(before),vertices=vertices,max_position_error_m=largest,
                position_tolerance_m=_LENGTH,direction_tolerance=_DIRECTION)


def step_return_files(ifc,original,returned,group,*,source,expected_sha256,coordinate=False,created_at=None):
    """Build a new unissued IFC revision from a pinned source and one reviewed STEP group change."""
    _text(source)
    _text(group)
    if type(coordinate) is not bool or (created_at is not None and not coordinate):
        raise ValueError("A coordination timestamp requires a coordination request")
    if not isinstance(ifc,bytes) or not isinstance(expected_sha256,str) or _sha(ifc)!=expected_sha256:
        raise ValueError("Original IFC SHA256 mismatch")
    reader,model = _physical(ifc)
    selected = _groups(model).get(group)
    if selected is None:
        raise ValueError("Select one source IFC assembly")
    if not isinstance(original,bytes) or original!=step_bytes(model):
        raise ValueError("The original STEP does not match the IFC export")
    candidate = import_step(returned)
    found = _groups(candidate).get(group)
    if not found:
        raise ValueError("The STEP return lacks the selected assembly")
    target = {k:found[k] for k in ("origin","axes")}
    if (dist(selected["origin"],target["origin"])<=_LENGTH
            and all(dist(x,y)<=_DIRECTION for x,y in zip(selected["axes"],target["axes"]))):
        raise ValueError("The selected assembly placement is unchanged within review tolerances")
    expected = move_assembly(model,group,target,source)
    proposal = expected["assembly_history"][-1]
    geometry = _check_return(import_step(step_bytes(expected)),candidate)
    data,records = _rewrite(ifc,reader,selected,target)
    actual = import_ifc(data)
    check = compare_models(expected,actual,tolerance_m=_LENGTH)
    if any(check.get(field) for field in ("added","removed","changed","ifc_types","assemblies","connections")):
        raise ValueError("The returned IFC failed the assembly and product check")
    before,after = (clashes(m,focus=[group]) for m in (model,actual))
    def pairs(report):
        return {tuple(sorted(i["elements"])) for i in report["issues"]}
    coordination = dict(before=before,after=after,added_pairs=sorted(pairs(after)-pairs(before)),
                        absent_pairs=sorted(pairs(before)-pairs(after)))
    old,new = ({row["id"]:row for row in m["elements"]} for m in (model,actual))
    rows = []
    for key in proposal["elements"]:
        a,b = old[key],new[key]
        rows.append((key,a["ifc_guid"],*a["origin"],*b["origin"],dist(a["origin"],b["origin"])))
    table = _csv(("id","ifc_guid","old_x_m","old_y_m","old_z_m","new_x_m","new_y_m","new_z_m",
                  "distance_m"),rows)
    files = {"model.ifc":data,"moved-products.csv":table}
    if coordinate:
        from ._bcf import coordination_files
        files.update(coordination_files(data,focus=[group],created_at=created_at))
    report = dict(source_ifc_sha256=expected_sha256,source_step_sha256=_sha(original),return_step_sha256=_sha(returned),
                  project_id=actual["project_id"],ifc_project_guid=actual["ifc_project_guid"],
                  assembly_guid=selected["ifc_guid"],move=proposal,geometry_check=geometry,
                  record_check=records,coordination=coordination,connections=len(actual.get("connections",[])),
                  openings=sum(len(i.get("openings",[])) for i in new.values()),
                  fills=sum(bool(c.get("filling")) for i in new.values() for c in i.get("openings",[])),
                  files={k:_sha(v) for k,v in files.items()},review_required=True,issue_allowed=False,
                  scope="One rigid group change. Source relationships remain for review. "
                        "Repeat downstream checks and confirm storeys, external connections and clearances. "
                        "The overlap check covers the selected group and tests no movement path.")
    files["step-return.json"] = (json.dumps(report,indent=2,allow_nan=False,ensure_ascii=False)+"\n").encode()
    return files
