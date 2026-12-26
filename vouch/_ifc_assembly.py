"""One rooted physical decomposition per product. No geometry is repeated at the parent."""
from copy import deepcopy
from dataclasses import dataclass
from math import dist
import re

from ._bim import _fields,_label
from ._exchange_geometry import IDENTITY,basis,transform,vector
from ._ifc_facilities import relative
from ._ifc_properties import validate_sets,write_groups
from ._step_write import _list,_text

# These values are shared by IFC2X3, IFC4 and IFC4X3_ADD2.
_KINDS = ("ACCESSORY_ASSEMBLY ARCH BEAM_GRID BRACED_FRAME GIRDER REINFORCEMENT_UNIT "
          "RIGID_FRAME SLAB_FIELD TRUSS USERDEFINED NOTDEFINED").split()
_PLACES = ("FACTORY","SITE","NOTDEFINED")
_ALLOWED = {"id","name","source","members","object_type","predefined_type","assembly_place","origin","axes",
            "ifc_guid","ifc_aggregate_guid","classifications","property_sets","quantity_sets"}
_GUID = re.compile(r"[0-3][0-9A-Za-z_$]{21}")
_DEPTH = 24


@dataclass
class Assembly:
    id: str
    element: dict
    level: str
    space: str | None
    leaves: tuple
    depth: int


def _row(value):
    _fields(value,_ALLOWED,"assembly")
    key = _label(value.get("id"),"assembly ID")
    name = _label(value.get("name",key),"assembly name")
    source = value.get("source")
    if not isinstance(source,str) or not source.strip() or len(source)>4096:
        raise ValueError("Expected assembly source evidence")
    where = value.get("assembly_place","NOTDEFINED")
    kind = value.get("predefined_type","NOTDEFINED")
    if where not in _PLACES or kind not in _KINDS:
        raise ValueError(f"{key}: unknown assembly place or predefined type")
    if kind=="USERDEFINED" or "object_type" in value:
        _label(value.get("object_type"),"assembly object type")
    for field in ("ifc_guid","ifc_aggregate_guid"):
        if field in value and (not isinstance(value[field],str) or not _GUID.fullmatch(value[field])):
            raise ValueError("Invalid IFC assembly or relationship GlobalId")
    for attr in ("property_sets","quantity_sets"):
        if attr in value and not value[attr]:
            raise ValueError("Expected nonempty assembly property and quantity groups")
    validate_sets(value)
    members = value.get("members")
    if (not isinstance(members,list) or not members or not all(isinstance(k,str) and k.strip() for k in members)
            or len(set(members))!=len(members)):
        raise ValueError(f"{key}: supply distinct assembly members")
    return dict(value,name=name,predefined_type=kind,assembly_place=where,members=sorted(members))


def hierarchy(model,bodies,levels,assignment):
    """Resolve every leaf once. A root belongs to one storey and optionally one space."""
    rows = model.get("assemblies",[])
    if not isinstance(rows,list) or len(rows)>4096:
        raise ValueError("Supply a list of up to 4096 assemblies")
    if not rows:
        return {},{}
    products = {b.id:b for b in bodies}
    occupied = set(products)|{cut.id for b in products.values() for cut in b.voids}
    definitions,owners,nodes = {},{},{}
    for raw in rows:
        row = _row(raw)
        key = row["id"]
        if key in occupied or key in definitions:
            raise ValueError(f"{key}: conflicting product or assembly ID")
        definitions[key] = row
        for child in row["members"]:
            if child in owners:
                raise ValueError(f"{child}: more than one assembly parent")
            owners[child] = key

    def descend(key,path):
        if key in nodes:
            return nodes[key]
        if key in path or len(path)>=_DEPTH:
            raise ValueError("Cyclic or excessive assembly depth")
        row = definitions[key]
        slots,children,depth = set(),[],1
        for member in row["members"]:
            if member in definitions:
                node = descend(member,path+(key,))
                slots.add((node.level,node.space))
                children.extend(node.leaves)
                depth = max(depth,1+node.depth)
            else:
                if (member not in assignment or member not in products
                        or products[member].element["type"]=="space"):
                    raise ValueError(f"{member}: expected a physical building product or assembly")
                slots.add((assignment[member],products[member].element.get("space")))
                children.append(member)
        if len(slots)!=1:
            raise ValueError(f"{key}: all components must have the same storey and space")
        if depth>_DEPTH:
            raise ValueError("Excessive assembly depth")
        level,space = slots.pop()
        origin = vector(row.get("origin",(0.,0.,levels[level]["elevation_m"])))
        if max(map(abs,origin))>1e8:
            raise ValueError("Assembly placement is outside the engineering model")
        axes = basis(row.get("axes",IDENTITY))
        row.update(origin=list(origin),axes=list(map(list,axes)))
        nodes[key] = Assembly(key,row,level,space,tuple(children),depth)
        return nodes[key]

    for key in sorted(definitions):
        descend(key,())
    return nodes,owners


