"""Single and parallel layered IFC materials. Volumes describe geometry only."""
from collections import defaultdict
from copy import deepcopy
from math import fsum, isclose

from ._exchange_geometry import dot, number, solids
from ._step_write import _list, _real, _text

_SENSE = {".POSITIVE.":1,".NEGATIVE.":-1}
_AXES = (".AXIS1.",".AXIS2.",".AXIS3.")
_VENTILATED = {".F.":False,".T.":True,".U.":"unknown"}


def _label(value):
    if not isinstance(value,str) or not value.strip() or len(value)>255:
        raise ValueError("Material must be a label of at most 255 characters")
    return value


def _optional(value):
    return _text(value) if value is not None else "$"


def _description(item):
    if "description" in item and not isinstance(item["description"],str):
        raise ValueError("Expected a material description")


def layer_axis(body):
    """Require an explicit thickness direction and a complete, uniform stack."""
    e = body.element
    if e.get("material") is not None:
        _label(e["material"])
    if "material_layers" not in e:
        return None
    data = e["material_layers"]
    if (not isinstance(data,dict) or set(data).difference(("axis","layers","description"))
            or data.get("axis") not in ("x","y","z") or not isinstance(data.get("layers"),list)
            or not 1<=len(data["layers"])<=64):
        raise ValueError("Expected an axis and 1 to 64 material layers")
    _description(data)
    axis = "xyz".index(data["axis"])
    if e["type"]=="space" or body.shape in ("circle","section","swept_disk"):
        raise ValueError("This body does not support parallel material layers")
    if axis!=2 and (body.shape!="rectangle" or body.voids or e["type"] in ("slab","floor","roof","plate")):
        raise ValueError("Expected material layers across local Z for this body")
    depths = []
    for layer in data["layers"]:
        if (not isinstance(layer,dict) or not {"material","thickness_m"}<=layer.keys()
                or set(layer).difference(("material","thickness_m","name","description",
                                          "category","priority","ventilated"))):
            raise ValueError("Each layer needs a material field and a thickness")
        if layer["material"] is not None:
            _label(layer["material"])
        for field in ("name","category"):
            if field in layer:
                _label(layer[field])
        _description(layer)
        if "priority" in layer and (type(layer["priority"]) is not int or not 0<=layer["priority"]<=100):
            raise ValueError("Expected an integer layer priority from 0 to 100")
        if ("ventilated" in layer and not isinstance(layer["ventilated"],bool)
                and layer["ventilated"]!="unknown"):
            raise ValueError("Expected an explicit layer ventilation flag")
        depths.append(number(layer["thickness_m"]))
    if min(depths)<=0 or not isclose(fsum(depths),body.size[axis],abs_tol=1e-9,rel_tol=1e-10):
        raise ValueError("Positive material layer thicknesses must add to the host dimension")
    return axis


def write_materials(f,bodies,products):
    direct,definitions = defaultdict(list),{}
    def material(label):
        return f.distinct("IFCMATERIAL",_text(label),"$","$") if label is not None else "$"
    for body in bodies:
        name = body.element.get("material")
        product = products[body.id]
        axis = layer_axis(body)
        if body.shape=="section" and body.element["section_profile"]["shape"]!="faceted_tube":
            # A native hollow circle carries its exact profile in the
            # sweep. Keep a type-only material relation when no cardinal
            # point was supplied. An empty occurrence material can mask
            # the type and caused web-ifc style lookup errors.
            if (body.annular and (not name or body.element.get("material_from_type"))
                    and "section_axis" not in body.element):
                continue
            from ._ifc_sections import write_usage
            write_usage(f,body,product,material(None if body.element.get("material_from_type") else name))
            continue
        if axis is None:
            if name and not body.element.get("material_from_type"):
                direct[name].append(product)
            continue
        data = body.element["material_layers"]
        key = (name,data.get("description"),tuple(tuple(sorted(row.items())) for row in data["layers"]))
        if key not in definitions:
            rows = []
            for layer in data["layers"]:
                ventilation = layer.get("ventilated")
                logical = next((k for k,v in _VENTILATED.items() if v==ventilation),"$")
                rows.append(f.add("IFCMATERIALLAYER",material(layer["material"]),_real(layer["thickness_m"]),
                                  logical,_optional(layer.get("name")),_optional(layer.get("description")),
                                  _optional(layer.get("category")),str(layer.get("priority","$"))))
            definitions[key] = f.add("IFCMATERIALLAYERSET",_list(rows),_optional(name),
                                     _optional(data.get("description")))
        use = f.add("IFCMATERIALLAYERSETUSAGE",definitions[key],_AXES[axis],".POSITIVE.","0.","$")
        f.add("IFCRELASSOCIATESMATERIAL",f.guid("layered-material",body.id),"$","$","$",_list([product]),use)
    for name,refs in direct.items():
        f.add("IFCRELASSOCIATESMATERIAL",f.guid("material",name),"$","$","$",_list(refs),material(name))


