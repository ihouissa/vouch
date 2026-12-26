"""Deterministic IFC4 STEP physical file export for measured extrusions.

No network, proprietary SDK, external resources or dynamic STEP snippets.
"""
from collections import defaultdict
from json import dumps
import re
from uuid import NAMESPACE_URL, UUID, uuid5

from ._bim import DEFAULT_STOREY, classifications, connections, storeys
from ._exchange_geometry import IDENTITY, number, solid, solids
from ._ifc_materials import write_materials
from ._ifc_properties import write_groups
from ._ifc_assembly import aggregate,hierarchy,write_assemblies
from ._ifc_types import type_bindings, write_types
from ._ifc43 import SCHEMA as IFC43, count
from ._ifc_facilities import civil_product,relative,write_facilities
from ._ifc_stays import write_stays
from ._ifc_bars import write_bar,write_path
from ._ifc_alignment import write_alignments
from ._ifc_terrain import write_terrains
from ._step_write import Records, _list, _real, _text

_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"


def compress_guid(value: UUID) -> str:
    return "".join(_ALPHABET[(value.int >> shift) & 63] for shift in range(126, -1, -6))


def _json(value):
    return dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class _File(Records):
    def __init__(self, project_id, schema="IFC4"):
        if schema not in ("IFC4",IFC43):
            raise ValueError("Unsupported physical IFC output schema")
        self.schema = schema
        self.scope = uuid5(NAMESPACE_URL, "urn:proven:project:" + project_id)
        super().__init__()
        self.used = set()

    def guid(self, scope, key, existing=None):
        value = existing if existing is not None else compress_guid(uuid5(self.scope, _json([scope, key])))
        if not isinstance(value,str) or not re.fullmatch(r"[0-3][0-9A-Za-z_$]{21}",value) or value in self.used:
            raise ValueError(f"Invalid or duplicate IFC GlobalId for {key}")
        self.used.add(value)
        return _text(value)

    def point(self, coordinates):
        return self.distinct("IFCCARTESIANPOINT", _list(map(_real, coordinates)))

    def direction(self, axis):
        return self.distinct("IFCDIRECTION", _list(map(_real, axis)))

    def axis(self, origin=(0, 0, 0), axes=IDENTITY):
        return self.distinct("IFCAXIS2PLACEMENT3D", self.point(origin),
                             self.direction(axes[2]), self.direction(axes[0]))

    def placement(self, parent="$", origin=(0, 0, 0), axes=IDENTITY):
        return self.add("IFCLOCALPLACEMENT", parent, self.axis(origin, axes))

    def aggregate(self, key, parent, children):
        if children:
            self.add("IFCRELAGGREGATES", self.guid("aggregate", key),
                     "$", "$", "$", parent, _list(children))

    def finish(self):
        # A fixed epoch marks a reproducible, unissued model. Approval and
        # release dates belong to the project revision, not the file writer.
        return "\n".join([
            "ISO-10303-21;", "HEADER;",
            "FILE_DESCRIPTION(('Vouch local exchange - unissued'),'2;1');",
            "FILE_NAME('model.ifc','1970-01-01T00:00:00',('Vouch'),('Vouch'),"
            "'Vouch','Vouch','UNISSUED');",
            f"FILE_SCHEMA(('{self.schema}'));", "ENDSEC;", "DATA;", *self.records,
            "ENDSEC;", "END-ISO-10303-21;", "",
        ]).encode("ascii")


_TYPES = {
    "slab": ("IFCSLAB", ".FLOOR."),
    "floor": ("IFCSLAB", ".FLOOR."),
    "column": ("IFCCOLUMN", ".COLUMN."),
    "beam": ("IFCBEAM", ".BEAM."),
    "rafter": ("IFCMEMBER", ".RAFTER."),
    "member": ("IFCMEMBER", ".MEMBER."),
    "purlin": ("IFCMEMBER", ".PURLIN."),
    "brace": ("IFCMEMBER", ".BRACE."),
    "roof": ("IFCSLAB", ".ROOF."),
    "wall": ("IFCWALL", ".NOTDEFINED."),
    "gable": ("IFCWALL", ".NOTDEFINED."),
    "cladding": ("IFCCOVERING", ".CLADDING."),
    "ceiling": ("IFCCOVERING", ".CEILING."),
    "footing": ("IFCFOOTING", ".NOTDEFINED."),
    "plate": ("IFCPLATE", ".NOTDEFINED."),
    "weld": ("IFCFASTENER", ".WELD."),
    "glue": ("IFCFASTENER", ".GLUE."),
    "mortar": ("IFCFASTENER", ".MORTAR."),
    "bond": ("IFCFASTENER", ".NOTDEFINED."),
    "pipe": ("IFCPIPESEGMENT", ".NOTDEFINED."),
    "door": ("IFCDOOR", "$", "$", ".DOOR.", "$", "$"),
    "window": ("IFCWINDOW", "$", "$", ".WINDOW.", "$", "$"),
    "ramp": ("IFCRAMP", ".NOTDEFINED."),
    "stair": ("IFCSTAIR", ".NOTDEFINED."),
    "railing": ("IFCRAILING", ".NOTDEFINED."),
}


