"""Explicit local-to-grid conversion. No inferred origins or datum shifts."""
from copy import deepcopy
from dataclasses import dataclass
from math import dist, hypot, isclose

from ._exchange_geometry import IDENTITY, number, solids, vector
from ._step_write import _real, _text
from .civil_terrain import Frame

_FIELDS = {"crs","vertical_datum","source","units","origin_m","x_axis","scale"}


@dataclass(frozen=True)
class _Grid:
    frame: Frame
    origin: tuple
    axis: tuple
    scale: float

    @classmethod
    def read(cls,data):
        if not isinstance(data,dict) or set(data)!=_FIELDS:
            raise ValueError("Expected a complete map conversion with units, CRS, datum, source, origin_m, x_axis and scale")
        frame = Frame.read(data)
        if frame.crs=="LOCAL":
            raise ValueError("Supply the confirmed projected grid for the map conversion")
        origin = vector(data["origin_m"])
        frame.check([origin])
        axis = vector(data["x_axis"],2)
        length = hypot(*axis)
        if not isclose(length,1.,abs_tol=1e-10,rel_tol=0):
            raise ValueError("Supply a unit X direction as east and north components")
        scale = number(data["scale"])
        if scale<=0:
            raise ValueError("A grid scale must be positive")
        return cls(frame,origin,tuple(v/length for v in axis),scale)

    def to_grid(self,point):
        x,y,z = vector(point)
        c,s = self.axis
        result = vector([v+self.scale*u for v,u in zip(self.origin,(x*c-y*s,x*s+y*c,z))])
        self.frame.check([result])
        return result

    def to_local(self,point):
        grid = vector(point)
        self.frame.check([grid])
        x,y,z = ((u-v)/self.scale for u,v in zip(grid,self.origin))
        c,s = self.axis
        return vector([x*c+y*s,-x*s+y*c,z])


def map_point(mapping,point,*,inverse=False):
    """Return [east,north,height] in metres or invert to project XYZ."""
    frame = _Grid.read(mapping)
    return list(frame.to_local(point) if inverse else frame.to_grid(point))


def check_controls(mapping,controls,*,tolerance_m):
    """Check independent controls without fitting them or changing the supplied map."""
    grid = _Grid.read(mapping)
    tolerance = number(tolerance_m)
    if tolerance<0 or not isinstance(controls,list) or not 2<=len(controls)<=10000:
        raise ValueError("Expected at least two survey controls and a nonnegative tolerance")
    rows = {}
    positions = set()
    for item in controls:
        if not isinstance(item,dict) or set(item)!={"id","source","local_m","grid_m"}:
            raise ValueError("A survey control needs an ID, source, local_m and grid_m")
        key,source = item["id"],item["source"]
        if not isinstance(key,str) or not key.strip() or key in rows or not isinstance(source,str) or not source.strip():
            raise ValueError("Control IDs must be unique and every control needs a source")
        local = vector(item["local_m"])
        expected = vector(item["grid_m"])
        grid.frame.check([expected])
        positions.add(local[:2])
        mapped = grid.to_grid(local)
        rows[key] = dict(source=source,local_m=list(local),grid_m=list(expected),computed_m=list(mapped),
                         residual_m=dist(mapped,expected),offset_m=[a-b for a,b in zip(mapped,expected)])
    if len(positions)<2:
        raise ValueError("Use distinct horizontal control locations")
    maximum = max(row["residual_m"] for row in rows.values())
    return dict(controls=rows,max_residual_m=maximum,tolerance_m=tolerance,passed=maximum<=tolerance,
                review_required=True)


def georeference(model,survey):
    """Attach a declared conversion without changing local coordinates."""
    if not isinstance(survey,dict) or set(survey).difference(("map_conversion","controls","tolerance_m")):
        raise ValueError("Invalid survey fields")
    mapping = survey.get("map_conversion")
    grid = _Grid.read(mapping)
    for body in solids(model,allow_reference=True):
        for point in body.vertices():
            grid.to_grid(point)
    if model.get("alignments"):
        from ._alignment import alignments
        alignments(dict(model,map_conversion=mapping))
    if model.get("terrains"):
        from ._terrain_exchange import surfaces
        surfaces(dict(model,map_conversion=mapping))
    if "axis_members" in model or model.get("facilities"):
        from ._ifc_facilities import facilities
        from ._ifc_stays import axis_members
        for item in facilities(model).values():
            grid.to_grid(item["origin"])
        for line in axis_members(model).values():
            grid.to_grid(line["start_m"])
            grid.to_grid(line["end_m"])
    result = deepcopy(model)
    if "controls" in survey or "tolerance_m" in survey:
        report = check_controls(mapping,survey.get("controls"),tolerance_m=survey.get("tolerance_m"))
        if not report["passed"]:
            raise ValueError(f"Map control residual exceeds tolerance: {report['max_residual_m']:.9g} m")
        result["grid_controls"] = report
    else:
        result.pop("grid_controls",None)
        result.setdefault("warnings",[]).append("No independent grid controls supplied")
    if prior := model.get("map_conversion"):
        result.setdefault("prior_maps",[]).append(deepcopy(prior))
    result.update(map_conversion=deepcopy(mapping),review_required=True)
    return result