def write_assemblies(f,nodes,owners,levels,tree,products,contents):
    """Create parents before their children so every placement has a known base."""
    refs,placements = {},{}
    for key in reversed(nodes):
        node = nodes[key]
        row = node.element
        if key in owners:
            parent = owners[key]
            origin,axes = relative(nodes[parent].element,row["origin"],row["axes"])
            base = placements[parent]
        else:
            x,y,z = row["origin"]
            origin,axes = (x,y,z-levels[node.level]["elevation_m"]),row["axes"]
            base = tree[node.level][1]
        place = placements[key] = f.placement(base,origin,axes)
        kind = "."+row["predefined_type"]+"."
        made = "."+row["assembly_place"]+"."
        descriptor = _text(row["object_type"]) if row.get("object_type") else "$"
        ref = f.add("IFCELEMENTASSEMBLY",f.guid("assembly",key,row.get("ifc_guid")),"$",_text(row["name"]),
                    _text(row["source"]),descriptor,place,"$",_text(key),made,kind)
        refs[key] = ref
        write_groups(f,node,ref)
        if key not in owners:
            (products[node.level] if node.space is None else contents[node.space]).append(ref)
    return refs,placements


def aggregate(f,nodes,refs,physical):
    by_id = refs|physical
    for key,node in nodes.items():
        row = node.element
        f.add("IFCRELAGGREGATES",f.guid("assembly-parts",key,row.get("ifc_aggregate_guid")),
              "$","$","$",refs[key],_list(by_id[child] for child in row["members"]))


def _literal(value):
    if value is None:
        return "NOTDEFINED"
    if not isinstance(value,str) or not value.startswith(".") or not value.endswith("."):
        raise ValueError("Expected an IFC assembly enumeration")
    return value[1:-1]