def read_layers(reader,use,body,reference):
    """Map source layer direction, sense and offset to an increasing local axis."""
    if use[1] not in _AXES or use[2] not in _SENSE:
        raise ValueError("Invalid IFC layer direction")
    if use[4] is not None:
        raise ValueError("IFC layers with a reference extent need a separate check")
    base,directions = reference
    direction = directions[_AXES.index(use[1])]
    projections = [dot(v,direction) for v in body.axes]
    axis = max(range(3),key=lambda k:abs(projections[k]))
    if abs(abs(projections[axis])-1)>1e-10:
        raise ValueError("Material layers are not parallel to a host axis")
    reverse = projections[axis]*_SENSE[use[2]]<0
    offset = number(use[3])*reader.factor
    start = tuple(x+offset*y-z for x,y,z in zip(base,direction,body.origin))
    if abs(dot(start,body.axes[axis])-(body.size[axis] if reverse else 0.))>1e-7:
        raise ValueError("Material layer offset disagrees with the host geometry")
    group = reader.record(use[0],"IFCMATERIALLAYERSET")
    if not 1<=len(group[0])<=64:
        raise ValueError("Expected 1 to 64 material layers")
    rows = []
    for ref in group[0]:
        item = reader.record(ref,"IFCMATERIALLAYER")
        material = reader.record(item[0],"IFCMATERIAL")[0] if item[0] is not None else None
        layer = dict(material=material,thickness_m=number(item[1])*reader.factor)
        if item[2] is not None:
            if item[2] not in _VENTILATED:
                raise ValueError("Invalid IFC ventilation flag")
            layer["ventilated"] = _VENTILATED[item[2]]
        for i,k in enumerate(("name","description","category","priority"),3):
            if item[i] is not None:
                layer[k] = item[i]
        rows.append(layer)
    data = dict(axis="xyz"[axis],layers=rows[::-1] if reverse else rows)
    if group[2] is not None:
        data["description"] = group[2]
    body.element.update(material=group[1],material_layers=data)
    layer_axis(body)


def layer_volumes(model):
    """Summarise only explicit layers. Exclude unlayered display envelopes."""
    totals,records,missing,unassigned = defaultdict(list),[],[],[]
    for body in solids(model):
        axis = layer_axis(body)
        if axis is None:
            missing.append(body.id)
            continue
        data = body.element["material_layers"]
        face_area = body.volume/body.size[axis]
        offset = 0.
        for i,layer in enumerate(data["layers"],1):
            depth = layer["thickness_m"]
            volume = face_area*depth
            records.append(dict(element=body.id,sequence=i,layer=deepcopy(layer),axis=data["axis"],
                                start_m=offset,end_m=offset+depth,area_m2=face_area,volume_m3=volume,
                                sources=deepcopy(body.element.get("sources",[]))))
            if layer["material"] is None:
                unassigned.append(volume)
            else:
                totals[layer["material"]].append(volume)
            offset += depth
    return dict(records=records,by_material_m3={key:fsum(values) for key,values in sorted(totals.items())},
                unassigned_m3=fsum(unassigned),unlayered_elements=missing,review_required=True,
                scope="Layer volumes include specified cavities and overlapping hosts. No purchasing allowance.")