def federate_grid(models,reference,*,project_id="federation",shared_storeys=None):
    """Reduce explicit, compatible maps to rigid transforms in a chosen local frame."""
    from ._coordination import federate
    if not isinstance(models,dict) or reference not in models:
        raise ValueError("Choose a named reference model")
    grids = {name:_Grid.read(model.get("map_conversion")) for name,model in models.items()}
    anchor = grids[reference]
    transforms = {}
    for name,grid in grids.items():
        if (grid.frame.crs,grid.frame.vertical_datum) != (anchor.frame.crs,anchor.frame.vertical_datum):
            raise ValueError("Different grids or vertical datums require a documented conversion")
        if not isclose(grid.scale,anchor.scale,rel_tol=1e-12):
            raise ValueError("Different grid scales cannot use rigid federation")
        x,y = grid.axis
        u,v = anchor.axis
        c,s = x*u+y*v,y*u-x*v
        transforms[name] = dict(origin=list(anchor.to_local(grid.origin)),axes=[[c,s,0],[-s,c,0],[0,0,1]],
                                evidence=f"{grid.frame.source} relative to {anchor.frame.source}")
    combined = federate(models,transforms,project_id=project_id,shared_storeys=shared_storeys)
    combined["map_conversion"] = deepcopy(models[reference]["map_conversion"])
    combined["grid_reference"] = reference
    combined["warnings"].append("Confirm independent survey controls across all source models")
    return combined


def write_map(f,mapping,context,metre):
    grid = _Grid.read(mapping)
    nz = grid.frame.crs=="EPSG:2193"
    datum = "NZGD2000" if nz else "GDA2020"
    projection = "NZTM2000" if nz else "MGA2020"
    zone = "$" if nz else _text(grid.frame.crs[-2:])
    crs = f.add("IFCPROJECTEDCRS",_text(grid.frame.crs),_text(grid.frame.source),
                _text(datum),_text(grid.frame.vertical_datum),_text(projection),zone,metre)
    f.add("IFCMAPCONVERSION",context,crs,*map(_real,(*grid.origin,*grid.axis,grid.scale)))


def read_map(reader):
    if reader.step.schema=="IFC2X3":
        return _legacy_map(reader)
    rotations = list(reader.step.entities("IFCMAPCONVERSION","IFCMAPCONVERSIONSCALED","IFCRIGIDOPERATION"))
    if not rotations:
        return None
    if len(rotations)!=1:
        raise ValueError("Expected a single IFC map conversion")
    ref,item = rotations[0]
    if item.name=="IFCRIGIDOPERATION":
        raise ValueError("Geographic rigid operations require a separate survey conversion")
    scale = item[7]
    if item.name=="IFCMAPCONVERSIONSCALED":
        from ._ifc43 import SCHEMA
        if reader.step.schema!=SCHEMA or len(item.args)!=11:
            raise ValueError("Expected an IFC4.3 scaled map conversion")
        sx,sy,sz = map(number,item.args[8:])
        if sx<=0 or not sx==sy==sz:
            raise ValueError("Unequal or nonpositive map factors require a separate survey conversion")
        scale = number(scale)*sx
        reader.warnings.append(f"#{ref.id} folded the common IFC4.3 factor {sx} into the map scale.")
    elif len(item.args)!=8:
        raise ValueError("Invalid IFC map conversion field count")
    crs = reader.record(item[1],"IFCPROJECTEDCRS")
    if (item[0] not in reader.project[7] or crs[6] is None or item[5] is None or item[6] is None
            or item[7] is None):
        raise ValueError("The IFC map needs an explicit context, unit, orientation and scale")
    if reader.length_unit(crs[6]) != 1.:
        raise ValueError("Only metric IFC map coordinates in metres are supported")
    if reader.context(item[0]) != ((0.,0.,0.),IDENTITY):
        raise ValueError("Transformed world contexts require a separate map review")
    return _conversion(reader,crs[0],crs[1] or f"IFC #{ref.id} ({reader.digest})",crs[2],crs[3],crs[5],
                       item.args[2:5],item.args[5:7],scale)