def read_assemblies(reader):
    """Inherit containment through aggregation. Keep component placement independent."""
    records = dict(reader.step.entities("IFCELEMENTASSEMBLY"))
    if not records:
        return
    if len(records)>4096:
        raise ValueError("Too many IFC assemblies")
    model_contexts = [r for r in reader.project[7] if reader.record(r).name=="IFCGEOMETRICREPRESENTATIONCONTEXT"
                      and reader.record(r)[2]==3]
    if len(model_contexts)!=1:
        raise ValueError("Expected one 3D IFC context for assembly placements")
    base,axes = reader.context(model_contexts[0])
    groups = {}
    for ref,e in records.items():
        if len(e.args)!=10 or e[6] is not None:
            raise ValueError("Expected a nongeometric component assembly with ten IFC fields")
        if (ref in reader.materials or ref in reader.unsupported_materials or ref in reader.sections
                or ref in reader.type_assignments):
            raise ValueError("A typed or materialised assembly needs a separate definition review")
        if e[9] is None and reader.step.schema=="IFC2X3":
            raise ValueError("An IFC2X3 assembly requires its predefined type")
        guid = reader._reserve_guid(e[0])
        uid = guid if e[7] is None else e[7]
        item = dict(id=uid,name=e[2] or uid,source=e[3] or f"IFC #{ref.id} ({reader.digest})",
                    ifc_guid=guid,assembly_place=_literal(e[8]),predefined_type=_literal(e[9]),
                    **reader.named_sets.get(ref,{}))
        if e[4] is not None:
            item["object_type"] = e[4]
        if e[5] is not None:
            origin,frame = reader.placement(e[5])
            item.update(origin=list(transform(base,axes,origin)),
                        axes=[list(transform((0.,0.,0.),axes,d)) for d in frame])
        if ref in reader.classes:
            item["classifications"] = reader.classes[ref]
        groups[ref] = item
    owners,unrelated = {},set()
    for _,rel in reader.step.entities("IFCRELAGGREGATES"):
        parent = rel[4]
        if parent not in groups:
            unrelated.update(rel[5])
            continue
        item = groups[parent]
        if "members" in item or not isinstance(rel[5],tuple) or not rel[5]:
            raise ValueError("Expected one complete decomposition per assembly")
        item["ifc_aggregate_guid"] = reader._reserve_guid(rel[0])
        members = []
        for child in rel[5]:
            if child in owners or child in reader.containers:
                raise ValueError("IFC component has two parents or both direct and inherited containment")
            owners[child] = parent
            if child in groups:
                members.append(groups[child]["id"])
            else:
                entity = reader.record(child)
                if (entity.name in ("IFCOPENINGELEMENT","IFCOPENINGSTANDARDCASE","IFCSPACE")
                        or len(entity.args)<7 or entity[6] is None
                        or reader.record(entity[6]).name!="IFCPRODUCTDEFINITIONSHAPE"):
                    raise ValueError("An IFC assembly must refer to physical components")
                members.append(reader._identity(child))
        item["members"] = members
    if unrelated.intersection(owners.keys()|groups.keys()):
        raise ValueError("An assembly or component is already aggregated elsewhere")
    if any("members" not in item for item in groups.values()):
        raise ValueError("An IFC assembly has no decomposition")
    inherited = {}
    for ref in groups:
        root = ref
        for depth in range(_DEPTH):
            if root not in owners:
                break
            root = owners[root]
        else:
            raise ValueError("Cyclic or excessive IFC assembly depth")
        container = reader.containers.get(root)
        if container is None or reader.record(container).name not in ("IFCBUILDINGSTOREY","IFCSPACE"):
            raise ValueError("Missing storey or room for IFC assembly")
        inherited[ref] = root
    normalized = [_row(value) for value in groups.values()]
    for child,parent in owners.items():
        if child not in groups:
            root = inherited[parent]
            reader.containers[child] = reader.containers[root]
            reader.contained[child] = reader.contained[root]
    reader.spatial["assemblies"] = normalized


def merge_assemblies(result,model,bodies,levels,places,name,origin,axes,unique):
    nodes,_ = hierarchy(model,bodies,levels,places)
    for node in nodes.values():
        row = deepcopy(node.element)
        unique(row)
        if "ifc_aggregate_guid" in row:
            unique({"ifc_guid":row["ifc_aggregate_guid"]})
        row.update(id=name+"::"+row["id"],members=[name+"::"+k for k in row["members"]],
                   origin=list(transform(origin,axes,row["origin"])),
                   axes=[list(transform((0.,0.,0.),axes,d)) for d in row["axes"]])
        result.setdefault("assemblies",[]).append(row)


def compare_assemblies(old,new,tolerance):
    delta = {}
    for key in sorted(old.keys()|new.keys()):
        a,b = (deepcopy(groups[key].element) if key in groups else None for groups in (old,new))
        if a is not None and b is not None:
            if dist(a["origin"],b["origin"])<=tolerance:
                b["origin"] = a["origin"]
            if all(dist(x,y)<=1e-9 for x,y in zip(a["axes"],b["axes"])):
                b["axes"] = a["axes"]
            for field in ("ifc_guid","ifc_aggregate_guid"):
                if field not in a or field not in b:
                    a.pop(field,None)
                    b.pop(field,None)
        if a!=b:
            delta[key] = [a,b]
    return delta


def archive_assembly_quantities(model,nodes,changed,source):
    """An edited child can invalidate quantities on every ancestor."""
    for row in model.get("assemblies",[]):
        if "quantity_sets" not in row:
            continue
        affected = sorted(set(nodes[row["id"]].leaves).intersection(changed))
        if affected:
            model.setdefault("assembly_remeasure",[]).append(dict(id=row["id"],source=source,
                affected_elements=affected,source_quantity_sets=row.pop("quantity_sets")))
            model.setdefault("warnings",[]).append(f'{row["id"]}: remeasure assembly quantities')
