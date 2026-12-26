"""IFC4.3 bridges and roads. Coordinates in memory are project-local, in metres."""
from collections import defaultdict
from math import dist

from ._bim import _fields, _label
from ._exchange_geometry import IDENTITY, basis, dot, transform, vector
from ._ifc43 import SCHEMA
from ._step_write import _text

_KINDS = {
    "bridge":"ARCHED CABLE_STAYED CANTILEVER CULVERT FRAMEWORK GIRDER SUSPENSION TRUSS",
    "bridge_part":"ABUTMENT DECK DECK_SEGMENT FOUNDATION PIER PIER_SEGMENT PYLON SUBSTRUCTURE SUPERSTRUCTURE SURFACESTRUCTURE",
    "road":"",
    "road_part":("BICYCLECROSSING BUS_STOP CARRIAGEWAY CENTRALISLAND CENTRALRESERVE HARDSHOULDER INTERSECTION LAYBY "
                 "PARKINGBAY PASSINGBAY PEDESTRIAN_CROSSING RAILWAYCROSSING REFUGEISLAND ROADSEGMENT ROADSIDE "
                 "ROADSIDEPART ROADWAYPLATEAU ROUNDABOUT SHOULDER SIDEWALK SOFTSHOULDER TOLLPLAZA TRAFFICISLAND TRAFFICLANE"),
}
_CLASS = {"IFC"+k.upper().replace("_",""):k for k in _KINDS}
_USE = ("LATERAL","LONGITUDINAL","REGION","VERTICAL","NOTDEFINED")
_COMPOSITION = ("ELEMENT","PARTIAL","COMPLEX")
_FIELDS = {"id","kind","ifc_guid","name","description","object_type","predefined_type","composition_type","origin","axes"}
_ZERO = (0.,0.,0.)


def _enum(value,choices,label):
    if value not in choices:
        raise ValueError(f"Unsupported IFC4.3 {label} {value}")
    return value


def _normal(item):
    if not isinstance(item,dict):
        raise ValueError("Expected an IFC facility record")
    kind = _enum(item.get("kind"),tuple(_KINDS),"facility")
    part = kind.endswith("_part")
    _fields(item,_FIELDS|({"parent","usage_type"} if part else set()),"facility")
    for key in ("id","name","object_type","parent"):
        if key in item or key=="id" or (key=="parent" and part):
            _label(item.get(key),"facility "+key)
    if "description" in item and not isinstance(item["description"],str):
        raise ValueError("Expected text for a facility description")
    if "composition_type" in item:
        _enum(item["composition_type"],_COMPOSITION,"facility composition")
    if "predefined_type" in item:
        value = _enum(item["predefined_type"],_KINDS[kind].split()+["USERDEFINED","NOTDEFINED"],kind+" predefined type")
        if value=="USERDEFINED" and "object_type" not in item:
            raise ValueError("A user-defined facility requires an object_type")
    if part:
        _enum(item.get("usage_type"),_USE,"facility usage")
    origin = vector(item.get("origin",_ZERO))
    if max(map(abs,origin))>1e8:
        raise ValueError("Facility origin outside the local model")
    return dict(item,origin=list(origin),axes=list(map(list,basis(item.get("axes",IDENTITY)))))


def facilities(model):
    """Validate one site with independent, acyclic bridge or road trees."""
    items = model.get("facilities",[])
    if not isinstance(items,list) or len(items)>4096:
        raise ValueError("Expected a list of up to 4096 facilities and parts")
    by_id = {}
    for item in items:
        entry = _normal(item)
        if entry["id"] in by_id:
            raise ValueError("Duplicate IFC facility ID")
        by_id[entry["id"]] = entry
    ordered = {}
    def add(key,path):
        if key in path or len(path)>=48:
            raise ValueError("Cyclic or excessive facility part nesting")
        if key in ordered:
            return
        item = by_id[key]
        if "parent" in item:
            parent = item["parent"]
            if parent not in by_id or by_id[parent]["kind"] not in (item["kind"],item["kind"].removesuffix("_part")):
                raise ValueError(f"{key} has an unknown or incompatible facility parent")
            add(parent,path+(key,))
        ordered[key] = item
    for key in by_id:
        add(key,())
    return ordered


def building_bodies(model,bodies):
    """Keep building storeys separate from civil facility assignments."""
    from ._ifc_stays import axis_members
    from ._alignment import alignments
    parts = facilities(model)
    axis_members(model,parts)
    alignments(model,parts)
    seen = {b.id for b in bodies}
    if seen & parts.keys():
        raise ValueError("A product and facility share an ID")
    attached = {}
    for b in bodies:
        item = b.element
        if "facility" not in item:
            continue
        ref = item["facility"]
        if not isinstance(ref,str) or ref not in parts:
            raise ValueError(f"{b.id}: unknown IFC facility")
        if "storey" in item or "space" in item or item["type"]=="space":
            raise ValueError("Facility products cannot use building storeys or spaces")
        attached[b.id] = ref
    for b in bodies:
        for opening in b.voids:
            if fill:=opening.item.get("filling"):
                if attached.get(b.id)!=attached.get(fill):
                    raise ValueError("An opening and its fill must be in the same facility")
    return [b for b in bodies if b.id not in attached]


