"""Shared IFC4 element types and field-level occurrence overrides."""
from copy import deepcopy
import re

from ._bim import classifications
from ._exchange_geometry import solids
from ._ifc_properties import archive_quantities, group_records, validate_sets
from ._step_write import _list, _text

# Only the ten-field IFC4 element types in this table have a writer here.
_TYPES = {
    "IFCWALLTYPE":("wall gable","MOVABLE PARAPET PARTITIONING PLUMBINGWALL SHEAR SOLIDWALL STANDARD POLYGONAL ELEMENTEDWALL"),
    "IFCSLABTYPE":("slab floor roof","FLOOR ROOF LANDING BASESLAB"),
    "IFCCOLUMNTYPE":("column","COLUMN PILASTER"),
    "IFCBEAMTYPE":("beam","BEAM JOIST HOLLOWCORE LINTEL SPANDREL T_BEAM"),
    "IFCMEMBERTYPE":("member rafter brace purlin","BRACE CHORD COLLAR MEMBER MULLION PLATE POST PURLIN RAFTER STRINGER STRUT STUD"),
    "IFCPLATETYPE":("plate","CURTAIN_PANEL SHEET"),
    "IFCFASTENERTYPE":("weld glue mortar bond","WELD GLUE MORTAR"),
    "IFCFOOTINGTYPE":("footing","CAISSON_FOUNDATION FOOTING_BEAM PAD_FOOTING PILE_CAP STRIP_FOOTING"),
    "IFCCOVERINGTYPE":("cladding covering ceiling","CEILING FLOORING CLADDING ROOFING MOLDING SKIRTINGBOARD INSULATION MEMBRANE SLEEVING WRAPPING"),
    "IFCBUILDINGELEMENTPROXYTYPE":("proxy","COMPLEX ELEMENT PARTIAL PROVISIONFORVOID PROVISIONFORSPACE"),
    "IFCPIPESEGMENTTYPE":("pipe","CULVERT FLEXIBLESEGMENT RIGIDSEGMENT GUTTER SPOOL"),
    "IFCROOFTYPE":("roof","FLAT_ROOF SHED_ROOF GABLE_ROOF HIP_ROOF HIPPED_GABLE_ROOF GAMBREL_ROOF MANSARD_ROOF BARREL_ROOF RAINBOW_ROOF BUTTERFLY_ROOF PAVILION_ROOF DOME_ROOF FREEFORM"),
    "IFCRAILINGTYPE":("railing","HANDRAIL GUARDRAIL BALUSTRADE"),
    "IFCRAMPTYPE":("ramp","STRAIGHT_RUN_RAMP TWO_STRAIGHT_RUN_RAMP QUARTER_TURN_RAMP TWO_QUARTER_TURN_RAMP HALF_TURN_RAMP SPIRAL_RAMP"),
    "IFCSTAIRTYPE":("stair","STRAIGHT_RUN_STAIR TWO_STRAIGHT_RUN_STAIR QUARTER_WINDING_STAIR QUARTER_TURN_STAIR HALF_WINDING_STAIR HALF_TURN_STAIR TWO_QUARTER_WINDING_STAIR TWO_QUARTER_TURN_STAIR THREE_QUARTER_WINDING_STAIR THREE_QUARTER_TURN_STAIR SPIRAL_STAIR DOUBLE_RETURN_STAIR CURVED_RUN_STAIR TWO_CURVED_RUN_STAIR"),
}
_LABELS = {"name":2,"description":3,"applicable_occurrence":4,"tag":7,"element_type":8}
_EDITABLE = {"material","classifications","property_sets","quantity_sets",*_LABELS}
_SETS = ("property_sets","quantity_sets")
_GUID = re.compile(r"[0-3][0-9A-Za-z_$]{21}")


def type_guid(project_id,key):
    """Stable project-local identifier for a new type. Keep the key across revisions."""
    from ._ifc import _File
    if not all(isinstance(v,str) and v.strip() for v in (project_id,key)):
        raise ValueError("A project ID and stable type key are required")
    return _File(project_id).guid("element-type",key)[1:-1]


def material_state(model,element):
    definition = model.get("ifc_types",{}).get(element.get("ifc_type_guid"),{})
    if (element.get("material_from_type") or
            (element.get("material") is None and "material_layers" not in element and "material" in definition)):
        return definition["material"],"type"
    return element.get("material"),"element"