def _profile_hole(body,opening):
    """Avoid mixed profile and solid booleans when interior rings suffice."""
    if opening.centre:
        return True
    x,y,u,v = opening.rect
    inside = min(x,y,body.size[0]-u,body.size[1]-v)>0.
    return inside and any(cut.centre for cut in body.voids)


def _shape(f, body, context):
    if body.shape=="swept_disk":
        return write_path(f,body,context)
    if body.shape=="section":
        from ._ifc_sections import write_shape
        return write_shape(f,body,context)
    dx, dy, dz = body.size
    bores = [opening for opening in body.voids if _profile_hole(body,opening)]
    if body.shape == "polygon" or bores:
        points = [f.point(p) for p in body.profile]
        curve = f.distinct("IFCPOLYLINE", _list(points + [points[0]]))
        if bores:
            holes = []
            for opening in bores:
                if not opening.centre:
                    x,y,u,v = opening.rect
                    ring = [f.point(p) for p in ((x,y),(x,v),(u,v),(u,y))]
                    holes.append(f.distinct("IFCPOLYLINE",_list(ring+[ring[0]])))
                elif opening.faceted:
                    ring = [f.point(p) for p in opening.polygon()]
                    holes.append(f.distinct("IFCPOLYLINE",_list(ring+[ring[0]])))
                else:
                    centre = f.distinct("IFCAXIS2PLACEMENT2D", f.point(opening.centre), "$")
                    holes.append(f.distinct("IFCCIRCLE",centre,_real(opening.size[0]/2)))
            profile = f.distinct("IFCARBITRARYPROFILEDEFWITHVOIDS",".AREA.","$",curve,_list(holes))
        else:
            profile = f.distinct("IFCARBITRARYCLOSEDPROFILEDEF", ".AREA.", "$", curve)
    else:
        # These profiles use the box centre. Asymmetric sections can have
        # a different centroid. The physical model uses the lower corner.
        offset = f.distinct("IFCAXIS2PLACEMENT2D", f.point((dx/2, dy/2)), "$")
        if body.shape == "circle":
            profile = f.distinct("IFCCIRCLEPROFILEDEF", ".AREA.", "$", offset, _real(dx/2))
        else:
            profile = f.distinct("IFCRECTANGLEPROFILEDEF", ".AREA.", "$", offset, _real(dx), _real(dy))
    swept = f.add("IFCEXTRUDEDAREASOLID", profile, f.axis(), f.direction(body.extrusion_axis), _real(dz))
    rep = f.add("IFCSHAPEREPRESENTATION", context, "'Body'", "'SweptSolid'", _list([swept]))
    return f.add("IFCPRODUCTDEFINITIONSHAPE", "$", "$", _list([rep]))


def _product(f, body, placement, shape,definition=None):
    tag = _text(body.id)
    kind = body.element["type"]
    header = (f.guid("element", body.id, body.element.get("ifc_guid")), "$", tag, "$",
              _text(kind), placement, shape)
    if f.schema==IFC43 and (special:=civil_product(body.element)):
        if definition:
            raise ValueError("Unsupported shared type on a civil product")
        name,*fields = special
        return f.add(name,*header,tag,*fields)
    if definition:
        # The type carries the predefined value in a typed IFC4 occurrence.
        return f.add(definition["ifc_class"].removesuffix("TYPE"),*header,tag,"$")
    if kind == "space":
        return f.add("IFCSPACE", *header, "$", ".ELEMENT.", ".NOTDEFINED.", "$")
    if kind == "bolt":
        diameter = _real(body.size[0]) if body.shape == "circle" else "$"
        return f.add("IFCMECHANICALFASTENER", *header, tag, diameter, _real(body.size[2]), ".BOLT.")
    if kind == "rebar":
        return write_bar(f,body,header,tag)
    entity, *fields = _TYPES.get(kind, ("IFCBUILDINGELEMENTPROXY", ".USERDEFINED."))
    return f.add(entity, *header, tag, *fields)


