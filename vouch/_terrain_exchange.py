"""Physical, open terrain surfaces in project metres.

The civil terrain model checks the supplied triangles without triangulating
them again. Labels and native edge constraints remain attached to the points.
"""
from copy import deepcopy
from math import dist

from ._bim import _fields,_label
from ._exchange_geometry import IDENTITY,transform
from ._ifc_grid import _Grid
from ._ifc_properties import validate_sets
from .civil_geometry import cross,label
from .civil_terrain import Frame,Terrain

_FIELDS = ("id","source","points","faces","vertical_uncertainty_m","breaklines","point_tags",
           "object_type","description","tag","property_sets","quantity_sets","ifc_guid","ifc_source")
_SURVEY = ("points","faces","vertical_uncertainty_m","breaklines")
VOUCH_GROUPS = ("Vouch_Terrain","Vouch_Surface")


def constraints(terrain):
    if not terrain.breaklines:
        return []
    return [{k:item[k] for k in ("id","indices","source")} for item in terrain.breaklines["lines"]]


def edge(a,b):
    return (a,b) if a<b else (b,a)


def face_flags(faces,lines):
    """Use edge 1 = v1 to v2, edge 2 = v2 to v3, edge 3 = v3 to v1."""
    marked = {edge(a,b) for item in lines for a,b in zip(item["indices"],item["indices"][1:])}
    return [sum(1<<i for i in range(3) if edge(face[i],face[(i+1)%3]) in marked) for face in faces]


class Surface:
    shape = "terrain"
    axes = IDENTITY

    def __init__(self,item,grid=None):
        _fields(item,_FIELDS,"terrain")
        self.id = _label(item.get("id"),"terrain ID")
        src = label(item.get("source"),"terrain source")
        for k in ("tag","object_type"):
            if k in item:
                _label(item[k],"terrain "+k)
        if "description" in item and not isinstance(item["description"],str):
            raise ValueError("Expected a terrain description")
        if not {"points","faces"}<=item.keys():
            raise ValueError("Supply measured terrain points and indexed faces")
        validate_sets(item)
        if any(k in item.get(category,{}) for k in VOUCH_GROUPS for category in ("property_sets","quantity_sets")):
            raise ValueError("Terrain measurements are reserved")
        data = {k:item[k] for k in _SURVEY if k in item}
        self.tin = Terrain(data,Frame("LOCAL","LOCAL",src))
        if self.tin.duplicates or any(tuple(a)!=tuple(b) for a,b in zip(item["faces"],self.tin.faces,strict=True)):
            raise ValueError("Use unique terrain vertices and counterclockwise triangles")
        if grid:
            for p in self.tin.points:
                grid.to_grid(p)
        if "point_tags" in item:
            tags = item["point_tags"]
            if (not isinstance(tags,list) or len(tags)!=len(self.tin.points)
                    or any(not isinstance(t,str) or len(t)>255 for t in tags)):
                raise ValueError("Use one IFC point tag per terrain vertex")
        if "breaklines" in item:
            lines = constraints(self.tin)
            if item["breaklines"]!=lines:
                raise ValueError("Use explicit, complete terrain breakline indices")
        self.item = dict(item,**self.tin.mesh())
        self.face_count = len(self.tin.faces)
        self.element = dict(id=self.id,type="terrain")
        self.origin = self.tin.points[0]

    def faces(self):
        return self.tin.faces

    def vertices(self,local=False):
        if not local:
            return self.tin.points
        return [tuple(x-y for x,y in zip(p,self.origin)) for p in self.tin.points]

    def check_plan(self,points,format_name):
        # Different heights can leave three separate 3D points after a
        # format has collapsed their horizontal projection to a line.
        if (len({p[:2] for p in points})!=len(points)
                or any(cross(points[i],points[j],points[k])<=0 for i,j,k in self.faces())):
            raise ValueError(f"{self.id}: {format_name} loses terrain plan precision. Use IFC or a smaller extent.")


def surfaces(model):
    if not isinstance(model,dict):
        raise ValueError("Expected a terrain model")
    items = model.get("terrains",[])
    if not isinstance(items,list) or len(items)>128:
        raise ValueError("Expected up to 128 terrain surfaces")
    if not items:
        return {}
    grid = _Grid.read(model["map_conversion"]) if "map_conversion" in model else None
    ids = set()
    for k in ("elements","facilities","axis_members","alignments"):
        rows = model.get(k,[])
        if not isinstance(rows,(list,tuple)):
            raise ValueError("Expected a list of "+k)
        for row in rows:
            if not isinstance(row,dict) or not isinstance(row.get("id"),str):
                raise ValueError("Missing product identity in "+k)
            ids.add(row["id"])
            if k=="elements":
                ids.update(o["id"] for o in row.get("openings",[]))
    result = {}
    for item in items:
        surface = Surface(item,grid)
        if surface.id in ids or surface.id in result:
            raise ValueError("Duplicate terrain or product identity")
        result[surface.id] = surface
    return result


def terrain_survey(model,terrain_id,*,grid=False):
    """Return a checked civil study with a supplied TIN in local or grid coordinates."""
    if not isinstance(model,dict) or model.get("issues"):
        raise ValueError("Resolve the terrain model before returning survey coordinates")
    data = surfaces(model)
    if not isinstance(terrain_id,str) or terrain_id not in data:
        raise ValueError("Select one terrain ID")
    item = data[terrain_id].item
    survey = {k:deepcopy(item[k]) for k in _SURVEY if k in item}
    frame = Frame("LOCAL","LOCAL",item["source"])
    if grid:
        mapping = _Grid.read(model.get("map_conversion"))
        frame = Frame(mapping.frame.crs,mapping.frame.vertical_datum,item["source"])
        survey["points"] = [list(mapping.to_grid(p)) for p in survey["points"]]
        if "vertical_uncertainty_m" in survey:
            survey["vertical_uncertainty_m"] *= mapping.scale
        Terrain(survey,frame)
    return dict(id=terrain_id,source=frame.source,crs=frame.crs,
                vertical_datum=frame.vertical_datum,units="m",survey=survey)


def merge_surfaces(result,model,name,origin,axes,unique):
    items = surfaces(model)
    if items and dist(axes[2],IDENTITY[2])>1e-9:
        raise ValueError("Keep the vertical axis of terrain surfaces during federation")
    for key,surface in items.items():
        entry = deepcopy(surface.item)
        entry["id"] = name+"::"+key
        unique(entry)
        entry["points"] = [list(transform(origin,axes,p)) for p in entry["points"]]
        result.setdefault("terrains",[]).append(entry)


def compare_surfaces(before,after,tolerance):
    def values(model):
        result = {}
        for key,surface in surfaces(model).items():
            item = dict(surface.item)
            item.pop("ifc_source",None)
            result[key] = item
        return result
    old,new = values(before),values(after)
    for k in old.keys() & new.keys():
        a,b = old[k]["points"],new[k]["points"]
        if len(a)==len(b) and all(dist(p,q)<=tolerance for p,q in zip(a,b)):
            new[k]["points"] = a
    return old,new
