"""Native IFC single-value properties and physical quantities with explicit SI conversion."""
from collections import defaultdict
from copy import deepcopy

from ._exchange_geometry import number
from ._ifc43 import SCHEMA as IFC43, count
from ._step_reader import Entity, Ref
from ._step_write import _list, _real, _text

_RESERVED = {"Vouch_Body","Vouch_Measurements","Vouch_Trace","Vouch_Section","Vouch_Axis"}
_PROPERTIES = {
    "label":"IFCLABEL", "identifier":"IFCIDENTIFIER", "text":"IFCTEXT",
    "boolean":"IFCBOOLEAN", "integer":"IFCINTEGER", "real":"IFCREAL",
    "ratio":"IFCRATIOMEASURE", "length_m":"IFCLENGTHMEASURE",
    "positive_length_m":"IFCPOSITIVELENGTHMEASURE","area_m2":"IFCAREAMEASURE",
    "volume_m3":"IFCVOLUMEMEASURE","mass_kg":"IFCMASSMEASURE","count":"IFCCOUNTMEASURE",
}
_QUANTITIES = {
    "length_m":"IFCQUANTITYLENGTH","area_m2":"IFCQUANTITYAREA","volume_m3":"IFCQUANTITYVOLUME",
    "mass_kg":"IFCQUANTITYWEIGHT","count":"IFCQUANTITYCOUNT",
}
_TYPES = {name:key for table in (_PROPERTIES,_QUANTITIES) for key,name in table.items()}
_UNIT = {
    "length_m":(".LENGTHUNIT.",".METRE.",1),
    "positive_length_m":(".LENGTHUNIT.",".METRE.",1),
    "area_m2":(".AREAUNIT.",".SQUARE_METRE.",2),
    "volume_m3":(".VOLUMEUNIT.",".CUBIC_METRE.",3),
    "mass_kg":(".MASSUNIT.",".GRAM.",1),
}
_PREFIX = {None:1.,".MILLI.":1e-3,".CENTI.":1e-2,".DECI.":1e-1,".KILO.":1e3,
           ".MICRO.":1e-6,".NANO.":1e-9,".HECTO.":1e2,".DECA.":10.}


def _label(value):
    if not isinstance(value,str) or not value.strip() or len(value)>255:
        raise ValueError("Expected a property or quantity name of at most 255 characters")
    return value


def _encoded(field,quantity):
    if not isinstance(field,dict) or not {"type","value"}<=field.keys():
        raise ValueError("A property needs a type and a value")
    keys = {"type","value","description"} | ({"formula"} if quantity else set())
    kind,value = field["type"],field["value"]
    if set(field).difference(keys) or not isinstance(kind,str) or kind not in (_QUANTITIES if quantity else _PROPERTIES):
        raise ValueError("Unsupported property or quantity type")
    for key in ("description","formula"):
        if key in field and not isinstance(field[key],str):
            raise ValueError(f"Expected text for {key}")
    if len(field.get("formula",""))>255:
        raise ValueError("An IFC quantity formula must fit an IfcLabel")
    if kind in ("label","identifier","text"):
        if not isinstance(value,str) or (kind!="text" and len(value)>255):
            raise ValueError(f"Invalid {kind} value")
        return _text(value)
    if kind=="boolean":
        if not isinstance(value,bool):
            raise ValueError("Expected a Boolean property")
        return ".T." if value else ".F."
    if kind=="integer":
        if type(value) is not int or abs(value)>2**53-1:
            raise ValueError("Expected an exactly representable integer property")
        return str(value)
    value = number(value)
    if ((quantity or kind=="count") and value<0) or (kind=="positive_length_m" and value<=0):
        raise ValueError("Negative quantity or nonpositive length")
    return _real(value)