def _trace(f,e,product):
    props = {"ElementId": e["id"], "SemanticType": e["type"]}
    for name in ("sources", "confidence", "basis", "parent", "representation",
                 "quantities", "properties", "activities", "remeasure_required"):
        if name in e:
            props[name] = _json(e[name])
    refs = [f.add("IFCPROPERTYSINGLEVALUE", _text(name), "$", "IFCTEXT(" + _text(value) + ")", "$")
            for name, value in props.items()]
    pset = f.add("IFCPROPERTYSET", f.guid("trace", e["id"]), "$", "'Vouch_Trace'", "$", _list(refs))
    f.add("IFCRELDEFINESBYPROPERTIES", f.guid("trace-link", e["id"]), "$", "$", "$", _list([product]), pset)


def _properties(f, body, product):
    e = body.element
    _trace(f,e,product)
    # Quantities explicitly describe the actual body. Commercial measurement
    # rules and allowances stay separate in the trace record.
    swept = body.shape=="swept_disk"
    measures = [
        ("LENGTH", "ExtentX", body.size[0]), ("LENGTH", "ExtentY", body.size[1]),
        ("LENGTH", "ExtentZ" if swept else "ExtrusionDepth", body.size[2]), ("AREA", "ProfileArea", body.area),
        ("VOLUME", "BodyVolume", body.volume),
    ]
    if swept:
        measures.append(("LENGTH","CentrelineLength",body.length))
    quantities = [f.add("IFCQUANTITY"+kind, _text(name), "$", "$", _real(value), "$")
                  for kind, name, value in measures]
    qset = f.add("IFCELEMENTQUANTITY", f.guid("quantity", body.id), "$", "'Vouch_Body'",
                 "$", "'Swept disk in SI units'" if swept else "'Local profile extrusion in SI units'", _list(quantities))
    f.add("IFCRELDEFINESBYPROPERTIES", f.guid("quantity-link", body.id),
          "$", "$", "$", _list([product]), qset)
    units = {"m": "LENGTH", "m2": "AREA", "m3": "VOLUME", "kg": "WEIGHT", "each": "COUNT"}
    measured = {}
    for metric, value in sorted(e.get("quantities", {}).items()):
        suffix = metric.rpartition("_")[2]
        if suffix in units and 0 < len(metric) <= 255 and number(value) >= 0:
            encoded = count(value) if suffix=="each" and f.schema==IFC43 else _real(value)
            measured[metric] = f.add("IFCQUANTITY" + units[suffix], _text(metric), "$", "$", encoded, "$")
    if measured:
        values = f.add("IFCELEMENTQUANTITY", f.guid("measured", body.id), "$", "'Vouch_Measurements'",
                       "$", "'Model quantities by metric, independent of display envelope'", _list(measured.values()))
        f.add("IFCRELDEFINESBYPROPERTIES", f.guid("measured-link", body.id),
              "$", "$", "$", _list([product]), values)
    write_groups(f,body,product)
    return measured


def _void(f, body, opening, context, host_ref, host_placement):
    x,y,_,_ = opening.rect
    profile = [[u-x,v-y] for u,v in opening.polygon()] if opening.faceted else None
    cut = solid(dict(id=opening.id,type="opening",origin=(x,y,0.),
                     size=(*opening.size,body.size[2]),profile=profile,
                     cylinder=opening.centre is not None and not opening.faceted,
                     sources=opening.item.get("sources",[])))
    tag = _text(opening.id)
    placement = f.placement(host_placement,cut.origin)
    guid = f.guid("opening",opening.id,opening.item.get("ifc_guid"))
    if _profile_hole(body,opening):
        # The host already includes the hole. Use a Reference axis
        # so the viewer never has to subtract another coincident solid.
        a,b = opening.centre or (x+opening.size[0]/2,y+opening.size[1]/2)
        points = [f.point((a-x,b-y,z)) for z in (0.,body.size[2])]
        line = f.distinct("IFCPOLYLINE",_list(points))
        rep = f.add("IFCSHAPEREPRESENTATION",context,"'Reference'","'Curve3D'",_list([line]))
        shape = f.add("IFCPRODUCTDEFINITIONSHAPE","$","$",_list([rep]))
    else:
        shape = _shape(f,cut,context)
    ref = f.add("IFCOPENINGELEMENT",guid,"$",tag,"$","'opening'",placement,
                shape,tag,".OPENING.")
    f.add("IFCRELVOIDSELEMENT",f.guid("void",opening.id),"$","$","$",host_ref,ref)
    _properties(f,cut,ref)
    return ref


def _optional(label):
    return _text(label) if label is not None else "$"