def relative(owner,origin,axes):
    """Project world coordinates into a parent facility's placement."""
    base = owner["axes"]
    def project(v):
        return tuple(dot(v,d) for d in base)
    return project(tuple(x-y for x,y in zip(origin,owner["origin"]))),tuple(map(project,axes))


def _optional(value):
    return "$" if value is None else _text(value)


def _token(item,key):
    return "."+item[key]+"." if key in item else "$"


def write_facilities(f,model,site_placement):
    tree,roots,children = {},[],defaultdict(list)
    for key,item in facilities(model).items():
        if f.schema!=SCHEMA:
            raise ValueError("Civil facilities require IFC4.3 ADD2")
        origin,axes = item["origin"],item["axes"]
        base = site_placement
        parent = item.get("parent")
        if parent:
            _,base,owner = tree[parent]
            origin,axes = relative(owner,origin,axes)
        placement = f.placement(base,origin,axes)
        name = "IFC"+item["kind"].upper().replace("_","")
        extra = [_token(item,"usage_type")] if parent else []
        ref = f.add(name,f.guid("facility",key,item.get("ifc_guid")),"$",_text(key),
                    _optional(item.get("description")),_optional(item.get("object_type")),
                    placement,"$",_optional(item.get("name")),_token(item,"composition_type"),
                    *extra,_token(item,"predefined_type"))
        tree[key] = ref,placement,item
        if parent:
            children[parent].append(ref)
        else:
            roots.append(ref)
    for key,refs in children.items():
        f.aggregate(["facility",key],tree[key][0],refs)
    return tree,roots


def _string(value):
    if not isinstance(value,str) or len(value)<3 or value[0]!="." or value[-1]!=".":
        raise ValueError("Invalid IFC4.3 facility enumeration")
    return value[1:-1]


def read_facilities(reader):
    items = dict(reader.step.entities(*_CLASS))
    if not items:
        return {}
    if reader.step.schema!=SCHEMA:
        raise ValueError("Bridge and road facilities require IFC4.3 ADD2")
    parents = {}
    for _,rel in reader.step.entities("IFCRELAGGREGATES"):
        for ref in rel[5]:
            if ref not in items:
                continue
            if ref in parents:
                raise ValueError("A facility has more than one aggregation parent")
            parents[ref] = rel[4]
    contexts = [r for r in reader.project[7] if reader.record(r).name=="IFCGEOMETRICREPRESENTATIONCONTEXT"
                and reader.record(r)[2]==3]
    if len(contexts)!=1:
        raise ValueError("Facility exchange needs one 3D model context")
    context = reader.context(contexts[0])
    names = {ref:e[2] or e[0] for ref,e in items.items()}
    result = []
    for ref,e in items.items():
        kind = _CLASS[e.name]
        part = kind.endswith("_part")
        if len(e.args)!=(11 if part else 10) or e[6] is not None:
            raise ValueError("Expected a nongeometric IFC4.3 facility spatial record")
        item = dict(id=names[ref],kind=kind,ifc_guid=reader._reserve_guid(e[0]))
        if part:
            if parents.get(ref) not in names:
                raise ValueError("A facility part requires a parent")
            item.update(parent=names[parents[ref]],usage_type=_string(e[9]))
        elif (ref not in parents or reader.record(parents[ref]).name!="IFCSITE"
              or reader.parents.get(parents[ref])!=reader.project_ref):
            raise ValueError("A facility needs a site in this project")
        for field,value in (("description",e[3]),("object_type",e[4]),("name",e[7])):
            if value is not None:
                item[field] = value
        for field,value in (("composition_type",e[8]),("predefined_type",e.args[-1])):
            if value is not None:
                item[field] = _string(value)
        p,v = reader.placement(e[5]) if e[5] is not None else (_ZERO,IDENTITY)
        item["origin"] = list(transform(*context,p))
        item["axes"] = [list(transform(_ZERO,context[1],axis)) for axis in v]
        result.append(item)
    reader.spatial["facilities"] = list(facilities(dict(facilities=result)).values())
    return names