def _groups(element):
    seen = set()
    for category in ("property_sets","quantity_sets"):
        groups = element.get(category,{})
        if not isinstance(groups,dict) or len(groups)>256:
            raise ValueError("Expected a dictionary of up to 256 IFC groups")
        for name,fields in groups.items():
            if _label(name) in _RESERVED or name in seen:
                raise ValueError(f"Reserved or repeated IFC group {name}")
            seen.add(name)
            if not isinstance(fields,dict) or not 1<=len(fields)<=1024:
                raise ValueError(f"Expected named IFC fields in {name}")
            rows = [(_label(key),field,_encoded(field,category=="quantity_sets")) for key,field in fields.items()]
            yield category,name,rows


def validate_sets(element):
    for _ in _groups(element):
        pass


def archive_quantities(element,*,keep_replacement=False):
    if element.get("quantity_sets") and not keep_replacement:
        element["source_quantity_sets"] = element.pop("quantity_sets")
    if element.get("quantities"):
        element.setdefault("original_quantities",element["quantities"])
        element.pop("quantities")
    element["remeasure_required"] = True


def group_records(f,element,identity):
    """A type owns its sets directly. An occurrence uses a relationship."""
    for category,name,rows in _groups(element):
        refs = []
        for key,field,encoded in rows:
            if f.schema==IFC43 and field["type"]=="count":
                encoded = count(field["value"])
            desc = _text(field["description"]) if "description" in field else "$"
            if category=="property_sets":
                typed = _PROPERTIES[field["type"]]+"("+encoded+")"
                refs.append(f.add("IFCPROPERTYSINGLEVALUE",_text(key),desc,typed,"$"))
            else:
                formula = _text(field["formula"]) if "formula" in field else "$"
                refs.append(f.add(_QUANTITIES[field["type"]],_text(key),desc,"$",encoded,formula))
        uid = (identity,name)
        common = f.guid(category,uid),"$",_text(name),"$"
        if category=="property_sets":
            group = f.add("IFCPROPERTYSET",*common,_list(refs))
        else:
            group = f.add("IFCELEMENTQUANTITY",*common,"$",_list(refs))
        yield category,uid,group


def write_groups(f,body,product):
    for category,uid,group in group_records(f,body.element,body.id):
        f.add("IFCRELDEFINESBYPROPERTIES",f.guid(category+"-link",uid),"$","$","$",_list([product]),group)


def _scale(reader,kind,ref,depth=0):
    if kind not in _UNIT:
        if ref is not None:
            raise ValueError("Unexpected unit on a nondimensional value")
        return 1.
    tag,unit,exponent = _UNIT[kind]
    if ref is None:
        options = reader.project_units[tag]
        if len(options)!=1:
            raise ValueError(f"No unambiguous {tag} default")
        ref = options[0]
    if depth>=4:
        raise ValueError("Nested or cyclic quantity unit")
    item = reader.record(ref,"IFCSIUNIT","IFCCONVERSIONBASEDUNIT")
    if item[1]!=tag:
        raise ValueError(f"Incorrect IFC unit for {kind}")
    if item.name=="IFCSIUNIT":
        if item[3]!=unit or item[2] not in _PREFIX:
            raise ValueError("Unsupported SI measure unit")
        return (_PREFIX[item[2]]**exponent)*(.001 if kind=="mass_kg" else 1.)
    measure = reader.record(item[3],"IFCMEASUREWITHUNIT")
    expected = _PROPERTIES["length_m" if kind=="positive_length_m" else kind]
    if not isinstance(measure[0],Entity) or measure[0].name!=expected or len(measure[0].args)!=1:
        raise ValueError("Unverified property unit conversion")
    scale = number(measure[0][0])*_scale(reader,kind,measure[1],depth+1)
    if scale<=0:
        raise ValueError("Nonpositive property unit conversion")
    return number(scale)


