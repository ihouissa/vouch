"""Physical assembly schedules and rigid group edits with native IFC placements."""
from collections import Counter,defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from math import dist,fsum,isclose

from ._bim import connections,storeys
from ._exchange_geometry import basis,solids,transform,vector
from ._ifc_assembly import hierarchy
from ._ifc_facilities import relative
from ._ifc_types import material_state
from ._stock_common import _csv,_text


def _index(model):
    bodies = solids(model)
    nodes,owners = hierarchy(model,bodies,*storeys(model,bodies))
    if not nodes:
        raise ValueError("Supply at least one documented assembly")
    return {b.id:b for b in bodies},nodes,owners


def move_assembly(model,group,changes,source):
    """Place a whole group rigidly. Component positions in memory stay in world coordinates."""
    if "analysis" in model:
        raise ValueError("Edit the source study and regenerate its linked analysis")
    _text(source)
    if not isinstance(changes,dict) or not changes or changes.keys()-{"origin","axes"}:
        raise ValueError("Give the new assembly origin or axes")
    original,groups,owners = _index(model)
    if not isinstance(group,str) or group not in groups:
        raise ValueError("Unknown assembly ID")
    old = groups[group].element
    origin = vector(changes.get("origin",old["origin"]))
    axes = basis(changes.get("axes",old["axes"]))
    if dist(origin,old["origin"])<1e-12 and all(dist(a,b)<1e-12 for a,b in zip(axes,old["axes"])):
        raise ValueError("The assembly placement is unchanged")

    def move(point,frame=()):
        offset,local = relative(old,point,frame)
        placed = list(transform(origin,axes,offset))
        return placed,[list(transform((0.,0.,0.),axes,u)) for u in local]

    leaves = set(groups[group].leaves)
    for key,body in original.items():
        for opening in body.voids:
            fill = opening.item.get("filling")
            if fill and ((key in leaves)!=(fill in leaves)):
                raise ValueError("Keep each host and its opening fill together during a group move")
    selected = {group}
    for key in reversed(groups):
        if owners.get(key) in selected:
            selected.add(key)
    result = deepcopy(model)
    for row in result["assemblies"]:
        if row["id"] in selected:
            before = groups[row["id"]].element
            row["origin"],row["axes"] = move(before["origin"],before["axes"])
    updated = dict(assembly=group,source=source,before=dict(origin=old["origin"],axes=old["axes"]),
                   after=dict(origin=list(origin),axes=list(map(list,axes))))
    for item in result["elements"]:
        key = item["id"]
        if key not in leaves:
            continue
        if not isinstance(item.get("sources",[]),list):
            raise ValueError(f"{key}: expected a list of source records")
        body = original[key]
        if body.shape=="swept_disk":
            for segment in item["path"]:
                for endpoint in ("start","mid","end"):
                    if endpoint in segment:
                        segment[endpoint] = move(segment[endpoint])[0]
        else:
            item["origin"],item["axes"] = move(body.origin,body.axes)
        item.setdefault("sources",[]).append(dict(assembly=group,source=source))
        if "ifc_properties" in item:
            item["source_ifc_properties"] = item.pop("ifc_properties")
        item["review_required"] = True
    revised,_,_ = _index(result)
    for key in leaves:
        if not isclose(original[key].volume,revised[key].volume,abs_tol=1e-12,rel_tol=1e-9):
            raise ValueError(f"{key}: rigid placement changed component volume")
    links = connections(result,revised.values())
    outside = sorted(k for k,row in links.items() if (row["from"] in leaves)!=(row["to"] in leaves))
    updated.update(groups=sorted(selected),elements=sorted(leaves),external_connections=outside)
    result.setdefault("assembly_history",[]).append(updated)
    result.setdefault("warnings",[]).append(
        f"{group}: repeat the coordination check and review {len(outside)} external connections")
    result.update(review_required=True,issue_allowed=False)
    return result