def _validate(guid,item):
    if (not isinstance(guid,str) or not _GUID.fullmatch(guid) or not isinstance(item,dict) or
            set(item).difference(_EDITABLE|{"ifc_class","predefined_type"})):
        raise ValueError("Expected a shared IFC type keyed by its GlobalId")
    cls,kind = item.get("ifc_class"),item.get("predefined_type")
    if not isinstance(cls,str) or cls not in _TYPES:
        raise ValueError("Unsupported IFC type class")
    if kind not in _TYPES[cls][1].split()+["USERDEFINED","NOTDEFINED"]:
        raise ValueError(f"Unsupported predefined type on {cls}")
    if kind=="USERDEFINED" and "element_type" not in item:
        raise ValueError("A user-defined IFC type needs an element_type label")
    for field in (*_LABELS,"material"):
        if field in item:
            value = item[field]
            if not isinstance(value,str) or not value.strip() or (field!="description" and len(value)>255):
                raise ValueError(f"Invalid shared IFC type field {field}")
    validate_sets(item)


def type_bindings(model,bodies):
    definitions = model.get("ifc_types",{})
    if not isinstance(definitions,dict):
        raise ValueError("Expected named IFC types")
    targets = {key:[] for key in definitions}
    for guid,item in definitions.items():
        _validate(guid,item)
    for body in bodies:
        e = body.element
        key = e.get("ifc_type_guid")
        if "material_from_type" in e and (e["material_from_type"] is not True or not key):
            raise ValueError("Inconsistent type material marker")
        if key is None:
            continue
        if not isinstance(key,str) or key not in definitions:
            raise ValueError(f"{body.id}: no matching IFC type")
        item = definitions[key]
        if e["type"] not in _TYPES[item["ifc_class"]][0].split():
            raise ValueError(f"{body.id}: incompatible IFC type assignment")
        specific = e["type"] in ("rafter","brace","purlin","ceiling","cladding","floor","weld","glue","mortar","bond")
        if specific or (e["type"]=="roof" and item["ifc_class"]=="IFCSLABTYPE"):
            if item["predefined_type"] not in ("USERDEFINED","NOTDEFINED",e["type"].upper()):
                raise ValueError(f"{body.id}: semantic role disagrees with the IFC type")
        if e.get("material_from_type") and (not item.get("material") or "material_layers" in e
                                          or e.get("material")!=item["material"]):
            raise ValueError(f"{body.id}: inherited material differs from its type")
        validate_sets(e)
        for category,other in (_SETS,_SETS[::-1]):
            for name,fields in e.get(category,{}).items():
                if name in item.get(other,{}):
                    raise ValueError(f"{body.id}: property and quantity groups share a name")
                defaults = item.get(category,{}).get(name,{})
                if any(fields[k]["type"]!=defaults[k]["type"] for k in defaults.keys()&fields.keys()):
                    raise ValueError(f"{body.id}: incompatible IFC type override in {name}")
        targets[key].append(body.id)
    if any(not ids for ids in targets.values()):
        raise ValueError("An IFC type has no assigned elements")
    return targets


def write_types(f,model,targets,products):
    refs = {}
    for guid,ids in targets.items():
        item = model["ifc_types"][guid]
        def label(name):
            return _text(item[name]) if name in item else "$"
        groups = [ref for _,_,ref in group_records(f,item,("type",guid))]
        ref = f.add(item["ifc_class"],f.guid("element-type",guid,guid),"$",label("name"),label("description"),
                    label("applicable_occurrence"),_list(groups) if groups else "$","$",label("tag"),
                    label("element_type"),"."+item["predefined_type"]+".")
        refs[("type",guid)] = ref
        f.add("IFCRELDEFINESBYTYPE",f.guid("type-link",guid),"$","$","$",_list(products[uid] for uid in ids),ref)
        if "material" in item:
            mat = f.distinct("IFCMATERIAL",_text(item["material"]),"$","$")
            f.add("IFCRELASSOCIATESMATERIAL",f.guid("type-material",guid),"$","$","$",_list([ref]),mat)
    return refs


def read_types(reader):
    """Resolve assigned types first so property sets remain separate from occurrence sets."""
    assignments,definitions = {},{}
    occupied,seen = set(),set()
    for relation,e in reader.step.entities("IFCRELDEFINESBYTYPE"):
        ref = e[5]
        item = reader.record(ref)
        if ref in seen or not isinstance(e[4],tuple) or not e[4]:
            raise ValueError("Missing or duplicate IFC type assignment")
        seen.add(ref)
        for target in e[4]:
            if target in occupied:
                raise ValueError(f"#{target.id} has more than one IFC type")
            occupied.add(target)
        if item.name not in _TYPES:
            reader.warnings.append(f"#{relation.id} unsupported type {item.name} remains unresolved")
            continue
        if len(item.args)!=10 or not isinstance(item[9],str) or not re.fullmatch(r"\.[A-Z_0-9]+\.",item[9]):
            raise ValueError("Invalid IFC type attributes")
        guid = reader._reserve_guid(item[0])
        data = dict(ifc_class=item.name,predefined_type=item[9][1:-1])
        data.update({key:item[i] for key,i in _LABELS.items() if item[i] is not None})
        if item[6] is not None:
            if not isinstance(item[6],tuple) or not item[6]:
                raise ValueError("Invalid IFC type representation maps")
            for link in item[6]:
                reader.record(link,"IFCREPRESENTATIONMAP")
            reader.warnings.append(f"#{ref.id} type map shapes will export as individual product bodies")
        materials = reader.materials[ref]
        if materials:
            if len(materials)!=1 or materials[0].name!="IFCMATERIAL":
                raise ValueError("Expected a single material for an IFC type")
            data["material"] = materials[0][0]
        if ref in reader.classes:
            data["classifications"] = reader.classes[ref]
        definitions[ref] = data
        for target in e[4]:
            product = reader.record(target)
            expected = item.name.removesuffix("TYPE")
            if product.name!=expected and not (expected=="IFCWALL" and product.name=="IFCWALLSTANDARDCASE"):
                raise ValueError(f"#{target.id} {product.name} cannot use {item.name}")
            assignments[target] = ref
    return assignments,definitions