def _spatial_tree(f, model, context, units, levels):
    project = f.add("IFCPROJECT", f.guid("spatial", "project", model.get("ifc_project_guid")), "$",
                    _text(model.get("project_id", "Local model")), "$", "$", "$", "$",
                    _list([context]), units)
    if not levels and not model.get("facilities") and not model.get("terrains") and "site" not in model:
        f.aggregate("project",project,write_alignments(f,model,{},context))
        return {},None,{},project
    site_placement = f.placement()
    site_info = model.get("site",{})
    site = f.add("IFCSITE", f.guid("spatial", "site", site_info.get("ifc_guid")), "$",
                 _text(site_info.get("name","Local site")), "$", "$",
                 site_placement, "$", "$", ".ELEMENT.", "$", "$", "$", "$", "$")
    write_terrains(f,model,context,site,site_placement)
    facilities,roots = write_facilities(f,model,site_placement)
    routes = write_alignments(f,model,facilities,context)
    if not levels:
        f.aggregate("project",project,[site,*routes])
        f.aggregate("site",site,roots)
        return {},None,facilities,project
    building_placement = f.placement(site_placement)
    info = model.get("building",{})
    building = f.add("IFCBUILDING", f.guid("spatial", "building", info.get("ifc_guid")), "$",
                     _text(info.get("name","Building")), "$", "$",
                     building_placement, "$", "$", ".ELEMENT.", "$", "$", "$")
    result = {}
    for uid,item in levels.items():
        elevation = item["elevation_m"]
        base = f.placement(building_placement,(0.,0.,elevation))
        key = "storey" if uid == DEFAULT_STOREY else ["storey",uid]
        ref = f.add("IFCBUILDINGSTOREY",f.guid("spatial",key,item.get("ifc_guid")),"$",_text(uid),"$","$",
                    base,"$",_optional(item.get("name")),".ELEMENT.",_real(elevation) if elevation else "0.")
        result[uid] = (ref,base,key)
    f.aggregate("project", project, [site,*routes])
    f.aggregate("site", site, [building,*roots])
    f.aggregate("building", building, [ref for ref,_,_ in result.values()])
    return result,building,facilities,project


def _classifications(f, bodies, by_id,definitions=None):
    systems = {}
    for (name,source,edition,code),(title,ids) in classifications(bodies,definitions).items():
        key = (name,source,edition)
        if key not in systems:
            systems[key] = f.add("IFCCLASSIFICATION",_optional(source),_optional(edition),"$",
                                 _text(name),"$","$","$")
        ref = f.add("IFCCLASSIFICATIONREFERENCE","$",_text(code),_optional(title),systems[key],"$","$")
        f.add("IFCRELASSOCIATESCLASSIFICATION",f.guid("classification",[key,code]),"$","$","$",
              _list(by_id[uid] for uid in ids),ref)


