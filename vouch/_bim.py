"""Semantic validation shared by IFC, model comparisons and coordination."""
from ._exchange_geometry import number

DEFAULT_STOREY = "Local datum"


def _label(value,field):
    if not isinstance(value,str) or not value.strip() or len(value) > 255:
        raise ValueError(f"Expected a nonempty {field} of at most 255 characters")
    return value


def _fields(item,fields,kind):
    if not isinstance(item,dict) or set(item).difference(fields):
        raise ValueError(f"Invalid {kind} fields")


def storeys(model,bodies):
    """Storey elevations use project Z. Element origins stay in world coordinates."""
    for kind in ("site","building"):
        if kind in model:
            _fields(model[kind],("name","ifc_guid"),kind)
            _label(model[kind].get("name"),kind+" name")
    from ._ifc_facilities import building_bodies
    bodies = building_bodies(model,list(bodies))
    if (not bodies and (model.get("facilities") or model.get("alignments") or model.get("terrains"))
            and "storeys" not in model and "building" not in model):
        return {},{}
    levels = model.get("storeys",[{"id":DEFAULT_STOREY,"elevation_m":0.}])
    if not isinstance(levels,list) or not 1 <= len(levels) <= 4096:
        raise ValueError("Expected one or more storeys")
    by_id = {}
    for item in levels:
        _fields(item,("id","name","elevation_m","ifc_guid"),"storey")
        key = _label(item.get("id"),"storey ID")
        if key in by_id:
            raise ValueError("Duplicate storey ID")
        if "name" in item:
            _label(item["name"],"storey name")
        height = number(item.get("elevation_m"))
        if abs(height) > 1e8:
            raise ValueError("Storey elevation is outside the local model")
        by_id[key] = item
    fallback = next(iter(by_id)) if len(by_id) == 1 else None
    assignment,spaces = {},set()
    for body in bodies:
        level = body.element.get("storey",fallback)
        if not isinstance(level,str) or level not in by_id:
            raise ValueError(f"{body.id}: missing or unknown storey")
        assignment[body.id] = level
        if body.element["type"] == "space":
            spaces.add(body.id)
    for body in bodies:
        if "space" in body.element:
            space = body.element["space"]
            if (not isinstance(space,str) or space not in spaces or body.id in spaces
                    or assignment[body.id] != assignment[space]):
                raise ValueError(f"{body.id}: invalid space or storey assignment")
        for opening in body.voids:
            fill = opening.item.get("filling")
            if fill and assignment[fill] != assignment[body.id]:
                raise ValueError(f"{body.id}: filling belongs to another storey")
    return by_id,assignment


def classifications(bodies,types=None):
    """Keep references apart by publisher, system and edition."""
    groups = {}
    objects_and_types = [(b.id,b.element) for b in bodies]
    objects_and_types.extend((("type",guid),item) for guid,item in (types or {}).items())
    for identity,element in objects_and_types:
        entries = element.get("classifications",[])
        if not isinstance(entries,list) or len(entries)>64:
            raise ValueError("Expected a list of classification references")
        for item in entries:
            _fields(item,("system","code","title","source","edition"),"classification")
            for key,value in item.items():
                _label(value,"classification "+key)
            system = _label(item.get("system"),"classification system")
            code = _label(item.get("code"),"classification code")
            key = (system,item.get("source"),item.get("edition"),code)
            title,objects = groups.setdefault(key,(item.get("title"),{}))
            if title != item.get("title"):
                raise ValueError(f"Conflicting titles for {system} {code}")
            if identity in objects:
                raise ValueError(f"Repeated classification for {identity}")
            objects[identity] = None
    return groups


def connections(model,bodies):
    """A connection describes a documented link, not load capacity or contact."""
    records = model.get("connections",[])
    if not isinstance(records,list):
        raise ValueError("Expected a list of connections")
    products = {b.id for b in bodies if b.element["type"] != "space"}
    by_id = {}
    for item in records:
        _fields(item,("id","from","to","source","ifc_guid"),"connection")
        key = _label(item.get("id"),"connection ID")
        if key in by_id:
            raise ValueError("Duplicate connection ID")
        a,b = (_label(item.get(k),"connection endpoint") for k in ("from","to"))
        if a == b or a not in products or b not in products:
            raise ValueError(f"{key}: expected two distinct physical elements")
        if not isinstance(item.get("source"),str) or not item["source"].strip():
            raise ValueError(f"{key}: connection requires source evidence")
        by_id[key] = item
    return by_id