def type_fields(model):
    """Return effective values with field provenance. No mutation of source defaults."""
    bodies = solids(model)
    targets = type_bindings(model,bodies)
    definitions = model.get("ifc_types",{})
    classifications(bodies,definitions)
    records = {}
    count = 0
    for body in bodies:
        e = body.element
        validate_sets(e)
        guid = e.get("ifc_type_guid")
        template = definitions.get(guid,{})
        value,source = material_state(model,e)
        result = dict(ifc_type_guid=guid,type_name=template.get("name"),material=value,
                      material_source=source if value is not None or "material_layers" in e else None,
                      classifications=[],remeasure_required=bool(e.get("remeasure_required")))
        for origin,fields in (("type",template),("element",e)):
            for key in _SETS:
                for name,group in fields.get(key,{}).items():
                    count += len(group)
                    if count>500_000:
                        raise ValueError("Too many resolved type fields")
                    target = result.setdefault(key,{}).setdefault(name,{})
                    for label,datum in group.items():
                        target[label] = dict(deepcopy(datum),origin=origin)
            for entry in fields.get("classifications",[]):
                result["classifications"].append(dict(entry,origin=origin))
        records[body.id] = result
    return dict(records=records,assignments=targets,review_required=True,issue_allowed=False)


def edit_type(model,guid,changes,source):
    """Revise a shared definition, preserving individual material and property overrides."""
    if not model.get("source_sha256") or "analysis" in model:
        raise ValueError("Use the project journal to edit generated models")
    if not isinstance(source,str) or not source.strip():
        raise ValueError("Provide a source for the shared correction")
    if not isinstance(changes,dict) or not changes or set(changes).difference(_EDITABLE):
        raise ValueError("Expected type labels, materials, classifications or property and quantity sets")
    targets = type_bindings(model,solids(model))
    if not isinstance(guid,str) or guid not in targets:
        raise ValueError("Unknown shared type")
    result = deepcopy(model)
    definition = result["ifc_types"][guid]
    before = deepcopy(definition)
    for key,value in changes.items():
        if value is None:
            definition.pop(key,None)
        else:
            definition[key] = deepcopy(value)
    if definition==before:
        raise ValueError("The shared type is unchanged")
    material_changed = definition.get("material")!=before.get("material")
    if material_changed and "quantity_sets" not in changes:
        definition.pop("quantity_sets",None)
    _validate(guid,definition)
    history = result.setdefault("corrections",[])
    correction = dict(correction=len(history)+1,source=source,ifc_type_guid=guid)
    remeasure = []
    for e in result["elements"]:
        if e.get("ifc_type_guid")!=guid:
            continue
        if material_changed and (e.get("material_from_type") or
                                 (e.get("material") is None and "material_layers" not in e)):
            e["material"] = definition.get("material")
            if "material" in definition:
                e["material_from_type"] = True
            else:
                e.pop("material_from_type",None)
            archive_quantities(e)
            remeasure.append(e["id"])
        e.setdefault("sources",[]).append(dict(correction))
        e["review_required"] = True
    bodies = solids(result)
    type_bindings(result,bodies)
    if result.get("assemblies"):
        from ._bim import storeys
        from ._ifc_assembly import archive_assembly_quantities,hierarchy
        nodes,_ = hierarchy(result,bodies,*storeys(result,bodies))
        archive_assembly_quantities(result,nodes,remeasure,source)
        classifications([*bodies,*nodes.values()],result["ifc_types"])
    else:
        classifications(bodies,result["ifc_types"])
    history.append(dict(correction,before=before,after=deepcopy(definition),
                        affected_elements=targets[guid],remeasure=remeasure))
    if remeasure:
        result.setdefault("warnings",[]).append(f"{guid}: remeasure {len(remeasure)} objects after material change")
    result["review_required"] = True
    return result