def merge_facilities(result,model,name,origin,axes,unique):
    for item in facilities(model).values():
        unique(item)
        key = name+"::"+item["id"]
        entry = dict(item,id=key,origin=list(transform(origin,axes,item["origin"])),
                     axes=[list(transform(_ZERO,axes,v)) for v in item["axes"]])
        if "parent" in entry:
            entry["parent"] = name+"::"+entry["parent"]
        result.setdefault("facilities",[]).append(entry)


def compare_facilities(before,after,tolerance):
    """Suppress placement decomposition roundoff. Keep semantic field changes."""
    old,new = facilities(before),facilities(after)
    for key in old.keys() & new.keys():
        a,b = old[key],new[key]
        if dist(a["origin"],b["origin"])<=tolerance:
            b["origin"] = a["origin"]
        if all(dist(u,v)<=1e-9 for u,v in zip(a["axes"],b["axes"])):
            b["axes"] = a["axes"]
    return old,new


# These entries have standard physical product classes. A bridge part is
# spatial, never a substitute for a bearing or a concrete deck product.
_FIXED = {
    "deck":("IFCSLAB",".NOTDEFINED."),
    "pier":("IFCCOLUMN",".PIERSTEM."),
    "pylon":("IFCCOLUMN",".COLUMN."),
    "abutment":("IFCBUILTELEMENT",),
    "built_element":("IFCBUILTELEMENT",),
    "stay_cable":("IFCMEMBER",".STAY_CABLE."),
    "approach_slab":("IFCSLAB",".APPROACH_SLAB."),
    "sidewalk":("IFCSLAB",".SIDEWALK."),
    "wearing":("IFCSLAB",".WEARING."),
    "paving":("IFCSLAB",".PAVING."),
}
_SPECIAL = {
    "bearing":("IFCBEARING","CYLINDRICAL DISK ELASTOMERIC GUIDE POT ROCKER ROLLER SPHERICAL"),
    "course":("IFCCOURSE","ARMOUR BALLASTBED CORE FILTER PAVEMENT PROTECTION USERDEFINED"),
    "pavement":("IFCPAVEMENT","FLEXIBLE RIGID"),
    "pile":("IFCPILE","BORED COHESION DRIVEN FRICTION JETGROUTING SUPPORT"),
    "earthworks_fill":("IFCEARTHWORKSFILL","BACKFILL COUNTERWEIGHT EMBANKMENT SLOPEFILL SUBGRADE SUBGRADEBED TRANSITIONSECTION"),
}
_CONSTRUCTION = ("CAST_IN_PLACE","COMPOSITE","PRECAST_CONCRETE","PREFAB_STEEL","NOTDEFINED")
CLASSES = {entity:kind for kind,(entity,_) in _SPECIAL.items()}|{"IFCBUILTELEMENT":"built_element"}


def civil_product(item):
    kind = item["type"]
    if "ifc_construction_type" in item and kind!="pile":
        raise ValueError("Construction type requires an IFC pile")
    if kind not in _SPECIAL:
        if "ifc_predefined_type" in item:
            raise ValueError("Unexpected civil predefined type")
        return _FIXED.get(kind)
    entity,values = _SPECIAL[kind]
    value = _enum(item.get("ifc_predefined_type","NOTDEFINED"),values.split()+["NOTDEFINED"],kind+" predefined type")
    fields = [entity,"."+value+"."]
    if kind=="pile":
        if "ifc_construction_type" in item:
            _enum(item["ifc_construction_type"],_CONSTRUCTION,"pile construction")
        fields.append(_token(item,"ifc_construction_type"))
    return tuple(fields)


def read_civil_product(reader,e,trace):
    """Retain an explicit 4.3 class. Never infer a civil grade from geometry."""
    if reader.step.schema!=SCHEMA:
        if e.name in CLASSES and e.name!="IFCPILE":
            raise ValueError(f"{e.name} requires IFC4.3 ADD2")
        return None
    attrs = {}
    traced = trace.get("SemanticType") if trace else None
    key = CLASSES.get(e.name)
    if key in _SPECIAL:
        if len(e.args)!=(10 if key=="pile" else 9):
            raise ValueError(f"Unexpected {e.name} attribute count")
        if e[8] not in (None,".NOTDEFINED."):
            attrs["ifc_predefined_type"] = _string(e[8])
        if key=="pile" and e[9] is not None:
            attrs["ifc_construction_type"] = _string(e[9])
        civil_product(dict(type=key,**attrs))
    elif traced in _FIXED:
        if (e.name,*e.args[8:])!=_FIXED[traced]:
            raise ValueError("Civil product class conflicts with the declared identity")
        key = traced
    elif not trace:
        for name,record in _FIXED.items():
            if name not in ("deck","pylon","abutment") and (e.name,*e.args[8:])==record:
                key = name
                break
    if trace and (key or traced in _SPECIAL) and key!=traced:
        raise ValueError("Civil product conflicts with its trace")
    return (key,attrs) if key else None