def _schedule(model):
    products,groups,owners = _index(model)
    def ancestry(key):
        chain = []
        while key in owners:
            key = owners[key]
            chain.append(key)
        return chain

    rows,components,links = [],[],[]
    chain = {}
    for key,body in sorted(products.items()):
        if body.element["type"]=="space":
            continue
        chain[key] = ancestry(key)
        parent = owners.get(key)
        guid = groups[parent].element["ifc_guid"] if parent else None
        components.append((key,body.element["ifc_guid"],parent,guid,body.element["type"],
                          material_state(model,body.element)[0],len(body.voids),body.volume))
    internal,external = Counter(),Counter()
    for key,value in sorted(connections(model,products.values()).items()):
        a,b = value["from"],value["to"]
        common = set(chain[a])&set(chain[b])
        nearest = next((k for k in chain[a] if k in common),None)
        internal.update(common)
        external.update(set(chain[a])^set(chain[b]))
        links.append((key,value["ifc_guid"],a,b,owners.get(a),owners.get(b),nearest,value["source"]))
    ledger = []
    for key,node in sorted(groups.items()):
        row = node.element
        leaves = [products[k] for k in node.leaves]
        volumes = defaultdict(list)
        for body in leaves:
            volumes[material_state(model,body.element)[0]].append(body.volume)
        total = fsum(v.volume for v in leaves)
        count = sum(len(v.voids) for v in leaves)
        materials = [dict(material=k,products=len(v),volume_m3=fsum(v)) for k,v in
                     sorted(volumes.items(),key=lambda pair:str(pair[0]))]
        rows.append((key,row["ifc_guid"],owners.get(key),row["name"],row["assembly_place"],row["predefined_type"],
                     node.level,node.space,len(row["members"]),len(leaves),count,total,internal[key],external[key]))
        ledger.append(dict(**row,owner=owners.get(key),storey=node.level,space=node.space,depth=node.depth,
                           products=len(leaves),openings=count,volume_m3=total,materials=materials,
                           internal_connections=internal[key],external_connections=external[key]))
    roots = sorted(groups.keys()-owners.keys())
    assigned = {k for k in chain if chain[k]}
    report = dict(assemblies=ledger,roots=roots,assigned=len(assigned),unassigned=sorted(chain.keys()-assigned),
                  assigned_volume_m3=fsum(products[k].volume for k in sorted(assigned)),connections=len(links))
    return report,rows,components,links


def assembly_files(model,groups=None):
    """Write and independently reopen a component hierarchy before making schedules."""
    from ._coordination import compare_models
    from ._ifc import ifc_bytes
    from ._ifc_import import import_ifc
    if groups is not None:
        if model.get("assemblies"):
            raise ValueError("The input already defines assemblies")
        model = dict(model,assemblies=groups)
    _index(model)
    raw = ifc_bytes(model)
    reopened = import_ifc(raw)
    delta = compare_models(model,reopened)
    if any(delta.get(key) for key in ("added","removed","changed","assemblies","connections")):
        raise ValueError("Reopened IFC changed components, assembly membership or connections")
    report,rows,components,links = _schedule(reopened)
    files = {
        "model.ifc":raw,
        "assemblies.csv":_csv(("id","guid","owner","name","place","type","storey","space","members","products",
                              "openings","volume_m3","internal_connections","external_connections"),rows),
        "assembly-components.csv":_csv(("id","guid","owner","owner_guid","type","material","openings","volume_m3"),
                                        components),
        "assembly-links.csv":_csv(("id","guid","from","to","from_owner","to_owner","common_owner","source"),links),
    }
    report.update(source_sha256=model.get("source_sha256"),project_id=reopened["project_id"],
                  checked_products=delta["unchanged"],files={k:sha256(v).hexdigest() for k,v in files.items()},
                  review_required=True,issue_allowed=False,scope=(
                      "Physical membership only. Volumes sum individual products. Nested groups include their descendants. "
                      "Do not sum the assembly rows or infer load transfer, fabrication or installation approval."))
    files["assembly-check.json"] = (json.dumps(report,allow_nan=False,ensure_ascii=False,indent=2)+"\n").encode()
    return files