def _build_ifc(model,bodies,analysis=None,*,schema="IFC4",work_cost=None,installation=None,spatial=None):
    targets = type_bindings(model,bodies)
    definitions = model.get("ifc_types",{})
    f = _File(str(model.get("project_id", "Local model")),schema)
    context = f.add("IFCGEOMETRICREPRESENTATIONCONTEXT", "$", "'Model'", "3", "1.E-7", f.axis(), "$")
    unit_refs = [
        f.add("IFCSIUNIT", "*", ".LENGTHUNIT.", "$", ".METRE."),
        f.add("IFCSIUNIT", "*", ".AREAUNIT.", "$", ".SQUARE_METRE."),
        f.add("IFCSIUNIT", "*", ".VOLUMEUNIT.", "$", ".CUBIC_METRE."),
        f.add("IFCSIUNIT", "*", ".MASSUNIT.", ".KILO.", ".GRAM."),
        f.add("IFCSIUNIT", "*", ".PLANEANGLEUNIT.", "$", ".RADIAN."),
    ]
    if analysis is not None:
        from ._ifc_structural import add_portal, add_units
        structural_units = add_units(f,unit_refs)
    if spatial is not None:
        if any(v is not None for v in (analysis,work_cost,installation)) or schema!="IFC4":
            raise ValueError("Spatial frame transfer requires a separate IFC4 model")
        from ._ifc_spatial import spatial_units,write_spatial
        structural_units = spatial_units(f,unit_refs)
    if work_cost is not None:
        from ._ifc_work_cost import management_units,write_work_cost
        commercial_units = management_units(f,unit_refs,work_cost["bill"])
    if installation is not None:
        if work_cost is not None or analysis is not None or schema!="IFC4":
            raise ValueError("Installation review requires a separate physical IFC4 model")
        unit_refs.append(f.add("IFCSIUNIT","*",".TIMEUNIT.","$",".SECOND."))
    units = f.add("IFCUNITASSIGNMENT", _list(unit_refs))
    if "map_conversion" in model:
        from ._ifc_grid import write_map
        write_map(f,model["map_conversion"],context,unit_refs[0])
    levels,assignment = storeys(model,bodies)
    tree,building,facilities,project = _spatial_tree(f, model, context, units, levels)
    products, spaces, contents = defaultdict(list),defaultdict(list),defaultdict(list)
    civil = defaultdict(list)
    groups,owners = hierarchy(model,bodies,levels,assignment)
    group_refs,placement_refs = write_assemblies(f,groups,owners,levels,tree,products,contents)
    by_id,fills,measurements = {},[],{}
    for body in bodies:
        facility = body.element.get("facility")
        origin,axes = body.ifc_frame[:2] if body.shape=="swept_disk" else (body.origin,body.axes)
        if facility:
            _,base,owner = facilities[facility]
            placement = f.placement(base,*relative(owner,origin,axes))
        elif body.id in owners:
            parent = owners[body.id]
            placement = f.placement(placement_refs[parent],*relative(groups[parent].element,origin,axes))
        else:
            level = assignment[body.id]
            base = tree[level][1]
            x,y,z = origin
            placement = f.placement(base, (x,y,z-levels[level]["elevation_m"]), axes)
        shape = _shape(f, body, context)
        product = _product(f, body, placement, shape,definitions.get(body.element.get("ifc_type_guid")))
        by_id[body.id] = product
        if facility:
            civil[facility].append(product)
        elif body.id in owners:
            pass  # Only the root assembly has direct spatial containment.
        elif body.element["type"] == "space":
            spaces[level].append(product)
        elif "space" in body.element:
            contents[body.element["space"]].append(product)
        else:
            products[level].append(product)
        fields = _properties(f, body, product)
        if work_cost is not None:
            measurements[body.id] = fields
        for opening in body.voids:
            ref = _void(f,body,opening,context,product,placement)
            if fill := opening.item.get("filling"):
                fills.append((opening.id,ref,fill))
    aggregate(f,groups,group_refs,by_id)
    for uid,ref,fill in fills:
        f.add("IFCRELFILLSELEMENT",f.guid("fill",uid),"$","$","$",ref,by_id[fill])
    write_materials(f,bodies,by_id)
    write_stays(f,model,context,facilities,civil)
    for uid,refs in civil.items():
        f.add("IFCRELCONTAINEDINSPATIALSTRUCTURE",f.guid("containment",["facility",uid]),
              "$","$","$",_list(refs),facilities[uid][0])
    for uid,(storey,_,key) in tree.items():
        if products[uid]:
            f.add("IFCRELCONTAINEDINSPATIALSTRUCTURE", f.guid("containment",key),
                  "$", "$", "$", _list(products[uid]), storey)
        f.aggregate(key,storey,spaces[uid])
    for uid,refs in contents.items():
        f.add("IFCRELCONTAINEDINSPATIALSTRUCTURE",f.guid("containment",["space",uid]),
              "$","$","$",_list(refs),by_id[uid])
    type_refs = write_types(f,model,targets,by_id)
    _classifications(f,[*bodies,*groups.values()],by_id|type_refs|group_refs,definitions)
    for uid,item in connections(model,bodies).items():
        f.add("IFCRELCONNECTSELEMENTS",f.guid("connection",uid,item.get("ifc_guid")),"$",
              _text(uid),_text(item["source"]),"$",by_id[item["from"]],by_id[item["to"]])
    if analysis is not None:
        add_portal(f,context,building,structural_units,by_id,analysis)
    if spatial is not None:
        write_spatial(f,context,building,structural_units,by_id,spatial)
    if work_cost is not None:
        write_work_cost(f,project,commercial_units,by_id,measurements,work_cost)
    if installation is not None:
        from ._installation_ifc import write_installation
        write_installation(f,project,by_id,installation)
    return f.finish()


def ifc_bytes(model, bodies=None):
    if bodies is None:
        bodies = solids(model,allow_reference=True)
    modern = (model.get("ifc_source_schema")==IFC43 or model.get("facilities") or model.get("alignments")
              or model.get("terrains")
              or any(civil_product(b.element) for b in bodies))
    schema = IFC43 if modern else "IFC4"
    return _build_ifc(model,bodies,schema=schema)


def ifc4x3_bytes(model):
    """Write physical products or route layouts to IFC4X3_ADD2."""
    return _build_ifc(model,solids(model,allow_reference=True),schema=IFC43)