def _field(reader,item,quantity):
    if quantity:
        kind = _TYPES.get(item.name)
        unit,value = item[2],item[3]
    else:
        if not isinstance(item[2],Entity) or len(item[2].args)!=1:
            raise ValueError("Missing typed property value")
        kind = _TYPES.get(item[2].name)
        unit,value = item[3],item[2][0]
    if not kind:
        raise ValueError("Unsupported property type")
    factor = _scale(reader,kind,unit)
    if kind=="boolean":
        if value not in (".T.",".F."):
            raise ValueError("Invalid IFC Boolean")
        value = value==".T."
    if kind in _UNIT:
        value = number(number(value)*factor)
    result = dict(type=kind,value=value)
    if item[1] is not None:
        result["description"] = item[1]
    if quantity and item[4] is not None:
        result["formula"] = item[4]
    _encoded(result,quantity)
    return result


def _assignments(reader,type_refs):
    for rel,e in reader.step.entities("IFCRELDEFINESBYPROPERTIES"):
        if not isinstance(e[5],Ref):
            reader.warnings.append(f"#{rel.id} multiple property definitions remain unresolved")
            continue
        if any(target in type_refs for target in e[4]):
            raise ValueError("IFC types must own their property sets directly")
        yield rel,e[4],e[5],False
    for ref in type_refs:
        group_refs = reader.record(ref)[5]
        if group_refs is not None:
            if not isinstance(group_refs,tuple) or not 1<=len(group_refs)<=512:
                raise ValueError("Expected one to 512 IFC type sets")
            for group_ref in group_refs:
                yield ref,(ref,),group_ref,True


def read_groups(reader,type_refs=()):
    """Keep raw source values and convert only understood quantities and property types."""
    raw,typed = defaultdict(dict),defaultdict(dict)
    expanded_fields = 0
    for rel,targets,group_ref,on_type in _assignments(reader,type_refs):
        group = reader.record(group_ref)
        if group.name not in ("IFCPROPERTYSET","IFCELEMENTQUANTITY"):
            reader.warnings.append(f"#{rel.id} unsupported property group {group.name}")
            continue
        quantity = group.name=="IFCELEMENTQUANTITY"
        category = "quantity_sets" if quantity else "property_sets"
        name = _label(group[2] or f"#{group_ref.id}")
        if on_type and name in _RESERVED:
            raise ValueError("An IFC type cannot own occurrence trace or measurement fields")
        refs = group[5 if quantity else 4]
        if not isinstance(refs,tuple) or not 1<=len(refs)<=1024:
            raise ValueError(f"Expected one to 1024 IFC fields in {name}")
        if not isinstance(targets,tuple) or not targets:
            raise ValueError(f"Missing targets for IFC group {name}")
        expanded_fields += len(refs)*len(targets)
        if expanded_fields > 500_000:
            raise ValueError("Too many assigned IFC properties or quantities")
        values,fields = {},{}
        for ref in refs:
            item = reader.record(ref)
            if (item.name not in _QUANTITIES.values() if quantity else item.name!="IFCPROPERTYSINGLEVALUE"):
                reader.warnings.append(f"#{ref.id} unsupported property or quantity {item.name}")
                continue
            label = _label(item[0])
            if label in values:
                raise ValueError(f"Duplicate IFC field {label} in {name}")
            value = item[3 if quantity else 2]
            if isinstance(value,Entity) and len(value.args)==1:
                value = value[0]
            if value is None or isinstance(value,(float,int,str)):
                values[label] = value
            if name in _RESERVED:
                continue
            try:
                fields[label] = _field(reader,item,quantity)
            except ValueError as error:
                reader.warnings.append(f"#{ref.id} {name}.{label} omitted from editable sets: {error}")
        for target in targets:
            reader.record(target)
            if name in raw[target]:
                raise ValueError(f"Duplicate property set {name} for #{target.id}")
            if len(typed[target].get(category,{}))>=256 and fields:
                raise ValueError(f"Too many IFC groups for #{target.id}")
            # Validation uses current names. Preserve original keys for source identity.
            if group_ref in reader.legacy_group_names:
                reader.source_group_names[target,name] = reader.legacy_group_names[group_ref]
            raw[target][name] = dict(values)
            if fields:
                typed[target].setdefault(category,{})[name] = deepcopy(fields)
    return raw,typed