def _conversion(reader,crs,source,datum,vertical,zone,origin,direction,scale):
    if not isinstance(crs,str):
        raise ValueError("Expected a named projected grid")
    if datum is not None and datum != ("NZGD2000" if crs=="EPSG:2193" else "GDA2020"):
        raise ValueError("Unexpected horizontal datum for IFC map")
    if zone and (crs=="EPSG:2193" or zone!=crs[-2:]):
        raise ValueError("IFC map zone conflicts with its declared grid")
    # IFC scale maps source length units to target units. Import converts
    # the source to metres, so remove that unit conversion exactly once.
    c,s = vector(direction,2)
    length = hypot(c,s)
    if not length:
        raise ValueError("Missing IFC map X direction")
    result = dict(crs=crs,vertical_datum=vertical,units="m",origin_m=list(origin),source=source,
                  x_axis=[c/length,s/length],scale=number(scale)/reader.factor)
    _Grid.read(result)
    return result


def _legacy_map(reader):
    """Use explicit project or single-site EPsets. Never infer a survey from lat/lon."""
    projected,conversion = "epset_projectedcrs","epset_mapconversion"
    groups = {}
    for ref,group in reader.step.entities("IFCPROPERTYSET"):
        key = group[2].lower() if isinstance(group[2],str) else ""
        if key in (projected,conversion):
            if key in groups:
                raise ValueError("Ambiguous IFC2X3 map property sets")
            groups[key] = ref
    if not groups:
        return None
    if set(groups)!={projected,conversion}:
        raise ValueError("Expected both projected grid and conversion property sets")
    refs = [rel for _,rel in reader.step.entities("IFCRELDEFINESBYPROPERTIES") if rel[5] in groups.values()]
    if (len(refs)!=2 or {r[5] for r in refs}!=set(groups.values()) or len(refs[0][4])!=1
            or refs[0][4]!=refs[1][4]):
        raise ValueError("Both IFC2X3 map property sets must refer to the same project or site")
    target, = refs[0][4]
    if target!=reader.project_ref:
        sites = [r for r,_ in reader.step.entities("IFCSITE")]
        if sites!=[target] or not any(rel[4]==reader.project_ref and target in rel[5]
                                  for _,rel in reader.step.entities("IFCRELAGGREGATES")):
            raise ValueError("IFC2X3 map must refer to the project or its only site")
    contexts = [r for r in reader.project[7] if reader.record(r).name=="IFCGEOMETRICREPRESENTATIONCONTEXT"
                and reader.record(r)[2]==3]
    if len(contexts)!=1 or reader.context(contexts[0])!=((0.,0.,0.),IDENTITY):
        raise ValueError("Expected one untransformed 3D IFC2X3 project context")
    fields = reader.named_sets.get(target,{}).get("property_sets",{})
    def entries(key,required,optional=()):
        group = reader.record(groups[key])
        values = fields.get(group[2],{})
        if (not set(required)<=values.keys() or values.keys()-set(required)-set(optional)
                or len(values)!=len(group[4])):
            raise ValueError(f"Missing or unsupported fields in {group[2]}")
        return values
    crs = entries(projected,("Name","VerticalDatum","MapUnit"),
                  ("Description","GeodeticDatum","MapProjection","MapZone"))
    if any(f["type"] not in ("label","identifier","text") for f in crs.values()):
        raise ValueError("IFC2X3 projected grid fields must be text")
    crs = {k:v["value"] for k,v in crs.items()}
    if crs["MapUnit"].upper() not in ("METRE","METER","M"):
        raise ValueError("Expected an IFC2X3 grid in metres")
    projection = "NZTM2000" if crs["Name"]=="EPSG:2193" else "MGA2020"
    if crs.get("MapProjection",projection)!=projection:
        raise ValueError("IFC2X3 projection conflicts with the declared grid")
    position = ("Eastings","Northings","OrthogonalHeight")
    orientation = ("XAxisAbscissa","XAxisOrdinate")
    attrs = entries(conversion,(*position,*orientation,"Scale"))
    for key,item in attrs.items():
        if item["type"]=="real":
            continue
        if key not in position or item["type"]!="length_m":
            raise ValueError(f"Unsupported IFC2X3 map field type for {key}")
        # Some authors write map metres as an unqualified length even
        # when project units are millimetres. Do not select a convention.
        prop, = (reader.record(r) for r in reader.record(groups[conversion])[4] if reader.record(r)[0]==key)
        if prop[3] is None and reader.factor!=1:
            raise ValueError("IFC2X3 map length needs an explicit unit when project units differ")
    origin = [attrs[k]["value"] for k in position]
    axis = [attrs[k]["value"] for k in orientation]
    source = crs.get("Description") or f"IFC2X3 #{groups[projected].id}/#{groups[conversion].id} ({reader.digest})"
    return _conversion(reader,crs["Name"],source,crs.get("GeodeticDatum"),crs["VerticalDatum"],crs.get("MapZone"),
                       origin,axis,attrs["Scale"]["value"])
